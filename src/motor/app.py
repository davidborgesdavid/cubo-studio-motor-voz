# src/motor/app.py
from __future__ import annotations

import asyncio
import json
import signal
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, SecretStr

from .arquivos import ESTADOS_FINAIS, ID_JOB, ler_json
from .base import Motor
from .contrato import Manifest
from .executor import Executor, JobJaAtivo, MotorOcupado
from .gpu import info_gpu
from .narracao import Narracao
from . import narracao_rotas
from .narracao_rotas import registrar_narracao


class PedidoJob(BaseModel):
    job_id: str


def _erro(status: int, codigo: str, mensagem: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"codigo": codigo, "mensagem": mensagem})


class _Parada:
    """Hora (relógio monotônico) do primeiro sinal de parada, se veio um."""
    desde: float | None = None


def _parar_ao_receber_sinal(narracao: Narracao, parada: _Parada) -> None:
    """A uvicorn espera as conexões abertas antes de chamar o fim do lifespan: um `gerar` esperando seguraria a parada
    e deixaria sair pedidos novos. Por isso `parar()` roda já no sinal (numa thread: o manipulador não pode pegar
    o mutex da narração, que a thread principal pode estar segurando) e a hora do sinal é guardada: o prazo da espera
    conta dela, não do fim do lifespan. A uvicorn recebe o sinal mesmo se a thread não puder ser criada.
    Só na thread principal."""
    if threading.current_thread() is not threading.main_thread():
        return
    for sinal in (signal.SIGTERM, signal.SIGINT):
        anterior = signal.getsignal(sinal)
        if not callable(anterior):
            continue

        def manipulador(num, quadro, anterior=anterior):
            if parada.desde is None:
                parada.desde = time.monotonic()
            try:
                threading.Thread(target=narracao.parar, name="narracao-parar").start()
            finally:
                anterior(num, quadro)
        signal.signal(sinal, manipulador)


async def _esperar_geracao(narracao: Narracao, parada: _Parada) -> None:
    """Espera a geração em curso, até ESPERA_PARADA_S depois do sinal (sem sinal, depois de agora). O total tem de
    caber no stop_grace_period do compose (190 s)."""
    limite = (parada.desde if parada.desde is not None else time.monotonic()) + narracao_rotas.ESPERA_PARADA_S
    while narracao.gerando and time.monotonic() < limite:
        await asyncio.sleep(0.2)


def criar_app(motor: Motor, raiz: Path, ocioso_s: float = 120.0, max_simultaneos: int = 1,
              vigia: bool = True, narracao: Narracao | None = None, narracao_chave: SecretStr | None = None,
              narracao_motivo: str | None = None) -> FastAPI:
    raiz = Path(raiz).resolve()
    executor = Executor(motor, raiz, ocioso_s=ocioso_s, max_simultaneos=max_simultaneos)
    nomes = {c.nome for c in motor.capacidades}

    @asynccontextmanager
    async def ciclo(_app: FastAPI):
        parar = executor.iniciar_vigia() if vigia else None
        parada = _Parada()
        if narracao is not None:
            _parar_ao_receber_sinal(narracao, parada)
        yield
        # A uvicorn encerra o processo ao fim do desligamento sem esperar a thread da geração: sem esta espera, uma
        # voz já enviada e paga se perderia. Primeiro `parar()`: nenhum pedido novo sai; o que está no ar termina e é
        # gravado, o resto fica a enviar. Depois espera só se há geração em curso.
        if narracao is not None:
            await asyncio.to_thread(narracao.parar)
            await _esperar_geracao(narracao, parada)
        if parar is not None:
            parar.set()

    app = FastAPI(title=f"cubo-studio {motor.nome}", lifespan=ciclo)
    app.state.executor = executor

    @app.get("/manifest")
    def manifest() -> dict[str, Any]:
        return Manifest(nome=motor.nome, versao=motor.versao, usa_gpu=motor.usa_gpu,
                        capacidades=motor.capacidades).model_dump()

    @app.get("/health")
    def health() -> dict[str, Any]:
        saude = {"ok": True, "modelo_carregado": executor.carregado, "ocupado": executor.ocupado, "gpu": info_gpu(),
                "jobs_ativos": executor.jobs_ativos(), "vram_residente_mb": motor.vram_residente_mb(),
                "vram_servicos_mb": motor.vram_servicos_mb()}
        if narracao is not None:
            saude["narracao"] = {"ligada": narracao.ligada, "gerando": narracao.gerando}
        return saude

    if narracao is not None and narracao_chave is not None:
        registrar_narracao(app, narracao, narracao_chave, narracao_motivo)

    @app.post("/jobs", status_code=202, response_model=None)
    def receber(pedido: PedidoJob) -> dict[str, Any] | JSONResponse:
        if not ID_JOB.match(pedido.job_id):
            return _erro(400, "ENTRADA_INVALIDA", "job_id inválido")
        arquivo = raiz / "trabalho" / pedido.job_id / "job.json"
        if not arquivo.is_file():
            return _erro(400, "ENTRADA_INVALIDA", "job.json não encontrado")
        try:
            dados = json.loads(arquivo.read_text(encoding="utf-8"))  # leitura única, sem laço de repetição
        except (json.JSONDecodeError, OSError):
            return _erro(400, "ENTRADA_INVALIDA", "job.json ilegível")
        if not isinstance(dados, dict) or dados.get("capacidade") not in nomes:
            return _erro(400, "ENTRADA_INVALIDA", "capacidade não oferecida por este motor")
        try:
            if ler_json(arquivo.with_name("status.json")).get("status") in ESTADOS_FINAIS:
                return _erro(409, "JA_FINALIZADO", "job já finalizado")
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            pass
        try:
            executor.iniciar(pedido.job_id)
        except JobJaAtivo:
            return _erro(409, "OCUPADO", "job já está em execução")
        except MotorOcupado:
            return _erro(409, "OCUPADO", "motor ocupado")
        return {"aceito": True}

    return app
