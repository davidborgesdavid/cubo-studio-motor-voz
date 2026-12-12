"""Editor no Studio pelo painel: senha, cookie assinado, mesma origem, conflito com job e o repasse de raiz."""
import asyncio
import gzip
import json
import re
import time

import httpx
import pytest

from falsos import AUTH, MotorFalso, cap
from test_painel import HASH, OK, painel  # noqa: F401
from studio_api.painel.editor import COOKIE, SessaoCookie, assinar, chave_do_cookie, com_batimento, ler_cookie

URL_MOTOR = "http://motor-videos:8000"
CHAVE = "c" * 40
SID = "a" * 32
CHAVE_COOKIE = chave_do_cookie(CHAVE, HASH)


def cookie_valido(cliente="orna", projeto="p1", criado=None):
    return assinar(CHAVE_COOKIE, SessaoCookie(SID, cliente, projeto), int(criado or time.time()))


def test_cookie_ida_e_volta():
    agora = int(time.time())
    assert ler_cookie(CHAVE_COOKIE, cookie_valido(criado=agora), agora, 3600) == SessaoCookie(SID, "orna", "p1")


def test_cookie_adulterado_vencido_ou_de_outra_senha_nao_vale():
    agora = int(time.time())
    valor = cookie_valido(criado=agora)
    assert ler_cookie(CHAVE_COOKIE, valor.replace("orna", "beta"), agora, 3600) is None
    assert ler_cookie(CHAVE_COOKIE, valor, agora + 3601, 3600) is None
    assert ler_cookie(chave_do_cookie(CHAVE, "0" * 64), valor, agora, 3600) is None
    assert ler_cookie(chave_do_cookie("d" * 40, HASH), valor, agora, 3600) is None
    assert ler_cookie(CHAVE_COOKIE, "", agora, 3600) is None
    assert ler_cookie(CHAVE_COOKIE, None, agora, 3600) is None
    assert ler_cookie(CHAVE_COOKIE, "a.b.c", agora, 3600) is None


def test_cookie_do_futuro_nao_vale():
    agora = int(time.time())
    assert ler_cookie(CHAVE_COOKIE, cookie_valido(criado=agora + 600), agora, 3600) is None


def test_config_do_editor(tmp_path):
    from pydantic import ValidationError

    from falsos import TOKEN
    from studio_api.config import Settings
    vazio = Settings(root=tmp_path, token=TOKEN, editor_motor_url="", editor_chave="")
    assert vazio.editor_motor_url is None and vazio.editor_chave is None
    ok = Settings(root=tmp_path, token=TOKEN, editor_motor_url=URL_MOTOR, editor_chave=CHAVE)
    assert ok.editor_chave.get_secret_value() == CHAVE and CHAVE not in repr(ok)
    with pytest.raises(ValidationError):
        Settings(root=tmp_path, token=TOKEN, editor_chave="curta")
    with pytest.raises(ValidationError):
        Settings(root=tmp_path, token=TOKEN, editor_motor_url="http://motor:8000/x?y=1")


def test_batimento_so_entre_eventos():
    async def origem():
        yield b"event: a\ndata: 1\n\n"
        await asyncio.sleep(0.35)
        yield b"event: b\n"
        await asyncio.sleep(0.35)
        yield b"data: 2\n\n"

    async def juntar():
        return [p async for p in com_batimento(origem(), intervalo=0.1)]

    pedacos = asyncio.run(juntar())
    texto = b"".join(pedacos)
    assert texto.startswith(b"event: a\ndata: 1\n\n: batimento\n\n")
    assert b"event: b\ndata: 2\n\n" in texto  # nada entre as duas metades do evento b


def test_batimento_termina_quando_a_origem_cai():
    async def origem():
        yield b"event: a\ndata: 1\n\n"
        raise httpx.ReadError("caiu")

    async def juntar():
        return [p async for p in com_batimento(origem(), intervalo=0.1)]

    assert asyncio.run(juntar()) == [b"event: a\ndata: 1\n\n"]


class TransporteStudio(httpx.AsyncBaseTransport):
    """Como o MockTransport, mas a resposta chega em streaming (sem ler antes), igual a uma conexão de verdade."""

    def __init__(self, responder):
        self.responder = responder

    async def handle_async_request(self, request):
        await request.aread()
        r = self.responder(request)
        return httpx.Response(r.status_code, headers=r.headers, stream=httpx.ByteStream(b"".join(r.stream)))  # corpo cru (gzip fica gzip)


