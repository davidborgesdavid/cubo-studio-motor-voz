"""Cliente ativo: ?cliente= > cookie > primeiro cliente por nome; "todos" = Todos os clientes; cookie e volta."""
import pytest
from starlette.requests import Request
from starlette.responses import Response

from studio_api.painel.cliente_ativo import (COOKIE, ClienteAtivo, cor_de, escolher, gravar, ler, voltar_para)

CLIENTES = {"orna": "Orna", "ita": "Itália no Box", "zeta": "Zeta"}


def pedido(query: str = "", cookie: str | None = None, referer: str | None = None) -> Request:
    cab = [(b"host", b"testserver")]
    if cookie is not None:
        cab.append((b"cookie", f"{COOKIE}={cookie}".encode()))
    if referer is not None:
        cab.append((b"referer", referer.encode()))
    return Request({"type": "http", "method": "GET", "path": "/painel/voz", "headers": cab,
                    "query_string": query.encode()})


def test_nome_do_cookie():
    assert COOKIE == "studio_cliente"


def test_sem_nada_e_o_primeiro_por_nome():
    assert ler(pedido(), CLIENTES) == ClienteAtivo("ita", "Itália no Box", cor_de("ita"))


def test_cookie_vale():
    assert ler(pedido(cookie="zeta"), CLIENTES).id == "zeta"


def test_query_vence_o_cookie():
    assert ler(pedido("cliente=orna", cookie="zeta"), CLIENTES).id == "orna"


@pytest.mark.parametrize("valor", ["sumiu", "../orna", "", "ORNA"])
def test_valor_invalido_cai_no_proximo(valor):
    assert ler(pedido(f"cliente={valor}", cookie="zeta"), CLIENTES).id == "zeta"
    assert ler(pedido(cookie=valor), CLIENTES).id == "ita"


def test_todos_e_id_none():
    ativo = ler(pedido(cookie="todos"), CLIENTES)
    assert ativo.id is None and ativo.nome == "Todos os clientes" and ativo.cor == "var(--suave)"
    assert ler(pedido("cliente=todos", cookie="orna"), CLIENTES).id is None


def test_sem_clientes_e_todos():
    assert ler(pedido(cookie="orna"), {}).id is None


def test_escolher():
    assert escolher("orna", CLIENTES) == ClienteAtivo("orna", "Orna", cor_de("orna"))
    assert escolher("todos", CLIENTES).id is None
    assert escolher("sumiu", CLIENTES) is None and escolher(None, CLIENTES) is None


def test_cor_e_token_estavel():
    assert cor_de("orna") == cor_de("orna")
    assert cor_de("orna").startswith("var(--cli-") and cor_de("orna").endswith(")")
    assert {cor_de(f"c{i}") for i in range(200)} == {f"var(--cli-{n})" for n in range(8)}
    assert cor_de(None) == "var(--suave)"


def test_ativo_e_imutavel():
    with pytest.raises(AttributeError):
        ClienteAtivo("orna", "Orna", "x").id = "ita"  # type: ignore[misc]


def test_gravar_o_cookie():
    r = Response()
    gravar(r, "orna")
    c = r.headers["set-cookie"]
    assert c.startswith("studio_cliente=orna;")
    for parte in ("HttpOnly", "Path=/painel", "SameSite=lax", "Secure", "Max-Age=31536000"):
        assert parte in c, parte


def test_gravar_todos():
    r = Response()
    gravar(r, None)
    assert r.headers["set-cookie"].startswith("studio_cliente=todos;")


def test_volta_para_a_pagina_sem_o_cliente_da_query():
    ref = "http://testserver/painel/revisao?cliente=orna&tipo=previa"
    assert voltar_para(pedido(referer=ref), "ita") == "/painel/revisao?tipo=previa"
    assert voltar_para(pedido(referer="http://testserver/painel/vozes"), "ita") == "/painel/vozes"


def test_da_tela_de_um_cliente_vai_para_o_escolhido():
    assert voltar_para(pedido(referer="http://testserver/painel/c/orna?x=1"), "ita") == "/painel/c/ita"
    assert voltar_para(pedido(referer="http://testserver/painel/c/orna"), None) == "/painel/clientes"


@pytest.mark.parametrize("ref", [None, "", "https://malvado.example/painel/voz", "http://testserver/estado",
                                 "http://testserver/painel/../estado", "javascript:alert(1)",
                                 "http://[::1/painel", "http://testserver/painelx"])
def test_volta_ao_inicio_quando_a_origem_nao_vale(ref):
    assert voltar_para(pedido(referer=ref), "orna") == "/painel"
