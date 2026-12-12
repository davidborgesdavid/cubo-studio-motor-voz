"""Tela do cliente (/painel/c/<cliente>): o que acabou de ser produzido, quanto cada projeto ocupa e o material bruto.

Tamanhos: o servidor tem 0,25 CPU e há projetos de GB com milhares de arquivos. A soma usa os.scandir sem seguir link
e fica em cache por projeto; vale enquanto a "assinatura" da pasta (mtime dela e das subpastas diretas) não muda e
por no máximo CACHE_TAMANHO_S (arquivo novo lá no fundo de public/ não muda o mtime da raiz: o TTL cobre).

Material bruto = o que o `pp apagar --bruto` do motor de vídeos apaga (mesma regra, pipeline/lib/apagar.js): tudo,
menos entregas/ e os arquivos de texto pequenos da raiz (.json .js .md .txt com menos de 1 MB). O bruto enviado mora
em brutos/ (video.json "fonte"), que a central não monta: só é citado, não medido.
"""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from .base import NOME, _e, _json
from .quadro_html import ha

TEXTO_PEQUENO = frozenset({".json", ".js", ".md", ".txt"})
LIMITE_TEXTO = 1024 * 1024
CACHE_TAMANHO_S = 300.0
RECENTE_S = 10  # prévia com menos que isto ainda está sendo renderizada


def texto_bytes(n: int) -> str:
    """1536 → "1,5 KB"; 430 MB → "430 MB" (o mesmo texto do pp apagar)."""
    unidades = ("B", "KB", "MB", "GB", "TB")
    v, i = float(max(0, n)), 0
    while v >= 1024 and i < len(unidades) - 1:
        v /= 1024
        i += 1
    if i == 0 or v >= 100:
        s = str(int(v + 0.5))
    else:
        s = f"{round(v * 10) / 10:.1f}".removesuffix(".0")
    return f"{s.replace('.', ',')} {unidades[i]}"


def _pasta_de_verdade(e: os.DirEntry) -> bool:
    """Pasta que dá para descer: nem link nem junction do Windows (o Python não chama junction de link)."""
    return e.is_dir(follow_symlinks=False) and not e.is_symlink() and not getattr(e, "is_junction", lambda: False)()


def _somar(pasta: str) -> int:
    """Bytes de tudo abaixo de `pasta`, sem seguir link (o link conta o tamanho dele mesmo)."""
    total, pilha = 0, [pasta]
    while pilha:
        atual = pilha.pop()
        try:
            with os.scandir(atual) as it:
                for e in it:
                    try:
                        if _pasta_de_verdade(e):
                            pilha.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


@dataclass(frozen=True)
class Medida:
    total: int
    bruto: int  # o que o --bruto apagaria


def medir_projeto(pasta: Path) -> Medida:
    total = bruto = 0
    try:
        with os.scandir(pasta) as it:
            entradas = list(it)
    except OSError:
        return Medida(0, 0)
    for e in entradas:
        try:
            if _pasta_de_verdade(e):
                b = _somar(e.path)
                total += b
                if e.name != "entregas":
                    bruto += b
                continue
            tam = e.stat(follow_symlinks=False).st_size
        except OSError:
            continue
        total += tam
        fica = not e.is_symlink() and not e.is_dir(follow_symlinks=False) and Path(e.name).suffix.lower() in TEXTO_PEQUENO and tam < LIMITE_TEXTO
        if not fica:
            bruto += tam
    return Medida(total, bruto)


def _assinatura(pasta: Path) -> tuple:
    """mtime da pasta e das subpastas diretas (criar/apagar algo em public/, .tmp/… muda a assinatura)."""
    st = os.stat(pasta, follow_symlinks=False)
    filhas = []
    with os.scandir(pasta) as it:
        for e in it:
            try:
                if e.is_dir(follow_symlinks=False):
                    filhas.append((e.name, e.stat(follow_symlinks=False).st_mtime_ns))
            except OSError:
                continue
    return st.st_mtime_ns, tuple(sorted(filhas))


class CacheTamanhos:
    """Medida de cada pasta, reaproveitada enquanto a assinatura não muda e o TTL não passa."""

    def __init__(self, ttl: float = CACHE_TAMANHO_S, relogio: Callable[[], float] = time.monotonic):
        self.ttl = ttl
        self.relogio = relogio
        self._dados: dict[str, tuple[tuple, float, Medida]] = {}
        self._trava = threading.Lock()

    def _medir(self, pasta: Path, como: str) -> Medida:
        chave = f"{como}:{pasta}"
        try:
            assinatura = _assinatura(pasta)
        except OSError:
            return Medida(0, 0)
        agora = self.relogio()
        with self._trava:
            achado = self._dados.get(chave)
            if achado and achado[0] == assinatura and agora - achado[1] < self.ttl:
                return achado[2]
        if como == "projeto":
            medida = medir_projeto(pasta)
        else:
            t = _somar(str(pasta))
            medida = Medida(t, 0)
        with self._trava:
            if len(self._dados) > 2000:
                self._dados.clear()
            self._dados[chave] = (assinatura, agora, medida)
        return medida

    def projeto(self, pasta: Path) -> Medida:
        return self._medir(pasta, "projeto")

    def pasta(self, pasta: Path) -> Medida:
        return self._medir(pasta, "pasta")

    def esquecer(self, pasta: Path) -> None:
        with self._trava:
            for como in ("projeto", "pasta"):
                self._dados.pop(f"{como}:{pasta}", None)