class MotorEditorFalso(MotorFalso):
    def __init__(self):
        super().__init__("motor-videos", URL_MOTOR, [cap("videos-build", pesada=False)])
        self.sessoes: list[dict] = []
        self.pedidos: list[httpx.Request] = []
        self.resposta_abrir: httpx.Response | None = None
        self.fora_do_ar = False
        self.fechar_falha = False  # fechar responde "fechado" mas a sessão continua
        self.listar_falha = False
        self.ao_abrir = None  # chamado no POST /editor (testes da trava)

    def responder(self, req):
        if not req.url.path.startswith("/editor"):
            return super().responder(req)
        self.pedidos.append(req)
        if self.fora_do_ar:
            raise httpx.ConnectError("motor fora do ar", request=req)
        if req.headers.get("x-editor-chave") != CHAVE:
            return httpx.Response(401)
        if req.method == "POST" and req.url.path == "/editor":
            if self.ao_abrir is not None:
                self.ao_abrir()
            if self.resposta_abrir is not None:
                return self.resposta_abrir
            s = {"id": SID, **json.loads(req.content)}
            self.sessoes = [x for x in self.sessoes if (x["cliente"], x["projeto"]) != (s["cliente"], s["projeto"])]
            self.sessoes.append(s)
            return httpx.Response(200, json=s)
        if req.method == "GET" and req.url.path == "/editor":
            if self.listar_falha:
                return httpx.Response(500)
            return httpx.Response(200, json={"sessoes": self.sessoes})
        if req.method == "POST" and req.url.path == "/editor/fechar":
            alvo = json.loads(req.content)
            if self.fechar_falha:
                return httpx.Response(200, json={"fechado": True})
            antes = len(self.sessoes)
            self.sessoes = [s for s in self.sessoes if (s["cliente"], s["projeto"]) != (alvo["cliente"], alvo["projeto"])]
            return httpx.Response(200, json={"fechado": len(self.sessoes) < antes})
        return httpx.Response(404)


@pytest.fixture
def ed(root, montar, painel):
    """Cliente orna com p1 (com public/index.html) e p2 (sem); central com editor ligado."""
    projetos = root / "clientes" / "orna" / "projetos"
    (projetos / "p1" / "public").mkdir()
    (projetos / "p1" / "public" / "index.html").write_text("<html></html>")
    (projetos / "p2").mkdir()
    (projetos / "p2" / "video.json").write_text("{}")
    falso, vistos = MotorEditorFalso(), []

    def studio(req: httpx.Request) -> httpx.Response:
        vistos.append(req)
        if req.url.path == f"/editor/{SID}/":
            return httpx.Response(200, html="<!doctype html><html><head></head><body>studio</body></html>")
        if req.url.path == f"/editor/{SID}/api/projects":
            return httpx.Response(200, json={"projects": [{"id": "public", "dir": "/studio/clientes/orna/projetos/p1/public",
                                                           "title": "public"}]})
        if req.url.path == f"/editor/{SID}/api/projects/public":
            corpo = json.dumps({"id": "public", "dir": "/studio/clientes/orna/projetos/p1/public", "title": "public",
                                "files": ["index.html"], "compositions": ["index.html"]}).encode()
            return httpx.Response(200, content=gzip.compress(corpo),
                                  headers={"content-type": "application/json", "content-encoding": "gzip"})
        if req.url.path == f"/editor/{SID}/api/projects/public/files/dir.json":
            return httpx.Response(200, json={"dir": "fica"})
        if req.url.path == f"/editor/{SID}/api/events":
            return httpx.Response(200, content=b"event: x\ndata: {}\n\n", headers={"content-type": "text/event-stream"})
        if req.url.path.startswith(f"/editor/{SID}/"):
            return httpx.Response(200, json={"ok": True}, headers={"Cache-Control": "public, max-age=600",
                                                                   "Access-Control-Allow-Origin": "*",
                                                                   "Set-Cookie": "studio=1"})
        return httpx.Response(404, headers={"x-editor": "sem-sessao"})

    cliente, _ = montar(falso, painel_senha_sha256=HASH, editor_motor_url=URL_MOTOR, editor_chave=CHAVE,
                        max_arquivo_mb=1, http_async=httpx.AsyncClient(transport=TransporteStudio(studio)))
    return cliente, falso, vistos


