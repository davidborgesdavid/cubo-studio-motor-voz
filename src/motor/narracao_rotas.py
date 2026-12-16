"""Rotas da narração (ElevenLabs), com chave própria da central. Ficam fora da fila de jobs e do `falar`.

Nada do que chega (projeto, corpo) volta nas respostas de erro, e as mensagens de erro vêm só do motor de narração,
que não repete chave nem texto. Um erro inesperado vira NARRACAO_FALHOU sem detalhe.
"""
from __future__ import annotations

import base64
import fcntl
import functools
import hmac
import logging
import os
import re
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

import anyio
from anyio import to_thread
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from .base import ErroDeJob
from .eleven import Eleven
from .narracao import CLIENTE_ANTIGO, MSG_OMNI_SO_POR_MARCA, Narracao
from .narracao_texto import Cena
from .narracao_vozes import MODELO_PADRAO, PREFIXO_OMNI, VozInvalida, cliente_valido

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
    "NARRACAO_FALHOU": (500, "talvez"), "ENTRADA_INVALIDA": (400, "nao"), "VOZ_INVALIDA": (422, "nao"),
    "VOZ_JA_EXISTE": (409, "nao"), "OMNIVOICE_INDISPONIVEL": (503, "nao"),
}
# Rotas antigas: a central de produção só conhece os códigos de antes; os novos viram o antigo mais próximo, e um
# código sem equivalente vira NARRACAO_FALHOU (falha fechada).
CODIGOS_ANTIGOS = frozenset({
    "NARRACAO_DESLIGADA", "ORCAMENTO_INVALIDO", "SALDO_INSUFICIENTE", "SALDO_INDISPONIVEL", "CHAVE_RECUSADA",
    "VOZ_OCUPADA", "VOZ_INCERTA", "TEMPOS_INESPERADOS", "FFMPEG_FALHOU", "NARRACAO_FALHOU", "ENTRADA_INVALIDA",
})
CODIGOS_PARA_ANTIGAS = {"VOZ_INVALIDA": "ENTRADA_INVALIDA", "VOZ_JA_EXISTE": "ENTRADA_INVALIDA",
                        "OMNIVOICE_INDISPONIVEL": "NARRACAO_DESLIGADA"}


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
    voz: str = Field(default="elvis", max_length=120)
    refazer: list[str] = []
    inteira: bool = False


class CorpoGerar(_Corpo):
    orcamento: str
    espera_s: float = Field(default=0, ge=0, le=45)


class CorpoVoz(_Corpo):
    voice_id: str = Field(max_length=64)
    nome: str = Field(max_length=200)
    dono: str = Field(max_length=64)
    modelo: str = Field(default=MODELO_PADRAO, max_length=64)


# --- rotas -------------------------------------------------------------------------------------------------------

