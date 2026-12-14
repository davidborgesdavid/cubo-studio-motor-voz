"""Rotas da narração (ElevenLabs), com chave própria da central. Ficam fora da fila de jobs e do `falar`.

Nada do que chega (projeto, corpo) volta nas respostas de erro, e as mensagens de erro vêm só do motor de narração,
que não repete chave nem texto. Um erro inesperado vira NARRACAO_FALHOU sem detalhe.
"""
from __future__ import annotations

import base64
import fcntl
import hmac
import logging
import os
import re
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

import anyio
from anyio import to_thread
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from .base import ErroDeJob
from .eleven import Eleven
from .narracao import Narracao
from .narracao_texto import Cena

log = logging.getLogger(__name__)

CABECALHO = "x-narracao-chave"
MAX_CORPO = 64 * 1024
ESPERA_PARADA_S = 175.0  # contada do sinal de parada; cabe nos 190 s do compose. Uma voz (até 180 s) pode não caber: a sem resposta vira incerta e se recupera
VAGAS = 8  # esperas de `gerar` ao mesmo tempo; o resto do serviço não depende delas
BLOQUEIO = "fora-deste-servico"  # valor que o compose põe nos outros serviços (vazio, o Coolify troca)
CHAVE_MIN = 32
_PROJETO = re.compile(r"[a-z0-9][a-z0-9_-]{0,99}")
_TRAVAS: list[int] = []  # descritores com a trava de processo; ficam abertos até o processo acabar

MSG_SEM_CHAVE = ("A voz da ElevenLabs não está ligada neste estúdio: falta a chave no servidor. "
                 "Quem cuida disso é o Wellington.")
MSG_FFMPEG = ("A voz foi gerada e está guardada, mas o corte do áudio falhou. Repetir o pedido não gasta "
              "créditos de novo.")

# código -> (HTTP, cobrado)
CODIGOS: dict[str, tuple[int, str]] = {
    "NARRACAO_DESLIGADA": (503, "nao"), "ORCAMENTO_INVALIDO": (404, "nao"), "SALDO_INSUFICIENTE": (402, "nao"),
    "SALDO_INDISPONIVEL": (502, "nao"), "CHAVE_RECUSADA": (502, "nao"), "VOZ_OCUPADA": (429, "nao"),
    "VOZ_INCERTA": (502, "talvez"), "TEMPOS_INESPERADOS": (502, "sim"), "FFMPEG_FALHOU": (502, "sim"),
    "NARRACAO_FALHOU": (500, "talvez"), "ENTRADA_INVALIDA": (400, "nao"),
}


# --- chaves e pasta ----------------------------------------------------------------------------------------------

def ler_chaves(ambiente: MutableMapping[str, str]) -> tuple[SecretStr | None, SecretStr | None]:
    """Tira ELEVENLABS_API_KEY e NARRACAO_CHAVE do ambiente (nenhum subprocesso as herda). Vazio = ausente.
    Devolve (chave da ElevenLabs, chave da central). Central com menos de 32 caracteres vale como ausente (log de erro, sem o valor)."""
    eleven = (ambiente.pop("ELEVENLABS_API_KEY", None) or "").strip()
    central = (ambiente.pop("NARRACAO_CHAVE", None) or "").strip()
    for nome, valor in (("ELEVENLABS_API_KEY", eleven), ("NARRACAO_CHAVE", central)):
        if valor == BLOQUEIO:
            log.warning("%s veio com o valor de bloqueio do compose: tratada como ausente.", nome)
    eleven = "" if eleven == BLOQUEIO else eleven
    central = "" if central == BLOQUEIO else central
    if central and len(central) < CHAVE_MIN:
        # Só a narração fica desligada; o resto do motor de voz sobe igual.
        log.error("NARRACAO_CHAVE precisa ter pelo menos %d caracteres: narração desligada.", CHAVE_MIN)
        central = ""
    return (SecretStr(eleven) if eleven else None, SecretStr(central) if central else None)


