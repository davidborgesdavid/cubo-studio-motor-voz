# tests/test_app.py
import threading

import pytest
from fastapi.testclient import TestClient

from motor.app import criar_app
from motor.arquivos import escrever_json, ler_json
from motor.base import Motor
from motor.contrato import Capacidade
from motor.testes import esperar_status, preparar_job


class MotorBloqueado(Motor):
    nome = "motor-bloqueado"
    versao = "0.0.1"
    capacidades = [Capacidade(nome="esperar", pesada=False)]

    def __init__(self):
        self.liberar = threading.Event()

    def processar(self, job, progresso):
        self.liberar.wait(10)
        return []


@pytest.fixture
def raiz(tmp_path):
    return tmp_path.resolve()


@pytest.fixture
def motor():
    m = MotorBloqueado()
    yield m
    m.liberar.set()


@pytest.fixture
def cliente(motor, raiz):
    app = criar_app(motor, raiz, ocioso_s=0, max_simultaneos=2, vigia=False)
    with TestClient(app) as c:
        yield c
        motor.liberar.set()
        app.state.executor.aguardar()


def test_job_ja_finalizado_409(cliente, raiz):
    job_id = preparar_job(raiz, "esperar", "motor-bloqueado", [], {})
    caminho = raiz / "trabalho" / job_id / "status.json"
    status = ler_json(caminho)
    status["status"] = "erro"
    escrever_json(caminho, status)
    resposta = cliente.post("/jobs", json={"job_id": job_id})
    assert resposta.status_code == 409
    assert resposta.json()["codigo"] == "JA_FINALIZADO"


def test_job_ja_ativo_409_ocupado(cliente, raiz):
    job_id = preparar_job(raiz, "esperar", "motor-bloqueado", [], {})
    assert cliente.post("/jobs", json={"job_id": job_id}).status_code == 202
    esperar_status(raiz, job_id, "rodando")
    resposta = cliente.post("/jobs", json={"job_id": job_id})
    assert resposta.status_code == 409
    assert resposta.json()["codigo"] == "OCUPADO"
    assert cliente.get("/health").json()["jobs_ativos"] == [job_id]


@pytest.mark.parametrize("conteudo", ["{nao e json", ""])
def test_job_json_corrompido_400(cliente, raiz, conteudo):
    job_id = preparar_job(raiz, "esperar", "motor-bloqueado", [], {})
    (raiz / "trabalho" / job_id / "job.json").write_text(conteudo, encoding="utf-8")
    resposta = cliente.post("/jobs", json={"job_id": job_id})
    assert resposta.status_code == 400
    assert resposta.json()["codigo"] == "ENTRADA_INVALIDA"
