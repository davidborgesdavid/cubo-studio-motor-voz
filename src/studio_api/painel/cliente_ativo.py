"""Cliente ativo do painel: o cliente escolhido no seletor fica num cookie (studio_cliente), não na URL.

Ordem de leitura: ?cliente= (links diretos), o cookie, o primeiro cliente por nome. Valor que não é cliente cai no
próximo da ordem; "todos" = Todos os clientes (id None). O cookie guarda só o id. Cor do cliente: um dos tokens
--cli-0 a --cli-7 (painel/estatico/casca.css), escolhido pelo hash do id, sempre o mesmo para o mesmo cliente."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit

from fastapi import Request, Response

COOKIE = "studio_cliente"
TODOS = "todos"
NOME_TODOS = "Todos os clientes"
COR_TODOS = "var(--suave)"
CORES = 8
VIDA_COOKIE_S = 365 * 24 * 3600


@dataclass(frozen=True)
class ClienteAtivo:
    id: str | None  # None = Todos os clientes
    nome: str
    cor: str


def cor_de(cliente_id: str | None) -> str:
    if cliente_id is None:
        return COR_TODOS
    n = int(hashlib.sha256(cliente_id.encode()).hexdigest()[:8], 16) % CORES
    return f"var(--cli-{n})"


def escolher(valor: str | None, clientes: dict[str, str]) -> ClienteAtivo | None:
    """O ClienteAtivo de um valor (seletor, query ou cookie); None se o valor não é cliente nem "todos"."""
    if valor == TODOS:
        return ClienteAtivo(None, NOME_TODOS, COR_TODOS)
    if valor and valor in clientes:
        return ClienteAtivo(valor, clientes[valor], cor_de(valor))
    return None


def _padrao(clientes: dict[str, str]) -> ClienteAtivo:
    if not clientes:
        return ClienteAtivo(None, NOME_TODOS, COR_TODOS)
    primeiro = min(clientes, key=lambda c: (clientes[c].casefold(), c))
    return ClienteAtivo(primeiro, clientes[primeiro], cor_de(primeiro))


def ler(request: Request, clientes: dict[str, str]) -> ClienteAtivo:
    """clientes: {id: nome} (as pastas com cliente.json)."""
    for valor in (request.query_params.get("cliente"), request.cookies.get(COOKIE)):
        achado = escolher(valor, clientes)
        if achado is not None:
            return achado
    return _padrao(clientes)


def gravar(resposta: Response, cliente_id: str | None) -> None:
    """Secure como o cookie do editor: o painel roda atrás de HTTPS (em http local o navegador não o guarda)."""
    resposta.set_cookie(COOKIE, cliente_id or TODOS, max_age=VIDA_COOKIE_S, path="/painel", httponly=True,
                        secure=True, samesite="lax")


def _no_painel(caminho: str) -> bool:
    return ("\\" not in caminho and ".." not in caminho.split("/")
            and (caminho == "/painel" or caminho.startswith("/painel/")))


def _referer(request: Request) -> SplitResult | None:
    """O Referer, se é uma página do painel no mesmo host; senão None."""
    try:
        ref = urlsplit(request.headers.get("referer") or "")
    except ValueError:
        return None
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip().lower()
    if ref.scheme not in ("http", "https") or not ref.netloc or ref.netloc.lower() != host or not _no_painel(ref.path):
        return None
    return ref


def origem(request: Request) -> str | None:
    """A página do painel de onde o pedido veio (caminho e query, mesmo host), ou None."""
    ref = _referer(request)
    return None if ref is None else ref.path + (f"?{ref.query}" if ref.query else "")


def caminho_do_painel(valor: str | None) -> str | None:
    """Um endereço relativo dentro de /painel (campo oculto "voltar"), ou None se não vale: nada de esquema, host,
    "..", barra invertida ou caractere de controle."""
    if not valor or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in valor):
        return None
    try:
        u = urlsplit(valor)
    except ValueError:
        return None
    if u.scheme or u.netloc or not _no_painel(u.path):
        return None
    return u.path + (f"?{u.query}" if u.query else "")


def voltar_para(request: Request, cliente_id: str | None) -> str:
    """Para onde o seletor volta depois de gravar o cookie: a página de onde veio (mesmo host, dentro de /painel),
    sem o ?cliente= (senão a query venceria o cookie recém-gravado). Da tela de um cliente (/painel/c/<x>) vai para
    a tela do escolhido (ou a lista, em Todos). Qualquer outra origem: /painel."""
    ref = _referer(request)
    if ref is None:
        return "/painel"
    if ref.path.startswith("/painel/c/"):
        return f"/painel/c/{cliente_id}" if cliente_id else "/painel/clientes"
    resto = urlencode([(k, v) for k, v in parse_qsl(ref.query, keep_blank_values=True) if k != "cliente"])
    return ref.path + (f"?{resto}" if resto else "")