def abrir_narracao(pasta: Path, chave_eleven: SecretStr | None) -> tuple[Narracao, str | None]:
    """Cria a Narracao. Devolve (narracao, motivo): `motivo` só vem quando ela ficou desligada por causa da pasta ou
    da trava. Um processo só por pasta (trava de arquivo): o segundo fica desligado, e o serviço sobe igual."""
    if chave_eleven is None:
        return Narracao(None, pasta), None
    fd: int | None = None
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        fd = os.open(pasta / ".trava", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            log.warning("Narração desligada: outro processo já usa a pasta da narração.")
            return Narracao(None, pasta), "outro processo já está usando a pasta da narração"
        narracao = Narracao(Eleven(chave_eleven), pasta)
    except Exception as e:  # noqa: BLE001 - pasta ruim desliga a narração, nunca derruba o serviço
        if fd is not None:
            try:
                os.close(fd)  # solta a trava
            except OSError:
                pass
        log.warning("Narração desligada: a pasta da narração não está utilizável (%s).", type(e).__name__)
        return Narracao(None, pasta), "a pasta da narração não está disponível"
    _TRAVAS.append(fd)
    return narracao, None


# --- corpos ------------------------------------------------------------------------------------------------------

class _Corpo(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class CorpoEstimar(_Corpo):
    cenas: list[Cena]
    voz: str = "elvis"
    refazer: list[str] = []
    inteira: bool = False


class CorpoGerar(_Corpo):
    orcamento: str
    espera_s: float = Field(default=0, ge=0, le=45)


# --- rotas -------------------------------------------------------------------------------------------------------

def _erro(codigo: str, mensagem: str) -> JSONResponse:
    http, cobrado = CODIGOS.get(codigo, CODIGOS["NARRACAO_FALHOU"])
    if codigo not in CODIGOS:
        codigo, mensagem = "NARRACAO_FALHOU", "A narração falhou por um erro interno."
    if codigo == "FFMPEG_FALHOU":
        mensagem = MSG_FFMPEG
    return JSONResponse(status_code=http, content={"codigo": codigo, "mensagem": mensagem, "cobrado": cobrado})


def _invalido(mensagem: str = "Corpo inválido. Confira os campos e os tamanhos.") -> JSONResponse:
    return _erro("ENTRADA_INVALIDA", mensagem)


async def _ler_corpo(request: Request) -> bytes | None:
    declarado = request.headers.get("content-length")
    if declarado is not None and (not declarado.isdigit() or int(declarado) > MAX_CORPO):
        return None
    pedacos: list[bytes] = []
    total = 0
    async for pedaco in request.stream():
        total += len(pedaco)
        if total > MAX_CORPO:
            return None
        pedacos.append(pedaco)
    return b"".join(pedacos)


def registrar_narracao(app: FastAPI, narracao: Narracao, chave: SecretStr, motivo_desligada: str | None = None) -> None:
    esperada = chave.get_secret_value().encode()
    sem_chave = (MSG_SEM_CHAVE if motivo_desligada is None else
                 f"A voz da ElevenLabs está desligada neste estúdio: {motivo_desligada}. "
                 "Quem cuida disso é o Wellington.")

    def barrar(request: Request, projeto: str) -> JSONResponse | None:
        enviada = request.headers.get(CABECALHO, "").encode("latin-1", "replace")
        if not hmac.compare_digest(enviada, esperada):
            return JSONResponse(status_code=401, content={"codigo": "NAO_AUTORIZADO",
                                                          "mensagem": "Chave da narração ausente ou errada."})
        if not narracao.ligada:
            return _erro("NARRACAO_DESLIGADA", sem_chave)
        if not _PROJETO.fullmatch(projeto):
            return _invalido("Nome de projeto inválido.")
        return None

    vagas = anyio.CapacityLimiter(VAGAS)

    async def executar(fn: Any, *args: Any) -> JSONResponse:
        try:
            vagas.acquire_nowait()
        except anyio.WouldBlock:
            return _erro("VOZ_OCUPADA", "A narração já tem pedidos demais esperando; tente de novo em instantes.")
        try:
            resultado = await to_thread.run_sync(fn, *args)
        except ErroDeJob as e:
            return _erro(e.codigo, e.mensagem)
        except Exception as e:  # noqa: BLE001 - sem detalhe: nada do pedido nem do erro vai para a resposta ou o log
            log.error("Erro inesperado na narração (%s).", type(e).__name__)
            return _erro("NARRACAO_FALHOU", "")
        finally:
            vagas.release()
        return JSONResponse(content=resultado)

    @app.post("/narracao/{projeto}/estimar")
    async def estimar(projeto: str, request: Request) -> JSONResponse:
        if (r := barrar(request, projeto)) is not None:
            return r
        bruto = await _ler_corpo(request)
        if bruto is None:
            return _invalido("Corpo grande demais (até 64 KB).")
        try:
            corpo = CorpoEstimar.model_validate_json(bruto)
        except ValidationError:
            return _invalido()
        return await executar(narracao.estimar, projeto, corpo.cenas, corpo.voz, corpo.refazer, corpo.inteira)

    @app.post("/narracao/{projeto}/gerar")
    async def gerar(projeto: str, request: Request) -> JSONResponse:
        if (r := barrar(request, projeto)) is not None:
            return r
        bruto = await _ler_corpo(request)
        if bruto is None:
            return _invalido("Corpo grande demais (até 64 KB).")
        try:
            corpo = CorpoGerar.model_validate_json(bruto)
        except ValidationError:
            return _invalido()
        return await executar(narracao.gerar, projeto, corpo.orcamento, corpo.espera_s)

    def _pacote(projeto: str, orcamento: str) -> dict[str, Any]:
        cenas = narracao.pacote(projeto, orcamento)
        return {"cenas": [{**c, "mp3": base64.b64encode(c["mp3"]).decode("ascii")} for c in cenas]}

    @app.get("/narracao/{projeto}/pacote/{orcamento}")
    async def pacote(projeto: str, orcamento: str, request: Request) -> JSONResponse:
        if (r := barrar(request, projeto)) is not None:
            return r
        return await executar(_pacote, projeto, orcamento)

    @app.get("/narracao/{projeto}")
    async def conta(projeto: str, request: Request) -> JSONResponse:
        if (r := barrar(request, projeto)) is not None:
            return r
        return await executar(narracao.conta, projeto)
