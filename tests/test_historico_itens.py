"""Histórico, parte 2: marca do job, versão do vídeo, itens, filtros, grupos e rótulos de expiração."""
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from historico_falsos import AGORA, jid, job_falso
from studio_api import historico as H

SP = ZoneInfo("America/Sao_Paulo")


@pytest.mark.parametrize("cap,par,esperado", [
    ("videos-previa", {"cliente": "orna", "projeto": "p1"}, "orna"),
    ("videos-blocos-amostra", {"cliente": "orna"}, "orna"),
    ("outpaint", {"cliente": "orna"}, "orna"),
    ("falar", {"cliente": "hermes-david", "pronuncia_cliente": "orna"}, "orna"),
    ("falar", {"cliente": "hermes-david"}, None),
    ("desenhar-voz", {"cliente": "hermes-david"}, None),
    ("clonar-voz", {"cliente": "hermes-david"}, None),
    ("videos-previa", {"cliente": "../fora"}, None),
    ("transcrever", {"cliente": "orna"}, None),
    ("amostra-voz", {"cliente": "painel", "pronuncia_cliente": "orna"}, None),
])
def test_marca_de(cap, par, esperado):
    assert H.marca_de(cap, par) == esperado


def test_versao_do_job_previa_produzir_e_entrega(root):
    par = {"cliente": "orna", "projeto": "p1"}
    p = job_falso(root, jid(1), "videos-previa", parametros=par, resultado={"qc": {"previa": ".tmp/previa-3.mp4"}})
    assert H.versao_do_job(p, "videos-previa", par) == {"cliente": "orna", "projeto": "p1", "tipo": "previa",
                                                         "arquivo": "previa-3.mp4"}
    p = job_falso(root, jid(2), "videos-produzir", parametros=par,
                  resultado={"produzir": {"estado": "reprovado", "previa_reprovada": ".tmp/previa-4.mp4"}})
    assert H.versao_do_job(p, "videos-produzir", par)["arquivo"] == "previa-4.mp4"
    p = job_falso(root, jid(3), "videos-entregar", parametros=par,
                  resultado={"arquivos": ["qc/x.json", "entregas/output-p1-v2.mp4"]})
    assert H.versao_do_job(p, "videos-entregar", par) == {"cliente": "orna", "projeto": "p1", "tipo": "entrega",
                                                           "arquivo": "output-p1-v2.mp4"}


@pytest.mark.parametrize("resultado", [{}, {"qc": {"previa": "../../x.mp4"}}, {"qc": {"previa": ".tmp/a/previa-1.mp4"}},
                                       {"arquivos": ["entregas/../x.mp4"]}, {"qc": "lixo"}])
def test_versao_do_job_recusa_caminho_estranho(root, resultado):
    par = {"cliente": "orna", "projeto": "p1"}
    p = job_falso(root, jid(1), "videos-entregar", parametros=par, resultado=resultado)
    assert H.versao_do_job(p, "videos-entregar", par) is None


def test_versao_so_de_video(root):
    p = job_falso(root, jid(1), "falar", resultado={"qc": {"previa": ".tmp/previa-1.mp4"}})
    assert H.versao_do_job(p, "falar", {"cliente": "orna", "projeto": "p1"}) is None


from historico_falsos import inicio_antigo  # noqa: E402
from studio_api.jobs import Jobs  # noqa: E402


def hist(root, agora=AGORA):
    return H.Historico(Jobs(root), root, relogio=lambda: agora)


def test_itens_so_dos_tipos_concluidos_e_mais_novos_primeiro(root):
    job_falso(root, jid(1, AGORA - timedelta(days=2)), "falar", criado_em=AGORA - timedelta(days=2),
              parametros={"texto": "Bom dia, pessoal"}, saidas={"fala.mp3": b"ID3"})
    job_falso(root, jid(2), "videos-previa", marca="orna", parametros={"cliente": "orna", "projeto": "p1"},
              saidas={"arquivos/previa-1.mp4": b"mp4"})
    job_falso(root, jid(3), "falar", status="rodando")
    job_falso(root, jid(4), "transcrever")
    job_falso(root, jid(5), "falar", status="erro")
    job_falso(root, jid(7), "amostra-voz", cliente="painel", parametros={"pronuncia_cliente": "orna"})
    oculto = job_falso(root, jid(6), "falar")
    H.marcar(oculto, fora_do_historico=True)
    itens = hist(root).itens()
    assert [i["id"] for i in itens] == [jid(2), jid(1, AGORA - timedelta(days=2))]
    video, fala = itens
    assert video["tipo"] == "video" and video["marca"] == "orna" and video["titulo"] == "Prévia · p1"
    assert video["midia"] == [f"trabalho/{jid(2)}/saida/arquivos/previa-1.mp4"]
    assert fala["titulo"] == "“Bom dia, pessoal”" and fala["origem"] == "Painel" and fala["marca"] is None
    assert fala["expira_em"] == AGORA + timedelta(days=28)


