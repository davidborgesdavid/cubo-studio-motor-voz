"""Fala OmniVoice da narração pelo mesmo caminho do `falar` do motor (desenhista, pronúncia da marca, tags, MP3)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol


class VozesOmni(Protocol):
    def listar(self) -> list[dict[str, Any]]:
        """As vozes da biblioteca (GET /vozes do desenhista). Fora do ar: ErroDeJob OMNIVOICE_INDISPONIVEL."""
        ...

    def falar(self, voz: dict[str, Any], cliente: str, texto: str, semente: int,
              esperar: Callable[[float], None]) -> bytes:
        """MP3 da fala. `voz`: nome, voz_id e versao. `esperar(s)` dorme s segundos ou levanta a parada."""
        ...
