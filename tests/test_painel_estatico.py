"""Estáticos da casca (painel/estatico/): conteúdo dos arquivos e a rota que os serve."""
import re
from pathlib import Path

import pytest

from test_painel import OK, painel  # noqa: F401  (fixture do painel)

PASTA = Path(__file__).resolve().parents[1] / "src" / "studio_api" / "painel" / "estatico"


def ler(nome: str) -> str:
    return (PASTA / nome).read_text(encoding="utf-8")


def test_css_da_casca_so_com_tokens():
    css = ler("casca.css")
    # hex só nos 8 tokens de cor de cliente; o resto vem de tema.py
    assert len(re.findall(r"#[0-9A-Fa-f]{3,6}\b", css)) == 8
    for i in range(8):
        assert re.search(rf"--cli-{i}\s*:", css), i


def test_css_responsivo_e_tabelas_que_rolam():
    css = ler("casca.css")
    assert re.search(r"@media\s*\(\s*max-width\s*:\s*760px\s*\)", css)
    assert ".casca-trilho.aberto" in css and ".casca-barra-cel" in css
    assert re.search(r"\.tabela-rolar\s*\{[^}]*max-width\s*:\s*100%", css)
    assert re.search(r"\.tabela-rolar\s*\{[^}]*overflow-x\s*:\s*auto", css)
    for parte in (".casca-player", ".casca-paleta", ".casca-seletor", ".casca-topo"):
        assert parte in css, parte
    assert re.search(r"visibility\s*:\s*hidden", css)
    assert "http" not in css   # nada de fonte ou imagem de fora


def test_casca_js():
    js = ler("casca.js")
    for parte in ("/painel/busca?q=", "window.studioCasca", "casca-form-cliente", "e.ctrlKey || e.metaKey",
                  "e.key === '/'", "'Escape'", "aria-activedescendant", "aria-expanded", "'Tab'"):
        assert parte in js, parte
    assert "innerHTML" not in js       # resultado da busca entra por textContent, nunca como HTML
    assert "http" not in js


def test_casca_js_reaproveita_o_campo_do_cliente():
    js = ler("casca.js")
    assert re.search(r"querySelector\(\s*'input\[name=cliente\]\[type=hidden\]'\s*\)", js)
    assert js.count("createElement('input')") == 1


def test_casca_js_gaveta_prende_o_tab_e_fecha_ao_alargar():
    js = ler("casca.js")
    assert re.search(r"e\.key\s*===\s*'Tab'\s*&&\s*gavetaAberta\(\)", js)       # Tab preso no trilho
    assert "e.shiftKey" in js and "trilho.contains(" in js
    assert re.search(r"matchMedia\(\s*'\(max-width:\s*760px\)'\s*\)", js)
    assert re.search(r"addEventListener\(\s*'change'", js)                          # passou de 760 px: fecha
    assert re.search(r"!e\.matches\s*&&\s*gavetaAberta\(\)\)\s*menu\(false", js)


def test_player_js():
    js = ler("player.js")
    for parte in ("window.studioPlayer", "data-tocar-url", "data-tocar-titulo", "decodeAudioData",
                  "/^\\/painel\\//", "aria-valuetext", "'ArrowRight'", "casca-com-player", "--onda", "--acento"):
        assert parte in js, parte
    assert "innerHTML" not in js and "http" not in js


def test_player_js_diz_se_esta_tocando():
    assert re.search(r"tocando\s*:\s*function", ler("player.js"))


def test_motores_js_atualiza_as_secoes_sem_atrapalhar():
    js = ler("motores.js")
    for parte in ("data-atualiza-s", "DOMParser", "section.motores-secao", "aria-labelledby", "replaceWith",
                  "credentials: 'same-origin'", "document.hidden"):
        assert parte in js, parte
    assert re.search(r"fetch\(\s*location\.href", js)
    # pausa: player tocando, paleta aberta, seletor aberto; e não troca a seção onde está o foco
    assert re.search(r"studioPlayer\s*&&\s*window\.studioPlayer\.tocando\(\)", js)
    assert re.search(r"#casca-paleta", js) and re.search(r"\.casca-seletor\[open\]", js)
    assert re.search(r"\.contains\(\s*document\.activeElement\s*\)", js)
    assert ".focus(" not in js                                   # nunca rouba o foco
    assert "innerHTML" not in js and "http" not in js


