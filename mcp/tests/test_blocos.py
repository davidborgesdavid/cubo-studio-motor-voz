"""Blocos HTML aprovados (fase 2c): ferramenta blocos — catalogo (leve) e amostra (pesada) no motor de vídeos."""
import json

JPG = b"\xff\xd8\xff\xe0" + b"q" * 50
PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 50
PRECO = {"nome": "preco-de-por", "descricao": "Preço riscado (de) e preço novo (por)", "nivel": "sobreposto",
         "zonas": ["meio-baixo", "topo"], "duracao": 4, "minimo": 1.2, "versao": "1.0.0", "licenca": "Cubo",
         "parametros": {"de": {"tipo": "texto", "max": 14, "obrigatorio": True, "padrao": None, "cadastro": None,
                               "descricao": "preço antigo"}}}


def _sessao(montar):
    _, s = montar()
    s.iniciar()
    return s


def _texto(r):
    return r["content"][0]["text"]


def _json(r):
    assert not r.get("isError"), r
    return json.loads(_texto(r))


def _jobs(central, cap):
    return [j for j in central.jobs.values() if j["capacidade"] == cap]


def _erro(s, args):
    r = s.chamar("blocos", {"cliente": "acme", **args})
    assert r["isError"] and "ENTRADA_INVALIDA" in _texto(r), args
    return _texto(r)


def test_catalogo_repassa_busca_e_devolve_os_blocos_com_a_imagem(montar, central):
    central.leves["videos-blocos-catalogo"] = {"blocos": [PRECO], "imagem": "aprovacao/blocos-catalogo-0123.jpg",
                                               "folha": "prancha-1.jpg", "devolver": ["aprovacao/x.jpg"], "ligados": True}
    central.imagens["videos-blocos-catalogo"] = JPG
    r = _sessao(montar).chamar("blocos", {"cliente": "acme", "acao": "catalogo", "busca": "preço", "nivel": "sobreposto"})
    corpo = _json(r)
    assert _jobs(central, "videos-blocos-catalogo")[-1]["parametros"] == {"cliente": "acme", "busca": "preço",
                                                                         "nivel": "sobreposto"}
    assert corpo["blocos"] == [PRECO] and corpo["ligados"] is True
    assert "amostra" in corpo["para_o_usuario"]
    assert any(c["type"] == "image" and c["mimeType"] == "image/jpeg" for c in r["content"])


def test_catalogo_de_um_bloco_vem_em_png(montar, central):
    central.leves["videos-blocos-catalogo"] = {"blocos": [PRECO], "folha": "prancha-1.jpg", "ligados": True}
    central.imagens["videos-blocos-catalogo"] = PNG
    r = _sessao(montar).chamar("blocos", {"cliente": "acme", "acao": "catalogo"})
    assert _jobs(central, "videos-blocos-catalogo")[-1]["parametros"] == {"cliente": "acme"}
    assert any(c["type"] == "image" and c["mimeType"] == "image/png" for c in r["content"])


def test_catalogo_vazio_e_blocos_desligados(montar, central):
    central.leves["videos-blocos-catalogo"] = {"blocos": [], "devolver": [], "ligados": False}
    corpo = _json(_sessao(montar).chamar("blocos", {"cliente": "acme", "acao": "catalogo", "busca": "xyz"}))
    assert corpo["blocos"] == [] and corpo["ligados"] is False
    assert "desligados" in corpo["aviso"] and "nenhum bloco" in corpo["para_o_usuario"].lower()


def test_amostra_repassa_e_conta_a_pendencia_de_contraste(montar, central):
    central.leves["videos-blocos-amostra"] = {
        "bloco": "preco-de-por", "zona": "topo", "parametros": {"de": "R$ 197", "por": "R$ 97"}, "exemplo_usado": [],
        "esquema": PRECO, "pendencias": ["cor: contraste baixo da primaria (2,1:1) — use \"escura\""],
        "imagem": "aprovacao/blocos-amostra-0123.jpg", "folha": "prancha-1.jpg", "ligados": True}
    central.imagens["videos-blocos-amostra"] = JPG
    args = {"acao": "amostra", "bloco": "preco-de-por", "parametros": {"de": "R$ 197", "por": "R$ 97"}, "zona": "topo"}
    r = _sessao(montar).chamar("blocos", {"cliente": "acme", **args})
    corpo = _json(r)
    p = _jobs(central, "videos-blocos-amostra")[-1]["parametros"]
    assert p == {"cliente": "acme", "bloco": "preco-de-por", "parametros": {"de": "R$ 197", "por": "R$ 97"},
                 "zona": "topo"}
    assert corpo["pendencias"] and "contraste" in corpo["aviso"]
    assert any(c["type"] == "image" for c in r["content"])


