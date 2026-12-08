"""Cliente da API HTTP do Voicebox (jamiepine/voicebox, v0.5.0).

Só os endpoints que o motor-voz usa. Referência: `backend/routes/*.py` da tag v0.5.0.
O cliente é injetável: os testes usam um falso com a mesma interface (`ClienteVoiceboxBase`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

import httpx


class ErroVoicebox(Exception):
    """O Voicebox respondeu com erro HTTP. `status` é o código HTTP; `detalhe` é o `detail` do FastAPI."""

    def __init__(self, status: int, detalhe: str):
        super().__init__(f"Voicebox HTTP {status}: {detalhe}")
        self.status = status
        self.detalhe = detalhe


class VoiceboxIndisponivel(Exception):
    """Não foi possível falar com o Voicebox (conexão recusada, DNS, tempo esgotado)."""


class ModeloBaixando(Exception):
    """O Voicebox respondeu 202: o modelo (ex.: Whisper) está sendo baixado; tente de novo depois.

    `modelo` é o nome da tarefa de download no Voicebox (ex.: "whisper-base"), quando ele informa.
    """

    def __init__(self, mensagem: str, modelo: str | None = None):
        super().__init__(mensagem)
        self.modelo = modelo


class ClienteVoiceboxBase(Protocol):
    def saude(self, timeout_s: float | None = None) -> dict[str, Any]: ...
    def listar_perfis(self) -> list[dict[str, Any]]: ...
    def criar_perfil(self, dados: dict[str, Any]) -> dict[str, Any]: ...
    def apagar_perfil(self, perfil_id: str) -> None: ...
    def adicionar_amostra(self, perfil_id: str, audio: Path, transcricao: str) -> dict[str, Any]: ...
    def transcrever(self, audio: Path, idioma: str | None, modelo: str | None = None) -> str: ...
    def gerar(self, pedido: dict[str, Any]) -> dict[str, Any]: ...
    def geracao(self, geracao_id: str) -> dict[str, Any]: ...
    def cancelar(self, geracao_id: str) -> None: ...
    def baixar_audio(self, geracao_id: str, destino: Path) -> None: ...
    def tarefas_ativas(self) -> dict[str, Any]: ...
    def modelos(self) -> list[dict[str, Any]]: ...
    def descarregar_modelo(self, nome: str) -> None: ...


def _detalhe(resposta: httpx.Response) -> str:
    try:
        corpo = resposta.json()
    except ValueError:
        return resposta.text[:500]
    detalhe = corpo.get("detail", corpo) if isinstance(corpo, dict) else corpo
    if isinstance(detalhe, dict):
        return str(detalhe.get("message") or detalhe)
    return str(detalhe)


def _modelo_baixando(resposta: httpx.Response) -> str | None:
    try:
        corpo = resposta.json()
    except ValueError:
        return None
    detalhe = corpo.get("detail") if isinstance(corpo, dict) else None
    return detalhe.get("model_name") if isinstance(detalhe, dict) else None


class ClienteVoicebox:
    """Cliente real (httpx, síncrono). `url` vem de `VOICEBOX_URL` (ex.: http://voicebox:17493)."""

    def __init__(self, url: str, timeout_s: float = 120.0, transporte: httpx.BaseTransport | None = None):
        self._http = httpx.Client(base_url=url.rstrip("/"), timeout=timeout_s, transport=transporte)

    def _pedir(self, metodo: str, caminho: str, **kwargs: Any) -> httpx.Response:
        try:
            resposta = self._http.request(metodo, caminho, **kwargs)
        except httpx.TransportError as erro:
            raise VoiceboxIndisponivel(f"{type(erro).__name__}: {erro}") from erro
        if resposta.status_code >= 400:
            raise ErroVoicebox(resposta.status_code, _detalhe(resposta))
        return resposta

    def saude(self, timeout_s: float | None = None) -> dict[str, Any]:
        """GET /health. Traz `vram_used_mb` (torch.cuda.memory_allocated do Voicebox: os modelos carregados)."""
        extra = {"timeout": timeout_s} if timeout_s is not None else {}
        return self._pedir("GET", "/health", **extra).json()

    def listar_perfis(self) -> list[dict[str, Any]]:
        return self._pedir("GET", "/profiles").json()

    def criar_perfil(self, dados: dict[str, Any]) -> dict[str, Any]:
        return self._pedir("POST", "/profiles", json=dados).json()

    def apagar_perfil(self, perfil_id: str) -> None:
        self._pedir("DELETE", f"/profiles/{perfil_id}")

    def adicionar_amostra(self, perfil_id: str, audio: Path, transcricao: str) -> dict[str, Any]:
        with audio.open("rb") as arquivo:
            return self._pedir("POST", f"/profiles/{perfil_id}/samples",
                               files={"file": (audio.name, arquivo)},
                               data={"reference_text": transcricao}).json()

    def transcrever(self, audio: Path, idioma: str | None, modelo: str | None = None) -> str:
        dados = {"language": idioma} if idioma else {}
        if modelo:
            dados["model"] = modelo
        with audio.open("rb") as arquivo:
            resposta = self._pedir("POST", "/transcribe", files={"file": (audio.name, arquivo)}, data=dados)
        if resposta.status_code == 202:  # Whisper ainda baixando (o Voicebox devolve 202 via HTTPException)
            raise ModeloBaixando(_detalhe(resposta), _modelo_baixando(resposta))
        return resposta.json()["text"]

    def gerar(self, pedido: dict[str, Any]) -> dict[str, Any]:
        return self._pedir("POST", "/generate", json=pedido).json()

    def geracao(self, geracao_id: str) -> dict[str, Any]:
        return self._pedir("GET", f"/history/{geracao_id}").json()

    def cancelar(self, geracao_id: str) -> None:
        self._pedir("POST", f"/generate/{geracao_id}/cancel")

    def baixar_audio(self, geracao_id: str, destino: Path) -> None:
        try:
            with self._http.stream("GET", f"/audio/{geracao_id}") as resposta:
                if resposta.status_code >= 400:
                    resposta.read()
                    raise ErroVoicebox(resposta.status_code, _detalhe(resposta))
                with destino.open("wb") as arquivo:
                    for pedaco in resposta.iter_bytes():
                        arquivo.write(pedaco)
        except httpx.TransportError as erro:
            raise VoiceboxIndisponivel(f"{type(erro).__name__}: {erro}") from erro

    def tarefas_ativas(self) -> dict[str, Any]:
        return self._pedir("GET", "/tasks/active").json()

    def modelos(self) -> list[dict[str, Any]]:
        return self._pedir("GET", "/models/status").json()["models"]

    def descarregar_modelo(self, nome: str) -> None:
        self._pedir("POST", f"/models/{nome}/unload")
