"""Central: marca e cota nos jobs, extras do GET /jobs/{id}, /historico e a limpeza."""
import json

import pytest

from falsos import AUTH, MotorFalso, cap, definir_status

TOKEN_MCP = "m" * 40
MCP = {"Authorization": f"Bearer {TOKEN_MCP}"}


@pytest.fixture
def motor():
    return MotorFalso("motor-voz", "http://motor-voz:8000", [cap("falar", pesada=False), cap("transcrever", pesada=False)])


def falar(cliente, marca="orna", headers=AUTH):
    return cliente.post("/jobs", headers=headers, json={"capacidade": "falar", "parametros": {
        "texto": "oi", "pronuncia_cliente": marca}})


def test_job_de_fala_ganha_a_marca_e_conta_na_cota(montar, motor, root):
    cliente, _ = montar(motor, cota_padrao=2, max_leves=10)  # o teste é da cota, não da vaga de leves
    r = falar(cliente)
    assert r.status_code == 202
    job = json.loads((root / "trabalho" / r.json()["id"] / "job.json").read_text(encoding="utf-8"))
    assert job["marca"] == "orna"
    assert falar(cliente).status_code == 202
    r = falar(cliente)
    assert r.status_code == 429 and r.json()["codigo"] == "COTA_ESGOTADA"
    assert r.json()["mensagem"] == ("cota de hoje do cliente orna acabou (2 de 2); volta amanhã ou aumente em "
                                    "Uso e cotas")
    assert r.json()["detalhes"] == {"usado": 2, "limite": 2}
    assert falar(cliente, marca="ita").status_code == 202  # outra marca, outra cota


def test_capacidade_sem_cota_nao_e_recusada(montar, motor):
    cliente, _ = montar(motor, cota_padrao=1, max_leves=10)
    for _ in range(3):
        r = cliente.post("/jobs", headers=AUTH, json={"capacidade": "transcrever", "parametros": {"cliente": "orna"}})
        assert r.status_code == 202


def test_get_job_traz_historico_e_cota(montar, motor, root):
    cliente, _ = montar(motor, cota_padrao=10)
    jid = falar(cliente).json()["id"]
    definir_status(root, jid, "concluido")
    corpo = cliente.get(f"/jobs/{jid}", headers=AUTH).json()
    assert corpo["historico"] == {"expira_em": "2026-12-12T10:00:00-03:00", "guardado": False}
    assert corpo["cota"] == {"cliente": "orna", "usado": 1, "limite": 10, "aviso": False}


@pytest.mark.parametrize("nome", ["cotas.json", "historico-inicio.json"])
def test_put_dos_arquivos_da_central_em_trabalho_e_recusado(montar, nome):
    cliente, _ = montar()
    r = cliente.put(f"/arquivos/trabalho/{nome}", content=b"{}", headers=AUTH)
    assert r.status_code in (400, 403)


from datetime import timedelta  # noqa: E402

from historico_falsos import AGORA, inicio_antigo, jid as hjid, job_falso  # noqa: E402

VELHO = AGORA - timedelta(days=31)


@pytest.fixture
def motor_videos():
    return MotorFalso("motor-videos", "http://motor-videos:8000",
                      [cap("videos-apagar", pesada=False), cap("videos-previa", pesada=False)])


def video_vencido(root):
    inicio_antigo(root)  # sem a carência da implantação
    arq = root / "clientes" / "orna" / "projetos" / "p1" / ".tmp" / "previa-3.mp4"
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_bytes(b"mp4")
    return job_falso(root, hjid(1, VELHO), "videos-previa", criado_em=VELHO, marca="orna",
                     parametros={"cliente": "orna", "projeto": "p1"}, resultado={"qc": {"previa": ".tmp/previa-3.mp4"}})


def jobs_de(root, capacidade):
    lidos = [json.loads((p / "job.json").read_text(encoding="utf-8")) for p in sorted((root / "trabalho").glob("j_*"))]
    return [j for j in lidos if j.get("capacidade") == capacidade]