@dataclass(frozen=True)
class Video:
    tipo: str   # "entrega" | "prévia"
    rel: str    # relativo à pasta do cliente (para /painel/arquivo)
    nome: str
    mtime: float


@dataclass
class Projeto:
    nome: str
    medida: Medida
    videos: list[Video] = field(default_factory=list)  # mais novo primeiro
    receita: str = ""
    bruto_externo: bool = False  # video.json "fonte" em brutos/ (não medido aqui)
    # emenda de vários arquivos (pp produzir "fontes"): os brutos da lista também estão em brutos/ e o apagar os leva
    brutos_externos: int = 0

    @property
    def enviados(self) -> str:
        """Os brutos em brutos/ que o apagar leva junto (se nenhum outro projeto usa)."""
        if self.brutos_externos > 1:
            return f"os {self.brutos_externos} arquivos enviados em brutos/ (emendados neste vídeo)"
        return "o arquivo enviado em brutos/"
    mtime_pasta: float = 0.0

    @property
    def produzido_em(self) -> float | None:
        return self.videos[0].mtime if self.videos else None


def _videos(pasta_cliente: Path, p: Path, agora: float) -> list[Video]:
    achados: list[Video] = []
    for sub, tipo, aceita in (("entregas", "entrega", lambda n: True),
                              (".tmp", "prévia", lambda n: n.startswith("previa-"))):
        try:
            with os.scandir(p / sub) as it:
                for e in it:
                    if not e.name.lower().endswith(".mp4") or not aceita(e.name) or not e.is_file(follow_symlinks=False):
                        continue
                    mtime = e.stat(follow_symlinks=False).st_mtime
                    if tipo == "prévia" and agora - mtime < RECENTE_S:
                        continue
                    achados.append(Video(tipo, f"projetos/{p.name}/{sub}/{e.name}", e.name, mtime))
        except OSError:
            continue
    return sorted(achados, key=lambda v: v.mtime, reverse=True)


def projetos_do_cliente(pasta_cliente: Path, cache: CacheTamanhos, receita_padrao: str = "",
                        agora: float | None = None) -> list[Projeto]:
    """Todas as pastas de projetos/ (com ou sem video.json: HyperFrames não tem), do vídeo mais novo para o mais velho;
    as sem vídeo vão para o fim. Links não entram (o painel não segue link)."""
    agora = time.time() if agora is None else agora
    base = pasta_cliente / "projetos"
    saida: list[Projeto] = []
    try:
        with os.scandir(base) as it:
            pastas = [e for e in it if NOME.fullmatch(e.name) and _pasta_de_verdade(e)]
    except OSError:
        return []
    for e in pastas:
        p = Path(e.path)
        v = _json(p / "video.json")
        fonte = v.get("fonte")
        lista = v.get("fontes")
        n_lista = len([f for f in lista if isinstance(f, str)]) if isinstance(lista, list) else 0
        externo = isinstance(fonte, str) and fonte.startswith("brutos/")
        try:
            mtime = e.stat(follow_symlinks=False).st_mtime
        except OSError:
            mtime = 0.0
        saida.append(Projeto(nome=e.name, medida=cache.projeto(p), videos=_videos(pasta_cliente, p, agora),
                             receita=str(v.get("receita") or (receita_padrao if v else "")),
                             bruto_externo=externo or n_lista > 0, brutos_externos=n_lista or int(externo),
                             mtime_pasta=mtime))
    return sorted(saida, key=lambda x: (x.produzido_em is not None, x.produzido_em or x.mtime_pasta), reverse=True)


def espaco_do_cliente(pasta_cliente: Path, projetos: list[Projeto], cache: CacheTamanhos) -> int:
    """Projetos (já medidos) + o resto da pasta do cliente (marca, receitas, template…)."""
    total = sum(p.medida.total for p in projetos)
    try:
        with os.scandir(pasta_cliente) as it:
            for e in it:
                if e.name == "projetos":
                    continue
                try:
                    if _pasta_de_verdade(e):
                        total += cache.pasta(Path(e.path)).total
                    else:
                        total += e.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
    except OSError:
        pass
    return total


def _url(cliente: str, rel: str) -> str:
    return f"/painel/arquivo/{cliente}/{quote(rel)}"


