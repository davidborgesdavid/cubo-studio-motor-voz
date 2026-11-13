# src/motor/arquivos.py
from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

ID_JOB = re.compile(r"^j_\d{8}_\d{6}_[0-9a-f]{4}$")
ESTADOS_FINAIS = frozenset({"concluido", "erro"})
_TENTATIVAS = 20


def escrever_json(caminho: Path, dados: dict[str, Any]) -> None:
    """Escrita atômica (temporário único + replace), tolerante a arquivo travado no Windows."""
    tmp = caminho.with_name(f".{caminho.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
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
    for tentativa in range(_TENTATIVAS):
        try:
            return json.loads(caminho.read_text(encoding="utf-8"))
        except (PermissionError, json.JSONDecodeError):
            if tentativa == _TENTATIVAS - 1:
                raise
            time.sleep(0.05)
    raise RuntimeError("inalcançável")
