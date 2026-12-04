"""Fixtures do motor-voz e da suíte de contrato (Voicebox substituído por um cliente falso)."""
import pytest

from motor.voz import MotorVoz
from tests.falso import ClienteFalso, DesenhistaFalso


@pytest.fixture
def root(tmp_path):
    for nome in ("entrada", "trabalho", "saida"):
        (tmp_path / nome).mkdir()
    return tmp_path.resolve()


@pytest.fixture
def cliente_falso():
    return ClienteFalso()


@pytest.fixture
def desenhista_falso():
    return DesenhistaFalso()


@pytest.fixture
def motor(cliente_falso, desenhista_falso):
    return MotorVoz(cliente_falso, timeout_s=30, intervalo_s=0.01, desenhista=desenhista_falso)


@pytest.fixture
def caso_sucesso(root):
    """(capacidade, entradas relativas, parâmetros) de um job que deve terminar em "concluido"."""
    return "falar", [], {"voz": "David", "texto": "Olá, mundo."}


@pytest.fixture
def caso_falha(root):
    """(capacidade, entradas relativas, parâmetros) de um job que deve terminar em "erro"."""
    return "falar", [], {"voz": "Ninguém", "texto": "Olá."}


@pytest.fixture
def timeout_job():
    return 30
