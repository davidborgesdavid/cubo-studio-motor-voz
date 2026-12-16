"""Cliente da ElevenLabs para a narração dos comerciais.

Só este módulo conhece a chave. Nada do que a API devolve (corpo de erro, texto) vai para mensagem, log ou
exceção encadeada: as mensagens são próprias e os erros saem com `from None`.
"""
import base64
import logging
import re
from dataclasses import dataclass, field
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
_CHAVE_VALIDA = re.compile(r"[\x21-\x7e]+")
_VOZ_ID = re.compile(r"[A-Za-z0-9]{10,40}")
MARCAS_DE_SALDO = ("quota_exceeded", "insufficient_credits")

for _nome in ("httpx", "httpcore"):
    logging.getLogger(_nome).setLevel(logging.WARNING)


@dataclass(frozen=True)
class Fala:
    audio: bytes = field(repr=False)
    alinhamento: dict[str, list] = field(repr=False)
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
    if s in (400, 404, 422):
        return ErroEleven("ENTRADA_INVALIDA", "A ElevenLabs recusou o pedido.", "nao")
    return ErroEleven("VOZ_INCERTA", "A resposta da ElevenLabs não veio inteira; pode ter sido cobrado.", "talvez")


class Eleven:
    def __init__(self, chave: SecretStr, transporte: httpx.BaseTransport | None = None) -> None:
        self._chave = SecretStr(chave.get_secret_value().strip())
        self._transporte = transporte

    def __repr__(self) -> str:
        return "Eleven()"

    def _chave_valida(self) -> bool:
        return bool(_CHAVE_VALIDA.fullmatch(self._chave.get_secret_value()))

    def _pedir(self, metodo: str, caminho: str, tempo: float, saldo: bool = False, **kw: Any) -> httpx.Response:
        """Um pedido; devolve a resposta qualquer que seja o status. Falha de rede vira ErroEleven.

        O erro é levantado fora do `except`, para não guardar a requisição (chave e roteiro) em `__context__`."""
        if not self._chave_valida():
            raise ErroEleven("CHAVE_RECUSADA", "A chave da ElevenLabs não é válida.", "nao")
        erro: ErroEleven | None = None
        resp: httpx.Response | None = None
        try:
            with httpx.Client(transport=self._transporte, trust_env=False, follow_redirects=False,
                              timeout=tempo) as c:
                resp = c.request(metodo, BASE + caminho, headers={"xi-api-key": self._chave.get_secret_value()}, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.LocalProtocolError):
            erro = (ErroEleven("SALDO_INDISPONIVEL", "Não deu para ler o saldo da ElevenLabs.", "nao") if saldo
                    else ErroEleven("VOZ_OCUPADA", "Não deu para conectar à ElevenLabs.", "nao"))
        except Exception:
            erro = (ErroEleven("SALDO_INDISPONIVEL", "Não deu para ler o saldo da ElevenLabs.", "nao") if saldo
                    else ErroEleven("VOZ_INCERTA", "A conexão com a ElevenLabs caiu depois do envio; "
                                                   "pode ter sido cobrado.", "talvez"))
        if erro:
            raise erro from None
        assert resp is not None
        return resp

    def falar(self, texto: str, voz_id: str, modelo: str) -> Fala:
        resp = self._pedir("POST", f"/v1/text-to-speech/{voz_id}/with-timestamps",
                           TEMPO_FALAR_S, params={"output_format": "mp3_44100_128"},
                           json={"text": texto, "model_id": modelo, "language_code": "pt"})
        if resp.status_code != 200:
            raise _erro_de_status(resp)
        incerto = ErroEleven("VOZ_INCERTA", "A ElevenLabs respondeu sem áudio ou sem tempos; "
                                            "pode ter sido cobrado.", "talvez")
        corpo: Any = None
        audio = b""
        try:
            corpo = resp.json()
            audio = base64.b64decode(corpo.get("audio_base64") or "", validate=True)
        except Exception:
            corpo = None
        alinh = corpo.get("alignment") if isinstance(corpo, dict) else None
        if not audio or not isinstance(alinh, dict) or not alinh:
            raise incerto
        hid = corpo.get("history_item_id")
        return Fala(audio, alinh, _inteiro(resp.headers.get("character-cost")),
                    hid if isinstance(hid, str) else None)

    def saldo(self) -> Saldo:
        resp = self._pedir("GET", "/v1/user/subscription", TEMPO_CURTO_S, saldo=True)
        if resp.status_code in (401, 403):
            raise ErroEleven("CHAVE_RECUSADA", "A ElevenLabs recusou a chave ou a permissão.", "nao")
        indisponivel = ErroEleven("SALDO_INDISPONIVEL", "Não deu para ler o saldo da ElevenLabs.", "nao")
        resultado: Saldo | None = None
        if resp.status_code == 200:
            try:
                d = resp.json()
                limite = int(d["character_limit"])
                restante = limite - int(d["character_count"])
                unix = d.get("next_character_count_reset_unix")
                renova = datetime.fromtimestamp(int(unix), FUSO).isoformat() if unix else None
                resultado = Saldo(restante, limite, renova)
            except Exception:
                resultado = None
        if resultado is None:
            raise indisponivel
        return resultado

    def conferir_voz(self, voz_id: str) -> bool:
        """Se a voz existe e está na conta (GET /v1/voices/{id}). Só leitura, não gasta. A chave precisa da
        permissão de ler vozes; sem ela, CHAVE_RECUSADA."""
        if not isinstance(voz_id, str) or not _VOZ_ID.fullmatch(voz_id):
            return False
        resp: httpx.Response | None = None
        try:
            resp = self._pedir("GET", f"/v1/voices/{voz_id}", TEMPO_CURTO_S)
        except ErroEleven as e:
            if e.codigo == "CHAVE_RECUSADA":
                raise
        if resp is not None and resp.status_code == 200:
            return True
        if resp is not None and resp.status_code in (400, 404, 422):
            return False
        if resp is not None and resp.status_code in (401, 403):
            raise ErroEleven("CHAVE_RECUSADA", "A ElevenLabs recusou a chave ou a permissão.", "nao")
        raise ErroEleven("VOZ_OCUPADA", "Não deu para consultar a voz na ElevenLabs agora.", "nao")

    def procurar(self, texto: str, voz_id: str, modelo: str, desde: int, usados: set[str],
                 ate: int | None = None) -> Fala | None:
        """Acha no histórico uma voz já gerada com este texto, de `desde` até antes de `ate` (depois de uma resposta
        perdida). Só leitura. Chave sem permissão é CHAVE_RECUSADA; qualquer outra falha é None."""
        params = {"voice_id": voz_id, "model_id": modelo, "source": "TTS", "date_after_unix": str(desde),
                  "page_size": "100"}
        if ate is not None:
            params["date_before_unix"] = str(ate)
        recusada = False
        try:
            resp = self._pedir("GET", "/v1/history", TEMPO_CURTO_S, params=params)
            recusada = resp.status_code in (401, 403)
            if resp.status_code == 200:
                for item in resp.json().get("history", []):
                    hid = item.get("history_item_id")
                    if item.get("text") != texto or not isinstance(hid, str) or hid in usados:
                        continue
                    quando = item.get("date_unix")
                    if ate is not None and isinstance(quando, int) and not desde <= quando < ate:
                        continue
                    alinh = _alinhamento_do_historico(item.get("alignments"))
                    if alinh is None:
                        continue
                    custo = item["character_count_change_to"] - item["character_count_change_from"]
                    audio = self._pedir("GET", f"/v1/history/{hid}/audio", TEMPO_FALAR_S)
                    if audio.status_code == 200 and audio.content:
                        return Fala(audio.content, alinh, int(custo), hid)
                    recusada = audio.status_code in (401, 403)
                    break
        except Exception:
            return None
        if recusada:
            raise ErroEleven("CHAVE_RECUSADA", "A ElevenLabs recusou a leitura do histórico.", "nao")
        return None


def _inteiro(valor: str | None) -> int | None:
    try:
        return int(valor) if valor is not None else None
    except ValueError:
        return None


def _alinhamento_do_historico(alignments: Any) -> dict[str, list] | None:
    """No histórico: {"alignment": {...}, "normalized_alignment": {...}}, opcional e anulável."""
    if not isinstance(alignments, dict):
        return None
    al = alignments.get("alignment")
    if not isinstance(al, dict):
        return None
    listas = [al.get(k) for k in ("characters", "character_start_times_seconds", "character_end_times_seconds")]
    if not all(isinstance(x, list) and x for x in listas) or len({len(x) for x in listas}) != 1:
        return None
    return al
