"""Acentos: toda resposta de texto ou JSON sai com charset=utf-8 (o Hermes lia "Ã©" no lugar de "é").

Cliente HTTP que não acha charset em text/* decodifica como ISO-8859-1 (o requests faz isso). O Streamable HTTP do SDK
responde text/event-stream sem charset; as rotas próprias respondiam application/json sem charset.
"""
import re

import pytest

from conftest import HOST, TOKEN_HERMES


def _texto(r) -> str:
    """Decodifica como um cliente HTTP comum: pelo charset do Content-Type; sem charset em text/*, ISO-8859-1."""
    tipo = r.headers.get("content-type", "")
    m = re.search(r"charset=([\w-]+)", tipo, re.IGNORECASE)
    assert m and m.group(1).lower() == "utf-8", f"sem charset=utf-8: {tipo!r}"
    return r.content.decode(m.group(1))


def test_ferramenta_pelo_streamable_http_sai_com_charset(montar):
    http, s = montar()
    s.iniciar()
    cab = {**s.base, "mcp-session-id": s.sessao} if s.sessao else dict(s.base)
    r = http.post("/mcp", headers=cab, json={"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {
        "name": "enviar_arquivo",
        "arguments": {"cliente": "acme", "nome": "a.mov", "tipo": "errado", "tamanho": 1, "sha256": "a" * 64}}})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "vídeo/áudio gravado" in _texto(r)


def test_inicio_da_sessao_sai_com_charset(montar):
    http, s = montar()
    r = s.pedir("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "teste", "version": "0"}})
    assert "prévia" in _texto(r)


@pytest.mark.parametrize("metodo,caminho,corpo,status,trecho", [
    ("PUT", "/e/curto/0", b"x", 404, "envio não encontrado"),
    ("PUT", f"/e/{'z' * 32}/0", b"x", 404, "envio não encontrado"),  # erro repassado da central
    ("POST", f"/e/{'z' * 32}/concluir", b"", 404, "envio não encontrado"),
    ("GET", "/a/invalido/x.mp3", b"", 404, "link inválido"),
    ("GET", "/hermes", b"", 200, "prévia"),
    ("POST", "/mcp", b"{}", 401, "inválido"),  # sem token
])
def test_rotas_proprias_saem_com_charset(montar, metodo, caminho, corpo, status, trecho):
    http, _ = montar()
    r = http.request(metodo, caminho, content=corpo, headers={"Host": HOST})
    assert r.status_code == status
    assert trecho in _texto(r)


def test_parte_grande_sai_com_charset(montar, monkeypatch):
    import studio_mcp.servidor as srv
    http, _ = montar()
    monkeypatch.setattr(srv, "PARTE_MAX_BYTES", 5)
    r = http.put(f"/e/{'z' * 32}/0", content=b"123456", headers={"Host": HOST})
    assert r.status_code == 413 and "máximo" in _texto(r)


def test_saude_sai_com_charset(montar):
    http, _ = montar(TOKEN_HERMES)
    r = http.get("/saude", headers={"Host": HOST})
    assert _texto(r) and r.json() == {"ok": True}


def test_nao_mexe_em_charset_que_ja_veio_nem_em_binario():
    from studio_mcp.servidor import com_charset
    assert com_charset(b"text/markdown; charset=utf-8") == b"text/markdown; charset=utf-8"
    assert com_charset(b"text/plain; charset=iso-8859-1") == b"text/plain; charset=iso-8859-1"
    assert com_charset(b"audio/mpeg") == b"audio/mpeg"
    assert com_charset(b"application/octet-stream") == b"application/octet-stream"
    assert com_charset(b"application/json") == b"application/json; charset=utf-8"
    assert com_charset(b"application/problem+json") == b"application/problem+json; charset=utf-8"
    assert com_charset(b"text/event-stream") == b"text/event-stream; charset=utf-8"
