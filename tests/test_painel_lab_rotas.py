"""Laboratório de vozes: rotas do painel (senha, CSRF, X-Painel, jobs com origem painel, saídas com Range)."""
import asyncio
import json
import re

import pytest
from falsos import AUTH, MotorFalso, cap
from test_painel import HASH, OK, painel  # noqa: F401

from studio_api.arquivos import GrandeDemais, gravar_limitado


async def _pedacos(*partes):
    for p in partes:
        yield p


def test_gravar_limitado(tmp_path):
    alvo = tmp_path / "sub" / "a.wav"
    assert asyncio.run(gravar_limitado(alvo, _pedacos(b"ab", b"cd"), 10)) == 4
    assert alvo.read_bytes() == b"abcd"
    with pytest.raises(GrandeDemais):
        asyncio.run(gravar_limitado(tmp_path / "b.wav", _pedacos(b"abcdef", b"ghijkl"), 10))
    assert not (tmp_path / "b.wav").exists() and not list(tmp_path.glob(".b.wav.*"))


def test_put_arquivos_recusa_a_pasta_do_laboratorio(montar):
    """trabalho/painel-lab/ é só da rota do painel (como trabalho/revisao/ e trabalho/envios/)."""
    cliente, _ = montar()
    r = cliente.put("/arquivos/trabalho/painel-lab/x.wav", content=b"RIFF", headers=AUTH)
    assert r.status_code == 403 and r.json()["codigo"] == "PROIBIDO"


def test_conferir_binario():
    from starlette.requests import Request

    from studio_api.painel.protecao import FormularioRecusado, conferir_binario

    def pedido(**cab):
        cabecalhos = [(k.lower().encode(), v.encode()) for k, v in cab.items()]
        return Request({"type": "http", "method": "POST", "path": "/", "headers": cabecalhos, "query_string": b""})

    ok = {"x-painel": "fetch", "x-csrf": "t" * 64, "host": "studio-api", "content-length": "10"}
    conferir_binario(pedido(**ok), "t" * 64, maximo=100)
    for cab, status in [({**ok, "x-csrf": "errado"}, 403), ({**ok, "x-painel": ""}, 400),
                        ({**ok, "origin": "https://outro.site"}, 403), ({**ok, "content-length": "101"}, 413)]:
        with pytest.raises(FormularioRecusado) as recusa:
            conferir_binario(pedido(**cab), "t" * 64, maximo=100)
        assert recusa.value.status == status, cab


FORM = {"content-type": "application/x-www-form-urlencoded"}
FETCH = {**FORM, "x-painel": "fetch"}
CAPS = [cap("falar", vram_mb=0), cap("listar-vozes", pesada=False), cap("desenhar-voz", vram_mb=0),
        cap("clonar-voz", vram_mb=0), cap("gerenciar-voz", pesada=False)]


@pytest.fixture
def motor():
    return MotorFalso("motor-voz", "http://motor-voz:8000", CAPS)


@pytest.fixture
def lab(painel, montar, motor):  # noqa: F811
    # com fila, como em produção: jobs pesados (falar, desenhar, clonar) entram na fila; leves vão direto
    cliente, _ = montar(motor, painel_senha_sha256=HASH, fila=True, fila_rodada_min_s=0)
    return cliente


def token(lab):
    return re.search(r'data-csrf="([0-9a-f]+)"', lab.get("/painel/vozes/lab", auth=OK).text).group(1)


def acao(lab, cabecalhos=FETCH, **campos):
    return lab.post("/painel/vozes/lab/acao", data=campos, headers=cabecalhos, auth=OK)


def jobs_criados(root):
    return [json.loads((p / "job.json").read_text(encoding="utf-8"))
            for p in sorted((root / "trabalho").glob("j_*")) if (p / "job.json").is_file()]


def test_acao_pede_senha_fetch_e_csrf(lab, root):
    assert lab.post("/painel/vozes/lab/acao", data={"acao": "listar"}, headers=FETCH).status_code == 401
    assert acao(lab, cabecalhos=FORM, csrf=token(lab), acao="listar").status_code == 400
    assert acao(lab, csrf="errado", acao="listar").status_code == 403
    assert acao(lab, cabecalhos={**FETCH, "origin": "https://outro.site"}, csrf=token(lab), acao="listar").status_code == 403
    assert jobs_criados(root) == []


def test_listar_cria_job_do_painel(lab, root, motor):
    r = acao(lab, csrf=token(lab), acao="listar", cliente="orna")
    assert r.status_code == 202 and r.json()["ok"] and len(r.json()["jobs"]) == 1
    [job] = jobs_criados(root)
    assert job["capacidade"] == "listar-vozes" and job["origem"] == "painel" and job["parametros"] == {"cliente": "orna"}
    assert motor.jobs_recebidos


