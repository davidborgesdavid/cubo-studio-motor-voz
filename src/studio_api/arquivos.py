from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

_TENTATIVAS = 20


def escrever_json(caminho: Path, dados: dict[str, Any]) -> None:
    """Escreve de forma atômica (arquivo temporário + replace). Tenta de novo se o Windows travar o arquivo."""
    tmp = caminho.with_name(f"{caminho.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            f.write(json.dumps(dados, ensure_ascii=False, indent=2))
            f.flush()
            os.fsync(f.fileno())  # o conteúdo chega ao disco antes do replace (queda de energia não deixa vazio)
        for tentativa in range(_TENTATIVAS):
            try:
                os.replace(tmp, caminho)
                return
            except PermissionError:
                if tentativa == _TENTATIVAS - 1:
                    raise
                time.sleep(0.05)
    finally:
        tmp.unlink(missing_ok=True)


def ler_json(caminho: Path) -> dict[str, Any]:
    """Lê JSON, tolerando o instante em que outro processo está substituindo o arquivo."""
    for tentativa in range(_TENTATIVAS):
        try:
            return json.loads(caminho.read_text(encoding="utf-8"))
        except (PermissionError, json.JSONDecodeError):
            if tentativa == _TENTATIVAS - 1:
                raise
            time.sleep(0.05)
    raise RuntimeError("inalcançável")


class GrandeDemais(Exception):
    """O envio passou do limite (o temporário já foi apagado)."""


async def gravar_limitado(alvo: Path, pedacos: AsyncIterator[bytes], limite: int) -> int:
    """Grava o fluxo em um temporário ao lado e só troca pelo alvo no fim (os.replace). Passou de `limite`:
    GrandeDemais, sem deixar nada. Devolve os bytes gravados."""
    alvo.parent.mkdir(parents=True, exist_ok=True)
    temporario = alvo.with_name(f".{alvo.name}.{uuid.uuid4().hex}.tmp")
    total = 0
    try:
        with temporario.open("wb") as saida:
            async for pedaco in pedacos:
                total += len(pedaco)
                if total > limite:
                    raise GrandeDemais(total)
                saida.write(pedaco)
        os.replace(temporario, alvo)
    finally:
        temporario.unlink(missing_ok=True)
    return total
