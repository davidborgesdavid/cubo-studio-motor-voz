# tests/test_executor.py
import threading
import time

import pytest

from motor.arquivos import escrever_json, ler_json
from motor.base import ErroDeJob, Motor
from motor.contrato import Capacidade
from motor.executor import Executor, MotorOcupado
from motor.testes import esperar_fim, esperar_status, preparar_job


class MotorLento(Motor):
    nome = "motor-lento"
    versao = "0.0.1"
    capacidades = [Capacidade(nome="esperar", pesada=True)]

    def __init__(self):
        self.liberar = threading.Event()
        self.carregamentos = 0
        self.descarregamentos = 0

    def carregar(self):
        self.carregamentos += 1

    def descarregar(self):
        self.descarregamentos += 1

    def processar(self, job, progresso):
        if job.parametros.get("explodir"):
            raise RuntimeError("bum")
        progresso(0.5, "metade")
        self.liberar.wait(10)
        destino = job.saida / "ok.txt"
        destino.write_text("ok", encoding="utf-8")
        return [destino]


class RelogioFalso:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def raiz(tmp_path):
    return tmp_path.resolve()


def novo_job(raiz, **parametros):
    return preparar_job(raiz, "esperar", "motor-lento", [], parametros)


def test_job_concluido_com_saidas_relativas(raiz):
    motor = MotorLento()
    motor.liberar.set()
    executor = Executor(motor, raiz)
    job_id = novo_job(raiz)
    executor.iniciar(job_id)
    status = esperar_fim(raiz, job_id)
    assert status["status"] == "concluido"
    assert status["progresso"] == 1.0
    assert status["saidas"] == [f"trabalho/{job_id}/saida/ok.txt"]


def test_status_rodando_durante_o_job(raiz):
    motor = MotorLento()
    executor = Executor(motor, raiz)
    job_id = novo_job(raiz)
    executor.iniciar(job_id)
    status = esperar_status(raiz, job_id, "rodando")
    assert status["status"] == "rodando"
    motor.liberar.set()
    executor.aguardar()


def test_recusa_segundo_job_quando_ocupado(raiz):
    motor = MotorLento()
    executor = Executor(motor, raiz)
    executor.iniciar(novo_job(raiz))
    with pytest.raises(MotorOcupado):
        executor.iniciar(novo_job(raiz))
    motor.liberar.set()
    executor.aguardar()


def test_max_simultaneos_permite_dois(raiz):
    motor = MotorLento()
    executor = Executor(motor, raiz, max_simultaneos=2)
    ids = [novo_job(raiz), novo_job(raiz)]
    for job_id in ids:
        executor.iniciar(job_id)
    motor.liberar.set()
    executor.aguardar()
    for job_id in ids:
        assert esperar_fim(raiz, job_id)["status"] == "concluido"
    assert motor.carregamentos == 1


def test_carrega_uma_vez_para_jobs_seguidos(raiz):
    motor = MotorLento()
    motor.liberar.set()
    executor = Executor(motor, raiz)
    for _ in range(2):
        executor.iniciar(novo_job(raiz))
        executor.aguardar()
    assert motor.carregamentos == 1


def test_descarrega_so_depois_do_tempo_ocioso(raiz):
    motor = MotorLento()
    motor.liberar.set()
    relogio = RelogioFalso()
    executor = Executor(motor, raiz, ocioso_s=120, relogio=relogio)
    executor.iniciar(novo_job(raiz))
    executor.aguardar()
    relogio.t = 60
    assert executor.talvez_descarregar() is False
    assert executor.carregado is True
    relogio.t = 121
    assert executor.talvez_descarregar() is True
    assert executor.carregado is False
    assert motor.descarregamentos == 1
    executor.iniciar(novo_job(raiz))
    executor.aguardar()
    assert motor.carregamentos == 2


