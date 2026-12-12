"""Histórico de gerações (spec 12/12, parte B): uma visão dos jobs de trabalho/j_*/, sem banco novo.

historico.json, na pasta do job, guarda o que a pessoa marcou (guardado = estrela, titulo, preferida) e o que só a
central grava: expirando ({"job": <id do videos-apagar>, "em": iso}) e fora_do_historico (o plano C esconde as
gerações que não são do histórico). Tirar a estrela apaga a chave.

Carência da implantação: trabalho/historico-inicio.json guarda quando a limpeza rodou pela primeira vez; nenhum
job vence antes de 30 dias depois disso (expira_em = max(criado_em, início) + 30 dias).
"""
from __future__ import annotations

import logging
import os
import re
import threading
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .arquivos import escrever_json, ler_json
from .erros import ApiErro
from .jobs import ESTADOS_FINAIS, Jobs

ARQUIVO = "historico.json"
ARQUIVO_INICIO = "historico-inicio.json"  # em trabalho/: a primeira limpeza grava {"inicio": iso}
RETENCAO = timedelta(days=30)
EXPIRA_EM_BREVE = timedelta(days=3)
TITULO_MAX = 120

log = logging.getLogger("studio_api.historico")
# marcar = ler + gravar: duas marcações ao mesmo tempo não se perdem. Reentrante: a limpeza relê, decide e grava (ou
# apaga a pasta) sem soltar a trava, e a estrela (Historico.aplicar) confere o expirando sob a mesma trava
_trava = threading.RLock()
_ouvintes: weakref.WeakSet[Historico] = weakref.WeakSet()  # os Historico vivos: marcar atualiza a cópia em memória

NOME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")  # pasta de cliente/projeto (a mesma regra do pp apagar)
# capacidade → tipo na tela. Só estes entram no histórico (e na limpeza de 30 dias); amostra-voz (biblioteca do
# plano C) fica de fora de propósito
TIPOS = {"falar": "voz", "desenhar-voz": "voz", "clonar-voz": "voz",
         "videos-previa": "video", "videos-produzir": "video", "videos-entregar": "video",
         "videos-blocos-amostra": "animacao", "outpaint": "imagem", "reformatar-design": "imagem"}
ROTULOS_TIPO = {"voz": "Voz", "video": "Vídeo", "animacao": "Animação", "imagem": "Imagem"}
IMAGEM = frozenset({"outpaint", "reformatar-design"})
# versão no projeto, como o resultado.json do motor-videos escreve (relativo à pasta do projeto)
VERSAO = re.compile(r"^(?:\.tmp/(previa-\d{1,6}\.mp4)|entregas/([A-Za-z0-9][A-Za-z0-9_.+-]{0,150}\.mp4))$")


def instante(iso: Any) -> datetime | None:
    """ISO 8601 → datetime com fuso (sem fuso = UTC); None se não der."""
    if not isinstance(iso, str) or not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


class Ilegivel(Exception):
    """O historico.json existe mas não dá para ler (pode ter a estrela: a limpeza nunca apaga nesse caso)."""


def ler_estrito(pasta_job: Path) -> dict[str, Any]:
    """O historico.json do job; {} se não existe; Ilegivel se existe e não dá para ler."""
    try:
        dados = ler_json(pasta_job / ARQUIVO)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise Ilegivel(f"{pasta_job.name}/{ARQUIVO}: {e}") from e
    if not isinstance(dados, dict):
        raise Ilegivel(f"{pasta_job.name}/{ARQUIVO}: não é um objeto")
    return dados


def ler(pasta_job: Path) -> dict[str, Any]:
    """O historico.json do job para mostrar; {} se não existe ou está ilegível (ler_estrito separa os dois)."""
    try:
        return ler_estrito(pasta_job)
    except Ilegivel:
        return {}


def marcar(pasta_job: Path, **campos: Any) -> dict[str, Any]:
    """Grava os campos no historico.json (None, False ou "" removem a chave) e devolve o conteúdo novo. Os Historico
    vivos recebem a cópia nova (as marcas ficam em memória)."""
    with _trava:
        dados = ler(pasta_job)
        for chave, valor in campos.items():
            if valor is None or valor is False or valor == "":
                dados.pop(chave, None)
            else:
                dados[chave] = valor
        escrever_json(pasta_job / ARQUIVO, dados)
        for h in list(_ouvintes):
            h._marcado(pasta_job, dados)
        return dados


