"""Tarefa 6: ajustar troca gancho/CTA/roteiro/destaques/cenas e devolve a prévia nova."""
import json

JPG = b"\xff\xd8\xff\xe0" + b"q" * 50


def _job(central):
    return [c for c in central.corpos if c["capacidade"] == "videos-produzir"][-1]


def test_ajustar_chama_produzir_com_as_mudancas_e_devolve_a_previa(montar, central):
    central.folha = JPG
    _, s = montar()
    s.iniciar()
    mud = {"gancho": "Você perde clientes assim", "destaques": ["30%"], "cenas": [{"de": 0, "ate": 3}]}
    r = s.chamar("ajustar", {"cliente": "acme", "projeto": "reel-1", "mudancas": mud})
    corpo = json.loads(r["content"][0]["text"])
    assert _job(central)["parametros"] == {"cliente": "acme", "projeto": "reel-1", "decisoes": mud}
    assert _job(central)["estimativa_s"] == 600
    assert corpo["estado"] == "previa" and corpo["para_o_usuario"].startswith("Prévia pronta:")
    assert any(c["type"] == "image" for c in r["content"])


def test_ajustar_valida_as_chaves_e_os_valores(montar, central):
    _, s = montar()
    s.iniciar()
    for mud in ({}, {"cor": "azul"}, {"gancho": ""}, {"gancho": "  "}, {"destaques": "30%"}, {"cta": ["x"]},
                {"narracao_job": "j_1"}):
        r = s.chamar("ajustar", {"cliente": "acme", "projeto": "reel-1", "mudancas": mud})
        assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"], mud
    r = s.chamar("ajustar", {"cliente": "ldelinda", "projeto": "x", "mudancas": {"cta": "Compre"}})
    assert r["isError"] and "NAO_ENCONTRADO" in r["content"][0]["text"]
    assert not any(c["capacidade"] == "videos-produzir" for c in central.corpos)


def test_ajustar_trocar_pecas_da_receita_so_neste_video(montar, central):
    """trocar: opções da receita só neste vídeo (o motor mescla e valida); null tira todas."""
    central.folha = JPG
    _, s = montar()
    s.iniciar()
    for mud in ({"trocar": {"legenda_ajuste": -40}}, {"trocar": None}):
        s.chamar("ajustar", {"cliente": "acme", "projeto": "reel-1", "mudancas": mud})
        assert _job(central)["parametros"]["decisoes"] == mud
    for mud in ({"trocar": {}}, {"trocar": "legenda"}, {"trocar": {"motor": "palco"}}):
        r = s.chamar("ajustar", {"cliente": "acme", "projeto": "reel-1", "mudancas": mud})
        assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"], mud


def _erro(s, mud):
    r = s.chamar("ajustar", {"cliente": "acme", "projeto": "reel-1", "mudancas": mud})
    assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"], mud
    return r["content"][0]["text"]


def test_ajustar_blocos_repassa_ajuste_lista_e_null(montar, central):
    """blocos: o MCP confere só a forma e repassa ao motor (que confere catálogo, esquema, fala e zona)."""
    central.folha = JPG
    _, s = montar()
    s.iniciar()
    ajuste = {"adicionar": [{"id": "preco-1", "bloco": "preco-de-por", "fala": "desconto", "atraso": -0.3, "dura": 3,
                             "parametros": {"de": "R$ 197", "por": "R$ 97"}},
                            {"bloco": "preco-de-por", "em": 12.5, "dura": "frase", "zona": "topo"}],
              "mudar": {"preco-1": {"dura": 4, "parametros": {"rotulo": None}}},
              "remover": ["preco-2"]}
    lista = [{"bloco": "preco-de-por", "fala": "black", "vez": 2, "ate_fala": "hoje", "parametros": {"de": "1", "por": "2"}}]
    for mud in ({"blocos": ajuste}, {"blocos": lista}, {"blocos": None}, {"blocos": {"remover": ["preco-1"]}},
                {"gancho": "Novo", "blocos": {"mudar": {"preco-1": {"em": 3}}}}):
        r = s.chamar("ajustar", {"cliente": "acme", "projeto": "reel-1", "mudancas": mud})
        assert not r.get("isError"), r
        assert _job(central)["parametros"]["decisoes"] == mud


def test_ajustar_blocos_recusa_forma_errada(montar, central):
    _, s = montar()
    s.iniciar()
    for mud in ({"blocos": {}}, {"blocos": []}, {"blocos": "preco-de-por"}, {"blocos": {"trocar": []}},
                {"blocos": {"adicionar": []}}, {"blocos": {"adicionar": {"bloco": "x"}}}, {"blocos": {"adicionar": ["x"]}},
                {"blocos": {"remover": "preco-1"}}, {"blocos": {"remover": [1]}}, {"blocos": {"mudar": []}},
                {"blocos": {"mudar": {"preco-1": 4}}}, {"blocos": [{"bloco": "x"}] * 13},
                {"blocos": [{"bloco": "x", "parametros": "de"}]}, {"blocos": [{"bloco": "x", "fala": "a" * 300}]},
                {"blocos": [{"bloco": "x", "parametros": {"de": {"a": 1}}}]},
                {"blocos": [{"bloco": "x", "parametros": {"de": ["R$ 1"]}}]}):
        _erro(s, mud)
    assert not any(c["capacidade"] == "videos-produzir" for c in central.corpos)


