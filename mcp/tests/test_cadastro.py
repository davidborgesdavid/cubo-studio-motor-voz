"""Cadastro pelo MCP (10/12): ficha, marca, receitas, prancha e aprovar_cliente — permissões, para_o_usuario, imagem."""
import json

from conftest import TOKEN_JOAO

JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 100
HASH = "0123456789ab"


def _json(r):
    return json.loads(r["content"][0]["text"])


def _texto(r):
    return r["content"][0]["text"]


def _sessao(montar):
    _, s = montar()
    s.iniciar()
    return s


def _cadastro(central):
    """Jobs do cadastro (sem o videos-clientes do catálogo, que a checagem do cliente pede)."""
    return [j for j in central.jobs.values() if j["capacidade"] != "videos-clientes"]


def _ultimo(central, cap):
    return [j for j in central.jobs.values() if j["capacidade"] == cap][-1]["parametros"]


def test_ficha_le_o_motor_e_resume(montar, central):
    central.leves["videos-ficha"] = {"cliente": "acme", "nome": "Acme", "proximo_passo": "logo: …", "hash": HASH,
                                     "marca": {"logo": {"estado": "falta"}}, "aprovacao": {"status": "pendente"}}
    r = _json(_sessao(montar).chamar("cliente_ficha", {"cliente": "acme"}))
    assert r["proximo_passo"].startswith("logo") and "pendente" in r["para_o_usuario"] and r["hash"] == HASH
    job = _cadastro(central)[0]
    assert job["capacidade"] == "videos-ficha" and job["parametros"] == {"cliente": "acme"}


def test_permissao_escopo_e_cliente(montar, central):
    _, joao = montar(TOKEN_JOAO)
    joao.iniciar()
    assert "PROIBIDO" in _texto(joao.chamar("cliente_ficha", {"cliente": "acme"}))
    s = _sessao(montar)
    r = s.chamar("aprovar_cliente", {"cliente": "ldelinda-outro", "citacao": "aprovado", "hash": HASH})
    assert r["isError"]
    assert not _cadastro(central)


def test_marca_tudo_de_uma_vez_com_fontes_do_google_e_logo_por_url(montar, central):
    central.envios_concluem = True
    central.leves["videos-marca"] = {"gravados": ["cores", "fontes", "logo", "cta"], "pendente": [], "avisos": [], "status": "pendente"}
    s = _sessao(montar)
    r = _json(s.chamar("marca", {"cliente": "acme", "acao": "gravar",
                                 "cores": {"primaria": "#C8102E", "fundo": "#FFFFFF", "texto": "#1A1A1A"},
                                 "fontes": {"titulo": "Lexend", "texto": "Lexend"}, "cta": {"texto": "Peça já"},
                                 "logo_url": "https://x.com.br/logo.png"}))
    assert r["gravados"] == ["cores", "fontes", "logo", "cta"]
    assert ("/marca/fontes-google", {"quem": "hermes-david", "cliente": "acme", "familia": "Lexend"}) in central.pedidos_marca
    assert sum(1 for c, _ in central.pedidos_marca if c == "/marca/fontes-google") == 1  # mesma família, um pedido
    p = _ultimo(central, "videos-marca")
    assert p["fontes"]["titulo"] == {"familia": "Lexend", "licenca": "OFL", "origem": "Google Fonts"}
    assert p["logo"] == "acme-logo.png" and p["acao"] == "gravar" and "logo_url" not in p


def test_marca_recusa_logo_http_e_fonte_nao_livre(montar, central):
    s = _sessao(montar)
    assert "ENTRADA_INVALIDA" in _texto(s.chamar("marca", {"cliente": "acme", "acao": "gravar", "logo_url": "http://x/l.png"}))
    central.fontes_recusadas.add("Paga Pro")
    r = s.chamar("marca", {"cliente": "acme", "acao": "gravar", "fontes": {"titulo": "Paga Pro", "texto": "Paga Pro"}})
    assert r["isError"] and "FONTE_NAO_LIVRE" in _texto(r)
    assert not any(j["capacidade"] == "videos-marca" for j in central.jobs.values())


def test_marca_sugerir_pelo_site_nao_grava(montar, central):
    r = _json(_sessao(montar).chamar("marca", {"cliente": "acme", "acao": "sugerir", "site": "https://x.com.br/"}))
    assert r["sugestao"]["cores"]["primaria"] == "#C8102E"
    assert not any(j["capacidade"] == "videos-marca" for j in central.jobs.values())


