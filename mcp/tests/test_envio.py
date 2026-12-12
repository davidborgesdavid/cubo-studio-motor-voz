import asyncio
import json

import httpx
import pytest

from conftest import HOST, TOKEN_JOAO
from studio_mcp.acesso import Acesso
from studio_mcp.central import Central, ErroEstudio


def _json(resultado):
    return json.loads(resultado["content"][0]["text"])


def test_exigir_cliente(cfg):
    a = Acesso(cfg.clientes, 5)
    a.exigir_cliente("hermes-david", "acme")
    for cliente in ("ldelinda", "../acme", "", "ACME", "acme\n"):
        with pytest.raises(ErroEstudio, match="NAO_ENCONTRADO"):
            a.exigir_cliente("hermes-david", cliente)


def test_central_envio_criar_ler_repassar(central):
    c = Central("http://api:8000", "v" * 40, httpx.MockTransport(central))

    async def fluxo():
        env = await c.criar_envio({"quem": "hermes-david", "cliente": "acme", "nome": "a.mov", "tipo": "bruto",
                                   "tamanho": 25, "sha256": "a" * 64})
        lido = await c.ler_envio(env["id"], "hermes-david")

        async def corpo():
            yield b"0123456789"
        status, resp = await c.repassar("PUT", f"/envios/{env['id']}/partes/0", content=corpo())
        nao = await c.repassar("POST", f"/envios/{'z' * 32}/concluir")
        trazido = await c.trazer_envio({"quem": "hermes-david", "cliente": "acme", "nome": "b.mov", "tipo": "bruto",
                                        "url": "https://x"})
        return env, lido, status, resp, nao, trazido
    env, lido, status, resp, nao, trazido = asyncio.run(fluxo())
    assert lido["id"] == env["id"] and (status, resp["bytes"]) == (200, 10)
    assert central.partes[(env["id"], 0)] == b"0123456789"
    assert nao[0] == 404 and nao[1]["codigo"] == "NAO_ENCONTRADO"
    assert trazido["estado"] == "baixando"
    with pytest.raises(ErroEstudio, match="NAO_ENCONTRADO"):
        asyncio.run(c.ler_envio(env["id"], "outro"))


ARQ = {"cliente": "acme", "nome": "Reel Abril.mov", "tipo": "bruto", "tamanho": 25, "sha256": "A" * 64}


def test_enviar_arquivo_devolve_urls_partes_e_instrucoes(montar, central):
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("enviar_arquivo", ARQ))
    eid = r["envio_id"]
    assert r["url_parte"] == f"https://studio-mcp.cubosuite.com.br/e/{eid}/{{n}}"
    assert r["url_concluir"] == f"https://studio-mcp.cubosuite.com.br/e/{eid}/concluir"
    assert (r["partes"], r["parte_bytes"]) == (3, 10)
    assert "requests.put" in r["instrucoes"] and "curl" in r["instrucoes"] and "resultado_envio" in r["instrucoes"]
    assert central.envios[eid]["quem"] == "hermes-david" and central.envios[eid]["sha256"] == "a" * 64


def test_enviar_arquivo_recusas(montar, central):
    _, s = montar()
    s.iniciar()
    for args, codigo in (({**ARQ, "cliente": "ldelinda"}, "NAO_ENCONTRADO"), ({**ARQ, "tipo": "video"}, "ENTRADA_INVALIDA"),
                         ({**ARQ, "sha256": "xyz"}, "ENTRADA_INVALIDA"), ({**ARQ, "tamanho": 0}, "ENTRADA_INVALIDA")):
        r = s.chamar("enviar_arquivo", args)
        assert r["isError"] and codigo in r["content"][0]["text"], args
    _, joao = montar(TOKEN_JOAO)
    joao.iniciar()
    r = joao.chamar("enviar_arquivo", ARQ)
    assert r["isError"] and "PROIBIDO" in r["content"][0]["text"]
    assert central.envios == {}


def test_resultado_envio(montar, central):
    _, s = montar()
    s.iniciar()
    eid = _json(s.chamar("enviar_arquivo", ARQ))["envio_id"]
    r = _json(s.chamar("resultado_envio", {"envio_id": eid, "esperar_s": 0}))
    assert r["estado"] == "aberto" and "faltam partes" in r["aviso"]
    central.envios[eid] |= {"estado": "juntando"}
    assert "ainda" in _json(s.chamar("resultado_envio", {"envio_id": eid, "esperar_s": 0}))["aviso"]
    central.envios[eid] |= {"estado": "concluido", "nome_final": "acme-reel-abril.mov", "destino": "brutos/acme-reel-abril.mov",
                            "reaproveitado": False}
    r = _json(s.chamar("resultado_envio", {"envio_id": eid}))
    assert (r["estado"], r["nome_final"]) == ("concluido", "acme-reel-abril.mov")
    assert 'produzir(cliente="acme", fonte="acme-reel-abril.mov")' in r["proximo"]
    central.envios[eid]["quem"] = "hermes-joao"
    r = s.chamar("resultado_envio", {"envio_id": eid})
    assert r["isError"] and "NAO_ENCONTRADO" in r["content"][0]["text"]
    r = s.chamar("resultado_envio", {"envio_id": "../x"})
    assert r["isError"] and "NAO_ENCONTRADO" in r["content"][0]["text"]


