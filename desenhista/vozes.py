"""Pastas das vozes salvas do desenhista: onde ficam, quem pode usar, como criar. Só biblioteca padrão.

Fica fora do servidor.py (que importa torch) para ser testada no ambiente do motor (tests/test_servidor_desenhista.py).

Layout: VOZES_DIR/<grupo>/<slug>/ com voz.json + referencia.wav. O grupo é o cliente dono (ex.: "ornamentare",
"cubo") ou "compartilhadas" (de todos). A identidade de uma voz é "grupo/slug" (voz_id). Pastas antigas
VOZES_DIR/<slug>/ com voz.json direto (de antes dos grupos) contam como compartilhadas.

Regra de acesso: quem manda `cliente` usa as vozes do grupo dele e as compartilhadas; sem `cliente`, só as
compartilhadas. Voz fora disso é tratada como inexistente.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import threading
import unicodedata
import uuid
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger("desenhista")

COMPARTILHADAS = "compartilhadas"
CLIENTE = re.compile(r"[a-z0-9][a-z0-9_-]{0,49}")  # sempre com fullmatch: "x" + quebra de linha não passa
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
VELOCIDADE_MIN, VELOCIDADE_MAX = 0.5, 2.0

_trava_criacao = threading.Lock()


def cliente_valido(cliente: object) -> bool:
    return isinstance(cliente, str) and CLIENTE.fullmatch(cliente) is not None


def slug(nome: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-")[:80]


def ler_voz(pasta: Path) -> dict | None:
    """voz.json da pasta (None se ilegível). Avisa no log se o nome não bate com a pasta: quem vale é a pasta."""
    try:
        voz = json.loads((pasta / "voz.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(voz, dict):
        return None
    nome = voz.get("nome")
    if not isinstance(nome, str) or slug(nome) != pasta.name:
        log.warning("voz.json de %s tem nome %r, que não bate com a pasta; a voz é resolvida pela pasta %r",
                    pasta, nome, pasta.name)
    return voz


def _e_voz(pasta: Path) -> bool:
    # pastas com ponto (ex.: .slug.tmp-<uuid>, criação em andamento) nunca são vozes
    return pasta.is_dir() and SLUG.fullmatch(pasta.name) is not None and (pasta / "voz.json").is_file()


def pastas(vozes_dir: Path) -> list[tuple[str, Path]]:
    """(grupo, pasta) de cada voz, incluindo as do layout antigo (grupo compartilhadas)."""
    if not vozes_dir.is_dir():
        return []
    achadas: list[tuple[str, Path]] = []
    for item in sorted(vozes_dir.iterdir()):
        if _e_voz(item):  # layout antigo: VOZES_DIR/<slug>/voz.json
            achadas.append((COMPARTILHADAS, item))
        elif item.is_dir() and cliente_valido(item.name):
            achadas.extend((item.name, voz) for voz in sorted(item.iterdir()) if _e_voz(voz))
    return achadas


def listar(vozes_dir: Path) -> list[dict]:
    vozes = []
    for grupo, pasta in pastas(vozes_dir):
        voz = ler_voz(pasta)
        if voz is None:
            continue
        nome = voz.get("nome") if isinstance(voz.get("nome"), str) else pasta.name
        vozes.append({**voz, "nome": nome, "cliente": grupo, "voz_id": f"{grupo}/{pasta.name}"})
    return sorted(vozes, key=lambda v: (v["cliente"] != COMPARTILHADAS, v["cliente"], v["nome"].casefold()))


def _permitidos(cliente: str | None) -> set[str]:
    return {COMPARTILHADAS} | ({cliente} if cliente_valido(cliente) else set())


def resolver(vozes_dir: Path, *, nome: str | None = None, voz_id: str | None = None,
             cliente: str | None = None) -> Path | None:
    """A pasta da voz que `cliente` pode usar, ou None (inexistente ou de outro dono: o chamador não distingue).

    Com `voz_id` ("grupo/slug"), resolve exatamente essa pasta. Só com `nome` (chamada antiga), procura o slug
    nos grupos permitidos; se ele aparecer em mais de um grupo, avisa no log e prefere o do cliente.
    """
    permitidos = _permitidos(cliente)
    if voz_id is not None:
        partes = voz_id.split("/")
        if len(partes) != 2:
            return None
        grupo, alvo = partes
        if grupo not in permitidos or not cliente_valido(grupo) or SLUG.fullmatch(alvo) is None:
            return None
        candidatas = [vozes_dir / grupo / alvo]
        if grupo == COMPARTILHADAS:
            candidatas.append(vozes_dir / alvo)  # layout antigo
        return next((p for p in candidatas if _e_voz(p)), None)
    if not nome:
        return None
    alvo = slug(nome)
    achadas = [(g, p) for g, p in pastas(vozes_dir) if p.name == alvo]
    if len({g for g, _ in achadas}) > 1:
        log.warning("a voz %r aparece em mais de um grupo (%s); vale a do cliente %r", alvo,
                    ", ".join(sorted({g for g, _ in achadas})), cliente)
    validas = sorted((gp for gp in achadas if gp[0] in permitidos), key=lambda gp: gp[0] != cliente)
    return validas[0][1] if validas else None


def existe(vozes_dir: Path, nome: str) -> bool:
    """O nome já existe em algum grupo (o nome é único entre todos os clientes)."""
    alvo = slug(nome)
    return any(p.name == alvo for _, p in pastas(vozes_dir))


def achar_todas(vozes_dir: Path, nome: str) -> list[Path]:
    alvo = slug(nome)
    return [p for _, p in pastas(vozes_dir) if p.name == alvo]


def criar(vozes_dir: Path, cliente: str, nome: str, escrever: Callable[[Path], dict]) -> dict:
    """Cria VOZES_DIR/<cliente>/<slug>/ sem corrida: `escrever` grava numa pasta temporária (.slug.tmp-<uuid>),
    e a checagem de nome + rename para o nome final acontecem sob uma trava. Nome repetido: FileExistsError."""
    if not cliente_valido(cliente):
        raise ValueError(f"cliente inválido: {cliente!r}")
    alvo = slug(nome)
    if not alvo:
        raise ValueError("nome sem letras ou números")
    grupo = vozes_dir / cliente
    grupo.mkdir(parents=True, exist_ok=True)
    temporaria = grupo / f".{alvo}.tmp-{uuid.uuid4().hex}"
    temporaria.mkdir()
    try:
        voz = escrever(temporaria)
        with _trava_criacao:
            if existe(vozes_dir, nome):
                raise FileExistsError(f"já existe a voz {nome!r}")
            final = grupo / alvo
            try:
                os.rename(temporaria, final)
            except OSError as erro:  # sobra de pasta sem voz.json com o mesmo nome
                raise FileExistsError(f"já existe a pasta {final}") from erro
    except BaseException:
        shutil.rmtree(temporaria, ignore_errors=True)
        raise
    return voz


def chave_prompt(pasta: Path) -> tuple[str, int, int]:
    """Chave do cache de prompt: a pasta + mtime e tamanho da referência (trocar o áudio invalida o cache)."""
    info = (pasta / "referencia.wav").stat()
    return str(pasta), info.st_mtime_ns, info.st_size


def velocidade_padrao(voz: dict) -> float | None:
    """`velocidade` do voz.json, se for número finito entre 0.5 e 2.0 (nem bool nem texto). Senão, avisa e ignora."""
    valor = voz.get("velocidade")
    if valor is None:
        return None
    if (isinstance(valor, bool) or not isinstance(valor, int | float) or not math.isfinite(valor)
            or not VELOCIDADE_MIN <= valor <= VELOCIDADE_MAX):
        log.warning("velocidade inválida no voz.json da voz %r: %r (ignorada)", voz.get("nome"), valor)
        return None
    return float(valor)


def velocidade_efetiva(pedida: float | None, voz: dict) -> float | None:
    """A do pedido; sem ela, a padrão da voz; sem nenhuma, None (ritmo natural)."""
    return pedida if pedida is not None else velocidade_padrao(voz)
