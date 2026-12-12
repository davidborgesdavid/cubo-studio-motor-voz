# tests/test_api_rede_sem_trava.py — nenhuma chamada de rede (/health, /manifest, POST) com `controle.lock` tomado
import pytest

from falsos import AUTH, transcricao, video

TRANSCREVER = {"capacidade": "transcrever", "entradas": ["entrada/podcast.mp4"]}
CORTAR = {"capacidade": "cortar"}


@pytest.fixture
def espionado(montar):
    """(cliente, motores, vistos): `vistos` recebe (método, caminho, lock tomado?) de cada pedido aos motores e
    ("atualizar", lock tomado?) de cada registro.atualizar()."""
    motores = [transcricao(), video()]
    cliente, relogio = montar(*motores)
    controle = cliente.app.state.controle
    vistos = []
    for motor in motores:
        motor.espiao = lambda req: vistos.append((req.method, req.url.path, controle.lock.locked()))
    original = controle.registro.atualizar
    controle.registro.atualizar = lambda: (vistos.append(("atualizar", controle.lock.locked())), original())[1]
    return cliente, motores, vistos, relogio


def _sem_trava(vistos):
    assert vistos, "nenhuma rede vista: o teste não exercitou nada"
    assert not any(v[-1] for v in vistos), vistos


def test_post_leve_e_pesado_sem_fila_fazem_rede_sem_trava(espionado):
    cliente, (motor, motor_video), vistos, _ = espionado
    assert cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).status_code == 202
    assert cliente.post("/jobs", headers=AUTH, json=CORTAR).status_code == 202
    assert cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).status_code == 409  # vaga ocupada (com /health)
    assert ("POST", "/jobs", False) in vistos and ("GET", "/health", False) in vistos
    _sem_trava(vistos)


def test_get_job_e_estado_fazem_rede_sem_trava(espionado):
    cliente, _, vistos, _ = espionado
    pesado = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    cliente.post("/jobs", headers=AUTH, json=CORTAR)
    vistos.clear()
    assert cliente.get(f"/jobs/{pesado}", headers=AUTH).json()["status"] == "aceito"
    assert cliente.get("/estado", headers=AUTH).json()["trava"]["ocupada"] is True
    assert ("GET", "/health", False) in vistos
    _sem_trava(vistos)


def test_motor_sumido_do_registro_atualiza_sem_trava(espionado):
    cliente, (motor, _), vistos, relogio = espionado
    pesado = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    motor.vivo = False
    cliente.app.state.controle.registro.atualizar()  # o motor sai do registro
    vistos.clear()
    cliente.get(f"/jobs/{pesado}", headers=AUTH)
    cliente.get("/estado", headers=AUTH)
    assert any(v[0] == "atualizar" for v in vistos)
    _sem_trava(vistos)
