"""Cliente do serviço `desenhista` (Qwen3-TTS VoiceDesign), do mesmo compose do motor-voz."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

import httpx


class ErroDesenhista(Exception):
    """O desenhista respondeu com erro HTTP."""

    def __init__(self, status: int, detalhe: str):
        super().__init__(f"HTTP {status}: {detalhe}")
        self.status = status
        self.detalhe = detalhe


class DesenhistaIndisponivel(Exception):
    """O desenhista não respondeu (fora do ar, rede)."""


class ClienteDesenhistaBase(Protocol):
    def desenhar(self, descricao: str, texto: str, idioma: str, semente: int, destino: Path) -> None: ...
    def descarregar(self) -> None: ...


class ClienteDesenhista:
    """Cliente real (httpx). `url` vem de `DESENHISTA_URL` (ex.: http://desenhista:8100)."""

    def __init__(self, url: str, timeout_s: float = 1800.0, transporte: httpx.BaseTransport | None = None):
        # timeout longo: o primeiro pedido baixa o modelo (~4 GB) para o cache de pesos.
        self._http = httpx.Client(base_url=url.rstrip("/"), timeout=timeout_s, transport=transporte)

    def _pedir(self, metodo: str, caminho: str, **kwargs: Any) -> httpx.Response:
        try:
            resposta = self._http.request(metodo, caminho, **kwargs)
        except httpx.TransportError as erro:
            raise DesenhistaIndisponivel(f"{type(erro).__name__}: {erro}") from erro
        if resposta.status_code >= 400:
            try:
                detalhe = str(resposta.json().get("detail"))
            except ValueError:
                detalhe = resposta.text[:500]
            raise ErroDesenhista(resposta.status_code, detalhe)
        return resposta

    def desenhar(self, descricao: str, texto: str, idioma: str, semente: int, destino: Path) -> None:
        resposta = self._pedir("POST", "/desenhar", json={"descricao": descricao, "texto": texto,
                                                           "idioma": idioma, "semente": semente})
        destino.write_bytes(resposta.content)

    def descarregar(self) -> None:
        self._pedir("POST", "/descarregar")
