"""Revisão: todas as prévias e entregas de todos os clientes, mais recentes primeiro; e a comparação lado a lado."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote, urlencode

from ..conferencia import conferencia
from .cliente_ativo import TODOS
from .base import NOME, _caminho_do_cliente, _e, _json, _mtime
from .estilo import cabecalho
from .vozes import nome_visivel

BRT = timezone(timedelta(hours=-3))


@dataclass(frozen=True)
class Versao:
    cliente: str        # pasta do cliente
    cliente_nome: str
    projeto: str
    tipo: str           # "entrega" | "previa"
    rel: str            # caminho relativo à pasta do cliente (para /painel/arquivo)
    nome: str           # nome do arquivo
    mtime: float
    receita: str
    voz: str
    duracao_s: float | None
    tamanho: int = 0    # bytes do mp4 (com o mtime, diz se o arquivo foi regravado com o mesmo nome)
    qc: str | None = None  # veredito do QC DESTE arquivo (<nome>.qc.json com sha256+tamanho iguais); None = sem conferência
    forcado: bool = False  # entrega reprovada que o painel forçou


RECENTE_S = 10  # prévia com menos que isto ainda está sendo renderizada


def versoes(clientes_dir: Path, desenhados: frozenset[str] | set[str] = frozenset(),
            cliente: str | None = None) -> list[Versao]:
    """Prévias e entregas; o nome da voz só aparece se for de uma voz desenhada (senão "outra voz").
    Com `cliente`, lê só a pasta dele."""
    saida: list[Versao] = []
    if cliente is not None:
        pastas = [clientes_dir / cliente] if NOME.fullmatch(cliente) else []
    else:
        pastas = sorted(clientes_dir.iterdir()) if clientes_dir.is_dir() else []
    for pasta in pastas:
        c = _json(pasta / "cliente.json")
        if not c or not NOME.fullmatch(pasta.name) or not (pasta / "projetos").is_dir():
            continue
        tpl = _json(pasta / _caminho_do_cliente(pasta, c.get("template"), "template/template.json"))
        for vj in (pasta / "projetos").glob("*/video.json"):
            p = vj.parent
            if p.name.startswith("."):  # .apagando-* (o motor renomeia antes de apagar)
                continue
            v = _json(vj)
            narr = v.get("narracao") if isinstance(v.get("narracao"), dict) else {}
            comp = _json(p / "gerado" / "storyboard.json").get("composition")
            dur = comp.get("durationSeconds") if isinstance(comp, dict) else None
            arquivos = [("entrega", f) for f in (p / "entregas").glob("*.mp4")] + \
                       [("previa", f) for f in (p / ".tmp").glob("previa-*.mp4")]
            voz = nome_visivel(narr.get("voz"), desenhados)
            for tipo, f in arquivos:
                try:
                    st = f.stat()
                except OSError:
                    continue
                mtime = st.st_mtime
                if tipo == "previa" and time.time() - mtime < RECENTE_S:
                    continue
                conf = conferencia(f)
                saida.append(Versao(pasta.name, str(c.get("nome") or pasta.name), p.name, tipo,
                                    f.relative_to(pasta).as_posix(), f.name, mtime,
                                    str(v.get("receita") or tpl.get("padrao") or "palco"), voz,
                                    _segundos(dur), st.st_size, qc=conf.veredito if conf else None,
                                    forcado=bool(conf and conf.forcado)))
    return sorted(saida, key=lambda x: x.mtime, reverse=True)


def _segundos(valor: object) -> float | None:
    """durationSeconds do storyboard: só número finito (NaN/Infinity e bool ficam de fora)."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        return None
    return float(valor)


def _dur(s: float | None) -> str:
    if s is None:
        return ""
    t = round(s)
    return f"{t // 60}:{t % 60:02d}"


def url_arquivo(v: Versao) -> str:
    return f"/painel/arquivo/{v.cliente}/{quote(v.rel)}"


def cartao_versao(v: Versao) -> str:
    quando = datetime.fromtimestamp(v.mtime, BRT).strftime("%d/%m %H:%M")
    meta = " · ".join(x for x in (v.tipo.replace("previa", "prévia"), f"receita {v.receita}",
                                  f"voz {v.voz}" if v.voz else "", _dur(v.duracao_s), quando) if x)
    chave = f"{v.cliente}/{v.rel}"
    tipo = "entrega" if v.tipo == "entrega" else "previa"
    return (f'<div class="cartao cartao-versao" data-versao="{_e(chave)}">'
            f'<div class="linha"><h3>{_e(v.projeto)}</h3><span class="selo selo-{tipo}">{_e(v.tipo.replace("previa", "prévia"))}</span></div>'
            f'<div class="sub"><a href="/painel/c/{_e(v.cliente)}">{_e(v.cliente_nome)}</a></div>'
            f'<div class="sub meta">{_e(meta)}</div>'
            f'<video controls preload="none" aria-label="{_e(v.cliente_nome)} · {_e(v.projeto)} · {_e(v.nome)}" src="{url_arquivo(v)}"></video>'
            f'<div class="arq">{_e(v.nome)}</div>'
            f'<label class="comparar"><input type="checkbox" value="{_e(chave)}"> comparar</label></div>')


