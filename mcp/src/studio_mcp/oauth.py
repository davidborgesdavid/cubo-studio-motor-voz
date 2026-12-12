"""OAuth com a senha do estúdio: o conector personalizado do claude.ai entra como MCP_OAUTH_IDENTIDADE.

Usa a parte de autenticação do SDK `mcp` (handlers de /authorize, /token, /register e metadados) com um provedor
próprio. Fluxo: 401 em /mcp aponta para /.well-known/oauth-protected-resource/mcp (RFC 9728) → metadados do servidor
de autorização (RFC 8414) → cadastro dinâmico (RFC 7591, só redirect_uri da lista) → /authorize (PKCE S256) manda
para /entrar, a página da senha → código de uso único (5 min) → /token: access de 1 h e refresh de 30 dias que gira.

Segurança: a senha só existe como sha256 (MCP_OAUTH_SENHA_SHA256), comparada em tempo constante; 5 senhas erradas
por IP a cada 15 min (depois 429), 5 por pedido (o pedido queima) e 50 de todos por janela (429 para todos, porque o IP
vem de CF-Connecting-IP); 10 cadastros por IP por hora e 30 authorize por IP a cada 10 min; no máximo 200 páginas de
senha abertas e 100 clientes (sai o mais antigo que nunca concluiu login). Segredos de cliente, códigos e tokens ficam só como sha256 em <MCP_OAUTH_DIR>/oauth.json
(gravação atômica, vencidos limpos). Cada registro guarda a "geração" da senha: trocar a senha derruba tudo.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import html
import json
import logging
import os
import secrets
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.metadata import MetadataHandler, ProtectedResourceMetadataHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError,
                                      RefreshToken, RegistrationError, TokenError, construct_redirect_uri)
from mcp.server.auth.routes import build_metadata
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE, RequestBodyLimitMiddleware
from mcp.shared.auth import OAuthClientInformationFull, OAuthMetadata, OAuthToken, ProtectedResourceMetadata
from mcp.shared.inbound import MCP_PROTOCOL_VERSION_HEADER
from pydantic import AnyHttpUrl
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route, request_response
from starlette.types import ASGIApp, Receive, Scope, Send

from .config import Settings

CODIGO_S = 5 * 60
ACESSO_S = 3600
RENOVACAO_S = 30 * 86400
PEDIDO_S = 10 * 60  # quanto tempo a página da senha fica aberta
TENTATIVAS = 5
JANELA_S = 15 * 60
MAX_CLIENTES = 100  # o cadastro é aberto: saem os mais antigos que nunca concluíram login
MAX_PEDIDOS = 200  # páginas de senha abertas ao mesmo tempo: saem as mais antigas
ERROS_GLOBAIS = 50  # senhas erradas de todos os IPs por janela (o IP do cabeçalho pode ser forjado)
CADASTROS_POR_IP = (10, 3600)
AUTORIZACOES_POR_IP = (30, 10 * 60)

log = logging.getLogger(__name__)


def agora() -> float:
    return time.time()


def _h(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()


class Limite:
    """Janela deslizante por chave (IP). Guarda no máximo `teto_chaves` chaves: as vencidas saem primeiro."""

    def __init__(self, maximo: int, janela_s: float, teto_chaves: int = 1000):
        self.maximo, self.janela_s, self.teto_chaves = maximo, janela_s, teto_chaves
        self.registros: dict[str, deque[float]] = {}

    def _limpar(self, chave: str, t: float) -> deque[float]:
        fila = self.registros.get(chave, deque())
        while fila and t - fila[0] > self.janela_s:
            fila.popleft()
        return fila

    def usados(self, chave: str) -> int:
        return len(self._limpar(chave, agora()))

    def cheio(self, chave: str) -> bool:
        return self.usados(chave) >= self.maximo

    def contar(self, chave: str) -> None:
        t = agora()
        if chave not in self.registros and len(self.registros) >= self.teto_chaves:
            for k in list(self.registros):
                if not self._limpar(k, t):
                    del self.registros[k]
            while len(self.registros) >= self.teto_chaves:  # todas vivas: sai a de atividade mais antiga
                del self.registros[min(self.registros, key=lambda k: self.registros[k][-1])]
        fila = self._limpar(chave, t)
        fila.append(t)
        self.registros[chave] = fila
        for k in [k for k in self.registros if k != chave and not self._limpar(k, t)]:
            del self.registros[k]

    def permitir(self, chave: str) -> bool:
        """Conta um uso; False (sem contar) se já estava no limite."""
        if self.cheio(chave):
            return False
        self.contar(chave)
        return True


def ip_de(cabecalhos: Any, cliente: Any) -> str:
    """O container só recebe tráfego pelo cloudflared, que sempre põe CF-Connecting-IP."""
    return cabecalhos.get("cf-connecting-ip") or (cliente[0] if cliente else "?")


class PorIp:
    """Limite de pedidos por IP antes de chegar à rota (só nos métodos dados)."""

    def __init__(self, app: ASGIApp, limite: Limite, metodos: tuple[str, ...]):
        self.app, self.limite, self.metodos = app, limite, metodos

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in self.metodos:
            cabecalhos = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            if not self.limite.permitir(ip_de(cabecalhos, scope.get("client"))):
                resposta = JSONResponse({"error": "temporarily_unavailable",
                                         "error_description": "muitos pedidos; tente mais tarde"}, status_code=429)
                await resposta(scope, receive, send)
                return
        await self.app(scope, receive, send)


class Armazem:
    """oauth.json: clientes cadastrados, códigos e tokens, só por sha256."""

    PARTES = ("clientes", "codigos", "acessos", "renovacoes")

    def __init__(self, pasta: str):
        self.arquivo = Path(pasta) / "oauth.json"
        self.dados: dict[str, dict[str, dict[str, Any]]] = {p: {} for p in self.PARTES}
        if self.arquivo.exists():
            try:
                lido = json.loads(self.arquivo.read_text(encoding="utf-8"))
                for parte in self.PARTES:
                    self.dados[parte] = dict(lido.get(parte) or {})
            except (ValueError, AttributeError, TypeError) as e:  # corrompido: começa vazio (todos refazem login)
                log.error("oauth.json ilegível (%s); começando vazio e guardando o original ao lado", e)
                self.dados = {p: {} for p in self.PARTES}
                try:
                    os.replace(self.arquivo, self.arquivo.with_name(f"oauth.json.corrompido-{int(agora())}"))
                except OSError:
                    pass

    def __getattr__(self, parte: str) -> dict[str, dict[str, Any]]:
        if parte in self.PARTES:
            return self.dados[parte]
        raise AttributeError(parte)

    def gravar(self) -> None:
        t = agora()
        for parte in ("codigos", "acessos", "renovacoes"):
            self.dados[parte] = {k: v for k, v in self.dados[parte].items() if v["expira"] >= t}
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        temporario = self.arquivo.with_name(f".{self.arquivo.name}.{secrets.token_hex(4)}.tmp")
        try:
            with open(temporario, "w", encoding="utf-8") as f:
                f.write(json.dumps(self.dados, ensure_ascii=False))
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporario, self.arquivo)
        finally:
            temporario.unlink(missing_ok=True)


class AutenticadorCliente(ClientAuthenticator):
    """Como o do SDK, mas o segredo do cliente guardado é o sha256 (o SDK compara texto puro)."""

    async def authenticate_request(self, request: Request) -> OAuthClientInformationFull:
        form = await request.form()
        client_id = form.get("client_id")
        if not client_id:
            raise AuthenticationError("Missing client_id")
        cliente = await self.provider.get_client(str(client_id))
        if not cliente:
            raise AuthenticationError("Invalid client_id")
        metodo = cliente.token_endpoint_auth_method
        recebido: str | None = None
        if metodo == "client_secret_basic":
            cabecalho = request.headers.get("Authorization", "")
            if not cabecalho.startswith("Basic "):
                raise AuthenticationError("Missing or invalid Basic authentication in Authorization header")
            try:
                usuario, recebido = base64.b64decode(cabecalho[6:]).decode().split(":", 1)
            except (ValueError, UnicodeDecodeError, binascii.Error):
                raise AuthenticationError("Invalid Basic authentication header")
            if unquote(usuario) != client_id:
                raise AuthenticationError("Client ID mismatch in Basic auth")
            recebido = unquote(recebido)
        elif metodo == "client_secret_post":
            valor = form.get("client_secret")
            recebido = valor if isinstance(valor, str) else None
        elif metodo != "none":
            raise AuthenticationError(f"Unsupported auth method: {metodo}")
        if metodo != "none":
            if not cliente.client_secret:
                raise AuthenticationError("Client is registered for secret-based authentication but has no stored secret")
            if not recebido or not hmac.compare_digest(_h(recebido), cliente.client_secret):
                raise AuthenticationError("Invalid client_secret")
        return cliente


class ProvedorSenha:
    """OAuthAuthorizationServerProvider do SDK com a senha do estúdio no lugar de um login de terceiros."""

    def __init__(self, cfg: Settings):
        assert cfg.oauth_senha_sha256
        self.cfg = cfg
        self.url = cfg.url_publica.rstrip("/")
        self.senha_sha256 = cfg.oauth_senha_sha256
        self.geracao = _h(f"geracao:{cfg.oauth_senha_sha256}")[:16]
        self.redirects = set(cfg.oauth_redirects)
        self.recurso = f"{self.url}/mcp"
        self.pedidos: dict[str, dict[str, Any]] = {}  # páginas de senha abertas (só em memória, na ordem)
        self.erros = Limite(TENTATIVAS, JANELA_S)  # senhas erradas por IP
        self.erros_globais = Limite(ERROS_GLOBAIS, JANELA_S)  # chave única "*"
        self.cadastros = Limite(*CADASTROS_POR_IP)
        self.autorizacoes = Limite(*AUTORIZACOES_POR_IP)
        try:  # falha no boot, e não no primeiro login, se o volume não for gravável
            self.armazem = Armazem(cfg.oauth_dir)
            self.armazem.gravar()
        except OSError as e:
            raise RuntimeError(f"MCP_OAUTH_DIR={cfg.oauth_dir} não é gravável ({e}). No host, a pasta "
                               "/data/david/cubo-studio/mcp-oauth precisa existir com dono 1001 "
                               "(sudo chown 1001:1001 ...; chmod 700)") from e

    # ---- cadastro ---------------------------------------------------------------------------------------------

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        registro = self.armazem.clientes.get(client_id)
        return OAuthClientInformationFull.model_validate(registro["info"]) if registro else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        fora = [str(u) for u in client_info.redirect_uris or [] if str(u) not in self.redirects]
        if not client_info.redirect_uris or fora:
            raise RegistrationError("invalid_redirect_uri", f"redirect_uri não aceito: {fora}")
        clientes = self.armazem.clientes
        if len(clientes) >= MAX_CLIENTES:  # expulsa só quem nunca concluiu login, do mais antigo
            com_login = {r["client_id"] for parte in (self.armazem.acessos, self.armazem.renovacoes)
                         for r in parte.values() if self._vale(r)}
            sem_login = sorted((k for k in clientes if k not in com_login), key=lambda k: clientes[k]["criado"])
            excesso = len(clientes) - MAX_CLIENTES + 1
            if len(sem_login) < excesso:
                raise RegistrationError("invalid_client_metadata", "limite de clientes cadastrados")
            for k in sem_login[:excesso]:
                del clientes[k]
        info = client_info.model_dump(mode="json", exclude_none=True)
        if client_info.client_secret:
            info["client_secret"] = _h(client_info.client_secret)  # a resposta do cadastro leva o original
        self.armazem.clientes[client_info.client_id] = {"info": info, "criado": agora()}
        self.armazem.gravar()

    # ---- authorize e página da senha --------------------------------------------------------------------------

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource is not None and params.resource.rstrip("/") != self.recurso:
            raise AuthorizeError("invalid_target", f"este servidor só emite tokens para {self.recurso}")
        t = agora()
        self.pedidos = {k: v for k, v in self.pedidos.items() if v["expira"] >= t}
        while len(self.pedidos) >= MAX_PEDIDOS:
            del self.pedidos[next(iter(self.pedidos))]
        pedido = secrets.token_urlsafe(32)
        self.pedidos[pedido] = {"client_id": client.client_id, "params": params, "csrf": secrets.token_urlsafe(32),
                                "nome": client.client_name, "erros": 0, "expira": t + PEDIDO_S}
        return f"{self.url}/entrar?pedido={pedido}"

    def _pedido(self, pedido_id: str | None) -> dict[str, Any] | None:
        pedido = self.pedidos.get(pedido_id or "")
        return pedido if pedido and pedido["expira"] >= agora() else None

    async def entrar(self, request: Request) -> Response:
        if request.method == "GET":
            pedido_id = request.query_params.get("pedido")
            pedido = self._pedido(pedido_id)
            if pedido is None:
                return _pagina_aviso("Este pedido de login venceu ou não existe. Volte ao claude.ai e conecte de novo.",
                                     400)
            return _pagina_senha(pedido_id, pedido)
        form = await request.form()
        ip = ip_de(request.headers, (request.client.host,) if request.client else None)
        if self.erros.cheio(ip) or self.erros_globais.cheio("*"):
            return _pagina_aviso("Muitas tentativas erradas. Espere 15 minutos e tente de novo.", 429)
        pedido_id = str(form.get("pedido") or "")
        pedido = self._pedido(pedido_id)
        origem = request.headers.get("origin")
        # Origin "null" vem de navegador com política de referrer restrita; o token CSRF do pedido já protege
        if (pedido is None or not hmac.compare_digest(str(form.get("csrf") or ""), pedido["csrf"])
                or (origem and origem not in ("null", _origem(self.url)))):
            return _pagina_aviso("Este pedido de login venceu ou não existe. Volte ao claude.ai e conecte de novo.", 400)
        senha = str(form.get("senha") or "").strip()
        if not hmac.compare_digest(_h(senha), self.senha_sha256):
            self.erros.contar(ip)
            self.erros_globais.contar("*")
            pedido["erros"] += 1
            if pedido["erros"] >= TENTATIVAS:  # queima o pedido mesmo que o IP mude a cada tentativa
                del self.pedidos[pedido_id]
                return _pagina_aviso("Muitas senhas erradas neste pedido. Volte ao claude.ai e conecte de novo.", 401)
            restantes = min(TENTATIVAS - self.erros.usados(ip), TENTATIVAS - pedido["erros"])
            return _pagina_senha(pedido_id, pedido, f"Senha incorreta. Restam {restantes} "
                                 f"{'tentativa' if restantes == 1 else 'tentativas'}.", 401)
        del self.pedidos[pedido_id]
        params: AuthorizationParams = pedido["params"]
        codigo = secrets.token_urlsafe(32)
        self.armazem.codigos[_h(codigo)] = {
            "client_id": pedido["client_id"], "scopes": params.scopes or [], "desafio": params.code_challenge,
            "redirect_uri": str(params.redirect_uri), "explicito": params.redirect_uri_provided_explicitly,
            "resource": params.resource, "expira": agora() + CODIGO_S, "geracao": self.geracao}
        self.armazem.gravar()
        destino = construct_redirect_uri(str(params.redirect_uri), code=codigo, state=params.state)
        return RedirectResponse(destino, status_code=303, headers={"Cache-Control": "no-store"})

    # ---- código e tokens --------------------------------------------------------------------------------------

    def _vale(self, registro: dict[str, Any] | None) -> bool:
        return bool(registro) and registro["geracao"] == self.geracao and registro["expira"] >= agora()

    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      authorization_code: str) -> AuthorizationCode | None:
        registro = self.armazem.codigos.pop(_h(authorization_code), None)  # uso único, mesmo se o PKCE falhar
        if registro is None:
            return None
        self.armazem.gravar()
        if not self._vale(registro):
            return None
        return AuthorizationCode(code=authorization_code, scopes=registro["scopes"], expires_at=registro["expira"],
                                 client_id=registro["client_id"], code_challenge=registro["desafio"],
                                 redirect_uri=registro["redirect_uri"],
                                 redirect_uri_provided_explicitly=registro["explicito"],
                                 resource=registro["resource"], subject=self.cfg.oauth_identidade)

    def _emitir(self, client_id: str, scopes: list[str], resource: str | None) -> OAuthToken:
        acesso, renovacao, t = secrets.token_urlsafe(32), secrets.token_urlsafe(32), agora()
        base = {"client_id": client_id, "scopes": scopes, "resource": resource, "geracao": self.geracao}
        self.armazem.acessos[_h(acesso)] = {**base, "expira": t + ACESSO_S}
        self.armazem.renovacoes[_h(renovacao)] = {**base, "expira": t + RENOVACAO_S, "acesso": _h(acesso)}
        self.armazem.gravar()
        return OAuthToken(access_token=acesso, token_type="Bearer", expires_in=ACESSO_S, refresh_token=renovacao,
                          scope=" ".join(scopes) or None)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        return self._emitir(client.client_id, authorization_code.scopes, authorization_code.resource)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        registro = self.armazem.renovacoes.get(_h(refresh_token))
        if not self._vale(registro):
            return None
        return RefreshToken(token=refresh_token, client_id=registro["client_id"], scopes=registro["scopes"],
                            expires_at=int(registro["expira"]), resource=registro["resource"],
                            subject=self.cfg.oauth_identidade)

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken,
                                     scopes: list[str]) -> OAuthToken:
        registro = self.armazem.renovacoes.pop(_h(refresh_token.token), None)
        if registro is None:
            raise TokenError("invalid_grant", "refresh token does not exist")
        self.armazem.acessos.pop(registro["acesso"], None)  # gira: o par antigo morre
        return self._emitir(client.client_id, scopes, registro["resource"])

    def identidade(self, token: str) -> str | None:
        """Access token OAuth válido → nome do cliente em MCP_CLIENTES; senão None."""
        return self.cfg.oauth_identidade if self._vale(self.armazem.acessos.get(_h(token))) else None

    async def load_access_token(self, token: str) -> AccessToken | None:
        registro = self.armazem.acessos.get(_h(token))
        if not self._vale(registro):
            return None
        return AccessToken(token=token, client_id=registro["client_id"], scopes=registro["scopes"],
                           expires_at=int(registro["expira"]), resource=registro["resource"],
                           subject=self.cfg.oauth_identidade)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        self.armazem.acessos.pop(_h(token.token), None)
        self.armazem.renovacoes.pop(_h(token.token), None)
        self.armazem.gravar()

    # ---- rotas ------------------------------------------------------------------------------------------------

    @property
    def metadados_do_recurso(self) -> str:
        return f"{self.url}/.well-known/oauth-protected-resource/mcp"

    def rotas(self) -> list[Route]:
        cadastro = ClientRegistrationOptions(enabled=True)
        base = build_metadata(AnyHttpUrl(self.url), None, cadastro, RevocationOptions(enabled=False))
        # emissor = MCP_URL_PUBLICA exatamente (sem a barra que o AnyHttpUrl acrescenta); "none" = cliente público
        meta = OAuthMetadata.model_validate({
            **base.model_dump(mode="json", exclude_none=True), "issuer": self.url,
            "token_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"]})
        recurso = ProtectedResourceMetadata(resource=self.recurso, authorization_servers=[self.url],
                                            resource_name="Cubo Studio")
        so_leitura = ["GET", "OPTIONS"]
        token = TokenHandler(self, AutenticadorCliente(self))  # type: ignore[arg-type]
        return [
            Route("/.well-known/oauth-authorization-server", _cors(request_response(MetadataHandler(meta).handle),
                                                                   so_leitura), methods=so_leitura),
            # a da raiz fica para clientes que ignoram o resource_metadata do 401 e tentam o caminho padrão
            *[Route(caminho, _cors(request_response(ProtectedResourceMetadataHandler(recurso).handle), so_leitura),
                    methods=so_leitura)
              for caminho in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource")],
            Route("/authorize", PorIp(_limitado(request_response(AuthorizationHandler(self).handle)),  # type: ignore[arg-type]
                                      self.autorizacoes, ("GET", "POST")), methods=["GET", "POST"]),
            Route("/token", _cors(_limitado(request_response(token.handle)), ["POST", "OPTIONS"]),
                  methods=["POST", "OPTIONS"]),
            Route("/register", _cors(PorIp(_limitado(request_response(
                RegistrationHandler(self, options=cadastro).handle)), self.cadastros, ("POST",)),  # type: ignore[arg-type]
                ["POST", "OPTIONS"]), methods=["POST", "OPTIONS"]),
            Route("/entrar", _limitado(request_response(self.entrar)), methods=["GET", "POST"]),
        ]


def _cors(app: ASGIApp, metodos: list[str]) -> ASGIApp:
    return CORSMiddleware(app=app, allow_origins="*", allow_methods=metodos, allow_headers=[MCP_PROTOCOL_VERSION_HEADER])


def _limitado(app: ASGIApp) -> ASGIApp:
    return RequestBodyLimitMiddleware(app, DEFAULT_MAX_REQUEST_BODY_SIZE)


def _origem(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


# ---- página da senha (sem JS, sem nada de terceiros) ------------------------------------------------------------

_CABECALHOS = {"X-Frame-Options": "DENY", "Cache-Control": "no-store", "Referrer-Policy": "same-origin",
               "X-Content-Type-Options": "nosniff",
               # sem form-action: o Chrome aplicaria ao redirecionamento para o claude.ai
               "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; "
                                          "base-uri 'none'"}

_ESTILO = ("body{font-family:system-ui,sans-serif;background:#f4f4f5;color:#18181b;display:flex;min-height:100vh;"
           "margin:0;align-items:center;justify-content:center;padding:16px}main{background:#fff;border-radius:12px;"
           "padding:28px;max-width:360px;width:100%;box-shadow:0 1px 4px #0002}h1{font-size:1.2rem;margin:0 0 8px}"
           "p{margin:0 0 16px;line-height:1.4}input[type=password]{width:100%;box-sizing:border-box;padding:12px;"
           "font-size:1rem;border:1px solid #a1a1aa;border-radius:8px;margin-bottom:12px}button{width:100%;padding:12px;"
           "font-size:1rem;border:0;border-radius:8px;background:#18181b;color:#fff}.erro{color:#b91c1c}"
           "@media(prefers-color-scheme:dark){body{background:#18181b;color:#f4f4f5}main{background:#27272a}"
           "button{background:#f4f4f5;color:#18181b}.erro{color:#fca5a5}}")


def _html(corpo: str, status: int) -> HTMLResponse:
    pagina = ('<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
              '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Cubo Studio</title>'
              f"<style>{_ESTILO}</style></head><body><main>{corpo}</main></body></html>")
    return HTMLResponse(pagina, status_code=status, headers=_CABECALHOS)


def _pagina_senha(pedido_id: str, pedido: dict[str, Any], erro: str | None = None, status: int = 200) -> HTMLResponse:
    aviso = f'<p class="erro" role="alert">{html.escape(erro)}</p>' if erro else ""
    nome = html.escape(pedido.get("nome") or "cliente sem nome")
    return _html("<h1>Cubo Studio</h1><p>Digite a senha do estúdio para conectar o Claude.</p>"
                 f"<p>Pedido de: <strong>{nome}</strong></p>"
                 "<p><strong>Só digite a senha se você acabou de clicar em Conectar no claude.ai.</strong></p>"
                 + aviso + '<form method="post" action="/entrar">'
                 f'<input type="hidden" name="pedido" value="{html.escape(pedido_id)}">'
                 f'<input type="hidden" name="csrf" value="{html.escape(pedido["csrf"])}">'
                 '<input type="password" name="senha" aria-label="Senha" autocomplete="current-password" '
                 'autocapitalize="none" autocorrect="off" spellcheck="false" required autofocus>'
                 '<button type="submit">Entrar</button></form>', status)


def _pagina_aviso(texto: str, status: int) -> HTMLResponse:
    return _html(f"<h1>Cubo Studio</h1><p>{html.escape(texto)}</p>", status)
