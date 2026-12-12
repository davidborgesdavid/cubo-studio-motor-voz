"""criar_cliente (10/12): o David cria cliente novo pelo Claude web. Só token com clientes ["*"]; o motor cria
clientes/<slug>/ com a marca provisória e a lista de meus_clientes já traz o novo (cache das marcas invalidado)."""
import json

import pytest

from conftest import TOKEN_JOAO

NOVO = {"cliente": "otica-sol", "nome": "Ótica Sol", "pasta": "clientes/otica-sol",
        "pendente": ["cores: troque as cores neutras", "fontes: família de título", "logo: o arquivo oficial"]}


def _json(r):
    return json.loads(r["content"][0]["text"])


@pytest.fixture
def todos(cfg, central):
    cfg.clientes["hermes-david"].clientes = ["*"]
    central.leves["videos-cliente-novo"] = {"cliente": "otica-sol", **NOVO}
    return cfg


def _criados(central):
    return [j for j in central.jobs.values() if j["capacidade"] == "videos-cliente-novo"]


def test_cria_e_diz_o_que_falta(montar, todos, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("criar_cliente", {"cliente": "otica-sol", "nome": "  Ótica Sol "})
    assert not r.get("isError"), r
    corpo = _json(r)
    assert [j["parametros"] for j in _criados(central)] == [{"cliente": "otica-sol", "nome": "Ótica Sol"}]
    assert corpo["cliente"] == "otica-sol" and corpo["nome"] == "Ótica Sol"
    assert corpo["para_o_usuario"] == ("Cliente Ótica Sol criado. Falta a marca (logo, cores, fontes) e a aprovação — "
                                       "vamos fazer o cadastro agora.")
    assert corpo["pendente"] == NOVO["pendente"]
    assert "enviar_arquivo" in corpo["proximo"] and "marca" in corpo["proximo"]
    assert 'cliente_ficha(cliente="otica-sol")' in corpo["proximo"] and "aprovar_cliente" in corpo["proximo"]


def test_meus_clientes_traz_o_novo_logo_depois(montar, todos, central):
    _, s = montar()
    s.iniciar()
    antes = [c["cliente"] for c in _json(s.chamar("meus_clientes"))["clientes"]]
    assert "otica-sol" not in antes  # catálogo em cache (10 min)
    central.leves["videos-clientes"]["clientes"].append(
        {"cliente": "otica-sol", "nome": "Ótica Sol", "receitas": ["palco"], "receita_padrao": "palco", "projetos": 0})
    s.chamar("criar_cliente", {"cliente": "otica-sol", "nome": "Ótica Sol"})
    depois = [c["cliente"] for c in _json(s.chamar("meus_clientes"))["clientes"]]
    assert "otica-sol" in depois


def test_so_token_com_todos_os_clientes(montar, central):
    central.leves["videos-cliente-novo"] = NOVO
    _, s = montar()  # hermes-david com clientes ["acme"]
    s.iniciar()
    r = s.chamar("criar_cliente", {"cliente": "otica-sol", "nome": "Ótica Sol"})
    t = r["content"][0]["text"]
    assert r["isError"] and "PROIBIDO" in t and "seu acesso é só a marcas definidas" in t
    assert _criados(central) == []


def test_token_sem_escopo_videos(montar, todos, central):
    _, s = montar(TOKEN_JOAO)
    s.iniciar()
    r = s.chamar("criar_cliente", {"cliente": "otica-sol", "nome": "Ótica Sol"})
    assert r["isError"] and "PROIBIDO" in r["content"][0]["text"]
    assert _criados(central) == []


def test_cliente_que_ja_existe(montar, todos, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("criar_cliente", {"cliente": "acme", "nome": "Acme de novo"})
    t = r["content"][0]["text"]
    assert r["isError"] and "ENTRADA_INVALIDA" in t and "já existe" in t
    assert _criados(central) == []


def test_ja_existe_no_motor_sobe_como_entrada_invalida(montar, todos, central):
    central.erro_job = {"codigo": "ENTRADA_INVALIDA", "mensagem": "clientes/otica-sol já existe — escolha outro slug"}
    _, s = montar()
    s.iniciar()
    r = s.chamar("criar_cliente", {"cliente": "otica-sol", "nome": "Ótica Sol"})
    t = r["content"][0]["text"]
    assert r["isError"] and "ENTRADA_INVALIDA" in t and "já existe" in t


@pytest.mark.parametrize("args", [{"cliente": "Ótica Sol", "nome": "Ótica Sol"}, {"cliente": "_modelo", "nome": "M"},
                                  {"cliente": "otica-sol", "nome": ""}, {"cliente": "otica-sol", "nome": "   "},
                                  {"cliente": "otica-sol", "nome": "x" * 81},
                                  {"cliente": "otica-sol", "nome": "Ótica\nSol"}])
def test_entrada_invalida(montar, todos, central, args):
    _, s = montar()
    s.iniciar()
    r = s.chamar("criar_cliente", args)
    assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"]
    assert _criados(central) == []


def test_anotacoes(montar):
    _, s = montar()
    s.iniciar()
    t = {t["name"]: t for t in s.corpo(s.pedir("tools/list"))["result"]["tools"]}["criar_cliente"]
    a = t["annotations"]
    assert a["readOnlyHint"] is False and a["destructiveHint"] is False and a["idempotentHint"] is False
    assert t["inputSchema"]["properties"]["nome"]["description"]
