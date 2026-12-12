"""Links de download assinados (HMAC), sem estado: valem após reinício e expiram sozinhos."""
from __future__ import annotations

import base64
import hashlib
import hmac
import time


def _b64(dados: bytes) -> str:
    return base64.urlsafe_b64encode(dados).decode().rstrip("=")


def _de_b64(texto: str) -> bytes:
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def assinar(segredo: str, caminho: str, horas: int, agora: float | None = None) -> str:
    expira = int((agora or time.time()) + horas * 3600)
    corpo = f"{caminho}|{expira}".encode()
    assinatura = hmac.new(segredo.encode(), corpo, hashlib.sha256).digest()
    return f"{_b64(corpo)}.{_b64(assinatura)}"


def verificar(segredo: str, token: str, agora: float | None = None) -> str | None:
    """Devolve o caminho (relativo à raiz do estúdio) se o token é válido e não expirou."""
    try:
        corpo_b64, assinatura_b64 = token.split(".", 1)
        corpo = _de_b64(corpo_b64)
        esperada = hmac.new(segredo.encode(), corpo, hashlib.sha256).digest()
        if not hmac.compare_digest(esperada, _de_b64(assinatura_b64)):
            return None
        caminho, expira = corpo.decode().rsplit("|", 1)
    except (ValueError, UnicodeDecodeError):
        return None
    if int(expira) < (agora or time.time()):
        return None
    return caminho


def url_assinada(segredo: str, url_publica: str, caminho: str, horas: int) -> str:
    """URL pública /a/<token>/<nome> do arquivo `caminho` (relativo à raiz do estúdio)."""
    nome = caminho.rsplit("/", 1)[-1]
    return f"{url_publica.rstrip('/')}/a/{assinar(segredo, caminho, horas)}/{nome}"


def caminho_versao(cliente: str, projeto: str, versao: str, tipo: str | None = None) -> str:
    """Onde a central guarda uma versão: entregas/ (entrega) ou .tmp/ (prévia; sem tipo, pelo nome previa*)."""
    previa = tipo == "previa" or (tipo is None and versao.startswith("previa"))
    return f"clientes/{cliente}/projetos/{projeto}/{'.tmp' if previa else 'entregas'}/{versao}"