def csrf_de(cliente):
    return re.search(r'name="csrf" value="([0-9a-f]{64})"', cliente.get("/painel/c/orna", auth=OK).text).group(1)


def test_sem_editor_configurado_nao_ha_botao_nem_rota(painel):
    assert "editar no Studio" not in painel.get("/painel/c/orna", auth=OK).text
    assert painel.get("/api/projects").status_code == 404  # como hoje: rota que não existe
    assert painel.get("/api/projects", headers=AUTH).status_code == 404
    assert painel.get("/painel/editor/", auth=OK).status_code == 404


def test_editor_sem_painel_fica_desligado(montar):
    cliente, _ = montar(MotorEditorFalso(), editor_motor_url=URL_MOTOR, editor_chave=CHAVE)
    assert cliente.get("/api/projects", headers=AUTH).status_code == 404
    assert not any(getattr(r, "path", "").startswith("/api/") for r in cliente.app.routes)


def cartao(html, projeto):
    return re.search(rf'<article[^>]*data-projeto="{projeto}".*?</article>', html, re.S).group(0)


def test_botao_so_em_projeto_com_composicao(ed):
    cliente, _, _ = ed
    html = cliente.get("/painel/c/orna", auth=OK).text
    assert 'action="/painel/c/orna/editor"' in cartao(html, "p1") and "editar no Studio" in cartao(html, "p1")
    assert "editar no Studio" not in cartao(html, "p2")
    assert "fechar Studio" not in html


def test_painel_nao_cai_com_o_motor_fora_do_ar(ed):
    cliente, falso, _ = ed
    falso.fora_do_ar = True
    r = cliente.get("/painel/c/orna", auth=OK)
    assert r.status_code == 200 and "editar no Studio" in cartao(r.text, "p1")


def test_abrir_sem_senha_401(ed):
    cliente, falso, _ = ed
    assert cliente.post("/painel/c/orna/editor", data={"projeto": "p1"}).status_code == 401
    assert cliente.post("/painel/c/orna/editor", data={"projeto": "p1"}, auth=("david", "errada")).status_code == 401
    assert posts(falso) == []


def test_abrir_sem_csrf_403(ed):
    cliente, falso, _ = ed
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p1", "csrf": "0" * 64}, auth=OK)
    assert r.status_code == 403 and posts(falso) == []
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p1", "csrf": csrf_de(cliente)}, auth=OK,
                     headers={"Origin": "https://malicioso.example"})
    assert r.status_code == 403 and posts(falso) == []
    assert "set-cookie" not in r.headers


def test_abrir_cria_sessao_e_cookie(ed):
    cliente, falso, _ = ed
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p1", "csrf": csrf_de(cliente)}, auth=OK,
                     follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/painel/editor/#project/public"
    cab = r.headers["set-cookie"]
    assert cab.startswith(f"{COOKIE}=") and "HttpOnly" in cab and "Secure" in cab
    assert "SameSite=strict" in cab and "Path=/" in cab
    assert json.loads(falso.pedidos[-1].content) == {"cliente": "orna", "projeto": "p1"}
    valor = cab.split(";")[0].split("=", 1)[1]
    assert ler_cookie(CHAVE_COOKIE, valor, int(time.time()), 3600) == SessaoCookie(SID, "orna", "p1")


def test_projeto_de_outro_cliente_ou_sem_composicao_404(ed, root):
    cliente, falso, _ = ed
    beta = root / "clientes" / "beta"
    beta.mkdir()
    (beta / "cliente.json").write_text('{"nome": "Beta"}')
    token = csrf_de(cliente)
    assert cliente.post("/painel/c/beta/editor", data={"projeto": "p1", "csrf": token}, auth=OK).status_code == 404
    assert cliente.post("/painel/c/orna/editor", data={"projeto": "p2", "csrf": token}, auth=OK).status_code == 404
    assert cliente.post("/painel/c/orna/editor", data={"projeto": "../x", "csrf": token}, auth=OK).status_code == 404
    assert cliente.post("/painel/c/nada/editor", data={"projeto": "p1", "csrf": token}, auth=OK).status_code == 404
    assert posts(falso) == []


