"""Vozes do painel: listagem das vozes desenhadas, forma de onda (picos do WAV) e o catálogo /painel/vozes."""
from __future__ import annotations

import array
import math
import re
import struct
import sys
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO

from .base import COMPARTILHADAS, NOME, _e, _json
from .estilo import cabecalho


BARRAS = 48                        # barras da onda no catálogo
MAX_BYTES_ONDA = 50 * 1024 * 1024  # acima disso: onda plana (a duração continua certa)
PEDACO = 64 * 1024                 # leitura em pedaços fixos
_PCM, _FLOAT, _EXTENSIVEL = 1, 3, 0xFFFE
_TIPO = {(_PCM, 2): "h", (_PCM, 4): "i", (_FLOAT, 4): "f"}  # (formato, bytes) -> tipo do array
_DISTANCIA_8 = bytes(abs(b - 128) for b in range(256))     # 8 bits é sem sinal: centro em 128


def _cabecalho(f: BinaryIO) -> tuple[int, int, int, int, int, int] | None:
    """(formato, canais, taxa, bits, bytes por quadro, tamanho declarado do data) e o arquivo parado no início do data."""
    riff = f.read(12)
    if len(riff) < 12 or riff[:4] != b"RIFF" or riff[8:12] != b"WAVE":
        return None
    fmt = None
    while True:
        cab = f.read(8)
        if len(cab) < 8:
            return None
        nome, tamanho = cab[:4], struct.unpack("<I", cab[4:])[0]
        if nome == b"fmt ":
            corpo = f.read(min(tamanho, 64))
            if len(corpo) < 16:
                return None
            formato, canais, taxa, _, quadro, bits = struct.unpack("<HHIIHH", corpo[:16])
            if formato == _EXTENSIVEL and len(corpo) >= 26:  # o formato de verdade abre o GUID do subformato
                formato = struct.unpack("<H", corpo[24:26])[0]
            fmt = (formato, canais, taxa, bits, quadro or canais * (bits // 8))
            f.seek(tamanho - len(corpo) + (tamanho & 1), 1)
        elif nome == b"data":
            return (*fmt, tamanho) if fmt else None
        else:
            f.seek(tamanho + (tamanho & 1), 1)


def _pico(dados: bytes, formato: int, largura: int) -> float:
    dados = dados[: len(dados) - len(dados) % largura]
    if not dados:
        return 0.0
    if formato == _PCM and largura == 1:
        return float(max(dados.translate(_DISTANCIA_8)))
    if formato == _PCM and largura == 3:  # 24 bits: só o byte mais significativo (little-endian: o 3º)
        a = array.array("b")
        a.frombytes(dados[2::3])
    else:
        a = array.array(_TIPO[(formato, largura)])
        a.frombytes(dados)
        if sys.byteorder == "big":
            a.byteswap()
    pico = float(max(abs(max(a)), abs(min(a))))
    return pico if math.isfinite(pico) else 0.0


def _suportado(formato: int, bits: int) -> bool:
    return (formato == _PCM and bits in (8, 16, 24, 32)) or (formato == _FLOAT and bits == 32)


@lru_cache(maxsize=512)
def _ler_onda(caminho: str, mtime: float, tamanho: int, n: int) -> tuple[tuple[float, ...], float]:
    """(picos 0..1, duração em s) do WAV; mtime e tamanho entram só na chave do cache.

    A duração vem do cabeçalho (quadros / taxa), com o total limitado ao que o arquivo tem de fato. Formato que
    não dá para desenhar (ou arquivo grande demais) vira onda plana, mas mantém a duração. Falha -> plana e 0 s."""
    plana = (0.0,) * n
    try:
        with open(caminho, "rb") as f:
            cab = _cabecalho(f)
            if cab is None:
                return plana, 0.0
            formato, canais, taxa, bits, quadro, declarado = cab
            if not (canais and taxa and quadro):
                return plana, 0.0
            total = min(declarado, max(0, tamanho - f.tell())) // quadro
            if not total:
                return plana, 0.0
            dur = round(total / taxa, 3)
            largura = bits // 8
            if tamanho > MAX_BYTES_ONDA or not _suportado(formato, bits) or quadro != canais * largura:
                return plana, dur
            pedaco = max(quadro, PEDACO // quadro * quadro)
            bloco, resta, brutos = -(-total // n), total, []
            for _ in range(n):
                quadros = min(bloco, resta)
                resta -= quadros
                falta, pico = quadros * quadro, 0.0
                while falta > 0:
                    dados = f.read(min(pedaco, falta))
                    if not dados:
                        break
                    falta -= len(dados)
                    pico = max(pico, _pico(dados, formato, largura))
                brutos.append(pico)
    except (OSError, ValueError, struct.error, OverflowError, KeyError):
        return plana, 0.0
    topo = max(brutos)
    return (tuple(round(b / topo, 3) for b in brutos) if topo else plana), dur


def _onda(arquivo: Path, n: int = BARRAS) -> tuple[tuple[float, ...], float]:
    try:
        st = arquivo.stat()
    except OSError:
        return (0.0,) * n, 0.0
    return _ler_onda(str(arquivo), st.st_mtime, st.st_size, n)


def picos(arquivo: Path, n: int = BARRAS) -> list[float]:
    """n picos do WAV (pico por bloco, normalizado 0..1). Qualquer falha devolve barras planas."""
    return list(_onda(arquivo, n)[0])


def duracao(arquivo: Path) -> float:
    """Duração do WAV em segundos (0.0 se não der para ler)."""
    return _onda(arquivo)[1]


def _voz_de_pessoa(voz: dict[str, Any]) -> bool:
    """Clone de voz real (o motor grava o consentimento na descrição)."""
    return "consentimento" in str(voz.get("descricao", "")).lower()


DESENHADA = "Voz desenhada ("
OUTRA_VOZ = "outra voz"


def _voz_desenhada(voz: dict[str, Any]) -> bool:
    """Lista de permitidos: só a voz desenhada pela central entra no painel (nunca clone de pessoa real)."""
    desc = voz.get("descricao")
    return isinstance(desc, str) and desc.startswith(DESENHADA) and not _voz_de_pessoa(voz)


ORIGENS = ("desenhada", "clonada")


def origem_da_voz(voz: dict[str, Any]) -> str | None:
    """desenhada | clonada | None (não é voz do estúdio: fica fora do painel).

    O campo `origem` do desenhista (desde 10/12/2026); nas vozes antigas, a descrição: o prefixo "Voz desenhada ("
    é desenhada e o consentimento gravado pelo clonar-voz é clonada. Clones aparecem no painel por decisão do David
    em 10/12/2026 (antes, só desenhadas)."""
    if voz.get("origem") in ORIGENS:
        return voz["origem"]
    desc = voz.get("descricao")
    if not isinstance(desc, str):
        return None
    if _voz_de_pessoa(voz):
        return "clonada"
    return "desenhada" if desc.startswith(DESENHADA) else None


def voz_visivel(voz: dict[str, Any]) -> bool:
    """Lista de permitidos do painel: só as vozes do estúdio (desenhadas e clones)."""
    return origem_da_voz(voz) is not None


VERSAO = re.compile(r"^v[1-9][0-9]{0,5}\Z")  # \Z e não $: "v1" + quebra de linha não passa


def _versoes_validas(pasta: Path) -> list[str]:
    """As vN completas (voz.json + referencia.wav) em ordem, como o motor (desenhista/vozes.py). Nenhuma = voz
    antiga: a raiz é a v1."""
    try:
        nomes = [p.name for p in (pasta / "versoes").iterdir()
                 if VERSAO.match(p.name) and (p / "voz.json").is_file() and (p / "referencia.wav").is_file()]
    except OSError:
        return []
    return sorted(nomes, key=lambda n: int(n[1:]))


def versao_ativa(pasta: Path, voz: dict[str, Any]) -> str | None:
    """A versão que o motor fala: `ativa` da raiz se existir; nula, sumida ou inválida, a mais nova. None = voz sem
    versões válidas (a raiz)."""
    validas = _versoes_validas(pasta)
    if not validas:
        return None
    return voz["ativa"] if voz.get("ativa") in validas else validas[-1]


def _meta_ativa(pasta: Path, voz: dict[str, Any]) -> dict[str, Any] | None:
    versao = versao_ativa(pasta, voz)
    return _json(pasta / "versoes" / versao / "voz.json") if versao else None


def origem_efetiva(pasta: Path, voz: dict[str, Any]) -> str | None:
    """A origem da versão ativa (o que o motor fala); sem versões, a da raiz."""
    meta = _meta_ativa(pasta, voz)
    return origem_da_voz(voz) if meta is None else origem_da_voz(meta)


def visivel_efetiva(pasta: Path, voz: dict[str, Any]) -> bool:
    """Painel: a raiz e a versão ativa são vozes do estúdio."""
    return voz_visivel(voz) and origem_efetiva(pasta, voz) is not None


def desenhada_efetiva(pasta: Path, voz: dict[str, Any]) -> bool:
    """API do MCP: desenhada só se a raiz E a versão ativa forem desenhadas (uma v2 clonada ativa tira o nome)."""
    meta = _meta_ativa(pasta, voz)
    return _voz_desenhada(voz) and (meta is None or (origem_da_voz(meta) == "desenhada" and not _voz_de_pessoa(meta)))


def referencia_da_versao(pasta: Path, versao: str) -> Path | None:
    """O WAV de referência da versão (versoes/vN/referencia.wav). Voz sem versões válidas só tem a v1, na raiz."""
    if not VERSAO.match(versao):
        return None
    validas = _versoes_validas(pasta)
    if validas:
        return pasta / "versoes" / versao / "referencia.wav" if versao in validas else None
    return pasta / "referencia.wav" if versao == "v1" and (pasta / "referencia.wav").is_file() else None


def referencia_ativa(pasta: Path, voz: dict[str, Any]) -> Path:
    """A referência da versão que o motor fala (versao_ativa); sem versões válidas, a da raiz."""
    versao = versao_ativa(pasta, voz)
    return pasta / "versoes" / versao / "referencia.wav" if versao else pasta / "referencia.wav"


def _chave(nome: str) -> str:
    return nome.strip().casefold()


_CACHE_NOMES: dict[str, tuple[float, frozenset[str]]] = {}
CACHE_NOMES_S = 10.0


def _nomes(vozes_dir: Path, regra: Callable[[Path, dict[str, Any]], bool], tipo: str) -> frozenset[str]:
    agora = time.monotonic()
    chave = f"{tipo}:{vozes_dir}"
    guardado = _CACHE_NOMES.get(chave)
    if guardado and agora - guardado[0] < CACHE_NOMES_S:
        return guardado[1]
    saida = set()
    for arq in vozes_dir.glob("*/*/voz.json") if vozes_dir.is_dir() else []:
        dado = _json(arq)
        if isinstance(dado.get("nome"), str) and regra(arq.parent, dado):
            saida.add(_chave(dado["nome"]))
    nomes = frozenset(saida)
    _CACHE_NOMES[chave] = (agora, nomes)
    return nomes


def nomes_desenhados(vozes_dir: Path) -> frozenset[str]:
    """Nomes (casefold + strip) das vozes desenhadas, em qualquer grupo; 10 s de cache. Só desenhadas: é o que a
    API do MCP usa (/revisao); os clones ficam no painel (nomes_visiveis)."""
    return _nomes(vozes_dir, desenhada_efetiva, "desenhadas")


def nomes_visiveis(vozes_dir: Path) -> frozenset[str]:
    """Nomes (casefold + strip) das vozes do painel (desenhadas e clones), em qualquer grupo; 10 s de cache."""
    return _nomes(vozes_dir, visivel_efetiva, "visiveis")


def nome_visivel(nome: Any, desenhados: frozenset[str] | set[str]) -> str:
    """O nome só aparece se for de uma voz do estúdio; qualquer outro vira "outra voz" (vazio continua vazio)."""
    if nome is None or nome == "":
        return ""
    if isinstance(nome, str) and _chave(nome) in desenhados:
        return nome.strip()
    return OUTRA_VOZ


TRADUZ = {"female": "feminina", "male": "masculina", "child": "criança", "teenager": "adolescente",
          "young adult": "jovem", "middle-aged": "adulta", "elderly": "madura", "very low pitch": "muito grave",
          "low pitch": "grave", "moderate pitch": "tom médio", "high pitch": "aguda", "very high pitch": "muito aguda",
          "whisper": "sussurro", "portuguese accent": "sotaque BR"}
GRUPO = {"female": "genero", "male": "genero", "child": "idade", "teenager": "idade", "young adult": "idade",
         "middle-aged": "idade", "elderly": "idade", "very low pitch": "tom", "low pitch": "tom",
         "moderate pitch": "tom", "high pitch": "tom", "very high pitch": "tom"}


def _atributos(voz: dict[str, Any]) -> list[str]:
    """'Voz desenhada (...): female, middle-aged, low pitch' -> ['female', 'middle-aged', 'low pitch']."""
    desc = str(voz.get("descricao", ""))
    fim = desc.rsplit("):", 1)[-1] if "):" in desc else ""
    termos = [PT.get(a.strip().casefold(), a.strip()) for a in fim.split(",")]
    return [a for a in termos if a in TRADUZ]


# Vozes desenhadas pela central guardam os atributos em português ("feminina, adulta, grave").
PT = {"feminina": "female", "feminino": "female", "masculino": "male", "masculina": "male", "criança": "child",
      "adolescente": "teenager", "jovem": "young adult", "adulta": "middle-aged", "adulto": "middle-aged",
      "idosa": "elderly", "idoso": "elderly", "muito grave": "very low pitch", "grave": "low pitch",
      "médio": "moderate pitch", "média": "moderate pitch", "agudo": "high pitch", "aguda": "high pitch",
      "muito agudo": "very high pitch", "muito aguda": "very high pitch", "sussurro": "whisper",
      "sotaque brasileiro": "portuguese accent"}


def _cartao_voz(v: dict[str, Any], selos: str = "") -> str:
    attrs = _atributos(v)
    dados = " ".join(f'data-{GRUPO[a]}="{_e(TRADUZ[a])}"' for a in attrs if a in GRUPO)
    chips = (["clone"] if origem_da_voz(v) == "clonada" else []) + [TRADUZ[a] for a in attrs]
    if v.get("velocidade"):
        chips.append(f"velocidade {v['velocidade']}")
    chips_html = "".join(f'<span class="chip">{_e(c)}</span>' for c in chips)
    arq, rotulo = (f"{v['slug']}.amostra.wav", "amostra padrão") if v.get("amostra") else (f"{v['slug']}.wav", "referência")
    return (f'<div class="cartao" data-voz {dados}><h3>{_e(v["nome"])}{selos}</h3><div class="chips">{chips_html}</div>'
            f'<div class="sub">{rotulo}</div><audio controls preload="none" aria-label="Ouvir {_e(v["nome"])}" src="/painel/voz/{v["grupo"]}/{arq}"></audio></div>')


def listar_vozes(vozes_dir: Path, cliente: str) -> list[dict[str, Any]]:
    saida = []
    for grupo in dict.fromkeys((cliente, COMPARTILHADAS)):  # sem repetir quando cliente == compartilhadas
        pasta = vozes_dir / grupo
        if not pasta.is_dir():
            continue
        for voz in sorted(pasta.iterdir()):
            if not NOME.fullmatch(voz.name):
                continue
            dado = _json(voz / "voz.json")
            if isinstance(dado.get("nome"), str) and visivel_efetiva(voz, dado) and (voz / "referencia.wav").is_file():
                # origem da versão ativa: o selo "clone" segue o que o motor fala
                saida.append({**dado, "origem": origem_efetiva(voz, dado), "grupo": grupo, "slug": voz.name, "amostra": (voz / "amostra.wav").is_file(),
                              "pasta": voz})
    return saida


# --- catálogo (/painel/vozes) ---

FILTROS = (("genero", "gênero", ["feminina", "masculina"]),
           ("idade", "idade", ["criança", "adolescente", "jovem", "adulta", "madura"]),
           ("tom", "tom", ["muito grave", "grave", "tom médio", "aguda", "muito aguda"]))
NARRACAO = ""  # chave da coleção padrão (voz sem "colecao")


def colecao(v: dict[str, Any]) -> str:
    c = v.get("colecao")
    chave = c.strip().casefold() if isinstance(c, str) else NARRACAO
    return NARRACAO if chave in ("narração", "narracao") else chave


def rotulo_colecao(chave: str) -> str:
    return "Narração" if chave == NARRACAO else chave[:1].upper() + chave[1:]


def iniciais(nome: str) -> str:
    partes = nome.split()
    return "".join(p[0] for p in partes[:2]).upper() if len(partes) > 1 else nome[:1].upper()


def _minutos(s: float) -> str:
    s = int(-(-s // 1))  # o total arredonda para cima: 0,5 s -> 0:01
    return f"{s // 60}:{s % 60:02d}"


def descritores(v: dict[str, Any]) -> str:
    """'feminina · adulta · grave · vel. 0,9'."""
    partes = (["clone"] if origem_da_voz(v) == "clonada" else []) + [TRADUZ[a] for a in _atributos(v)]
    vel = v.get("velocidade")
    if isinstance(vel, (int, float)) and not isinstance(vel, bool) and vel:
        partes.append("vel. " + f"{vel:g}".replace(".", ","))
    return " · ".join(partes)


def _caminho_onda(p: list[float]) -> str:
    """As barras num único path (viewBox 0 0 96 64 com 48 barras, traço vertical): 'M1 30v4M3 20v24...'."""
    barras = []
    for i, x in enumerate(p):
        h = 2 * max(1, round(x * 30))
        barras.append(f"M{2 * i + 1} {32 - h // 2}v{h}")
    return "".join(barras)


_ONDA = '<svg viewBox="0 0 96 64" preserveAspectRatio="none" aria-hidden="true" focusable="false">'


def cartao_catalogo(i: int, v: dict[str, Any], selos: str = "") -> str:
    """Cartão do catálogo: guarda só as URLs; quem toca é o <audio> único da página."""
    nome, pasta = _e(v["nome"]), v["pasta"]
    base = f"/painel/voz/{v['grupo']}/{v['slug']}"
    # Um arquivo só por voz: a amostra padrão (mesmo roteiro em todas). A referência só aparece se faltar a amostra.
    fontes = ([("a", f"{base}.amostra.wav", pasta / "amostra.wav")] if v.get("amostra")
              else [("r", f"{base}.wav", pasta / "referencia.wav")])
    ondas = {f: (picos(arq), duracao(arq)) for f, _, arq in fontes}
    primeira = fontes[0][0]
    dados = "".join(f' data-{GRUPO[a]}="{_e(TRADUZ[a])}"' for a in _atributos(v) if a in GRUPO)
    urls = "".join(f' data-{f}="{_e(url)}" data-d{f}="{ondas[f][1]:g}"' for f, url, _ in fontes)
    defs = "".join(f'<path id="o{i}{f}" d="{_caminho_onda(ondas[f][0])}"/>' for f, _, _ in fontes)
    total = _minutos(ondas[primeira][1])
    seletor = "" if primeira == "a" else '<span class="tempo">referência</span>'
    desc = descritores(v)
    return (f'<article class="cartao voz" data-voz data-col="{_e(colecao(v))}"{dados}{urls} data-fonte="{primeira}">'
            f'<div class="topo"><span class="ini" aria-hidden="true">{_e(iniciais(v["nome"]))}</span>'
            f'<div class="info"><h3>{nome}</h3>' + (f'<p class="desc">{_e(desc)}</p>' if desc else "") + selos
            + '</div><span class="estado"></span></div>'
            f'<div class="tocar"><button type="button" class="play" aria-label="Tocar {nome}">'
            '<svg class="ico" aria-hidden="true"><use href="#i-play"/></svg></button>'
            f'<div class="onda" role="slider" tabindex="0" aria-label="Posição em {nome}" aria-valuemin="0" '
            f'aria-valuemax="100" aria-valuenow="0" aria-valuetext="0:00 de {total}">'
            f'{_ONDA}<defs>{defs}</defs><use href="#o{i}{primeira}"/></svg>'
            f'<div class="prog">{_ONDA}<use href="#o{i}{primeira}"/></svg></div></div></div>'
            f'<div class="rodape"><span class="tempo">0:00 / {total}</span>{seletor}</div></article>')


ICONES_VOZES = ('<svg width="0" height="0" style="position:absolute" aria-hidden="true" focusable="false">'
                '<symbol id="i-play" viewBox="0 0 24 24"><path d="M8 5.5v13l10-6.5z"/></symbol>'
                '<symbol id="i-pause" viewBox="0 0 24 24"><path d="M9 5.5v13M15 5.5v13"/></symbol>'
                '<symbol id="i-ant" viewBox="0 0 24 24"><path d="M6.5 6v12M17.5 6l-8 6 8 6z"/></symbol>'
                '<symbol id="i-prox" viewBox="0 0 24 24"><path d="M17.5 6v12M6.5 6l8 6-8 6z"/></symbol></svg>')

_BOTAO = '<button type="button" id="{id}" aria-label="{rot}"><svg class="ico" aria-hidden="true"><use href="#{ic}"/></svg></button>'
TOCADOR = ('<div id="tocador" class="tocador" role="region" aria-label="Tocador" hidden><div class="tocador-in">'
           '<p class="quem"><span id="t-estado" class="sub">tocando</span> <strong id="t-nome"></strong></p>'
           '<div class="botoes">'
           + _BOTAO.format(id="t-ant", rot="Voz anterior", ic="i-ant")
           + _BOTAO.format(id="t-play", rot="Pausar", ic="i-pause")
           + _BOTAO.format(id="t-prox", rot="Próxima voz", ic="i-prox")
           + '</div><div class="barra"><input type="range" id="t-barra" min="0" max="1000" value="0" aria-label="Posição" aria-valuetext="0:00 de 0:00">'
           '<span id="t-tempo" class="tempo">0:00 / 0:00</span></div>'
           '<p id="t-aviso" class="sub aviso" aria-live="polite"></p></div>'
           '<audio id="som" preload="none"></audio></div>')


def _n_vozes(n: int) -> str:
    return "1 voz" if n == 1 else f"{n} vozes"


def corpo_catalogo(lista: list[dict[str, Any]], favoritas: dict[str, list[str]]) -> str:
    """Corpo de /painel/vozes: abas por coleção, busca, filtros, cartões e o tocador fixo."""
    cabeca = cabecalho("Vozes", "Catálogo de vozes do estúdio · o selo mostra o cliente que favoritou",
                       extra='<a class="botao-sec" href="/painel/vozes/lab">Abrir o laboratório</a>')
    if not lista:
        return cabeca + '<p class="vazio">Nenhuma voz no catálogo ainda.</p>'
    contagem: dict[str, int] = {}
    for v in lista:
        contagem[colecao(v)] = contagem.get(colecao(v), 0) + 1
    ordem = sorted(contagem, key=lambda c: (c != NARRACAO, c))
    aba = '<button type="button" aria-pressed="{p}" data-colecao="{c}">{r} <span class="n">{n}</span></button>'
    abas = aba.format(p="true", c="*", r="Todas", n=len(lista)) + "".join(
        aba.format(p="false", c=_e(c), r=_e(rotulo_colecao(c)), n=contagem[c]) for c in ordem)
    filtros = "".join(
        f'<div class="grupo" role="group" aria-label="{rot}"><span class="rotulo" aria-hidden="true">{rot}</span>'
        + "".join(f'<button type="button" aria-pressed="false" data-grupo="{g}" data-valor="{_e(t)}">{_e(t)}</button>'
                  for t in ts) + "</div>"
        for g, rot, ts in FILTROS)
    cartoes = "".join(
        cartao_catalogo(i, v, "".join(f'<span class="selo">{_e(n)}</span>' for n in favoritas.get(v["nome"], [])))
        for i, v in enumerate(lista))
    return (cabeca + ICONES_VOZES
            + f'<div class="abas" role="group" aria-label="Coleção">{abas}</div>'
            + '<div class="busca"><label for="busca">Buscar por nome</label>'
              '<input id="busca" type="search" autocomplete="off" spellcheck="false"></div>'
            + f'<div class="filtros">{filtros}</div>'
            + f'<p id="contagem" class="sub" aria-live="polite">{_n_vozes(len(lista))}</p>'
            + '<h2 class="oculto">Lista de vozes</h2>'
            + f'<div id="lista-vozes" class="vozes">{cartoes}</div>'
            + '<div id="vazio" class="vazio-filtros" hidden><p>Nenhuma voz com esses filtros</p>'
              '<button type="button" id="limpar">limpar filtros</button></div>'
            + TOCADOR)