def test_amostra_sem_parametros_usa_o_exemplo(montar, central):
    central.leves["videos-blocos-amostra"] = {"bloco": "preco-de-por", "zona": "meio-baixo", "exemplo_usado": ["de"],
                                              "pendencias": [], "ligados": True}
    corpo = _json(_sessao(montar).chamar("blocos", {"cliente": "acme", "acao": "amostra", "bloco": "preco-de-por"}))
    assert _jobs(central, "videos-blocos-amostra")[-1]["parametros"] == {"cliente": "acme", "bloco": "preco-de-por"}
    assert corpo["exemplo_usado"] == ["de"] and "exemplo" in corpo["para_o_usuario"]


def test_amostra_que_falhou_devolve_o_erro(montar, central):
    central.lento = True
    central.status_extra = {"status": "falhou", "erro": {"codigo": "ENTRADA_INVALIDA", "mensagem": "zona cheia"}}
    r = _sessao(montar).chamar("blocos", {"cliente": "acme", "acao": "amostra", "bloco": "preco-de-por"})
    assert r["isError"] and "zona cheia" in _texto(r)


def test_valida_a_forma_antes_do_motor(montar, central):
    s = _sessao(montar)
    for args in ({"acao": "listar"}, {"acao": "catalogo", "busca": "a" * 81}, {"acao": "catalogo", "busca": "a\nb"},
                 {"acao": "catalogo", "nivel": "tela-cheia"}, {"acao": "catalogo", "bloco": "preco-de-por"},
                 {"acao": "amostra"}, {"acao": "amostra", "bloco": "Preco"}, {"acao": "amostra", "bloco": "a" * 50},
                 {"acao": "amostra", "bloco": "preco-de-por", "zona": "meio"},
                 {"acao": "amostra", "bloco": "preco-de-por", "busca": "x"},
                 {"acao": "amostra", "bloco": "preco-de-por", "parametros": {"de": {"x": 1}}}):
        _erro(s, args)
    assert "HTML livre" in _erro(s, {"acao": "amostra", "bloco": "preco-de-por", "parametros": {"html": "<b>"}})
    assert not _jobs(central, "videos-blocos-amostra") and not _jobs(central, "videos-blocos-catalogo")


def test_so_clientes_do_token(montar, central):
    r = _sessao(montar).chamar("blocos", {"cliente": "ldelinda", "acao": "catalogo"})
    assert r["isError"] and "NAO_ENCONTRADO" in _texto(r)


def test_descricoes_ensinam_o_fluxo(montar):
    s = _sessao(montar)
    desc = {f["name"]: f for f in s.corpo(s.pedir("tools/list", {}))["result"]["tools"]}
    b = desc["blocos"]["description"]
    for termo in ("catalogo", "amostra", "contraste", '"escura"', "ligados", "ajustar", "receitas"):
        assert termo in b, termo
    for nome in ("ajustar", "receitas"):
        assert "blocos(" in desc[nome]["description"], nome


AMOSTRA = {"bloco": "preco-de-por", "zona": "topo", "parametros": {"de": "R$ 197", "por": "R$ 97"},
           "exemplo_usado": ["de"], "esquema": PRECO, "pendencias": ["cor: contraste baixo — use \"escura\""],
           "imagem": "aprovacao/blocos-amostra-0123.jpg", "folha": "prancha-1.jpg", "ligados": False}