def test_limpeza_cria_videos_apagar_da_versao_com_origem_expiracao(montar, motor_videos, root):
    pasta = video_vencido(root)  # antes de subir: a central grava o início ao subir (M3)
    cliente, _ = montar(motor_videos, agora=AGORA)
    assert cliente.app.state.limpar_historico() == {"removido": 0, "esperando": 1, "adiado": 0}
    [apagar] = jobs_de(root, "videos-apagar")
    assert apagar["origem"] == "expiracao" and apagar["cliente"] == "expiracao"
    assert apagar["parametros"] == {"cliente": "orna", "projeto": "p1", "modo": "versao", "tipo": "previa",
                                    "versao": "previa-3.mp4"}
    assert apagar["id"] in motor_videos.jobs_recebidos
    definir_status(root, apagar["id"], "concluido")
    assert cliente.app.state.limpar_historico()["removido"] == 1
    assert not pasta.exists()


def test_primeira_limpeza_da_central_nao_apaga_o_que_ja_existia(montar, motor_videos, root):
    cliente, _ = montar(motor_videos, agora=AGORA)
    pasta = job_falso(root, hjid(1, AGORA - timedelta(days=60)), "falar", criado_em=AGORA - timedelta(days=60))
    assert cliente.app.state.limpar_historico() == {"removido": 0, "esperando": 0, "adiado": 0}
    assert pasta.exists() and (root / "trabalho" / "historico-inicio.json").exists()


def test_limpeza_adia_com_o_projeto_ocupado(montar, motor_videos, root):
    pasta = video_vencido(root)
    cliente, _ = montar(motor_videos, agora=AGORA)
    job_falso(root, hjid(2), "videos-produzir", status="rodando", parametros={"cliente": "orna", "projeto": "p1"})
    assert cliente.app.state.limpar_historico() == {"removido": 0, "esperando": 0, "adiado": 1}
    assert pasta.exists() and jobs_de(root, "videos-apagar") == []


def test_videos_apagar_continua_so_painel_pelo_post_jobs(montar, motor_videos):
    cliente, _ = montar(motor_videos, agora=AGORA)
    r = cliente.post("/jobs", headers=AUTH, json={"capacidade": "videos-apagar", "parametros": {
        "cliente": "orna", "projeto": "p1", "modo": "versao", "tipo": "previa", "versao": "previa-3.mp4"}})
    assert r.status_code == 403


TOKEN_VOZ = "v" * 40
VOZ = {"Authorization": f"Bearer {TOKEN_VOZ}"}


@pytest.fixture
def api(montar, root):
    cliente, _ = montar(token_mcp=TOKEN_MCP, token_voz=TOKEN_VOZ, agora=AGORA)
    job_falso(root, hjid(1), "falar", escopo_origem="mcp", cliente="hermes-david", marca="orna",
              parametros={"texto": "do mcp", "pronuncia_cliente": "orna"}, saidas={"fala.mp3": b"a"})
    job_falso(root, hjid(2), "falar", escopo_origem="voz", cliente="hermes", parametros={"texto": "do hermes"},
              saidas={"fala.mp3": b"a"})
    job_falso(root, hjid(3), "videos-previa", escopo_origem="painel", cliente="painel", marca="orna",
              parametros={"cliente": "orna", "projeto": "p1"}, saidas={"arquivos/previa-1.mp4": b"v"})
    job_falso(root, hjid(4), "outpaint", escopo_origem="total", cliente=None, marca="orna",
              parametros={"cliente": "orna"}, saidas={"a.png": b"p"})
    job_falso(root, hjid(5), "amostra-voz", escopo_origem="painel", cliente="painel",
              parametros={"texto": "amostra"}, saidas={"amostra.mp3": b"a"})
    return cliente


def test_total_ve_tudo_com_ids(api):
    itens = api.get("/historico", headers=AUTH).json()["itens"]
    assert [i["id"] for i in itens] == [hjid(4), hjid(3), hjid(2), hjid(1)]  # amostra-voz não é do histórico
    assert itens[3]["arquivos"] == [f"trabalho/{hjid(1)}/saida/fala.mp3"] and itens[3]["quem"] == "hermes-david"


def test_mcp_ve_as_capacidades_dele_e_id_so_dos_seus(api):
    itens = {i["titulo"]: i for i in api.get("/historico", headers=MCP).json()["itens"]}
    assert set(itens) == {"“do mcp”", "“do hermes”", "Prévia · p1"}  # outpaint não é capacidade do MCP
    assert itens["“do mcp”"]["id"] == hjid(1) and itens["“do mcp”"]["quem"] == "hermes-david"
    assert itens["Prévia · p1"]["id"] is None and itens["Prévia · p1"]["arquivos"] == []
    assert itens["“do hermes”"]["id"] is None


