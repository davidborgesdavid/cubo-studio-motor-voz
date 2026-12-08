"""Cliente do serviço `desenhista` (OmniVoice BR-PT), do mesmo compose do motor-voz."""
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
    def listar_vozes(self) -> list[dict[str, Any]]: ...
    def criar_voz(self, nome: str, referencia: Path, texto_referencia: str, descricao: str,
                  idioma: str, cliente: str = "compartilhadas") -> dict[str, Any]: ...
    def falar(self, voz: str, texto: str, idioma: str, semente: int, velocidade: float | None,
              destino: Path, voz_id: str | None = None, cliente: str | None = None) -> None: ...
    def descarregar(self) -> None: ...
    def saude(self, timeout_s: float | None = None) -> dict[str, Any]: ...


class ClienteDesenhista:
    """Cliente real (httpx). `url` vem de `DESENHISTA_URL` (ex.: http://desenhista:8100)."""

    def __init__(self, url: str, timeout_s: float = 1800.0, transporte: httpx.BaseTransport | None = None):
        # timeout longo: o primeiro pedido baixa o modelo (~2,5 GB) e falas longas são geradas em pedaços.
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

    def listar_vozes(self) -> list[dict[str, Any]]:
        return self._pedir("GET", "/vozes").json()["vozes"]

    def criar_voz(self, nome: str, referencia: Path, texto_referencia: str, descricao: str,
                  idioma: str, cliente: str = "compartilhadas") -> dict[str, Any]:
        with referencia.open("rb") as arquivo:
            return self._pedir("POST", "/vozes", data={"nome": nome, "texto_referencia": texto_referencia,
                                                       "descricao": descricao, "idioma": idioma,
                                                       "cliente": cliente},
                               files={"audio": (referencia.name, arquivo, "audio/wav")}).json()

    def falar(self, voz: str, texto: str, idioma: str, semente: int, velocidade: float | None,
              destino: Path, voz_id: str | None = None, cliente: str | None = None) -> None:
        """`voz_id` ("grupo/slug", do GET /vozes) diz exatamente qual pasta; `cliente` limita às vozes dele e às
        compartilhadas. O desenhista confere os dois de novo (sem cliente, só compartilhadas)."""
        corpo: dict[str, Any] = {"voz": voz, "texto": texto, "idioma": idioma, "semente": semente}
        if velocidade is not None:
            corpo["velocidade"] = velocidade
        if voz_id is not None:
            corpo["voz_id"] = voz_id
        if cliente is not None:
            corpo["cliente"] = cliente
        destino.write_bytes(self._pedir("POST", "/falar", json=corpo).content)

    def descarregar(self) -> None:
        self._pedir("POST", "/descarregar")

    def saude(self, timeout_s: float | None = None) -> dict[str, Any]:
        """GET /health. Traz `vram_mb`: a VRAM que o desenhista segura agora."""
        extra = {"timeout": timeout_s} if timeout_s is not None else {}
        return self._pedir("GET", "/health", **extra).json()
