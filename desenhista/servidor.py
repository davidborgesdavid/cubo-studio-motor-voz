"""desenhista: Qwen3-TTS VoiceDesign (voz criada a partir de uma descrição em texto), atrás de uma API mínima.

Roda sobre a imagem do Voicebox (mesmo qwen-tts, torch e cache de pesos). Só o motor-voz chama, pela rede do compose.

    POST /desenhar     {"descricao", "texto", "idioma", "semente"} -> audio/wav
    POST /descarregar  tira o modelo da GPU
    GET  /health

O modelo carrega no primeiro pedido e sai da GPU sozinho depois de DESENHISTA_OCIOSO_S sem uso.
"""
from __future__ import annotations

import gc
import io
import logging
import os
import threading
import time

import soundfile as sf
import torch
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("desenhista")

MODELO = os.environ.get("DESENHISTA_MODELO", "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign")
OCIOSO_S = float(os.environ.get("DESENHISTA_OCIOSO_S", "600"))
# Idiomas do VoiceDesign (README do Qwen3-TTS); a documentação pede o idioma explícito quando ele é conhecido.
IDIOMAS = {"pt": "Portuguese", "en": "English", "es": "Spanish", "fr": "French", "de": "German",
           "it": "Italian", "ru": "Russian", "ja": "Japanese", "ko": "Korean", "zh": "Chinese"}


class Pedido(BaseModel):
    descricao: str = Field(min_length=1, max_length=1000)
    texto: str = Field(min_length=1, max_length=2000)
    idioma: str = "pt"
    semente: int = Field(default=0, ge=0, le=2**31 - 1)


_trava = threading.Lock()
_modelo = None
_ultimo_uso = time.monotonic()


def _carregar():
    global _modelo
    if _modelo is None:
        from qwen_tts import Qwen3TTSModel

        log.info("carregando %s", MODELO)
        # bfloat16 na GPU: a mesma precisão das avaliações oficiais do Qwen3-TTS.
        _modelo = Qwen3TTSModel.from_pretrained(MODELO, device_map="cuda:0", torch_dtype=torch.bfloat16)
    return _modelo


def _descarregar() -> bool:
    global _modelo
    if _modelo is None:
        return False
    _modelo = None
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    log.info("modelo descarregado")
    return True


def _vigia() -> None:
    while True:
        time.sleep(30)
        if _modelo is not None and time.monotonic() - _ultimo_uso > OCIOSO_S and _trava.acquire(blocking=False):
            try:
                _descarregar()
            finally:
                _trava.release()


app = FastAPI(title="desenhista")
if OCIOSO_S > 0:
    threading.Thread(target=_vigia, daemon=True, name="vigia-ocioso").start()


@app.get("/health")
def saude() -> dict:
    return {"status": "ok", "modelo": MODELO, "carregado": _modelo is not None,
            "gpu": torch.cuda.is_available()}


@app.post("/desenhar")
def desenhar(pedido: Pedido) -> Response:
    global _ultimo_uso
    idioma = IDIOMAS.get(pedido.idioma)
    if idioma is None:
        raise HTTPException(422, f"idioma {pedido.idioma!r} fora do VoiceDesign (opções: {', '.join(IDIOMAS)})")
    with _trava:
        modelo = _carregar()
        torch.manual_seed(pedido.semente)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(pedido.semente)
        wavs, taxa = modelo.generate_voice_design(text=pedido.texto, language=idioma, instruct=pedido.descricao)
        _ultimo_uso = time.monotonic()
    buffer = io.BytesIO()
    sf.write(buffer, wavs[0], taxa, format="WAV", subtype="PCM_16")
    return Response(buffer.getvalue(), media_type="audio/wav")


@app.post("/descarregar")
def descarregar() -> dict:
    with _trava:
        return {"descarregado": _descarregar()}