def test_voz_ve_so_os_dele(api):
    itens = api.get("/historico", headers=VOZ).json()["itens"]
    assert [i["id"] for i in itens] == [hjid(2)]


def test_filtros_e_recusas(api):
    assert [i["id"] for i in api.get("/historico?tipo=video", headers=AUTH).json()["itens"]] == [hjid(3)]
    assert len(api.get("/historico?marca=orna", headers=AUTH).json()["itens"]) == 3
    assert api.get("/historico?tipo=filme", headers=AUTH).status_code == 400
    assert api.get("/historico?periodo=90", headers=AUTH).status_code == 400


def test_marcar_pelo_token(api, root):
    r = api.post(f"/historico/{hjid(1)}", headers=MCP, json={"guardado": True, "titulo": "  Abertura   Orna "})
    assert r.status_code == 200 and r.json()["guardado"] is True and r.json()["expira_em"] is None
    assert r.json()["titulo"] == "Abertura Orna"
    assert json.loads((root / "trabalho" / hjid(1) / "historico.json").read_text(encoding="utf-8")) == {
        "guardado": True, "titulo": "Abertura Orna"}
    assert api.post(f"/historico/{hjid(3)}", headers=MCP, json={"guardado": True}).status_code == 403
    assert api.post(f"/historico/{hjid(1)}", headers=VOZ, json={"guardado": True}).status_code == 403
    assert api.post(f"/historico/{hjid(3)}", headers=AUTH, json={"preferida": True}).json()["preferida"] is True
    assert api.post(f"/historico/{hjid(1)}", headers=AUTH, json={"outra": 1}).status_code == 400
    assert api.post("/historico/j_20991231_000000_ffff", headers=AUTH, json={"guardado": True}).status_code == 404
    assert api.post(f"/historico/{hjid(5)}", headers=AUTH, json={"guardado": True}).status_code == 404
    r = api.post(f"/historico/{hjid(1)}", headers=MCP, json={"guardado": False})
    assert r.json()["guardado"] is False and r.json()["expira_em"]


def test_historico_filtra_quem_e_marcas_antes_do_limite(api):
    """I4: o MCP manda quem (o usuário) e marcas (as do token); a central filtra antes de cortar no limite."""
    pedir = lambda q: [i["id"] or i["titulo"] for i in api.get(f"/historico?{q}", headers=MCP).json()["itens"]]
    assert pedir("quem=hermes-david&limite=1") == [hjid(1)]  # antes: cortava no 1º (de outro) e sobrava nada
    assert pedir("quem=hermes-joao&marcas=orna&limite=1") == ["Prévia · p1"]
    assert pedir("quem=hermes-joao&marcas=ita") == []
    assert pedir("quem=hermes-joao&marcas=*") == ["Prévia · p1", hjid(1)]  # * = qualquer marca
    assert pedir("quem=painel") == []  # o quem só casa com o que o próprio token criou
    total = [i["id"] for i in api.get("/historico?quem=painel", headers=AUTH).json()["itens"]]
    assert total == [hjid(3)]


def test_subir_a_central_grava_o_inicio_do_historico(montar, root):
    """M3: a carência da implantação vale desde a subida, não só depois do 1º passe da limpeza."""
    montar()
    assert (root / "trabalho" / "historico-inicio.json").exists()


def test_token_de_voz_so_fala_com_marca_que_existe(montar, motor, root):
    """M1: pronuncia_cliente é a marca que conta na cota; pelo token de voz, só uma pasta de clientes/."""
    cliente, _ = montar(motor, token_voz=TOKEN_VOZ, max_leves=10)
    r = falar(cliente, marca="inventada", headers=VOZ)
    assert r.status_code == 400 and r.json()["codigo"] == "ENTRADA_INVALIDA"
    (root / "clientes" / "orna").mkdir(parents=True)
    assert falar(cliente, marca="orna", headers=VOZ).status_code == 202


def test_geracao_sem_marca_passa_e_fica_no_log(montar, motor, caplog):
    """M1: sem marca nenhuma não há cota para conferir: não bloqueia, mas fica registrado."""
    import logging
    cliente, _ = montar(motor, cota_padrao=1, max_leves=10)
    caplog.set_level(logging.INFO, logger="studio_api.cota")
    for _ in range(2):
        r = cliente.post("/jobs", headers=AUTH, json={"capacidade": "falar", "parametros": {"texto": "oi"}})
        assert r.status_code == 202
    assert sum("sem marca" in r.getMessage() for r in caplog.records) == 2
