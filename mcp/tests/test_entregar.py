"""Tarefa 5: entregar aprova no quadro e roda a entrega; nunca versão reprovada."""
import asyncio
import json
import threading

import httpx
import pytest
from starlette.testclient import TestClient

from conftest import HOST, TOKEN_HERMES, SessaoMcp

ENTREGAR_COM_VERSAO = {"padrao": "motor-videos", "motores": {"motor-videos": {
    "pesada": True, "vram_mb": 0, "parametros": {"type": "object", "properties": {
        "cliente": {"type": "string"}, "projeto": {"type": "string"}, "forcar": {"type": "boolean"},
        "versao": {"type": "string", "pattern": "^previa-[0-9]{1,6}[.]mp4$"}, "timeout_min": {"type": "integer"}}}}}}
ENTREGAR_SEM_VERSAO = {"padrao": "motor-videos", "motores": {"motor-videos": {
    "pesada": True, "vram_mb": 0, "parametros": {"type": "object", "properties": {
        "cliente": {"type": "string"}, "projeto": {"type": "string"}, "forcar": {"type": "boolean"},
        "timeout_min": {"type": "integer"}}}}}}


@pytest.fixture(autouse=True)
def _motor_de_hoje(central):
    """O motor de vídeos de hoje declara `versao` no entregar (pattern ^previa-N.mp4$)."""
    central.caps_extra["videos-entregar"] = ENTREGAR_COM_VERSAO


def _json(r):
    return json.loads(r["content"][0]["text"])


def _entregas(central):
    return [c for c in central.corpos if c["capacidade"] == "videos-entregar"]


def _v(versao, tipo, status, quando, motivo=None):
    return {"projeto": "reel-1", "versao": versao, "tipo": tipo, "status": status,
            "produzido_em": quando, "ultimo_motivo_reprovacao": motivo, "historico": []}


def _uma_previa(central, status="produzido"):
    """reel-1: uma entrega antiga reprovada e a prévia aprovável (a última)."""
    central.revisao["acme"] = [_v("v1.mp4", "entrega", "reprovado", "2026-12-08T10:00:00+00:00", "logo cortado"),
                               _v("previa-1.mp4", "previa", status, "2026-12-09T10:00:00+00:00")]


def _com_previas(central):
    central.revisao["acme"] = [
        _v("previa-1.mp4", "previa", "produzido", "2026-12-09T10:00:00+00:00"),
        _v("previa-2.mp4", "previa", "produzido", "2026-12-09T11:00:00+00:00"),
        _v("v1.mp4", "entrega", "aprovado", "2026-12-09T10:30:00+00:00")]


def _ja_entregue(central):
    """A previa-2 foi aprovada e entregue: a entrega (output-…mp4) é mais nova que todas as prévias."""
    central.revisao["acme"] = [
        _v("previa-1.mp4", "previa", "produzido", "2026-12-09T10:00:00+00:00"),
        _v("previa-2.mp4", "previa", "aprovado", "2026-12-09T11:00:00+00:00"),
        _v("output-reel-1-v1.mp4", "entrega", "produzido", "2026-12-09T11:20:00+00:00")]


def test_entregar_move_para_aprovado_e_devolve_o_link_final(montar, central):
    _uma_previa(central)
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-1.mp4"}))
    assert [m["para"] for m in central.movidos] == ["revisao", "aprovado"]
    assert all(m["quem"] == "hermes-david" for m in central.movidos)
    assert _entregas(central)[0]["parametros"] == {"cliente": "acme", "projeto": "reel-1", "versao": "previa-1.mp4"}
    assert "forcar" not in json.dumps(_entregas(central))
    assert r["versao_aprovada"] == "previa-1.mp4" and r["entrega"]["nome"] == "output-v1.mp4"
    assert r["para_o_usuario"].startswith("Entregue: https://studio-mcp.cubosuite.com.br/a/")


def test_entregar_sem_versao_usa_a_mais_recente(montar, central):
    _com_previas(central)
    _, s = montar()
    s.iniciar()
    assert _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1"}))["versao_aprovada"] == "previa-2.mp4"


