"""Ponto de entrada do uvicorn: `uvicorn motor.servidor:app`. Motor de voz (adaptador do Voicebox)."""
import logging
import os
from pathlib import Path

from .app import criar_app
from .desenhista import ClienteDesenhista
from .pronuncia import pasta_pronuncia
from .vigia_voicebox import VigiaVoicebox, descarregar_apos_s
from .voicebox import ClienteVoicebox
from .voz import MotorVoz

logging.basicConfig(level=logging.INFO)

cliente = ClienteVoicebox(os.environ.get("VOICEBOX_URL", "http://voicebox:17493"))
# desenhar-voz (Qwen VoiceDesign). Vazio: a capacidade responde FALHA_FERRAMENTA.
_url_desenhista = os.environ.get("DESENHISTA_URL", "")
desenhista = ClienteDesenhista(_url_desenhista) if _url_desenhista else None

_raiz = Path(os.environ.get("STUDIO_ROOT", "/studio"))
# dicionários de pronúncia por cliente (capacidade pronuncia), em trabalho/pronuncia; o global vem no código
_pronuncia_dir = pasta_pronuncia(dict(os.environ))

app = criar_app(
    MotorVoz(cliente, timeout_s=float(os.environ.get("VOICEBOX_TIMEOUT_S", "1800")), desenhista=desenhista,
             pronuncia_dir=_pronuncia_dir),
    _raiz,
    ocioso_s=float(os.environ.get("MOTOR_OCIOSO_S", "120")),
    max_simultaneos=int(os.environ.get("MOTOR_MAX_SIMULTANEOS", "1")),
)

# Descarrega os modelos do Voicebox também quando ele é usado direto pela UI (VOZ_DESCARREGAR_APOS_S). 0 desliga.
_ocioso_voicebox = descarregar_apos_s(os.environ)
if _ocioso_voicebox > 0:
    VigiaVoicebox(cliente, _ocioso_voicebox).iniciar()
