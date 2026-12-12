"""VRAM que o motor de voz já ocupa (voicebox + desenhista) e descarga dos modelos parados.

A central só libera um job de GPU quando há VRAM livre para o modelo inteiro; sem saber que quem ocupa a GPU é o
próprio motor (modelo carregado e parado), a fila ficava esperando a si mesma.
"""
import pytest
from fastapi.testclient import TestClient

from desenhista import ocioso as O
from motor.app import criar_app
from motor.desenhista import DesenhistaIndisponivel
from motor.vigia_voicebox import descarregar_apos_s
from motor.voicebox import VoiceboxIndisponivel
from motor.testes import esperar_fim, preparar_job


@pytest.fixture
def app_cliente(motor, root):
    app = criar_app(motor, root, ocioso_s=3600, vigia=False)
    with TestClient(app) as c:
        yield c
        app.state.executor.aguardar()


# ---- /health ---------------------------------------------------------------------------------------------------

def test_health_informa_a_vram_residente_por_servico_e_por_capacidade(app_cliente, cliente_falso, desenhista_falso):
    cliente_falso.vram_usada_mb = 3900.7
    desenhista_falso.vram_mb = 4100
    corpo = app_cliente.get("/health").json()
    assert corpo["vram_servicos_mb"] == {"voicebox": 3900, "desenhista": 4100}
    # o motor reaproveita ou libera tudo o que segura antes de carregar outro modelo: conta a soma
    assert corpo["vram_residente_mb"] == {"falar": 8000, "clonar-voz": 8000, "desenhar-voz": 8000,
                                         "amostra-voz": 8000}


def test_servico_fora_do_ar_conta_zero(app_cliente, cliente_falso, desenhista_falso):
    cliente_falso.vram_usada_mb = 3000
    desenhista_falso.erro = DesenhistaIndisponivel("fora")
    corpo = app_cliente.get("/health").json()
    assert corpo["ok"] is True
    assert corpo["vram_servicos_mb"] == {"voicebox": 3000, "desenhista": 0}
    assert corpo["vram_residente_mb"]["falar"] == 3000

    cliente_falso.erro = VoiceboxIndisponivel("fora")
    desenhista_falso.erro = None
    desenhista_falso.vram_mb = 2000
    motor = app_cliente.app.state.executor.motor
    motor._residente_cache = None  # sem esperar o cache vencer
    assert app_cliente.get("/health").json()["vram_servicos_mb"] == {"voicebox": 0, "desenhista": 2000}


@pytest.mark.parametrize("valor", [None, "muito", True, -5])
def test_valor_estranho_do_voicebox_conta_zero(motor, cliente_falso, valor):
    cliente_falso.vram_usada_mb = valor
    assert motor.vram_servicos_mb()["voicebox"] == 0


def test_residente_fica_em_cache_alguns_segundos(cliente_falso, desenhista_falso):
    from motor.voz import MotorVoz

    agora = [100.0]
    motor = MotorVoz(cliente_falso, desenhista=desenhista_falso, relogio=lambda: agora[0])
    motor.vram_residente_mb()
    motor.vram_residente_mb()
    assert cliente_falso.chamadas.count("saude") == 1
    agora[0] += 60
    motor.vram_residente_mb()
    assert cliente_falso.chamadas.count("saude") == 2


# ---- antes de cada job: libera o que o job não vai usar ----------------------------------------------------------

def test_fala_omnivoice_descarrega_o_voicebox_antes(motor, root, cliente_falso, desenhista_falso):
    cliente_falso.modelos_estado[0]["loaded"] = True
    app = criar_app(motor, root, ocioso_s=3600, vigia=False)
    job = preparar_job(root, "falar", "motor-voz", [], {"voz": "Cubo Doce 1", "texto": "Olá."})
    with TestClient(app) as c:
        c.post("/jobs", json={"job_id": job})
        assert esperar_fim(root, job)["status"] == "concluido"
    assert cliente_falso.descarregados == ["qwen-tts-1.7B"]
    assert desenhista_falso.descarregamentos == 0


