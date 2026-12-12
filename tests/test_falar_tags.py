"""falar com tags no roteiro: pausa vira trechos emendados com silêncio, pronúncia pontual, sons só OmniVoice
liberados; nenhuma tag chega crua ao modelo."""
import json
import wave

import pytest

from motor.base import ErroDeJob, Job
from motor.voz import MotorVoz


def _job(tmp_path, parametros):
    pasta = tmp_path / "trabalho" / "j1"
    (pasta / "saida").mkdir(parents=True, exist_ok=True)
    return Job(id="j1", capacidade="falar", entradas=[], parametros=parametros, pasta=pasta)


def _progresso(fracao, etapa=""):
    pass


def _meta(job):
    return json.loads((job.saida / "fala.json").read_text(encoding="utf-8"))


def _quadros(arquivo):
    with wave.open(str(arquivo), "rb") as w:
        return w.getnframes()


@pytest.fixture
def motor_t(cliente_falso, desenhista_falso, tmp_path):
    return MotorVoz(cliente_falso, timeout_s=30, intervalo_s=0.01, desenhista=desenhista_falso,
                    pronuncia_dir=tmp_path / "pronuncia", sons_liberados=frozenset({"risada"}))


def test_omnivoice_com_pausa_gera_trechos_e_emenda(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Oi, tudo bem? [pausa] Agora vamos."})
    saidas = motor_t.processar(job, _progresso)
    assert [f["texto"] for f in desenhista_falso.falas] == ["Oi, tudo bem?", "Agora vamos."]
    assert [f["semente"] for f in desenhista_falso.falas] == [0, 0]
    assert saidas == [job.saida / "fala.wav", job.saida / "fala.json"]
    assert _quadros(saidas[0]) == 4800 + 6400 + 4800  # 0,3 s + 0,4 s de silêncio + 0,3 s (16 kHz)
    assert not list(job.saida.glob("fala.parte-*"))
    meta = _meta(job)
    assert meta["texto_falado"] == "Oi, tudo bem?\nAgora vamos."
    assert meta["tags"] == {"pausas": [0.4], "sons": [], "pronuncias": 0}


def test_pronuncia_pontual(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "A {SGT|ésse gê tê} chegou"})
    motor_t.processar(job, _progresso)
    assert desenhista_falso.falas[0]["texto"] == "A ésse gê tê chegou."
    assert {"termo": "SGT", "falado": "ésse gê tê"} in _meta(job)["substituicoes"]


def test_som_liberado_vira_tag_do_omnivoice(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Eu ri [risada] muito"})
    motor_t.processar(job, _progresso)
    assert desenhista_falso.falas[0]["texto"] == "Eu ri [laughter] muito."
    assert _meta(job)["tags"]["sons"] == ["risada"]


def test_som_nao_liberado_sai_com_aviso(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Ah [suspiro] bom"})
    motor_t.processar(job, _progresso)
    assert desenhista_falso.falas[0]["texto"] == "Ah bom."
    assert "[suspiro] ainda não foi liberado (laboratório); saiu do texto" in _meta(job)["avisos"]


def test_sem_normalizar_as_tags_tambem_saem(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "A {SGT|ésse gê tê} [pausa] B", "normalizar": False})
    motor_t.processar(job, _progresso)
    assert [f["texto"] for f in desenhista_falso.falas] == ["A ésse gê tê", "B"]


def test_so_tags_sem_texto_e_erro(motor_t, desenhista_falso, tmp_path):
    with pytest.raises(ErroDeJob) as erro:
        motor_t.processar(_job(tmp_path, {"voz": "Cubo Doce 1", "texto": "[pausa] [risada]"}), _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA" and desenhista_falso.falas == []


def test_sem_tags_continua_um_pedido_so(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Live às 15h!"})
    motor_t.processar(job, _progresso)
    assert [f["texto"] for f in desenhista_falso.falas] == ["Laive às quinze horas!"]
    assert "tags" not in _meta(job)
