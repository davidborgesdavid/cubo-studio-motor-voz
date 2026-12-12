"""Cota diária: conta as gerações do dia (fuso de SP) por marca; 80% avisa; passou do limite, recusa."""
import itertools
import json
from datetime import timedelta

import pytest

from historico_falsos import AGORA, jid, job_falso
from studio_api import historico as H
from studio_api.cota import CAPACIDADES_COM_COTA, Cota, CotaEsgotada
from studio_api.jobs import Jobs


def cota(root, padrao=10, agora=AGORA):
    jobs = Jobs(root)
    hist = H.Historico(jobs, root, relogio=lambda: agora)
    return Cota(jobs, root, padrao, marca=hist.marca, relogio=lambda: agora)


_SEQ = itertools.count(1)  # sufixo único de cada job falso


def gerar(root, n, marca="orna", cap="falar", quando=AGORA, **kw):
    for _ in range(n):
        job_falso(root, jid(next(_SEQ), quando), cap, marca=marca, criado_em=quando, **kw)


def test_conta_so_hoje_em_sp_so_a_marca_e_so_capacidades_com_cota(root):
    gerar(root, 3)
    gerar(root, 2, marca="ita")
    gerar(root, 2, cap="transcrever")
    gerar(root, 1, cap="videos-apagar")
    ontem_tarde_sp = AGORA.replace(hour=2)  # 23h de 11/12 em SP
    gerar(root, 4, quando=ontem_tarde_sp)
    gerar(root, 1, status="erro")  # pediu: conta
    assert cota(root).uso_hoje("orna") == 4
    assert "falar" in CAPACIDADES_COM_COTA and "amostra-voz" not in CAPACIDADES_COM_COTA


def test_conta_pela_marca_nunca_pelo_usuario_do_token(root):
    """A fala do hermes-david para a orna conta na orna; o dono das vozes não tem cota."""
    gerar(root, 2, marca=None, cliente="hermes-david", escopo_origem="mcp",
          parametros={"texto": "oi", "cliente": "hermes-david", "pronuncia_cliente": "orna"})
    c = cota(root)
    assert c.uso_hoje("orna") == 2 and c.uso_hoje("hermes-david") == 0


def test_amostra_da_biblioteca_nao_conta(root):
    job_falso(root, jid(1), "amostra-voz", cliente="painel",
              parametros={"cliente": "orna", "pronuncia_cliente": "orna"})
    assert cota(root).uso_hoje("orna") == 0


def test_job_sem_marca_nao_conta(root):
    job_falso(root, jid(1), "desenhar-voz", parametros={"cliente": "hermes-david"})
    assert cota(root).uso_hoje("hermes-david") == 0


@pytest.mark.parametrize("usado,aviso", [(7, False), (8, True), (10, True)])
def test_situacao_avisa_a_partir_de_80(root, usado, aviso):
    gerar(root, usado)
    situacao = cota(root).situacao("orna")
    assert situacao == {"usado": usado, "limite": 10, "aviso": aviso}
    assert json.loads(json.dumps(situacao)) == situacao


def test_verificar_recusa_no_limite_e_conta_quantos(root):
    gerar(root, 9)
    c = cota(root)
    c.verificar("orna")
    with pytest.raises(CotaEsgotada) as e:
        c.verificar("orna", quantos=2)
    assert str(e.value) == "cota de hoje do cliente orna acabou (9 de 10); volta amanhã ou aumente em Uso e cotas"
    assert (e.value.cliente, e.value.usado, e.value.limite) == ("orna", 9, 10)
    gerar(root, 1, quando=AGORA - timedelta(minutes=1))
    with pytest.raises(CotaEsgotada, match=r"\(10 de 10\)"):
        cota(root).verificar("orna")


def test_limite_cotas_json_vence_cliente_json_que_vence_o_padrao(root):
    (root / "clientes" / "orna").mkdir(parents=True)
    (root / "clientes" / "orna" / "cliente.json").write_text(json.dumps({"nome": "Orna", "cota_diaria": 40}))
    c = cota(root)
    assert c.limite("orna") == 40 and c.limite("ita") == 10
    c.definir("orna", 250)
    assert c.limite("orna") == 250
    assert json.loads((root / "trabalho" / "cotas.json").read_text(encoding="utf-8")) == {"orna": 250}
    c.definir("orna", None)
    assert c.limite("orna") == 40
    with pytest.raises(ValueError):
        c.definir("orna", 0)
    with pytest.raises(ValueError):
        c.definir("../x", 5)


def test_uso_dos_ultimos_30_dias(root):
    gerar(root, 2)
    gerar(root, 3, quando=AGORA - timedelta(days=10))
    gerar(root, 5, quando=AGORA - timedelta(days=40))
    assert cota(root).uso_30_dias("orna") == 5
