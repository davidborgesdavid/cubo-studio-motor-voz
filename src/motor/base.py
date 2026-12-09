# src/motor/base.py
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from .contrato import Capacidade

Progresso = Callable[[float, str], None]


class ErroDeJob(Exception):
    """Erro esperado de um job (entrada ruim, parâmetro inválido). Vira status "erro" com este código."""

    def __init__(self, codigo: str, mensagem: str):
        super().__init__(mensagem)
        self.codigo = codigo
        self.mensagem = mensagem


class JobCancelado(BaseException):
    """Levantada por `progresso()` quando a central já finalizou o job. Nunca deve ser engolida pelo motor."""


@dataclass
class Job:
    id: str
    capacidade: str
    entradas: list[Path]
    parametros: dict[str, Any]
    pasta: Path

    @property
    def saida(self) -> Path:
        return self.pasta / "saida"


class Motor(ABC):
    """Todo motor herda desta classe e implementa `processar`.

    `carregar` é chamado antes do primeiro job; `descarregar` depois de `ocioso_s` sem uso e deve liberar a VRAM
    (por exemplo: `del self.modelo; gc.collect(); torch.cuda.empty_cache()`).
    """

    nome: ClassVar[str]
    versao: ClassVar[str]
    capacidades: ClassVar[list[Capacidade]]

    @property
    def usa_gpu(self) -> bool:
        return any(c.vram_mb > 0 for c in self.capacidades)

    def carregar(self) -> None:
        """Carrega modelos. Padrão: nada."""

    def descarregar(self) -> None:
        """Libera modelos e VRAM. Padrão: nada."""

    def precisa_modelo(self, capacidade: str) -> bool:
        """Se o job desta capacidade precisa de `carregar` antes. Padrão: sim. Capacidade que só mexe em arquivos
        (ex.: pronuncia) responde False e roda mesmo com o serviço do modelo fora do ar."""
        return True

    def vram_residente_mb(self) -> dict[str, int]:
        """VRAM (MB) que o motor já ocupa e que cada capacidade aproveita, ou libera antes de carregar o modelo dela.

        Vai no /health; a central desconta do `vram_mb` da capacidade. Padrão: nada (a central exige o modelo
        inteiro livre)."""
        return {}

    def vram_servicos_mb(self) -> dict[str, int]:
        """VRAM (MB) por serviço do motor, só para diagnóstico no /health. Padrão: nada."""
        return {}

    @abstractmethod
    def processar(self, job: Job, progresso: Progresso) -> list[Path]:
        """Executa o job e devolve os arquivos gerados (dentro de `job.saida`)."""