def test_projeto_com_job_aberto_409(ed, root):
    cliente, falso, _ = ed
    pasta = root / "trabalho" / "j_20261207_100000_abcd"
    pasta.mkdir(parents=True)
    (pasta / "job.json").write_text(json.dumps({"parametros": {"cliente": "orna", "projeto": "p1"}}))
    (pasta / "status.json").write_text(json.dumps({"id": "j_20261207_100000_abcd", "capacidade": "videos-build",
                                                   "motor": "motor-videos", "status": "rodando"}))
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p1", "csrf": csrf_de(cliente)}, auth=OK)
    assert r.status_code == 409 and "videos-build" in r.text and posts(falso) == []


def test_motor_cheio_vira_pagina_409(ed):
    cliente, falso, _ = ed
    falso.resposta_abrir = httpx.Response(409, json={"codigo": "EDITOR_CHEIO", "mensagem": "já há 2 Studio(s) aberto(s)"})
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p1", "csrf": csrf_de(cliente)}, auth=OK)
    assert r.status_code == 409 and "já há 2 Studio(s) aberto(s)" in r.text
    assert "set-cookie" not in r.headers


@pytest.mark.parametrize("resposta", [httpx.Response(200, json={"id": "../x"}), httpx.Response(200, text="oi")])
def test_resposta_estranha_do_motor_502(ed, resposta):
    cliente, falso, _ = ed
    falso.resposta_abrir = resposta
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p1", "csrf": csrf_de(cliente)}, auth=OK)
    assert r.status_code == 502 and "set-cookie" not in r.headers


def test_motor_fora_do_ar_502(ed):
    cliente, falso, _ = ed
    token = csrf_de(cliente)
    falso.fora_do_ar = True
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p1", "csrf": token}, auth=OK)
    assert r.status_code == 502 and CHAVE not in r.text


def p2_com_composicao(root):
    (root / "clientes" / "orna" / "projetos" / "p2" / "public").mkdir()
    (root / "clientes" / "orna" / "projetos" / "p2" / "public" / "index.html").write_text("<html></html>")


def test_outro_projeto_aberto_409_sem_fechar_nada(ed, root):
    """Fechar calado o Studio de p1 deixaria a aba antiga mandando edições (id fixo "public") para p2."""
    cliente, falso, _ = ed
    p2_com_composicao(root)
    falso.sessoes = [{"id": SID, "cliente": "orna", "projeto": "p1"}]
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p2", "csrf": csrf_de(cliente)}, auth=OK,
                     headers={"Cookie": f"{COOKIE}={cookie_valido(projeto='p1')}"}, follow_redirects=False)
    assert r.status_code == 409 and "set-cookie" not in r.headers
    assert "O Studio está aberto em orna/p1. Feche-o antes." in r.text
    assert "Fechar aquele e abrir este" in r.text and "deixará de funcionar" in r.text
    assert re.search(r'<input type="hidden" name="trocar" value="1">', r.text)
    assert re.search(r'name="csrf" value="[0-9a-f]{64}"', r.text)
    assert posts(falso) == [] and falso.sessoes == [{"id": SID, "cliente": "orna", "projeto": "p1"}]


def test_botao_explicito_fecha_o_outro_e_abre_este(ed, root):
    cliente, falso, _ = ed
    p2_com_composicao(root)
    falso.sessoes = [{"id": "b" * 32, "cliente": "orna", "projeto": "p1"}]
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p2", "csrf": csrf_de(cliente), "trocar": "1"},
                     auth=OK, follow_redirects=False)
    assert r.status_code == 303 and r.headers["set-cookie"].startswith(f"{COOKIE}=")
    caminhos = [(p.url.path, json.loads(p.content)) for p in posts(falso)]
    assert caminhos == [("/editor/fechar", {"cliente": "orna", "projeto": "p1"}),
                        ("/editor", {"cliente": "orna", "projeto": "p2"})]


