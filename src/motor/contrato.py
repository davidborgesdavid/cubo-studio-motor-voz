# src/motor/contrato.py
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class Capacidade(BaseModel):
    nome: str
    pesada: bool
    vram_mb: int = Field(default=0, ge=0)
    parametros: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})


class Manifest(BaseModel):
    nome: str
    versao: str
    usa_gpu: bool
    capacidades: list[Capacidade]
