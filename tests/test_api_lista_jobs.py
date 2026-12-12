# tests/test_api_lista_jobs.py — GET /jobs: ativos + finalizados nas últimas `horas`, por escopo
from datetime import timedelta

import pytest

from falsos import AUTH, MotorFalso, cap, definir_status, transcricao

TOKEN_VOZ, TOKEN_MCP = "v" * 40, "m" * 40
VOZ = {"Authorization": f"Bearer {TOKEN_VOZ}"}
MCP = {"Authorization": f"Bearer {TOKEN_MCP}"}
CAMPOS = {"id", "capacidade", "status", "etapa", "progresso", "cliente", "projeto", "criado_em", "atualizado_em",
          "estimativa_s", "previsao_inicio", "bloqueado_por", "marca"}


def motores():
    voz = MotorFalso("motor-voz", "http://motor-voz:8000", [cap("falar", vram_mb=0), cap("listar-vozes", pesada=False)])
    videos = MotorFalso("motor-videos", "http://motor-videos:8000",
                        [cap("videos-build", pesada=False), cap("videos-render", pesada=True)])
    return voz, videos, transcricao()


@pytest.fixture
def montado(montar):
    return montar(*motores(), token_voz=TOKEN_VOZ, token_mcp=TOKEN_MCP, fila=True, fila_rodada_min_s=0)


def criar(cliente, cabecalho, corpo, relogio):
    relogio.agora += timedelta(seconds=1)  # um segundo entre jobs: a ordem pelo id fica garantida
    r = cliente.post("/jobs", headers=cabecalho, json=corpo)
    assert r.status_code == 202, r.text
    return r.json()["id"]


def test_lista_ativos_e_finalizados_recentes_mais_novos_primeiro(montado, root):
    cliente, relogio = montado
    velho = criar(cliente, AUTH, {"capacidade": "transcrever", "entradas": ["entrada/podcast.mp4"]}, relogio)
    definir_status(root, velho, "concluido")
    relogio.agora += timedelta(hours=30)
    ativo = criar(cliente, AUTH, {"capacidade": "videos-render", "estimativa_s": 600,
                                  "parametros": {"cliente": "acme", "projeto": "reel"}, "cliente": "claude-web-david"},
                  relogio)
    na_fila = criar(cliente, AUTH, {"capacidade": "videos-render", "estimativa_s": 60}, relogio)
    feito = criar(cliente, AUTH, {"capacidade": "falar"}, relogio)
    definir_status(root, feito, "concluido")
    corpo = cliente.get("/jobs", headers=AUTH).json()
    ids = [j["id"] for j in corpo["jobs"]]
    assert ids == [feito, na_fila, ativo]  # o concluído de 30 h atrás ficou de fora
    assert all(set(j) == CAMPOS for j in corpo["jobs"])
    por_id = {j["id"]: j for j in corpo["jobs"]}
    assert por_id[ativo]["projeto"] == "reel" and por_id[ativo]["cliente"] == "claude-web-david"
    assert por_id[ativo]["progresso"] == 0.0 and por_id[ativo]["previsao_inicio"] is None
    assert por_id[na_fila]["status"] == "na_fila" and por_id[na_fila]["bloqueado_por"] == "motor_ocupado"
    assert por_id[na_fila]["previsao_inicio"] is not None
    assert por_id[feito]["projeto"] is None
    assert velho in [j["id"] for j in cliente.get("/jobs", headers=AUTH, params={"horas": 48}).json()["jobs"]]


@pytest.mark.parametrize("horas", [0, 169, "x"])
def test_horas_fora_do_limite_400(montado, horas):
    cliente, _ = montado
    r = cliente.get("/jobs", headers=AUTH, params={"horas": horas})
    assert r.status_code == 400 and r.json()["codigo"] == "ENTRADA_INVALIDA"


def test_no_maximo_100(montado, root):
    cliente, relogio = montado
    for _ in range(103):
        definir_status(root, criar(cliente, AUTH, {"capacidade": "listar-vozes"}, relogio), "concluido")
    assert len(cliente.get("/jobs", headers=AUTH).json()["jobs"]) == 100