def test_amostra_demorada_volta_completa_pelo_resultado_video(montar, central):
    central.leves["videos-blocos-amostra"] = AMOSTRA
    central.imagens["videos-blocos-amostra"] = JPG
    central.lento = True
    s = _sessao(montar)
    corpo = _json(s.chamar("blocos", {"cliente": "acme", "acao": "amostra", "bloco": "preco-de-por"}))
    assert corpo["status"] == "rodando" and "resultado_video" in corpo["aviso"]
    central.lento = False
    r = s.chamar("resultado_video", {"job_id": corpo["job_id"]})
    final = _json(r)
    for k in ("pendencias", "exemplo_usado", "esquema", "zona", "parametros"):
        assert final[k] == AMOSTRA[k], k
    assert final["ligados"] is False and "desligados" in final["aviso"] and "contraste" in final["aviso"]
    assert final["imagem"]["nome"] == "prancha-1.jpg" and final["imagem"]["url"].startswith("http")
    assert any(c["type"] == "image" for c in r["content"])


def test_amostra_imagem_grande_demais_vai_por_link_com_aviso(montar, central):
    central.leves["videos-blocos-amostra"] = {**AMOSTRA, "pendencias": [], "ligados": True}
    central.imagens["videos-blocos-amostra"] = b"\xff\xd8" + b"g" * (700 * 1024)
    r = _sessao(montar).chamar("blocos", {"cliente": "acme", "acao": "amostra", "bloco": "preco-de-por"})
    corpo = _json(r)
    assert not any(c["type"] == "image" for c in r["content"])
    assert corpo["imagem"]["url"] and "link" in corpo["aviso"]


def test_amostra_cancelada_e_erro_claro(montar, central):
    central.lento = True
    central.status_extra = {"status": "cancelado"}
    r = _sessao(montar).chamar("blocos", {"cliente": "acme", "acao": "amostra", "bloco": "preco-de-por"})
    assert r["isError"] and "cancelado" in _texto(r)


def test_catalogo_sem_resultado_e_erro_claro(montar, central):
    # sem leves: o falso devolve resultado.json sem "blocos"; e sem resultado.json nenhum
    r = _sessao(montar).chamar("blocos", {"cliente": "acme", "acao": "catalogo"})
    assert r["isError"] and "SAIDA_INVALIDA" in _texto(r) and "nenhum bloco" not in _texto(r).lower()


def test_metadados_blocos_altera(montar):
    s = _sessao(montar)
    f = {t["name"]: t for t in s.corpo(s.pedir("tools/list", {}))["result"]["tools"]}["blocos"]
    assert f["annotations"]["readOnlyHint"] is False


def test_limites_de_forma(montar, central):
    s = _sessao(montar)
    _erro(s, {"acao": "amostra", "bloco": "preco-de-por", "parametros": {"p" * 41: "x"}})
    _erro(s, {"acao": "amostra", "bloco": "preco-de-por", "parametros": {f"p{i}": "x" * 200 for i in range(30)}})
    profundo: dict = {"a": 1}
    for _ in range(40):
        profundo = {"x": profundo}
    _erro(s, {"acao": "amostra", "bloco": "preco-de-por", "parametros": {"de": profundo}})
    r = s.chamar("receitas", {"cliente": "acme", "acao": "ajustar", "nome": "m",
                              "opcoes": {"blocos": [{"bloco": "x", "quando": "fim",
                                                     "parametros": {f"p{i}": "x" * 200 for i in range(30)}}] * 12}})
    assert r["isError"] and "ENTRADA_INVALIDA" in _texto(r)


def test_varredura_de_codigo_e_iterativa_e_limitada():
    import pytest
    from studio_mcp import blocos
    from studio_mcp.central import ErroEstudio
    fundo: dict = {"a": 1}
    for _ in range(5000):  # recursiva estouraria a pilha; a iterativa para no teto de profundidade
        fundo = {"x": fundo}
    with pytest.raises(ErroEstudio, match="funda ou grande"):
        blocos.sem_codigo(fundo, "blocos")
    with pytest.raises(ErroEstudio, match="funda ou grande"):
        blocos.sem_codigo([[1] * 10] * 1000, "blocos")
    with pytest.raises(ErroEstudio, match="HTML livre"):
        blocos.sem_codigo({"x": [{"y": {"Script": 1}}]}, "blocos")
    blocos.sem_codigo({"bloco": "preco-de-por", "parametros": {"de": "R$ 1"}}, "blocos")