def test_cliente_travado_vira_mensagem_clara(montar, central):
    central.erro_job = {"codigo": "TRAVADO", "mensagem": "clientes/acme/.cadastro.lock"}
    central.leves["videos-marca"] = {"gravados": ["cores"]}
    r = _sessao(montar).chamar("marca", {"cliente": "acme", "acao": "gravar", "cores": {"primaria": "#C8102E"}})
    assert r["isError"] and "TRAVADO" in _texto(r)
    assert "outra alteração deste cliente está em andamento; tente de novo em instantes" in _texto(r)
    assert ".lock" not in _texto(r)


def test_prancha_volta_como_imagem_com_o_hash(montar, central):
    central.leves["videos-prancha"] = {"prancha": "aprovacao/prancha-0123456789ab.jpg", "folha": "prancha-1.jpg",
                                       "hash": HASH, "amostras": []}
    central.imagens["videos-prancha"] = JPG
    r = _sessao(montar).chamar("prancha", {"cliente": "acme"})
    assert any(c["type"] == "image" for c in r["content"])
    corpo = _json(r)
    assert "aprovado" in corpo["para_o_usuario"] and corpo["hash"] == HASH


def test_aprovar_exige_citacao_e_hash_e_passa_quem(montar, central):
    central.leves["videos-aprovar"] = {"status": "aprovado", "aprovacao": {"quem": "hermes-david"}}
    s = _sessao(montar)
    assert "ENTRADA_INVALIDA" in _texto(s.chamar("aprovar_cliente", {"cliente": "acme", "citacao": "  ", "hash": HASH}))
    assert "ENTRADA_INVALIDA" in _texto(s.chamar("aprovar_cliente", {"cliente": "acme", "citacao": "aprovado"}))
    assert "ENTRADA_INVALIDA" in _texto(s.chamar("aprovar_cliente", {"cliente": "acme", "citacao": "aprovado",
                                                                      "hash": "0123"}))
    assert not _cadastro(central)
    _json(s.chamar("aprovar_cliente", {"cliente": "acme", "citacao": "aprovado, pode seguir", "hash": HASH,
                                       "receitas": ["palco"]}))
    p = _ultimo(central, "videos-aprovar")
    assert p == {"cliente": "acme", "acao": "aprovar", "citacao": "aprovado, pode seguir", "hash": HASH,
                 "receitas": ["palco"], "quem": "hermes-david"}
    s.chamar("aprovar_cliente", {"cliente": "acme", "citacao": "desfaz, errei", "desfazer": True})
    p = _ultimo(central, "videos-aprovar")
    assert p["acao"] == "desfazer" and "hash" not in p


def test_receitas_repassa_acao_e_opcoes(montar, central):
    central.leves["videos-receitas-cliente"] = {"receitas": [], "padrao": "palco", "favoritas": []}
    _json(_sessao(montar).chamar("receitas", {"cliente": "acme", "acao": "criar", "nome": "minha", "modelo": "contraste",
                                              "opcoes": {"titulo": "editorial"}}))
    p = _ultimo(central, "videos-receitas-cliente")
    assert p == {"cliente": "acme", "acao": "criar", "nome": "minha", "modelo": "contraste", "opcoes": {"titulo": "editorial"}}


def test_receitas_de_cliente_so_vitrine_da_agencia_ou_o_proprio(montar, central):
    central.leves["videos-receitas-cliente"] = {"receitas": []}
    s = _sessao(montar)
    r = s.chamar("receitas", {"cliente": "acme", "acao": "criar", "nome": "x", "modelo": "palco", "de_cliente": "ldelinda"})
    assert r["isError"] and "ENTRADA_INVALIDA" in _texto(r) and not _cadastro(central)
    for de in ("prospecta", "cubo", "acme"):  # a vitrine vale mesmo para token que não vê a prospecta
        s.chamar("receitas", {"cliente": "acme", "acao": "criar", "nome": "x", "modelo": "palco", "de_cliente": de})
        assert _ultimo(central, "videos-receitas-cliente")["de_cliente"] == de


