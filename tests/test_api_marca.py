"""Rotas /marca: o site é lido (sugestão, nada gravado) e as fontes do Google viram envios trazer (videos-receber)."""
import hashlib

import pytest
from falsos import MotorFalso, cap

from studio_api import app as app_mod
from studio_api import envios as E
from studio_api.erros import ApiErro
from studio_api.fontes_google import FACES, url_css

TOKEN_MCP = "m" * 40
MCP = {"Authorization": f"Bearer {TOKEN_MCP}"}
WOFF = b"wOF2" + b"\x00" * 60
SITE = "https://italianobox.com.br/"
HTML = '<html><head><meta name="theme-color" content="#C8102E"><link rel="stylesheet" href="/s.css"></head></html>'
CSS_FONTE = "/* latin */ @font-face { src: url(https://fonts.gstatic.com/s/lexend/latin.woff2) format('woff2'); }"
LEXEND = {"quem": "hermes-david", "cliente": "italia-no-box", "familia": "Lexend"}


@pytest.fixture
def api(montar, root, monkeypatch):
    monkeypatch.setattr(E, "disco", lambda pasta: (10**9, 0))
    (root / "clientes" / "italia-no-box").mkdir(parents=True)
    (root / "clientes" / "italia-no-box" / "cliente.json").write_text("{}")
    paginas = {SITE: HTML, "https://italianobox.com.br/s.css": "body{background:#ffffff;color:#1a1a1a}",
               "https://raw.githubusercontent.com/google/fonts/main/ofl/lexend/METADATA.pb": 'name: "Lexend"',
               **{url_css("Lexend", p, e): CSS_FONTE for p, e in FACES[:2]}}
    textos, baixados, limites, prazos = [], [], [], []
    relogio = {"t": 0.0, "passo": 0.0}  # prazo da rota: cada leitura "demora" passo segundos
    monkeypatch.setattr(app_mod, "agora_prazo", lambda: relogio["t"])

    def baixar_texto(url, limite, ua=None, max_s=None):
        textos.append(url)
        prazos.append(max_s)
        relogio["t"] += relogio["passo"]
        if "interno" in url:
            raise ApiErro(400, "URL_PROIBIDA", "aponta para endereço interno")
        if url not in paginas:
            raise ApiErro(400, "DOWNLOAD_FALHOU", "o link respondeu HTTP 404")
        return paginas[url].encode()

    def baixador(url, destino, limite):
        baixados.append(url)
        limites.append(limite)
        destino.write_bytes(WOFF)
        return len(WOFF), hashlib.sha256(WOFF).hexdigest()
    motor = MotorFalso("motor-videos", "http://motor-videos:8000", [cap("videos-receber", pesada=False)])
    # max_leves=10: o motor falso aceita os 6 videos-receber (com 2, os outros ficam "juntado" e são tentados de
    # novo na próxima consulta, o comportamento de sempre dos envios)
    c, _ = montar(motor, token_mcp=TOKEN_MCP, baixador=baixador, baixar_texto=baixar_texto, max_leves=10)
    return c, textos, baixados, root, paginas, limites, prazos, relogio


def test_site_sugere_sem_gravar(api):
    c, textos, _, root, *_ = api
    r = c.post("/marca/site", headers=MCP, json={"quem": "hermes-david", "cliente": "italia-no-box", "url": SITE})
    assert r.status_code == 200, r.text
    assert r.json()["cores"] == {"primaria": "#C8102E", "fundo": "#FFFFFF", "texto": "#1A1A1A"}
    assert textos == [SITE, "https://italianobox.com.br/s.css"]
    assert sorted(p.name for p in (root / "clientes" / "italia-no-box").iterdir()) == ["cliente.json"]


@pytest.mark.parametrize("url,codigo", [("http://italianobox.com.br/", "ENTRADA_INVALIDA"),
                                        ("https://interno.local/", "URL_PROIBIDA")])
def test_site_recusa_http_e_interno(api, url, codigo):
    c, *_ = api
    r = c.post("/marca/site", headers=MCP, json={"quem": "hermes-david", "cliente": "italia-no-box", "url": url})
    assert r.json()["codigo"] == codigo


