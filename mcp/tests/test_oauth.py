"""OAuth com a senha do estúdio (conector personalizado do claude.ai) ao lado do Bearer estático do Hermes."""
import base64
import hashlib
import json
import re
import secrets
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from conftest import HOST, TOKEN_HERMES, SessaoMcp, sha
from starlette.testclient import TestClient

import studio_mcp.oauth as oauth
from studio_mcp.config import Settings
from studio_mcp.servidor import criar_app

SENHA = "girassol-trompete-ladeira-musgo"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
URL = "https://studio-mcp.cubosuite.com.br"


def cfg_oauth(pasta, senha: str = SENHA, **extra) -> Settings:
    return Settings(central_token="v" * 40, segredo_links="k" * 40, espera_max_s=1, jobs_por_hora=5,
                    clientes={"hermes-david": {"token_sha256": sha(TOKEN_HERMES), "escopos": ["voz"],
                                               "cliente_voz": "cubo"},
                              # o token estático desta identidade não é usado: no claude.ai ela entra pelo OAuth
                              "claude-web-david": {"token_sha256": sha(secrets.token_hex(20)), "escopos": ["voz"],
                                                   "cliente_voz": "cubo"}},
                    oauth_senha_sha256=hashlib.sha256(senha.encode()).hexdigest(), oauth_dir=str(pasta), **extra)


@pytest.fixture
def abrir(central, tmp_path):
    def _abrir(cfg: Settings | None = None) -> TestClient:
        app = criar_app(cfg or cfg_oauth(tmp_path), httpx.MockTransport(central), intervalo_s=0.01)
        http = TestClient(app, base_url=f"http://{HOST}", follow_redirects=False)
        http.headers["Host"] = HOST
        http.__enter__()
        return http

    return _abrir


def pkce() -> tuple[str, str]:
    verificador = secrets.token_urlsafe(48)
    desafio = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).decode().rstrip("=")
    return verificador, desafio


def registrar(http: TestClient, redirect: str = CALLBACK, metodo: str | None = "none") -> httpx.Response:
    corpo = {"redirect_uris": [redirect], "grant_types": ["authorization_code", "refresh_token"],
             "response_types": ["code"], "client_name": "Claude"}
    if metodo:
        corpo["token_endpoint_auth_method"] = metodo
    return http.post("/register", json=corpo)


def abrir_pagina(http: TestClient, client_id: str, desafio: str, redirect: str = CALLBACK) -> httpx.Response:
    r = http.get("/authorize", params={"client_id": client_id, "redirect_uri": redirect, "response_type": "code",
                                       "code_challenge": desafio, "code_challenge_method": "S256", "state": "xyz"})
    assert r.status_code == 302, r.text
    destino = urlparse(r.headers["location"])
    assert f"{destino.scheme}://{destino.netloc}" == URL
    return http.get(destino.path + "?" + destino.query)


def enviar_senha(http: TestClient, pagina: httpx.Response, senha: str, ip: str = "1.2.3.4",
                 origem: str | None = None) -> httpx.Response:
    campos = dict(re.findall(r'name="(\w+)" value="([^"]*)"', pagina.text))
    cabecalhos = {"CF-Connecting-IP": ip, **({"Origin": origem} if origem else {})}
    return http.post("/entrar", data={**campos, "senha": senha}, headers=cabecalhos)


def obter_codigo(http: TestClient, client_id: str, desafio: str) -> str:
    r = enviar_senha(http, abrir_pagina(http, client_id, desafio), SENHA)
    assert r.status_code in (302, 303), r.text
    destino = urlparse(r.headers["location"])
    assert f"{destino.scheme}://{destino.netloc}{destino.path}" == CALLBACK
    q = parse_qs(destino.query)
    assert q["state"] == ["xyz"]
    return q["code"][0]


def trocar(http: TestClient, client_id: str, codigo: str, verificador: str, **extra) -> httpx.Response:
    return http.post("/token", data={"grant_type": "authorization_code", "code": codigo, "client_id": client_id,
                                     "code_verifier": verificador, "redirect_uri": CALLBACK, **extra})


