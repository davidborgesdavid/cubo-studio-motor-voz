"""Vozes da narração: ElevenLabs por lista curada (vozes.json no volume) e OmniVoice da biblioteca, sem cadastro.

Identificador (`voz`): o slug do cadastro para ElevenLabs (ex.: `elvis`); `omnivoice:<grupo>/<slug>` para OmniVoice.
Cada voz tem dono: `compartilhadas` (todas as marcas) ou uma marca. Voz de outra marca é recusada como inválida,
com a lista das que a marca pode usar. Nada do que chega (o nome pedido) volta na mensagem.
"""
from __future__ import annotations

import json
import logging
import re
import threading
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
VERSAO_RE = re.compile(r"v\d+")
SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_CAMPOS = {"slug", "nome", "motor", "voice_id", "modelo", "dono"}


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
    versao = v.get("ativa")
    if not isinstance(versao, str) or VERSAO_RE.fullmatch(versao) is None:
        return None
    amostra = v.get("amostra")
    return VozNarracao(voz=PREFIXO_OMNI + omni_id, nome=str(v.get("nome") or omni_id), motor=OMNIVOICE,
                       dono=omni_id.split("/")[0], voz_id=PREFIXO_OMNI + omni_id,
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
        # Reentrante: a Tarefa 9 segura a trava no ciclo achar -> amostra -> gravar, e `gravar` a pede de novo.
        self.trava = threading.RLock()

    def garantir(self) -> None:
        """Na subida: sem o arquivo, cria com a Elvis (a voz da tabela fixa de antes). Não mexe num que já existe."""
        self.amostras.mkdir(parents=True, exist_ok=True)
        if not self.arquivo.exists():
            self._gravar_json(self.arquivo, {"vozes": [dict(ELVIS)]})

    @staticmethod
    def _registro_valido(r: object) -> bool:
        if not isinstance(r, dict) or not _CAMPOS <= r.keys():
            return False
        if not all(isinstance(r[c], str) for c in _CAMPOS):
            return False
        return (SLUG_RE.fullmatch(r["slug"]) is not None and r["motor"] == ELEVEN and bool(r["nome"])
                and bool(r["modelo"]) and VOICE_ID_RE.fullmatch(r["voice_id"]) is not None
                and (r["dono"] == COMPARTILHADAS or cliente_valido(r["dono"])))

    def _registros(self, estrito: bool = False) -> list[dict]:
        """Os registros do cadastro. Arquivo ilegível: a leitura segue só com a Elvis (a narração de antes nunca
        falha por causa dele); `estrito` (cadastrar) recusa, para não sobrescrever o arquivo e perder os cadastros."""
        try:
            regs = json.loads(self.arquivo.read_bytes())["vozes"]
            if not isinstance(regs, list) or not all(self._registro_valido(r) for r in regs):
                raise ValueError
            if len({r["slug"] for r in regs}) != len(regs):
                raise ValueError
            if not any(r["slug"] == ELVIS["slug"] for r in regs):
                regs = [dict(ELVIS), *regs]  # a Elvis nunca some (as cenas guardadas dependem dela)
            return regs
        except FileNotFoundError:
            return [dict(ELVIS)]
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            log.error("narração: o cadastro de vozes está ilegível; seguindo só com a Elvis")
        if not estrito:
            return [dict(ELVIS)]
        raise ErroDeJob("NARRACAO_FALHOU", "O cadastro de vozes da narração está ilegível no servidor. Avise quem "
                                           "cuida do servidor.")

    def _da_eleven(self, r: dict) -> VozNarracao:
        tem = (self.amostras / f"{r['slug']}.mp3").is_file()
        return VozNarracao(voz=r["slug"], nome=r["nome"], motor=ELEVEN, dono=r["dono"], voz_id=r["voice_id"],
                           modelo=r["modelo"], amostra_url=f"narracao/amostras/{r['slug']}.mp3" if tem else None)

    def eleven(self) -> list[VozNarracao]:
        return [self._da_eleven(r) for r in self._registros()]

    def por_slug(self, s: str) -> VozNarracao:
        vozes = self.eleven()
        achada = next((v for v in vozes if v.voz == s), None)
        if achada is None:
            validas = [v.voz for v in vozes]
            raise VozInvalida(_mensagem(validas), validas)
        return achada

    @staticmethod
    def _filtrar(eleven: list[VozNarracao], cliente: str | None, omni: list[dict]) -> list[VozNarracao]:
        todas = eleven + [v for v in map(da_biblioteca, omni) if v is not None]
        return [v for v in todas if permitida(v, cliente)]

    def disponiveis(self, cliente: str | None, omni: list[dict]) -> list[VozNarracao]:
        """As vozes que a marca pode usar: ElevenLabs do cadastro e OmniVoice da biblioteca. Sem marca: só as
        compartilhadas."""
        return self._filtrar(self.eleven(), cliente, omni)

    def resolver(self, voz: object, cliente: str, listar_omni: Callable[[], list[dict]]) -> VozNarracao:
        """A voz pedida, se a marca pode usá-la. A biblioteca OmniVoice só é consultada para `omnivoice:`."""
        eleven = self.eleven()  # o arquivo é lido uma vez por pedido
        omni: list[dict] | None = None
        if isinstance(voz, str) and voz.startswith(PREFIXO_OMNI):
            omni = listar_omni()
            achada = next((v for v in self._filtrar([], cliente, omni) if v.voz == voz), None)
        else:
            achada = next((v for v in self._filtrar(eleven, cliente, []) if v.voz == voz), None)
        if achada is not None:
            return achada
        try:
            validas = [v.voz for v in self._filtrar(eleven, cliente, omni if omni is not None else listar_omni())]
        except ErroDeJob:  # a biblioteca fora do ar não impede de dizer quais ElevenLabs valem
            validas = [v.voz for v in self._filtrar(eleven, cliente, [])]
        raise VozInvalida(_mensagem(validas), validas)

    def achar(self, voice_id: str, nome: str, dono: str, modelo: str) -> dict | None:
        """Confere o pedido de cadastro. Devolve o registro se já existe um igual (repetir é seguro); None se é novo."""
        if not isinstance(voice_id, str) or VOICE_ID_RE.fullmatch(voice_id) is None:
            raise ErroDeJob("ENTRADA_INVALIDA", "voice_id inválido (letras e números, como aparece na ElevenLabs).")
        if modelo not in MODELOS_ELEVEN:
            raise ErroDeJob("ENTRADA_INVALIDA", f"Modelo inválido. Aceitos: {', '.join(MODELOS_ELEVEN)}.")
        if dono != COMPARTILHADAS and not cliente_valido(dono):
            raise ErroDeJob("ENTRADA_INVALIDA", "Dono inválido: `compartilhadas` ou o identificador de uma marca.")
        nome = nome.strip() if isinstance(nome, str) else ""
        s = slug(nome)
        if not 1 <= len(nome) <= MAX_NOME or not s:
            raise ErroDeJob("ENTRADA_INVALIDA", f"Nome inválido (de 1 a {MAX_NOME} caracteres, com letras ou números).")
        for r in self._registros(estrito=True):
            igual = (r["voice_id"], r["modelo"], r["dono"]) == (voice_id, modelo, dono)
            if r["slug"] == s:
                if igual:
                    return r
                raise ErroDeJob("VOZ_JA_EXISTE", "Já existe uma voz com esse nome; escolha outro nome.")
            if (r["voice_id"], r["modelo"]) == (voice_id, modelo):
                if r["dono"] != dono:  # nada da voz de outra marca volta na mensagem
                    raise ErroDeJob("VOZ_JA_EXISTE", "Este voice_id já está cadastrado por outra marca.")
                raise ErroDeJob("VOZ_JA_EXISTE", f"Este voice_id já está cadastrado como `{r['slug']}` (nome: "
                                                 f"{r['nome']}). Repetir o pedido com o nome {r['nome']} completa "
                                                 "a amostra que faltar, sem cadastrar de novo.")
        return None

    def gravar(self, voice_id: str, nome: str, dono: str, modelo: str, agora: float) -> dict:
        """Grava a voz nova. Relê o cadastro sob a trava: repetir o mesmo pedido devolve o registro que já existe."""
        with self.trava:
            existente = self.achar(voice_id, nome, dono, modelo)
            if existente is not None:
                return existente
            nome = nome.strip()
            registro = {"slug": slug(nome), "nome": nome, "motor": ELEVEN, "voice_id": voice_id, "modelo": modelo,
                        "dono": dono, "criada_em": agora}
            self._gravar_json(self.arquivo, {"vozes": [*self._registros(estrito=True), registro]})
            return registro

    @staticmethod
    def _slug_valido(s: object) -> str:
        if not isinstance(s, str) or SLUG_RE.fullmatch(s) is None:
            raise ErroDeJob("ENTRADA_INVALIDA", "Identificador de voz inválido.")
        return s

    def tem_amostra(self, s: str) -> bool:
        return (self.amostras / f"{self._slug_valido(s)}.mp3").is_file()

    def anotar_gasto_amostra(self, gasto: dict) -> None:
        """Uma linha em amostras/gastos.jsonl (fora da conta dos projetos)."""
        self._acrescentar(self.amostras / "gastos.jsonl", gasto)

    def gravar_amostra(self, s: str, mp3: bytes, gasto: dict) -> None:
        """O gasto primeiro, o áudio depois. Ao contrário, uma queda entre os dois deixaria o mp3 sem a linha, e a
        próxima tentativa (que só olha o mp3) não geraria nem anotaria de novo: o gasto sumiria. Assim, uma queda
        deixa a linha sem o mp3, e a próxima tentativa gera (e paga) outra amostra, com a sua própria linha."""
        caminho = self.amostras / f"{self._slug_valido(s)}.mp3"
        try:
            self.anotar_gasto_amostra(gasto)
        except Exception as e:
            # A amostra já foi paga: sem a linha, o gasto só fica aqui no log (o histórico da ElevenLabs confirma).
            log.error("narração: amostra de %s paga sem a linha de gasto (historico_id %s, %s créditos): %s", s,
                      gasto.get("historico_id"), gasto.get("creditos"), type(e).__name__)
            raise
        self._gravar_bytes(caminho, mp3)

def _mensagem(validas: list[str]) -> str:
    return "Voz inválida para esta marca." + (f" Válidas: {', '.join(validas)}." if validas else "")
