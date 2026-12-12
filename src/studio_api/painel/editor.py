"""Editor no Studio (HyperFrames) pelo painel.

O Studio roda no motor-videos (só 127.0.0.1 lá dentro). Ele só funciona na raiz do domínio (rotas absolutas /api,
/assets, /icons, /favicon.svg, sem opção de prefixo), então a central repassa essas rotas de raiz para o motor. Quem
passa é quem tem o cookie `cubo_editor`, e o cookie só sai de POST /painel/c/<cliente>/editor, que exige a senha do
painel e o CSRF. O Studio não confere origem: aqui se exige mesma origem em todo pedido repassado.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from .base import NOME, _e
from .estilo import pagina
from .protecao import FormularioRecusado, ler_formulario, mesma_origem

log = logging.getLogger(__name__)
ID_SESSAO = re.compile(r"^[0-9a-f]{32}$")

COOKIE = "cubo_editor"
ENTRADA = "/painel/editor/"
PROJETO_STUDIO = "public"  # o Studio usa o nome da pasta aberta (projetos/<p>/public) como id do projeto
PREFIXOS_RAIZ = ("/api/", "/assets/", "/icons/")
RAIZ_EXATA = ("/favicon.svg",)
BATIMENTO_S = 25.0  # a Cloudflare corta conexão parada em 100 s; o SSE do Studio só escreve quando um arquivo muda
CSP_EDITOR = "frame-ancestors 'self'"
RELOGIO_FOLGA_S = 60  # cookie "criado no futuro" além disso não vale
FORA_PEDIDO = {"host", "cookie", "authorization", "connection", "keep-alive", "transfer-encoding", "te", "trailer",
               "upgrade", "proxy-authorization", "proxy-connection", "x-editor-chave"}
FORA_RESPOSTA = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "set-cookie",
                 "cache-control"}
METODOS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]


def eh_rota_do_editor(caminho: str) -> bool:
    return caminho.startswith(PREFIXOS_RAIZ) or caminho in RAIZ_EXATA


@dataclass(frozen=True)
class SessaoCookie:
    id: str
    cliente: str
    projeto: str


@dataclass
class ConfigEditor:
    motor_url: str
    chave: str
    chave_cookie: bytes
    http: httpx.Client
    http_async: httpx.AsyncClient
    max_corpo: int
    cookie_max_s: int = 4 * 3600

    def __repr__(self) -> str:  # nunca imprimir a chave num log ou traceback
        return f"ConfigEditor(motor_url={self.motor_url!r}, chave=***, max_corpo={self.max_corpo})"


async def com_batimento(origem: AsyncIterator[bytes], intervalo: float = BATIMENTO_S) -> AsyncIterator[bytes]:
    """Repassa o SSE e, se ficar `intervalo` s sem nada, manda um comentário. Só entre eventos (depois de "\\n\\n"):
    um comentário no meio de um evento faria o navegador despachar o evento pela metade."""
    fila: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=16)

    async def ler() -> None:
        try:
            async for pedaco in origem:
                if pedaco:
                    await fila.put(pedaco)
        except Exception:  # o Studio caiu: o EventSource do navegador reconecta sozinho
            pass
        finally:
            await fila.put(None)

    tarefa = asyncio.create_task(ler())
    fim = b"\n\n"  # os 2 últimos bytes repassados (o "\n\n" pode vir partido em dois pedaços)
    try:
        while True:
            try:
                pedaco = await asyncio.wait_for(fila.get(), intervalo)
            except TimeoutError:
                if fim == b"\n\n":
                    yield b": batimento\n\n"
                continue
            if pedaco is None:
                return
            fim = (fim + pedaco)[-2:]
            yield pedaco
    finally:
        tarefa.cancel()


def chave_do_cookie(chave_editor: str, senha_sha256: str) -> bytes:
    """Outra senha do painel ou outra chave do motor = cookies antigos inválidos."""
    return hmac.new(chave_editor.encode(), b"editor-cookie:" + senha_sha256.lower().encode(), hashlib.sha256).digest()


def assinar(chave: bytes, s: SessaoCookie, criado: int) -> str:
    corpo = f"{s.id}.{s.cliente}.{s.projeto}.{criado}"
    return f"{corpo}.{hmac.new(chave, corpo.encode(), hashlib.sha256).hexdigest()}"


def ler_cookie(chave: bytes, valor: str | None, agora: int, max_s: int) -> SessaoCookie | None:
    partes = (valor or "").split(".")
    if len(partes) != 5:
        return None
    sid, cliente, projeto, criado, mac = partes
    esperado = hmac.new(chave, ".".join(partes[:4]).encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac.encode(), esperado.encode()):
        return None
    if not (len(sid) == 32 and all(c in "0123456789abcdef" for c in sid) and NOME.fullmatch(cliente)
            and NOME.fullmatch(projeto) and criado.isdigit() and len(criado) <= 12):
        return None
    idade = agora - int(criado)
    if idade > max_s or idade < -RELOGIO_FOLGA_S:
        return None
    return SessaoCookie(sid, cliente, projeto)


def tem_composicao(pasta_cliente: Path, projeto: str) -> bool:
    """projetos/<p>/public/index.html existe, sem link no caminho e dentro da pasta do cliente."""
    projeto_dir = pasta_cliente / "projetos" / projeto
    publica = projeto_dir / "public"
    try:
        if any(p.is_symlink() for p in (pasta_cliente, pasta_cliente / "projetos", projeto_dir, publica)):
            return False
        return (publica / "index.html").is_file() and publica.resolve().is_relative_to(pasta_cliente.resolve())
    except (OSError, ValueError):
        return False


def area_editor(cliente: str, projeto: str, csrf: str, aberto: bool) -> str:
    """Botão do cartão: abrir (ou voltar) e, se aberto, fechar."""
    fechar = ""
    if aberto:
        fechar = (f'<form method="post" action="/painel/editor/fechar" class="editar">'
                  f'<input type="hidden" name="csrf" value="{_e(csrf)}">'
                  f'<input type="hidden" name="cliente" value="{_e(cliente)}">'
                  f'<input type="hidden" name="projeto" value="{_e(projeto)}">'
                  '<button type="submit" class="botao-sec">fechar Studio</button></form>'
                  '<p class="sub">Aberto no Studio; fecha sozinho depois de 20 min parado.</p>')
    return (f'<div class="botoes-editor"><form method="post" action="/painel/c/{_e(cliente)}/editor" class="editar">'
            f'<input type="hidden" name="csrf" value="{_e(csrf)}">'
            f'<input type="hidden" name="projeto" value="{_e(projeto)}">'
            f'<button type="submit">editar no Studio</button></form>{fechar}</div>')


# GET /api/projects e /api/projects/<id>: o Studio põe ali o caminho absoluto da pasta no servidor ("dir"); a página
# só mostra (aceita sem). São JSONs pequenos: só essas duas respostas são lidas inteiras para tirar o campo.
SEM_DIR = re.compile(r"^/api/projects(/[^/]+)?$")
SEM_DIR_MAX = 2 * 1024 * 1024


def _tirar_dir(dado: Any) -> Any:
    if isinstance(dado, dict):
        dado.pop("dir", None)
        if isinstance(dado.get("projects"), list):
            for item in dado["projects"]:
                if isinstance(item, dict):
                    item.pop("dir", None)
    return dado


async def sem_dir(resposta: httpx.Response, saida: dict[str, str]) -> Response:
    """Lê a resposta (já descomprimida), tira "dir" e devolve com tamanho novo. Grande ou ilegível = 502."""
    try:
        corpo = b""
        async for pedaco in resposta.aiter_bytes():
            corpo += pedaco
            if len(corpo) > SEM_DIR_MAX:
                raise ValueError("resposta grande demais")
        novo = json.dumps(_tirar_dir(json.loads(corpo)), ensure_ascii=False).encode()
    except (httpx.HTTPError, ValueError):
        return JSONResponse({"error": "resposta inválida do Studio"}, status_code=502)
    finally:
        await resposta.aclose()
    cab = {k: v for k, v in saida.items() if k.lower() not in ("content-length", "content-encoding", "etag")}
    return Response(novo, status_code=200, headers=cab, media_type="application/json")


class CorpoGrande(Exception):
    pass


async def _limitar(fluxo: AsyncIterator[bytes], maximo: int) -> AsyncIterator[bytes]:
    """Corpo sem Content-Length (chunked): corta no meio se passar do limite."""
    total = 0
    async for pedaco in fluxo:
        total += len(pedaco)
        if total > maximo:
            raise CorpoGrande
        yield pedaco


def caminho_valido(caminho: str) -> bool:
    """Caminho já decodificado: sem ".", "..", "//", "\\", "%", "?", "#" nem caractere de controle. Isso impede que
    um "%2e%2e" vire, no motor, outra sessão ou as rotas de controle do motor (que aceitam a chave)."""
    if not caminho.startswith("/") or any(c in caminho for c in "%?#\\") or any(ord(c) < 32 or ord(c) == 127
                                                                                for c in caminho):
        return False
    partes = caminho[1:].split("/")
    return all(p not in (".", "..") for p in partes) and "" not in partes[:-1]


def _cab_motor(cfg: ConfigEditor) -> dict[str, str]:
    return {"X-Editor-Chave": cfg.chave}


class ListaIndisponivel(Exception):
    pass


def listar_sessoes(cfg: ConfigEditor) -> list[dict[str, Any]]:
    """Sessões abertas no motor; sem resposta legível = ListaIndisponivel."""
    try:
        r = cfg.http.get(f"{cfg.motor_url}/editor", headers=_cab_motor(cfg), timeout=5.0)
        r.raise_for_status()
        sessoes = r.json().get("sessoes")
    except (httpx.HTTPError, ValueError, AttributeError) as erro:
        raise ListaIndisponivel(type(erro).__name__) from None
    if not isinstance(sessoes, list):
        raise ListaIndisponivel("resposta sem lista de sessões")
    return [s for s in sessoes if isinstance(s, dict)]


def sessoes_abertas(cfg: ConfigEditor) -> list[dict[str, Any]]:
    """Sessões do motor; motor fora do ar = nenhuma (o painel não pode cair por isso)."""
    try:
        return listar_sessoes(cfg)
    except ListaIndisponivel as erro:
        log.warning("não deu para listar os editores abertos no motor (%s)", erro)
        return []


def fechar_no_motor(cfg: ConfigEditor, cliente: str, projeto: str) -> None:
    try:
        cfg.http.post(f"{cfg.motor_url}/editor/fechar", json={"cliente": cliente, "projeto": projeto},
                      headers=_cab_motor(cfg), timeout=15.0)
    except httpx.HTTPError as erro:
        log.warning("não deu para fechar o editor %s/%s (%s)", cliente, projeto, type(erro).__name__)


def registrar_editor(app: FastAPI, cfg: ConfigEditor, clientes_dir: Path, entrar: Callable[..., None],
                     csrf: Callable[[], str], jobs: Any,
                     trava: AbstractContextManager[Any] | None = None) -> None:
    """trava: a da central que protege "conferir conflito de projeto + criar job" (app.py, trava_projetos)."""
    trava = trava if trava is not None else threading.Lock()

    def sessao_do_pedido(request: Request) -> SessaoCookie | None:
        return ler_cookie(cfg.chave_cookie, request.cookies.get(COOKIE), int(time.time()), cfg.cookie_max_s)

    def falha(status: int, mensagem: str, cliente: str) -> Response:
        volta = f"/painel/c/{cliente}" if NOME.fullmatch(cliente or "-") else "/painel/clientes"
        return pagina("Studio · Cubo Studio", f'<h1>Não deu para abrir o Studio</h1><p>{_e(mensagem)}</p>'
                      f'<p><a class="botao-sec" href="{volta}">voltar</a></p>', "/painel/clientes", status_code=status)

    def pedir_troca(cliente: str, projeto: str, outros: list[tuple[str, str]]) -> Response:
        """Outro projeto aberto: nada é fechado calado (a aba antiga, com o id fixo "public", passaria a gravar
        neste projeto). Só o botão explícito fecha o outro e abre este."""
        nomes = ", ".join(f"{c}/{p}" for c, p in outros)
        corpo = (f'<h1>O Studio está aberto em {_e(nomes)}. Feche-o antes.</h1>'
                 f'<p>Para editar <b>{_e(cliente)}/{_e(projeto)}</b>, feche o Studio que está aberto. A aba antiga do '
                 f'Studio deixará de funcionar (recarregá-la não abre este projeto).</p>'
                 f'<form method="post" action="/painel/c/{_e(cliente)}/editor" class="acoes">'
                 f'<input type="hidden" name="csrf" value="{_e(csrf())}">'
                 f'<input type="hidden" name="projeto" value="{_e(projeto)}">'
                 f'<input type="hidden" name="trocar" value="1">'
                 f'<button type="submit">Fechar aquele e abrir este</button>'
                 f'<a class="botao-sec" href="/painel/c/{_e(cliente)}">voltar</a></form>')
        return pagina("Studio · Cubo Studio", corpo, "/painel/clientes", status_code=409)

    def abrir_sync(cliente: str, projeto: str, trocar: bool) -> Response:
        pasta = clientes_dir / cliente
        if not (NOME.fullmatch(cliente) and NOME.fullmatch(projeto) and (pasta / "cliente.json").is_file()
                and tem_composicao(pasta, projeto)):
            return falha(404, "projeto não encontrado (ou ainda sem public/index.html: rode o build)", cliente)
        # mesma trava da checagem de conflito dos jobs: um videos-* não entra entre a checagem e o Studio subir
        with trava:
            return abrir_travado(cliente, projeto, trocar)

    def outros_abertos(cliente: str, projeto: str) -> list[tuple[str, str]]:
        return [(str(s.get("cliente")), str(s.get("projeto"))) for s in listar_sessoes(cfg)
                if (s.get("cliente"), s.get("projeto")) != (cliente, projeto)]

    def abrir_travado(cliente: str, projeto: str, trocar: bool) -> Response:
        abertos = jobs.abertos_do_projeto(cliente, projeto) if jobs is not None else []
        if abertos:
            lista = ", ".join(f'{j.get("capacidade")} {j["id"]}' for j in abertos[:5])
            return falha(409, f"há job deste projeto na fila ou rodando ({lista}); espere terminar", cliente)
        try:
            outros = outros_abertos(cliente, projeto)
            if outros and not trocar:
                return pedir_troca(cliente, projeto, outros)
            if outros:
                for c, p in outros:
                    fechar_no_motor(cfg, c, p)
                if outros_abertos(cliente, projeto):
                    return falha(502, "não deu para fechar o Studio aberto; tente de novo em instantes", cliente)
        except ListaIndisponivel:
            return falha(502, "o motor de vídeos não respondeu; tente de novo em instantes", cliente)
        try:
            r = cfg.http.post(f"{cfg.motor_url}/editor", json={"cliente": cliente, "projeto": projeto},
                              headers=_cab_motor(cfg), timeout=120.0)
        except httpx.HTTPError:
            return falha(502, "o motor de vídeos não respondeu; tente de novo em instantes", cliente)
        try:
            dados = r.json()
        except ValueError:
            dados = None
        if r.status_code != 200:
            mensagem = dados.get("mensagem") if isinstance(dados, dict) else None
            return falha(r.status_code if r.status_code in (400, 404, 409) else 502,
                         str(mensagem or f"o motor recusou (HTTP {r.status_code})")[:500], cliente)
        sid = str(dados.get("id", "")) if isinstance(dados, dict) else ""
        if not ID_SESSAO.fullmatch(sid):
            return falha(502, "o motor devolveu uma sessão inválida", cliente)
        resposta = RedirectResponse(f"{ENTRADA}#project/{PROJETO_STUDIO}", status_code=303)
        resposta.set_cookie(COOKIE, assinar(cfg.chave_cookie, SessaoCookie(sid, cliente, projeto), int(time.time())),
                            max_age=cfg.cookie_max_s, httponly=True, secure=True, samesite="strict", path="/")
        return resposta

    @app.post("/painel/c/{cliente}/editor", dependencies=[Depends(entrar)], include_in_schema=False)
    async def abrir(cliente: str, request: Request) -> Response:
        try:
            campos = await ler_formulario(request, csrf())
        except FormularioRecusado as recusa:
            return falha(recusa.status, recusa.mensagem, cliente)
        return await run_in_threadpool(abrir_sync, cliente, campos.get("projeto", ""), campos.get("trocar") == "1")

    async def repassar(request: Request, caminho: str, navegacao: bool = False) -> Response:
        """caminho começa com "/" (o que vem depois de /editor/<sessão> no motor). navegacao: a entrada, que também
        aceita Sec-Fetch-Site "none" (endereço digitado, favorito, recarregar)."""
        s = sessao_do_pedido(request)
        if s is None:
            return JSONResponse({"error": "abra o Studio pelo painel"}, status_code=401)
        digitado = navegacao and request.method == "GET" and request.headers.get("sec-fetch-site") == "none" \
            and request.headers.get("origin") is None
        if not (digitado or mesma_origem(request)):
            return JSONResponse({"error": "pedido de outra origem"}, status_code=403)
        if not caminho_valido(caminho):
            return JSONResponse({"error": "caminho inválido"}, status_code=400)
        tamanho = request.headers.get("content-length")
        if tamanho is not None and (not tamanho.isdigit() or int(tamanho) > cfg.max_corpo):
            return JSONResponse({"error": "arquivo grande demais"}, status_code=413)
        cab = {k: v for k, v in request.headers.items() if k.lower() not in FORA_PEDIDO}
        cab.update(_cab_motor(cfg))
        url = f"{cfg.motor_url}/editor/{s.id}{caminho}" + (f"?{request.url.query}" if request.url.query else "")
        corpo = None
        if request.method not in ("GET", "HEAD"):
            corpo = _limitar(request.stream(), cfg.max_corpo)
        try:
            resposta = await cfg.http_async.send(
                cfg.http_async.build_request(request.method, url, headers=cab, content=corpo), stream=True)
        except CorpoGrande:
            return JSONResponse({"error": "arquivo grande demais"}, status_code=413)
        except (httpx.HTTPError, ValueError) as erro:
            log.warning("repasse ao Studio falhou (%s)", type(erro).__name__)
            return JSONResponse({"error": "Studio fora do ar; abra de novo pelo painel"}, status_code=502)
        if resposta.status_code == 404 and resposta.headers.get("x-editor") == "sem-sessao":
            await resposta.aclose()
            return JSONResponse({"error": "o Studio fechou (ficou parado); abra de novo pelo painel"}, status_code=410)
        # sem cookie do Studio no domínio da central e sem CORS: só a própria página do Studio lê as respostas
        saida = {k: v for k, v in resposta.headers.items()
                 if k.lower() not in FORA_RESPOSTA and not k.lower().startswith("access-control-")}
        # nunca no cache da Cloudflare: um vídeo de cliente sairia de lá sem cookie
        saida["Cache-Control"] = ("private, max-age=31536000, immutable" if caminho.startswith("/assets/")
                                  else "private, no-store")
        tipo = resposta.headers.get("content-type", "")
        if request.method == "GET" and SEM_DIR.fullmatch(caminho) and resposta.status_code == 200 \
                and tipo.startswith("application/json"):
            return await sem_dir(resposta, saida)
        if tipo.startswith("text/html"):
            saida["Content-Security-Policy"] = CSP_EDITOR
        fluxo: AsyncIterator[bytes] = resposta.aiter_raw()
        if tipo.startswith("text/event-stream"):
            fluxo = com_batimento(fluxo)
            saida.pop("content-length", None)
        return StreamingResponse(fluxo, status_code=resposta.status_code, headers=saida,
                                 background=BackgroundTask(resposta.aclose))

    async def rota_raiz(request: Request) -> Response:
        return await repassar(request, request.url.path)

    for prefixo in ("/api", "/assets", "/icons"):
        app.add_api_route(prefixo + "/{resto:path}", rota_raiz, methods=METODOS, include_in_schema=False)
    app.add_api_route("/favicon.svg", rota_raiz, methods=["GET", "HEAD"], include_in_schema=False)

    @app.get(ENTRADA, dependencies=[Depends(entrar)], include_in_schema=False)
    async def entrada(request: Request) -> Response:
        """A página do Studio: senha do painel (Basic) e o cookie que só o abrir entrega."""
        if sessao_do_pedido(request) is None:
            return RedirectResponse("/painel/clientes", status_code=303)
        return await repassar(request, "/", navegacao=True)

    @app.post("/painel/editor/fechar", dependencies=[Depends(entrar)], include_in_schema=False)
    async def fechar(request: Request) -> Response:
        try:
            campos = await ler_formulario(request, csrf())
        except FormularioRecusado as recusa:
            return falha(recusa.status, recusa.mensagem, "")
        cliente, projeto = campos.get("cliente", ""), campos.get("projeto", "")
        if not (NOME.fullmatch(cliente) and NOME.fullmatch(projeto)):
            return falha(400, "projeto inválido", "")
        await run_in_threadpool(fechar_no_motor, cfg, cliente, projeto)
        resposta = RedirectResponse(f"/painel/c/{cliente}#projeto-{projeto}", status_code=303)
        s = sessao_do_pedido(request)
        if s is not None and (s.cliente, s.projeto) == (cliente, projeto):
            resposta.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return resposta
    app.state.editor_sessao_do_pedido = sessao_do_pedido
