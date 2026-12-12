"""Sugestão de marca pelo site: cores e fontes lidas do HTML/CSS (fixture local, sem rede)."""
import pytest

from studio_api.marca_site import cores_do_css, folhas_de_estilo, fontes_do_css, sugerir

HTML = """<!doctype html><html><head><meta name="theme-color" content="#C8102E">
<link rel="stylesheet" href="/css/site.css"><link rel="stylesheet" href="http://inseguro.com/x.css">
<link href="https://fonts.googleapis.com/css2?family=Lexend:wght@400;700&family=Source+Sans+3&display=swap" rel="stylesheet">
<style>body{background:#FFFFFF;color:#1a1a1a;font-family:"Source Sans 3",sans-serif}</style></head><body></body></html>"""
CSS = "h1{font-family:'Lexend',system-ui;color:#c8102e}.btn{background:#c8102e}.rodape{background:rgb(0,140,69)}"


def test_cores_e_fontes_do_css():
    cores = cores_do_css(CSS + "a{color:#fff}")
    assert cores["#C8102E"] == 2 and cores["#008C45"] == 1 and cores["#FFFFFF"] == 1
    assert fontes_do_css(CSS + "p{font-family:Arial, sans-serif}") == ["Lexend", "Arial"]


def test_folhas_de_estilo_so_https_e_no_maximo_3():
    assert folhas_de_estilo(HTML, "https://italianobox.com.br/") == ["https://italianobox.com.br/css/site.css"]


def test_sugerir_primaria_fundo_texto_e_google_fonts():
    s = sugerir(HTML, [CSS])
    assert s["cores"] == {"primaria": "#C8102E", "fundo": "#FFFFFF", "texto": "#1A1A1A"}
    assert s["google_fonts"] == ["Lexend", "Source Sans 3"]
    assert s["fontes"][:2] == ["Source Sans 3", "Lexend"]
    assert "#008C45" in s["paleta"]


def test_site_sem_nada_sugere_neutro():
    s = sugerir("<html></html>", [])
    assert s["cores"] == {"primaria": None, "fundo": "#FFFFFF", "texto": "#111111"} and s["fontes"] == []


def test_theme_color_curto_vira_6_digitos():
    s = sugerir('<html><head><meta name="theme-color" content="#abc"></head></html>', [])
    assert s["cores"]["primaria"] == "#AABBCC"


def _rapido(funcao, *args):
    import time
    inicio = time.perf_counter()
    funcao(*args)
    return time.perf_counter() - inicio


@pytest.mark.parametrize("ruim", ["body{" * 200_000, "<link " * 200_000, "<meta " * 200_000,
                                  "body{color:" * 100_000, 'font-family:"' * 100_000, "a{" + "x" * 2_000_000])
def test_site_hostil_nao_trava_a_central(ruim):
    """Regex com custo quadrático trava a central inteira (GIL): HTML/CSS hostil tem de passar em < 1 s."""
    assert _rapido(sugerir, ruim, [ruim]) < 1.0
    assert _rapido(folhas_de_estilo, ruim, "https://x.com.br/") < 1.0
