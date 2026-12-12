"""Google Fonts: licença conferida no repositório google/fonts (OFL/Apache) e o .woff2 latino de cada face (rede falsa)."""
import pytest

from studio_api.erros import ApiErro
from studio_api.fontes_google import FACES, faces, licenca, slug, url_css, woff2_latino

CSS = """/* latin-ext */
@font-face { font-family: 'Lexend'; src: url(https://fonts.gstatic.com/s/lexend/v1/ext.woff2) format('woff2'); }
/* latin */
@font-face { font-family: 'Lexend'; src: url(https://fonts.gstatic.com/s/lexend/v1/latin.woff2) format('woff2'); }"""


def rede(paginas):
    pedidos = []

    def baixar_texto(url, limite, ua=None):
        pedidos.append(url)
        if url not in paginas:
            raise ApiErro(400, "DOWNLOAD_FALHOU", "o link respondeu HTTP 404")
        return paginas[url].encode()
    return baixar_texto, pedidos


def test_slug_igual_ao_do_motor():
    assert slug("Source Sans 3") == "source-sans-3" and slug("Lexend") == "lexend"


def test_licenca_ofl_apache_e_recusada():
    ofl = "https://raw.githubusercontent.com/google/fonts/main/ofl/lexend/METADATA.pb"
    apache = "https://raw.githubusercontent.com/google/fonts/main/apache/roboto/METADATA.pb"
    b, _ = rede({ofl: 'name: "Lexend"\nlicense: "OFL"', apache: 'name: "Roboto"\nlicense: "APACHE2"'})
    assert licenca(b, "Lexend") == "OFL" and licenca(b, "Roboto") == "Apache-2.0"
    with pytest.raises(ApiErro) as e:
        licenca(b, "Ubuntu")
    assert e.value.codigo == "FONTE_NAO_LIVRE"


def test_woff2_latino_e_host_fechado():
    assert woff2_latino(CSS) == "https://fonts.gstatic.com/s/lexend/v1/latin.woff2"
    assert woff2_latino(CSS.replace("fonts.gstatic.com", "evil.com")) is None
    assert woff2_latino("/* cyrillic */ @font-face{src:url(https://fonts.gstatic.com/x.woff2)}") is None


def test_faces_pula_peso_que_nao_existe():
    paginas = {url_css("Lexend", p, e): CSS for p, e in FACES if p != 800}
    b, pedidos = rede(paginas)
    achadas = faces(b, "Lexend")
    assert [(f["peso"], f["estilo"]) for f in achadas] == [(p, e) for p, e in FACES if p != 800]
    assert achadas[0]["arquivo"] == "lexend-latin-400-normal.woff2"
    assert len(pedidos) == len(FACES)