def test_trazer_arquivo(montar, central):
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("trazer_arquivo", {"cliente": "acme", "nome": "reel.mov", "tipo": "bruto",
                                          "url": "https://drive.google.com/uc?id=1"}))
    assert central.envios[r["envio_id"]]["url"] == "https://drive.google.com/uc?id=1"
    assert "resultado_envio" in r["aviso"]
    r = s.chamar("trazer_arquivo", {"cliente": "acme", "nome": "reel.mov", "tipo": "bruto", "url": "http://x/a"})
    assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"]


def test_envio_conta_no_limite_por_hora(montar, central):
    _, s = montar()
    s.iniciar()
    for _ in range(5):  # cfg: jobs_por_hora=5
        assert not s.chamar("enviar_arquivo", ARQ).get("isError")
    r = s.chamar("enviar_arquivo", ARQ)
    assert r["isError"] and "LIMITE" in r["content"][0]["text"]


def test_partes_publicas_vao_para_a_central_sem_token(montar, central):
    http, s = montar()
    s.iniciar()
    eid = _json(s.chamar("enviar_arquivo", ARQ))["envio_id"]
    r = http.put(f"/e/{eid}/0", content=b"0123456789", headers={"Host": HOST})
    assert r.status_code == 200 and r.json()["bytes"] == 10
    assert central.partes[(eid, 0)] == b"0123456789"
    assert ("PUT", f"/envios/{eid}/partes/0") in central.recebidos
    r = http.post(f"/e/{eid}/concluir", headers={"Host": HOST})
    assert r.status_code == 202 and r.json()["estado"] == "juntando"


def test_partes_publicas_recusas(montar, central, monkeypatch):
    import studio_mcp.servidor as srv
    http, _ = montar()
    assert http.put("/e/curto/0", content=b"x", headers={"Host": HOST}).status_code == 404
    assert http.put(f"/e/{'z' * 32}/0", content=b"x", headers={"Host": HOST}).status_code == 404  # a central não tem
    assert http.put(f"/e/{'z' * 32}/x", content=b"x", headers={"Host": HOST}).status_code == 404
    monkeypatch.setattr(srv, "PARTE_MAX_BYTES", 5)
    r = http.put(f"/e/{'z' * 32}/0", content=b"123456", headers={"Host": HOST})
    assert r.status_code == 413 and r.json()["codigo"] == "PARTE_GRANDE"
    assert http.get(f"/e/{'z' * 32}/0", headers={"Host": HOST}).status_code == 405


def test_instrucoes_pedem_link_direto(montar):
    http, s = montar()
    texto = s.iniciar()["result"]["instructions"]
    hermes = http.get("/hermes", headers={"Host": HOST}).text
    s.chamar("meus_clientes")
    ferramentas = {f["name"]: f for f in s.corpo(s.pedir("tools/list"))["result"]["tools"]}
    for onde in (texto, hermes, ferramentas["trazer_arquivo"]["description"]):
        assert "direto para o arquivo" in onde


@pytest.mark.parametrize("situacao,status,codigo", [
    (httpx.Response(404, json={"codigo": "NAO_ENCONTRADO", "mensagem": "envio não encontrado"}), 404, "NAO_ENCONTRADO"),
    (httpx.Response(200, json={"estado": "juntando"}), 409, "ENVIO_FECHADO"),
    (httpx.Response(200, json={"estado": "aberto"}), 502, "MOTOR_INDISPONIVEL"),
])
def test_parte_cortada_pela_central_vira_o_codigo_certo(situacao, status, codigo):
    """A central responde 404/409 sem ler a parte e fecha a conexão: o httpx vê erro de escrita, não a resposta."""
    def rota(req):
        if req.method == "PUT":
            raise httpx.WriteError("conexão fechada no meio do corpo")
        assert req.url.path == f"/envios/{'z' * 32}/situacao"
        return situacao
    c = Central("http://api:8000", "v" * 40, httpx.MockTransport(rota))

    async def corpo():
        yield b"x" * 10
    st, resp = asyncio.run(c.repassar("PUT", f"/envios/{'z' * 32}/partes/0", content=corpo(), envio_id="z" * 32))
    assert (st, resp["codigo"]) == (status, codigo)


def test_instrucoes_do_envio_portateis_e_com_os_codigos(montar):
    from studio_mcp.ferramentas.envio import instrucoes_envio
    env = {"id": "e" * 32, "partes": 3, "parte_bytes": 52428800, "expira_em": "x"}
    texto = instrucoes_envio(env, "https://h/e/" + "e" * 32 + "/{n}", "https://h/e/" + "e" * 32 + "/concluir")
    assert "split" not in texto  # o split do macOS não tem -d
    assert 'dd if="<arquivo>" bs=52428800 skip="$n" count=1' in texto and "seq 0 2" in texto
    assert "404" in texto and "enviar_arquivo de novo" in texto


def test_instrucoes_perguntam_o_cliente_antes_do_envio(montar):
    http, s = montar()
    texto = s.iniciar()["result"]["instructions"]
    hermes = http.get("/hermes", headers={"Host": HOST}).text
    for onde in (texto, hermes):
        pergunta, envio = onde.index("ergunte o cliente"), onde.index("enviar_arquivo(cliente")
        assert pergunta < envio