def test_carregar_lento_nao_bloqueia_iniciar(raiz):
    class MotorCarregaLento(MotorLento):
        def __init__(self):
            super().__init__()
            self.carregando = threading.Event()
            self.soltar_carga = threading.Event()

        def carregar(self):
            self.carregando.set()
            self.soltar_carga.wait(10)
            super().carregar()

    motor = MotorCarregaLento()
    motor.liberar.set()
    executor = Executor(motor, raiz)
    executor.iniciar(novo_job(raiz))
    assert motor.carregando.wait(5)
    inicio = time.monotonic()
    with pytest.raises(MotorOcupado):
        executor.iniciar(novo_job(raiz))
    assert time.monotonic() - inicio < 1.0
    motor.soltar_carga.set()
    executor.aguardar()


def test_estado_final_nunca_e_sobrescrito(raiz):
    motor = MotorLento()
    motor.liberar.set()
    executor = Executor(motor, raiz)
    job_id = novo_job(raiz)
    caminho = raiz / "trabalho" / job_id / "status.json"
    status = ler_json(caminho)
    status.update(status="erro", erro={"codigo": "CANCELADO", "mensagem": "central"})
    escrever_json(caminho, status)
    executor.iniciar(job_id)
    executor.aguardar()
    final = ler_json(caminho)
    assert final["status"] == "erro"
    assert final["erro"]["codigo"] == "CANCELADO"


def test_falha_ao_iniciar_thread_devolve_a_vaga(raiz, monkeypatch):
    motor = MotorLento()
    executor = Executor(motor, raiz)

    def quebrado(self):
        raise RuntimeError("sem threads")

    monkeypatch.setattr(threading.Thread, "start", quebrado)
    with pytest.raises(RuntimeError):
        executor.iniciar(novo_job(raiz))
    assert executor.ocupado is False


def test_threads_terminadas_sao_podadas(raiz):
    motor = MotorLento()
    motor.liberar.set()
    executor = Executor(motor, raiz)
    for _ in range(3):
        executor.iniciar(novo_job(raiz))
        executor.aguardar()
    executor.iniciar(novo_job(raiz))
    executor.aguardar()
    assert len(executor._threads) <= 2


def test_saida_fora_da_pasta_do_job_e_recusada(raiz):
    class MotorFora(MotorLento):
        def processar(self, job, progresso):
            fora = job.pasta / "fora.txt"
            fora.write_text("x", encoding="utf-8")
            return [fora]

    executor = Executor(MotorFora(), raiz)
    job_id = novo_job(raiz)
    executor.iniciar(job_id)
    status = esperar_fim(raiz, job_id)
    assert status["status"] == "erro"
    assert status["erro"]["codigo"] == "SAIDA_INVALIDA"


def test_erro_de_job_registra_codigo_no_status_e_no_log(raiz):
    class MotorRecusa(MotorLento):
        def processar(self, job, progresso):
            raise ErroDeJob("ENTRADA_INVALIDA", "arquivo ruim")

    executor = Executor(MotorRecusa(), raiz)
    job_id = novo_job(raiz)
    executor.iniciar(job_id)
    status = esperar_fim(raiz, job_id)
    assert status["status"] == "erro"
    assert status["erro"] == {"codigo": "ENTRADA_INVALIDA", "mensagem": "arquivo ruim"}
    log_txt = (raiz / "trabalho" / job_id / "log.txt").read_text(encoding="utf-8")
    assert "ENTRADA_INVALIDA" in log_txt and "arquivo ruim" in log_txt


def test_nao_descarrega_sem_job_nem_com_job_ativo(raiz):
    motor = MotorLento()
    relogio = RelogioFalso()
    executor = Executor(motor, raiz, ocioso_s=1, relogio=relogio)
    relogio.t = 1000
    assert executor.talvez_descarregar() is False
    executor.iniciar(novo_job(raiz))
    esperar_status(raiz, next((raiz / "trabalho").iterdir()).name, "rodando")
    relogio.t = 5000
    assert executor.talvez_descarregar() is False
    motor.liberar.set()
    executor.aguardar()


