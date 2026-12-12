"""Emenda dos trechos de uma fala com silêncio entre eles ([pausa] no roteiro), em WAV PCM.

Biblioteca padrão (wave): os trechos de um job vêm do mesmo serviço e costumam ter o mesmo formato. Se não tiverem
(ou se o WAV não for PCM de 16/24/32 bits, ex.: float), cada um passa antes pelo `converter` (o _converter_wav do
voz.py: ffmpeg -> mono 24 kHz 16 bits) e a emenda tenta de novo."""
from __future__ import annotations

import wave
from collections.abc import Callable, Sequence
from pathlib import Path

from .base import ErroDeJob

Pedaco = Path | float  # arquivo WAV ou segundos de silêncio


def _formato(arquivo: Path) -> tuple[int, int, int]:
    with wave.open(str(arquivo), "rb") as w:
        return w.getnchannels(), w.getsampwidth(), w.getframerate()


def _juntar(pedacos: Sequence[Pedaco], destino: Path) -> None:
    formatos = {_formato(p) for p in pedacos if isinstance(p, Path)}
    if len(formatos) != 1:
        raise ValueError("trechos com formatos diferentes")
    canais, largura, taxa = formatos.pop()
    if largura == 1:  # PCM de 8 bits não tem silêncio em zero (o centro é 128)
        raise ValueError("PCM de 8 bits")
    temporario = destino.with_name(destino.stem + ".emenda.wav")
    try:
        with wave.open(str(temporario), "wb") as saida:
            saida.setnchannels(canais)
            saida.setsampwidth(largura)
            saida.setframerate(taxa)
            for pedaco in pedacos:
                if isinstance(pedaco, Path):
                    with wave.open(str(pedaco), "rb") as w:
                        saida.writeframes(w.readframes(w.getnframes()))
                else:
                    saida.writeframes(b"\x00" * (round(pedaco * taxa) * canais * largura))
        temporario.replace(destino)
    finally:
        temporario.unlink(missing_ok=True)


def emendar(pedacos: Sequence[Pedaco], destino: Path, converter: Callable[[Path, Path], None]) -> None:
    """Grava em `destino` os áudios e silêncios na ordem. Não apaga os pedaços (quem chamou apaga)."""
    if not any(isinstance(p, Path) for p in pedacos):
        raise ErroDeJob("ENTRADA_INVALIDA", "nada para emendar: só pausas, sem texto")
    try:
        _juntar(pedacos, destino)
        return
    except (wave.Error, ValueError, EOFError):
        pass
    convertidos: list[Pedaco] = []
    try:
        for pedaco in pedacos:
            if isinstance(pedaco, Path):
                alvo = pedaco.with_name(pedaco.stem + ".pcm.wav")
                converter(pedaco, alvo)
                convertidos.append(alvo)
            else:
                convertidos.append(pedaco)
        try:
            _juntar(convertidos, destino)
        except (wave.Error, ValueError, EOFError) as erro:
            raise ErroDeJob("FALHA_FERRAMENTA", f"não deu para emendar os trechos da fala: {erro}") from erro
    finally:
        for pedaco in convertidos:
            if isinstance(pedaco, Path):
                pedaco.unlink(missing_ok=True)
