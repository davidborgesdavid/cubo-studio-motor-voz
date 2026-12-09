"""Dicionário de pronúncia em camadas: cliente > global (versionado no repo) > regras do normalizador.

- Global: `src/motor/dicionario/global.json` (siglas, anglicismos, abreviações; seções só para leitura humana).
- Cliente: `<pasta de pronúncia>/<cliente>.json` = {"termos": {"termo": "como falar"}, "proibidas": ["..."]},
  criado sob demanda pela capacidade `pronuncia`.

Casamento de termos: palavra inteira, sem diferenciar maiúsculas, a menos que o termo seja sigla toda em maiúsculas
com vogal ("ROI", "IA", "TI": em minúsculas são palavras do português, "roi", "ia", "ti"). Sigla sem vogal ("CNPJ")
casa também em minúsculas. Abreviação em minúsculas sem vogal ("tb", "vc") não casa escrita toda em maiúsculas
("TB" é terabyte). O normalizador ainda confere o contexto de alguns termos (ver `contexto_do_termo` em falado.py:
unidade depois de número, sigla-palavra em texto gritado, "case", "ex."). Termo de uma palavra ganha o plural sozinho ("lead" -> "lide" também faz "leads" -> "lides")
quando nem o termo nem a pronúncia terminam em s, x ou z.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

from .base import ErroDeJob

ARQUIVO_GLOBAL = Path(__file__).parent / "dicionario" / "global.json"
CLIENTE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,49}")  # sempre com fullmatch
MAX_TERMO = 60
MAX_FALAR_COMO = 120
MAX_TERMOS = 500
MAX_PROIBIDAS = 100
# palavras comuns que nunca são termo de pronúncia: trocariam o texto inteiro (ou bloqueariam toda fala, se proibidas)
PALAVRAS_COMUNS = {
    "a", "e", "o", "as", "os", "de", "da", "do", "das", "dos", "em", "na", "no", "nas", "nos", "um", "uma", "uns",
    "umas", "se", "que", "é", "à", "às", "ao", "aos", "por", "para", "pra", "com", "sem", "ou", "mas", "não", "eu",
    "me", "te", "lhe", "seu", "sua", "meu", "minha", "isso", "isto", "este", "esta", "esse", "essa", "foi", "ser",
    "são", "tem", "mais", "muito", "já", "só", "como", "quando", "onde", "pelo", "pela", "num", "numa",
}
log = logging.getLogger(__name__)
_VOGAIS = set("AEIOUÁÉÍÓÚÂÊÔÃÕÀ")


def _sensivel(termo: str) -> bool:
    letras = [c for c in termo if c.isalpha()]
    return bool(letras) and all(c.isupper() for c in letras) and any(c in _VOGAIS for c in letras)


def _so_minusculas(termo: str) -> bool:
    letras = [c for c in termo if c.isalpha()]
    return len(letras) >= 2 and all(c.islower() for c in letras) and not any(c.upper() in _VOGAIS for c in letras)


def _toda_maiuscula(texto: str) -> bool:
    letras = [c for c in texto if c.isalpha()]
    return len(letras) >= 2 and all(c.isupper() for c in letras)


def _chave(termo: str) -> str:
    return re.sub(r"\s+", " ", termo.strip())


class Dicionario:
    """Termos -> pronúncia, com um regex único (o termo mais longo vence)."""

    def __init__(self, termos: dict[str, str] | None = None):
        self._sensiveis: dict[str, str] = {}
        self._insensiveis: dict[str, str] = {}
        self.termos: dict[str, str] = {}
        for termo, falado in (termos or {}).items():
            termo = _chave(termo)
            if termo and falado:
                self.termos[termo] = falado
        # abreviação em minúsculas sem vogal ("tb", "vc", "msg"): não casa escrita toda em maiúsculas
        self._so_minusculas = {t.casefold() for t in self.termos if _so_minusculas(t)}
        for termo, falado in self.termos.items():
            self._registrar(termo, falado)
        for termo, falado in self.termos.items():  # plural automático só onde não há termo explícito
            if (re.fullmatch(r"[^\W\d_]+", termo) and not termo.lower().endswith(("s", "x", "z"))
                    and " " not in falado and falado[-1:].isalpha()
                    and not falado.lower().endswith(("s", "x", "z")) and not _sensivel(termo)):
                plural = termo + "s"
                if plural.casefold() not in self._insensiveis:
                    self._insensiveis[plural.casefold()] = falado + "s"
        self.padrao = self._compilar()

    def _registrar(self, termo: str, falado: str) -> None:
        if _sensivel(termo):
            self._sensiveis[termo] = falado
        else:
            self._insensiveis[termo.casefold()] = falado

    def _compilar(self) -> re.Pattern[str] | None:
        # termos que começam com letra/número dividem um só "(?<![\w])" na frente: o regex não testa as centenas de
        # alternativas em cada posição do meio de palavra (6x mais rápido). Um termo começa com \w ou não, então os
        # dois grupos nunca disputam a mesma posição e a ordem "mais longo primeiro" vale dentro de cada um.
        com_palavra, sem_palavra = [], []
        todos = [(t, True) for t in self._sensiveis] + [(t, False) for t in self._insensiveis]
        for termo, sensivel in sorted(todos, key=lambda x: (-len(x[0]), x[0])):
            corpo = r"\s+".join(re.escape(p) for p in termo.split(" "))
            # "Post-it", "top-down", "lead-time": termo sem hífen colado a hífen + letra é outra palavra
            if not re.search(r"\w$", termo):
                depois = ""
            elif "-" in termo:
                depois = r"(?![\w])"
            else:
                depois = r"(?![\w]|-[^\W\d_])"
            peca = f"{corpo if sensivel else f'(?i:{corpo})'}{depois}"
            (com_palavra if re.match(r"\w", termo) else sem_palavra).append(peca)
        pecas = ([rf"(?<![\w])(?<![^\W\d_]-)(?:{'|'.join(com_palavra)})"] if com_palavra else []) + sem_palavra
        return re.compile("|".join(pecas)) if pecas else None

    def sigla_conhecida(self, palavra: str) -> bool:
        """Sigla do dicionário escrita em maiúsculas ("ROI", "CAC"): não indica texto gritado."""
        return palavra in self._sensiveis or (palavra.isupper() and palavra.casefold() in self._insensiveis)

    def procurar(self, texto: str) -> str | None:
        chave = _chave(texto)
        if chave in self._sensiveis:
            return self._sensiveis[chave]
        if chave.casefold() in self._so_minusculas and _toda_maiuscula(chave):
            return None  # "tb" é também, "TB" é terabyte
        return self._insensiveis.get(chave.casefold())


def termos_globais() -> dict[str, str]:
    """Todas as seções do global.json numa tabela só (chaves que começam com '_' são comentários)."""
    return dict(_termos_globais())


@lru_cache(maxsize=1)
def _termos_globais() -> tuple[tuple[str, str], ...]:
    dados = json.loads(ARQUIVO_GLOBAL.read_text(encoding="utf-8"))
    termos: dict[str, str] = {}
    for secao, valores in dados.items():
        if secao.startswith("_") or not isinstance(valores, dict):
            continue
        for termo, falado in valores.items():
            termos[_chave(termo)] = falado
    return tuple(termos.items())


@lru_cache(maxsize=1)
def dicionario_global() -> Dicionario:
    return Dicionario(termos_globais())


def combinar(globais: dict[str, str], cliente: dict[str, str]) -> dict[str, str]:
    """Cliente vence o global: mesmo termo é trocado, e termo global que contém o do cliente sai ("Meta Ads" sai se
    o cliente define "Ads")."""
    if not cliente:
        return dict(globais)
    do_cliente = {_chave(t).casefold() for t in cliente}
    saida = {}
    for termo, falado in globais.items():
        chave = termo.casefold()
        if chave in do_cliente:
            continue
        if any(re.search(rf"(?<![\w]){re.escape(c)}(?![\w])", chave) for c in do_cliente):
            continue
        saida[termo] = falado
    saida.update({_chave(t): f for t, f in cliente.items()})
    return saida


def proibidas_no_texto(texto: str, proibidas: list[str]) -> list[str]:
    achadas = []
    for palavra in proibidas:
        corpo = r"\s+".join(re.escape(p) for p in palavra.split())
        if corpo and re.search(rf"(?<![\w]){corpo}(?![\w])", texto, re.IGNORECASE):
            achadas.append(palavra)
    return achadas


def _sem_controle(texto: str) -> bool:
    return not any(unicodedata.category(c).startswith("C") for c in texto)


def validar_cliente(cliente: Any) -> str:
    if not isinstance(cliente, str) or not CLIENTE_RE.fullmatch(cliente):
        raise ErroDeJob("ENTRADA_INVALIDA", "cliente precisa ser o id da pasta do cliente (minúsculas, números e hífen)")
    return cliente


def validar_termo(termo: Any, novo: bool = True) -> str:
    """novo=True (adicionar, proibir) recusa termo de 1 caractere e palavra comum ("de", "que"): casariam em todo
    texto. remover aceita (para limpar um termo antigo que hoje seria recusado)."""
    if not isinstance(termo, str) or not termo.strip():
        raise ErroDeJob("ENTRADA_INVALIDA", "termo precisa ser texto")
    if not _sem_controle(termo):
        raise ErroDeJob("ENTRADA_INVALIDA", "termo não pode ter quebra de linha nem caracteres de controle")
    termo = _chave(termo)
    if len(termo) > MAX_TERMO or not any(c.isalnum() for c in termo):
        raise ErroDeJob("ENTRADA_INVALIDA", f"termo precisa ter de 1 a {MAX_TERMO} caracteres, com letra ou número")
    if novo and (len(termo) < 2 or termo.casefold() in PALAVRAS_COMUNS):
        raise ErroDeJob("ENTRADA_INVALIDA", f"termo '{termo}' é curto ou comum demais (trocaria palavras normais)")
    return termo


def validar_falar_como(falar_como: Any) -> str:
    if not isinstance(falar_como, str) or not falar_como.strip():
        raise ErroDeJob("ENTRADA_INVALIDA", "falar_como precisa ser texto (como a voz deve dizer o termo)")
    if not _sem_controle(falar_como):
        raise ErroDeJob("ENTRADA_INVALIDA", "falar_como não pode ter quebra de linha nem caracteres de controle")
    falar_como = _chave(falar_como)
    if len(falar_como) > MAX_FALAR_COMO or not any(c.isalpha() for c in falar_como):
        raise ErroDeJob("ENTRADA_INVALIDA", f"falar_como precisa ter de 1 a {MAX_FALAR_COMO} caracteres, com letras")
    return falar_como



def pasta_pronuncia(ambiente: dict[str, str]) -> Path:
    """Pasta dos dicionários por cliente: PRONUNCIA_DIR ou <STUDIO_ROOT>/trabalho/pronuncia. Fica dentro do volume de
    trabalho, que o container já monta com escrita: nenhuma pasta nova no host; a subpasta nasce no 1º adicionar."""
    if ambiente.get("PRONUNCIA_DIR"):
        return Path(ambiente["PRONUNCIA_DIR"])
    return Path(ambiente.get("STUDIO_ROOT") or "/studio") / "trabalho" / "pronuncia"


class Pronuncias:
    """Dicionários por cliente numa pasta (um JSON por cliente). Sem pasta: só o global."""

    def __init__(self, pasta: Path | None):
        self.pasta = Path(pasta) if pasta is not None else None
        # o lock vale só dentro deste processo (em memória): basta porque o motor roda com max_simultaneos=1 e um
        # processo só; dois processos escrevendo a mesma pasta precisariam de trava de arquivo
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, Dicionario, list[str]]] = {}

    def _arquivo(self, cliente: str) -> Path:
        validar_cliente(cliente)
        if self.pasta is None:
            raise ErroDeJob("FALHA_FERRAMENTA", "pasta de pronúncia não configurada (PRONUNCIA_DIR)")
        arquivo = (self.pasta / f"{cliente}.json").resolve()
        if arquivo.parent != self.pasta.resolve():  # defesa extra: o regex já impede ../
            raise ErroDeJob("ENTRADA_INVALIDA", "cliente inválido")
        return arquivo

    def ler(self, cliente: str) -> dict[str, Any]:
        arquivo = self._arquivo(cliente)
        if not arquivo.is_file():
            return {"termos": {}, "proibidas": []}
        try:
            dados = json.loads(arquivo.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as erro:
            raise ErroDeJob("FALHA_FERRAMENTA", f"dicionário do cliente {cliente} ilegível: {erro}") from erro
        termos = dados.get("termos") if isinstance(dados, dict) else None
        proibidas = dados.get("proibidas", []) if isinstance(dados, dict) else None
        if not isinstance(termos, dict) or not isinstance(proibidas, list) \
                or not all(isinstance(k, str) and isinstance(v, str) for k, v in termos.items()) \
                or not all(isinstance(p, str) for p in proibidas):
            raise ErroDeJob("FALHA_FERRAMENTA", f"dicionário do cliente {cliente} fora do formato")
        return {"termos": termos, "proibidas": proibidas}

    def _salvar(self, cliente: str, dados: dict[str, Any]) -> None:
        arquivo = self._arquivo(cliente)
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        conteudo = json.dumps({"termos": dict(sorted(dados["termos"].items(), key=lambda x: x[0].casefold())),
                               "proibidas": dados["proibidas"]}, ensure_ascii=False, indent=2)
        fd, tmp = tempfile.mkstemp(prefix=f".{cliente}.", suffix=".tmp", dir=arquivo.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(conteudo)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, arquivo)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        self._cache.pop(cliente, None)

    def adicionar(self, cliente: str, termo: str, falar_como: str) -> dict[str, Any]:
        termo, falar_como = validar_termo(termo), validar_falar_como(falar_como)
        with self._lock:
            dados = self.ler(cliente)
            termos = {t: f for t, f in dados["termos"].items() if t.casefold() != termo.casefold()}
            if len(termos) >= MAX_TERMOS:
                raise ErroDeJob("ENTRADA_INVALIDA", f"o cliente já tem {MAX_TERMOS} termos (limite); remova algum")
            termos[termo] = falar_como
            dados["termos"] = termos
            self._salvar(cliente, dados)
            return dados

    def proibir(self, cliente: str, termo: str) -> dict[str, Any]:
        termo = validar_termo(termo)
        with self._lock:
            dados = self.ler(cliente)
            if all(p.casefold() != termo.casefold() for p in dados["proibidas"]):
                if len(dados["proibidas"]) >= MAX_PROIBIDAS:
                    raise ErroDeJob("ENTRADA_INVALIDA", f"o cliente já tem {MAX_PROIBIDAS} proibidas (limite)")
                dados["proibidas"].append(termo)
                self._salvar(cliente, dados)
            return dados

    def remover(self, cliente: str, termo: str) -> tuple[dict[str, Any], bool]:
        termo = validar_termo(termo, novo=False)
        with self._lock:
            dados = self.ler(cliente)
            termos = {t: f for t, f in dados["termos"].items() if t.casefold() != termo.casefold()}
            proibidas = [p for p in dados["proibidas"] if p.casefold() != termo.casefold()]
            removido = len(termos) != len(dados["termos"]) or len(proibidas) != len(dados["proibidas"])
            if removido:
                dados = {"termos": termos, "proibidas": proibidas}
                self._salvar(cliente, dados)
            return dados, removido

    def dicionario(self, cliente: str | None) -> tuple[Dicionario, list[str]]:
        """Dicionário combinado (cliente > global) e as proibidas do cliente."""
        dic, proibidas, _avisos = self.dicionario_com_avisos(cliente)
        return dic, proibidas

    def dicionario_com_avisos(self, cliente: str | None) -> tuple[Dicionario, list[str], list[str]]:
        """Como `dicionario`, mais os avisos. Dicionário do cliente ilegível ou fora do formato não derruba a fala:
        cai no global (sem as proibidas do cliente) e o aviso vai para o fala.json. Quem grava (adicionar, proibir,
        remover) continua recebendo erro, para não sobrescrever o arquivo do cliente."""
        if cliente is None or self.pasta is None:
            return dicionario_global(), [], []
        arquivo = self._arquivo(cliente)
        try:
            marca = arquivo.stat().st_mtime_ns
        except FileNotFoundError:
            return dicionario_global(), [], []
        em_cache = self._cache.get(cliente)
        if em_cache is not None and em_cache[0] == marca:
            return em_cache[1], list(em_cache[2]), []
        try:
            dados = self.ler(cliente)
        except ErroDeJob as erro:
            aviso = f"{erro.mensagem}; usei só o dicionário global (corrija ou recrie o arquivo do cliente)"
            log.warning(aviso)
            return dicionario_global(), [], [aviso]
        if not dados["termos"]:
            dic = dicionario_global()
        else:
            dic = Dicionario(combinar(termos_globais(), dados["termos"]))
        self._cache[cliente] = (marca, dic, list(dados["proibidas"]))
        return dic, list(dados["proibidas"]), []