def test_falar_com_variacoes_cria_um_job_por_semente(lab, root):
    r = acao(lab, csrf=token(lab), acao="falar", voz="Doce", texto="Oi.", semente="10", variacoes="3")
    assert r.status_code == 202 and len(r.json()["jobs"]) == 3
    assert sorted(j["parametros"]["semente"] for j in jobs_criados(root)) == [10, 11, 12]


def test_pedido_invalido_nao_cria_nada(lab, root):
    r = acao(lab, csrf=token(lab), acao="gerenciar", operacao="apagar_versao", voz="Doce", versao="v1",
             confirmacao="doce")
    assert r.status_code == 400 and "digite o nome" in r.json()["mensagem"]
    assert jobs_criados(root) == []


def test_roteiro_de_50_mil_caracteres_passa_pelo_formulario(lab, root):
    r = acao(lab, csrf=token(lab), acao="roteiro", voz="Doce", texto="é" * 50_000)
    assert r.status_code == 202, r.text
    assert len(jobs_criados(root)[0]["parametros"]["texto"]) == 50_000
    r = acao(lab, csrf=token(lab), acao="roteiro", voz="Doce", texto="a" * 50_001)
    assert r.status_code == 400 and "50.000" in r.json()["mensagem"]


def test_clone_de_previa_leva_a_entrada_e_so_de_job_do_painel(lab, root):
    jid = "j_20261210_100000_aaaa"
    p = root / "trabalho" / jid / "saida"
    p.mkdir(parents=True)
    (p / "fala.mp3").write_bytes(b"ID3")
    (p.parent / "job.json").write_text(json.dumps({"id": jid, "capacidade": "falar", "origem": "mcp"}))
    campos = {"acao": "salvar", "modo": "nova", "origem": "previa", "nome": "Nova", "dono_novo": "orna",
              "consentimento": "1", "amostra": f"trabalho/{jid}/saida/fala.mp3", "transcricao": "Oi."}
    assert acao(lab, csrf=token(lab), **campos).status_code == 400     # job do MCP: não é do laboratório
    (p.parent / "job.json").write_text(json.dumps({"id": jid, "capacidade": "falar", "origem": "painel"}))
    assert acao(lab, csrf=token(lab), **campos).status_code == 202
    clone = next(j for j in jobs_criados(root) if j["capacidade"] == "clonar-voz")
    assert clone["entradas"] == [f"trabalho/{jid}/saida/fala.mp3"] and clone["parametros"]["consentimento"] is True


def test_motor_ocupado_repassa_codigo_e_detalhes(painel, montar, root):  # noqa: F811
    """409 OCUPADO do motor chega à tela com codigo e detalhes.tentar_em_s (a tela tenta de novo sozinha)."""
    ocupado = MotorFalso("motor-voz", "http://motor-voz:8000", CAPS, aceita_jobs=False)
    lab, _ = montar(ocupado, painel_senha_sha256=HASH, fila=True, fila_rodada_min_s=0)
    r = acao(lab, csrf=token(lab), acao="listar", cliente="orna")       # listar-vozes é leve: vai direto ao motor
    assert r.status_code == 409 and r.json()["codigo"] == "OCUPADO" and not r.json()["ok"]
    assert r.json()["detalhes"]["tentar_em_s"] > 0 and r.json()["jobs"] == []
    assert jobs_criados(root) == []


def test_variacao_que_falha_devolve_os_jobs_ja_criados(painel, montar, motor, root):  # noqa: F811
    lab, _ = montar(motor, painel_senha_sha256=HASH)   # sem fila: a 2ª variação pesada esbarra na 1ª (409 OCUPADO)
    r = acao(lab, csrf=token(lab), acao="falar", voz="Doce", texto="Oi.", semente="10", variacoes="3")
    assert r.status_code == 409 and r.json()["codigo"] == "OCUPADO"
    assert len(r.json()["jobs"]) == 1 and [j["id"] for j in jobs_criados(root)] == r.json()["jobs"]


def _job_pronto(root, jid, origem="painel", capacidade="falar", status="concluido"):
    p = root / "trabalho" / jid
    (p / "saida").mkdir(parents=True)
    (p / "job.json").write_text(json.dumps({"id": jid, "capacidade": capacidade, "motor": "motor-voz",
                                            **({"origem": origem} if origem else {})}))
    (p / "status.json").write_text(json.dumps({"id": jid, "capacidade": capacidade, "motor": "motor-voz",
                                               "status": status, "progresso": 1.0, "etapa": "", "erro": None,
                                               "saidas": [f"trabalho/{jid}/saida/fala.mp3"]}))
    (p / "saida" / "fala.mp3").write_bytes(b"0123456789")
    (p / "saida" / "fala.json").write_text(json.dumps({"texto_falado": "oi", "versao": "v2"}))
    return p


