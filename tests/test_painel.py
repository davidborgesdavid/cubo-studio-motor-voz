"""Painel /painel: senha própria, só leitura, nunca voz de pessoa real nem arquivo fora das pastas liberadas."""
import hashlib
import json
import os
import re

import pytest

SENHA = "senha-de-teste"
HASH = hashlib.sha256(SENHA.encode()).hexdigest()
OK = ("david", SENHA)


@pytest.fixture
def painel(root, montar):
    c = root / "clientes" / "orna"
    (c / "marca").mkdir(parents=True)
    (c / "template").mkdir()
    (c / "receitas").mkdir()
    (c / "projetos" / "p1" / "entregas").mkdir(parents=True)
    (c / "projetos" / "p1" / ".tmp").mkdir()
    (c / "docs").mkdir()
    (c / "cliente.json").write_text(json.dumps({"nome": "Orna", "template": "template/template.json",
                                                "vozes": ["Doce"], "voz_padrao": "Doce"}))
    (c / "marca" / "marca.json").write_text(json.dumps({"cores": {"fundo": "#4C4034"}, "cta": {"texto": "Chame"}}))
    (c / "template" / "template.json").write_text(json.dumps({"padrao": "narrado", "proprias": {"narrado": {"motor": "narrado", "descricao": "luxo"}}}))
    (c / "receitas" / "narrado.png").write_bytes(b"png")
    (c / "projetos" / "p1" / "entregas" / "v1.mp4").write_bytes(b"mp4")
    (c / "projetos" / "p1" / ".tmp" / "render-v1.mp4").write_bytes(b"mp4")
    (c / "docs" / "base.png").write_bytes(b"pessoal")
    (c / "projetos" / "p1" / ".tmp" / "previa-1.mp4").write_bytes(b"mp4")
    (c / "projetos" / "p1" / "gerado").mkdir()
    (c / "projetos" / "p1" / "gerado" / "storyboard.json").write_text(json.dumps({"composition": {"durationSeconds": 27.7}}))
    (c / "projetos" / "p1" / "video.json").write_text(json.dumps({"receita": "narrado", "narracao": {"voz": "Doce"}}))
    os.utime(c / "projetos" / "p1" / ".tmp" / "previa-1.mp4", (1_000, 1_000))
    os.utime(c / "projetos" / "p1" / "entregas" / "v1.mp4", (2_000, 2_000))
    for grupo, slug, desc in [("compartilhadas", "doce", "Voz desenhada (OmniVoice, semente 1)"), ("cubo", "david", "x | Consentimento declarado"),
                              ("compartilhadas", "pessoa", "Consentimento declarado via cubo-studio")]:
        v = root / "vozes-omni" / grupo / slug
        v.mkdir(parents=True)
        (v / "voz.json").write_text(json.dumps({"nome": slug.title(), "descricao": desc, "texto_referencia": "oi"}))
        (v / "referencia.wav").write_bytes(b"RIFF")
    cliente, _ = montar(painel_senha_sha256=HASH)
    return cliente


def test_sem_hash_o_painel_nao_existe(montar):
    cliente, _ = montar()
    assert cliente.get("/painel", auth=OK).status_code == 404


@pytest.mark.parametrize("auth", [None, ("david", "errada"), ("outro", SENHA)])
def test_pede_a_senha(painel, auth):
    r = painel.get("/painel", auth=auth)
    assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]