def test_entregar_nunca_entrega_reprovada(montar, central):
    _uma_previa(central)
    _, s = montar()
    s.iniciar()
    r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "v1.mp4"})  # reprovada no quadro
    assert r["isError"] and "VERSAO_REPROVADA" in r["content"][0]["text"] and "logo cortado" in r["content"][0]["text"]
    central.revisao["acme"][1]["qc"] = "REPROVADO"
    r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-1.mp4"})
    assert r["isError"] and "VERSAO_REPROVADA_QC" in r["content"][0]["text"]
    r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "v9.mp4"})
    assert r["isError"] and "v1.mp4, previa-1.mp4" in r["content"][0]["text"]
    assert not _entregas(central) and not central.movidos


def test_entregar_recusa_versao_que_nao_e_a_ultima_previa(montar, central):
    # o motor entrega o estado ATUAL do projeto (= a última prévia): outra versão sairia diferente do aprovado
    _com_previas(central)
    _, s = montar()
    s.iniciar()
    for versao in ("previa-1.mp4", "v1.mp4"):
        r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": versao})
        texto = r["content"][0]["text"]
        assert r["isError"] and "VERSAO_DESATUALIZADA" in texto, versao
        assert f"a versão {versao} não é a última prévia" in texto and "previa-2.mp4" in texto
        assert "gere a prévia de novo ou aprove a última" in texto
    assert not _entregas(central) and not central.movidos


def test_entregar_a_ultima_previa_roda(montar, central):
    _com_previas(central)
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-2.mp4"}))
    assert r["versao_aprovada"] == "previa-2.mp4" and len(_entregas(central)) == 1
    assert _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1"}))["versao_aprovada"] == "previa-2.mp4"


# ---- reentrega: depois da 1ª entrega, a mais nova é o mp4 de entregas/ (o motor só aceita versao=previa-N.mp4)

@pytest.mark.parametrize("versao", [None, "output-reel-1-v1.mp4"])
def test_entregar_depois_de_ja_entregue_devolve_o_link_sem_criar_job(montar, central, versao):
    _ja_entregue(central)
    _, s = montar()
    s.iniciar()
    args = {"cliente": "acme", "projeto": "reel-1", **({"versao": versao} if versao else {})}
    r = _json(s.chamar("entregar", args))
    assert not _entregas(central), "nada de job: o motor recusaria versao=output-… depois de o quadro mover"
    assert r["ja_entregue"] is True and r["versao_aprovada"] == "output-reel-1-v1.mp4"
    assert r["entrega"]["nome"] == "output-reel-1-v1.mp4"
    assert r["para_o_usuario"].startswith("Já entregue: https://studio-mcp.cubosuite.com.br/a/")
    assert r["para_o_usuario"].endswith("(vale 24 h)")
    # o link abre (a central deixa o MCP ler entregas/*.mp4)
    from studio_mcp.links import verificar
    token = r["entrega"]["url"].split("/a/", 1)[1].split("/", 1)[0]
    assert verificar("k" * 40, token) == "clientes/acme/projetos/reel-1/entregas/output-reel-1-v1.mp4"
    # no quadro, só o necessário: a entrega fica Aprovada (o usuário aprovou); nada mais muda
    assert {m["versao"] for m in central.movidos} == {"output-reel-1-v1.mp4"}
    assert [m["para"] for m in central.movidos] == ["revisao", "aprovado"]


def test_entregar_ja_entregue_e_aprovado_nao_mexe_no_quadro(montar, central):
    _ja_entregue(central)
    central.revisao["acme"][2]["status"] = "aprovado"
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1"}))
    assert r["ja_entregue"] is True and not central.movidos and not _entregas(central)


def test_entregar_com_previa_mais_nova_que_a_entrega_cria_job_com_a_previa(montar, central):
    _ja_entregue(central)
    central.revisao["acme"].append(_v("previa-3.mp4", "previa", "produzido", "2026-12-09T12:00:00+00:00"))
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1"}))
    assert r["versao_aprovada"] == "previa-3.mp4"
    assert _entregas(central)[0]["parametros"]["versao"] == "previa-3.mp4"
    # e a entrega antiga, agora desatualizada, não é reentregue
    r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "output-reel-1-v1.mp4"})
    assert r["isError"] and "VERSAO_DESATUALIZADA" in r["content"][0]["text"]


def test_entregar_nunca_manda_versao_que_nao_e_previa(montar, central):
    # projeto antigo, só com entregas: nunca vira job com versao=v2.mp4 (o motor recusa pelo pattern)
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "v2.mp4"}))
    assert r["ja_entregue"] is True and not _entregas(central)


