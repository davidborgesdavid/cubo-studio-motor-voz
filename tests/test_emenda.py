"""Emenda dos trechos da fala com silêncio entre eles ([pausa] no roteiro)."""
import wave

import pytest

from motor.base import ErroDeJob
from motor.emenda import emendar
from tests.falso import escrever_wav


def _quadros(arquivo):
    with wave.open(str(arquivo), "rb") as w:
        return w.getnframes(), w.getframerate(), w.getnchannels(), w.getsampwidth()


def _nao_converte(origem, destino):
    raise AssertionError("não devia converter")


def test_emenda_com_silencio_da_duracao_certa(tmp_path):
    a, b = tmp_path / "a.wav", tmp_path / "b.wav"
    escrever_wav(a, 0.3, 16000)
    escrever_wav(b, 0.3, 16000)
    destino = tmp_path / "fala.wav"
    emendar([a, 0.4, b], destino, converter=_nao_converte)
    assert _quadros(destino) == (4800 + 6400 + 4800, 16000, 1, 2)
    with wave.open(str(destino), "rb") as w:
        w.setpos(4800)
        assert w.readframes(6400) == b"\x00" * 6400 * 2  # o meio é silêncio de verdade


def test_silencio_no_comeco_e_no_fim(tmp_path):
    a = tmp_path / "a.wav"
    escrever_wav(a, 0.3, 16000)
    emendar([1.0, a, 0.4], tmp_path / "fala.wav", converter=_nao_converte)
    assert _quadros(tmp_path / "fala.wav")[0] == 16000 + 4800 + 6400


def test_formatos_diferentes_passam_pelo_conversor(tmp_path):
    a, b = tmp_path / "a.wav", tmp_path / "b.wav"
    escrever_wav(a, 0.3, 16000)
    escrever_wav(b, 0.3, 24000)
    convertidos = []

    def converter(origem, destino):
        convertidos.append(origem.name)
        escrever_wav(destino, 0.3, 24000)

    emendar([a, 0.4, b], tmp_path / "fala.wav", converter=converter)
    assert convertidos == ["a.wav", "b.wav"]
    assert _quadros(tmp_path / "fala.wav")[:2] == (7200 + 9600 + 7200, 24000)
    assert not list(tmp_path.glob("*.pcm.wav")) and not list(tmp_path.glob("*.emenda.wav"))


def test_sem_audio_nenhum_e_erro(tmp_path):
    with pytest.raises(ErroDeJob) as erro:
        emendar([0.4, 1.0], tmp_path / "fala.wav", converter=_nao_converte)
    assert erro.value.codigo == "ENTRADA_INVALIDA"


def test_conversor_que_nao_resolve_vira_falha_de_ferramenta(tmp_path):
    a, b = tmp_path / "a.wav", tmp_path / "b.wav"
    escrever_wav(a, 0.3, 16000)
    b.write_bytes(b"isto nao e wav")
    with pytest.raises(ErroDeJob) as erro:
        emendar([a, 0.4, b], tmp_path / "fala.wav", converter=lambda o, d: d.write_bytes(o.read_bytes()))
    assert erro.value.codigo == "FALHA_FERRAMENTA"