def test_token_da_central_nao_abre_o_painel(painel):
    from falsos import TOKEN
    assert painel.get("/painel", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 401


def test_lista_e_pagina_do_cliente(painel):
    assert "Orna" in painel.get("/painel/clientes", auth=OK).text
    html = painel.get("/painel/c/orna", auth=OK).text
    assert "Doce" in html and "padrão" in html and "luxo" in html and "#4C4034" in html and "v1.mp4" in html
    assert "David" not in html and "Pessoa" not in html  # voz de pessoa real nunca aparece


def test_arquivos_liberados_e_bloqueados(painel):
    assert painel.get("/painel/arquivo/orna/projetos/p1/entregas/v1.mp4", auth=OK).content == b"mp4"
    assert painel.get("/painel/arquivo/orna/receitas/narrado.png", auth=OK).status_code == 200
    for caminho in ["docs/base.png", "cliente.json", "marca/marca.json", "projetos/p1/.tmp/render-v1.mp4",
                    "projetos/p1/video.json", "../orna/docs/base.png"]:
        assert painel.get(f"/painel/arquivo/orna/{caminho}", auth=OK).status_code == 404, caminho


def test_vozes(painel):
    assert painel.get("/painel/voz/compartilhadas/doce.wav", auth=OK).status_code == 200
    assert painel.get("/painel/voz/cubo/david.wav", auth=OK).status_code == 200
    assert painel.get("/painel/voz/compartilhadas/pessoa.wav", auth=OK).status_code == 200
    assert painel.get("/painel/c/naoexiste", auth=OK).status_code == 404


def test_atributos_em_portugues_viram_filtros():
    from studio_api.painel import _atributos
    v = {"descricao": "Voz desenhada (OmniVoice, semente 1, 2026-12-05T18:06:46+00:00): feminina, adulta, grave, sotaque brasileiro"}
    assert _atributos(v) == ["female", "middle-aged", "low pitch", "portuguese accent"]
    assert _atributos({"descricao": "Voz desenhada (x): female, elderly, very low pitch"}) == ["female", "elderly", "very low pitch"]


def test_menu_em_dois_niveis_com_item_atual(painel):
    html = painel.get("/painel/vozes", auth=OK).text
    for nivel in ("Do cliente", "Bibliotecas", "Operação"):
        assert f'<nav class="casca-nivel" aria-label="{nivel}">' in html
    assert 'href="/painel/vozes" data-menu="vozes" aria-current="page"' in html
    assert ":focus-visible" in html and "min-height:44px" in html


def test_revisao_no_menu_do_cliente_e_filtros_apontam_para_ela(painel):
    html = painel.get("/painel/revisao?cliente=todos", auth=OK).text
    assert "<h1>Revisão</h1>" in html and 'href="/painel/revisao?cliente=todos&amp;tipo=previa"' in html
    assert 'data-menu="revisao" aria-current="page"' in html


def test_revisao_lista_todas_as_versoes_mais_recente_primeiro(painel):
    html = painel.get("/painel/revisao", auth=OK).text
    assert html.index("v1.mp4") < html.index("previa-1.mp4")   # entrega (mtime 2000) antes da prévia (1000)
    assert "render-v1.mp4" not in html                         # render intermediário não é versão
    assert "Orna" in html and "p1" in html and "narrado" in html and "Doce" in html and "0:28" in html
    assert 'preload="none"' in html


def test_revisao_filtra_pela_query(painel, root):
    html = painel.get("/painel/revisao?tipo=previa", auth=OK).text
    assert "previa-1.mp4" in html and "v1.mp4\"" not in html
    (root / "clientes" / "outro").mkdir()
    (root / "clientes" / "outro" / "cliente.json").write_text(json.dumps({"nome": "Outro"}))
    assert "Nenhum vídeo" in painel.get("/painel/revisao?cliente=outro", auth=OK).text


def test_clientes_mudou_de_endereco(painel):
    assert "Orna" in painel.get("/painel/clientes", auth=OK).text


def test_comparar_dois_videos(painel):
    a, b = "orna/projetos/p1/entregas/v1.mp4", "orna/projetos/p1/.tmp/previa-1.mp4"
    html = painel.get("/painel/comparar", params={"a": a, "b": b}, auth=OK).text
    assert 'id="video-a"' in html and 'id="video-b"' in html
    assert "ouvir A" in html and "ouvir B" in html
    assert "/painel/arquivo/orna/projetos/p1/entregas/v1.mp4" in html


@pytest.mark.parametrize("b", ["orna/docs/base.png", "orna/projetos/p1/.tmp/render-v1.mp4", "../x/y.mp4",
                               "orna/projetos/p1/entregas/nao-existe.mp4", "outro/projetos/p1/entregas/v1.mp4"])
def test_comparar_recusa_fora_das_versoes(painel, b):
    r = painel.get("/painel/comparar", params={"a": "orna/projetos/p1/entregas/v1.mp4", "b": b}, auth=OK)
    assert r.status_code == 404


def test_amostra_padrao_quando_existe(painel, root):
    (root / "vozes-omni" / "compartilhadas" / "doce" / "amostra.wav").write_bytes(b"RIFFamostra")
    html = painel.get("/painel/vozes", auth=OK).text
    assert "/painel/voz/compartilhadas/doce.amostra.wav" in html
    assert painel.get("/painel/voz/compartilhadas/doce.amostra.wav", auth=OK).content == b"RIFFamostra"


def test_sem_amostra_toca_a_referencia(painel):
    html = painel.get("/painel/vozes", auth=OK).text
    assert "/painel/voz/compartilhadas/doce.wav" in html and "referência" in html


def test_amostra_de_clone_toca(painel, root):
    (root / "vozes-omni" / "compartilhadas" / "pessoa" / "amostra.wav").write_bytes(b"RIFF")
    assert painel.get("/painel/voz/compartilhadas/pessoa.amostra.wav", auth=OK).status_code == 200


def test_receitas_do_json_com_usos_e_ultimo_video(painel, root):
    rj = {"versao": 1, "receitas": [
        {"nome": "narrado", "motor": "narrado", "global": False, "padrao": True, "favorita": False,
         "descricao": "luxo", "pecas": ["legenda bloco", "transição blur", "sons whoosh"], "print": None},
        {"nome": "contraste", "motor": "seca", "global": True, "padrao": False, "favorita": True,
         "descricao": "", "pecas": ["título contraste"], "print": "narrado.png?v=abc"}]}
    (root / "clientes" / "orna" / "receitas" / "receitas.json").write_text(json.dumps(rj))
    html = painel.get("/painel/c/orna", auth=OK).text
    assert "contraste" in html and "global" in html and "favorita" in html
    assert "transição blur" in html and "1 projeto" in html
    assert "/painel/arquivo/orna/projetos/p1/entregas/v1.mp4" in html   # último vídeo do narrado no lugar do print
    assert "/painel/arquivo/orna/receitas/narrado.png?v=abc" in html


def test_receitas_sem_json_mostra_template_e_o_comando(painel):
    html = painel.get("/painel/c/orna", auth=OK).text
    assert "luxo" in html and "pp receitas orna --pagina" in html


def test_estados_vazios_dizem_o_que_fazer(painel, root):
    c = json.loads((root / "clientes" / "orna" / "cliente.json").read_text())
    c["vozes"] = []
    (root / "clientes" / "orna" / "cliente.json").write_text(json.dumps(c))
    html = painel.get("/painel/c/orna", auth=OK).text
    assert "Escolha 2 ou 3 no catálogo de vozes" in html


@pytest.mark.parametrize("rota", ["/painel/revisao", "/painel/clientes", "/painel/vozes", "/painel/c/orna"])
def test_nenhuma_pagina_mostra_docs(painel, rota):
    assert "docs/base.png" not in painel.get(rota, auth=OK).text


def test_clone_aparece_pelo_nome_na_revisao_e_nos_clientes(painel, root):
    c = root / "clientes" / "orna"
    (c / "projetos" / "p1" / "video.json").write_text(json.dumps({"receita": "narrado", "narracao": {"voz": "Pessoa"}}))
    cj = json.loads((c / "cliente.json").read_text())
    cj["voz_padrao"] = "Pessoa"
    (c / "cliente.json").write_text(json.dumps(cj))
    assert "voz padrão: Pessoa" in painel.get("/painel/clientes", auth=OK).text
    revisao = painel.get("/painel/revisao", auth=OK).text
    assert "voz Pessoa" in revisao and "outra voz" not in revisao


def test_arquivo_headers_e_svg(painel, root):
    (root / "clientes" / "orna" / "marca" / "logo.svg").write_text("<svg onload='x'/>")
    r = painel.get("/painel/arquivo/orna/marca/logo.svg", auth=OK)
    assert r.status_code == 200
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == "sandbox; script-src 'none'"
    r = painel.get("/painel/arquivo/orna/receitas/narrado.png", auth=OK)
    assert r.headers["x-content-type-options"] == "nosniff" and "content-security-policy" not in r.headers


def test_arquivo_sumindo_nao_da_500(painel, root, monkeypatch):
    from studio_api.painel import revisao
    import pathlib
    real = pathlib.Path.stat
    def stat(self, *a, **k):
        if self.name == "previa-1.mp4":
            raise FileNotFoundError(self.name)
        return real(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "stat", stat)
    assert painel.get("/painel/revisao", auth=OK).status_code == 200
    assert painel.get("/painel/c/orna", auth=OK).status_code == 200


def test_previa_recente_ainda_renderizando_fica_de_fora(painel, root):
    (root / "clientes" / "orna" / "projetos" / "p1" / ".tmp" / "previa-2.mp4").write_bytes(b"x")
    html = painel.get("/painel/revisao", auth=OK).text
    assert "previa-2.mp4" not in html and "previa-1.mp4" in html


def test_cliente_json_torto_nao_quebra(painel, root):
    c = root / "clientes" / "orna"
    cj = json.loads((c / "cliente.json").read_text())
    cj.update({"vozes": "Doce", "marca": "../../outro/marca.json", "template": "/etc/passwd"})
    (c / "cliente.json").write_text(json.dumps(cj))
    assert painel.get("/painel/c/orna", auth=OK).status_code == 200
    assert painel.get("/painel/vozes", auth=OK).status_code == 200
    cj["vozes"] = ["Doce", 3, None]
    (c / "cliente.json").write_text(json.dumps(cj))
    assert painel.get("/painel/vozes", auth=OK).status_code == 200
    html = painel.get("/painel/c/orna", auth=OK).text
    assert "#4C4034" in html and "luxo" in html  # caiu nos padrões


def test_listar_vozes_ignora_lixo(painel, root):
    from studio_api.painel.vozes import listar_vozes
    d = root / "vozes-omni" / "compartilhadas"
    (d / "Ruim Nome").mkdir()
    (d / "Ruim Nome" / "voz.json").write_text(json.dumps({"nome": "Ruim"}))
    (d / "Ruim Nome" / "referencia.wav").write_bytes(b"x")
    (d / "semnome").mkdir()
    (d / "semnome" / "voz.json").write_text(json.dumps({"nome": 5}))
    (d / "semnome" / "referencia.wav").write_bytes(b"x")
    assert [v["nome"] for v in listar_vozes(root / "vozes-omni", "compartilhadas")] == ["Doce", "Pessoa"]  # Pessoa: clone


# --- forma de onda (picos) ---

def _wav(caminho, amostras, taxa=24000):
    import array
    import sys
    import wave
    dados = array.array("h", amostras)
    if sys.byteorder == "big":
        dados.byteswap()
    with wave.open(str(caminho), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(taxa)
        w.writeframes(dados.tobytes())


def test_picos_de_um_wav_real(tmp_path):
    from studio_api.painel.vozes import picos
    arq = tmp_path / "a.wav"
    # metade silêncio, metade cheia: a onda sobe no meio
    _wav(arq, [0] * 6400 + [20000, -20000] * 3200)
    p = picos(arq, n=64)
    assert len(p) == 64 and all(0.0 <= x <= 1.0 for x in p)
    assert max(p) == 1.0
    assert p[0] == 0.0 and p[-1] == 1.0


def test_picos_normaliza_pelo_maior(tmp_path):
    from studio_api.painel.vozes import picos
    arq = tmp_path / "b.wav"
    _wav(arq, [1000] * 2400 + [4000] * 2400)
    p = picos(arq, n=2)
    assert p == [0.25, 1.0]


@pytest.mark.parametrize("conteudo", [b"RIFF", b"", b"lixo qualquer" * 10])
def test_picos_de_arquivo_invalido_e_onda_plana(tmp_path, conteudo):
    from studio_api.painel.vozes import picos
    arq = tmp_path / "ruim.wav"
    arq.write_bytes(conteudo)
    p = picos(arq, n=64)
    assert len(p) == 64 and len(set(p)) == 1


def test_picos_de_arquivo_que_nao_existe(tmp_path):
    from studio_api.painel.vozes import picos
    p = picos(tmp_path / "nao.wav", n=16)
    assert len(p) == 16 and len(set(p)) == 1


def test_picos_usa_cache_e_le_de_novo_quando_o_arquivo_muda(tmp_path):
    from studio_api.painel.vozes import picos
    arq = tmp_path / "c.wav"
    _wav(arq, [1000] * 2400 + [4000] * 2400)
    assert picos(arq, n=2) == [0.25, 1.0]
    _wav(arq, [4000] * 2400 + [1000] * 2400)
    os.utime(arq, (5_000, 5_000))
    assert picos(arq, n=2) == [1.0, 0.25]


def test_duracao_do_wav(tmp_path):
    from studio_api.painel.vozes import duracao
    arq = tmp_path / "d.wav"
    _wav(arq, [0] * 48000)
    assert duracao(arq) == 2.0
    (tmp_path / "e.wav").write_bytes(b"RIFF")
    assert duracao(tmp_path / "e.wav") == 0.0


# --- página de vozes ---

def _voz(root, slug, nome, desc="Voz desenhada (x): female, middle-aged, low pitch", **extra):
    v = root / "vozes-omni" / "compartilhadas" / slug
    v.mkdir(parents=True)
    (v / "voz.json").write_text(json.dumps({"nome": nome, "descricao": desc, **extra}))
    (v / "referencia.wav").write_bytes(b"RIFF")
    return v


def test_nomes_e_colecoes_sao_escapados(painel, root):
    _voz(root, "xss", '<img src=x onerror=alert(1)>', colecao='"><script>x</script>')
    html = painel.get("/painel/vozes", auth=OK).text
    assert "<img src=x" not in html and "<script>x</script>" not in html


# --- lista de permitidos: só voz desenhada ---

def _comparar(painel):
    a, b = "orna/projetos/p1/entregas/v1.mp4", "orna/projetos/p1/.tmp/previa-1.mp4"
    return painel.get("/painel/comparar", params={"a": a, "b": b}, auth=OK).text


def _rotas(painel):
    return {r: painel.get(r, auth=OK).text for r in ["/painel/revisao", "/painel/clientes", "/painel/vozes", "/painel/c/orna"]}         | {"comparar": _comparar(painel)}


def _usar_voz(root, voz, padrao, favoritas):
    c = root / "clientes" / "orna"
    (c / "projetos" / "p1" / "video.json").write_text(json.dumps({"receita": "narrado", "narracao": {"voz": voz}}))
    cj = json.loads((c / "cliente.json").read_text())
    cj.update({"voz_padrao": padrao, "vozes": favoritas})
    (c / "cliente.json").write_text(json.dumps(cj))


def test_so_voz_desenhada_entra_no_painel(painel, root):
    v = root / "vozes-omni" / "compartilhadas" / "estranha"
    v.mkdir()
    (v / "voz.json").write_text(json.dumps({"nome": "Estranha", "descricao": "Voz importada de outro lugar"}))
    (v / "referencia.wav").write_bytes(b"RIFF")
    _usar_voz(root, "Estranha", "Estranha", ["Doce", "Estranha"])
    for rota, html in _rotas(painel).items():
        assert "Estranha" not in html, rota
    assert painel.get("/painel/voz/compartilhadas/estranha.wav", auth=OK).status_code == 404


def test_clone_com_caixa_diferente_aparece(painel, root):
    _usar_voz(root, "pessoa", " pessoa ", ["Doce", "pessoa", " DAVID"])
    paginas = _rotas(painel)
    assert "voz pessoa" in paginas["/painel/revisao"] and "voz pessoa" in paginas["comparar"]
    assert "voz padrão: pessoa" in paginas["/painel/clientes"]
    # favoritas casam pelo nome exato e só do cliente e das compartilhadas: "pessoa" e " DAVID" não casam
    assert "2 favorita(s) não achada(s) no catálogo" in paginas["/painel/c/orna"]


def test_voz_do_voicebox_fora_do_catalogo_nunca_aparece(painel, root):
    _usar_voz(root, "David Borges (antiga)", "David Borges (antiga)", ["David Borges (antiga)"])
    paginas = _rotas(painel)
    for rota, html in paginas.items():
        assert "Borges" not in html and "antiga" not in html, rota
    assert "voz outra voz" in paginas["/painel/revisao"] and "voz padrão: outra voz" in paginas["/painel/clientes"]
    assert "1 favorita(s) não achada(s) no catálogo" in paginas["/painel/c/orna"]


def test_voz_desenhada_com_caixa_diferente_aparece(painel, root):
    _usar_voz(root, " doce", "DOCE", ["Doce"])
    assert "voz doce" in painel.get("/painel/revisao", auth=OK).text
    assert "voz padrão: DOCE" in painel.get("/painel/clientes", auth=OK).text


# --- desempenho ---

def test_versoes_de_um_cliente_nao_varre_os_outros(painel, root, monkeypatch):
    from studio_api.painel import revisao
    outro = root / "clientes" / "outro"
    (outro / "projetos" / "x" / "entregas").mkdir(parents=True)
    (outro / "cliente.json").write_text(json.dumps({"nome": "Outro"}))
    (outro / "projetos" / "x" / "video.json").write_text("{}")
    (outro / "projetos" / "x" / "entregas" / "o.mp4").write_bytes(b"mp4")
    lidos = []
    real = revisao._json
    monkeypatch.setattr(revisao, "_json", lambda arq: lidos.append(arq) or real(arq))
    lista = revisao.versoes(root / "clientes", frozenset(), cliente="orna")
    assert {v.cliente for v in lista} == {"orna"} and lista
    assert not any("outro" in a.parts for a in lidos)
    assert revisao.versoes(root / "clientes", frozenset(), cliente="../x") == []
    assert {v.cliente for v in revisao.versoes(root / "clientes", frozenset())} == {"orna", "outro"}


def test_nomes_desenhados_ficam_10s_em_cache(root, monkeypatch):
    from studio_api.painel import vozes
    agora = [1000.0]
    monkeypatch.setattr(vozes.time, "monotonic", lambda: agora[0])
    _voz(root, "ana", "Ana")
    assert vozes.nomes_desenhados(root / "vozes-omni") == {"ana"}
    _voz(root, "bia", "Bia")
    agora[0] += 9
    assert vozes.nomes_desenhados(root / "vozes-omni") == {"ana"}
    agora[0] += 2
    assert vozes.nomes_desenhados(root / "vozes-omni") == {"ana", "bia"}


# --- JSON torto nunca dá 500 ---

@pytest.mark.parametrize("arquivo, conteudo, rotas", [
    ("marca/marca.json", {"logo": {"principal": 5}}, ["/painel/c/orna"]),
    ("marca/marca.json", {"logo": {"principal": ["a"]}, "cores": [], "cta": "x"}, ["/painel/c/orna"]),
    ("receitas/receitas.json", {"receitas": [{"nome": "narrado", "pecas": 5}, {"nome": "b", "pecas": "abc"}]},
     ["/painel/c/orna"]),
    ("template/template.json", {"padrao": "narrado", "proprias": {"narrado": "texto", "outra": 3}}, ["/painel/c/orna"]),
    ("cliente.json", {"nome": "Orna", "voz_padrao": ["Doce"], "vozes": ["Doce"]},
     ["/painel/clientes", "/painel/c/orna", "/painel/vozes"]),
    ("cliente.json", {"nome": "Orna", "voz_padrao": {"a": 1}}, ["/painel/clientes", "/painel/c/orna"]),
])
def test_json_torto_nao_da_500(painel, root, arquivo, conteudo, rotas):
    (root / "clientes" / "orna" / arquivo).write_text(json.dumps(conteudo))
    for rota in rotas:
        assert painel.get(rota, auth=OK).status_code == 200, rota


def test_receita_com_pecas_em_texto_nao_vira_letras(painel, root):
    (root / "clientes" / "orna" / "receitas" / "receitas.json").write_text(
        json.dumps({"receitas": [{"nome": "narrado", "pecas": "abc"}]}))
    assert '<span class="chip">a</span>' not in painel.get("/painel/c/orna", auth=OK).text


@pytest.mark.parametrize("valor", ["NaN", "Infinity", "-Infinity", "true", '"27"'])
def test_duracao_nao_finita_e_ignorada(painel, root, valor):
    sb = root / "clientes" / "orna" / "projetos" / "p1" / "gerado" / "storyboard.json"
    sb.write_text('{"composition": {"durationSeconds": %s}}' % valor)
    a, b = "orna/projetos/p1/entregas/v1.mp4", "orna/projetos/p1/.tmp/previa-1.mp4"
    for rota in ["/painel/revisao", "/painel/c/orna", f"/painel/comparar?a={a}&b={b}"]:
        r = painel.get(rota, auth=OK)
        assert r.status_code == 200 and "nan" not in r.text.split("<main>")[1].casefold(), rota


@pytest.mark.parametrize("url", ["/painel/arquivo/orna/marca/a%00.png", "/painel/arquivo/orna/marca%00/a.png",
                                 "/painel/arquivo/or%00na/marca/a.png", "/painel/voz/compartilhadas/doce%00.wav",
                                 "/painel/voz/compart%00ilhadas/doce.wav", "/painel/voz/compartilhadas/do%00ce.amostra.wav"])
def test_byte_nulo_da_404(painel, url):
    assert painel.get(url, auth=OK).status_code == 404


def test_arquivo_valida_antes_de_tocar_no_disco(painel, monkeypatch):
    import pathlib
    tocados = []
    for nome in ("resolve", "is_file", "stat"):
        real = getattr(pathlib.Path, nome)
        def espiao(self, *a, _real=real, **k):
            if "docs" in self.parts or "x.txt" in self.parts:
                tocados.append(self)
            return _real(self, *a, **k)
        monkeypatch.setattr(pathlib.Path, nome, espiao)
    for url in ["/painel/arquivo/orna/docs/base.png", "/painel/arquivo/orna/marca/x.txt"]:
        assert painel.get(url, auth=OK).status_code == 404
    assert tocados == []


def test_barra_invertida_nao_escapa_da_pasta_liberada(painel):
    r = painel.get("/painel/arquivo/orna/marca/x%5C..%5C..%5Cdocs%5Cbase.png", auth=OK)
    assert r.status_code == 404


def test_symlink_para_fora_da_pasta_liberada(painel, root):
    c = root / "clientes" / "orna"
    try:
        os.symlink(c / "docs" / "base.png", c / "marca" / "atalho.png")
    except (OSError, NotImplementedError):
        pytest.skip("sem permissão para criar symlink")
    assert painel.get("/painel/arquivo/orna/marca/atalho.png", auth=OK).status_code == 404


def test_liberado_recusa_ponto_ponto():
    from studio_api.painel.base import liberado
    assert not liberado("../orna/docs/base.png")
    assert not liberado("marca/../docs/base.png")
    assert liberado("marca/logo.png")


# --- cabeçalhos e middleware ---

CSP = ("default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'self' 'unsafe-inline'; "
       "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'")


@pytest.mark.parametrize("rota", ["/painel/revisao", "/painel/clientes", "/painel/vozes", "/painel/c/orna",
                                  "/painel/comparar?a=orna/projetos/p1/entregas/v1.mp4&b=orna/projetos/p1/.tmp/previa-1.mp4"])
def test_paginas_sem_cache_e_com_csp(painel, rota):
    r = painel.get(rota, auth=OK)
    assert r.status_code == 200
    assert r.headers["cache-control"] == "private, no-store"
    assert r.headers["content-security-policy"] == CSP


@pytest.mark.parametrize("rota", ["/painel/arquivo/orna/projetos/p1/entregas/v1.mp4", "/painel/voz/compartilhadas/doce.wav",
                                  "/painel/arquivo/orna/docs/base.png", "/painel/c/naoexiste"])
def test_arquivos_e_erros_sem_cache(painel, rota):
    r = painel.get(rota, auth=OK)
    assert r.headers["cache-control"] == "private, no-store", rota
    assert r.status_code != 200 or "content-security-policy" not in r.headers or "sandbox" in r.headers["content-security-policy"]


def test_sem_senha_tambem_sem_cache(painel):
    assert painel.get("/painel").headers["cache-control"] == "private, no-store"


def _cru(painel, caminho: bytes):
    """Pedido ASGI direto: o httpx normaliza '..', então o caminho cru não passaria por ele."""
    import asyncio
    import base64
    from types import SimpleNamespace
    from urllib.parse import unquote
    auth = b"Basic " + base64.b64encode(f"{OK[0]}:{OK[1]}".encode())
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
             "path": unquote(caminho.decode()), "raw_path": caminho, "root_path": "", "query_string": b"",
             "headers": [(b"host", b"testserver"), (b"authorization", auth)], "client": ("127.0.0.1", 1),
             "server": ("testserver", 80)}
    saida = {"status": 0, "corpo": b""}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            saida["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            saida["corpo"] += msg.get("body", b"")

    asyncio.run(painel.app(scope, receive, send))
    return SimpleNamespace(status_code=saida["status"], text=saida["corpo"].decode(errors="replace"))


@pytest.mark.parametrize("caminho", [b"/painelx", b"/painel%2F..%2Fcapacidades", b"/painel/../estado",
                                     b"/painel/../capacidades", b"/painel/%2e%2e/estado"])
def test_caminhos_tortos_nao_abrem_a_api(painel, caminho):
    r = _cru(painel, caminho)
    assert r.status_code in (401, 404), (caminho, r.status_code, r.text[:200])
    assert "capacidades" not in r.text and "trava" not in r.text and "fila" not in r.text


def test_pedido_cru_funciona(painel):
    assert _cru(painel, b"/painel/vozes").status_code == 200   # o atalho ASGI chega mesmo ao painel
    assert _cru(painel, b"/estado").status_code == 401


# --- acessibilidade e comparar ---

def test_logo_com_alt(painel, root):
    m = root / "clientes" / "orna" / "marca"
    (m / "logo.png").write_bytes(b"png")
    (m / "marca.json").write_text(json.dumps({"logo": {"principal": "logo.png"}}))
    assert 'alt="logo de Orna"' in painel.get("/painel/c/orna", auth=OK).text


def test_todo_video_e_audio_tem_aria_label(painel, root):
    import re
    (root / "clientes" / "orna" / "receitas" / "narrado.png").unlink()   # receita mostra o vídeo de exemplo
    a, b = "orna/projetos/p1/entregas/v1.mp4", "orna/projetos/p1/.tmp/previa-1.mp4"
    for rota in ["/painel/revisao", "/painel/c/orna", f"/painel/comparar?a={a}&b={b}"]:
        html = painel.get(rota, auth=OK).text
        midias = re.findall(r"<(?:video|audio)\b[^>]*>", html)
        assert midias, rota
        assert all('aria-label="' in m for m in midias), (rota, [m for m in midias if "aria-label" not in m])


@pytest.mark.parametrize("rota", ["/painel/clientes"])
def test_h2_antes_dos_h3(painel, rota):
    html = painel.get(rota, auth=OK).text
    assert "<h2" in html and html.index("<h2") < html.index("<h3")


def test_comparar_quem_ainda_toca_conduz_a_barra(painel):
    a, b = "orna/projetos/p1/entregas/v1.mp4", "orna/projetos/p1/.tmp/previa-1.mp4"
    html = painel.get("/painel/comparar", params={"a": a, "b": b}, auth=OK).text
    assert "function condutor()" in html and "v !== condutor()" in html


# --- WAV de toda largura, cabeçalho mentiroso, arquivo grande ---

def _wav_bruto(caminho, dados: bytes, canais=1, taxa=24000, bits=16, tag=1, tamanho_data=None):
    import struct
    alinhamento = canais * bits // 8
    fmt = struct.pack("<HHIIHH", tag, canais, taxa, taxa * alinhamento, alinhamento, bits)
    corpo = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"LIST" + struct.pack("<I", 4) + b"INFO" \
        + b"data" + struct.pack("<I", len(dados) if tamanho_data is None else tamanho_data) + dados
    caminho.write_bytes(b"RIFF" + struct.pack("<I", len(corpo)) + corpo)


def test_wav_8_bits(tmp_path):
    import wave
    from studio_api.painel.vozes import duracao, picos
    arq = tmp_path / "8.wav"
    with wave.open(str(arq), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(8000)
        w.writeframes(bytes([128 + 25] * 4000 + [128 - 100] * 4000))
    assert picos(arq, n=2) == [0.25, 1.0]
    assert duracao(arq) == 1.0


def test_wav_16_bits_estereo(tmp_path):
    import array
    from studio_api.painel.vozes import duracao, picos
    arq = tmp_path / "16e.wav"
    _wav_bruto(arq, array.array("h", [1000, -1000] * 2400 + [-4000, 4000] * 2400).tobytes(), canais=2)
    assert picos(arq, n=2) == [0.25, 1.0]
    assert duracao(arq) == 0.2


def test_wav_24_bits(tmp_path):
    from studio_api.painel.vozes import duracao, picos
    arq = tmp_path / "24.wav"
    amostra = lambda v: (v & 0xFFFFFF).to_bytes(3, "little")
    _wav_bruto(arq, amostra(0x100000) * 2400 + amostra(-0x400000) * 2400, bits=24)
    assert picos(arq, n=2) == [0.25, 1.0]
    assert duracao(arq) == 0.2


def test_wav_32_bits_inteiro(tmp_path):
    import array
    from studio_api.painel.vozes import duracao, picos
    arq = tmp_path / "32.wav"
    _wav_bruto(arq, array.array("i", [1 << 24] * 2400 + [-(1 << 26)] * 2400).tobytes(), bits=32)
    assert picos(arq, n=2) == [0.25, 1.0]
    assert duracao(arq) == 0.2


def test_wav_float(tmp_path):
    import array
    from studio_api.painel.vozes import duracao, picos
    arq = tmp_path / "f.wav"
    _wav_bruto(arq, array.array("f", [0.125] * 2400 + [-0.5] * 2400).tobytes(), bits=32, tag=3)
    assert picos(arq, n=2) == [0.25, 1.0]
    assert duracao(arq) == 0.2


def test_formato_desconhecido_onda_plana_com_duracao_certa(tmp_path):
    from studio_api.painel.vozes import duracao, picos
    arq = tmp_path / "adpcm.wav"
    _wav_bruto(arq, b"\x11" * 9600, tag=2)
    p = picos(arq, n=8)
    assert len(set(p)) == 1 and duracao(arq) == 0.2


def test_cabecalho_com_tamanho_falso(tmp_path):
    import array
    from studio_api.painel.vozes import duracao, picos
    arq = tmp_path / "mente.wav"
    _wav_bruto(arq, array.array("h", [1000] * 2400 + [4000] * 2400).tobytes(), tamanho_data=0xFFFFFFF0)
    assert duracao(arq) == 0.2
    assert picos(arq, n=2) == [0.25, 1.0]


def test_arquivo_grande_onda_plana_mas_duracao(tmp_path, monkeypatch):
    import array
    from studio_api.painel import vozes
    monkeypatch.setattr(vozes, "MAX_BYTES_ONDA", 1000)
    vozes._ler_onda.cache_clear()
    arq = tmp_path / "grande.wav"
    _wav_bruto(arq, array.array("h", [1000] * 2400 + [4000] * 2400).tobytes())
    p = vozes.picos(arq, n=4)
    assert len(set(p)) == 1 and vozes.duracao(arq) == 0.2


def test_cache_considera_o_tamanho(tmp_path):
    import array
    from studio_api.painel.vozes import picos
    arq = tmp_path / "t.wav"
    _wav_bruto(arq, array.array("h", [1000] * 2400 + [4000] * 2400).tobytes())
    os.utime(arq, (7_000, 7_000))
    assert picos(arq, n=2) == [0.25, 1.0]
    _wav_bruto(arq, array.array("h", [4000] * 2400 + [1000] * 4800).tobytes())
    os.utime(arq, (7_000, 7_000))
    assert picos(arq, n=2)[0] == 1.0


# --- catálogo: coleção, escape e tocador ---

def test_selo_do_cadastro_nos_cartoes(painel, root):
    html = painel.get("/painel/clientes", auth=OK).text
    assert "aprovado (legado)" in html  # Orna: sem aprovacoes.json e sem _pendente
    novo = root / "clientes" / "italia-no-box"
    (novo / "marca").mkdir(parents=True)
    (novo / "cliente.json").write_text(json.dumps({"nome": "Itália no Box", "template": {"arquivo": "template/template.json"}}))
    (novo / "marca" / "marca.json").write_text(json.dumps({"_pendente": ["logo: x"]}))
    assert re.search(r"Itália no Box</h3>.*?selo-pendente\">pendente", painel.get("/painel/clientes", auth=OK).text, re.DOTALL)
    (novo / "aprovacoes.json").write_text("{}")
    (novo / "cliente.json").write_text(json.dumps({"nome": "Itália no Box", "template": {"arquivo": "t.json", "status": "alterado"}}))
    assert "selo-alterado\">alterado" in painel.get("/painel/clientes", auth=OK).text
    # o .selo genérico do painel vem depois no CSS: as cores do selo precisam de especificidade maior (.selo.selo-x)
    css = painel.get("/painel/clientes", auth=OK).text
    for st in ("pendente", "aprovado", "alterado"):
        assert f".selo.selo-{st}{{" in css, st


def test_origem_da_voz_pelo_campo_e_pela_descricao_antiga():
    from studio_api.painel.vozes import origem_da_voz, voz_visivel
    assert origem_da_voz({"origem": "clonada", "descricao": "qualquer"}) == "clonada"
    assert origem_da_voz({"origem": "desenhada"}) == "desenhada"
    assert origem_da_voz({"descricao": "Voz desenhada (OmniVoice, semente 1): feminina"}) == "desenhada"
    assert origem_da_voz({"descricao": "x | Consentimento declarado via cubo-studio em 2026"}) == "clonada"
    assert origem_da_voz({"descricao": "Voz importada de outro lugar"}) is None
    assert origem_da_voz({"origem": "outra"}) is None
    assert not voz_visivel({}) and voz_visivel({"origem": "clonada"})


def test_clone_aparece_com_o_selo_clone(painel, root):
    html = painel.get("/painel/vozes", auth=OK).text
    assert "Pessoa" in html and "clone" in html          # compartilhadas/pessoa é clone antigo (consentimento)
    assert painel.get("/painel/voz/cubo/david.wav", auth=OK).status_code == 200