def test_fala_no_voicebox_descarrega_o_desenhista_e_o_whisper_antes(motor, root, cliente_falso, desenhista_falso):
    cliente_falso.modelos_estado.append({"model_name": "whisper-turbo", "loaded": True})
    cliente_falso.modelos_estado[1]["loaded"] = True  # chatterbox (o motor do perfil): fica
    app = criar_app(motor, root, ocioso_s=3600, vigia=False)
    job = preparar_job(root, "falar", "motor-voz", [], {"voz": "David", "texto": "Olá."})
    with TestClient(app) as c:
        c.post("/jobs", json={"job_id": job})
        assert esperar_fim(root, job)["status"] == "concluido"
    assert desenhista_falso.descarregamentos == 1
    assert cliente_falso.descarregados == ["whisper-turbo"]


def test_desenhar_descarrega_o_voicebox_antes(motor, root, cliente_falso, desenhista_falso):
    cliente_falso.modelos_estado[1]["loaded"] = True
    app = criar_app(motor, root, ocioso_s=3600, vigia=False)
    job = preparar_job(root, "desenhar-voz", "motor-voz", [], {"descricao": "feminina, jovem"})
    with TestClient(app) as c:
        c.post("/jobs", json={"job_id": job})
        assert esperar_fim(root, job)["status"] == "concluido"
    assert cliente_falso.descarregados == ["chatterbox-tts"]


# ---- tempo parado até descarregar --------------------------------------------------------------------------------

@pytest.mark.parametrize("ambiente,esperado", [
    ({}, 600.0),
    ({"VOZ_DESCARREGAR_APOS_S": "30"}, 30.0),
    ({"VOICEBOX_OCIOSO_S": "45"}, 45.0),
    ({"VOZ_DESCARREGAR_APOS_S": "30", "VOICEBOX_OCIOSO_S": "45"}, 30.0),
    ({"VOZ_DESCARREGAR_APOS_S": "0"}, 0.0),
])
def test_vigia_do_voicebox_le_voz_descarregar_apos_s(ambiente, esperado):
    assert descarregar_apos_s(ambiente) == esperado


@pytest.mark.parametrize("ambiente,esperado", [
    ({}, 600.0),
    ({"VOZ_DESCARREGAR_APOS_S": "120"}, 120.0),
    ({"DESENHISTA_OCIOSO_S": "300"}, 300.0),
    ({"VOZ_DESCARREGAR_APOS_S": "120", "DESENHISTA_OCIOSO_S": "300"}, 120.0),
])
def test_desenhista_le_voz_descarregar_apos_s(ambiente, esperado):
    assert O.descarregar_apos_s(ambiente) == esperado


@pytest.mark.parametrize("carregado,parado_s,limite,deve", [
    (True, 601, 600, True),
    (True, 599, 600, False),
    (False, 10_000, 600, False),
    (True, 10_000, 0, False),  # 0 desliga
])
def test_desenhista_deve_descarregar(carregado, parado_s, limite, deve):
    assert O.deve_descarregar(carregado, ultimo_uso=1000.0, agora=1000.0 + parado_s, limite_s=limite) is deve


class _Cuda:
    def __init__(self, disponivel, reservado):
        self._disponivel, self._reservado = disponivel, reservado

    def is_available(self):
        return self._disponivel

    def memory_reserved(self):
        return self._reservado


class _Torch:
    def __init__(self, disponivel=True, reservado=0):
        self.cuda = _Cuda(disponivel, reservado)


def test_desenhista_mede_a_vram_reservada():
    assert O.vram_mb(_Torch(reservado=3 * 2**30 + 5)) == 3072
    assert O.vram_mb(_Torch(disponivel=False, reservado=999 * 2**20)) == 0