def test_estado_do_job_so_do_painel(lab, root):
    _job_pronto(root, "j_20261210_100000_aaaa")
    _job_pronto(root, "j_20261210_100000_bbbb", origem="mcp")
    e = lab.get("/painel/vozes/lab/job/j_20261210_100000_aaaa", auth=OK).json()
    assert e["estado"] == "concluido" and e["resultado"]["versao"] == "v2"
    assert e["audios"][0]["url"] == "/painel/vozes/lab/saida/j_20261210_100000_aaaa/fala.mp3"
    for jid in ("j_20261210_100000_bbbb", "j_20261210_100000_ffff", "nao-e-id"):
        assert lab.get(f"/painel/vozes/lab/job/{jid}", auth=OK).status_code == 404, jid
    assert lab.get("/painel/vozes/lab/job/j_20261210_100000_aaaa").status_code == 401


def enviar(lab, conteudo, nome="minha voz.wav", **cab):
    cabecalhos = {"x-painel": "fetch", "x-csrf": token(lab), "content-type": "application/octet-stream", **cab}
    return lab.post(f"/painel/vozes/lab/amostra?nome={nome}", content=conteudo, headers=cabecalhos, auth=OK)


def test_amostra_vai_para_trabalho_painel_lab(lab, root):
    r = enviar(lab, b"RIFF1234")
    assert r.status_code == 200, r.text
    entrada = r.json()["entrada"]
    assert re.fullmatch(r"trabalho/painel-lab/\d{8}_\d{6}_[0-9a-f]{8}\.wav", entrada)
    assert (root / entrada).read_bytes() == b"RIFF1234"
    r = acao(lab, csrf=token(lab), acao="salvar", modo="nova", origem="amostra", nome="Clone", dono_novo="orna",
             consentimento="1", amostra=entrada)
    assert r.status_code == 202
    assert next(j for j in jobs_criados(root) if j["capacidade"] == "clonar-voz")["entradas"] == [entrada]


def test_amostra_recusada(lab, root, monkeypatch):
    from studio_api.painel import laboratorio
    assert enviar(lab, b"x", nome="virus.exe").status_code == 400
    assert enviar(lab, b"x", **{"x-csrf": "errado"}).status_code == 403
    assert lab.post("/painel/vozes/lab/amostra?nome=a.wav", content=b"x",
                    headers={"x-painel": "fetch", "x-csrf": token(lab)}).status_code == 401
    monkeypatch.setattr(laboratorio, "MAX_AMOSTRA_BYTES", 4)
    assert enviar(lab, b"12345").status_code == 413
    assert not list((root / "trabalho" / "painel-lab").glob("*.wav"))


def test_saida_do_painel_com_range_e_download(lab, root):
    _job_pronto(root, "j_20261210_100000_aaaa")
    url = "/painel/vozes/lab/saida/j_20261210_100000_aaaa/fala.mp3"
    assert lab.get(url, auth=OK).content == b"0123456789"
    r = lab.get(url, auth=OK, headers={"Range": "bytes=2-4"})
    assert r.status_code == 206 and r.content == b"234"
    baixar = lab.get(url + "?baixar=1", auth=OK)
    assert baixar.headers["content-disposition"].startswith("attachment")
    assert lab.get(url).status_code == 401


def test_saida_so_de_job_do_painel_e_so_audio(lab, root):
    _job_pronto(root, "j_20261210_100000_bbbb", origem="mcp")
    _job_pronto(root, "j_20261210_100000_aaaa")
    for url in ["/painel/vozes/lab/saida/j_20261210_100000_bbbb/fala.mp3",     # job do MCP
                "/painel/vozes/lab/saida/j_20261210_100000_aaaa/fala.json",    # não é áudio
                "/painel/vozes/lab/saida/j_20261210_100000_aaaa/..%2Fjob.json",
                "/painel/vozes/lab/saida/nao-e-id/fala.mp3"]:
        assert lab.get(url, auth=OK).status_code == 404, url


def test_amostra_do_laboratorio_so_vira_entrada_de_job_do_painel(lab, root, motor):
    """trabalho/painel-lab/ é do laboratório: o POST /jobs (qualquer token) não usa essas amostras como entrada."""
    amostra = root / "trabalho" / "painel-lab" / "20261210_101500_0a1b2c3d.wav"
    amostra.parent.mkdir(parents=True)
    amostra.write_bytes(b"RIFF")
    corpo = {"capacidade": "clonar-voz", "parametros": {"nome": "X", "cliente": "orna", "consentimento": True},
             "entradas": ["trabalho/painel-lab/20261210_101500_0a1b2c3d.wav"]}
    r = lab.post("/jobs", headers=AUTH, json=corpo)
    assert r.status_code == 403 and r.json()["codigo"] == "PROIBIDO", r.text
    assert jobs_criados(root) == []