def renovar(http: TestClient, client_id: str, refresh: str) -> httpx.Response:
    return http.post("/token", data={"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id})


def login(http: TestClient) -> tuple[str, dict]:
    client_id = registrar(http).json()["client_id"]
    verificador, desafio = pkce()
    r = trocar(http, client_id, obter_codigo(http, client_id, desafio), verificador)
    assert r.status_code == 200, r.text
    return client_id, r.json()


def mcp_ok(http: TestClient, token: str) -> bool:
    s = SessaoMcp(http, token)
    return s.pedir("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "t", "version": "0"}}).status_code == 200


# ---- desligado ------------------------------------------------------------------------------------------------

def test_desligado_rotas_oauth_404_e_401_como_hoje(montar):
    http, _ = montar(None)
    for rota in ("/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource/mcp",
                 "/.well-known/oauth-protected-resource", "/authorize", "/entrar"):
        assert http.get(rota, headers={"Host": HOST}).status_code == 404, rota
    assert http.post("/register", headers={"Host": HOST}, json={}).status_code == 404
    assert http.post("/token", headers={"Host": HOST}, data={}).status_code == 404
    r = http.post("/mcp", headers={"Host": HOST}, json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_identidade_precisa_existir_nos_clientes(tmp_path):
    with pytest.raises(ValueError, match="claude-web-ninguem"):
        cfg_oauth(tmp_path, oauth_identidade="claude-web-ninguem")


def test_senha_sha256_invalida_nao_carrega(tmp_path):
    with pytest.raises(ValueError):
        Settings(central_token="v" * 40, segredo_links="k" * 40, oauth_senha_sha256="abc",
                 clientes={"claude-web-david": {"token_sha256": sha("x"), "escopos": ["voz"]}})


# ---- descoberta -----------------------------------------------------------------------------------------------

def test_401_aponta_para_os_metadados_do_recurso(abrir):
    http = abrir()
    r = http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == \
        f'Bearer resource_metadata="{URL}/.well-known/oauth-protected-resource/mcp"'
    for rota in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource"):
        meta = http.get(rota).json()
        assert meta["resource"] == f"{URL}/mcp" and meta["authorization_servers"] == [URL], meta


def test_metadados_do_servidor_de_autorizacao(abrir):
    meta = abrir().get("/.well-known/oauth-authorization-server").json()
    assert meta["issuer"] == URL
    assert meta["authorization_endpoint"] == f"{URL}/authorize" and meta["token_endpoint"] == f"{URL}/token"
    assert meta["registration_endpoint"] == f"{URL}/register"
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert set(meta["grant_types_supported"]) == {"authorization_code", "refresh_token"}
    assert "none" in meta["token_endpoint_auth_methods_supported"]


# ---- cadastro e authorize -------------------------------------------------------------------------------------

def test_cadastro_so_aceita_callback_do_claude(abrir):
    http = abrir()
    assert registrar(http).status_code == 201
    assert registrar(http, "https://claude.com/api/mcp/auth_callback").status_code == 201
    for ruim in ("https://evil.example/cb", "http://claude.ai/api/mcp/auth_callback",
                 "https://claude.ai.evil.example/api/mcp/auth_callback"):
        r = registrar(http, ruim)
        assert r.status_code == 400 and r.json()["error"] == "invalid_redirect_uri", ruim


def test_authorize_com_redirect_fora_da_lista_400_sem_redirecionar(abrir):
    http = abrir()
    client_id = registrar(http).json()["client_id"]
    r = http.get("/authorize", params={"client_id": client_id, "redirect_uri": "https://evil.example/cb",
                                       "response_type": "code", "code_challenge": pkce()[1],
                                       "code_challenge_method": "S256"})
    assert r.status_code == 400 and "location" not in r.headers


def test_authorize_exige_pkce(abrir):
    http = abrir()
    client_id = registrar(http).json()["client_id"]
    r = http.get("/authorize", params={"client_id": client_id, "redirect_uri": CALLBACK, "response_type": "code"})
    assert "code" not in parse_qs(urlparse(r.headers.get("location", "")).query)
    r = http.get("/authorize", params={"client_id": client_id, "redirect_uri": CALLBACK, "response_type": "code",
                                       "code_challenge": "x" * 43, "code_challenge_method": "plain"})
    assert "code" not in parse_qs(urlparse(r.headers.get("location", "")).query)


def test_pagina_de_senha_segura(abrir):
    http = abrir()
    pagina = abrir_pagina(http, registrar(http).json()["client_id"], pkce()[1])
    assert pagina.status_code == 200 and 'type="password"' in pagina.text
    assert pagina.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in pagina.headers["content-security-policy"]
    assert pagina.headers["cache-control"] == "no-store"
    assert "<script" not in pagina.text.lower()
    assert 'name="csrf"' in pagina.text


def test_csrf_errado_e_recusado(abrir):
    http = abrir()
    pagina = abrir_pagina(http, registrar(http).json()["client_id"], pkce()[1])
    campos = dict(re.findall(r'name="(\w+)" value="([^"]*)"', pagina.text))
    r = http.post("/entrar", data={**campos, "csrf": "forjado", "senha": SENHA})
    assert r.status_code == 400 and "location" not in r.headers


def test_pedido_desconhecido_e_recusado(abrir):
    http = abrir()
    assert http.get("/entrar", params={"pedido": "inventado"}).status_code == 400
    assert http.post("/entrar", data={"pedido": "inventado", "csrf": "x", "senha": SENHA}).status_code == 400


def test_senha_errada_volta_com_tentativas_restantes(abrir):
    http = abrir()
    pagina = abrir_pagina(http, registrar(http).json()["client_id"], pkce()[1])
    r = enviar_senha(http, pagina, "errada")
    assert r.status_code == 401 and "location" not in r.headers
    assert "Senha incorreta" in r.text and "4 tentativas" in r.text
    # a página devolvida serve para tentar de novo
    assert enviar_senha(http, r, SENHA).status_code == 303


def test_limite_de_tentativas_por_ip(abrir):
    http = abrir()
    pagina = abrir_pagina(http, registrar(http).json()["client_id"], pkce()[1])
    for _ in range(5):
        assert enviar_senha(http, pagina, "errada").status_code == 401
    assert enviar_senha(http, pagina, SENHA).status_code == 429  # nem a certa passa
    outra = abrir_pagina(http, registrar(http).json()["client_id"], pkce()[1])
    assert enviar_senha(http, outra, SENHA, ip="5.6.7.8").status_code == 303  # outro IP não é afetado


def test_limite_vence_em_15_minutos(abrir, monkeypatch):
    http = abrir()
    pagina = abrir_pagina(http, registrar(http).json()["client_id"], pkce()[1])
    for _ in range(5):
        enviar_senha(http, pagina, "errada")
    real = oauth.agora
    monkeypatch.setattr(oauth, "agora", lambda: real() + 15 * 60 + 1)
    pagina = abrir_pagina(http, registrar(http).json()["client_id"], pkce()[1])
    assert enviar_senha(http, pagina, SENHA).status_code == 303


# ---- token e /mcp ---------------------------------------------------------------------------------------------

def test_fluxo_completo_vira_a_identidade_do_claude_web(abrir, central):
    http = abrir()
    _, tokens = login(http)
    assert tokens["token_type"].lower() == "bearer" and tokens["expires_in"] == 3600 and tokens["refresh_token"]
    s = SessaoMcp(http, tokens["access_token"])
    s.iniciar()
    res = s.chamar("estado_estudio")
    assert not res.get("isError"), res
    assert central.estado_pedidos[-1] == "claude-web-david"


def test_identidade_herda_os_escopos(abrir, tmp_path):
    cfg = cfg_oauth(tmp_path)
    cfg.clientes["claude-web-david"].escopos = ["imagem"]
    http = abrir(cfg)
    s = SessaoMcp(http, login(http)[1]["access_token"])
    s.iniciar()
    res = s.chamar("estado_estudio")
    assert res["isError"] and "claude-web-david" in res["content"][0]["text"] and "PROIBIDO" in res["content"][0]["text"]


def test_codigo_reusado_da_invalid_grant(abrir):
    http = abrir()
    client_id = registrar(http).json()["client_id"]
    verificador, desafio = pkce()
    codigo = obter_codigo(http, client_id, desafio)
    assert trocar(http, client_id, codigo, verificador).status_code == 200
    r = trocar(http, client_id, codigo, verificador)
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"


def test_pkce_errado_da_invalid_grant_e_queima_o_codigo(abrir):
    http = abrir()
    client_id = registrar(http).json()["client_id"]
    verificador, desafio = pkce()
    codigo = obter_codigo(http, client_id, desafio)
    r = trocar(http, client_id, codigo, pkce()[0])
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    assert trocar(http, client_id, codigo, verificador).json()["error"] == "invalid_grant"


def test_codigo_vencido_da_invalid_grant(abrir, monkeypatch):
    http = abrir()
    client_id = registrar(http).json()["client_id"]
    verificador, desafio = pkce()
    codigo = obter_codigo(http, client_id, desafio)
    real = oauth.agora
    monkeypatch.setattr(oauth, "agora", lambda: real() + 5 * 60 + 1)
    assert trocar(http, client_id, codigo, verificador).json()["error"] == "invalid_grant"


def test_codigo_de_outro_cliente_da_invalid_grant(abrir):
    http = abrir()
    client_id = registrar(http).json()["client_id"]
    outro = registrar(http).json()["client_id"]
    verificador, desafio = pkce()
    codigo = obter_codigo(http, client_id, desafio)
    assert trocar(http, outro, codigo, verificador).json()["error"] == "invalid_grant"


def test_refresh_gira(abrir):
    http = abrir()
    client_id, tokens = login(http)
    r = renovar(http, client_id, tokens["refresh_token"])
    assert r.status_code == 200, r.text
    novos = r.json()
    assert novos["access_token"] != tokens["access_token"] and novos["refresh_token"] != tokens["refresh_token"]
    assert mcp_ok(http, novos["access_token"])
    assert not mcp_ok(http, tokens["access_token"])  # o par antigo morre na troca
    velho = renovar(http, client_id, tokens["refresh_token"])
    assert velho.status_code == 400 and velho.json()["error"] == "invalid_grant"
    assert renovar(http, client_id, novos["refresh_token"]).status_code == 200


def test_refresh_vencido_da_invalid_grant(abrir, monkeypatch):
    http = abrir()
    client_id, tokens = login(http)
    real = oauth.agora
    monkeypatch.setattr(oauth, "agora", lambda: real() + 30 * 86400 + 1)
    assert renovar(http, client_id, tokens["refresh_token"]).json()["error"] == "invalid_grant"


def test_access_token_vencido_da_401(abrir, monkeypatch):
    http = abrir()
    _, tokens = login(http)
    assert mcp_ok(http, tokens["access_token"])
    real = oauth.agora
    monkeypatch.setattr(oauth, "agora", lambda: real() + 3600 + 1)
    r = http.post("/mcp", headers={"Authorization": f"Bearer {tokens['access_token']}",
                                   "Accept": "application/json, text/event-stream"},
                  json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert r.status_code == 401 and "resource_metadata=" in r.headers["www-authenticate"]


def test_troca_de_senha_derruba_os_tokens(abrir, tmp_path):
    http = abrir()
    client_id, tokens = login(http)
    http2 = abrir(cfg_oauth(tmp_path, senha="outra-senha-bem-diferente"))
    assert not mcp_ok(http2, tokens["access_token"])
    assert renovar(http2, client_id, tokens["refresh_token"]).json()["error"] == "invalid_grant"


def test_tokens_sobrevivem_a_recarregar_o_armazenamento(abrir, tmp_path):
    http = abrir()
    client_id, tokens = login(http)
    http2 = abrir()  # outro app (= reinício do container), mesma pasta e mesma senha
    assert mcp_ok(http2, tokens["access_token"])
    assert renovar(http2, client_id, tokens["refresh_token"]).status_code == 200


def test_arquivo_guarda_so_hashes(abrir, tmp_path):
    http = abrir()
    registro = registrar(http, metodo=None).json()  # client_secret_post: o claude.ai pode pedir segredo
    assert registro["client_secret"]
    verificador, desafio = pkce()
    codigo = obter_codigo(http, registro["client_id"], desafio)
    r = trocar(http, registro["client_id"], codigo, verificador, client_secret=registro["client_secret"])
    assert r.status_code == 200, r.text
    tokens = r.json()
    texto = "".join(p.read_text(encoding="utf-8") for p in tmp_path.iterdir() if p.is_file())
    for segredo in (registro["client_secret"], codigo, tokens["access_token"], tokens["refresh_token"], SENHA):
        assert segredo not in texto
    assert json.loads((tmp_path / "oauth.json").read_text(encoding="utf-8"))["clientes"]


def test_segredo_do_cliente_errado_e_recusado(abrir):
    http = abrir()
    registro = registrar(http, metodo=None).json()
    verificador, desafio = pkce()
    codigo = obter_codigo(http, registro["client_id"], desafio)
    r = trocar(http, registro["client_id"], codigo, verificador, client_secret="errado")
    assert r.status_code == 401 and r.json()["error"] == "invalid_client"


# ---- Bearer estático ------------------------------------------------------------------------------------------

def test_bearer_do_hermes_continua_valendo_com_oauth_ligado(abrir, central):
    http = abrir()
    s = SessaoMcp(http, TOKEN_HERMES)
    s.iniciar()
    assert not s.chamar("estado_estudio").get("isError")
    assert central.estado_pedidos[-1] == "hermes-david"
    assert not mcp_ok(http, "inventado" * 5)


# ---- revisão de segurança ---------------------------------------------------------------------------------------

def test_pagina_usa_referrer_same_origin(abrir):
    http = abrir()
    pagina = abrir_pagina(http, registrar(http).json()["client_id"], pkce()[1])
    assert pagina.headers["referrer-policy"] == "same-origin"


@pytest.mark.parametrize("origem,status", [(URL, 303), ("null", 303), ("https://evil.example", 400)])
def test_origin_do_formulario(abrir, origem, status):
    http = abrir()
    pagina = abrir_pagina(http, registrar(http).json()["client_id"], pkce()[1])
    assert enviar_senha(http, pagina, SENHA, origem=origem).status_code == status


def test_pagina_avisa_e_mostra_o_nome_do_cliente_escapado(abrir):
    http = abrir()
    corpo = {"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none", "client_name": "<b>Claude</b>",
             "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}
    pagina = abrir_pagina(http, http.post("/register", json=corpo).json()["client_id"], pkce()[1])
    assert "Só digite a senha se você acabou de clicar em Conectar no claude.ai" in pagina.text
    assert "&lt;b&gt;Claude&lt;/b&gt;" in pagina.text and "<b>Claude" not in pagina.text


def test_cadastro_limitado_por_ip(abrir):
    http = abrir()
    for _ in range(10):
        assert registrar(http).status_code == 201
    assert registrar(http).status_code == 429
    r = http.post("/register", headers={"CF-Connecting-IP": "9.9.9.9"},
                  json={"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none"})
    assert r.status_code == 201


def test_cadastro_cheio_nao_expulsa_cliente_com_login(abrir, monkeypatch, tmp_path):
    monkeypatch.setattr(oauth, "MAX_CLIENTES", 3)
    http = abrir()
    client_id, tokens = login(http)
    for i in range(6):
        r = http.post("/register", headers={"CF-Connecting-IP": f"10.0.0.{i}"},
                      json={"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none"})
        assert r.status_code == 201
    clientes = json.loads((tmp_path / "oauth.json").read_text(encoding="utf-8"))["clientes"]
    assert len(clientes) <= 3 and client_id in clientes
    assert renovar(http, client_id, tokens["refresh_token"]).status_code == 200


def test_pedidos_abertos_tem_teto(abrir, monkeypatch):
    monkeypatch.setattr(oauth, "MAX_PEDIDOS", 2)
    http = abrir()
    client_id = registrar(http).json()["client_id"]
    primeira = abrir_pagina(http, client_id, pkce()[1])
    abrir_pagina(http, client_id, pkce()[1])
    abrir_pagina(http, client_id, pkce()[1])
    assert enviar_senha(http, primeira, SENHA).status_code == 400  # a mais antiga saiu


def test_authorize_limitado_por_ip(abrir):
    http = abrir()
    client_id = registrar(http).json()["client_id"]
    params = {"client_id": client_id, "redirect_uri": CALLBACK, "response_type": "code",
              "code_challenge": pkce()[1], "code_challenge_method": "S256"}
    for _ in range(30):
        assert http.get("/authorize", params=params).status_code == 302
    assert http.get("/authorize", params=params).status_code == 429
    assert http.get("/authorize", params=params, headers={"CF-Connecting-IP": "9.9.9.9"}).status_code == 302


def test_pedido_queima_apos_5_senhas_erradas_mesmo_trocando_de_ip(abrir):
    http = abrir()
    pagina = abrir_pagina(http, registrar(http).json()["client_id"], pkce()[1])
    for i in range(5):
        enviar_senha(http, pagina, "errada", ip=f"10.1.0.{i}")
    assert enviar_senha(http, pagina, SENHA, ip="10.1.0.99").status_code == 400


def test_teto_global_de_erros(abrir, monkeypatch):
    monkeypatch.setattr(oauth, "ERROS_GLOBAIS", 3)
    http = abrir()
    client_id = registrar(http).json()["client_id"]
    for i in range(3):
        enviar_senha(http, abrir_pagina(http, client_id, pkce()[1]), "errada", ip=f"10.2.0.{i}")
    pagina = abrir_pagina(http, client_id, pkce()[1])
    assert enviar_senha(http, pagina, SENHA, ip="10.2.0.99").status_code == 429


def test_limite_por_chave_tem_teto_de_chaves(monkeypatch):
    limite = oauth.Limite(maximo=5, janela_s=60, teto_chaves=10)
    for i in range(50):
        limite.contar(f"ip-{i}")
    assert len(limite.registros) <= 10
    real = oauth.agora
    monkeypatch.setattr(oauth, "agora", lambda: real() + 61)
    limite.contar("novo")
    assert list(limite.registros) == ["novo"]  # vencidos limpos


def test_pasta_nao_gravavel_falha_no_boot(tmp_path):
    (tmp_path / "arquivo").write_text("x")
    with pytest.raises(RuntimeError, match="1001"):
        oauth.ProvedorSenha(cfg_oauth(tmp_path / "arquivo" / "sub"))


def test_oauth_json_corrompido_nao_derruba(abrir, tmp_path):
    (tmp_path / "oauth.json").write_text("{corrompido", encoding="utf-8")
    http = abrir()
    _, tokens = login(http)
    assert mcp_ok(http, tokens["access_token"])


@pytest.mark.parametrize("recurso,aceito", [(f"{URL}/mcp", True), ("https://outro.example/mcp", False)])
def test_resource_precisa_ser_este_mcp(abrir, recurso, aceito):
    http = abrir()
    client_id = registrar(http).json()["client_id"]
    r = http.get("/authorize", params={"client_id": client_id, "redirect_uri": CALLBACK, "response_type": "code",
                                       "code_challenge": pkce()[1], "code_challenge_method": "S256",
                                       "resource": recurso})
    assert r.status_code == 302
    destino = urlparse(r.headers["location"])
    if aceito:
        assert destino.path == "/entrar"
    else:
        assert parse_qs(destino.query)["error"] == ["invalid_target"]
