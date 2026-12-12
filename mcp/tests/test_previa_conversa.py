"""Tarefa 1: a prévia toca na conversa (link inline com Range) e a folha de quadros aparece como imagem."""
import base64
import json

from conftest import HOST

JPG = b"\xff\xd8\xff\xe0" + b"q" * 100


def _json(r):
    return json.loads(r["content"][0]["text"])


def _url_local(url: str) -> str:
    return url.split("cubosuite.com.br", 1)[1]


def _link_previa(s, central, dados=b"0123456789"):
    r = _json(s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel.mov"}))
    central.arquivos[f"trabalho/{r['job_id']}/saida/arquivos/previa.mp4"] = dados
    return _url_local(r["previa"]["url"])


def test_link_abre_inline_com_tipo_de_video_e_aceita_faixas(montar, central):
    http, s = montar()
    s.iniciar()
    url = _link_previa(s, central)
    r = http.get(url, headers={"Host": HOST})
    assert r.status_code == 200 and r.content == b"0123456789"
    assert r.headers["content-disposition"].startswith("inline") and r.headers["accept-ranges"] == "bytes"
    assert r.headers["content-type"].startswith("video/mp4")


def test_faixa_devolve_206_com_content_range(montar, central):
    http, s = montar()
    s.iniciar()
    url = _link_previa(s, central)
    for faixa, corpo, intervalo in (("bytes=2-5", b"2345", "2-5"), ("bytes=7-", b"789", "7-9"),
                                    ("bytes=-3", b"789", "7-9"), ("bytes=8-99", b"89", "8-9")):
        r = http.get(url, headers={"Host": HOST, "Range": faixa})
        assert r.status_code == 206 and r.content == corpo, faixa
        assert r.headers["content-range"] == f"bytes {intervalo}/10" and r.headers["content-length"] == str(len(corpo))


def test_faixa_invalida_416(montar, central):
    http, s = montar()
    s.iniciar()
    url = _link_previa(s, central)
    for faixa in ("bytes=10-", "bytes=-0"):  # faixa impossível para este arquivo
        r = http.get(url, headers={"Host": HOST, "Range": faixa})
        assert r.status_code == 416 and r.headers["content-range"] == "bytes */10", faixa


def test_faixa_malformada_ou_multipla_e_ignorada_200(montar, central):
    # RFC 9110 §14.2: Range que o servidor não entende (sintaxe inválida, várias faixas) é ignorado: arquivo inteiro
    http, s = montar()
    s.iniciar()
    url = _link_previa(s, central)
    central.range_nativo = True  # nem chega à central: ela responderia 400 a algo malformado
    for faixa in ("bytes=5-2", "bytes=abc", "bytes=0-1,4-5", "items=0-3", "bytes="):
        r = http.get(url, headers={"Host": HOST, "Range": faixa})
        assert r.status_code == 200 and r.content == b"0123456789", faixa


def test_central_que_ja_responde_206_e_repassada(montar, central):
    http, s = montar()
    s.iniciar()
    url = _link_previa(s, central)
    central.range_nativo = True
    r = http.get(url, headers={"Host": HOST, "Range": "bytes=1-3"})
    assert r.status_code == 206 and r.content == b"123" and r.headers["content-range"] == "bytes 1-3/10"


def test_produzir_mostra_a_folha_e_a_frase_pronta(montar, central, cfg):
    central.folha = JPG
    central.produzir = {**central.produzir, "folha": ".tmp/folha-1.jpg"}
    _, s = montar()
    s.iniciar()
    r = s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel.mov"})
    corpo = _json(r)
    img = next(c for c in r["content"] if c["type"] == "image")
    assert img["mimeType"] == "image/jpeg" and base64.b64decode(img["data"]) == JPG
    assert corpo["para_o_usuario"] == f"Prévia pronta: {corpo['previa']['url']} (vale {cfg.link_horas} h)"


def test_folha_grande_ou_ausente_nao_vira_imagem(montar, central):
    central.folha = b"\xff\xd8" + b"x" * (700 * 1024)
    _, s = montar()
    s.iniciar()
    r = s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel.mov"})
    assert not any(c["type"] == "image" for c in r["content"]) and _json(r)["previa"]
    central.folha = None
    r = s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel.mov"})
    assert not any(c["type"] == "image" for c in r["content"])


def test_previa_avulsa_e_resultado_video_tambem_mostram_a_folha(montar, central):
    central.folha = JPG
    central.resultado_extra = {"folha": "folha-1.jpg"}
    _, s = montar()
    s.iniciar()
    r = s.chamar("video", {"comando": "previa", "cliente": "acme", "projeto": "reel-1"})
    assert any(c["type"] == "image" for c in r["content"])
    assert _json(r)["para_o_usuario"].startswith("Prévia pronta: https://")
    r = s.chamar("resultado_video", {"job_id": _json(r)["job_id"]})
    assert any(c["type"] == "image" for c in r["content"])


def test_arquivo_grande_passa_pelo_link_em_streaming(montar, central):
    # a central não tem teto no GET do token do MCP: o mp4 final (acima de max_arquivo_mb) abre pelo link
    http, s = montar()
    s.iniciar()
    url = _link_previa(s, central, b"0123456789" * (300 * 1024))
    r = http.get(url, headers={"Host": HOST})
    assert r.status_code == 200 and len(r.content) == 3_072_000
    r = http.get(url, headers={"Host": HOST, "Range": "bytes=10-14"})
    assert r.status_code == 206 and r.content == b"01234"


def test_link_nao_manda_baixar_pelo_painel():
    import inspect
    from studio_mcp import servidor
    assert "baixe pelo painel" not in inspect.getsource(servidor) and "ARQUIVO_GRANDE" not in inspect.getsource(servidor)
