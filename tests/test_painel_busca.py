"""Busca universal (/painel/busca?q=): telas, clientes e vozes; fontes registradas (histórico, nos planos B/C)."""
import json

import pytest

from test_painel import OK, painel  # noqa: F401
from studio_api.painel import casca
from studio_api.painel.cliente_ativo import ClienteAtivo


def itens(painel, q="", **kw):  # noqa: F811
    r = painel.get("/painel/busca", params={"q": q}, auth=OK, **kw)
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
    return r.json()["itens"]


def test_vazia_lista_as_telas(painel):  # noqa: F811
    lista = itens(painel)
    assert {i["grupo"] for i in lista} == {"Ir para"}
    titulos = [i["titulo"] for i in lista]
    assert titulos[:2] == ["Criar voz", "Histórico"] and "Fila e motores" in titulos and "Clientes" in titulos
    assert all({"grupo", "titulo", "sub", "url"} <= set(i) for i in lista)
    assert {"titulo": "Marca e receitas", "url": "/painel/c/orna"}.items() <= next(
        i for i in lista if i["titulo"] == "Marca e receitas").items()


def test_sem_acento_e_sem_caixa(painel):  # noqa: F811
    assert [i["titulo"] for i in itens(painel, "LABORATORIO")] == ["Laboratório de vozes"]
    assert [i["url"] for i in itens(painel, "fila")] == ["/painel/motores"]


def test_acha_cliente_para_trocar(painel):  # noqa: F811
    lista = itens(painel, "orn")
    assert lista == [{"grupo": "Clientes", "titulo": "Trocar para Orna", "sub": "cliente ativo",
                      "url": "/painel/c/orna", "cliente": "orna"}]
    todos = [i for i in itens(painel, "todos") if i["grupo"] == "Clientes"]
    assert todos == [{"grupo": "Clientes", "titulo": "Trocar para Todos os clientes", "sub": "",
                      "url": "/painel/clientes", "cliente": "todos"}]


def test_acha_voz_do_catalogo_para_tocar(painel):  # noqa: F811
    voz = [i for i in itens(painel, "doce") if i["grupo"] == "Vozes"]
    assert voz == [{"grupo": "Vozes", "titulo": "Doce", "sub": "voz", "url": "/painel/vozes",
                    "tocar": "/painel/voz/compartilhadas/doce.wav"}]


def test_voz_fora_do_catalogo_nunca_aparece(painel):  # noqa: F811
    assert not [i for i in itens(painel, "david") if i["grupo"] == "Vozes"]


def test_no_maximo_14(painel, root):  # noqa: F811
    for n in range(20):
        v = root / "vozes-omni" / "compartilhadas" / f"voz-{n:02d}"
        v.mkdir(parents=True)
        (v / "voz.json").write_text(json.dumps({"nome": f"Voz {n:02d}", "descricao": "Voz desenhada (x)"}))
        (v / "referencia.wav").write_bytes(b"RIFF")
    lista = itens(painel, "voz")
    assert len(lista) <= 14 and len([i for i in lista if i["grupo"] == "Vozes"]) == 5


def test_pede_senha(painel):  # noqa: F811
    assert painel.get("/painel/busca?q=x").status_code == 401


def test_fonte_registrada_entra_uma_vez(painel, monkeypatch):  # noqa: F811
    monkeypatch.setattr(casca, "_FONTES", [])

    def fonte_historico(q, cliente):
        return [{"grupo": "Histórico", "titulo": f"fala {q}", "sub": cliente.nome, "url": "/painel/historico"}]

    casca.registrar_busca(fonte_historico)
    casca.registrar_busca(fonte_historico)          # o painel é montado de novo: troca, não duplica
    hist = [i for i in itens(painel, "abc") if i["grupo"] == "Histórico"]
    assert hist == [{"grupo": "Histórico", "titulo": "fala abc", "sub": "Orna", "url": "/painel/historico"}]


def test_fonte_que_quebra_ou_devolve_lixo_nao_derruba(painel, monkeypatch):  # noqa: F811
    monkeypatch.setattr(casca, "_FONTES", [])

    def quebra(q, cliente):
        raise RuntimeError("caiu")

    def lixo(q, cliente):
        return [{"grupo": "X", "titulo": 1, "url": "/painel"}, {"grupo": "X", "titulo": "fora", "url": "https://x"},
                "nada", {"grupo": "X", "titulo": "ok", "url": "/painel/historico"}]

    casca.registrar_busca(quebra)
    casca.registrar_busca(lixo)
    assert [i for i in itens(painel, "abc") if i["grupo"] == "X"] == [
        {"grupo": "X", "titulo": "ok", "url": "/painel/historico", "sub": ""}]


def test_marca_e_receitas_so_com_cliente():
    todos = ClienteAtivo(None, "Todos os clientes", "var(--suave)")
    assert "Marca e receitas" not in [i["titulo"] for i in casca.buscar("", todos, {}, [])]


def test_normalizar():
    assert casca.normalizar("Laboratório ÁÉ") == "laboratorio ae"