# ---- schema do motor: com versao, ele confere por conteúdo; sem, o MCP confere pela data (fallback)

def test_entregar_sem_versao_no_schema_do_motor_nao_manda_versao(montar, central):
    _com_previas(central)
    central.caps_extra["videos-entregar"] = ENTREGAR_SEM_VERSAO
    _, s = montar()
    s.iniciar()
    s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-2.mp4"})
    assert _entregas(central)[-1]["parametros"] == {"cliente": "acme", "projeto": "reel-1"}


def test_entregar_manda_versao_quando_o_motor_aceita(montar, central):
    _com_previas(central)
    _, s = montar()
    s.iniciar()
    s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-2.mp4"})
    assert _entregas(central)[-1]["parametros"] == {"cliente": "acme", "projeto": "reel-1", "versao": "previa-2.mp4"}


@pytest.mark.parametrize("caps", [
    None,  # /capacidades fora do ar
    {},  # videos-entregar não aparece (motor-videos fora do registro)
    {"padrao": "motor-videos", "motores": {}},
    {"padrao": "motor-videos", "motores": {"motor-videos": {"pesada": True, "vram_mb": 0}}},  # sem parametros
])
def test_entregar_sem_ler_o_schema_falha_fechado(montar, central, caps):
    # sem saber se o motor confere a versão, nada de entregar (nem de mexer no quadro): pode ser só um instante
    _com_previas(central)
    if caps is None:
        central.erro_capacidades = True
    elif caps:
        central.caps_extra["videos-entregar"] = caps
    else:
        central.caps_extra.pop("videos-entregar")
    _, s = montar()
    s.iniciar()
    r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-2.mp4"})
    texto = r["content"][0]["text"]
    assert r["isError"] and "MOTOR_INDISPONIVEL" in texto and "tente de novo em instantes" in texto
    assert not central.movidos and not _entregas(central)


def _aberto(capacidade, status, marca="acme", projeto="reel-1"):
    # como o GET /jobs da central responde ao token do MCP (id e cliente nulos em job de outro token)
    return {"id": None, "capacidade": capacidade, "status": status, "etapa": "", "progresso": None, "cliente": None,
            "projeto": projeto, "marca": marca, "criado_em": "2026-12-09T12:00:00+00:00",
            "atualizado_em": "2026-12-09T12:00:00+00:00", "estimativa_s": 0}


@pytest.mark.parametrize("status", ["na_fila", "aceito", "rodando"])
def test_entregar_recusa_com_job_de_video_aberto_no_projeto(montar, central, status):
    # um build/produzir rodando muda o projeto: o que sairia na entrega não é o que o usuário aprovou
    _uma_previa(central)
    central.lista_jobs = [_aberto("videos-build", status)]
    _, s = montar()
    s.iniciar()
    r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-1.mp4"})
    texto = r["content"][0]["text"]
    assert r["isError"] and "PROJETO_OCUPADO" in texto and "videos-build" in texto and "espere" in texto.lower()
    assert not central.movidos and not _entregas(central)


def test_projeto_livre_pede_a_menor_janela_para_os_ativos_nao_ficarem_de_fora(montar, central):
    # GET /jobs = ativos (sempre) + terminados nas últimas `horas`, no máximo 100: com horas=1 os terminados ocupam
    # o mínimo do corte e os ativos (o que importa aqui) aparecem
    _uma_previa(central)
    _, s = montar()
    s.iniciar()
    s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-1.mp4"})
    assert central.horas_pedidas == ["1"]


def test_entregar_ignora_jobs_de_outros_projetos_e_terminados(montar, central):
    _uma_previa(central)
    central.lista_jobs = [_aberto("videos-build", "rodando", projeto="outro"),
                          _aberto("videos-build", "rodando", marca="ldelinda"),
                          _aberto("videos-produzir", "concluido"), _aberto("videos-render", "erro"),
                          _aberto("falar", "rodando", marca=None, projeto=None)]
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-1.mp4"}))
    assert r["versao_aprovada"] == "previa-1.mp4" and len(_entregas(central)) == 1


def _projeto_atualizado(central, quando):
    central.leves["videos-projetos"] = {"projetos": [
        {"projeto": "reel-1", "receita": "pergunta", "atualizado_em": quando, "versoes": []},
        {"projeto": "outro", "receita": "pergunta", "atualizado_em": "2027-01-01T00:00:00.000Z", "versoes": []}]}


