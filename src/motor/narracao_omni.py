"""Fala OmniVoice da narração pelo mesmo caminho do `falar` do motor (desenhista, pronúncia da marca, tags, MP3).

A narração fica fora da fila da central: por isso a fala ocupa a vaga de job do motor enquanto dura. Assim nenhum job
do motor de voz roda ao mesmo tempo (o `falar` descarrega o Voicebox antes de usar o desenhista) e o /health mostra o
motor ocupado.

A fala roda numa thread própria com limite (`limite_fala_s`): quem chama está sob a trava da narração, e uma fala
presa não pode prendê-la para sempre. Estourado o limite, a narração recebe OMNIVOICE_INDISPONIVEL (o pedido continua
por fazer); a vaga só abre quando a fala presa de fato terminar, porque até lá ela ainda usa a GPU.
"""
from __future__ import annotations

import logging
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Protocol

from .base import ErroDeJob, Job, Motor
from .executor import Executor, MotorOcupado

log = logging.getLogger(__name__)

ESPERA_VAGA_S = 900.0  # um job pesado da fila (fala longa, clone) termina antes disso
INTERVALO_VAGA_S = 2.0
LIMITE_FALA_S = 600.0  # uma cena fala em segundos; isto cobre carregar o modelo e uma fila do desenhista
VOZ_SUMIU = frozenset({"VOZ_NAO_ENCONTRADA", "VERSAO_NAO_ENCONTRADA", "NAO_ENCONTRADO"})


class VozesOmni(Protocol):
    def listar(self) -> list[dict[str, Any]]:
        """As vozes da biblioteca (GET /vozes do desenhista). Fora do ar: ErroDeJob OMNIVOICE_INDISPONIVEL."""
        ...

    def falar(self, voz: dict[str, Any], cliente: str, texto: str, semente: int,
              esperar: Callable[[float], None]) -> bytes:
        """MP3 da fala. `voz`: nome, voz_id e versao. `esperar(s)` dorme s segundos ou levanta a parada."""
        ...


def _indisponivel() -> ErroDeJob:
    return ErroDeJob("OMNIVOICE_INDISPONIVEL", "As vozes OmniVoice não responderam agora. Nada foi gasto; tente de "
                                               "novo em instantes.")


class OmniDoMotor:
    def __init__(self, motor: Motor, executor: Executor, *, limite_fala_s: float = LIMITE_FALA_S,
                 relogio: Callable[[], float] = time.monotonic) -> None:
        self._motor = motor
        self._executor = executor
        self._limite_fala_s = limite_fala_s
        self._relogio = relogio

    def listar(self) -> list[dict[str, Any]]:
        desenhista = getattr(self._motor, "desenhista", None)
        if desenhista is None:
            return []
        try:
            return list(desenhista.listar_vozes())
        except Exception:  # noqa: BLE001 - fora do ar ou resposta ruim: a narração diz "indisponível"
            raise _indisponivel() from None

    def falar(self, voz: dict[str, Any], cliente: str, texto: str, semente: int,
              esperar: Callable[[float], None]) -> bytes:
        vaga = self._ocupar_vaga(esperar)
        resultado: dict[str, Any] = {}
        pronta = threading.Event()

        def trabalhar() -> None:
            try:
                resultado["mp3"] = self._falar(voz, cliente, texto, semente)
            except BaseException as e:  # noqa: BLE001 - vai inteira para quem chamou (inclusive a parada)
                resultado["erro"] = e
            finally:
                vaga.close()
                pronta.set()

        try:
            threading.Thread(target=trabalhar, daemon=True, name="narracao-omni").start()
        except BaseException:
            vaga.close()
            raise
        if not pronta.wait(self._limite_fala_s):
            log.error("narração: a fala OmniVoice passou de %.0f s; a vaga abre quando ela terminar",
                      self._limite_fala_s)
            raise ErroDeJob("OMNIVOICE_INDISPONIVEL", "A voz OmniVoice demorou demais para falar. Nada foi gasto; "
                                                      "tente de novo em alguns minutos.")
        if "erro" in resultado:
            raise resultado["erro"]
        return resultado["mp3"]

    def _ocupar_vaga(self, esperar: Callable[[float], None]) -> ExitStack:
        """A vaga de job do motor, esperando até ESPERA_VAGA_S. `esperar` levanta a parada da narração: ela passa
        como veio."""
        limite = self._relogio() + ESPERA_VAGA_S
        while True:
            vaga = ExitStack()
            try:
                vaga.enter_context(self._executor.reservar())
                return vaga
            except MotorOcupado:
                if self._relogio() >= limite:
                    raise ErroDeJob("VOZ_OCUPADA", "O motor de voz ficou ocupado com outro trabalho. Nada foi "
                                                   "gasto; tente de novo.") from None
            esperar(INTERVALO_VAGA_S)

    def _falar(self, voz: dict[str, Any], cliente: str, texto: str, semente: int) -> bytes:
        parametros = {"voz": voz["nome"], "texto": texto, "cliente": cliente, "pronuncia_cliente": cliente,
                      "formato": "mp3", "semente": semente, "versao": voz["versao"]}
        with tempfile.TemporaryDirectory(prefix="narracao-omni-") as tmp:
            job = Job(id="narracao-omni", capacidade="falar", entradas=[], parametros=parametros, pasta=Path(tmp))
            try:
                saidas = self._motor.processar(job, lambda fracao, etapa="": None)
            except ErroDeJob as e:
                if e.codigo in VOZ_SUMIU:
                    raise ErroDeJob("VOZ_INVALIDA", f'A voz OmniVoice "{voz["nome"]}" ({voz["versao"]}) mudou ou '
                                                    "saiu da biblioteca. Estime de novo.") from None
                if e.codigo == "ENTRADA_INVALIDA":
                    raise ErroDeJob("ENTRADA_INVALIDA", "A voz OmniVoice recusou a voz ou o texto de uma cena. "
                                                        "Confira e estime de novo.") from None
                raise _indisponivel() from None
            mp3 = next((s for s in saidas if s.suffix == ".mp3"), None)
            if mp3 is None:
                raise _indisponivel()
            return mp3.read_bytes()