def pagina_revisao(lista: list[Versao], cliente: str, tipo: str, clientes: list[tuple[str, str]]) -> str:
    filtrada = [v for v in lista if (not cliente or v.cliente == cliente) and (not tipo or v.tipo == tipo)]

    def link(**q: str) -> str:
        atual = {"cliente": cliente or TODOS, "tipo": tipo, **q}   # "todos" explícito: sem filtro vale o cookie
        qs = urlencode({k: v for k, v in atual.items() if v})
        return "/painel/revisao" + (f"?{qs}" if qs else "")

    def botao(rotulo: str, ativo: bool, href: str) -> str:
        marca = ' aria-current="true"' if ativo else ""
        return f'<a class="filtro{" ativo" if ativo else ""}" href="{_e(href)}"{marca}>{_e(rotulo)}</a>'

    fc = botao("todos os clientes", not cliente, link(cliente=TODOS)) + "".join(
        botao(nome, cliente == pasta, link(cliente=pasta)) for pasta, nome in clientes)
    ft = botao("prévias e entregas", not tipo, link(tipo="")) + botao("prévias", tipo == "previa", link(tipo="previa")) + \
        botao("entregas", tipo == "entrega", link(tipo="entrega"))
    grade = "".join(cartao_versao(v) for v in filtrada) or \
        '<p class="vazio">Nenhum vídeo com esse filtro. Peça uma prévia ao Claude ou rode <code>pp previa &lt;projeto&gt;</code>.</p>'
    n = len(filtrada)
    migalhas = (("Clientes", "/painel/clientes"),)
    if cliente:
        nome = next((nm for pasta, nm in clientes if pasta == cliente), cliente)
        migalhas += ((nome, f"/painel/c/{cliente}"),)
    topo = cabecalho("Revisão", f"{n} vídeo{'' if n == 1 else 's'} · marque dois para comparar lado a lado",
                     migalhas=migalhas)
    return (f'{topo}<div class="barra-filtros">'
            f'<div class="grupo-filtro" role="group" aria-labelledby="f-cliente"><span class="rotulo" id="f-cliente">Cliente</span>{fc}</div>'
            f'<div class="grupo-filtro" role="group" aria-labelledby="f-tipo"><span class="rotulo" id="f-tipo">Tipo</span>{ft}</div></div>'
            f'<h2 class="oculto">Vídeos</h2><div class="grade">{grade}</div>'
            f'<div class="barra-comparar" hidden><a class="botao" href="#">comparar lado a lado</a></div>')


def pagina_comparar(a: Versao, b: Versao) -> str:
    def lado(letra: str, v: Versao, mudo: bool) -> str:
        voz = f" · voz {_e(v.voz)}" if v.voz else ""
        atributo_mudo = " muted" if mudo else ""
        return (f'<figure class="lado"><figcaption><b>{letra}</b> · {_e(v.cliente_nome)} · {_e(v.projeto)}'
                f'<span class="arq">{_e(v.nome)}</span><span class="sub">receita {_e(v.receita)}{voz}</span>'
                f'</figcaption><video id="video-{letra.lower()}" aria-label="vídeo {letra}" preload="metadata" playsinline'
                f'{atributo_mudo} src="{url_arquivo(v)}"></video></figure>')
    topo = cabecalho("Comparar", "Um play para os dois; o som sai de um só (escolha em “ouvir A” / “ouvir B”).",
                     migalhas=(("Clientes", "/painel/clientes"), ("Revisão", "/painel/revisao")))
    return (f'{topo}<div class="lado-a-lado">{lado("A", a, False)}{lado("B", b, True)}</div>'
            '<div class="controles" id="controles">'
            '<button type="button" id="tocar">tocar</button>'
            '<input type="range" id="tempo" min="0" max="1000" value="0" aria-label="posição">'
            '<span id="relogio" class="sub">0:00</span>'
            '<button type="button" data-ouvir="a" aria-pressed="true">ouvir A</button>'
            '<button type="button" data-ouvir="b" aria-pressed="false">ouvir B</button></div>')
