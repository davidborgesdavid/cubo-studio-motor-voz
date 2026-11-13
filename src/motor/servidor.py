"""Ponto de entrada do uvicorn: `uvicorn motor.servidor:app`. Motor de voz (adaptador do Voicebox)."""
import logging
import os
from pathlib import Path

from .app import criar_app
from .vigia_voicebox import VigiaVoicebox
from .voicebox import ClienteVoicebox
from .voz import MotorVoz

logging.basicConfig(level=logging.INFO)

cliente = ClienteVoicebox(os.environ.get("VOICEBOX_URL", "http://voicebox:17493"))

app = criar_app(
    MotorVoz(cliente, timeout_s=float(os.environ.get("VOICEBOX_TIMEOUT_S", "1800"))),
    Path(os.environ.get("STUDIO_ROOT", "/studio")),
    ocioso_s=float(os.environ.get("MOTOR_OCIOSO_S", "120")),
    max_simultaneos=int(os.environ.get("MOTOR_MAX_SIMULTANEOS", "1")),
)

# Descarrega os modelos do Voicebox também quando ele é usado direto pela UI. 0 desliga.
_ocioso_voicebox = float(os.environ.get("VOICEBOX_OCIOSO_S", "600"))
if _ocioso_voicebox > 0:
    VigiaVoicebox(cliente, _ocioso_voicebox).iniciar()