def expira_em(status: dict[str, Any], marca: dict[str, Any], inicio: datetime | None = None) -> datetime | None:
    """max(criado_em, inicio) + 30 dias; com a estrela (marca["guardado"]), nunca (None). Sem criado_em legível,
    None. inicio: a primeira limpeza (carência da implantação); None = sem carência."""
    if marca.get("guardado"):
        return None
    criado = instante(status.get("criado_em"))
    if criado is None:
        return None
    return max(criado, inicio) + RETENCAO if inicio else criado + RETENCAO


def marca_de(capacidade: str, parametros: dict[str, Any]) -> str | None:
    """A marca (pasta do cliente) de um pedido: videos-* e imagem → parametros.cliente; falar →
    parametros.pronuncia_cliente (o "cliente" da fala é o dono das vozes); o resto (desenhar/clonar voz,
    amostra-voz) não tem."""
    if capacidade == "falar":
        valor = parametros.get("pronuncia_cliente")
    elif capacidade.startswith("videos-") or capacidade in IMAGEM:
        valor = parametros.get("cliente")
    else:
        return None
    return valor if isinstance(valor, str) and NOME.fullmatch(valor) else None


def versao_do_job(pasta: Path, capacidade: str, parametros: dict[str, Any]) -> dict[str, str] | None:
    """A versão de vídeo que o job produziu, lida do saida/resultado.json: {cliente, projeto, tipo (previa |
    entrega), arquivo}. videos-previa: qc.previa; videos-produzir: produzir.previa ou produzir.previa_reprovada;
    videos-entregar: a 1ª entregas/*.mp4 de arquivos. Caminho fora do formato = None (nunca vira alvo de apagar)."""
    if TIPOS.get(capacidade) != "video":
        return None
    cliente, projeto = parametros.get("cliente"), parametros.get("projeto")
    if not (isinstance(cliente, str) and NOME.fullmatch(cliente) and isinstance(projeto, str)
            and NOME.fullmatch(projeto)):
        return None
    try:
        resultado = ler_json(pasta / "saida" / "resultado.json")
    except (OSError, ValueError):
        return None
    if not isinstance(resultado, dict):
        return None
    candidatos: list[Any] = []
    qc, produzir = resultado.get("qc"), resultado.get("produzir")
    if isinstance(qc, dict):
        candidatos.append(qc.get("previa"))
    if isinstance(produzir, dict):
        candidatos += [produzir.get("previa"), produzir.get("previa_reprovada")]
    if capacidade == "videos-entregar" and isinstance(resultado.get("arquivos"), list):
        candidatos += resultado["arquivos"]
    for c in candidatos:
        achado = VERSAO.fullmatch(c) if isinstance(c, str) else None
        if achado:
            return {"cliente": cliente, "projeto": projeto, "tipo": "previa" if achado.group(1) else "entrega",
                    "arquivo": achado.group(1) or achado.group(2)}
    return None


ORIGENS = {"painel": "Painel", "mcp": "MCP", "voz": "Hermes"}  # escopo_origem → rótulo; o resto é "Central"
PERIODOS = {"hoje": 0, "7": 6, "30": 29}  # dias antes de hoje que ainda entram
MIDIA = (".mp3", ".wav", ".mp4", ".jpg", ".jpeg", ".png", ".webp")
GRUPOS = ("Hoje", "Ontem", "Esta semana", "Mais antigos")
ROTULO_VIDEO = {"videos-previa": "Prévia", "videos-produzir": "Prévia", "videos-entregar": "Entrega"}
ORIGEM_EXPIRACAO = "expiracao"  # job.json "origem" do videos-apagar da limpeza (o motor só aceita no modo versao)
LIMPEZA_INTERVALO = timedelta(hours=1)
PROVISORIO_MAX = timedelta(minutes=10)  # expirando sem job (criar_apagar em curso) mais velho que isso: sobra de queda


