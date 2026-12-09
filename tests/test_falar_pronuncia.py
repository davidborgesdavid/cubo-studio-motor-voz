"""falar com o texto como se fala (normalizar) e a capacidade leve pronuncia."""
import json

import pytest

from motor.base import ErroDeJob, Job
from motor.voz import MotorVoz


def _job(tmp_path, capacidade, parametros):
    pasta = tmp_path / "trabalho" / "j1"
    (pasta / "saida").mkdir(parents=True, exist_ok=True)
    return Job(id="j1", capacidade=capacidade, entradas=[], parametros=parametros, pasta=pasta)


def _progresso(fracao, etapa=""):
    pass


@pytest.fixture
def motor_p(cliente_falso, desenhista_falso, tmp_path):
    return MotorVoz(cliente_falso, timeout_s=30, intervalo_s=0.01, desenhista=desenhista_falso,
                    pronuncia_dir=tmp_path / "pronuncia")


def _meta(job):
    return json.loads((job.saida / "fala.json").read_text(encoding="utf-8"))


# ---- falar ---------------------------------------------------------------------------------------------------

def test_falar_voicebox_manda_o_texto_falado(motor_p, cliente_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Gere leads em SP por R$ 1.500."})
    motor_p.processar(job, _progresso)
    assert cliente_falso.pedidos[0]["text"] == "Gere lides em São Paulo por mil e quinhentos reais."
    meta = _meta(job)
    assert meta["normalizado"] is True
    assert meta["texto_falado"] == "Gere lides em São Paulo por mil e quinhentos reais."
    assert {"termo": "leads", "falado": "lides"} in meta["substituicoes"]


def test_falar_omnivoice_manda_o_texto_falado(motor_p, desenhista_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "Cubo Doce 1", "texto": "Live às 15h!"})
    motor_p.processar(job, _progresso)
    assert desenhista_falso.falas[0]["texto"] == "Laive às quinze horas!"
    assert _meta(job)["texto_falado"] == "Laive às quinze horas!"


def test_falar_sem_normalizar(motor_p, cliente_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Gere leads em SP", "normalizar": False})
    motor_p.processar(job, _progresso)
    assert cliente_falso.pedidos[0]["text"] == "Gere leads em SP"
    meta = _meta(job)
    assert meta["normalizado"] is False and meta["substituicoes"] == [] and meta["texto_falado"] == "Gere leads em SP"


def test_falar_em_outro_idioma_nao_normaliza(motor_p, cliente_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Call me at 15h", "idioma": "en"})
    motor_p.processar(job, _progresso)
    assert cliente_falso.pedidos[0]["text"] == "Call me at 15h"


def test_falar_usa_o_dicionario_do_cliente(motor_p, desenhista_falso, tmp_path):
    motor_p.pronuncias.adicionar("ornamentare", "Ornamentare", "ornamentári")
    job = _job(tmp_path, "falar", {"voz": "Voz Orna", "texto": "Bem-vindo à Ornamentare.", "cliente": "ornamentare"})
    motor_p.processar(job, _progresso)
    assert desenhista_falso.falas[0]["texto"] == "Bem-vindo à Ornamentári."
    # outro cliente não enxerga o dicionário da Ornamentare
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Bem-vindo à Ornamentare.", "cliente": "prospecta"})
    motor_p.processar(job, _progresso)
    assert _meta(job)["texto_falado"] == "Bem-vindo à Ornamentare."


def test_falar_recusa_palavra_proibida(motor_p, cliente_falso, desenhista_falso, tmp_path):
    motor_p.pronuncias.proibir("ornamentare", "Ornamentari")
    job = _job(tmp_path, "falar", {"voz": "Voz Orna", "texto": "Na Ornamentari tem.", "cliente": "ornamentare",
                                   "normalizar": False})
    with pytest.raises(ErroDeJob) as erro:
        motor_p.processar(job, _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA" and "Ornamentari" in erro.value.mensagem
    assert desenhista_falso.falas == [] and "gerar" not in cliente_falso.chamadas


@pytest.mark.parametrize("parametros", [
    {"voz": "David", "texto": "Oi", "normalizar": "sim"},
    {"voz": "David", "texto": "🚀🔥"},
])
def test_falar_normalizar_invalido(motor_p, cliente_falso, tmp_path, parametros):
    with pytest.raises(ErroDeJob) as erro:
        motor_p.processar(_job(tmp_path, "falar", parametros), _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA" and "gerar" not in cliente_falso.chamadas


def test_manifest_anuncia_normalizar(motor_p):
    falar = next(c for c in motor_p.capacidades if c.nome == "falar")
    assert falar.parametros["properties"]["normalizar"]["default"] is True
