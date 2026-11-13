# tests/test_base.py
import pytest

from motor.base import Job, Motor
from motor.contrato import Capacidade, Manifest
from motor.testes import preparar_job
from motor.arquivos import ID_JOB, ler_json


class MotorGpu(Motor):
    nome = "motor-gpu"
    versao = "0.0.1"
    capacidades = [Capacidade(nome="pensar", pesada=True, vram_mb=3000)]

    def processar(self, job, progresso):
        return []


def test_motor_com_vram_usa_gpu():
    assert MotorGpu().usa_gpu is True


def test_manifest_valida_capacidades():
    m = Manifest(nome="x", versao="1", usa_gpu=False, capacidades=[Capacidade(nome="a", pesada=False)])
    assert m.capacidades[0].parametros == {"type": "object"}
    assert m.capacidades[0].vram_mb == 0


def test_vram_negativa_e_recusada():
    with pytest.raises(ValueError):
        Capacidade(nome="a", pesada=True, vram_mb=-1)


def test_preparar_job_cria_formato_da_central(tmp_path):
    job_id = preparar_job(tmp_path, "pensar", "motor-gpu", ["entrada/a.txt"], {"x": 1})
    assert ID_JOB.match(job_id)
    pasta = tmp_path / "trabalho" / job_id
    assert ler_json(pasta / "job.json")["entradas"] == ["entrada/a.txt"]
    assert ler_json(pasta / "status.json")["status"] == "aceito"
    assert (pasta / "saida").is_dir()


def test_job_expoe_pasta_de_saida(tmp_path):
    job = Job(id="j", capacidade="c", entradas=[], parametros={}, pasta=tmp_path)
    assert job.saida == tmp_path / "saida"