def cartao_projeto(cliente: str, p: Projeto, agora: float, extra: str = "") -> str:
    """Cartão de um projeto: nome, há quanto tempo, o último vídeo (carrega só no play), as outras versões
    recolhidas e os tamanhos. `extra`: o que vem depois (os botões de apagar)."""
    selo = ""
    if p.videos:
        v = p.videos[0]
        quando = f'{v.tipo} {ha(agora - v.mtime)}'
        selo = f'<span class="selo selo-{"entrega" if v.tipo == "entrega" else "previa"}">{_e(v.tipo)}</span>'
        player = (f'<video controls preload="none" playsinline aria-label="{_e(v.tipo)} de {_e(p.nome)}: {_e(v.nome)}" '
                  f'src="{_url(cliente, v.rel)}"></video><div class="arq">{_e(v.nome)}</div>')
        outras = p.videos[1:]
        if outras:
            itens = "".join(f'<li><a href="{_url(cliente, o.rel)}">{_e(o.nome)}</a> '
                            f'<span class="sub">{_e(o.tipo)} · {ha(agora - o.mtime)}</span></li>' for o in outras)
            rotulo = "1 outra versão" if len(outras) == 1 else f"{len(outras)} outras versões"
            player += f'<details class="versoes"><summary>{rotulo}</summary><ul>{itens}</ul></details>'
    else:
        quando = "sem vídeo"
        player = ('<p class="vazio">Sem vídeo ainda. Peça uma prévia ao Claude ou rode '
                  f'<code>pp previa {_e(p.nome)}</code>.</p>')
    receita = f' · receita {_e(p.receita)}' if p.receita else ""
    externo = f" + {p.enviados}" if p.bruto_externo else ""
    acoes = f'<div class="projeto-acoes">{extra}</div>' if extra else ""
    return (f'<article class="cartao projeto" id="projeto-{_e(p.nome)}" data-projeto="{_e(p.nome)}">'
            f'<div class="projeto-topo"><h3 class="projeto-nome">{_e(p.nome)}</h3>{selo}</div>'
            f'<div class="sub">{quando}{receita}</div>{player}'
            f'<p class="tamanho">{texto_bytes(p.medida.total)} no total · '
            f'{texto_bytes(p.medida.bruto)} de material bruto{externo}</p>{acoes}</article>')


def secao_produzido(cliente: str, projetos: list[Projeto], agora: float,
                    extra: Callable[[Projeto], str] = lambda p: "") -> str:
    cartoes = "".join(cartao_projeto(cliente, p, agora, extra(p)) for p in projetos)
    corpo = f'<div class="grade grade-projetos">{cartoes}</div>' if cartoes else \
        '<p class="vazio">Nenhum projeto ainda. Mande o bruto e peça ao Claude para produzir o primeiro vídeo.</p>'
    return (f'<section aria-labelledby="produzido"><h2 id="produzido">Projetos</h2>'
            '<p class="sub intro-secao">Do vídeo mais novo para o mais antigo; o vídeo só carrega no play.</p>'
            f'{corpo}</section>')


def recolhido(titulo: str, html: str, ancora: str = "", n: int | None = None) -> str:
    """Seção da tela do cliente que muda pouco (receitas, marca, vozes): fechada até alguém abrir.
    ancora: id para a subnavegação (#receitas…); n: contagem ao lado do título."""
    ident = f' id="{_e(ancora)}"' if ancora else ""
    conta = f'<span class="n">{n}</span>' if n is not None else ""
    return (f'<details class="secao"{ident}><summary><h2>{_e(titulo)}</h2>{conta}</summary>'
            f'<div class="corpo-secao">{html}</div></details>')


CSS_CLIENTE = """
.selo-cadastro { margin:8px 0 0; }
.resumo { margin-top:4px; }
.intro-secao { margin:-8px 0 14px; }
.titulo-grupo { margin-top:48px; }
.grade-projetos { grid-template-columns:repeat(auto-fill,minmax(min(100%,280px),1fr)); align-items:start; }
.projeto { display:flex; flex-direction:column; gap:4px; }
.projeto-topo { display:flex; align-items:flex-start; justify-content:space-between; gap:8px; }
.projeto-topo h3 { margin:0; }
.projeto video { max-height:60vh; margin-top:8px; }
.tamanho { font-size:13px; color:var(--suave); margin:8px 0 0; font-variant-numeric:tabular-nums; }
.versoes { margin-top:2px; font-size:14px; }
.versoes summary { min-height:44px; display:flex; align-items:center; cursor:pointer; color:var(--acento); }
.versoes ul { list-style:none; margin:0; padding:0; }
.versoes a { display:inline-flex; align-items:center; min-height:44px; overflow-wrap:anywhere; }
.projeto-acoes { display:flex; flex-direction:column; gap:8px; margin-top:12px; padding-top:12px; border-top:1px solid var(--borda); }
.botoes-editor { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
.botoes-editor form { margin:0; }
.botoes-editor .sub { margin:0; flex-basis:100%; }
.ficha { display:grid; grid-template-columns:max-content 1fr; gap:6px 16px; margin:16px 0 0; font-size:14px; }
.ficha > div { display:contents; }
.ficha dt { color:var(--suave); }
.ficha dd { margin:0; overflow-wrap:anywhere; }
"""