def test_fontes_google_vira_envios_trazer(api):
    c, _, baixados, _, _, limites, *_ = api
    r = c.post("/marca/fontes-google", headers=MCP, json=LEXEND)
    assert r.status_code == 202, r.text
    corpo = r.json()
    assert corpo["licenca"] == "OFL" and corpo["origem"] == "Google Fonts"
    assert [e["arquivo"] for e in corpo["envios"]] == ["lexend-latin-400-normal.woff2", "lexend-latin-500-normal.woff2"]
    assert baixados == ["https://fonts.gstatic.com/s/lexend/latin.woff2"] * 2
    assert limites == [2 * 1024 * 1024] * 2  # limite próprio do .woff2, não os 50 MB da marca


def test_fontes_google_seis_faces_nao_esbarram_no_limite_de_envios_abertos(api):
    """As 6 faces viram 6 envios que ficam "recebendo" (o motor falso não conclui): nenhum 429 ENVIOS_ABERTOS."""
    c, _, baixados, _, paginas, *_ = api
    paginas.update({url_css("Lexend", p, e): CSS_FONTE for p, e in FACES})
    r = c.post("/marca/fontes-google", headers=MCP, json=LEXEND)
    assert r.status_code == 202, r.text
    envios = r.json()["envios"]
    assert len(envios) == len(FACES) == 6 and len(baixados) == 6
    assert {e["estado"] for e in envios} == {"recebendo"}
    # com envios abertos do mesmo quem, um segundo pedido de fontes é recusado antes de baixar qualquer coisa
    r = c.post("/marca/fontes-google", headers=MCP, json=LEXEND)
    assert r.status_code == 409 and r.json()["codigo"] == "ENVIOS_ABERTOS", r.text
    assert len(baixados) == 6


def test_fontes_google_recusa_com_envio_aberto_e_nao_mexe_no_limite_dos_envios(api):
    c, _, baixados, *_ = api
    corpo = {"quem": "hermes-david", "cliente": "italia-no-box", "nome": "Logo.png", "tipo": "marca",
             "tamanho": 10, "sha256": "0" * 64}
    assert c.post("/envios", headers=MCP, json=corpo).status_code == 201
    r = c.post("/marca/fontes-google", headers=MCP, json=LEXEND)
    assert r.status_code == 409 and r.json()["codigo"] == "ENVIOS_ABERTOS"
    assert "aberto" in r.json()["mensagem"] and baixados == []
    # o limite de 2 envios abertos dos envios comuns continua valendo
    assert c.post("/envios", headers=MCP, json=corpo).status_code == 201
    assert c.post("/envios", headers=MCP, json=corpo).json()["codigo"] == "ENVIOS_ABERTOS"


def test_fonte_nao_livre_ou_cliente_alheio(api):
    c, *_ = api
    r = c.post("/marca/fontes-google", headers=MCP, json={**LEXEND, "familia": "Paga Pro"})
    assert r.json()["codigo"] == "FONTE_NAO_LIVRE"
    r = c.post("/marca/fontes-google", headers=MCP, json={**LEXEND, "cliente": "nao-existe"})
    assert r.status_code == 404


def test_cada_leitura_tem_teto_e_o_prazo_da_rota(api):
    """Página até 30 s, CSS/METADATA até 10 s, e a rota inteira até 60 s (o restante vai a cada leitura)."""
    c, _, _, _, _, _, prazos, _ = api
    c.post("/marca/site", headers=MCP, json={"quem": "hermes-david", "cliente": "italia-no-box", "url": SITE})
    assert prazos == [30.0, 10.0]
    prazos.clear()
    assert c.post("/marca/fontes-google", headers=MCP, json=LEXEND).status_code == 202
    assert prazos and set(prazos) == {10.0}


def test_site_passa_o_restante_do_prazo(api):
    c, _, _, _, _, _, prazos, relogio = api
    relogio["passo"] = 55.0  # a página levou 55 s: sobram 5 s para a folha de estilo
    r = c.post("/marca/site", headers=MCP, json={"quem": "hermes-david", "cliente": "italia-no-box", "url": SITE})
    assert r.status_code == 200 and prazos == [30.0, 5.0]


def test_fontes_passam_do_prazo_e_nada_e_criado(api):
    c, _, baixados, _, _, _, prazos, relogio = api
    relogio["passo"] = 25.0  # licença em 0 s, faces em 25 e 50 s; a 3ª leitura (75 s) já passou dos 60 s
    r = c.post("/marca/fontes-google", headers=MCP, json=LEXEND)
    assert r.status_code == 408 and r.json()["codigo"] == "DOWNLOAD_LENTO", r.text
    assert prazos == [10.0, 10.0, 10.0] and baixados == []