def test_escopos(montado):
    cliente, relogio = montado
    total = criar(cliente, AUTH, {"capacidade": "transcrever", "entradas": ["entrada/podcast.mp4"]}, relogio)
    do_mcp = criar(cliente, MCP, {"capacidade": "videos-render"}, relogio)
    do_voz = criar(cliente, VOZ, {"capacidade": "listar-vozes"}, relogio)
    voz_pelo_total = criar(cliente, AUTH, {"capacidade": "listar-vozes"}, relogio)
    todos = [j["id"] for j in cliente.get("/jobs", headers=AUTH).json()["jobs"]]
    assert set(todos) == {total, do_mcp, do_voz, voz_pelo_total}
    mcp = cliente.get("/jobs", headers=MCP).json()["jobs"]
    assert len(mcp) == 3  # só capacidades do escopo mcp (sem transcrever)
    # id só dos jobs que o próprio token mcp criou; os de outro token vêm sem id nem cliente
    assert [j["id"] for j in mcp if j["id"]] == [do_mcp]
    assert [j["id"] for j in cliente.get("/jobs", headers=VOZ).json()["jobs"]] == [do_voz]


def test_lista_nao_faz_rede(montado):
    cliente, relogio = montado
    criar(cliente, AUTH, {"capacidade": "videos-render"}, relogio)
    vistos = []
    for m in cliente.app.state.controle.registro._http._transport.handler.motores:
        m.espiao = vistos.append
    assert cliente.get("/jobs", headers=AUTH).status_code == 200
    assert vistos == []


def test_marca_dos_videos_e_isolamento_do_cliente(montado):
    """`cliente` = quem pediu (usuário do MCP); `marca` = parametros.cliente dos videos-*. Job criado por outro token
    nunca chega ao mcp com id nem com o `cliente` (o MCP filtraria por ele)."""
    cliente, relogio = montado
    meu = criar(cliente, MCP, {"capacidade": "videos-render", "parametros": {"cliente": "acme", "projeto": "reel"},
                               "cliente": "hermes-david"}, relogio)
    fala = criar(cliente, MCP, {"capacidade": "falar", "parametros": {"cliente": "cubo", "pronuncia_cliente": "acme"},
                                "cliente": "hermes-david"}, relogio)
    impostor = criar(cliente, VOZ, {"capacidade": "falar", "cliente": "hermes-david"}, relogio)
    do_painel = criar(cliente, AUTH, {"capacidade": "videos-render", "parametros": {"cliente": "acme", "projeto": "x"},
                                      "cliente": "painel"}, relogio)
    lista = cliente.get("/jobs", headers=MCP).json()["jobs"]
    por_id = {j["id"]: j for j in lista if j["id"]}
    assert set(por_id) == {meu, fala}
    assert por_id[meu]["marca"] == "acme" and por_id[meu]["cliente"] == "hermes-david"
    assert por_id[fala]["marca"] is None  # fala não é de marca: só quem pediu vê
    alheios = [j for j in lista if not j["id"]]
    assert len(alheios) == 2 and all(j["cliente"] is None for j in alheios)
    assert {j["marca"] for j in alheios} == {None, "acme"}  # o do painel ainda mostra a marca (sem id)
    assert impostor not in str(lista) and do_painel not in str(lista)


def test_com_cache_a_lista_ve_na_hora_o_que_a_propria_central_gravou(montar):
    # o cache da varredura (STUDIO_JOBS_CACHE_S) nunca serve estado velho depois de uma escrita da central
    from falsos import AUTH, transcricao
    cliente, _ = montar(transcricao(), fila=True, fila_rodada_min_s=0, jobs_cache_s=5)
    assert cliente.get("/jobs", headers=AUTH).json()["jobs"] == []
    primeiro = cliente.post("/jobs", headers=AUTH, json={"capacidade": "transcrever",
                                                         "entradas": ["entrada/podcast.mp4"]}).json()["id"]
    segundo = cliente.post("/jobs", headers=AUTH, json={"capacidade": "transcrever",
                                                        "entradas": ["entrada/podcast.mp4"]}).json()["id"]
    assert {j["id"] for j in cliente.get("/jobs", headers=AUTH).json()["jobs"]} == {primeiro, segundo}
    cliente.delete(f"/jobs/{segundo}", headers=AUTH)
    estados = {j["id"]: j["status"] for j in cliente.get("/jobs", headers=AUTH).json()["jobs"]}
    assert estados[segundo] == "erro"