def test_trocar_sem_csrf_nao_fecha(ed, root):
    cliente, falso, _ = ed
    p2_com_composicao(root)
    falso.sessoes = [{"id": SID, "cliente": "orna", "projeto": "p1"}]
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p2", "csrf": "0" * 64, "trocar": "1"}, auth=OK)
    assert r.status_code == 403 and posts(falso) == []


def test_outro_que_nao_fecha_502(ed, root):
    cliente, falso, _ = ed
    p2_com_composicao(root)
    falso.sessoes = [{"id": SID, "cliente": "orna", "projeto": "p1"}]
    falso.fechar_falha = True
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p2", "csrf": csrf_de(cliente), "trocar": "1"},
                     auth=OK)
    assert r.status_code == 502 and "set-cookie" not in r.headers
    assert [p.url.path for p in posts(falso)] == ["/editor/fechar"]


def test_mesmo_projeto_reaproveita(ed):
    cliente, falso, _ = ed
    falso.sessoes = [{"id": SID, "cliente": "orna", "projeto": "p1"}]
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p1", "csrf": csrf_de(cliente)}, auth=OK,
                     headers={"Cookie": f"{COOKIE}={cookie_valido(projeto='p1')}"}, follow_redirects=False)
    assert r.status_code == 303 and [p.url.path for p in posts(falso)] == ["/editor"]


def test_motor_sem_lista_nao_abre(ed):
    cliente, falso, _ = ed
    token = csrf_de(cliente)
    falso.listar_falha = True
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p1", "csrf": token}, auth=OK)
    assert r.status_code == 502 and posts(falso) == []


def posts(falso):
    """Pedidos que mudam algo no motor (o GET /editor da tela do cliente só lista)."""
    return [p for p in falso.pedidos if p.method != "GET"]


def com_cookie(**extra):
    return {"Cookie": f"{COOKIE}={cookie_valido()}", **extra}


def test_rotas_de_raiz_sem_cookie_ou_com_cookie_falso_401(ed):
    cliente, _, vistos = ed
    assert cliente.get("/api/projects").status_code == 401
    assert "www-authenticate" not in cliente.get("/api/projects").headers
    falso = cookie_valido().replace("orna", "beta")
    assert cliente.get("/assets/x.js", headers={"Cookie": f"{COOKIE}={falso}"}).status_code == 401
    assert cliente.get("/api/projects", auth=OK).status_code == 401  # a senha sozinha não basta: precisa do cookie
    assert cliente.get("/api/projects", headers=AUTH).status_code == 401  # nem o token da central
    vencido = cookie_valido(criado=time.time() - 5 * 3600)
    assert cliente.get("/favicon.svg", headers={"Cookie": f"{COOKIE}={vencido}"}).status_code == 401
    assert cliente.put("/api/projects/public/files/a.html", content=b"x").status_code == 401
    assert vistos == []


def test_repasse_vai_para_a_sessao_do_cookie_com_a_chave_e_sem_cookie(ed):
    cliente, _, vistos = ed
    r = cliente.get("/api/projects/public/files/index.html?optional=1", headers=com_cookie(), auth=OK)
    assert r.status_code == 200 and r.json() == {"ok": True}
    pedido = vistos[-1]
    assert pedido.url.path == f"/editor/{SID}/api/projects/public/files/index.html"
    assert pedido.url.query == b"optional=1"
    assert pedido.headers["x-editor-chave"] == CHAVE
    assert "cookie" not in pedido.headers and "authorization" not in pedido.headers
    assert r.headers["cache-control"] == "private, no-store"
    assert "set-cookie" not in r.headers  # o Studio não grava cookie no domínio da central
    assert "access-control-allow-origin" not in r.headers  # nem libera leitura para outro site


def test_chave_forjada_pelo_navegador_nao_passa(ed):
    cliente, _, vistos = ed
    cliente.get("/api/projects", headers=com_cookie(**{"X-Editor-Chave": "forjada"}))
    assert vistos[-1].headers.get_list("x-editor-chave") == [CHAVE]


def test_corpo_e_metodo_vao_junto(ed):
    cliente, _, vistos = ed
    r = cliente.put("/api/projects/public/files/a.html", content=b"abc", headers=com_cookie(**{"If-Match": "v1"}))
    assert r.status_code == 200
    assert vistos[-1].method == "PUT" and vistos[-1].content == b"abc" and vistos[-1].headers["if-match"] == "v1"