def test_progresso_e_limitado_entre_0_e_1(raiz):
    vistos = []

    class MotorExagerado(MotorLento):
        def processar(self, job, progresso):
            for valor in (-5, 7):
                progresso(valor, "x")
                vistos.append(ler_json(job.pasta / "status.json")["progresso"])
            return []

    executor = Executor(MotorExagerado(), raiz)
    job_id = novo_job(raiz)
    executor.iniciar(job_id)
    esperar_fim(raiz, job_id)
    assert vistos == [0.0, 1.0]


def test_excecao_inesperada_vira_falha_motor_com_log(raiz):
    motor = MotorLento()
    executor = Executor(motor, raiz)
    job_id = novo_job(raiz, explodir=True)
    executor.iniciar(job_id)
    status = esperar_fim(raiz, job_id)
    assert status["status"] == "erro"
    assert status["erro"]["codigo"] == "FALHA_MOTOR"
    assert "RuntimeError" in (raiz / "trabalho" / job_id / "log.txt").read_text(encoding="utf-8")


def test_job_ja_finalizado_pela_central_e_ignorado(raiz):
    motor = MotorLento()
    motor.liberar.set()
    executor = Executor(motor, raiz)
    job_id = novo_job(raiz)
    caminho = raiz / "trabalho" / job_id / "status.json"
    status = ler_json(caminho)
    status.update(status="erro", erro={"codigo": "TIMEOUT", "mensagem": "central"})
    escrever_json(caminho, status)
    executor.iniciar(job_id)
    executor.aguardar()
    assert motor.carregamentos == 0
    assert ler_json(caminho)["status"] == "erro"
    assert "job já finalizado pela central; ignorado" in (raiz / "trabalho" / job_id / "log.txt").read_text(encoding="utf-8")


def test_job_marcado_erro_no_meio_aborta_no_progresso(raiz):
    chegou = threading.Event()
    continuar = threading.Event()
    passos = []

    class MotorLaco(MotorLento):
        def processar(self, job, progresso):
            for i in range(50):
                passos.append(i)
                if i == 1:
                    chegou.set()
                    continuar.wait(10)
                progresso(i / 50, f"passo {i}")
            return []

    executor = Executor(MotorLaco(), raiz)
    job_id = novo_job(raiz)
    executor.iniciar(job_id)
    assert chegou.wait(10)
    caminho = raiz / "trabalho" / job_id / "status.json"
    status = ler_json(caminho)
    status.update(status="erro", erro={"codigo": "TIMEOUT", "mensagem": "central"})
    escrever_json(caminho, status)
    continuar.set()
    executor.aguardar()
    assert len(passos) < 50
    assert ler_json(caminho)["status"] == "erro"
    assert ler_json(caminho)["erro"]["codigo"] == "TIMEOUT"


def test_lista_de_threads_so_e_alterada_com_o_lock(raiz):
    motor = MotorLento()
    motor.liberar.set()
    violacoes = []

    class ExecutorVigiado(Executor):
        @property
        def _threads(self):
            return self.__dict__["_lista"]

        @_threads.setter
        def _threads(self, valor):
            if "_lista" in self.__dict__ and not self._lock.locked():
                violacoes.append("atribuição sem lock")
            owner = self

            class Vigiada(list):
                def append(self, item):
                    if not owner._lock.locked():
                        violacoes.append("append sem lock")
                    super().append(item)

            self.__dict__["_lista"] = Vigiada(valor)

    executor = ExecutorVigiado(motor, raiz)
    executor.iniciar(novo_job(raiz))
    executor.aguardar()
    assert violacoes == []


def test_jobs_ativos_lista_o_job_enquanto_roda(raiz):
    motor = MotorLento()
    executor = Executor(motor, raiz)
    job_id = novo_job(raiz)
    assert executor.jobs_ativos() == []
    executor.iniciar(job_id)
    esperar_status(raiz, job_id, "rodando")
    assert job_id in executor.jobs_ativos()
    motor.liberar.set()
    executor.aguardar()
    assert job_id not in executor.jobs_ativos()


