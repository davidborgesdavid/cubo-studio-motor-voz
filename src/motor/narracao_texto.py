"""Texto da narração: cenas, conferência, tempos por palavra e cortes de áudio.

Funções puras (fora o ffmpeg). A regra de "palavra falada" é uma só e vale para o texto e para o alinhamento:
o que está entre colchetes não é falado, e um pedaço sem letra nem número (pontuação solta) não é palavra.
"""
import math
import os
import re
import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from motor.base import ErroDeJob

MAX_CENAS = 30
MAX_TEXTO = 1000
MAX_PALAVRA = 200
MAX_ROTEIRO = 3000  # o v3 aceita 5.000 por pedido; os anúncios prontos têm de 515 a 1.268
PALAVRAS_POR_S = 2.5  # ritmo de locução de anúncio; só para a estimativa (a duração real vem do áudio)
FFMPEG_TIMEOUT_S = 60
_ID = re.compile(r"[a-z0-9-]{1,40}")
_FALADA = re.compile(r"[^\W_]", re.UNICODE)  # letra ou número


class Cena(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: str
    texto: str
    voz: str | None = Field(default=None, max_length=120)  # a voz desta cena; sem ela, a do roteiro


def _sem_marcacao(texto: str) -> str:
    return re.sub(r"\[[^\]]*\]", "", texto)


def _palavras_do_texto(texto: str) -> list[str]:
    return [p for p in _sem_marcacao(texto).split() if _FALADA.search(p)]


def _quantas_palavras(texto: str) -> int:
    return len(_palavras_do_texto(texto))


def _colchetes_em_par(texto: str) -> bool:
    aberto = False
    for c in texto:
        if c == "[":
            if aberto:
                return False
            aberto = True
        elif c == "]":
            if not aberto:
                return False
            aberto = False
    return not aberto


def conferir_cenas(cenas: list[Cena]) -> None:
    if not 1 <= len(cenas) <= MAX_CENAS:
        raise ErroDeJob("ENTRADA_INVALIDA", f"Informe de 1 a {MAX_CENAS} cenas (vieram {len(cenas)}).")
    vistos: set[str] = set()
    for pos, c in enumerate(cenas, 1):
        if not _ID.fullmatch(c.id):
            # cita a posição, nunca o conteúdo do id
            raise ErroDeJob("ENTRADA_INVALIDA", f"Cena {pos}: id inválido (a-z, 0-9 e hífen, de 1 a 40).")
        if c.id in vistos:
            raise ErroDeJob("ENTRADA_INVALIDA", f'Cena "{c.id}": id repetido.')
        vistos.add(c.id)
        if not 1 <= len(c.texto) <= MAX_TEXTO:
            raise ErroDeJob("ENTRADA_INVALIDA", f'Cena "{c.id}": o texto deve ter de 1 a {MAX_TEXTO} caracteres.')
        if not _colchetes_em_par(c.texto):
            raise ErroDeJob("ENTRADA_INVALIDA", f'Cena "{c.id}": colchetes sem par ou aninhados.')
        if _quantas_palavras(c.texto) == 0:
            raise ErroDeJob("ENTRADA_INVALIDA", f'Cena "{c.id}": não tem nenhuma palavra falada.')
        # A central e a oficina recusam palavra maior no pacote: a voz sairia paga e nunca chegaria ao projeto.
        if any(len(p) > MAX_PALAVRA for p in _palavras_do_texto(c.texto)):
            raise ErroDeJob("ENTRADA_INVALIDA", f'Cena "{c.id}": tem uma palavra com mais de {MAX_PALAVRA} caracteres.')
    if len(juntar(cenas)) > MAX_ROTEIRO:
        raise ErroDeJob("ENTRADA_INVALIDA", f"O roteiro passa de {MAX_ROTEIRO:,} caracteres.".replace(",", "."))


def juntar(cenas: list[Cena]) -> str:
    return " ".join(c.texto for c in cenas)


def duracao_estimada(texto: str) -> float:
    """Segundos de fala estimados pelo número de palavras faladas (o que está entre colchetes não conta)."""
    return round(_quantas_palavras(texto) / PALAVRAS_POR_S, 1)


def _numero(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _conferir_alinhamento(al: dict) -> None:
    ruim = ErroDeJob("TEMPOS_INESPERADOS", "O alinhamento da voz veio defeituoso.")
    if not isinstance(al, dict):
        raise ruim
    cs, ini, fim = (al.get(k) for k in ("characters", "character_start_times_seconds",
                                        "character_end_times_seconds"))
    if not all(isinstance(x, list) for x in (cs, ini, fim)) or not len(cs) == len(ini) == len(fim):
        raise ruim
    if not all(isinstance(c, str) for c in cs) or not all(_numero(x) for x in (*ini, *fim)):
        raise ruim


def palavras(alinhamento: dict[str, list]) -> list[dict]:
    """Caracteres e tempos da ElevenLabs -> palavras faladas [{texto, inicio, fim}]."""
    _conferir_alinhamento(alinhamento)
    saida: list[dict] = []
    atual: dict | None = None
    dentro = False
    for i, c in enumerate(alinhamento["characters"]):
        if c == "[":
            dentro = True
        if dentro:
            if c == "]":
                dentro = False
            continue
        if c.isspace():
            if atual:
                saida.append(atual)
            atual = None
            continue
        if atual is None:
            atual = {"texto": "", "inicio": alinhamento["character_start_times_seconds"][i], "fim": 0.0}
        atual["texto"] += c
        atual["fim"] = alinhamento["character_end_times_seconds"][i]
    if atual:
        saida.append(atual)
    return [p for p in saida if _FALADA.search(p["texto"])]


TOLERANCIA_S = 0.05  # quanto a última palavra pode passar do total
FOLGA_S = 0.01  # arredondamento dos tempos: sobreposição entre palavras e fim logo antes do início


def _conferir_tempos(todas: list[dict], total: float) -> None:
    ruim = ErroDeJob("TEMPOS_INESPERADOS", "Os tempos das palavras da voz não fazem sentido.")
    if not _numero(total):
        raise ruim
    anterior = 0.0
    for p in todas:
        if not (_numero(p.get("inicio")) and _numero(p.get("fim"))):
            raise ruim
        if p["inicio"] < anterior - FOLGA_S or p["fim"] < p["inicio"] - FOLGA_S:
            raise ruim
        anterior = max(anterior, p["fim"])
    if todas and todas[-1]["fim"] > total + TOLERANCIA_S:
        raise ruim


def dividir(todas: list[dict], cenas: list[Cena], total: float) -> list[tuple[float, float, list[dict]]]:
    """Fatia as palavras por cena, contando as palavras faladas de cada texto, e corta no meio da pausa."""
    contas = [_quantas_palavras(c.texto) for c in cenas]
    if sum(contas) != len(todas):
        raise ErroDeJob("TEMPOS_INESPERADOS",
                        f"A voz veio com {len(todas)} palavras, mas o roteiro tem {sum(contas)}.")
    _conferir_tempos(todas, total)
    fatias: list[list[dict]] = []
    pos = 0
    for n in contas:
        fatias.append(todas[pos:pos + n])
        pos += n
    cortes = [0.0]
    for antes, depois in zip(fatias, fatias[1:]):
        cortes.append((antes[-1]["fim"] + depois[0]["inicio"]) / 2)
    cortes.append(total)
    saida = []
    for i, fatia in enumerate(fatias):
        a, b = cortes[i], cortes[i + 1]
        dur = round(b - a, 3)
        rel = []
        for p in fatia:
            ini = min(max(round(p["inicio"] - a, 3), 0.0), dur)
            fim = max(round(p["fim"] - a, 3), ini)
            rel.append({"texto": p["texto"], "inicio": ini, "fim": fim})
        if rel:  # a última palavra não passa do fim da cena
            rel[-1]["fim"] = max(min(rel[-1]["fim"], dur), rel[-1]["inicio"])
        saida.append((a, b, rel))
    return saida


def _ffmpeg(args: list[str], oque: str) -> None:
    ambiente = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", *args], capture_output=True, text=True,
                           timeout=FFMPEG_TIMEOUT_S, env=ambiente)
    except subprocess.TimeoutExpired:
        raise ErroDeJob("FFMPEG_FALHOU", f"ffmpeg passou do tempo limite ({FFMPEG_TIMEOUT_S} s) ao {oque}.") from None
    except OSError:
        raise ErroDeJob("FFMPEG_FALHOU", f"ffmpeg não pôde ser executado ao {oque}.") from None
    if r.returncode != 0:
        raise ErroDeJob("FFMPEG_FALHOU", f"ffmpeg falhou ao {oque}.")


_SAIDA = ["-c:a", "libmp3lame", "-b:a", "192k"]


def cortar_mp3(origem: Path, destino: Path, inicio: float, fim: float) -> None:
    _ffmpeg(["-i", str(origem), "-ss", f"{inicio:.3f}", "-to", f"{fim:.3f}", *_SAIDA, str(destino)], "cortar o áudio")


def por_pausas(origem: Path, destino: Path, entra: float, sai: float) -> None:
    """Acrescenta silêncio no começo (`entra`) e no fim (`sai`), em segundos."""
    filtros = []
    if entra > 0:
        filtros.append(f"adelay={round(entra * 1000)}:all=1")
    if sai > 0:
        filtros.append(f"apad=pad_dur={sai:.3f}")
    args = ["-i", str(origem)]
    if filtros:
        args += ["-af", ",".join(filtros)]
    _ffmpeg([*args, *_SAIDA, str(destino)], "pôr as pausas")