def test_assets_ficam_em_cache_so_no_navegador(ed):
    cliente, _, _ = ed
    r = cliente.get("/assets/index-x.js", headers=com_cookie())
    assert r.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert cliente.get("/icons/a.svg", headers=com_cookie()).headers["cache-control"] == "private, no-store"
    assert cliente.get("/favicon.svg", headers=com_cookie()).status_code == 200


@pytest.mark.parametrize("cab", [{"Origin": "https://malicioso.cubosuite.com.br"}, {"Sec-Fetch-Site": "same-site"},
                                 {"Sec-Fetch-Site": "cross-site"}, {"Origin": "null"}])
def test_outra_origem_403(ed, cab):
    cliente, _, vistos = ed
    r = cliente.put("/api/projects/public/files/x.html", content=b"x", headers=com_cookie(**cab))
    assert r.status_code == 403 and vistos == []


@pytest.mark.parametrize("caminho", ["/api/projects/public/files/%2e%2e/%2e%2e/x", "/api/%2e%2e/%2e%2e/editor",
                                     "/api/%2E%2E/x", "/api/a%3Fx=1", "/api/a%23b", "/api//x", "/api/a%5cb",
                                     "/api/a%00b", "/assets/%2e/x.js", "/api/a/%2e%2e"])
def test_caminho_estranho_400(ed, caminho):
    """Um ".." decodificado levaria o pedido, já com a chave, para outra sessão ou para o controle do motor."""
    cliente, _, vistos = ed
    r = cliente.get(caminho, headers=com_cookie())
    assert r.status_code == 400 and vistos == []


def test_caminho_valido():
    from studio_api.painel.editor import caminho_valido
    assert caminho_valido("/api/projects/public/files/compositions/intro.html")
    assert caminho_valido("/api/projects/public/preview/cam video.mp4") and caminho_valido("/assets/")
    for ruim in ["/api/../x", "/api/./x", "/api//x", "/api/a%2Fb", "/api/a?b", "/api/a#b",
                 "/api/a" + chr(92) + "b", "/api/a" + chr(0) + "b", "/api/a" + chr(10) + "b", "api/x",
                 "/api/..", "/api/."]:
        assert not caminho_valido(ruim), ruim


def test_corpo_grande_413(ed):
    cliente, _, vistos = ed
    r = cliente.post("/api/projects/public/upload", content=b"x" * (1024 * 1024 + 1), headers=com_cookie())
    assert r.status_code == 413 and vistos == []


def test_corpo_grande_sem_tamanho_413(ed):
    cliente, _, vistos = ed

    def pedacos():
        for _ in range(5):
            yield b"x" * (300 * 1024)

    r = cliente.post("/api/projects/public/upload", content=pedacos(), headers=com_cookie())
    assert r.status_code == 413 and vistos == []


def test_sessao_que_fechou_410(ed):
    cliente, _, _ = ed
    outro = assinar(CHAVE_COOKIE, SessaoCookie("b" * 32, "orna", "p1"), int(time.time()))
    r = cliente.get("/api/projects", headers={"Cookie": f"{COOKIE}={outro}"})
    assert r.status_code == 410 and "abra de novo pelo painel" in r.json()["error"]


def test_sse_passa(ed):
    cliente, _, _ = ed
    r = cliente.get("/api/events", headers=com_cookie())
    assert r.headers["content-type"].startswith("text/event-stream") and b"event: x" in r.content
    assert r.headers["cache-control"] == "private, no-store"


def test_nenhuma_outra_rota_da_central_cai_nas_rotas_de_raiz(ed):
    cliente, _, _ = ed
    from studio_api.painel.editor import eh_rota_do_editor
    caminhos = [getattr(r, "path", "") for r in cliente.app.routes]
    estranhas = [c for c in caminhos if eh_rota_do_editor(c.split("{")[0]) and c not in
                 ("/api/{resto:path}", "/assets/{resto:path}", "/icons/{resto:path}", "/favicon.svg")]
    assert estranhas == []


