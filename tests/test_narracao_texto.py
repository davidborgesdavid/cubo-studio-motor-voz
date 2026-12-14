"""Cenas, estimativa, tempos por palavra e cortes da narração. ffmpeg de verdade, ElevenLabs nunca."""
import json
import subprocess
from pathlib import Path

import pytest

from motor.base import ErroDeJob
from motor.narracao_texto import Cena, conferir_cenas, cortar_mp3, dividir, juntar, palavras, por_pausas

DADOS = json.loads((Path(__file__).parent / "dados" / "alinhamento.json").read_text())
CENAS = [Cena(id=f"c{i + 1}", texto=t) for i, t in enumerate(DADOS["cenas"])]
AL = DADOS["alinhamento"]
TOTAL = DADOS["total"]


def textos(ps):
    return [p["texto"] for p in ps]


def test_palavras_ignora_marcacao_e_pontuacao_solta():
    ps = palavras(AL)
    assert textos(ps) == ["Essa", "é", "a", "primeira.", "Segunda", "cena", "aqui!", "Terceira", "cena"]
    assert all(set(p) == {"texto", "inicio", "fim"} and p["fim"] > p["inicio"] for p in ps)


def test_juntar_poe_um_espaco():
    assert juntar(CENAS) == " ".join(DADOS["cenas"])
    assert "".join(AL["characters"]) == juntar(CENAS)


def test_dividir_corta_no_meio_da_pausa():
    todas = palavras(AL)
    r = dividir(todas, CENAS, TOTAL)
    fim1, ini2 = todas[3]["fim"], todas[4]["inicio"]
    fim2, ini3 = todas[6]["fim"], todas[7]["inicio"]
    cortes = [0, (fim1 + ini2) / 2, (fim2 + ini3) / 2, TOTAL]
    assert [a for a, _, _ in r] == pytest.approx(cortes[:3])
    assert [b for _, b, _ in r] == pytest.approx(cortes[1:])
    visto = []
    for (a, b, ps), (esperado) in zip(r, [4, 3, 2]):
        assert len(ps) == esperado
        for p in ps:
            assert p["inicio"] == round(p["inicio"], 3) and p["fim"] == round(p["fim"], 3)
            assert 0 <= p["inicio"] < p["fim"] <= b - a + 1e-9
        visto += textos(ps)
    assert visto == textos(todas)
    # relativo ao corte
    assert r[1][2][0]["inicio"] == pytest.approx(todas[4]["inicio"] - cortes[1], abs=1e-3)


def test_dividir_com_total_diferente():
    todas = palavras(AL)[:-1]
    with pytest.raises(ErroDeJob) as e:
        dividir(todas, CENAS, TOTAL)
    assert e.value.codigo == "TEMPOS_INESPERADOS"
    with pytest.raises(ErroDeJob) as e:
        dividir(palavras(AL) + [{"texto": "x", "inicio": 9, "fim": 9.1}], CENAS, TOTAL)
    assert e.value.codigo == "TEMPOS_INESPERADOS"


def erro(cenas):
    with pytest.raises(ErroDeJob) as e:
        conferir_cenas(cenas)
    assert e.value.codigo == "ENTRADA_INVALIDA"
    return e.value.mensagem


def test_limites():
    conferir_cenas(CENAS)
    erro([])
    assert "30" in erro([Cena(id=f"c{i}", texto="oi") for i in range(31)])
    conferir_cenas([Cena(id=f"c{i}", texto="oi") for i in range(30)])
    for ruim in ("", "A", "a" * 41, "c_1", "c 1", "ç"):
        msg = erro([Cena(id="c1", texto="oi"), Cena(id=ruim, texto="oi")])
        assert "id" in msg and "Cena 2" in msg and (ruim == "" or ruim not in msg)
    assert "c1" in erro([Cena(id="c1", texto="oi"), Cena(id="c1", texto="ola")])
    assert "c2" in erro([Cena(id="c1", texto="oi"), Cena(id="c2", texto="")])
    assert "c2" in erro([Cena(id="c1", texto="oi"), Cena(id="c2", texto="a" * 1001)])
    conferir_cenas([Cena(id="c1", texto="a" * 1000)])
    assert "c2" in erro([Cena(id="c1", texto="oi"), Cena(id="c2", texto="[animado] ... !")])
    assert "c2" in erro([Cena(id="c1", texto="oi"), Cena(id="c2", texto="oi [animado")])
    assert "c2" in erro([Cena(id="c1", texto="oi"), Cena(id="c2", texto="oi animado]")])
    assert "c2" in erro([Cena(id="c1", texto="oi"), Cena(id="c2", texto="oi [a [b] c]")])
    # roteiro: 3 x 999 + 2 espaços = 2999 passa; 3 x 1000 + 2 = 3002 não
    conferir_cenas([Cena(id=f"c{i}", texto="a" * 999) for i in range(3)])
    assert "3.000" in erro([Cena(id=f"c{i}", texto="a" * 1000) for i in range(3)])


