"""Base do painel: constantes, leitura de JSON, escape de HTML e a regra de caminhos liberados."""
from __future__ import annotations

import json
import re
from html import escape
from pathlib import Path, PurePosixPath
from typing import Any

USUARIO = "david"
COMPARTILHADAS = "compartilhadas"
MIDIA = {".mp4", ".mov", ".webm", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".wav", ".mp3", ".woff2"}
NOME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")


def _json(arquivo: Path) -> dict[str, Any]:
    try:
        dado = json.loads(arquivo.read_text(encoding="utf-8"))
        return dado if isinstance(dado, dict) else {}
    except (OSError, ValueError):
        return {}


def _e(valor: Any) -> str:
    return escape("" if valor is None else str(valor))



def _mtime(arquivo: Path) -> float:
    """mtime sem quebrar se o arquivo sumiu entre o glob e o stat."""
    try:
        return arquivo.stat().st_mtime
    except OSError:
        return 0.0


def _lista_de_nomes(valor: Any) -> list[str]:
    return [n for n in valor if isinstance(n, str)] if isinstance(valor, list) else []


def _caminho_do_cliente(pasta: Path, valor: Any, padrao: str) -> str:
    """Caminho relativo vindo do cliente.json: só vale se ficar dentro da pasta do cliente."""
    if not isinstance(valor, str) or not valor or PurePosixPath(valor).is_absolute() or Path(valor).is_absolute():
        return padrao
    try:
        if not (pasta / valor).resolve().is_relative_to(pasta.resolve()):
            return padrao
    except (OSError, ValueError):
        return padrao
    return valor


def liberado(caminho: str) -> bool:
    """Diz se o caminho (relativo à pasta do cliente) está numa pasta que o painel pode servir."""
    partes = PurePosixPath(caminho).parts
    return bool(partes) and ".." not in partes and (
        partes[0] in ("marca", "receitas")
        or (len(partes) >= 4 and partes[0] == "projetos" and partes[2] == "entregas")
        or (len(partes) == 4 and partes[0] == "projetos" and partes[2] == ".tmp" and partes[3].startswith("previa-")))