def _curto(texto: Any, n: int = 60) -> str:
    t = " ".join(str(texto or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def titulo_padrao(capacidade: str, parametros: dict[str, Any], criado: datetime, fuso: ZoneInfo) -> str:
    if capacidade == "falar" and parametros.get("texto"):
        return f"“{_curto(parametros['texto'])}”"
    if capacidade == "desenhar-voz" and parametros.get("descricao"):
        return f"Desenho de voz: {_curto(parametros['descricao'])}"
    if capacidade == "clonar-voz" and parametros.get("nome"):
        return f"Voz clonada: {_curto(parametros['nome'])}"
    if capacidade in ROTULO_VIDEO and parametros.get("projeto"):
        return f"{ROTULO_VIDEO[capacidade]} · {_curto(parametros['projeto'])}"
    if capacidade == "videos-blocos-amostra":
        return f"Amostra de bloco · {_curto(parametros.get('bloco') or 'bloco')}"
    if capacidade in IMAGEM:
        return f"Imagem · {capacidade}"
    return f"{capacidade} · {criado.astimezone(fuso):%d/%m %H:%M}"


@dataclass(frozen=True)
class Filtro:
    tipo: str = ""            # "" ou uma chave de ROTULOS_TIPO
    periodo: str = ""         # "" ou uma chave de PERIODOS
    guardados: bool = False
    expirando: bool = False   # só os que vencem em até 3 dias (sem estrela)
    marca: str | None = None  # só desta marca; None = todas (inclusive as sem marca)


def expira_logo(item: dict[str, Any], agora: datetime) -> bool:
    fim = item["expira_em"]
    return not item["guardado"] and fim is not None and fim - agora <= EXPIRA_EM_BREVE


def agrupar(itens: list[dict[str, Any]], agora: datetime, fuso: ZoneInfo) -> list[tuple[str, list[dict[str, Any]]]]:
    """Hoje, Ontem, Esta semana (até 6 dias antes), Mais antigos; dias no fuso do servidor. Grupos vazios saem."""
    hoje = agora.astimezone(fuso).date()
    grupos: dict[str, list[dict[str, Any]]] = {g: [] for g in GRUPOS}
    for it in itens:
        dias = (hoje - it["criado_em"].astimezone(fuso).date()).days
        g = "Hoje" if dias <= 0 else "Ontem" if dias == 1 else "Esta semana" if dias < 7 else "Mais antigos"
        grupos[g].append(it)
    return [(g, grupos[g]) for g in GRUPOS if grupos[g]]


def rotulo_expiracao(item: dict[str, Any], agora: datetime, fuso: ZoneInfo) -> tuple[str, str]:
    """(texto, classe): "★ guardado"/guardado; "expira hoje" e "em N dia(s)"/ambar (a partir de 3 dias); "N dias"."""
    if item["guardado"]:
        return "★ guardado", "guardado"
    fim = item["expira_em"]
    if fim is None:
        return "", ""
    dias = (fim.astimezone(fuso).date() - agora.astimezone(fuso).date()).days
    if fim - agora <= EXPIRA_EM_BREVE:
        if dias <= 0:
            return "expira hoje", "ambar"
        return f"em {dias} dia{'s' if dias != 1 else ''}", "ambar"
    return f"{dias} dias", ""


def para_json(item: dict[str, Any], meu: bool) -> dict[str, Any]:
    """O item para a API dos tokens: id, quem pediu e os arquivos só de quem criou (meu)."""
    fim = item["expira_em"]
    return {"id": item["id"] if meu else None, "capacidade": item["capacidade"], "tipo": item["tipo"],
            "titulo": item["titulo"], "marca": item["marca"], "quem": item["quem"] if meu else None,
            "criado_em": item["criado_em"].isoformat(), "expira_em": fim.isoformat() if fim else None,
            "guardado": item["guardado"], "preferida": item["preferida"], "arquivos": list(item["midia"]) if meu else []}


class Historico:
    """Os itens do histórico (lidos do cache do Jobs), a marcação e a limpeza.

    Em memória: o job.json de cada job (não muda depois de criado), a versão de vídeo de job terminado, as marcas do
    historico.json (lidas uma vez por job; marcar atualiza) e a lista base de itens, com chave no número da varredura
    do Jobs e numa geração local (sobe a cada marcar, _remover e na gravação do início). Os itens devolvidos são
    compartilhados: quem chama só lê."""

    def __init__(self, jobs: Jobs, raiz: Path, relogio: Callable[[], datetime], fuso: str = "America/Sao_Paulo"):
        self.jobs, self.raiz, self.relogio = jobs, raiz, relogio
        self.fuso = ZoneInfo(fuso)
        self._jobs_json: dict[str, dict[str, Any]] = {}  # job.json não muda depois de criado
        self._versoes: dict[str, dict[str, str] | None] = {}  # só de job terminado (o resultado.json não muda mais)
        self._marcas: dict[str, dict[str, Any]] = {}  # historico.json legível, por job
        self._trava_limpeza = threading.Lock()
        self._ultima_limpeza: datetime | None = None
        self._inicio: datetime | None = None  # trabalho/historico-inicio.json, depois de lido (não muda mais)
        self._trava_base = threading.Lock()
        self._geracao = 0
        self._base: tuple[tuple[int, int], list[dict[str, Any]]] | None = None
        # item de cada job, refeito só se o status, as marcas (outro dict depois de marcar) ou o início mudarem
        self._memo: dict[str, tuple[Any, ...]] = {}  # (chave do status, marcas, início, item)
        _ouvintes.add(self)

    def _mudou(self) -> None:
        with self._trava_base:
            self._geracao += 1
            self._base = None

    def _marcado(self, pasta_job: Path, dados: dict[str, Any]) -> None:
        """marcar() gravou: troca a cópia em memória (se o job é deste Jobs)."""
        if pasta_job.parent == self.jobs.base:
            self._marcas[pasta_job.name] = dict(dados)
            self._mudou()

    def marcas(self, job_id: str) -> dict[str, Any]:
        """As marcas do job (historico.json), da memória; {} se não existe ou está ilegível. Só leitura."""
        try:
            return self.marcas_estritas(job_id)
        except Ilegivel:
            return {}

    def marcas_estritas(self, job_id: str) -> dict[str, Any]:
        """Como marcas(), mas Ilegivel se o arquivo existe e não dá para ler (ilegível não fica em memória)."""
        dados = self._marcas.get(job_id)
        if dados is None:
            try:
                pasta = self.jobs.pasta(job_id)
            except ApiErro:
                return {}
            dados = self._marcas[job_id] = ler_estrito(pasta)
        return dados

    def _reler(self, job_id: str) -> dict[str, Any]:
        """Do disco (sob a trava), atualizando a memória; Ilegivel se não dá para ler."""
        self._marcas.pop(job_id, None)
        return self.marcas_estritas(job_id)

    def marcar(self, job_id: str, **campos: Any) -> dict[str, Any]:
        """historico.marcar na pasta do job (a memória se atualiza junto)."""
        return marcar(self.jobs.pasta(job_id), **campos)

    def inicio(self) -> datetime | None:
        """Quando a limpeza rodou pela primeira vez (carência da implantação); None antes disso."""
        if self._inicio is None:
            try:
                dados = ler_json(self.raiz / "trabalho" / ARQUIVO_INICIO)
            except (OSError, ValueError):
                return None
            self._inicio = instante(dados.get("inicio")) if isinstance(dados, dict) else None
        return self._inicio

    def garantir_inicio(self, agora: datetime | None = None) -> datetime:
        """A primeira chamada grava trabalho/historico-inicio.json (a data da implantação); depois só lê. A central
        chama ao subir (a carência vale desde já) e a limpeza a cada passe."""
        inicio = self.inicio()
        if inicio is None:
            agora = agora or self.relogio()
            (self.raiz / "trabalho").mkdir(parents=True, exist_ok=True)
            escrever_json(self.raiz / "trabalho" / ARQUIVO_INICIO, {"inicio": agora.isoformat()})
            self._inicio = inicio = agora
            self._mudou()
            log.info("histórico: início da limpeza em %s; nada vence antes de %s", agora.isoformat(),
                     (agora + RETENCAO).isoformat())
        return inicio

    def expira_em(self, status: dict[str, Any], marca: dict[str, Any]) -> datetime | None:
        """historico.expira_em com a carência da implantação (a mesma data na tela, na API e na limpeza)."""
        return expira_em(status, marca, self.inicio())

    def job(self, job_id: str) -> dict[str, Any]:
        if job_id not in self._jobs_json:
            try:
                dados = ler_json(self.jobs.pasta(job_id) / "job.json")
            except (OSError, ValueError, ApiErro):
                return {}
            self._jobs_json[job_id] = dados if isinstance(dados, dict) else {}
        return self._jobs_json[job_id]

    def parametros(self, job_id: str) -> dict[str, Any]:
        par = self.job(job_id).get("parametros")
        return par if isinstance(par, dict) else {}

    def marca(self, status: dict[str, Any]) -> str | None:
        """A marca gravada (status.json ou job.json); job de antes da marca: deduzida dos parametros."""
        for fonte in (status, self.job(status["id"])):
            if isinstance(fonte.get("marca"), str):
                return fonte["marca"]
        return marca_de(str(status.get("capacidade") or ""), self.parametros(status["id"]))

    def versao(self, status: dict[str, Any]) -> dict[str, str] | None:
        """A versão de vídeo do job. Só a de job terminado fica em memória: o resultado.json de job aberto ainda vai
        mudar (o motor reaproveita a prévia; um None guardado agora deixaria apagar a versão dele depois)."""
        jid = status["id"]
        if jid in self._versoes:
            return self._versoes[jid]
        versao = versao_do_job(self.jobs.pasta(jid), str(status.get("capacidade") or ""), self.parametros(jid))
        if status.get("status") in ESTADOS_FINAIS:
            self._versoes[jid] = versao
        return versao

    def item(self, status: dict[str, Any]) -> dict[str, Any] | None:
        """O item da tela, ou None se o job não é do histórico (tipo, não concluído, escondido)."""
        cap = str(status.get("capacidade") or "")
        criado = instante(status.get("criado_em"))
        if cap not in TIPOS or status.get("status") != "concluido" or criado is None:
            return None
        marcado = self.marcas(status["id"])
        if marcado.get("fora_do_historico"):
            return None
        titulo = marcado.get("titulo") if isinstance(marcado.get("titulo"), str) else ""
        return {"id": status["id"], "capacidade": cap, "tipo": TIPOS[cap],
                "titulo": titulo or titulo_padrao(cap, self.parametros(status["id"]), criado, self.fuso),
                "titulo_proprio": bool(titulo), "marca": self.marca(status), "quem": status.get("cliente"),
                "escopo_origem": status.get("escopo_origem"),
                "origem": ORIGENS.get(str(status.get("escopo_origem")), "Central"),
                "criado_em": criado, "expira_em": self.expira_em(status, marcado),
                "guardado": bool(marcado.get("guardado")), "preferida": bool(marcado.get("preferida")),
                "expirando": bool(marcado.get("expirando")),
                "midia": [s for s in status.get("saidas") or [] if isinstance(s, str) and s.lower().endswith(MIDIA)]}

    def _lista_base(self) -> list[dict[str, Any]]:
        """Todos os itens, mais novos primeiro; refeita só quando a varredura do Jobs ou a geração local muda."""
        numero, varredura = self.jobs.leitura()
        with self._trava_base:
            geracao, base = self._geracao, self._base
        if base is not None and base[0] == (numero, geracao):
            return base[1]
        lista = [it for it in map(self._item_memo, varredura) if it is not None]
        lista.sort(key=lambda i: (i["criado_em"], i["id"]), reverse=True)
        with self._trava_base:
            if self._geracao == geracao:  # nenhuma marcação no meio: a lista vale
                self._base = ((numero, geracao), lista)
        return lista

    def _item_memo(self, status: dict[str, Any]) -> dict[str, Any] | None:
        jid = status["id"]
        chave = (status.get("atualizado_em"), status.get("status"), status.get("criado_em"), status.get("marca"),
                 status.get("cliente"), status.get("escopo_origem"), tuple(status.get("saidas") or ()))
        memo = self._memo.get(jid)
        marcas = self._marcas.get(jid)
        if memo is not None and memo[0] == chave and marcas is not None and memo[1] is marcas \
                and memo[2] == self._inicio:
            return memo[3]
        item = self.item(status)
        self._memo[jid] = (chave, self._marcas.get(jid), self._inicio, item)
        return item

    def itens(self, filtro: Filtro = Filtro()) -> list[dict[str, Any]]:
        """Os itens do filtro, mais novos primeiro. Os dicts são compartilhados (cache): só leitura."""
        agora = self.relogio()
        hoje = agora.astimezone(self.fuso).date()
        lista = []
        for it in self._lista_base():
            if filtro.tipo and it["tipo"] != filtro.tipo:
                continue
            if filtro.marca is not None and it["marca"] != filtro.marca:
                continue
            if filtro.periodo in PERIODOS and \
                    (hoje - it["criado_em"].astimezone(self.fuso).date()).days > PERIODOS[filtro.periodo]:
                continue
            if filtro.guardados and not it["guardado"]:
                continue
            if filtro.expirando and not expira_logo(it, agora):
                continue
            lista.append(it)
        return lista

    def quantos_expiram(self, marca: str | None) -> int:
        """Quantos vencem em até 3 dias (sem estrela). marca None = todas as marcas (o "Todos" do seletor)."""
        return len(self.itens(Filtro(marca=marca, expirando=True)))

    def aplicar(self, job_id: str, campos: dict[str, Any]) -> dict[str, Any]:
        """Estrela (guardado), título e preferida, pela API dos tokens ou pelo painel. 404 fora do histórico; 409 se
        a geração venceu e já está sendo apagada (o expirando é conferido e a marca gravada sob a trava da limpeza).
        Devolve o item atualizado."""
        status = self.jobs.ler(job_id)
        with _trava:
            item = self.item(status)
            if item is None:
                raise ApiErro(404, "NAO_ENCONTRADO", "esta geração não está no histórico")
            if self.marcas(job_id).get("expirando"):
                raise ApiErro(409, "EXPIRANDO", "esta geração venceu e já está sendo apagada")
            limpos: dict[str, Any] = {}
            for chave in ("guardado", "preferida"):
                if chave in campos:
                    limpos[chave] = bool(campos[chave])
            if "titulo" in campos:
                limpos["titulo"] = " ".join(str(campos["titulo"] or "").split())[:TITULO_MAX]
            self.marcar(job_id, **limpos)
            return self.item(status) or item

    def _arquivo_da_versao(self, versao: dict[str, str]) -> Path:
        sub = ".tmp" if versao["tipo"] == "previa" else "entregas"
        return self.raiz / "clientes" / versao["cliente"] / "projetos" / versao["projeto"] / sub / versao["arquivo"]

    def _protecao(self, versao: dict[str, str], job_id: str, saindo: set[str],
                  varredura: list[dict[str, Any]] | None = None) -> str | None:
        """Por que a versão não pode sair agora: "aberto" se há job de vídeo não terminado no mesmo cliente/projeto
        (o motor reaproveita a prévia, previaReaproveitavel, e a versão dele só se sabe no fim); "outro" se outro
        job de vídeo terminado aponta para ela e não está saindo neste passe (esteja no prazo, guardado ou vencido
        de antes, mas mantido), ou está saindo mas ganhou a estrela no meio do passe. None = pode sair."""
        if varredura is None:
            varredura = self.jobs.leitura()[1]
        outro = None
        for s in varredura:
            if s["id"] == job_id or TIPOS.get(str(s.get("capacidade") or "")) != "video":
                continue
            if s.get("status") not in ESTADOS_FINAIS:
                par = self.parametros(s["id"])
                if par.get("cliente") == versao["cliente"] and par.get("projeto") == versao["projeto"]:
                    return "aberto"
                continue
            if outro is None and self.versao(s) == versao \
                    and (s["id"] not in saindo or self.marcas(s["id"]).get("guardado")):
                outro = "outro"
        return outro

    def _protegida(self, versao: dict[str, str], job_id: str, saindo: set[str],
                   varredura: list[dict[str, Any]] | None = None) -> bool:
        """A versão fica (_protecao diz por quê): outro job de vídeo aponta para ela ou há job de vídeo aberto no
        mesmo cliente/projeto."""
        return self._protecao(versao, job_id, saindo, varredura) is not None

    def _remover(self, status: dict[str, Any], motivo: str) -> str:
        jid = status["id"]
        with _trava:
            self.jobs.remover(jid)
            self._jobs_json.pop(jid, None)
            self._versoes.pop(jid, None)
            self._marcas.pop(jid, None)
            self._memo.pop(jid, None)
            self._mudou()
        log.info("histórico: apagado %s (%s, criado em %s): %s", jid, status.get("capacidade"),
                 status.get("criado_em"), motivo)
        return "removido"

    def _seguir_apagar(self, status: dict[str, Any], expirando: dict[str, Any]) -> str:
        """O job já tem um videos-apagar da versão (expirando.job): espera, tenta de novo ou remove a pasta."""
        jid = status["id"]
        try:
            apagar = self.jobs.ler(expirando["job"])
        except ApiErro:
            apagar = None
        if apagar is None:  # o apagar sumiu (limpo à mão): só remove se a versão também já saiu do projeto
            versao = self.versao(status)
            if versao and os.path.lexists(self._arquivo_da_versao(versao)):
                log.warning("histórico: o videos-apagar %s de %s sumiu e a versão %s continua no projeto; peço de "
                            "novo no próximo passe", expirando["job"], jid, versao)
                self.marcar(jid, expirando=None)
                return "adiado"
            return self._remover(status, f"versão já fora do projeto (o {expirando['job']} sumiu)")
        if apagar.get("status") not in ESTADOS_FINAIS:
            return "esperando"
        if apagar.get("status") == "erro":
            log.warning("histórico: o videos-apagar %s da versão de %s falhou (%s); tento de novo no próximo passe",
                        expirando["job"], jid, apagar.get("erro"))
            self.marcar(jid, expirando=None)
            return "adiado"
        return self._remover(status, f"versão apagada pelo {expirando['job']}")

    def _retirar(self, status: dict[str, Any], criar_apagar: Callable[[dict[str, str], str], dict[str, Any]],
                 origem: str, saindo: set[str], varredura: list[dict[str, Any]] | None = None) -> str:
        """Tira um job do histórico: "removido" (pasta apagada), "esperando" (o videos-apagar da versão está
        rodando), "adiado" (há job de vídeo aberto no projeto, ou não deu para criar o apagar agora; o próximo passe
        tenta de novo) ou "mantido" (na
        expiração: ganhou a estrela ou saiu do histórico depois da varredura, ou o historico.json está ilegível).
        A decisão, o expirando e o rmtree são feitos sob a trava das marcas; o criar_apagar (rede) fica fora, com um
        expirando provisório (job None) que já recusa a estrela."""
        jid = status["id"]
        with _trava:
            try:
                marcado = self._reler(jid)
            except Ilegivel as e:
                log.warning("histórico: %s fica: historico.json ilegível (%s)", jid, e)
                return "mantido"
            if origem == ORIGEM_EXPIRACAO and (marcado.get("guardado") or marcado.get("fora_do_historico")):
                return "mantido"
            expirando = marcado.get("expirando")
            if isinstance(expirando, dict) and isinstance(expirando.get("job"), str):
                return self._seguir_apagar(status, expirando)
            if isinstance(expirando, dict) and expirando.get("job") is None:
                desde = instante(expirando.get("em"))
                if desde is not None and self.relogio() - desde < PROVISORIO_MAX:
                    return "esperando"  # outro passe (ou o Apagar do painel) está criando o apagar agora
            versao = self.versao(status)
            existe = bool(versao) and os.path.lexists(self._arquivo_da_versao(versao))
            protecao = self._protecao(versao, jid, saindo, varredura) if existe else None
            if protecao == "aberto":  # espera o job aberto terminar: aí se sabe se ele reaproveitou a versão
                log.info("histórico: %s adiado (job de vídeo aberto em %s/%s)", jid, versao["cliente"],
                         versao["projeto"])
                return "adiado"
            if not existe or protecao:
                return self._remover(status, "venceu" if origem == ORIGEM_EXPIRACAO else f"apagado pelo {origem}")
            em = self.relogio().isoformat()
            self.marcar(jid, expirando={"job": None, "em": em})
        try:
            novo = criar_apagar(versao, origem)
        except Exception as e:  # noqa: BLE001 (projeto ocupado, motor fora: o próximo passe tenta de novo)
            self.marcar(jid, expirando=None)
            log.info("histórico: %s adiado (%s)", jid, getattr(e, "mensagem", e))
            return "adiado"
        self.marcar(jid, expirando={"job": novo["id"], "em": em})
        log.info("histórico: %s espera o %s apagar %s", jid, novo["id"], versao)
        return "esperando"

    def limpar(self, criar_apagar: Callable[[dict[str, str], str], dict[str, Any]]) -> dict[str, int]:
        """Um passe da limpeza: jobs terminados, sem estrela e vencidos (max(criado_em, início) + 30 dias) saem;
        aceito, na fila ou rodando nunca; historico.json ilegível, também nunca. A primeira limpeza (ou a subida da
        central) grava o início (carência da implantação). Vídeo: a versão sai pelo motor (videos-apagar modo
        versao, origem expiracao) antes da pasta do job. Os videos-apagar da expiração saem 30 dias depois.
        Devolve a contagem do passe ("mantido" só aparece se algum ganhou a estrela no meio)."""
        agora = self.relogio()
        inicio = self.garantir_inicio(agora)
        varredura = self.jobs.todos(fresco=True)
        vencidos = []
        for s in varredura:
            if s.get("status") not in ESTADOS_FINAIS:
                continue
            cap = str(s.get("capacidade") or "")
            if cap in TIPOS:
                try:
                    marcado = self.marcas_estritas(s["id"])
                except Ilegivel as e:
                    log.warning("histórico: %s fica: historico.json ilegível (%s)", s["id"], e)
                    continue
                if marcado.get("fora_do_historico"):
                    continue  # quem esconde (plano C) cuida
                fim = expira_em(s, marcado, inicio)
            elif cap == "videos-apagar" and self.job(s["id"]).get("origem") == ORIGEM_EXPIRACAO:
                fim = expira_em(s, {}, inicio)
            else:
                continue
            if fim is not None and fim <= agora:
                vencidos.append(s)
        saindo = {s["id"] for s in vencidos}
        conta = {"removido": 0, "esperando": 0, "adiado": 0}
        for s in vencidos:
            if s.get("capacidade") in TIPOS:
                r = self._retirar(s, criar_apagar, ORIGEM_EXPIRACAO, saindo, varredura)
            else:
                r = self._remover(s, "videos-apagar da expiração com mais de 30 dias")
            conta[r] = conta.get(r, 0) + 1
        if any(conta.values()):
            log.info("histórico: limpeza %s", conta)
        return conta

    def talvez_limpar(self, criar_apagar: Callable[[dict[str, str], str], dict[str, Any]]) -> dict[str, int] | None:
        """No laço da fila (a cada tique): no máximo um passe por hora e um de cada vez. None = não era a hora."""
        agora = self.relogio()
        if self._ultima_limpeza is not None and agora - self._ultima_limpeza < LIMPEZA_INTERVALO:
            return None
        if not self._trava_limpeza.acquire(blocking=False):
            return None
        try:
            primeiro = self._ultima_limpeza is None
            self._ultima_limpeza = agora
            conta = self.limpar(criar_apagar)
            if primeiro:  # o 1º passe de cada subida sempre aparece no log, mesmo sem nada vencido
                log.info("histórico: primeiro passe da limpeza desta subida %s (início %s)", conta,
                         self.inicio().isoformat() if self.inicio() else "?")
            return conta
        finally:
            self._trava_limpeza.release()

    def apagar(self, job_id: str, criar_apagar: Callable[[dict[str, str], str], dict[str, Any]]) -> str:
        """O Apagar do painel (lote): o mesmo caminho da expiração, com origem "painel"; vale com estrela também."""
        status = self.jobs.ler(job_id)
        if str(status.get("capacidade") or "") not in TIPOS:
            raise ApiErro(404, "NAO_ENCONTRADO", "esta geração não está no histórico")
        if status.get("status") not in ESTADOS_FINAIS:
            raise ApiErro(409, "JOB_ABERTO", "o pedido ainda não terminou; cancele antes de apagar")
        return self._retirar(status, criar_apagar, "painel", {job_id})