def test_cena_e_estrita():
    with pytest.raises(Exception):
        Cena(id="c1", texto="oi", extra=1)
    with pytest.raises(Exception):
        Cena(id=1, texto="oi")


def duracao(p: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True, check=True)
    return float(r.stdout)


def test_cortar_e_pausas_de_verdade(tmp_path):
    src = tmp_path / "t.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    "-c:a", "libmp3lame", str(src)], check=True)
    assert duracao(src) == pytest.approx(3.0, abs=0.06)
    corte = tmp_path / "corte.mp3"
    cortar_mp3(src, corte, 0.5, 2.0)
    assert duracao(corte) == pytest.approx(1.5, abs=0.06)
    com = tmp_path / "com.mp3"
    por_pausas(corte, com, 0.18, 0.05)
    assert duracao(com) == pytest.approx(1.5 + 0.18 + 0.05, abs=0.06)
    sem = tmp_path / "sem.mp3"
    por_pausas(corte, sem, 0.0, 0.05)
    assert duracao(sem) == pytest.approx(1.55, abs=0.06)


def test_ffmpeg_com_erro_vira_erro_de_job(tmp_path):
    with pytest.raises(ErroDeJob):
        cortar_mp3(tmp_path / "nao-existe.mp3", tmp_path / "x.mp3", 0, 1)


@pytest.mark.parametrize("al", [
    {"characters": ["a"], "character_start_times_seconds": [0.0]},
    {"characters": ["a", "b"], "character_start_times_seconds": [0.0], "character_end_times_seconds": [0.1]},
    {"characters": ["a"], "character_start_times_seconds": [float("nan")], "character_end_times_seconds": [0.1]},
    {"characters": ["a"], "character_start_times_seconds": [0.0], "character_end_times_seconds": [float("inf")]},
    {"characters": ["a"], "character_start_times_seconds": ["0"], "character_end_times_seconds": [0.1]},
    {"characters": ["a"], "character_start_times_seconds": [None], "character_end_times_seconds": [0.1]},
    {"characters": "a", "character_start_times_seconds": [0.0], "character_end_times_seconds": [0.1]},
])
def test_palavras_exige_alinhamento_bem_formado(al):
    with pytest.raises(ErroDeJob) as e:
        palavras(al)
    assert e.value.codigo == "TEMPOS_INESPERADOS"


def test_dividir_exige_tempos_coerentes():
    def tenta(mud, total=TOTAL):
        todas = [dict(p) for p in palavras(AL)]
        mud(todas)
        with pytest.raises(ErroDeJob) as e:
            dividir(todas, CENAS, total)
        assert e.value.codigo == "TEMPOS_INESPERADOS"

    tenta(lambda t: t[2].update(inicio=t[1]["inicio"] - 0.5, fim=t[1]["inicio"] - 0.4))  # volta no tempo
    tenta(lambda t: t[2].update(inicio=t[1]["fim"] - 0.03))  # sobrepõe
    tenta(lambda t: t[2].update(fim=t[2]["inicio"] - 0.01))  # fim antes do início
    tenta(lambda t: None, total=TOTAL - 1.0)  # última palavra passa do total
    dividir(palavras(AL), CENAS, palavras(AL)[-1]["fim"] + 0.01)  # tolerância pequena
