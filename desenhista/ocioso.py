"""Quando o desenhista tira o modelo da GPU e quanto de VRAM ele ocupa (só biblioteca padrão: testável sem torch)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

PADRAO_S = 600.0


def descarregar_apos_s(ambiente: Mapping[str, str]) -> float:
    """Segundos parado até descarregar. VOZ_DESCARREGAR_APOS_S (o mesmo do motor); DESENHISTA_OCIOSO_S é o nome
    antigo. 0 desliga."""
    valor = ambiente.get("VOZ_DESCARREGAR_APOS_S") or ambiente.get("DESENHISTA_OCIOSO_S")
    return float(valor) if valor else PADRAO_S


def deve_descarregar(carregado: bool, ultimo_uso: float, agora: float, limite_s: float) -> bool:
    return carregado and limite_s > 0 and agora - ultimo_uso > limite_s


def vram_mb(torch: Any) -> int:
    """VRAM que este processo segura agora (o que o alocador do PyTorch reservou, modelo e cache), em MB.

    Não conta o contexto CUDA (~300 MB), que não sai nem descarregando: a central recebe um valor um pouco
    menor que o real, o que só a deixa mais cautelosa."""
    if not torch.cuda.is_available():
        return 0
    return int(torch.cuda.memory_reserved()) // 2**20
