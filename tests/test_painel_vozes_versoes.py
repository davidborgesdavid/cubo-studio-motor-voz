"""Referência de cada versão da voz OmniVoice (laboratório) e a referência da versão ativa no catálogo."""
import json

from test_painel import OK, painel  # noqa: F401  (fixture com compartilhadas/doce, referencia.wav = b"RIFF")


def _versoes(root):
    v = root / "vozes-omni" / "compartilhadas" / "doce"
    raiz = json.loads((v / "voz.json").read_text())
    (v / "voz.json").write_text(json.dumps({**raiz, "ativa": "v2", "ultima_versao": 2}))
    for n in ("v1", "v2"):
        (v / "versoes" / n).mkdir(parents=True)
        (v / "versoes" / n / "referencia.wav").write_bytes(b"RIFF" + n.encode())
        (v / "versoes" / n / "voz.json").write_text(json.dumps({"versao": n, "origem": "desenhada"}))
    return v


def test_toca_cada_versao(painel, root):  # noqa: F811
    _versoes(root)
    assert painel.get("/painel/voz/compartilhadas/doce/versao/v1.wav", auth=OK).content == b"RIFFv1"
    assert painel.get("/painel/voz/compartilhadas/doce/versao/v2.wav", auth=OK).content == b"RIFFv2"
    assert painel.get("/painel/voz/compartilhadas/doce/versao/v3.wav", auth=OK).status_code == 404


def test_voz_sem_versoes_e_a_v1_da_raiz(painel):  # noqa: F811
    assert painel.get("/painel/voz/compartilhadas/doce/versao/v1.wav", auth=OK).content == b"RIFF"
    assert painel.get("/painel/voz/compartilhadas/doce/versao/v2.wav", auth=OK).status_code == 404


def test_referencia_do_catalogo_e_a_da_versao_ativa(painel, root):  # noqa: F811
    _versoes(root)
    assert painel.get("/painel/voz/compartilhadas/doce.wav", auth=OK).content == b"RIFFv2"


def test_ativa_nula_ou_sumida_toca_a_mais_nova_como_o_motor(painel, root):  # noqa: F811
    """`ativa` nula, sumida ou inválida com versoes/ válida: o motor fala a mais nova (desenhista/vozes.py, ativa());
    o catálogo toca a mesma."""
    v = _versoes(root)
    for ativa in (None, "v9", 3):
        raiz = json.loads((v / "voz.json").read_text())
        (v / "voz.json").write_text(json.dumps({**raiz, "ativa": ativa}))
        r = painel.get("/painel/voz/compartilhadas/doce.wav", auth=OK)
        assert r.status_code == 200 and r.content == b"RIFFv2", ativa


def test_sem_versoes_validas_toca_a_raiz(painel, root):  # noqa: F811
    v = root / "vozes-omni" / "compartilhadas" / "doce"
    (v / "versoes" / "v1").mkdir(parents=True)                       # sobra sem referencia.wav: não conta
    (v / "versoes" / "v1" / "voz.json").write_text(json.dumps({"origem": "clonada"}))
    assert painel.get("/painel/voz/compartilhadas/doce.wav", auth=OK).content == b"RIFF"
    html = painel.get("/painel/vozes", auth=OK).text
    inicio = html.index('<tr data-voz="compartilhadas/doce"')
    assert "clone" not in html[inicio:html.index("</tr>", inicio)]


def _v2_clonada(root, ativa="v2"):
    v = _versoes(root)
    (v / "versoes" / "v1" / "voz.json").write_text(json.dumps({"versao": "v1", "origem": "desenhada"}))
    (v / "versoes" / "v2" / "voz.json").write_text(json.dumps({"versao": "v2", "origem": "clonada"}))
    raiz = json.loads((v / "voz.json").read_text())
    (v / "voz.json").write_text(json.dumps({**raiz, "ativa": ativa}))
    return v


def test_selo_clone_pela_versao_ativa(painel, root):  # noqa: F811
    """Voz desenhada na raiz (v1) com a v2 clonada ativa: no painel aparece com o selo "clone" e toca a v2."""
    _v2_clonada(root)
    html = painel.get("/painel/vozes", auth=OK).text
    inicio = html.index('<tr data-voz="compartilhadas/doce"')
    assert '<td class="desc">clone' in html[inicio:html.index("</tr>", inicio)]
    assert painel.get("/painel/voz/compartilhadas/doce.wav", auth=OK).content == b"RIFFv2"


def test_nomes_desenhados_olham_a_versao_ativa(painel, root):  # noqa: F811
    from studio_api.painel.vozes import _CACHE_NOMES, nomes_desenhados, nomes_visiveis
    vozes = root / "vozes-omni"
    _v2_clonada(root)
    _CACHE_NOMES.clear()
    assert "doce" not in nomes_desenhados(vozes) and "doce" in nomes_visiveis(vozes)
    _v2_clonada_v1 = json.loads((vozes / "compartilhadas" / "doce" / "voz.json").read_text())
    (vozes / "compartilhadas" / "doce" / "voz.json").write_text(json.dumps({**_v2_clonada_v1, "ativa": "v1"}))
    _CACHE_NOMES.clear()
    assert "doce" in nomes_desenhados(vozes)


def test_versao_com_quebra_de_linha_nao_casa():
    from studio_api.painel.vozes import VERSAO
    assert VERSAO.match("v1" + chr(10)) is None and VERSAO.match("v12")


def test_versao_invalida_voz_estranha_e_sem_senha(painel, root):  # noqa: F811
    for url in ["/painel/voz/compartilhadas/doce/versao/v0.wav", "/painel/voz/compartilhadas/doce/versao/v1.mp3",
                "/painel/voz/compartilhadas/naoexiste/versao/v1.wav", "/painel/voz/Comp/doce/versao/v1.wav"]:
        assert painel.get(url, auth=OK).status_code == 404, url
    assert painel.get("/painel/voz/compartilhadas/doce/versao/v1.wav").status_code == 401
