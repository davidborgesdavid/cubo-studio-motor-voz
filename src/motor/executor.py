# src/motor/executor.py
from __future__ import annotations

import logging
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .arquivos import ESTADOS_FINAIS, escrever_json, ler_json
from .base import ErroDeJob, Job, JobCancelado, Motor

log = logging.getLogger(__name__)


class MotorOcupado(Exception):
    pass


class JobJaAtivo(Exception):
    pass


class Executor:
    """Roda jobs em threads, mantém status.json e controla carregar/descarregar o modelo."""

    def __init__(self, motor: Motor, raiz: Path, ocioso_s: float = 120.0, max_simultaneos: int = 1,
                 relogio: Callable[[], float] = time.monotonic):
        self.motor = motor
        self.raiz = Path(raiz).resolve()
        self.ocioso_s = ocioso_s
        self.max_simultaneos = max_simultaneos
        self._relogio = relogio
        self._lock = threading.Lock()
        self._lock_modelo = threading.Lock()
        self._lock_status = threading.Lock()
        self._ativos = 0
        self._ids_ativos: set[str] = set()
        self._ultimo_uso: float | None = None
        self._threads: list[threading.Thread] = []
        self.carregado = False

    @property
    def ocupado(self) -> bool:
        return self._ativos > 0

    def jobs_ativos(self) -> list[str]:
        with self._lock:
            return sorted(self._ids_ativos)

    @contextmanager
    def reservar(self) -> Iterator[None]:
        """Ocupa uma vaga de job sem job da central (a fala OmniVoice da narração). Enquanto dura, a central recebe
        OCUPADO e o /health diz ocupado; não entra em `jobs_ativos`. MotorOcupado se não há vaga."""
        with self._lock:
            if self._ativos >= self.max_simultaneos:
                raise MotorOcupado("narracao")
            self._ativos += 1
        try:
            yield
        finally:
            with self._lock:
                self._ativos -= 1
                self._ultimo_uso = self._relogio()

    def iniciar(self, job_id: str) -> None:
        with self._lock:
            if job_id in self._ids_ativos:
                raise JobJaAtivo(job_id)
            if self._ativos >= self.max_simultaneos:
                raise MotorOcupado(job_id)
            self._ativos += 1
            self._ids_ativos.add(job_id)
        thread = threading.Thread(target=self._rodar, args=(job_id,), daemon=True, name=f"job-{job_id}")
        try:
            thread.start()
        except BaseException:
            with self._lock:
                self._ativos -= 1
                self._ids_ativos.discard(job_id)
            raise
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            self._threads.append(thread)

    def aguardar(self, timeout: float = 30.0) -> None:
        """Espera as threads de job terminarem (usado em testes)."""
        for thread in list(self._threads):
            thread.join(timeout)

    def _status(self, pasta: Path, **campos: Any) -> None:
        caminho = pasta / "status.json"
        with self._lock_status:
            try:
                status = ler_json(caminho)
            except FileNotFoundError:
                status = {"id": pasta.name, "status": "aceito", "progresso": 0.0, "etapa": "", "saidas": [], "erro": None}
            if status.get("status") in ESTADOS_FINAIS:
                return  # estado final (inclusive o marcado pela central) nunca é sobrescrito
            status.update(campos)
            status["atualizado_em"] = datetime.now(UTC).isoformat()
            escrever_json(caminho, status)

    def _status_final(self, pasta: Path, **campos: Any) -> None:
        try:
            self._status(pasta, **campos)
        except Exception:  # noqa: BLE001
            log.exception("falha ao gravar o status final de %s", pasta.name)

    def _log(self, pasta: Path, texto: str) -> None:
        try:
            with (pasta / "log.txt").open("a", encoding="utf-8") as arquivo:
                arquivo.write(f"[{datetime.now(UTC).isoformat()}] {texto}\n")
        except OSError:
            log.exception("falha ao gravar log.txt de %s", pasta.name)

    def _ja_finalizado(self, pasta: Path) -> bool:
        try:
            return ler_json(pasta / "status.json").get("status") in ESTADOS_FINAIS
        except FileNotFoundError:
            return False

    def _entradas(self, relativas: list[str]) -> list[Path]:
        entradas = []
        for e in relativas:
            if not (self.raiz / e).resolve().is_relative_to(self.raiz):
                raise ErroDeJob("ENTRADA_INVALIDA", f"entrada fora da raiz: {e}")
            entradas.append(self.raiz / e)
        return entradas

    def _garantir_carregado(self) -> None:
        with self._lock_modelo:
            if not self.carregado:
                try:
                    self.motor.carregar()
                except BaseException:
                    try:
                        self.motor.descarregar()
                    except Exception:  # noqa: BLE001 - melhor esforço
                        log.exception("falha ao descarregar após carregar falhar")
                    raise
                self.carregado = True

    def _rodar(self, job_id: str) -> None:
        pasta = self.raiz / "trabalho" / job_id
        try:
            if self._ja_finalizado(pasta):
                self._log(pasta, "job já finalizado pela central; ignorado")
                return
            dados = ler_json(pasta / "job.json")
            job = Job(
                id=job_id,
                capacidade=dados["capacidade"],
                entradas=self._entradas(dados.get("entradas", [])),
                parametros=dados.get("parametros", {}),
                pasta=pasta,
            )
            if self.motor.precisa_modelo(job.capacidade):
                self._status(pasta, status="rodando", progresso=0.0, etapa="carregando modelo")
                self._garantir_carregado()
                self._status(pasta, etapa="processando")
            else:  # só arquivos (ex.: pronuncia): não depende do serviço do modelo estar no ar
                self._status(pasta, status="rodando", progresso=0.0, etapa="processando")

            def progresso(fracao: float, etapa: str = "") -> None:
                if self._ja_finalizado(pasta):
                    raise JobCancelado()
                self._status(pasta, progresso=max(0.0, min(1.0, float(fracao))), etapa=etapa)

            saidas = self.motor.processar(job, progresso)
            pasta_saida = job.saida.resolve()
            relativas = []
            for s in saidas:
                caminho = Path(s).resolve()
                if not caminho.is_relative_to(pasta_saida):
                    raise ErroDeJob("SAIDA_INVALIDA", f"saída fora de {job.saida.name}/: {s}")
                relativas.append(caminho.relative_to(self.raiz).as_posix())
            self._status(pasta, status="concluido", progresso=1.0, etapa="concluído", saidas=relativas)
        except JobCancelado:
            self._log(pasta, "job finalizado pela central durante o processamento; abortado")
        except ErroDeJob as erro:
            self._log(pasta, f"erro {erro.codigo}: {erro.mensagem}")
            self._status_final(pasta, status="erro", erro={"codigo": erro.codigo, "mensagem": erro.mensagem})
        except Exception as erro:  # noqa: BLE001 - qualquer falha precisa virar status de erro
            self._log(pasta, traceback.format_exc())
            self._status_final(pasta, status="erro", erro={"codigo": "FALHA_MOTOR", "mensagem": f"{type(erro).__name__}: {erro}"})
        finally:
            with self._lock:
                self._ativos -= 1
                self._ids_ativos.discard(job_id)
                self._ultimo_uso = self._relogio()

    def talvez_descarregar(self) -> bool:
        # ordem dos locks: _lock_modelo antes de _lock
        with self._lock_modelo:
            with self._lock:
                ocioso = self._ultimo_uso is not None and self._relogio() - self._ultimo_uso >= self.ocioso_s
                deve = self.carregado and self._ativos == 0 and ocioso
            if deve:
                try:
                    self.motor.descarregar()
                except Exception:  # noqa: BLE001
                    log.exception("falha ao descarregar o modelo")
                finally:
                    self.carregado = False
                return True
        return False

    def iniciar_vigia(self, intervalo: float = 5.0) -> threading.Event:
        """Thread que descarrega o modelo quando o motor fica ocioso. Devolve o evento para parar."""
        parar = threading.Event()

        def laco() -> None:
            while not parar.wait(intervalo):
                try:
                    self.talvez_descarregar()
                except Exception:  # noqa: BLE001
                    log.exception("falha ao descarregar o modelo")

        threading.Thread(target=laco, daemon=True, name="vigia-vram").start()
        return parar
