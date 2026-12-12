"""Tags do roteiro (estúdio de voz, 12/12/2026): o texto com tags é o contrato da capacidade `falar`.

Nenhuma tag chega crua ao modelo:
  - [pausa] e [pausa longa] cortam o texto em trechos; o motor gera cada um e emenda com 0,4 s / 1 s de silêncio (o
    OmniVoice não tem pausa; o autor recomenda gerar por pedaços, issue #63);
  - {termo|pronúncia} vira a pronúncia só ali (como uma regra do cliente, mas pontual);
  - os sons não verbais (SONS) viram o token do OmniVoice, só nas vozes OmniVoice e só os ligados em
    SONS_LIBERADOS; nas interjeições, o roteiro escreve o próprio som ([ôh!], [ãh?], [hmm]), que é o sufixo do token;
  - [animado]…[/animado] e [calmo]…[/calmo] ainda não existem (C.6, depende do laboratório) e saem do texto;
  - qualquer outra coisa entre colchetes (inclusive os tokens crus do OmniVoice e os de sufixo chinês, -wa, -yo,
    -ei, -yi) é tag desconhecida e sai do texto;
  - pronúncia com colchete, chave ou barra no termo ou no falado é recusada e sai do texto (o falado não pode
    injetar tag); com um lado vazio ({SGT|}, {|x}) é inválida e fica o lado escrito, sem as chaves;
  - colchete, chave e barra soltos (tag sem fechar, {a|b|c}…) saem do texto; 【】 e ［］ valem como colchetes;
  - pausas seguidas viram uma só (somadas, até PAUSA_MAXIMA); trecho só com som, sem palavras, sai (o modelo não
    recebe o token sozinho).
Tudo o que sai vira aviso (vai para o fala.json).

Puro: sem rede nem disco. Som e pronúncia viram marcas (palavras como "xqsomrisadaxq") que atravessam a normalização
do falado.py intactas; trocar_marcas() põe o texto final no lugar depois dela.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

PAUSAS = {"pausa": 0.4, "pausa longa": 1.0}
PAUSA_MAXIMA = 3.0  # pausas seguidas somam até aqui
# nome do som -> (como se escreve no roteiro e aparece na paleta, token do OmniVoice)
SONS: dict[str, tuple[str, str]] = {
    "risada": ("risada", "[laughter]"),
    "suspiro": ("suspiro", "[sigh]"),
    "surpresa": ("ôh!", "[surprise-oh]"),
    "pergunta": ("ãh?", "[question-ah]"),
    "desagrado": ("hmm", "[dissatisfaction-hnn]"),
}
# Liga e desliga os sons AQUI (único lugar): os cinco aprovados de ouvido no laboratório em 12/12/2026.
SONS_LIBERADOS: frozenset[str] = frozenset({"risada", "suspiro", "surpresa", "pergunta", "desagrado"})
# o que se aceita entre colchetes -> nome do som ([surpresa] e [pergunta] são sinônimos de [ôh!] e [ãh?])
_ESCRITAS = {escrita: nome for nome, (escrita, _) in SONS.items()} | {"surpresa": "surpresa", "pergunta": "pergunta"}
EMOCOES = ("animado", "calmo")
SINTAXE_PRONUNCIA = "{termo|pronúncia}"

# grupos 1-2: [/?nome]; grupos 3-4: {termo|pronúncia} (lado vazio também casa, para virar aviso)
_TUDO = re.compile(r"\[(/?)([^\[\]\n]{0,80})\]|\{([^{}|\n]{0,80})\|([^{}|\n]{0,120})\}")
_MARCA = re.compile(r"xq(som[a-z]+?|pro[a-z]+?)xq", re.IGNORECASE)
_MARCA_SOM = re.compile(r"xqsom([a-z]+?)xq", re.IGNORECASE)
# o que nunca chega ao modelo (fora os tokens que o motor põe de propósito, depois de trocar_marcas)
SIMBOLOS = "[]{}|【】［］｛｝｜"
_SIMBOLOS = re.compile("[" + re.escape(SIMBOLOS) + "]")
_LARGURA_CHEIA = str.maketrans({"【": "[", "】": "]", "［": "[", "］": "]", "｛": "{", "｝": "}", "｜": "|"})
AVISO_SIMBOLOS = "símbolos soltos ([ ] { } |) saíram do texto"
MAX_TRECHOS = 30  # trechos falados por roteiro (cada um é uma geração no modelo)
_SOM_NA_BORDA = (re.compile(r"^xqsom([a-z]+?)xq"), re.compile(r"xqsom([a-z]+?)xq[\s.,;:!?…]*$"))


@dataclass(frozen=True)
class Pausa:
    segundos: float


@dataclass(frozen=True)
class Trecho:
    texto: str  # pode ter marcas (xq…xq): troque com trocar_marcas() depois de normalizar


@dataclass
class Roteiro:
    pedacos: list[Trecho | Pausa] = field(default_factory=list)
    marcas: dict[str, str] = field(default_factory=dict)        # corpo da marca (minúsculo) -> texto final
    pronuncias: list[dict[str, str]] = field(default_factory=list)
    sons: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    @property
    def trechos(self) -> list[Trecho]:
        return [p for p in self.pedacos if isinstance(p, Trecho)]

    def resumo(self) -> dict[str, Any]:
        """O que vai para o fala.json em `tags`."""
        return {"pausas": [p.segundos for p in self.pedacos if isinstance(p, Pausa)], "sons": list(self.sons),
                "pronuncias": len(self.pronuncias)}

    def tem_tags(self) -> bool:
        return any(isinstance(p, Pausa) for p in self.pedacos) or bool(self.sons or self.pronuncias)


def _letras(n: int) -> str:
    """0 -> "a", 25 -> "z", 26 -> "ba": base 26 só com letras, para a marca continuar uma palavra."""
    saida = ""
    while True:
        n, resto = divmod(n, 26)
        saida = chr(97 + resto) + saida
        if n == 0:
            return saida


def _escrita(nome: str) -> str:
    return f"[{SONS[nome][0]}]"


def limpar_simbolos(texto: str) -> tuple[str, bool]:
    """Tira colchete, chave e barra (e os de largura cheia) que sobraram. Devolve o texto e se tirou algo."""
    limpo = _SIMBOLOS.sub(" ", texto)
    if limpo == texto:
        return texto, False
    # "[mundo]." não vira "mundo ." (o espaço no lugar do símbolo não pode separar a pontuação)
    return re.sub(r"[ \t]{2,}", " ", re.sub(r"[ \t]+([.,;:!?…])", r"\1", limpo)), True


def analisar(texto: str, *, omnivoice: bool, sons_liberados: frozenset[str] = SONS_LIBERADOS) -> Roteiro:
    """Texto com tags -> trechos (com marcas) e pausas, marcas, pronúncias, sons usados e avisos."""
    roteiro = Roteiro()
    avisos: dict[str, None] = {}  # sem repetir, na ordem
    atual: list[str] = []
    pos = 0
    texto = texto.translate(_LARGURA_CHEIA)

    def avisar(mensagem: str) -> None:
        avisos.setdefault(mensagem, None)

    def cru(pedaco: str) -> str:
        """Texto do roteiro fora das tags: sem marca escrita à mão e sem símbolo solto."""
        pedaco, sujo = limpar_simbolos(_MARCA.sub(" ", pedaco))
        if sujo:
            avisar(AVISO_SIMBOLOS)
        return pedaco

    def fechar() -> None:
        trecho = re.sub(r"[ \t]{2,}", " ", "".join(atual)).strip()
        atual.clear()
        if not trecho:
            return
        if re.search(r"\w", _MARCA_SOM.sub(" ", trecho)) is None:  # só som: o modelo não recebe o token sozinho
            for nome in _MARCA_SOM.findall(trecho):
                nome = nome.casefold()
                if nome in roteiro.sons:
                    roteiro.sons.remove(nome)
                avisar(f"{_escrita(nome)} sozinho, sem palavras em volta, saiu do texto "
                       "(o som precisa de texto antes e depois)")
            return
        roteiro.pedacos.append(Trecho(trecho))

    def pausar(segundos: float) -> None:
        fechar()
        if roteiro.pedacos and isinstance(roteiro.pedacos[-1], Pausa):  # pausas seguidas viram uma
            segundos = min(PAUSA_MAXIMA, round(roteiro.pedacos.pop().segundos + segundos, 3))
        roteiro.pedacos.append(Pausa(segundos))

    for m in _TUDO.finditer(texto):
        atual.append(cru(texto[pos:m.start()]))
        pos = m.end()
        if m.group(3) is not None:  # {termo|pronúncia}
            termo, falado = m.group(3).strip(), m.group(4).strip()
            if _SIMBOLOS.search(termo + falado):
                avisar(f"pronúncia inválida {m.group(0)} (sem colchete, chave ou barra no termo e no falado); "
                       "saiu do texto")
                atual.append(" ")
                continue
            if not termo or not falado:
                avisar(f"pronúncia inválida {m.group(0)} (use {SINTAXE_PRONUNCIA}); ficou o que estava escrito, "
                       "sem as chaves")
                atual.append(f" {termo or falado} ")
                continue
            marca = f"pro{_letras(len(roteiro.pronuncias))}"
            roteiro.marcas[marca] = falado
            roteiro.pronuncias.append({"termo": termo, "falado": falado})
            atual.append(f" xq{marca}xq ")
            continue
        fecho, nome = m.group(1), " ".join(m.group(2).split()).casefold()
        som = _ESCRITAS.get(nome)
        if nome in PAUSAS and not fecho:
            pausar(PAUSAS[nome])
            continue
        if som is not None and not fecho:
            if not omnivoice:
                avisar(f"{_escrita(som)} só funciona nas vozes OmniVoice; saiu do texto")
            elif som not in sons_liberados:
                avisar(f"{_escrita(som)} ainda não foi liberado (laboratório); saiu do texto")
            else:
                marca = f"som{som}"
                roteiro.marcas[marca] = SONS[som][1]
                roteiro.sons.append(som)
                atual.append(f" xq{marca}xq ")
                continue
        elif nome in EMOCOES:
            avisar(f"[{nome}] ainda não está disponível; o trecho saiu com a voz normal")
        else:
            avisar(f"tag desconhecida {m.group(0)} saiu do texto")
        atual.append(" ")
    atual.append(cru(texto[pos:]))
    fechar()
    for trecho in roteiro.trechos:
        for padrao in _SOM_NA_BORDA:
            achado = padrao.search(trecho.texto)
            if achado and achado.group(1) in SONS:
                avisar(f"{_escrita(achado.group(1))} fica melhor no meio da frase (com texto antes e depois)")
    roteiro.avisos = list(avisos)
    return roteiro


def trocar_marcas(texto: str, marcas: Mapping[str, str]) -> str:
    """Marcas -> texto final. Ignora maiúsculas: a normalização pode ter posto uma no começo da frase."""
    trocado = _MARCA.sub(lambda m: marcas.get(m.group(1).casefold(), ""), texto)
    return re.sub(r"[ \t]{2,}", " ", trocado).strip()


def catalogo(sons_liberados: frozenset[str] = SONS_LIBERADOS) -> dict[str, Any]:
    """As tags que o motor entende, para a paleta do painel e o MCP (vai no vozes.json do listar-vozes)."""
    return {"pausas": [{"tag": nome, "segundos": s} for nome, s in PAUSAS.items()],
            "pronuncia": SINTAXE_PRONUNCIA,
            "sons": [{"tag": escrita, "nome": nome, "omnivoice": omni, "liberado": nome in sons_liberados}
                     for nome, (escrita, omni) in SONS.items()],
            "emocoes": [{"tag": nome, "disponivel": False} for nome in EMOCOES]}
