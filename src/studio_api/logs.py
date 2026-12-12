"""Logs da central no stdout do container: o uvicorn só configura os loggers dele, e sem isto os INFO de
studio_api.* (histórico, fila) não aparecem no log do Coolify."""
from __future__ import annotations

import logging

_MARCA = "_studio_api_registro"


def configurar_log(nivel: int = logging.INFO) -> None:
    """Um handler no logger "studio_api" (idempotente), sem propagar para a raiz (não duplica)."""
    lg = logging.getLogger("studio_api")
    if not any(getattr(h, _MARCA, False) for h in lg.handlers):
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        setattr(h, _MARCA, True)
        lg.addHandler(h)
    lg.setLevel(nivel)
    lg.propagate = False
