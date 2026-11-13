# src/motor/testes.py
"""Helpers que simulam a central nos testes de qualquer motor."""
from __future__ import annotations

import secrets
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .arquivos import ESTADOS_FINAIS, escrever_json, ler_json


def preparar_job(raiz: Path, capacidade: str, motor: str, entradas: list[str], parametros: dict[str, Any]) -> str:
    agora = datetime.now(UTC)
    job_id = f"j_{agora:%Y%m%d_%H%M%S}_{secrets.token_hex(2)}"
    pasta = raiz / "trabalho" / job_id
    (pasta / "saida").mkdir(parents=True)
    iso = agora.isoformat()
    escrever_json(pasta / "job.json", {
        "id": job_id, "capacidade": capacidade, "motor": motor,
        "entradas": entradas, "parametros": parametros, "criado_em": iso,
    })
    escrever_json(pasta / "status.json", {
        "id": job_id, "capacidade": capacidade, "motor": motor, "status": "aceito",
        "progresso": 0.0, "etapa": "", "saidas": [], "erro": None, "criado_em": iso, "atualizado_em": iso,
    })
    return job_id


def esperar_fim(raiz: Path, job_id: str, timeout: float = 60.0) -> dict[str, Any]:
    caminho = raiz / "trabalho" / job_id / "status.json"
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        status = ler_json(caminho)
        if status["status"] in ESTADOS_FINAIS:
            return status
        time.sleep(0.05)
    raise TimeoutError(f"job {job_id} não terminou em {timeout}s")


def esperar_status(raiz: Path, job_id: str, estado: str, timeout: float = 10.0) -> dict[str, Any]:
    caminho = raiz / "trabalho" / job_id / "status.json"
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        status = ler_json(caminho)
        if status["status"] == estado:
            return status
        time.sleep(0.02)
    raise TimeoutError(f"job {job_id} não chegou a '{estado}' em {timeout}s")
