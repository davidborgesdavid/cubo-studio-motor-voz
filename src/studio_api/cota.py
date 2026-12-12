"""Cota diária de gerações por cliente (marca), spec 12/12 B.

Conta os jobs de geração (CAPACIDADES_COM_COTA) criados hoje, no fuso do servidor, com a marca do cliente, de
qualquer origem e em qualquer estado (pediu, conta). Conta pela marca (historico.marca_de: falar usa
pronuncia_cliente), nunca pelo usuário do token. Job sem marca não conta (desenho e clonagem de voz pelo MCP); as
amostras da biblioteca (amostra-voz) nem são capacidade com cota. Limite: trabalho/cotas.json (a tela Uso e cotas
grava; clientes/ é só leitura na central) > clientes/<c>/cliente.json "cota_diaria" > STUDIO_COTA_PADRAO.

A contagem sai de uma passada só pela varredura do Jobs (sem cópia): um Counter por marca de hoje e um dos 30 dias,
em memória até a varredura mudar (toda escrita da central a renova) ou o dia virar.
"""
from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .arquivos import escrever_json, ler_json
from .historico import NOME, instante
from .jobs import Jobs

CAPACIDADES_COM_COTA = frozenset({"falar", "desenhar-voz", "clonar-voz", "videos-previa", "videos-produzir",
                                  "videos-entregar", "videos-blocos-amostra", "outpaint", "reformatar-design"})
AVISO = 0.8
ARQUIVO = "cotas.json"
LIMITE_MAX = 100000


class CotaEsgotada(Exception):
    def __init__(self, cliente: str, usado: int, limite: int):
        self.cliente, self.usado, self.limite = cliente, usado, limite
        super().__init__(f"cota de hoje do cliente {cliente} acabou ({usado} de {limite}); "
                         "volta amanhã ou aumente em Uso e cotas")


def _limite_valido(valor: Any) -> int | None:
    return valor if isinstance(valor, int) and not isinstance(valor, bool) and 1 <= valor <= LIMITE_MAX else None


class Cota:
    def __init__(self, jobs: Jobs, raiz: Path, padrao: int, marca: Callable[[dict[str, Any]], str | None],
                 relogio: Callable[[], datetime], fuso: str = "America/Sao_Paulo"):
        self.jobs, self.raiz, self.padrao, self.marca, self.relogio = jobs, raiz, padrao, marca, relogio
        self.fuso = ZoneInfo(fuso)
        self._trava = threading.Lock()
        self._contagens: tuple[tuple[int, date], Counter[str], Counter[str]] | None = None

    def _contar(self) -> tuple[Counter[str], Counter[str]]:
        """(hoje, 30 dias) por marca, numa passada; refeito só quando a varredura do Jobs muda ou o dia vira."""
        hoje = self.relogio().astimezone(self.fuso).date()
        numero, varredura = self.jobs.leitura()
        guardado = self._contagens
        if guardado is not None and guardado[0] == (numero, hoje):
            return guardado[1], guardado[2]
        inicio = hoje - timedelta(days=29)
        do_dia: Counter[str] = Counter()
        do_mes: Counter[str] = Counter()
        for s in varredura:
            if s.get("capacidade") not in CAPACIDADES_COM_COTA:
                continue
            criado = instante(s.get("criado_em"))
            dia = criado.astimezone(self.fuso).date() if criado else None
            if dia is None or not (inicio <= dia <= hoje):
                continue
            marca = self.marca(s)
            if marca is None:
                continue
            do_mes[marca] += 1
            if dia == hoje:
                do_dia[marca] += 1
        self._contagens = ((numero, hoje), do_dia, do_mes)
        return do_dia, do_mes

    def uso_hoje(self, cliente: str) -> int:
        return self._contar()[0][cliente]

    def uso_30_dias(self, cliente: str) -> int:
        return self._contar()[1][cliente]

    def _proprias(self) -> dict[str, Any]:
        try:
            dados = ler_json(self.raiz / "trabalho" / ARQUIVO)
        except (OSError, ValueError):
            return {}
        return dados if isinstance(dados, dict) else {}

    def limite_proprio(self, cliente: str) -> int | None:
        return _limite_valido(self._proprias().get(cliente))

    def limite_do_cliente_json(self, cliente: str) -> int | None:
        if not NOME.fullmatch(cliente):
            return None
        try:
            valor = ler_json(self.raiz / "clientes" / cliente / "cliente.json").get("cota_diaria")
        except (OSError, ValueError, AttributeError):
            return None
        return _limite_valido(valor)

    def limite(self, cliente: str) -> int:
        return self.limite_proprio(cliente) or self.limite_do_cliente_json(cliente) or self.padrao

    def definir(self, cliente: str, valor: int | None) -> None:
        """Grava o limite do cliente em trabalho/cotas.json; None volta ao do cliente.json (ou ao padrão)."""
        if not NOME.fullmatch(cliente):
            raise ValueError(f"cliente inválido: {cliente!r}")
        if valor is not None and _limite_valido(valor) is None:
            raise ValueError(f"o limite vai de 1 a {LIMITE_MAX}")
        with self._trava:
            dados = self._proprias()
            if valor is None:
                dados.pop(cliente, None)
            else:
                dados[cliente] = valor
            (self.raiz / "trabalho").mkdir(parents=True, exist_ok=True)
            escrever_json(self.raiz / "trabalho" / ARQUIVO, dados)

    def situacao(self, cliente: str) -> dict[str, Any]:
        """{"usado", "limite", "aviso" (≥ 80%)}: serializável em JSON."""
        usado, limite = self.uso_hoje(cliente), self.limite(cliente)
        return {"usado": usado, "limite": limite, "aviso": usado >= AVISO * limite}

    def verificar(self, cliente: str, quantos: int = 1) -> None:
        usado, limite = self.uso_hoje(cliente), self.limite(cliente)
        if usado + quantos > limite:
            raise CotaEsgotada(cliente, usado, limite)
