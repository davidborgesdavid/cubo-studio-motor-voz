from __future__ import annotations

import copy
import itertools
import json
import re
import secrets
import shutil
import threading
import time
from datetime import UTC, datetime
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .arquivos import escrever_json, ler_json
from .erros import ApiErro
from .registro import CapacidadeInfo

ESTADOS_FINAIS = frozenset({"concluido", "erro"})
NA_FILA = "na_fila"
ID_JOB = re.compile(r"^j_\d{8}_\d{6}_[0-9a-f]{4}$")


class Jobs:
    """Pastas de job em <raiz>/trabalho/<job-id>/ (job.json, status.json, log.txt, saida/)."""

    def __init__(self, raiz: Path, cache_s: float = 0.0, relogio: Callable[[], float] = time.monotonic):
        """cache_s: por quanto tempo a varredura de trabalho/ (todos, na_fila) é reaproveitada. Toda escrita da própria
        central a invalida; o que o motor grava direto no disco aparece em até cache_s. 0 = sem cache."""
        self.base = raiz / "trabalho"
        self.cache_s = cache_s
        self._relogio = relogio
        self._trava_cache = threading.Lock()
        self._trava_varredura = threading.Lock()  # uma revarredura por vez quando o cache vence (single-flight)
        # (quando, geração, varredura, número da varredura)
        self._cache: tuple[float, int, list[dict[str, Any]], int] | None = None
        self._geracao = 0  # sobe a cada escrita: varredura começada antes dela não entra no cache
        self._numeros = itertools.count(1)  # cada varredura nova ganha um número (chave dos caches derivados)

    def _invalidar(self) -> None:
        with self._trava_cache:
            self._geracao += 1
            self._cache = None

    def criar(self, info: CapacidadeInfo, entradas: list[str], parametros: dict[str, Any],
              agora: datetime, estimativa_s: int = 0, na_fila: bool = False,
              cliente: str | None = None, origem: str | None = None,
              escopo_origem: str | None = None, etapa: str = "", marca: str | None = None) -> dict[str, Any]:
        """escopo_origem: quem criou ("total", "voz", "mcp", "painel", "central"); os tokens restritos só veem os
        jobs do próprio escopo. etapa: a inicial do job aceito (na fila é sempre "na fila"). marca: a pasta do
        cliente (histórico e cota); sem marca, o job não conta na cota."""
        self.base.mkdir(parents=True, exist_ok=True)
        while True:
            job_id = f"j_{agora.astimezone(UTC):%Y%m%d_%H%M%S}_{secrets.token_hex(2)}"
            pasta = self.base / job_id
            try:
                pasta.mkdir()
                break
            except FileExistsError:
                continue
        (pasta / "saida").mkdir()
        iso = agora.isoformat()
        escrever_json(pasta / "job.json", {
            "id": job_id,
            "capacidade": info.nome,
            "motor": info.motor,
            "entradas": entradas,
            "parametros": parametros,
            "estimativa_s": estimativa_s,
            "cliente": cliente,
            "criado_em": iso,
            **({"origem": origem} if origem else {}),  # "painel": o motor só roda videos-apagar com esta marca
            **({"escopo_origem": escopo_origem} if escopo_origem else {}),
            **({"marca": marca} if marca else {}),
        })
        status = {
            "id": job_id,
            "capacidade": info.nome,
            "motor": info.motor,
            "status": NA_FILA if na_fila else "aceito",
            "pesada": info.pesada,  # a recuperação sabe a vaga mesmo com o motor fora do ar na subida
            "progresso": 0.0,
            "etapa": "na fila" if na_fila else etapa,
            "saidas": [],
            "erro": None,
            "estimativa_s": estimativa_s,
            "cliente": cliente,
            "criado_em": iso,
            "atualizado_em": iso,
            **({"escopo_origem": escopo_origem} if escopo_origem else {}),
            **({"marca": marca} if marca else {}),
        }
        escrever_json(pasta / "status.json", status)
        self._invalidar()
        return status

    def pasta(self, job_id: str) -> Path:
        if not ID_JOB.match(job_id):
            raise ApiErro(404, "NAO_ENCONTRADO", f"job não encontrado: {job_id}")
        return self.base / job_id

    def ler(self, job_id: str) -> dict[str, Any]:
        pasta = self.pasta(job_id)
        try:
            return self._com_escopo(ler_json(pasta / "status.json"), pasta)
        except FileNotFoundError:
            raise ApiErro(404, "NAO_ENCONTRADO", f"job não encontrado: {job_id}") from None

    @staticmethod
    def _com_escopo(status: Any, pasta: Path) -> Any:
        """Job aberto migrado (migrar_escopo_origem) tem o escopo só no job.json: completa o status com ele. Só lê o
        job.json de job aberto sem o campo (poucos); final e na fila já o têm no status.json."""
        if (not isinstance(status, dict) or status.get("escopo_origem")
                or status.get("status") in ESTADOS_FINAIS or status.get("status") == NA_FILA):
            return status
        try:
            escopo = ler_json(pasta / "job.json").get("escopo_origem")
        except (OSError, json.JSONDecodeError, AttributeError):
            return status
        return {**status, "escopo_origem": escopo} if isinstance(escopo, str) and escopo else status

    def atualizar(self, job_id: str, agora: datetime | None = None, **campos: Any) -> dict[str, Any]:
        status = self.ler(job_id)
        status.update(campos, atualizado_em=(agora or datetime.now(UTC)).isoformat())
        escrever_json(self.pasta(job_id) / "status.json", status)
        self._invalidar()
        return status

    def remover(self, job_id: str) -> None:
        """Apaga a pasta de um job que o motor nem recebeu (ex.: motor ocupado com job leve)."""
        shutil.rmtree(self.pasta(job_id), ignore_errors=True)
        self._invalidar()

    def na_fila(self) -> list[dict[str, Any]]:
        """Jobs esperando vez, do mais antigo para o mais novo (o id começa pela data e hora em UTC)."""
        return [s for s in self.nao_finalizados() if s.get("status") == NA_FILA]

    def marcar_erro(self, job_id: str, codigo: str, mensagem: str,
                    agora: datetime | None = None) -> dict[str, Any]:
        status = self.ler(job_id)
        if status.get("status") in ESTADOS_FINAIS:
            return status
        status.update(
            status="erro",
            erro={"codigo": codigo, "mensagem": mensagem},
            atualizado_em=(agora or datetime.now(UTC)).isoformat(),
        )
        escrever_json(self.pasta(job_id) / "status.json", status)
        self._invalidar()
        return status

    def abertos_do_projeto(self, cliente: str, projeto: str, prefixo: str = "videos-") -> list[dict[str, Any]]:
        """Jobs ainda não terminados (na fila, aceitos, rodando) com estes cliente e projeto nos parâmetros. Sempre do
        disco (sem o cache): decide se um videos-* pode começar."""
        saida = []
        for st in self.nao_finalizados(fresco=True):
            if not str(st.get("capacidade", "")).startswith(prefixo):
                continue
            try:
                par = ler_json(self.base / st["id"] / "job.json").get("parametros")
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(par, dict) and par.get("cliente") == cliente and par.get("projeto") == projeto:
                saida.append(st)
        return saida

    def nao_finalizados(self, fresco: bool = False) -> list[dict[str, Any]]:
        return [s for s in self.todos(fresco) if s.get("status") not in ESTADOS_FINAIS]

    def parametros(self, job_id: str) -> dict[str, Any]:
        """parametros do job.json ({} se ilegível)."""
        try:
            par = ler_json(self.pasta(job_id) / "job.json").get("parametros")
        except (OSError, json.JSONDecodeError, AttributeError, ApiErro):
            return {}
        return par if isinstance(par, dict) else {}

    def migrar_escopo_origem(self, regra: Callable[[dict[str, Any], dict[str, Any]], str | None]) -> int:
        """Migração única (na subida) dos jobs de antes do `escopo_origem`: `regra(status, job)` diz o escopo ou None
        (fica sem: só o token completo vê). Idempotente: job que já tem escopo_origem não é tocado. Devolve quantos
        mudaram."""
        mudados = 0
        for status in self.todos(fresco=True):
            if status.get("escopo_origem"):  # (o _varrer já completa o de job aberto a partir do job.json)
                continue
            pasta = self.base / status["id"]
            try:
                job = ler_json(pasta / "job.json")
            except (OSError, json.JSONDecodeError):
                job = {}
            job = job if isinstance(job, dict) else {}
            escopo = regra(status, job)
            if not escopo:
                continue
            if job:
                escrever_json(pasta / "job.json", {**job, "escopo_origem": escopo})
            # O motor regrava status.json enquanto o job roda (aceito/rodando): gravar nele agora podia apagar o
            # progresso que ele acabou de escrever. Aberto, o escopo fica só no job.json (o motor não o regrava) e as
            # leituras o completam de lá; finais e na fila (só a central grava) recebem no status.json também.
            if status.get("status") in ESTADOS_FINAIS or status.get("status") == NA_FILA:
                escrever_json(pasta / "status.json", {**status, "escopo_origem": escopo})
            mudados += 1
        if mudados:
            self._invalidar()
        return mudados

    def todos(self, fresco: bool = False) -> list[dict[str, Any]]:
        """Status de todas as pastas de job válidas, do mais antigo para o mais novo. Devolve cópias profundas (pode
        mexer em tudo, inclusive saidas e erro, sem estragar o cache). Reaproveita a varredura por até `cache_s`;
        vencida, só um pedido varre o disco e os simultâneos esperam e usam a mesma (single-flight). `fresco` lê do
        disco na hora, sem esperar nem alimentar a fila de quem espera."""
        if self.cache_s <= 0:
            return self._varrer()
        if fresco:
            return copy.deepcopy(self._varrer_e_guardar()[1])
        return copy.deepcopy(self.leitura()[1])

    def leitura(self) -> tuple[int, list[dict[str, Any]]]:
        """Como todos(), sem a cópia profunda: (número da varredura, lista). A lista e os dicts são os do cache: quem
        chama só lê, nunca altera. O número muda a cada varredura nova (sem cache, a cada chamada): serve de chave para
        os caches de quem deriva algo da lista (histórico, cota)."""
        if self.cache_s <= 0:
            return next(self._numeros), self._varrer()
        cache = self._cache_valido()
        if cache is None:
            with self._trava_varredura:
                cache = self._cache_valido()  # outro pedido pode ter varrido enquanto este esperava a vez
                if cache is None:
                    cache = self._varrer_e_guardar()
        return cache

    def _cache_valido(self) -> tuple[int, list[dict[str, Any]]] | None:
        agora = self._relogio()
        with self._trava_cache:
            cache = self._cache
        return (cache[3], cache[2]) if cache is not None and agora - cache[0] < self.cache_s else None

    def _varrer_e_guardar(self) -> tuple[int, list[dict[str, Any]]]:
        agora = self._relogio()
        with self._trava_cache:
            geracao = self._geracao
        varredura, numero = self._varrer(), next(self._numeros)
        with self._trava_cache:
            if self._geracao == geracao:  # nenhuma escrita no meio: a varredura vale
                self._cache = (agora, geracao, varredura, numero)
        return numero, varredura

    def _varrer(self) -> list[dict[str, Any]]:
        if not self.base.is_dir():
            return []
        resultado = []
        for pasta in sorted(self.base.iterdir()):
            if not ID_JOB.match(pasta.name) or not pasta.is_dir():
                continue
            try:
                status = ler_json(pasta / "status.json")
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(status, dict) or not all(status.get(c) for c in ("id", "capacidade", "motor")):
                continue
            resultado.append(self._com_escopo(status, pasta))
        return resultado
