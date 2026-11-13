# tests/contrato/test_contrato.py
"""Suíte de contrato: TODO motor do cubo-studio precisa passar nestes testes sem alterá-los."""
import pytest
from fastapi.testclient import TestClient

from motor.app import criar_app
from motor.contrato import Manifest
from motor.testes import esperar_fim, preparar_job


@pytest.fixture
def cliente(motor, root):
    app = criar_app(motor, root, ocioso_s=0, vigia=False)
    with TestClient(app) as c:
        yield c, app.state.executor


def test_manifest_valido(cliente, motor):
    c, _ = cliente
    resposta = c.get("/manifest")
    assert resposta.status_code == 200
    manifest = Manifest.model_validate(resposta.json())
    nomes = [cap.nome for cap in manifest.capacidades]
    assert nomes, "o motor precisa oferecer pelo menos uma capacidade"
    assert len(nomes) == len(set(nomes)), "capacidades repetidas"
    assert manifest.nome == motor.nome
    assert manifest.usa_gpu == any(cap.vram_mb > 0 for cap in manifest.capacidades)
    for cap in manifest.capacidades:
        assert cap.parametros.get("type") == "object"


def test_health(cliente):
    c, _ = cliente
    corpo = c.get("/health").json()
    assert corpo["ok"] is True
    assert {"ok", "modelo_carregado", "ocupado", "gpu", "jobs_ativos"} <= set(corpo)


def test_job_id_invalido_400(cliente):
    c, _ = cliente
    assert c.post("/jobs", json={"job_id": "../x"}).status_code == 400


def test_job_sem_pasta_400(cliente):
    c, _ = cliente
    assert c.post("/jobs", json={"job_id": "j_20261112_100000_abcd"}).status_code == 400


def test_capacidade_que_o_motor_nao_tem_400(cliente, root, motor):
    c, _ = cliente
    job_id = preparar_job(root, "capacidade-inexistente", motor.nome, [], {})
    assert c.post("/jobs", json={"job_id": job_id}).status_code == 400


def test_ciclo_completo(cliente, root, motor, caso_sucesso, timeout_job):
    c, _ = cliente
    capacidade, entradas, parametros = caso_sucesso
    job_id = preparar_job(root, capacidade, motor.nome, entradas, parametros)
    assert c.post("/jobs", json={"job_id": job_id}).status_code == 202
    status = esperar_fim(root, job_id, timeout_job)
    assert status["status"] == "concluido", status
    assert status["progresso"] == 1.0
    assert status["erro"] is None
    assert status["saidas"], "um job concluído precisa devolver ao menos uma saída"
    for saida in status["saidas"]:
        assert saida.startswith(f"trabalho/{job_id}/saida/")
        assert (root / saida).is_file()


def test_falha_vira_status_erro(cliente, root, motor, caso_falha, timeout_job):
    c, _ = cliente
    capacidade, entradas, parametros = caso_falha
    job_id = preparar_job(root, capacidade, motor.nome, entradas, parametros)
    assert c.post("/jobs", json={"job_id": job_id}).status_code == 202
    status = esperar_fim(root, job_id, timeout_job)
    assert status["status"] == "erro"
    assert status["erro"]["codigo"]
    assert status["erro"]["mensagem"]


def test_descarrega_depois_de_ocioso(cliente, root, motor, caso_sucesso, timeout_job):
    c, executor = cliente
    capacidade, entradas, parametros = caso_sucesso
    job_id = preparar_job(root, capacidade, motor.nome, entradas, parametros)
    c.post("/jobs", json={"job_id": job_id})
    esperar_fim(root, job_id, timeout_job)
    executor.aguardar()
    assert executor.carregado is True
    assert executor.talvez_descarregar() is True
    assert c.get("/health").json()["modelo_carregado"] is False


def test_motor_ocupado_409(motor, root, caso_sucesso):
    app = criar_app(motor, root, ocioso_s=0, max_simultaneos=0, vigia=False)
    capacidade, entradas, parametros = caso_sucesso
    job_id = preparar_job(root, capacidade, motor.nome, entradas, parametros)
    with TestClient(app) as c:
        assert c.post("/jobs", json={"job_id": job_id}).status_code == 409