def test_ajustar_blocos_recusa_html_livre_em_qualquer_lugar(montar, central):
    _, s = montar()
    s.iniciar()
    for mud in ({"blocos": [{"bloco": "x", "html": "<div>oi</div>"}]},
                {"blocos": {"adicionar": [{"bloco": "x", "parametros": {"css": "color:red"}}]}},
                {"blocos": {"mudar": {"p-1": {"JS": "alert(1)"}}}},
                {"blocos": {"mudar": {"p-1": {"parametros": {"Script": "x"}}}}},
                {"blocos": [{"bloco": "x", "codigo": "x"}]},
                {"trocar": {"blocos": [{"bloco": "x", "quando": "inteiro", "html": "<b>"}]}}):
        assert "HTML livre" in _erro(s, mud), mud
    assert not any(c["capacidade"] == "videos-produzir" for c in central.corpos)


def test_ajustar_trocar_blocos_da_receita_so_neste_video(montar, central):
    """os fixos da receita saem/trocam por vídeo com trocar {"blocos": [...]} (lista vazia = sem fixos)."""
    central.folha = JPG
    _, s = montar()
    s.iniciar()
    for mud in ({"trocar": {"blocos": []}},
                {"trocar": {"blocos": [{"bloco": "preco-de-por", "quando": "fim", "dura": 3}]}}):
        s.chamar("ajustar", {"cliente": "acme", "projeto": "reel-1", "mudancas": mud})
        assert _job(central)["parametros"]["decisoes"] == mud
    _erro(s, {"trocar": {"blocos": "aviso-legal"}})


def test_produzir_aceita_decisao_blocos(montar, central):
    central.folha = JPG
    _, s = montar()
    s.iniciar()
    d = {"blocos": [{"bloco": "preco-de-por", "em": 2, "parametros": {"de": "R$ 2", "por": "R$ 1"}}]}
    s.chamar("produzir", {"cliente": "acme", "projeto": "reel-1", "decisoes": d})
    assert _job(central)["parametros"]["decisoes"] == d
    r = s.chamar("produzir", {"cliente": "acme", "projeto": "reel-1", "decisoes": {"blocos": [{"bloco": "x", "html": "<p>"}]}})
    assert r["isError"] and "HTML livre" in r["content"][0]["text"]


def test_ajustar_ensina_os_blocos_na_descricao(montar):
    _, s = montar()
    s.iniciar()
    desc = {f["name"]: f["description"] for f in s.corpo(s.pedir("tools/list", {}))["result"]["tools"]}["ajustar"]
    for termo in ('"blocos"', "adicionar", "mudar", "remover", "preco-de-por", "fala", "vez", "atraso", '"em"',
                  '"frase"', "ate_fala", "zona", "HTML"):
        assert termo in desc, termo


LINHAS = ["preco-1 · preco-de-por · 3,2–6,2 s · topo · de \"R$ 197\", por \"R$ 97\"",
          "whats-1 · whatsapp · 8,0–11,0 s · canto-inf-esq · numero \"11 99999-0000\" (do cadastro: whatsapp)"]


def test_previa_e_reprovado_repassam_as_linhas_dos_blocos(montar, central):
    """o motor devolve produzir.blocos = {arquivo, linhas}: a IA mostra ao usuário (zona escolhida, cadastro)."""
    central.folha = JPG
    _, s = montar()
    s.iniciar()
    blocos = {"arquivo": "qc/blocos.txt", "linhas": LINHAS}
    for estado in ("previa", "reprovado"):
        central.produzir = {**central.produzir, "estado": estado, "blocos": blocos}
        r = s.chamar("ajustar", {"cliente": "acme", "projeto": "reel-1", "mudancas": {"cta": "Compre"}})
        corpo = json.loads(r["content"][0]["text"])
        assert corpo["estado"] == estado and corpo["blocos"]["linhas"] == LINHAS, estado
    central.produzir = {k: v for k, v in central.produzir.items() if k != "blocos"} | {"estado": "previa"}
    r = s.chamar("ajustar", {"cliente": "acme", "projeto": "reel-1", "mudancas": {"cta": "Compre"}})
    assert "blocos" not in json.loads(r["content"][0]["text"])
    desc = {f["name"]: f["description"] for f in s.corpo(s.pedir("tools/list", {}))["result"]["tools"]}
    for nome in ("ajustar", "produzir"):
        assert "blocos.linhas" in desc[nome] and "cadastro" in desc[nome], nome
