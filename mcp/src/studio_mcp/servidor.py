"""MCP do cubo-studio: um servidor só, com as ferramentas do estúdio, para qualquer agente (Hermes, Claude...).

Rotas: /mcp (Streamable HTTP, exige Bearer de um cliente ou, com MCP_OAUTH_SENHA_SHA256, um access token OAuth), /a/<link>/<nome> (download assinado), /e/<envio>/<n> (PUT de
uma parte) e /e/<envio>/concluir (POST) — o envio_id é a credencial —, /saude, /hermes (instruções públicas) e, com o OAuth ligado (oauth.py),
/.well-known/oauth-*, /register, /authorize, /entrar e /token.
Qualquer outra rota: 404. Cada área de ferramentas fica em ferramentas/<área>.py e exige um escopo.
"""
from __future__ import annotations

import mimetypes
import re
from pathlib import PurePosixPath

import httpx
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .acesso import Acesso
from .central import Central
from .config import Settings
from . import metadados
from .erros import EstudioMCP
from .ferramentas import cadastro, envio, historico, jobs, motion, revisao, videos, voz
from .ferramentas.envio import ID_ENVIO
from .instrucoes import HERMES, INSTRUCOES
from .links import verificar
from .marcas import Marcas
from .oauth import ProvedorSenha

PARTE_MAX_BYTES = 50 * 1024 * 1024  # o túnel da Cloudflare recusa pedido acima de 100 MB
FAIXA = re.compile(r"bytes=(\d*)-(\d*)")


def faixa_simples(cabecalho: str | None) -> bool:
    """Range sintaticamente válido e de um intervalo só. O resto (malformado, várias faixas, outra unidade) o servidor
    ignora e responde 200 com o arquivo inteiro (RFC 9110 §14.2); nem vai para a central, que daria 400."""
    m = FAIXA.fullmatch((cabecalho or "").strip())
    if not m or (not m.group(1) and not m.group(2)):
        return False
    return not (m.group(1) and m.group(2) and int(m.group(1)) > int(m.group(2)))


def interpretar_faixa(cabecalho: str, total: int) -> tuple[int, int] | None:
    """Range de um intervalo só ("bytes=a-b", "bytes=a-", "bytes=-n") → (início, fim) inclusivos; None = 416 (faixa
    impossível para este arquivo). Chamar só com `faixa_simples` verdadeiro."""
    m = FAIXA.fullmatch(cabecalho.strip())
    if not m or not faixa_simples(cabecalho):
        return None
    if not m.group(1):
        n = int(m.group(2))
        return (max(0, total - n), total - 1) if n > 0 and total > 0 else None
    ini = int(m.group(1))
    fim = min(int(m.group(2)), total - 1) if m.group(2) else total - 1
    return (ini, fim) if ini <= fim and ini < total else None


async def _fatia(pedacos, ini: int, fim: int):
    """Pula `ini` bytes do fluxo e entrega até `fim` (inclusivo)."""
    pos = 0
    async for pedaco in pedacos:
        a, b = max(ini - pos, 0), min(fim + 1 - pos, len(pedaco))
        if a < b:
            yield pedaco[a:b]
        pos += len(pedaco)
        if pos > fim:
            break


def com_charset(tipo: bytes) -> bytes:
    """Content-Type de texto (text/*) ou JSON (application/json, +json) sem charset → com "; charset=utf-8".
    O resto (áudio, vídeo, octet-stream) e o charset que já veio ficam como estão."""
    essencia = tipo.split(b";", 1)[0].strip().lower()
    textual = essencia.startswith(b"text/") or essencia == b"application/json" or essencia.endswith(b"+json")
    if not textual or b"charset=" in tipo.lower():
        return tipo
    return tipo + b"; charset=utf-8"


