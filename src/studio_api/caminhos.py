from __future__ import annotations

from pathlib import Path, PurePosixPath

from .erros import ApiErro


def resolver(raiz: Path, relativo: str) -> Path:
    """Converte um caminho relativo à raiz do estúdio em caminho absoluto, recusando fugas da raiz.

    `raiz` deve vir já resolvida (Path.resolve()).
    """
    normalizado = relativo.replace("\\", "/")
    partes = PurePosixPath(normalizado)
    invalido = (
        not normalizado
        or chr(0) in relativo
        or not partes.parts
        or partes.is_absolute()
        or any(set(p) == {"."} for p in partes.parts)  # ".." e também "..." (no Windows vira ".")
        or (len(normalizado) > 1 and normalizado[1] == ":")
    )
    if invalido:
        raise ApiErro(400, "ENTRADA_INVALIDA", f"caminho inválido: {relativo!r}")
    final = (raiz / Path(*partes.parts)).resolve()
    if final == raiz or not final.is_relative_to(raiz):
        raise ApiErro(400, "ENTRADA_INVALIDA", f"caminho fora da raiz: {relativo!r}")
    return final