def _erro(codigo: str, mensagem: str, extra: dict[str, Any] | None = None) -> JSONResponse:
    http, cobrado = CODIGOS.get(codigo, CODIGOS["NARRACAO_FALHOU"])
    if codigo not in CODIGOS:
        codigo, mensagem, extra = "NARRACAO_FALHOU", "A narração falhou por um erro interno.", None
    if codigo == "FFMPEG_FALHOU":
        mensagem = MSG_FFMPEG
    return JSONResponse(status_code=http, content={"codigo": codigo, "mensagem": mensagem, "cobrado": cobrado,
                                                   **(extra or {})})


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
    """Nada da narração bloqueia o laço: as rotas `async def` só fazem trabalho leve nele (chave, corpo até 64 KB) e
    mandam o resto para uma thread (`executar`, dentro das VAGAS); o cadastro de voz (minutos, com a trava do
    cadastro) é `def`, roda inteiro no threadpool e não ocupa VAGAS: outro cadastro ao mesmo tempo é recusado na hora
    pela própria trava. As rotas antigas (cliente None) só devolvem códigos que a central antiga conhece."""
    esperada = chave.get_secret_value().encode()
    sem_chave = (MSG_SEM_CHAVE if motivo_desligada is None else
                 f"A voz da ElevenLabs está desligada neste estúdio: {motivo_desligada}. "
                 "Quem cuida disso é o Wellington.")

    def barrar(request: Request, cliente: str = CLIENTE_ANTIGO, projeto: str | None = None) -> JSONResponse | None:
        enviada = request.headers.get(CABECALHO, "").encode("latin-1", "replace")
        if not hmac.compare_digest(enviada, esperada):
            return JSONResponse(status_code=401, content={"codigo": "NAO_AUTORIZADO",
                                                          "mensagem": "Chave da narração ausente ou errada."})
        if not narracao.ligada:
            return _erro("NARRACAO_DESLIGADA", sem_chave)
        if not cliente_valido(cliente):
            return _invalido("Marca inválida.")
        if projeto is not None and not _PROJETO.fullmatch(projeto):
            return _invalido("Nome de projeto inválido.")
        return None

    vagas = anyio.CapacityLimiter(VAGAS)

    def ocupada() -> JSONResponse:
        return _erro("VOZ_OCUPADA", "A narração já tem pedidos demais esperando; tente de novo em instantes.")

    def responder(fn: Any, *args: Any, antiga: bool = False) -> JSONResponse:
        """Numa thread: roda `fn` e traduz o resultado ou o erro."""
        try:
            resultado = fn(*args)
        except ErroDeJob as e:
            if antiga and e.codigo not in CODIGOS_ANTIGOS:
                if e.codigo in CODIGOS_PARA_ANTIGAS:
                    return _erro(CODIGOS_PARA_ANTIGAS[e.codigo], e.mensagem)
                log.error("Código %s sem equivalente na central antiga: vira NARRACAO_FALHOU.", e.codigo[:40])
                return _erro("NARRACAO_FALHOU", "A narração falhou por um erro interno.")
            return _erro(e.codigo, e.mensagem, {"vozes": e.vozes} if isinstance(e, VozInvalida) else None)
        except Exception as e:  # noqa: BLE001 - sem detalhe: nada do pedido nem do erro vai para a resposta ou o log
            log.error("Erro inesperado na narração (%s).", type(e).__name__)
            return _erro("NARRACAO_FALHOU", "")
        return JSONResponse(content=resultado)

    async def executar(fn: Any, *args: Any, antiga: bool = False) -> JSONResponse:
        try:
            vagas.acquire_nowait()
        except anyio.WouldBlock:
            return ocupada()
        try:
            return await to_thread.run_sync(functools.partial(responder, fn, *args, antiga=antiga))
        finally:
            vagas.release()

    def com_marca(fn: Any, cliente: str | None, **opcoes_antigas: Any) -> Any:
        """Rota nova passa a marca; a antiga chama como sempre chamou (vale cubo), mais `opcoes_antigas` quando há."""
        if cliente is None:
            return functools.partial(fn, **opcoes_antigas) if opcoes_antigas else fn
        return functools.partial(fn, cliente=cliente)

    async def _estimar(request: Request, cliente: str | None, projeto: str) -> JSONResponse:
        if (r := barrar(request, cliente or CLIENTE_ANTIGO, projeto)) is not None:
            return r
        bruto = await _ler_corpo(request)
        if bruto is None:
            return _invalido("Corpo grande demais (até 64 KB).")
        try:
            corpo = CorpoEstimar.model_validate_json(bruto)
        except ValidationError:
            return _invalido()
        vozes_pedidas = [corpo.voz, *(c.voz or "" for c in corpo.cenas)]
        if cliente is None and any(v.startswith(PREFIXO_OMNI) for v in vozes_pedidas):
            return _invalido(MSG_OMNI_SO_POR_MARCA)
        return await executar(com_marca(narracao.estimar, cliente), projeto, corpo.cenas, corpo.voz, corpo.refazer,
                              corpo.inteira, antiga=cliente is None)

    async def _gerar(request: Request, cliente: str | None, projeto: str) -> JSONResponse:
        if (r := barrar(request, cliente or CLIENTE_ANTIGO, projeto)) is not None:
            return r
        bruto = await _ler_corpo(request)
        if bruto is None:
            return _invalido("Corpo grande demais (até 64 KB).")
        try:
            corpo = CorpoGerar.model_validate_json(bruto)
        except ValidationError:
            return _invalido()
        return await executar(com_marca(narracao.gerar, cliente, so_elevenlabs=True), projeto, corpo.orcamento,
                              corpo.espera_s, antiga=cliente is None)

    def montar_pacote(cliente: str | None, projeto: str, orcamento: str) -> dict[str, Any]:
        cenas = com_marca(narracao.pacote, cliente, so_elevenlabs=True)(projeto, orcamento)
        return {"cenas": [{**c, "mp3": base64.b64encode(c["mp3"]).decode("ascii")} for c in cenas]}

    async def _pacote(request: Request, cliente: str | None, projeto: str, orcamento: str) -> JSONResponse:
        if (r := barrar(request, cliente or CLIENTE_ANTIGO, projeto)) is not None:
            return r
        return await executar(montar_pacote, cliente, projeto, orcamento, antiga=cliente is None)

    async def _conta(request: Request, cliente: str | None, projeto: str) -> JSONResponse:
        if (r := barrar(request, cliente or CLIENTE_ANTIGO, projeto)) is not None:
            return r
        return await executar(com_marca(narracao.conta, cliente), projeto, antiga=cliente is None)

    # --- vozes da narração (antes das de projeto: /narracao/vozes não é projeto) ---
    @app.get("/narracao/vozes")
    async def vozes(request: Request, cliente: str | None = None) -> JSONResponse:
        if (r := barrar(request)) is not None:
            return r
        if cliente is not None and not cliente_valido(cliente):
            return _invalido("Marca inválida.")
        return await executar(narracao.vozes, cliente)

    async def pedido_de_voz(request: Request) -> CorpoVoz | JSONResponse:
        """No laço, antes do threadpool: a chave e o corpo (até 64 KB)."""
        if (r := barrar(request)) is not None:
            return r
        bruto = await _ler_corpo(request)
        if bruto is None:
            return _invalido("Corpo grande demais (até 64 KB).")
        try:
            return CorpoVoz.model_validate_json(bruto)
        except ValidationError:
            return _invalido()

    @app.post("/narracao/vozes")
    def cadastrar_voz(pedido: Any = Depends(pedido_de_voz)) -> JSONResponse:
        # `def` de propósito: o cadastro (conferência + amostra) pode levar ~190 s com a trava do cadastro na mão.
        # Fora das VAGAS: um cadastro de cada vez, e o segundo recebe VOZ_OCUPADA na hora (a trava não espera).
        if isinstance(pedido, JSONResponse):
            return pedido
        return responder(narracao.cadastrar_voz, pedido.voice_id, pedido.nome, pedido.dono, pedido.modelo)

    # --- por marca (as da central nova) ---
    @app.post("/narracao/{cliente}/{projeto}/estimar")
    async def estimar_marca(cliente: str, projeto: str, request: Request) -> JSONResponse:
        return await _estimar(request, cliente, projeto)

    @app.post("/narracao/{cliente}/{projeto}/gerar")
    async def gerar_marca(cliente: str, projeto: str, request: Request) -> JSONResponse:
        return await _gerar(request, cliente, projeto)

    @app.get("/narracao/{cliente}/{projeto}/pacote/{orcamento}")
    async def pacote_marca(cliente: str, projeto: str, orcamento: str, request: Request) -> JSONResponse:
        return await _pacote(request, cliente, projeto, orcamento)

    @app.get("/narracao/{cliente}/{projeto}")
    async def conta_marca(cliente: str, projeto: str, request: Request) -> JSONResponse:
        return await _conta(request, cliente, projeto)

    # --- antigas: valem como cubo até a central migrar ---
    @app.post("/narracao/{projeto}/estimar")
    async def estimar(projeto: str, request: Request) -> JSONResponse:
        return await _estimar(request, None, projeto)

    @app.post("/narracao/{projeto}/gerar")
    async def gerar(projeto: str, request: Request) -> JSONResponse:
        return await _gerar(request, None, projeto)

    @app.get("/narracao/{projeto}/pacote/{orcamento}")
    async def pacote(projeto: str, orcamento: str, request: Request) -> JSONResponse:
        return await _pacote(request, None, projeto, orcamento)

    @app.get("/narracao/{projeto}")
    async def conta(projeto: str, request: Request) -> JSONResponse:
        return await _conta(request, None, projeto)