def test_job_cancelado_e_publico_em_base():
    from motor.base import JobCancelado

    assert issubclass(JobCancelado, BaseException)
    assert not issubclass(JobCancelado, Exception)


def test_descarregar_que_explode_ainda_marca_descarregado_e_recarrega(raiz):
    class MotorDescargaRuim(MotorLento):
        def descarregar(self):
            super().descarregar()
            raise RuntimeError("falha ao liberar")

    relogio = RelogioFalso()
    motor = MotorDescargaRuim()
    motor.liberar.set()
    executor = Executor(motor, raiz, ocioso_s=10, relogio=relogio)
    executor.iniciar(novo_job(raiz))
    executor.aguardar()
    relogio.t = 100
    assert executor.talvez_descarregar() is True
    assert executor.carregado is False
    job_id = novo_job(raiz)
    executor.iniciar(job_id)
    executor.aguardar()
    assert motor.carregamentos == 2
    assert esperar_fim(raiz, job_id)["status"] == "concluido"


def test_carregar_que_explode_chama_descarregar_uma_vez(raiz):
    class MotorCargaRuim(MotorLento):
        def carregar(self):
            super().carregar()
            raise RuntimeError("sem pesos")

    motor = MotorCargaRuim()
    executor = Executor(motor, raiz)
    job_id = novo_job(raiz)
    executor.iniciar(job_id)
    status = esperar_fim(raiz, job_id)
    executor.aguardar()
    assert status["status"] == "erro"
    assert status["erro"]["codigo"] == "FALHA_MOTOR"
    assert motor.descarregamentos == 1
    assert executor.carregado is False


def test_mesmo_job_id_duas_vezes_levanta_job_ja_ativo(raiz):
    from motor.executor import JobJaAtivo

    motor = MotorLento()
    executor = Executor(motor, raiz, max_simultaneos=2)
    job_id = novo_job(raiz)
    executor.iniciar(job_id)
    with pytest.raises(JobJaAtivo):
        executor.iniciar(job_id)
    motor.liberar.set()
    executor.aguardar()


def test_entrada_fora_da_raiz_e_recusada(raiz):
    motor = MotorLento()
    motor.liberar.set()
    executor = Executor(motor, raiz)
    job_id = preparar_job(raiz, "esperar", "motor-lento", ["../fora.txt"], {})
    executor.iniciar(job_id)
    status = esperar_fim(raiz, job_id)
    assert status["status"] == "erro"
    assert status["erro"]["codigo"] == "ENTRADA_INVALIDA"


def test_capacidade_que_nao_precisa_do_modelo_nao_carrega(raiz):
    class MotorLeve(MotorLento):
        capacidades = [Capacidade(nome="esperar", pesada=True), Capacidade(nome="leve", pesada=False)]

        def precisa_modelo(self, capacidade):
            return capacidade != "leve"

        def carregar(self):
            raise RuntimeError("serviço do modelo fora do ar")

    motor = MotorLeve()
    motor.liberar.set()
    executor = Executor(motor, raiz)
    job_id = preparar_job(raiz, "leve", "motor-lento", [], {})
    executor.iniciar(job_id)
    status = esperar_fim(raiz, job_id)
    assert status["status"] == "concluido"
    assert executor.carregado is False


def test_reservar_ocupa_a_vaga_e_devolve(tmp_path):
    ex = Executor(MotorLento(), tmp_path, max_simultaneos=1)
    with ex.reservar():
        assert ex.ocupado
        with pytest.raises(MotorOcupado):
            with ex.reservar():
                pass
        with pytest.raises(MotorOcupado):
            ex.iniciar("job-x")
    assert not ex.ocupado and ex.jobs_ativos() == []
    with ex.reservar():  # a vaga voltou
        pass