def test_motor_com_versao_confere_por_conteudo_e_o_mcp_nao_olha_a_data(montar, central):
    # o motor confere o build da prévia (confereVersaoAprovada): o atualizado_em do catálogo não decide nada
    _com_previas(central)
    _projeto_atualizado(central, "2026-12-09T09:30:00-03:00")  # depois da prévia
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-2.mp4"}))
    assert r["versao_aprovada"] == "previa-2.mp4" and len(_entregas(central)) == 1


def test_sem_versao_no_motor_recusa_se_o_projeto_mudou_depois_da_ultima_previa(montar, central):
    _com_previas(central)  # última prévia: previa-2, produzida 11:00 UTC
    central.caps_extra["videos-entregar"] = ENTREGAR_SEM_VERSAO
    # 09:30 em Brasília = 12:30 UTC: depois da prévia (comparando texto, "09:30" < "11:00" passaria)
    _projeto_atualizado(central, "2026-12-09T09:30:00-03:00")
    _, s = montar()
    s.iniciar()
    r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-2.mp4"})
    texto = r["content"][0]["text"]
    assert r["isError"] and "VERSAO_DESATUALIZADA" in texto and "mudou depois" in texto
    assert not central.movidos and not _entregas(central)


def test_sem_versao_no_motor_aceita_projeto_sem_mudanca_depois_da_previa(montar, central):
    _com_previas(central)
    central.caps_extra["videos-entregar"] = ENTREGAR_SEM_VERSAO
    # 07:59 em Brasília = 10:59 UTC: antes da prévia (comparando texto, "07:59" < "11:00" também; e o Z)
    for quando in ("2026-12-09T07:59:00-03:00", "2026-12-09T11:00:00.000Z"):
        _projeto_atualizado(central, quando)
        _, s = montar()
        s.iniciar()
        r = _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-2.mp4"}))
        assert r["versao_aprovada"] == "previa-2.mp4", quando
        central.revisao["acme"][1]["status"] = "produzido"


def test_sem_versao_no_motor_a_referencia_inclui_as_entregas(montar, central):
    # a 1ª entrega grava no projeto depois da prévia: sem contar as entregas, o catálogo "mudou" e a reentrega
    # da mesma prévia travaria em VERSAO_DESATUALIZADA
    _ja_entregue(central)  # previa-2 11:00, entrega 11:20
    central.caps_extra["videos-entregar"] = ENTREGAR_SEM_VERSAO
    _projeto_atualizado(central, "2026-12-09T11:20:00.500Z")
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-2.mp4"}))
    assert r["versao_aprovada"] == "previa-2.mp4" and len(_entregas(central)) == 1


@pytest.mark.parametrize("erro", [
    (409, {"codigo": "PROJETO_OCUPADO", "mensagem": "há job deste projeto na fila ou rodando"}),
    (502, {"codigo": "MOTOR_INDISPONIVEL", "mensagem": "motor-videos não aceitou o job"})])
def test_entregar_desfaz_a_aprovacao_se_o_job_nao_foi_criado(montar, central, erro):
    _uma_previa(central)
    central.erro_criar = erro
    _, s = montar()
    s.iniciar()
    r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-1.mp4"})
    texto = r["content"][0]["text"]
    assert r["isError"] and erro[1]["codigo"] in texto and "a versão ficou em Revisão interna" in texto
    p1 = next(v for v in central.revisao["acme"] if v["versao"] == "previa-1.mp4")
    assert p1["status"] != "aprovado"  # produzido não volta (o quadro não deixa): fica na revisão interna
    assert [m["para"] for m in central.movidos] == ["revisao", "aprovado", "revisao"]


def test_entregar_desfeito_volta_para_com_o_cliente(montar, central):
    _uma_previa(central, status="cliente")
    central.erro_criar = (502, {"codigo": "MOTOR_INDISPONIVEL", "mensagem": "fora"})
    _, s = montar()
    s.iniciar()
    r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-1.mp4"})
    assert "a versão voltou para Com o cliente" in r["content"][0]["text"]
    assert central.revisao["acme"][1]["status"] == "cliente"
    assert [m["para"] for m in central.movidos] == ["aprovado", "revisao", "cliente"]


