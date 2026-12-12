"""Tarefa 8: listar_vozes enxuto, com filtros, cache e sem falhar com o motor ocupado."""
import json

VOZES = [
    {"id": "uuid-1", "nome": "Cubo Ryan", "tipo": "cloned", "modelo_padrao": "qwen", "descricao": "voz masculina",
     "amostras": 3},
    {"id": "Helena", "nome": "Helena", "tipo": "omnivoice", "modelo_padrao": "omnivoice",
     "descricao": "feminina, adulto, médio", "cliente": "_compartilhadas"},
    {"id": "Roberto", "nome": "Roberto", "tipo": "omnivoice", "modelo_padrao": "omnivoice",
     "descricao": "masculino, adulto, muito grave"},
]


def _json(r):
    return json.loads(r["content"][0]["text"])


def _listagens(central):
    return [c for c in central.corpos if c["capacidade"] == "listar-vozes"]


def test_saida_enxuta_com_omnivoice_primeiro(montar, central):
    central.vozes = VOZES
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("listar_vozes"))
    assert r["vozes"] == [{"nome": "Helena", "genero": "feminina", "tom": "médio", "motor": "omnivoice"},
                          {"nome": "Roberto", "genero": "masculino", "tom": "muito grave", "motor": "omnivoice"},
                          {"nome": "Cubo Ryan", "genero": "masculino", "tom": None, "motor": "voicebox"}]
    assert "uuid-1" not in json.dumps(r)


def test_filtros_e_detalhe(montar, central):
    central.vozes = VOZES
    _, s = montar()
    s.iniciar()
    assert [v["nome"] for v in _json(s.chamar("listar_vozes", {"genero": "feminino"}))["vozes"]] == ["Helena"]
    assert [v["nome"] for v in _json(s.chamar("listar_vozes", {"motor": "voicebox"}))["vozes"]] == ["Cubo Ryan"]
    completo = _json(s.chamar("listar_vozes", {"detalhe": True}))["vozes"]
    assert {"id": "uuid-1"}.items() <= completo[-1].items()
    assert len(_listagens(central)) == 1, "as 3 chamadas usam o cache de 10 min"


def test_ocupado_tenta_de_novo_e_depois_usa_o_cache(montar, central, monkeypatch):
    _, s = montar()
    s.iniciar()
    central.ocupado["listar-vozes"] = 1  # 409 OCUPADO uma vez: tenta de novo após tentar_em_s
    assert _json(s.chamar("listar_vozes"))["vozes"][0]["nome"] == "David"
    import studio_mcp.ferramentas.voz as voz
    monkeypatch.setattr(voz, "CACHE_VOZES_S", 0)
    central.ocupado["listar-vozes"] = 99
    r = _json(s.chamar("listar_vozes"))
    assert r["vozes"][0]["nome"] == "David" and "ocupado" in r["aviso"]


def test_omnivoice_mostra_origem_versao_ativa_e_versoes(montar, central):
    central.vozes = [{"id": "Helena", "nome": "Helena", "tipo": "omnivoice", "modelo_padrao": "omnivoice",
                      "descricao": "feminina, adulto, médio", "origem": "desenhada", "ativa": "v3", "versoes": 2},
                     VOZES[0]]
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("listar_vozes"))
    assert r["vozes"] == [{"nome": "Helena", "genero": "feminina", "tom": "médio", "motor": "omnivoice",
                           "origem": "desenhada", "versao_ativa": "v3", "versoes": 2},
                          {"nome": "Cubo Ryan", "genero": "masculino", "tom": None, "motor": "voicebox"}]


def test_omnivoice_com_ativa_nula_nao_inventa_versao(montar, central):
    """Motor com desenhista antigo (ou voz sem versão válida) manda "ativa": null: versao_ativa vai null, sem
    inventar "v1" (falar sem versao usa a que o motor tiver)."""
    central.vozes = [{"id": "Helena", "nome": "Helena", "tipo": "omnivoice", "modelo_padrao": "omnivoice",
                      "descricao": "feminina, adulto, médio", "origem": "desenhada", "ativa": None, "versoes": 0}]
    _, s = montar()
    s.iniciar()
    [v] = _json(s.chamar("listar_vozes"))["vozes"]
    assert v["versao_ativa"] is None and v["origem"] == "desenhada" and v["versoes"] == 0


def test_lista_do_mcp_continua_a_mesma_do_motor(montar, central):
    """O MCP não filtra nem acrescenta vozes (os clones que o motor lista para o dono do token já saíam antes);
    só ganha os campos de versão."""
    central.vozes = [*VOZES, {"id": "Clone", "nome": "Clone", "tipo": "omnivoice", "modelo_padrao": "omnivoice",
                              "descricao": "x | Consentimento declarado", "origem": "clonada", "ativa": "v1",
                              "versoes": 1}]
    _, s = montar()
    s.iniciar()
    nomes = sorted(v["nome"] for v in _json(s.chamar("listar_vozes"))["vozes"])
    assert nomes == ["Clone", "Cubo Ryan", "Helena", "Roberto"]


BIBLIOTECA = [
    {"nome": "Helena", "tipo": "omnivoice", "modelo_padrao": "omnivoice", "cliente": "compartilhadas",
     "descricao": "Voz desenhada (OmniVoice): female, middle-aged, low pitch", "origem": "desenhada", "ativa": "v1",
     "versoes": 1, "amostra": "amostras/compartilhadas/helena/v1.wav"},
    {"nome": "Bia", "tipo": "omnivoice", "modelo_padrao": "omnivoice", "cliente": "acme",
     "descricao": "Voz desenhada (OmniVoice): female, child, high pitch", "origem": "desenhada", "ativa": "v1",
     "versoes": 1},
    {"nome": "David", "tipo": "omnivoice", "modelo_padrao": "omnivoice", "cliente": "cubo",
     "descricao": "clone | Consentimento declarado", "origem": "clonada", "ativa": "v2", "versoes": 2},
]


def test_filtros_da_biblioteca(montar, central):
    central.vozes = BIBLIOTECA
    _, s = montar()
    s.iniciar()
    nomes = lambda args: [v["nome"] for v in _json(s.chamar("listar_vozes", args))["vozes"]]  # noqa: E731
    assert nomes({"idade": "criança"}) == ["Bia"]
    assert nomes({"idade": "adulta"}) == ["Helena"]
    assert nomes({"origem": "clonada"}) == ["David"]
    assert nomes({"dono": "acme"}) == ["Bia"]
    assert nomes({"dono": "compartilhadas", "genero": "feminina"}) == ["Helena"]


def test_amostra_global_vira_link_assinado(montar, central):
    from studio_mcp.links import verificar
    import conftest
    central.vozes = BIBLIOTECA
    _, s = montar()
    s.iniciar()
    vozes = {v["nome"]: v for v in _json(s.chamar("listar_vozes"))["vozes"]}
    url = vozes["Helena"]["amostra_url"]
    caminho = verificar("k" * 40, url.split("/a/", 1)[1].split("/", 1)[0])
    assert caminho == "vozes-omni/amostras/compartilhadas/helena/v1.wav" and conftest.mcp_pode_ler(caminho, {})
    assert "amostra_url" not in vozes["Bia"]


def test_tags_do_motor_passam(montar, central):
    central.vozes = BIBLIOTECA
    central.tags_vozes = {"sons": [{"tag": "ôh!"}]}
    _, s = montar()
    s.iniciar()
    assert _json(s.chamar("listar_vozes"))["tags"] == {"sons": [{"tag": "ôh!"}]}
