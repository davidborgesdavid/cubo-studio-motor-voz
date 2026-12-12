"""Tarefa 9: pronuncia sobre a capacidade do motor de voz; falar mostra o texto_falado."""
import json

from conftest import TOKEN_JOAO


def _json(r):
    return json.loads(next(c["text"] for c in r["content"] if c["type"] == "text"))


def test_pronuncia_listar_adicionar_testar(montar, central):
    _, s = montar()
    s.iniciar()
    # o pronuncia.json do motor-voz: cliente = a marca; dicionario = os termos e as proibidas dela
    central.leves["pronuncia"] = {"acao": "listar", "cliente": "acme", "global": {"SP": "São Paulo"},
                                  "dicionario": {"termos": {"Prospecta": "Prospéqta"}, "proibidas": []}}
    r = _json(s.chamar("pronuncia", {"cliente": "acme", "acao": "listar"}))
    assert r["global"] == {"SP": "São Paulo"} and r["dicionario"]["termos"] == {"Prospecta": "Prospéqta"}
    assert r["cliente"] == "acme"
    s.chamar("pronuncia", {"cliente": "acme", "acao": "adicionar", "termo": " Prospecta ", "falar_como": "Prospéqta"})
    assert central.corpos[-1]["parametros"] == {"acao": "adicionar", "cliente": "acme", "termo": "Prospecta",
                                                "falar_como": "Prospéqta"}
    central.leves["pronuncia"] = {"texto_falado": "mil e quinhentos reais"}
    r = _json(s.chamar("pronuncia", {"cliente": "acme", "acao": "testar", "texto": "R$ 1.500"}))
    assert r["texto_falado"] == "mil e quinhentos reais"


def test_pronuncia_recusas(montar, central):
    _, s = montar()
    s.iniciar()
    for args, codigo in (({"cliente": "acme", "acao": "apagar"}, "ENTRADA_INVALIDA"),
                         ({"cliente": "acme", "acao": "adicionar", "termo": "x"}, "ENTRADA_INVALIDA"),
                         ({"cliente": "acme", "acao": "testar"}, "ENTRADA_INVALIDA"),
                         ({"cliente": "acme", "acao": "remover", "termo": "x" * 61}, "ENTRADA_INVALIDA"),
                         ({"cliente": "ldelinda", "acao": "listar"}, "NAO_ENCONTRADO")):
        r = s.chamar("pronuncia", args)
        assert r["isError"] and codigo in r["content"][0]["text"], args
    assert not any(c["capacidade"] == "pronuncia" for c in central.corpos)


def test_falar_mostra_o_texto_falado(montar, central):
    central.fala_extra = {"texto_falado": "São Paulo tem mil e quinhentos lides"}
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("falar", {"texto": "SP tem 1.500 leads", "voz": "David"}))
    assert r["texto_falado"] == "São Paulo tem mil e quinhentos lides"


def test_falar_com_marca_usa_o_dicionario_dela(montar, central):
    """O motor recebe o dono das vozes em `cliente` e a marca em `pronuncia_cliente` (o dicionário é o da marca)."""
    central.fala_extra = {"texto_falado": "Bem-vindo à Ácme, com mil lides",
                          "substituicoes": [{"termo": "Acme", "falado": "Ácme"}, {"termo": "1.000", "falado": "mil"},
                                            {"termo": "leads", "falado": "lides"}]}
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("falar", {"texto": "Bem-vindo à Acme, com 1.000 leads", "voz": "David", "cliente": "acme"}))
    assert central.corpos[-1]["parametros"]["cliente"] == "cubo"
    assert central.corpos[-1]["parametros"]["pronuncia_cliente"] == "acme"
    assert r["substituicoes"] == "Acme → Ácme; 1.000 → mil; leads → lides"
    assert "substituicoes" not in (r.get("detalhes") or {})


def test_falar_substituicoes_curtas(montar, central):
    central.fala_extra = {"texto_falado": "x", "substituicoes": [{"termo": f"t{i}", "falado": f"f{i}"}
                                                                 for i in range(15)]}
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("falar", {"texto": "x", "voz": "David"}))
    assert r["substituicoes"].endswith("(+7)") and r["substituicoes"].count("→") == 8


def test_falar_sem_cliente_usa_a_marca_unica_do_usuario(montar, central):
    """A marca é quem conta na cota: o hermes-david só tem a acme, então a fala sem cliente é da acme; quem não tem
    marca (ou tem mais de uma) fala sem."""
    _, s = montar()
    s.iniciar()
    s.chamar("falar", {"texto": "x", "voz": "David"})
    assert central.corpos[-1]["parametros"]["pronuncia_cliente"] == "acme"
    _, joao = montar(TOKEN_JOAO)
    joao.iniciar()
    joao.chamar("falar", {"texto": "x", "voz": "David"})
    assert "pronuncia_cliente" not in central.corpos[-1]["parametros"]


def test_falar_com_marca_alheia_e_recusado(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("falar", {"texto": "Oi", "voz": "David", "cliente": "ldelinda"})
    assert r["isError"] and "NAO_ENCONTRADO" in r["content"][0]["text"]
    assert not any(c["capacidade"] == "falar" for c in central.corpos)