def test_ligar_o_editor_nao_muda_as_rotas_da_central(ed, painel):
    """Com o editor ligado, as rotas que já existiam continuam as mesmas e respondem igual."""
    ligado, _, _ = ed

    def rotas(cliente):
        return {(getattr(r, "path", ""), frozenset(getattr(r, "methods", None) or ())) for r in cliente.app.routes}

    novas = rotas(ligado) - rotas(painel)
    assert rotas(painel) <= rotas(ligado)
    assert {p for p, _ in novas} == {"/api/{resto:path}", "/assets/{resto:path}", "/icons/{resto:path}",
                                     "/favicon.svg", "/painel/c/{cliente}/editor", "/painel/editor/",
                                     "/painel/editor/fechar"}
    for metodo, caminho, auth, cab in [("GET", "/saude", None, {}), ("GET", "/jobs/x", None, {}),
                                       ("POST", "/jobs", None, {}), ("GET", "/estado", None, {}),
                                       ("GET", "/arquivos/entrada/podcast.mp4", None, {}),
                                       ("GET", "/arquivos/entrada/podcast.mp4", None, AUTH),
                                       ("GET", "/capacidades", None, {}), ("GET", "/painel/clientes", None, {}),
                                       ("GET", "/painel/clientes", OK, {}), ("GET", "/apix", None, {}),
                                       ("GET", "/e/x/0", None, {}),
                                       ("GET", "/revisao?cliente=orna", None, AUTH)]:
        a = painel.request(metodo, caminho, auth=auth, headers=cab)
        b = ligado.request(metodo, caminho, auth=auth, headers=cab)
        # o seletor de cliente da casca leva o CSRF, que é sorteado a cada painel montado
        sem_csrf = (lambda c: re.sub(rb'name="csrf" value="[0-9a-f]{64}"', b'name="csrf" value=""', c))
        assert (a.status_code, sem_csrf(a.content)) == (b.status_code, sem_csrf(b.content)), caminho
    # "/api" sozinho (não era rota) vira o redirecionamento padrão para "/api/", que também pede o cookie
    assert ligado.get("/api").status_code == 401


def test_entrada_exige_senha_e_cookie(ed):
    cliente, _, vistos = ed
    assert cliente.get("/painel/editor/", headers=com_cookie()).status_code == 401
    sem_cookie = cliente.get("/painel/editor/", auth=OK, follow_redirects=False)
    assert sem_cookie.status_code == 303 and sem_cookie.headers["location"] == "/painel/clientes"
    assert vistos == []
    r = cliente.get("/painel/editor/", auth=OK, headers=com_cookie())
    assert r.status_code == 200 and "studio" in r.text
    assert r.headers["content-security-policy"] == "frame-ancestors 'self'"
    assert r.headers["cache-control"] == "private, no-store"
    assert vistos[-1].url.path == f"/editor/{SID}/"


def test_entrada_digitada_ou_recarregada_abre_mas_de_outro_site_nao(ed):
    cliente, _, _ = ed
    assert cliente.get("/painel/editor/", auth=OK, headers=com_cookie(**{"Sec-Fetch-Site": "none"})).status_code == 200
    r = cliente.get("/painel/editor/", auth=OK, headers=com_cookie(**{"Sec-Fetch-Site": "cross-site"}))
    assert r.status_code == 403
    # nas rotas de raiz, só a própria página do Studio (same-origin)
    assert cliente.get("/api/projects", headers=com_cookie(**{"Sec-Fetch-Site": "none"})).status_code == 403


