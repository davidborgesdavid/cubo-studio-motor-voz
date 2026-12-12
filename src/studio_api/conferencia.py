"""Veredito do QC por vídeo, gravado pelo motor ao lado do mp4 (pipeline/lib/veredito.js):
.tmp/previa-N.qc.json (previa e produzir) e entregas/<nome>.qc.json (entregar e master).

{"previa": "<nome>.mp4", "sha256", "tamanho", "veredito": "APROVADO"|"COM AVISOS"|"REPROVADO", "problemas", "avisos",
 "rotulo"? (só REPROVADO), "origem", "forcado"? (só true), "em"}

Só vale se for DESTE arquivo: nome, tamanho e sha256 iguais aos do mp4 de agora. Qualquer outra coisa (sem arquivo,
link, grande demais, ilegível, tipo errado, outro conteúdo) = sem conferência (None); nunca se adivinha.
O hash só é calculado quando o veredito passa nas conferências baratas, e fica em cache por (caminho, tamanho, mtime).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from dataclasses import dataclass
from pathlib import Path

ROTULO_REPROVADA = "REPROVADA – não enviar ao cliente"
VEREDITOS = ("APROVADO", "COM AVISOS", "REPROVADO")
MAX_QC_BYTES = 64 * 1024
SHA256 = re.compile(r"^[0-9a-f]{64}$")
_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
_BLOCO = 8 << 20


@dataclass(frozen=True)
class Conferencia:
    veredito: str
    forcado: bool = False

    @property
    def reprovada(self) -> bool:
        return self.veredito == "REPROVADO"


def arquivo_qc(mp4: Path) -> Path:
    nome = mp4.name[:-4] if mp4.name.lower().endswith(".mp4") else mp4.name
    return mp4.with_name(nome + ".qc.json")


def _abrir_regular(arquivo: Path) -> tuple[int, os.stat_result] | None:
    """Abre sem seguir link (lstat antes; O_NOFOLLOW onde existe) e só arquivo comum."""
    try:
        if not stat.S_ISREG(os.lstat(arquivo).st_mode):
            return None
        fd = os.open(arquivo, _FLAGS)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
    except OSError:
        os.close(fd)
        return None
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        return None
    return fd, st


def _ler_qc(arquivo: Path) -> dict | None:
    aberto = _abrir_regular(arquivo)
    if aberto is None:
        return None
    fd, st = aberto
    with os.fdopen(fd, "rb") as h:
        if st.st_size > MAX_QC_BYTES:
            return None
        try:
            dados = h.read(MAX_QC_BYTES + 1)
        except OSError:
            return None
    if len(dados) > MAX_QC_BYTES:
        return None
    try:
        obj = json.loads(dados.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None


class CacheHash:
    """sha256 dos vídeos por (caminho, tamanho, mtime_ns); limitado (esvazia ao passar do máximo)."""

    def __init__(self, maximo: int = 4096):
        self._dados: dict[tuple[str, int, int], str] = {}
        self._trava = threading.Lock()
        self._maximo = maximo

    def _calcular(self, mp4: Path) -> str | None:
        aberto = _abrir_regular(mp4)
        if aberto is None:
            return None
        fd, _ = aberto
        h = hashlib.sha256()
        try:
            with os.fdopen(fd, "rb") as f:
                while bloco := f.read(_BLOCO):
                    h.update(bloco)
        except OSError:
            return None
        return h.hexdigest()

    def sha256(self, mp4: Path, st: os.stat_result) -> str | None:
        chave = (str(mp4), st.st_size, st.st_mtime_ns)
        with self._trava:
            achado = self._dados.get(chave)
        if achado is not None:
            return achado
        valor = self._calcular(mp4)
        try:
            depois = os.lstat(mp4)
        except OSError:
            return None
        if valor is None or (depois.st_size, depois.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
            return None  # mudou no meio da leitura: não guarda nem confia
        with self._trava:
            if len(self._dados) >= self._maximo:
                self._dados.clear()
            self._dados[chave] = valor
        return valor


CACHE = CacheHash()


def conferencia(mp4: Path, cache: CacheHash = CACHE) -> Conferencia | None:
    """O veredito do QC deste mp4, ou None (sem conferência)."""
    try:
        st = os.lstat(mp4)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    j = _ler_qc(arquivo_qc(mp4))
    if j is None:
        return None
    sha, tamanho, veredito, forcado = j.get("sha256"), j.get("tamanho"), j.get("veredito"), j.get("forcado", False)
    if (j.get("previa") != mp4.name or not isinstance(sha, str) or not SHA256.fullmatch(sha)
            or type(tamanho) is not int or tamanho != st.st_size
            or not isinstance(veredito, str) or veredito not in VEREDITOS or forcado not in (True, False)
            or type(forcado) is not bool):
        return None
    if cache.sha256(mp4, st) != sha:
        return None
    return Conferencia(veredito, forcado=forcado)