def test_motor_recusa_a_versao_desfaz_a_aprovacao(montar, central):
    # o motor confere a prévia pelo build (confereVersaoAprovada): recusou = ENTRADA_INVALIDA no job
    _uma_previa(central)
    central.erro_job = {"codigo": "ENTRADA_INVALIDA", "mensagem": "o projeto mudou depois da prévia previa-1.mp4"}
    _, s = montar()
    s.iniciar()
    r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-1.mp4"})
    texto = r["content"][0]["text"]
    assert r["isError"] and "ENTRADA_INVALIDA" in texto and "o projeto mudou" in texto
    assert "a versão ficou em Revisão interna" in texto
    assert [m["para"] for m in central.movidos] == ["revisao", "aprovado", "revisao"]
    assert central.revisao["acme"][1]["status"] == "revisao"


def test_motor_recusa_a_versao_depois_da_espera_desfaz_no_resultado_video(montar, central):
    # a entrega ficou na fila além do esperar_s: a recusa chega pelo resultado_video, que também desfaz
    _uma_previa(central)
    central.lento = True
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-1.mp4"}))
    assert r["status"] == "rodando" and central.revisao["acme"][1]["status"] == "aprovado"
    central.lento = False
    central.erro_job = {"codigo": "ENTRADA_INVALIDA", "mensagem": "a prévia não é do build atual"}
    r = s.chamar("resultado_video", {"job_id": r["job_id"]})
    texto = r["content"][0]["text"]
    assert r["isError"] and "a versão ficou em Revisão interna" in texto
    assert central.revisao["acme"][1]["status"] == "revisao"


def test_ultima_previa_pela_data_com_fuso_e_pelo_numero_sem_data(montar, central):
    from studio_mcp.ferramentas.videos import mais_nova
    # 10:00 em Brasília (13:00 UTC) é depois de 12:00 UTC, embora o texto seja "menor"
    a = {"versao": "previa-1.mp4", "produzido_em": "2026-12-09T10:00:00-03:00"}
    b = {"versao": "previa-2.mp4", "produzido_em": "2026-12-09T12:00:00+00:00"}
    assert mais_nova([a, b]) is a
    # sem produzido_em: pelo número do nome (10 > 9, não "10" < "9")
    c, d = {"versao": "previa-9.mp4"}, {"versao": "previa-10.mp4"}
    assert mais_nova([c, d]) is d
    assert mais_nova([d, {**a}, c]) is d  # alguma sem data: o número decide


def test_entregar_no_limite_de_jobs_nao_mexe_no_quadro(montar, central):
    _uma_previa(central)
    _, s = montar()
    s.iniciar()
    for _ in range(5):  # jobs_por_hora=5 no cfg dos testes
        s.chamar("video", {"comando": "receitas", "cliente": "acme"})
    r = s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1", "versao": "previa-1.mp4"})
    assert r["isError"] and "LIMITE" in r["content"][0]["text"]
    assert not central.movidos and not _entregas(central)


def test_dois_entregar_ao_mesmo_tempo_no_mesmo_projeto_criam_um_job_so(cfg, central):
    # sem a trava, os dois passam pela checagem de projeto livre antes de qualquer job existir e criam duas entregas
    _uma_previa(central)
    from studio_mcp.servidor import criar_app

    async def devagar(req):
        if req.url.path == "/revisao/mover":
            await asyncio.sleep(0.3)  # o 1º fica no meio do fluxo (quadro) enquanto o 2º chega
        return central(req)

    app = criar_app(cfg, httpx.MockTransport(devagar), intervalo_s=0.01)
    respostas = []
    with TestClient(app, base_url=f"http://{HOST}") as http:
        sessoes = [SessaoMcp(http, TOKEN_HERMES), SessaoMcp(http, TOKEN_HERMES)]
        for s in sessoes:
            s.iniciar()

        def pedir(s):
            respostas.append(s.chamar("entregar", {"cliente": "acme", "projeto": "reel-1",
                                                   "versao": "previa-1.mp4"}))

        fios = [threading.Thread(target=pedir, args=(s,)) for s in sessoes]
        for f in fios:
            f.start()
        for f in fios:
            f.join(10)
    assert len(_entregas(central)) == 1
    erros = [r for r in respostas if r.get("isError")]
    assert len(erros) == 1 and "PROJETO_OCUPADO" in erros[0]["content"][0]["text"]
