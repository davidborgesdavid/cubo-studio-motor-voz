# tests/test_api_protecao.py
from datetime import datetime

import pytest

from falsos import AUTH, QUINTA_12H, SP, transcricao, video

TRANSCREVER = {"capacidade": "transcrever", "entradas": ["entrada/podcast.mp4"]}


def test_job_gpu_na_janela_recebe_423(montar):
    cliente, _ = montar(transcricao(), agora=QUINTA_12H)
    resposta = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert resposta.status_code == 423
    assert resposta.json()["codigo"] == "JANELA_PRODUCAO"
    assert resposta.json()["detalhes"]["libera_em"] == "2026-11-12T13:00:00-03:00"


def test_job_sem_gpu_na_janela_passa(montar):
    cliente, _ = montar(video(), agora=QUINTA_12H)
    assert cliente.post("/jobs", headers=AUTH, json={"capacidade": "renderizar-hyperframes"}).status_code == 202


def test_estimativa_que_invade_a_janela_recebe_423(montar):
    cliente, _ = montar(transcricao(), agora=datetime(2026, 11, 12, 11, 0, tzinfo=SP))
    assert cliente.post("/jobs", headers=AUTH, json={**TRANSCREVER, "estimativa_s": 1800}).status_code == 423
    assert cliente.post("/jobs", headers=AUTH, json={**TRANSCREVER, "estimativa_s": 600}).status_code == 202


def test_fim_de_semana_liberado(montar):
    cliente, _ = montar(transcricao(), agora=datetime(2026, 11, 14, 12, 0, tzinfo=SP))
    assert cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).status_code == 202


def test_janela_configuravel(montar):
    cliente, _ = montar(transcricao(), agora=QUINTA_12H, janela_inicio="12:30", janela_fim="13:00")
    assert cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).status_code == 202


def test_vram_insuficiente_503(montar):
    cliente, _ = montar(transcricao(vram_livre_mb=3000))
    resposta = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert resposta.status_code == 503
    assert resposta.json()["codigo"] == "VRAM_INSUFICIENTE"
    assert resposta.json()["detalhes"] == {"vram_livre_mb": 3000, "necessario_mb": 5024}


def test_motor_sem_gpu_detectada_503(montar):
    cliente, _ = montar(transcricao(vram_livre_mb=None))
    assert cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).status_code == 503


def test_recusa_nao_cria_pasta_de_job(montar, root):
    cliente, _ = montar(transcricao(), agora=QUINTA_12H)
    cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    # historico-inicio.json nasce na subida da central (carência do histórico), não é pasta de job
    assert [p.name for p in (root / "trabalho").iterdir() if p.name != "historico-inicio.json"] == []


def test_janela_tem_precedencia_sobre_vram(montar):
    cliente, _ = montar(transcricao(vram_livre_mb=500), agora=QUINTA_12H)
    resposta = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert resposta.status_code == 423
    assert resposta.json()["codigo"] == "JANELA_PRODUCAO"
    assert resposta.json()["detalhes"]["libera_em"] == "2026-11-12T13:00:00-03:00"


def test_ocupado_tem_precedencia_sobre_vram(montar):
    motor = transcricao()
    cliente, _ = montar(motor, video())
    atual = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    motor.vram_livre_mb = 500  # o 2º do mesmo motor bate na vaga antes de olhar a VRAM
    resposta = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert resposta.status_code == 409
    assert resposta.json()["codigo"] == "OCUPADO"
    assert resposta.json()["detalhes"]["job_atual"] == atual


@pytest.mark.parametrize("health", [
    [1, 2],
    {"ok": True, "gpu": {"vram_total_mb": 12288}},
    {"ok": True, "gpu": {"vram_livre_mb": "muito"}},
    {"ok": True, "gpu": "gpu"},
])
def test_health_malformado_na_sonda_de_vram_502(montar, health):
    motor = transcricao()
    motor.health_bruto = health
    cliente, _ = montar(motor)
    resposta = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert resposta.status_code == 502
    assert resposta.json()["codigo"] == "MOTOR_INDISPONIVEL"


def test_modelo_carregado_dispensa_vram_livre(montar):
    motor = transcricao(vram_livre_mb=500)
    motor.modelo_carregado = True
    cliente, _ = montar(motor)
    assert cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).status_code == 202


# ---- VRAM que o próprio motor já ocupa (vram_residente_mb no /health) ----------------------------------------------
# transcrever pede 4000 MB; margem padrão 1024 MB.

def test_vram_do_proprio_motor_conta_como_disponivel(montar):
    motor = transcricao(vram_livre_mb=3800)  # o resto da GPU é o modelo parado do próprio motor
    motor.vram_residente_mb = {"transcrever": 4000}
    cliente, _ = montar(motor)
    assert cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).status_code == 202


def test_residente_parcial_desconta_so_o_que_ja_esta_na_gpu(montar):
    motor = transcricao(vram_livre_mb=2000)
    motor.vram_residente_mb = {"transcrever": 3000}
    cliente, _ = montar(motor)
    resposta = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert resposta.status_code == 503
    assert resposta.json()["detalhes"] == {"vram_livre_mb": 2000, "necessario_mb": 2024, "residente_mb": 3000}
    motor.vram_livre_mb = 2024
    assert cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).status_code == 202


def test_residente_maior_que_o_modelo_ainda_exige_a_margem(montar):
    motor = transcricao(vram_livre_mb=1000)
    motor.vram_residente_mb = {"transcrever": 9000}
    cliente, _ = montar(motor)
    resposta = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert resposta.status_code == 503
    assert resposta.json()["detalhes"]["necessario_mb"] == 1024


def test_motor_antigo_sem_residente_exige_o_modelo_inteiro(montar):
    motor = transcricao(vram_livre_mb=3800)
    cliente, _ = montar(motor)
    resposta = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert resposta.status_code == 503
    assert resposta.json()["detalhes"] == {"vram_livre_mb": 3800, "necessario_mb": 5024}


@pytest.mark.parametrize("residente", [
    {"outra-capacidade": 4000},
    {"transcrever": "4000"},
    {"transcrever": True},
    {"transcrever": -4000},
    {"transcrever": 4000.5},
    [4000],
    "4000",
])
def test_residente_ausente_ou_estranho_vale_zero(montar, residente):
    motor = transcricao(vram_livre_mb=3800)
    motor.vram_residente_mb = residente
    cliente, _ = montar(motor)
    resposta = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert resposta.status_code == 503  # comportamento de antes: nada de 502, nada de liberar
    assert resposta.json()["detalhes"]["necessario_mb"] == 5024


def test_pesado_de_outro_motor_ainda_esbarra_na_vram(montar):
    # a vaga é por motor, mas a GPU é uma só: quem barra a disputa é a checagem de VRAM
    cliente, _ = montar(transcricao(vram_livre_mb=500), video())
    assert cliente.post("/jobs", headers=AUTH, json={"capacidade": "renderizar-hyperframes"}).status_code == 202
    resposta = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert resposta.status_code == 503
    assert resposta.json()["codigo"] == "VRAM_INSUFICIENTE"