def test_filtros_js():
    js = ler("filtros.js")
    for parte in ("[data-filtros]", "data-filtros", "history.pushState", "'popstate'", "DOMParser",
                  "'X-Painel': 'filtros'", "aria-busy", "replaceState"):
        assert parte in js, parte
    assert "innerHTML" not in js and "http" not in js


@pytest.mark.parametrize("arquivo,tipo", [("casca.js", "text/javascript"), ("player.js", "text/javascript"),
                                          ("motores.js", "text/javascript"),
                                          ("filtros.js", "text/javascript"), ("casca.css", "text/css")])
def test_rota_serve_a_lista_fixa(painel, arquivo, tipo):  # noqa: F811
    r = painel.get(f"/painel/estatico/{arquivo}", auth=OK)
    assert r.status_code == 200 and r.content == (PASTA / arquivo).read_bytes()   # bytes: independe de CRLF
    assert r.headers["content-type"].startswith(tipo)
    assert r.headers["cache-control"] == "private, max-age=300"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" not in r.headers


@pytest.mark.parametrize("arquivo", ["tema.py", "nada.js", "CASCA.JS", "casca.js.map", "estatico", "__init__.py"])
def test_fora_da_lista_e_404_sem_cache(painel, arquivo):  # noqa: F811
    r = painel.get(f"/painel/estatico/{arquivo}", auth=OK)
    assert r.status_code == 404 and r.headers["cache-control"] == "private, no-store"


def test_estatico_pede_senha(painel):  # noqa: F811
    r = painel.get("/painel/estatico/casca.js")
    assert r.status_code == 401 and r.headers["cache-control"] == "private, no-store"


def test_voz_js_e_tags_js_servidos_e_com_as_pecas(painel):  # noqa: F811
    for nome in ("voz.js", "tags.js"):
        r = painel.get(f"/painel/estatico/{nome}", auth=OK)
        assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    js = painel.get("/painel/estatico/voz.js", auth=OK).text
    for parte in ("/painel/voz/catalogo", "/painel/voz/gerar", "/painel/voz/estado", "/painel/historico/",
                  "/painel/voz/pronuncia", "StudioTags.montar", "studioPlayer", "abrirSeletor", "nova_semente",
                  "2000"):
        assert parte in js, parte


def test_voz_js_usar_com_todos_os_clientes_abre_o_seletor():
    js = ler("voz.js")
    # delegado no document: a tabela da biblioteca é trocada pelo filtros.js
    assert re.search(r"closest\(\s*'\[data-escolher-cliente\]'\s*\)", js)


def test_voz_js_sondagem_sem_cadeias_empilhadas():
    js = ler("voz.js")
    assert re.search(r"if \(emVoo\)", js)                           # uma requisição por vez
    assert re.search(r"minha !== rodada", js) and "rodada++" in js  # resposta de rodada velha é ignorada
    assert re.search(r"resp\.status !== 200", js) and "continuar = false" in js   # != 200: falha e para


def test_voz_js_tentar_de_novo_refaz_so_a_linha_e_confirma_as_tags():
    js = ler("voz.js")
    assert "escolhidas = [linha.voz]" not in js                     # não limpa a comparação
    assert "function refazer(linha)" in js and "campos.comparacao = comparacao" in js
    assert re.search(r"comConfirmacao\(ultimoPedido\.texto, \[linha\.voz\], function \(\) \{ refazer\(linha\)", js)


def test_voz_js_id_do_checkbox_pelo_indice():
    js = ler("voz.js")
    assert "cb.id = 'voz-op-' + i;" in js and "v.nome.replace(/[^A-Za-z0-9]/g" not in js
