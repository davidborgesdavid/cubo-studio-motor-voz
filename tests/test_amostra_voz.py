"""amostra-voz: a frase padrão da biblioteca em cada voz OmniVoice, guardada pelo desenhista."""
import json

import httpx
import pytest

from motor.base import ErroDeJob, Job
from motor.desenhista import ClienteDesenhista
from motor.voz import MotorVoz


def _job(tmp_path, capacidade, parametros):
    pasta = tmp_path / "trabalho" / "j1"
    (pasta / "saida").mkdir(parents=True, exist_ok=True)
    return Job(id="j1", capacidade=capacidade, entradas=[], parametros=parametros, pasta=pasta)


def _progresso(fracao, etapa=""):
    pass


def test_amostra_voz_pede_ao_desenhista_e_grava_o_resultado(motor, desenhista_falso, tmp_path):
    job = _job(tmp_path, "amostra-voz", {"voz_id": "compartilhadas/cubo-doce-1"})
    saidas = motor.processar(job, _progresso)
    assert saidas == [job.saida / "amostra.json"]
    assert desenhista_falso.amostras_pedidas == [{"voz_id": "compartilhadas/cubo-doce-1", "versao": None,
                                                  "refazer": False}]
    assert json.loads(saidas[0].read_text(encoding="utf-8"))["arquivo"] == "amostras/compartilhadas/cubo-doce-1/v1.wav"


@pytest.mark.parametrize("parametros", [{}, {"voz_id": "../x"}, {"voz_id": "Compartilhadas/x"},
                                        {"voz_id": "a/b", "versao": "2"}, {"voz_id": "a/b", "refazer": "sim"}])
def test_amostra_voz_recusa_parametros(motor, desenhista_falso, tmp_path, parametros):
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(_job(tmp_path, "amostra-voz", parametros), _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA" and desenhista_falso.amostras_pedidas == []


def test_amostra_voz_sem_desenhista(cliente_falso, tmp_path):
    with pytest.raises(ErroDeJob) as erro:
        MotorVoz(cliente_falso).processar(_job(tmp_path, "amostra-voz", {"voz_id": "a/b"}), _progresso)
    assert erro.value.codigo == "FALHA_FERRAMENTA"


def test_capacidade_no_manifest(motor):
    cap = next(c for c in motor.capacidades if c.nome == "amostra-voz")
    assert cap.pesada and cap.vram_mb > 0 and cap.parametros["required"] == ["voz_id"]


def test_listar_passa_a_amostra(motor, desenhista_falso, tmp_path):
    desenhista_falso.vozes[0]["amostra"] = "amostras/compartilhadas/cubo-doce-1/v1.wav"
    saidas = motor.processar(_job(tmp_path, "listar-vozes", {}), _progresso)
    vozes = {v["nome"]: v for v in json.loads(saidas[0].read_text(encoding="utf-8"))["vozes"]}
    assert vozes["Cubo Doce 1"]["amostra"] == "amostras/compartilhadas/cubo-doce-1/v1.wav"
    assert "amostra" not in vozes["David"]


def test_cliente_desenhista_gerar_amostra():
    pedidos = []

    def responder(req):
        pedidos.append((req.method, req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"gerada": True})

    c = ClienteDesenhista("http://desenhista:8100", transporte=httpx.MockTransport(responder))
    assert c.gerar_amostra("compartilhadas/x", "v2", True) == {"gerada": True}
    assert pedidos == [("POST", "/amostras", {"voz_id": "compartilhadas/x", "refazer": True, "versao": "v2"})]