class ComCharset:
    """Acentos: toda resposta de texto ou JSON sai com charset=utf-8.

    O Streamable HTTP do SDK responde text/event-stream sem charset e o JSONResponse do Starlette, application/json
    sem charset. Cliente HTTP que não acha charset em text/* decodifica como ISO-8859-1 (o requests faz isso), e o
    Hermes, chamando /mcp por HTTP com script próprio, lia "Ã©" no lugar de "é". O corpo já é UTF-8 (o SSE exige
    UTF-8 e o JSON sai em UTF-8): aqui só se declara no cabeçalho o que já é verdade, sem tocar no corpo.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def enviar(mensagem: Message) -> None:
            if mensagem["type"] == "http.response.start":
                mensagem["headers"] = [(k, com_charset(v) if k.lower() == b"content-type" else v)
                                       for k, v in mensagem.get("headers", [])]
            await send(mensagem)

        await self.app(scope, receive, enviar)


class ExigirToken:
    """Rejeita /mcp sem token válido antes de chegar ao SDK (as ferramentas conferem o escopo de novo)."""

    def __init__(self, app: ASGIApp, acesso: Acesso, anuncio: str = "Bearer"):
        self.app = app
        self.acesso = acesso
        self.anuncio = anuncio  # com OAuth ligado, aponta para os metadados do recurso (RFC 9728)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            cabecalhos = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            if self.acesso.quem(cabecalhos.get("authorization")) is None:
                resposta = JSONResponse({"codigo": "NAO_AUTORIZADO", "mensagem": "token ausente ou inválido"},
                                        status_code=401, headers={"WWW-Authenticate": self.anuncio})
                await resposta(scope, receive, send)
                return
        await self.app(scope, receive, send)


def criar_app(cfg: Settings, transporte_central: httpx.AsyncBaseTransport | None = None,
              intervalo_s: float = 2.0) -> ASGIApp:
    central = Central(cfg.central_url, cfg.central_token.get_secret_value(), transporte_central, intervalo_s)
    oauth = ProvedorSenha(cfg) if cfg.oauth_senha_sha256 else None
    acesso = Acesso(cfg.clientes, cfg.jobs_por_hora, Marcas(central, cfg), oauth)

    mcp = EstudioMCP("cubo-studio", instructions=INSTRUCOES)
    voz.registrar(mcp, central, acesso, cfg)
    videos.registrar(mcp, central, acesso, cfg)
    revisao.registrar(mcp, central, acesso, cfg)
    envio.registrar(mcp, central, acesso, cfg)
    cadastro.registrar(mcp, central, acesso, cfg)
    motion.registrar(mcp, central, acesso, cfg)
    jobs.registrar(mcp, central, acesso, cfg)
    historico.registrar(mcp, central, acesso, cfg)
    metadados.aplicar(mcp)

    seguranca = TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                          allowed_hosts=[*cfg.hosts, "localhost", "127.0.0.1"],
                                          allowed_origins=[f"https://{h}" for h in cfg.hosts])
    app: Starlette = mcp.streamable_http_app(transport_security=seguranca, max_request_body_size=25 * 1024 * 1024)

    async def saude(_request) -> JSONResponse:
        return JSONResponse({"ok": True})

    async def baixar(request) -> Response:
        """Link assinado: abre no navegador (inline) e o player avança (Range → 206; faixa impossível → 416)."""
        caminho = verificar(cfg.segredo_links.get_secret_value(), request.path_params["token"])
        if caminho is None:
            return JSONResponse({"codigo": "LINK_EXPIRADO", "mensagem": "link inválido ou expirado"}, status_code=404)
        faixa = request.headers.get("range")
        faixa = faixa if faixa_simples(faixa) else None  # malformado ou várias faixas: ignora (200, inteiro)
        resposta = await central.fluxo(caminho, faixa)
        if resposta.status_code == 416:
            await resposta.aclose()
            return Response(status_code=416, headers={"Content-Range": resposta.headers.get("content-range", "bytes */*"),
                                                      "Accept-Ranges": "bytes"})
        if resposta.status_code not in (200, 206):  # a central serve qualquer tamanho ao MCP (streaming, sem teto)
            await resposta.aclose()
            return JSONResponse({"codigo": "NAO_ENCONTRADO", "mensagem": "arquivo não existe mais"}, status_code=404)
        nome = re.sub(r"[^A-Za-z0-9._-]", "_", PurePosixPath(caminho).name)
        tipo = resposta.headers.get("content-type", "").split(";")[0].strip()
        if not tipo or tipo == "application/octet-stream":
            tipo = mimetypes.guess_type(nome)[0] or "application/octet-stream"
        cabecalhos = {"Content-Disposition": f'inline; filename="{nome}"', "Accept-Ranges": "bytes"}

        async def pedacos():
            try:
                async for pedaco in resposta.aiter_bytes():
                    yield pedaco
            finally:  # fim, erro ou cliente desconectado: devolve a conexão com a central
                await resposta.aclose()

        total = resposta.headers.get("content-length")
        if resposta.status_code == 206:  # a central já fez a faixa
            for k in ("content-range", "content-length"):
                if k in resposta.headers:
                    cabecalhos[k.title()] = resposta.headers[k]
            return StreamingResponse(pedacos(), status_code=206, media_type=tipo, headers=cabecalhos)
        if faixa and total and total.isdigit():  # a central ignorou o Range: a faixa sai daqui
            intervalo = interpretar_faixa(faixa, int(total))
            if intervalo is None:
                await resposta.aclose()
                return Response(status_code=416, headers={"Content-Range": f"bytes */{total}", "Accept-Ranges": "bytes"})
            ini, fim = intervalo
            cabecalhos |= {"Content-Range": f"bytes {ini}-{fim}/{total}", "Content-Length": str(fim - ini + 1)}
            return StreamingResponse(_fatia(pedacos(), ini, fim), status_code=206, media_type=tipo,
                                     headers=cabecalhos)
        if total and total.isdigit():
            cabecalhos["Content-Length"] = total
        return StreamingResponse(pedacos(), media_type=tipo, headers=cabecalhos)

    async def hermes(_request) -> Response:
        return PlainTextResponse(HERMES, media_type="text/markdown; charset=utf-8")

    def envio_desconhecido() -> JSONResponse:
        return JSONResponse({"codigo": "NAO_ENCONTRADO", "mensagem": "envio não encontrado"}, status_code=404)

    async def parte(request) -> Response:
        envio_id = request.path_params["envio_id"]
        if not ID_ENVIO.fullmatch(envio_id):
            return envio_desconhecido()
        declarado = request.headers.get("content-length", "")
        if declarado.isdigit() and int(declarado) > PARTE_MAX_BYTES:
            return JSONResponse({"codigo": "PARTE_GRANDE",
                                 "mensagem": f"cada parte tem no máximo {PARTE_MAX_BYTES} bytes"}, status_code=413)
        status, corpo = await central.repassar("PUT", f"/envios/{envio_id}/partes/{request.path_params['n']}",
                                               envio_id=envio_id, content=request.stream())
        return JSONResponse(corpo, status_code=status)

    async def concluir(request) -> Response:
        envio_id = request.path_params["envio_id"]
        if not ID_ENVIO.fullmatch(envio_id):
            return envio_desconhecido()
        status, corpo = await central.repassar("POST", f"/envios/{envio_id}/concluir")
        return JSONResponse(corpo, status_code=status)

    app.router.routes.append(Route("/saude", saude))
    app.router.routes.append(Route("/hermes", hermes))
    app.router.routes.append(Route("/a/{token}/{nome}", baixar))
    app.router.routes.append(Route("/e/{envio_id}/concluir", concluir, methods=["POST"]))
    app.router.routes.append(Route("/e/{envio_id}/{n:int}", parte, methods=["PUT"]))
    if oauth is None:
        return ComCharset(ExigirToken(app, acesso))
    app.router.routes.extend(oauth.rotas())
    return ComCharset(ExigirToken(app, acesso, f'Bearer resource_metadata="{oauth.metadados_do_recurso}"'))


def app_padrao() -> ASGIApp:
    return criar_app(Settings())