def test_fechar_pelo_cartao(ed):
    cliente, falso, _ = ed
    falso.sessoes = [{"id": SID, "cliente": "orna", "projeto": "p1"}]
    html = cliente.get("/painel/c/orna", auth=OK).text
    assert "fechar Studio" in cartao(html, "p1")
    r = cliente.post("/painel/editor/fechar", data={"csrf": csrf_de(cliente), "cliente": "orna", "projeto": "p1"},
                     auth=OK, headers=com_cookie(), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/painel/c/orna#projeto-p1"
    assert f'{COOKIE}=""' in r.headers["set-cookie"] or "Max-Age=0" in r.headers["set-cookie"]
    assert falso.sessoes == []


def test_fechar_exige_senha_csrf_e_nome_valido(ed):
    cliente, falso, _ = ed
    falso.sessoes = [{"id": SID, "cliente": "orna", "projeto": "p1"}]
    dados = {"cliente": "orna", "projeto": "p1"}
    assert cliente.post("/painel/editor/fechar", data={**dados, "csrf": csrf_de(cliente)}).status_code == 401
    assert cliente.post("/painel/editor/fechar", data={**dados, "csrf": "0" * 64}, auth=OK).status_code == 403
    r = cliente.post("/painel/editor/fechar", data={"cliente": "../x", "projeto": "p1", "csrf": csrf_de(cliente)},
                     auth=OK)
    assert r.status_code == 400 and posts(falso) == [] and len(falso.sessoes) == 1


def test_job_de_video_com_studio_aberto_409(ed):
    cliente, falso, _ = ed
    falso.sessoes = [{"id": SID, "cliente": "orna", "projeto": "p1"}]
    r = cliente.post("/jobs", json={"capacidade": "videos-build", "parametros": {"cliente": "orna", "projeto": "p1"}},
                     headers=AUTH)
    assert r.status_code == 409 and r.json()["codigo"] == "PROJETO_OCUPADO" and "Studio" in r.json()["mensagem"]
    outro = cliente.post("/jobs", json={"capacidade": "videos-build", "parametros": {"cliente": "orna", "projeto": "p9"}},
                         headers=AUTH)
    assert outro.status_code == 202
    falso.sessoes = []
    depois = cliente.post("/jobs", json={"capacidade": "videos-build", "parametros": {"cliente": "orna", "projeto": "p1"}},
                          headers=AUTH)
    assert depois.status_code == 202


def test_abrir_segura_a_trava_dos_jobs(ed):
    """Abrir e criar videos-* usam a mesma trava: um job não entra entre a checagem e o Studio subir."""
    cliente, falso, _ = ed
    trava = cliente.app.state.trava_projetos
    vistos = []
    falso.ao_abrir = lambda: vistos.append(trava.locked())
    r = cliente.post("/painel/c/orna/editor", data={"projeto": "p1", "csrf": csrf_de(cliente)}, auth=OK,
                     follow_redirects=False)
    assert r.status_code == 303 and vistos == [True] and not trava.locked()


class MotorComStudioAberto(MotorEditorFalso):
    def responder(self, req):
        if req.method == "POST" and req.url.path == "/jobs":
            return httpx.Response(409, json={"codigo": "EDITOR_ABERTO",
                                             "mensagem": "o projeto está aberto no Studio; feche pelo painel"})
        return super().responder(req)


@pytest.mark.parametrize("pesada", [False, True])
def test_motor_recusa_job_com_studio_aberto_mensagem_legivel(montar, pesada):
    falso = MotorComStudioAberto()
    falso.capacidades = [cap("videos-build", pesada=pesada)]
    cliente, _ = montar(falso, fila=pesada)
    r = cliente.post("/jobs", json={"capacidade": "videos-build", "parametros": {"cliente": "orna", "projeto": "p1"}},
                     headers=AUTH)
    if pesada:  # na fila: o despacho falha e o job vira erro com a mensagem
        st = cliente.get(f"/jobs/{r.json()['id']}", headers=AUTH).json()
        assert st["status"] == "erro"
        texto = json.dumps(st, ensure_ascii=False)
    else:
        assert r.status_code == 409 and r.json()["codigo"] == "PROJETO_OCUPADO"
        texto = r.json()["mensagem"]
    assert "projeto aberto no Studio; feche o Studio e tente de novo" in texto and "Client error" not in texto



def test_caminho_do_servidor_nao_sai_na_lista_de_projetos(ed):
    cliente, _, _ = ed
    r = cliente.get("/api/projects", headers=com_cookie())
    assert r.status_code == 200 and r.json() == {"projects": [{"id": "public", "title": "public"}]}
    assert "/studio/" not in r.text and r.headers["cache-control"] == "private, no-store"
    r = cliente.get("/api/projects/public", headers=com_cookie())
    assert r.json() == {"id": "public", "title": "public", "files": ["index.html"], "compositions": ["index.html"]}
    assert "content-encoding" not in r.headers and int(r.headers["content-length"]) == len(r.content)
    # os outros caminhos seguem em streaming, sem mexer no corpo
    assert cliente.get("/api/projects/public/files/dir.json", headers=com_cookie()).json() == {"dir": "fica"}