def test_item_usa_a_carencia_do_inicio_gravado(root):
    velho = AGORA - timedelta(days=60)
    job_falso(root, jid(1, velho), "falar", criado_em=velho)
    h = hist(root)
    assert h.inicio() is None and h.itens()[0]["expira_em"] == velho + timedelta(days=30)
    inicio_antigo(root, AGORA - timedelta(days=5))
    h = hist(root)
    assert h.inicio() == AGORA - timedelta(days=5)
    assert h.itens()[0]["expira_em"] == AGORA + timedelta(days=25)


def test_marca_de_job_antigo_vem_do_job_json(root):
    pasta = job_falso(root, jid(1), "videos-previa", parametros={"cliente": "orna", "projeto": "p1"})
    assert hist(root).itens()[0]["marca"] == "orna"  # status.json sem "marca": deduz pelos parametros
    assert pasta.is_dir()


def test_filtros(root):
    antigo = AGORA - timedelta(days=10)
    job_falso(root, jid(1, antigo), "falar", criado_em=antigo, marca="orna")
    job_falso(root, jid(2), "videos-previa", marca="ita", parametros={"cliente": "ita", "projeto": "p"})
    perto = AGORA - timedelta(days=28)
    job_falso(root, jid(3, perto), "outpaint", criado_em=perto, marca="orna")
    guardado = job_falso(root, jid(4), "falar", marca="orna")
    H.marcar(guardado, guardado=True)
    h = hist(root)
    ids = lambda **f: [i["id"] for i in h.itens(H.Filtro(**f))]  # noqa: E731
    assert ids(tipo="video") == [jid(2)]
    assert ids(marca="orna") == [jid(4), jid(1, antigo), jid(3, perto)]
    assert ids(periodo="hoje") == [jid(4), jid(2)]  # mesmo instante: o id maior primeiro
    assert ids(periodo="7") == [jid(4), jid(2)]
    assert ids(guardados=True) == [jid(4)]
    assert ids(expirando=True) == [jid(3, perto)]
    assert h.quantos_expiram("orna") == 1 and h.quantos_expiram("ita") == 0 and h.quantos_expiram(None) == 1


def test_agrupar_por_dia_no_fuso_de_sp(root):
    for n, horas in enumerate((1, 20, 26, 24 * 4, 24 * 9)):
        q = AGORA - timedelta(hours=horas)
        job_falso(root, jid(n, q), "falar", criado_em=q)
    grupos = H.agrupar(hist(root).itens(), AGORA, SP)
    assert [(g, len(i)) for g, i in grupos] == [("Hoje", 1), ("Ontem", 2), ("Esta semana", 1), ("Mais antigos", 1)]


@pytest.mark.parametrize("idade,guardado,texto,classe", [
    (0, False, "30 dias", ""),
    (20, False, "10 dias", ""),
    (27, False, "em 3 dias", "ambar"),
    (29, False, "em 1 dia", "ambar"),
    (29.9, False, "expira hoje", "ambar"),
    (29, True, "★ guardado", "guardado"),
])
def test_rotulo_expiracao(root, idade, guardado, texto, classe):
    q = AGORA - timedelta(days=idade)
    pasta = job_falso(root, jid(1, q), "falar", criado_em=q)
    if guardado:
        H.marcar(pasta, guardado=True)
    item = hist(root).itens()[0]
    assert H.rotulo_expiracao(item, AGORA, SP) == (texto, classe)


def test_titulo_proprio_vence_o_padrao_e_para_json(root):
    pasta = job_falso(root, jid(1), "desenhar-voz", parametros={"descricao": "voz grave e calma"},
                      saidas={"previa-s0.mp3": b"a"}, escopo_origem="mcp", cliente="hermes-david")
    item = hist(root).itens()[0]
    assert item["titulo"] == "Desenho de voz: voz grave e calma" and item["origem"] == "MCP"
    H.marcar(pasta, titulo="Grave da Orna")
    item = hist(root).itens()[0]
    assert item["titulo"] == "Grave da Orna"
    assert H.para_json(item, meu=False) | {"criado_em": None} == {
        "id": None, "capacidade": "desenhar-voz", "tipo": "voz", "titulo": "Grave da Orna", "marca": None,
        "quem": None, "criado_em": None, "expira_em": (AGORA + timedelta(days=30)).isoformat(),
        "guardado": False, "preferida": False, "arquivos": []}
    assert H.para_json(item, meu=True)["arquivos"] == [f"trabalho/{jid(1)}/saida/previa-s0.mp3"]
