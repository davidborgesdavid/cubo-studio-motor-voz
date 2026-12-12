"""Biblioteca de vozes: todas as vozes, amostra global > amostra antiga > referência, favoritas, filtros, tabela."""
import json

from studio_api.painel.biblioteca import (corpo_biblioteca, faltando_amostra, favorita_de, favoritas, filtrar,
                                         filtros_validos, som, todas_as_vozes)
from studio_api.painel.cliente_ativo import ClienteAtivo


def _voz(raiz, grupo, slug, desc="Voz desenhada (OmniVoice): female, middle-aged, low pitch", **extra):
    v = raiz / "vozes-omni" / grupo / slug
    v.mkdir(parents=True)
    (v / "voz.json").write_text(json.dumps({"nome": slug.title(), "descricao": desc, **extra}))
    (v / "referencia.wav").write_bytes(b"RIFF")
    return v


def _base(tmp_path):
    _voz(tmp_path, "compartilhadas", "helena")
    _voz(tmp_path, "orna", "bruno", "Voz desenhada (OmniVoice): male, young adult, high pitch")
    _voz(tmp_path, "cubo", "david", "clone | Consentimento declarado")
    (tmp_path / "vozes-omni" / "amostras" / "compartilhadas" / "helena").mkdir(parents=True)
    (tmp_path / "vozes-omni" / "amostras" / "compartilhadas" / "helena" / "v1.wav").write_bytes(b"RIFF")
    return todas_as_vozes(tmp_path / "vozes-omni")


def test_todas_as_vozes_de_todos_os_grupos_sem_a_pasta_de_amostras(tmp_path):
    vozes = _base(tmp_path)
    assert [v["voz_id"] for v in vozes] == ["orna/bruno", "cubo/david", "compartilhadas/helena"]
    assert [v["versao"] for v in vozes] == ["v1", "v1", "v1"]
    assert faltando_amostra(vozes) == ["orna/bruno", "cubo/david"]


def test_som_amostra_global_antiga_ou_referencia(tmp_path):
    vozes = {v["voz_id"]: v for v in _base(tmp_path)}
    assert som(vozes["compartilhadas/helena"]) == ("/painel/amostra/compartilhadas/helena/v1.wav", "amostra padrão")
    assert som(vozes["orna/bruno"]) == ("/painel/voz/orna/bruno.wav", "referência")
    (tmp_path / "vozes-omni" / "orna" / "bruno" / "amostra.wav").write_bytes(b"RIFF")
    bruno = next(v for v in todas_as_vozes(tmp_path / "vozes-omni") if v["voz_id"] == "orna/bruno")
    assert som(bruno) == ("/painel/voz/orna/bruno.amostra.wav", "amostra antiga")


def test_favoritas_novas_e_antigas(tmp_path):
    vozes = {v["voz_id"]: v for v in _base(tmp_path)}
    clientes = tmp_path / "clientes"
    (clientes / "orna" / "marca").mkdir(parents=True)
    (clientes / "orna" / "marca" / "vozes.json").write_text(json.dumps({"favoritas": ["orna/bruno", 3]}))
    (clientes / "orna" / "cliente.json").write_text(json.dumps({"nome": "Orna", "vozes": ["Helena"]}))
    (clientes / "zeta").mkdir()
    (clientes / "zeta" / "cliente.json").write_text(json.dumps({"nome": "Zeta", "vozes": "torto"}))
    favs = favoritas(clientes, {"orna": "Orna", "zeta": "Zeta"})
    assert favorita_de(vozes["orna/bruno"], favs) == ["orna"]
    assert favorita_de(vozes["compartilhadas/helena"], favs) == ["orna"]
    assert favorita_de(vozes["cubo/david"], favs) == []


def test_filtros(tmp_path):
    vozes = _base(tmp_path)
    favs = {"orna/bruno": ["orna"]}
    nomes = {"orna": "Orna"}
    grupos = {"orna", "cubo", "compartilhadas"}
    validos = filtros_validos({"genero": "masculina", "idade": "xx", "dono": "orna", "de": "sumiu"}, nomes, grupos)
    assert validos == {"genero": "masculina", "dono": "orna"}
    assert [v["voz_id"] for v in filtrar(vozes, validos, favs)] == ["orna/bruno"]
    assert [v["voz_id"] for v in filtrar(vozes, {"origem": "clonada"}, favs)] == ["cubo/david"]
    assert [v["voz_id"] for v in filtrar(vozes, {"de": "orna"}, favs)] == ["orna/bruno"]
    assert [v["voz_id"] for v in filtrar(vozes, {"tom": "grave"}, favs)] == ["compartilhadas/helena"]


def test_tabela_com_ouvir_usar_e_escape(tmp_path):
    _voz(tmp_path, "compartilhadas", "x-1", nome_extra=1)
    voz = tmp_path / "vozes-omni" / "compartilhadas" / "x-1" / "voz.json"
    voz.write_text(json.dumps({"nome": "<b>X</b>", "descricao": "Voz desenhada (OmniVoice): female"}))
    vozes = _base(tmp_path)
    html = corpo_biblioteca(vozes=vozes, total=len(vozes), favs={}, filtros={}, nomes={"orna": "Orna"},
                            grupos=["compartilhadas", "cubo", "orna"], faltando=2, csrf_token="c" * 64,
                            cliente=ClienteAtivo("orna", "Orna", "var(--cli-1)"))
    assert "<table" in html and html.count("<tr data-voz=") == 4
    assert "<b>X</b>" not in html and "&lt;b&gt;X&lt;/b&gt;" in html
    assert 'data-tocar-url="/painel/amostra/compartilhadas/helena/v1.wav"' in html
    assert 'href="/painel/voz?cliente=orna&amp;voz=Helena"' in html and "Usar com Orna" in html
    assert 'id="bib-amostras"' in html and "Gerar amostras que faltam (2)" in html
    assert 'data-filtros="bib-tabela"' in html and 'id="bib-tabela"' in html
    todos = corpo_biblioteca(vozes=vozes, total=4, favs={}, filtros={}, nomes={}, grupos=[], faltando=0,
                             csrf_token="c" * 64, cliente=ClienteAtivo(None, "Todos os clientes", "x"))
    assert "/painel/voz?" not in todos and 'id="bib-amostras"' not in todos
    assert todos.count("data-escolher-cliente") == 4                   # Todos os clientes: o botão abre o seletor
    assert "Nenhuma voz com esses filtros" in corpo_biblioteca(
        vozes=[], total=4, favs={}, filtros={"genero": "feminina"}, nomes={}, grupos=[], faltando=0,
        csrf_token="c" * 64, cliente=ClienteAtivo(None, "Todos os clientes", "x"))
