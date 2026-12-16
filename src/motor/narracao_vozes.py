"""Vozes da narração: ElevenLabs por lista curada (vozes.json no volume) e OmniVoice da biblioteca, sem cadastro.

Identificador (`voz`): o slug do cadastro para ElevenLabs (ex.: `elvis`); `omnivoice:<grupo>/<slug>` para OmniVoice.
Cada voz tem dono: `compartilhadas` (todas as marcas) ou uma marca. Voz de outra marca é recusada como inválida,
com a lista das que a marca pode usar. Nada do que chega (o nome pedido) volta na mensagem.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from motor.base import ErroDeJob

log = logging.getLogger(__name__)

ELEVEN = "elevenlabs"
OMNIVOICE = "omnivoice"
PREFIXO_OMNI = "omnivoice:"
COMPARTILHADAS = "compartilhadas"
MODELO_PADRAO = "eleven_v3"
MODELOS_ELEVEN = ("eleven_v3", "eleven_multilingual_v2", "eleven_flash_v2_5", "eleven_turbo_v2_5")
CLIENTE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,49}")  # o mesmo de voz.CLIENTE_RE; sempre com fullmatch
RESERVADOS = frozenset({"vozes"})  # /narracao/vozes é rota, não marca
VOICE_ID_RE = re.compile(r"[A-Za-z0-9]{10,40}")
OMNI_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,49}/[a-z0-9]+(?:-[a-z0-9]+)*")  # o mesmo de voz.VOZ_ID_RE
MAX_NOME = 60
# A voz da tabela fixa de antes: o mesmo voice_id e modelo, então a chave do cache das vozes guardadas não muda.
ELVIS = {"slug": "elvis", "nome": "Elvis", "motor": ELEVEN, "voice_id": "zNEsdgTUa3ndwKry8Xcq",
         "modelo": "eleven_v3", "dono": COMPARTILHADAS, "criada_em": None}
# A frase padrão da biblioteca (desenhista/servidor.py FRASE_AMOSTRA): todas as vozes se comparam de ouvido.
FRASE_AMOSTRA = ("Olá. Essa é a minha voz, criada pelo Cubo Studio. Uma ferramenta de criação de conteúdo, capaz de "
                 "produzir vozes. Isso aqui é um teste. E aí, o que achou? Clique no link, e confira as nossas "
                 "novidades e promoções. Comenta, eu quero, que eu te mando o link agora!")
AVISO_OMNIVOICE = "Voz OmniVoice: pesos CC-BY-NC (uso interno). Usar em peça publicada é decisão do David."
_CAMPOS = {"slug", "nome", "voice_id", "modelo", "dono"}


def cliente_valido(cliente: object) -> bool:
    return isinstance(cliente, str) and CLIENTE_RE.fullmatch(cliente) is not None and cliente not in RESERVADOS


def slug(nome: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-")[:40].strip("-")


class VozInvalida(ErroDeJob):
    """Voz desconhecida ou de outra marca. Leva as vozes que a marca pode usar."""

    def __init__(self, mensagem: str, vozes: list[str]):
        super().__init__("VOZ_INVALIDA", mensagem)
        self.vozes = vozes


@dataclass(frozen=True)
class VozNarracao:
    voz: str  # identificador: slug ou omnivoice:<grupo>/<slug>
    nome: str
    motor: str  # elevenlabs | omnivoice
    dono: str
    voz_id: str  # ElevenLabs: voice_id; OmniVoice: "omnivoice:<grupo>/<slug>" (só entra na chave do cache)
    modelo: str  # ElevenLabs: o modelo; OmniVoice: "omnivoice-<versão ativa>" (versão nova = fala nova)
    amostra_url: str | None = None  # caminho a partir da raiz do estúdio; a central transforma em link
    omni_id: str | None = None
    versao: str | None = None

    def na_cena(self) -> dict[str, Any]:
        """O que o orçamento guarda em cada cena: a voz e a referência que gera a fala."""
        dados: dict[str, Any] = {"voz": self.voz, "motor": self.motor, "voz_id": self.voz_id, "modelo": self.modelo}
        if self.motor == OMNIVOICE:
            dados.update(omni_id=self.omni_id, versao=self.versao)
        return dados

    def publica(self) -> dict[str, Any]:
        return {"voz": self.voz, "nome": self.nome, "motor": self.motor, "dono": self.dono,
                **({"amostra_url": self.amostra_url} if self.amostra_url else {})}


def da_biblioteca(v: dict[str, Any]) -> VozNarracao | None:
    """Uma voz do GET /vozes do desenhista; None se faltar o voz_id (desenhista antigo)."""
    omni_id = v.get("voz_id")
    if not isinstance(omni_id, str) or OMNI_ID_RE.fullmatch(omni_id) is None:
        return None
    versao = v["ativa"] if isinstance(v.get("ativa"), str) else "v1"
    amostra = v.get("amostra")
    return VozNarracao(voz=PREFIXO_OMNI + omni_id, nome=str(v.get("nome") or omni_id), motor=OMNIVOICE,
                       dono=str(v.get("cliente") or COMPARTILHADAS), voz_id=PREFIXO_OMNI + omni_id,
                       modelo=f"{OMNIVOICE}-{versao}",
                       amostra_url=f"vozes-omni/{amostra}" if isinstance(amostra, str) else None,
                       omni_id=omni_id, versao=versao)


def permitida(voz: VozNarracao, cliente: str | None) -> bool:
    return voz.dono == COMPARTILHADAS or (cliente is not None and voz.dono == cliente)


class CadastroVozes:
    """vozes.json no volume da narração: só as ElevenLabs. As amostras ficam em amostras/<slug>.mp3."""

    def __init__(self, pasta: Path, gravar_json: Callable[[Path, dict], None],
                 gravar_bytes: Callable[[Path, bytes], None], acrescentar: Callable[[Path, dict], None]) -> None:
        self.arquivo = pasta / "vozes.json"
        self.amostras = pasta / "amostras"
        self._gravar_json = gravar_json
        self._gravar_bytes = gravar_bytes
        self._acrescentar = acrescentar

    def garantir(self) -> None:
        """Na subida: sem o arquivo, cria com a Elvis (a voz da tabela fixa de antes). Não mexe num que já existe."""
        self.amostras.mkdir(exist_ok=True)
        if not self.arquivo.exists():
            self._gravar_json(self.arquivo, {"vozes": [dict(ELVIS)]})

    def _registros(self) -> list[dict]:
        try:
            regs = json.loads(self.arquivo.read_bytes())["vozes"]
            if not all(isinstance(r, dict) and _CAMPOS <= r.keys() for r in regs):
                raise ValueError
            return regs
        except FileNotFoundError:
            return [dict(ELVIS)]
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            log.error("narração: o cadastro de vozes está ilegível")
        raise ErroDeJob("NARRACAO_FALHOU", "O cadastro de vozes da narração está ilegível no servidor. Avise quem "
                                           "cuida do servidor.")

    def _da_eleven(self, r: dict) -> VozNarracao:
        tem = (self.amostras / f"{r['slug']}.mp3").is_file()
        return VozNarracao(voz=r["slug"], nome=r["nome"], motor=ELEVEN, dono=r["dono"], voz_id=r["voice_id"],
                           modelo=r["modelo"], amostra_url=f"narracao/amostras/{r['slug']}.mp3" if tem else None)

    def eleven(self) -> list[VozNarracao]:
        return [self._da_eleven(r) for r in self._registros()]

    def por_slug(self, s: str) -> VozNarracao:
        return next(v for v in self.eleven() if v.voz == s)

    def disponiveis(self, cliente: str | None, omni: list[dict]) -> list[VozNarracao]:
        """As vozes que a marca pode usar: ElevenLabs do cadastro e OmniVoice da biblioteca. Sem marca: só as
        compartilhadas."""
        todas = self.eleven() + [v for v in map(da_biblioteca, omni) if v is not None]
        return [v for v in todas if permitida(v, cliente)]

    def resolver(self, voz: str, cliente: str, listar_omni: Callable[[], list[dict]]) -> VozNarracao:
        """A voz pedida, se a marca pode usá-la. A biblioteca OmniVoice só é consultada para `omnivoice:`."""
        omni = listar_omni() if voz.startswith(PREFIXO_OMNI) else None
        candidatas = self.eleven() + [v for v in map(da_biblioteca, omni or []) if v is not None]
        achada = next((v for v in candidatas if v.voz == voz and permitida(v, cliente)), None)
        if achada is not None:
            return achada
        try:
            validas = [v.voz for v in self.disponiveis(cliente, omni if omni is not None else listar_omni())]
        except ErroDeJob:  # a biblioteca fora do ar não impede de dizer quais ElevenLabs valem
            validas = [v.voz for v in self.disponiveis(cliente, [])]
        raise VozInvalida(f"Voz inválida para esta marca. Válidas: {', '.join(validas)}.", validas)