def test_metadados_e_roteiro(montar):
    from studio_mcp import instrucoes, metadados
    for nome in ("cliente_ficha", "marca", "receitas", "prancha", "aprovar_cliente"):
        assert nome in metadados.FERRAMENTAS, nome
    g = instrucoes.GUIA
    assert "kit de marca" in g and "Prospecta One" in g and "uma pergunta por vez" in g.lower()
    assert g.index("logo") < g.index("cores") < g.index("fontes") < g.index("prancha") < g.index("aprovar_cliente")
    # aprovar com o hash da prancha que o usuário viu
    cadastro = g[g.index("## Cadastro de cliente"):]
    assert "hash" in cadastro[cadastro.index("aprovar_cliente"):]


def test_site_e_fontes_contam_no_limite_de_jobs(montar, central):
    """Cada leitura do site e cada família do Google Fonts custa rede na central: conta no limite por hora (5 aqui)."""
    central.leves["videos-marca"] = {"gravados": ["fontes"]}
    s = _sessao(montar)
    for _ in range(2):
        assert not s.chamar("marca", {"cliente": "acme", "acao": "sugerir", "site": "https://x.com.br/"}).get("isError")
    r = s.chamar("marca", {"cliente": "acme", "acao": "gravar", "fontes": {"titulo": "Lexend", "texto": "Inter"}})
    assert not r.get("isError"), r  # 2 sites + 2 famílias + o job da marca = 5
    r = s.chamar("marca", {"cliente": "acme", "acao": "sugerir", "site": "https://x.com.br/"})
    assert r["isError"] and "LIMITE" in _texto(r)
    assert sum(1 for c, _ in central.pedidos_marca if c == "/marca/site") == 2


def test_prancha_que_falhou_devolve_o_erro(montar, central):
    central.lento = True
    central.status_extra = {"status": "falhou", "erro": {"codigo": "RENDER_FALHOU", "mensagem": "navegador caiu"}}
    r = _sessao(montar).chamar("prancha", {"cliente": "acme"})
    assert r["isError"] and "RENDER_FALHOU" in _texto(r) and "navegador caiu" in _texto(r)


def test_logo_que_ainda_chega_manda_consultar_resultado_envio(montar, central, monkeypatch):
    from studio_mcp.ferramentas import cadastro
    monkeypatch.setattr(cadastro, "ESPERA_ENVIOS_S", 0.05)
    r = _sessao(montar).chamar("marca", {"cliente": "acme", "acao": "gravar", "logo_url": "https://x.com.br/logo.png"})
    assert r["isError"] and "ainda chegando" in _texto(r) and "resultado_envio" in _texto(r)
    assert next(iter(central.envios)) in _texto(r)
    assert not any(j["capacidade"] == "videos-marca" for j in central.jobs.values())


def test_receitas_blocos_fixos_repassa_e_recusa_html_livre(montar, central):
    """opcoes.blocos (fixos da receita): o MCP confere a forma e recusa HTML livre; o motor confere o conteúdo."""
    central.leves["videos-receitas-cliente"] = {"receitas": []}
    s = _sessao(montar)
    fixos = [{"bloco": "preco-de-por", "quando": "fim", "dura": 3, "parametros": {"de": "R$ 2", "por": "R$ 1"}}]
    s.chamar("receitas", {"cliente": "acme", "acao": "ajustar", "nome": "minha", "opcoes": {"blocos": fixos}})
    assert _ultimo(central, "videos-receitas-cliente")["opcoes"] == {"blocos": fixos}
    antes = len(_cadastro(central))
    for blocos in ("preco-de-por", {"bloco": "x"}, [{"bloco": "x", "html": "<div>"}],
                   [{"bloco": "x", "parametros": {"CSS": "a"}}], [{"bloco": "x"}] * 13):
        r = s.chamar("receitas", {"cliente": "acme", "acao": "ajustar", "nome": "minha", "opcoes": {"blocos": blocos}})
        assert r["isError"] and "ENTRADA_INVALIDA" in _texto(r), blocos
        if "<" in json.dumps(blocos) or "CSS" in json.dumps(blocos):
            assert "HTML livre" in _texto(r), blocos
    assert len(_cadastro(central)) == antes
    desc = {f["name"]: f["description"] for f in s.corpo(s.pedir("tools/list", {}))["result"]["tools"]}
    assert '"blocos"' in desc["receitas"] and "inteiro" in desc["receitas"]
