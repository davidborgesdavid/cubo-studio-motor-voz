"""ffmpeg/ffprobe com tempo limite: travou, vira erro claro (e não segura o motor para sempre)."""
import subprocess

import pytest

from motor import voz
from motor.base import ErroDeJob


@pytest.fixture
def travado(monkeypatch):
    chamadas = []

    def run(cmd, **kwargs):
        chamadas.append(kwargs.get("timeout"))
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))
    monkeypatch.setattr(voz.shutil, "which", lambda nome: f"/bin/{nome}")
    monkeypatch.setattr(voz.subprocess, "run", run)
    return chamadas


@pytest.mark.parametrize("funcao", [
    lambda p: voz._converter_mp3(p, p.with_suffix(".mp3")),
    lambda p: voz._converter_wav(p, p.with_suffix(".2.wav")),
    lambda p: voz._atempo(p, 1.2),
])
def test_ffmpeg_travado_vira_falha_ferramenta(travado, tmp_path, funcao):
    wav = tmp_path / "fala.wav"
    wav.write_bytes(b"x")
    with pytest.raises(ErroDeJob) as erro:
        funcao(wav)
    assert erro.value.codigo == "FALHA_FERRAMENTA" and "tempo" in erro.value.mensagem
    assert travado == [voz.FFMPEG_TIMEOUT_S]
    assert not (tmp_path / "fala.vel.wav").exists()


def test_ffprobe_travado_devolve_sem_duracao(travado, tmp_path):
    assert voz._duracao(tmp_path / "fala.wav") is None
    assert travado == [voz.FFPROBE_TIMEOUT_S]
