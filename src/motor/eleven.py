"""Cliente da ElevenLabs para a narração dos comerciais.

Só este módulo conhece a chave. Nada do que a API devolve (corpo de erro, texto) vai para mensagem, log ou
exceção encadeada: as mensagens são próprias e os erros saem com `from None`.
"""
import base64
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from pydantic import SecretStr

# Endereço fixo: nenhuma variável de ambiente o troca (a chave não pode ir para outro servidor).
BASE = "https://api.elevenlabs.io"
FUSO = ZoneInfo("America/Sao_Paulo")
TEMPO_FALAR_S = 180.0
TEMPO_CURTO_S = 10.0
MARCAS_DE_SALDO = ("quota_exceeded", "insufficient_credits")

for _nome in ("httpx", "httpcore"):
    logging.getLogger(_nome).setLevel(logging.WARNING)


@dataclass(frozen=True)
class Fala:
    audio: bytes
    alinhamento: dict[str, list]
    custo: int | None
    historico_id: str | None


@dataclass(frozen=True)
class Saldo:
    restante: int
    limite: int
    renova_em: str | None  # ISO 8601, America/Sao_Paulo


class ErroEleven(Exception):
    """Falha da ElevenLabs. `cobrado` diz se pode ter gastado crédito: "nao" (certeza) ou "talvez"."""

    def __init__(self, codigo: str, mensagem: str, cobrado: Literal["nao", "talvez"]):
        super().__init__(mensagem)
        self.codigo = codigo
        self.mensagem = mensagem
        self.cobrado = cobrado


def _erro_de_status(resp: httpx.Response) -> ErroEleven:
    s = resp.status_code
    if s in (400, 401):
        # O corpo só é examinado, nunca repassado.
        corpo = resp.text
        if any(m in corpo for m in MARCAS_DE_SALDO):
            return ErroEleven("SALDO_INSUFICIENTE", "A ElevenLabs recusou por falta de créditos.", "nao")
    if s in (401, 403):
        return ErroEleven("CHAVE_RECUSADA", "A ElevenLabs recusou a chave ou a permissão.", "nao")
    if s == 402:
        return ErroEleven("SALDO_INSUFICIENTE", "A ElevenLabs recusou por falta de créditos.", "nao")
    if s == 429:
        return ErroEleven("VOZ_OCUPADA", "A ElevenLabs está ocupada; tente de novo.", "nao")
    if s in (400, 422):
        return ErroEleven("ENTRADA_INVALIDA", "A ElevenLabs recusou o pedido.", "nao")
    return ErroEleven("VOZ_INCERTA", "A resposta da ElevenLabs não veio inteira; pode ter sido cobrado.", "talvez")


class Eleven:
    def __init__(self, chave: SecretStr, transporte: httpx.BaseTransport | None = None) -> None:
        self._chave = chave
        self._transporte = transporte

    def __repr__(self) -> str:
        return "Eleven()"

    def _pedir(self, metodo: str, caminho: str, tempo: float, **kw: Any) -> httpx.Response:
        """Um pedido; devolve a resposta qualquer que seja o status. Falha de rede vira ErroEleven."""
        try:
            with httpx.Client(transport=self._transporte, trust_env=False, follow_redirects=False,
                              timeout=tempo) as c:
                return c.request(metodo, BASE + caminho,
                                 headers={"xi-api-key": self._chave.get_secret_value()}, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            raise ErroEleven("VOZ_OCUPADA", "Não deu para conectar à ElevenLabs.", "nao") from None
        except Exception:
            raise ErroEleven("VOZ_INCERTA", "A conexão com a ElevenLabs caiu depois do envio; "
                                            "pode ter sido cobrado.", "talvez") from None

    def falar(self, texto: str, voz_id: str, modelo: str) -> Fala:
        resp = self._pedir("POST", f"/v1/text-to-speech/{voz_id}/with-timestamps",
                           TEMPO_FALAR_S, params={"output_format": "mp3_44100_128"},
                           json={"text": texto, "model_id": modelo, "language_code": "pt"})
        if resp.status_code != 200:
            raise _erro_de_status(resp) from None
        incerto = ErroEleven("VOZ_INCERTA", "A ElevenLabs respondeu sem áudio ou sem tempos; "
                                            "pode ter sido cobrado.", "talvez")
        try:
            corpo = resp.json()
            audio = base64.b64decode(corpo.get("audio_base64") or "", validate=True)
            alinh = corpo.get("alignment")
        except Exception:
            raise incerto from None
        if not audio or not isinstance(alinh, dict) or not alinh:
            raise incerto from None
        hid = corpo.get("history_item_id")
        return Fala(audio, alinh, _inteiro(resp.headers.get("character-cost")),
                    hid if isinstance(hid, str) else None)

    def saldo(self) -> Saldo:
        resp = self._pedir("GET", "/v1/user/subscription", TEMPO_CURTO_S)
        if resp.status_code in (401, 403):
            raise ErroEleven("CHAVE_RECUSADA", "A ElevenLabs recusou a chave ou a permissão.", "nao") from None
        indisponivel = ErroEleven("SALDO_INDISPONIVEL", "Não deu para ler o saldo da ElevenLabs.", "nao")
        if resp.status_code != 200:
            raise indisponivel from None
        try:
            d = resp.json()
            limite = int(d["character_limit"])
            restante = limite - int(d["character_count"])
            unix = d.get("next_character_count_reset_unix")
            renova = datetime.fromtimestamp(int(unix), FUSO).isoformat() if unix else None
        except Exception:
            raise indisponivel from None
        return Saldo(restante, limite, renova)

    def procurar(self, texto: str, voz_id: str, modelo: str, desde: int, usados: set[str]) -> Fala | None:
        """Acha no histórico uma voz já gerada com este texto (depois de uma resposta perdida). Só leitura."""
        try:
            resp = self._pedir("GET", "/v1/history", TEMPO_CURTO_S, params={
                "voice_id": voz_id, "model_id": modelo, "source": "TTS",
                "date_after_unix": str(desde), "page_size": "100"})
            if resp.status_code != 200:
                return None
            for item in resp.json().get("history", []):
                hid = item.get("history_item_id")
                if item.get("text") != texto or not isinstance(hid, str) or hid in usados:
                    continue
                alinh = item.get("alignments")
                if not isinstance(alinh, dict) or not alinh:
                    continue
                custo = item["character_count_change_to"] - item["character_count_change_from"]
                audio = self._pedir("GET", f"/v1/history/{hid}/audio", TEMPO_FALAR_S)
                if audio.status_code != 200 or not audio.content:
                    return None
                return Fala(audio.content, alinh, int(custo), hid)
        except Exception:
            return None
        return None


def _inteiro(valor: str | None) -> int | None:
    try:
        return int(valor) if valor is not None else None
    except ValueError:
        return None
