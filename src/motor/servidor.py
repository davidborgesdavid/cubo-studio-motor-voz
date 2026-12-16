"""Ponto de entrada do uvicorn: `uvicorn motor.servidor:app`. Motor de voz (adaptador do Voicebox)."""
import logging
import os
from pathlib import Path

from .app import criar_app
from .desenhista import ClienteDesenhista
from .narracao_omni import LIMITE_FALA_S, OmniDoMotor
from .narracao_rotas import abrir_narracao, ler_chaves
from .pronuncia import pasta_pronuncia
from .vigia_voicebox import VigiaVoicebox, descarregar_apos_s
from .voicebox import ClienteVoicebox
from .voz import MotorVoz

logging.basicConfig(level=logging.INFO)

# As chaves saem do ambiente já na subida: nenhum subprocesso (ffmpeg, ffprobe) as herda. Só esta variável
# `_chave_eleven` as guarda, em SecretStr (não aparece em repr nem em log).
_chave_eleven, _chave_narracao = ler_chaves(os.environ)

cliente = ClienteVoicebox(os.environ.get("VOICEBOX_URL", "http://voicebox:17493"))
# desenhar-voz (Qwen VoiceDesign). Vazio: a capacidade responde FALHA_FERRAMENTA.
_url_desenhista = os.environ.get("DESENHISTA_URL", "")
desenhista = ClienteDesenhista(_url_desenhista) if _url_desenhista else None

_raiz = Path(os.environ.get("STUDIO_ROOT", "/studio"))
# dicionários de pronúncia por cliente (capacidade pronuncia), em trabalho/pronuncia; o global vem no código
_pronuncia_dir = pasta_pronuncia(dict(os.environ))

# Narração (ElevenLabs): sem NARRACAO_CHAVE as rotas nem existem; sem ELEVENLABS_API_KEY respondem NARRACAO_DESLIGADA.
# Um processo só por pasta (trava de arquivo): rode com 1 worker.
_narracao, _motivo_narracao = (abrir_narracao(_raiz / "narracao", _chave_eleven) if _chave_narracao else (None, None))

_motor = MotorVoz(cliente, timeout_s=float(os.environ.get("VOICEBOX_TIMEOUT_S", "1800")), desenhista=desenhista,
                  pronuncia_dir=_pronuncia_dir)
app = criar_app(
    _motor,
    _raiz,
    ocioso_s=float(os.environ.get("MOTOR_OCIOSO_S", "120")),
    max_simultaneos=int(os.environ.get("MOTOR_MAX_SIMULTANEOS", "1")),
    narracao=_narracao, narracao_chave=_chave_narracao, narracao_motivo=_motivo_narracao,
)
if _narracao is not None:
    # Cena OmniVoice da narração: o mesmo `falar` deste motor, ocupando a vaga de job enquanto fala. Fala que passa de
    # NARRACAO_OMNI_LIMITE_S vira OMNIVOICE_INDISPONIVEL (a narração não fica presa nela).
    _narracao.ligar_omni(OmniDoMotor(
        _motor, app.state.executor,
        limite_fala_s=float(os.environ.get("NARRACAO_OMNI_LIMITE_S", str(LIMITE_FALA_S)))))

# Descarrega os modelos do Voicebox também quando ele é usado direto pela UI (VOZ_DESCARREGAR_APOS_S). 0 desliga.
_ocioso_voicebox = descarregar_apos_s(os.environ)
if _ocioso_voicebox > 0:
    VigiaVoicebox(cliente, _ocioso_voicebox).iniciar()
