# src/studio_api/servidor.py
"""Ponto de entrada do uvicorn: `uvicorn studio_api.servidor:app`."""
from .app import criar_app
from .config import Settings
from .logs import configurar_log

configurar_log()

app = criar_app(Settings())
