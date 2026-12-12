"""Casca do estúdio (painel novo): menu em dois níveis, topo, seletor de cliente, paleta de busca, player fixo e
barra do celular. Toda tela do painel passa por pagina().

CSS da casca e scripts ficam em painel/estatico/ e saem por GET /painel/estatico/<arquivo> com cache curto e
?v=<hash> no endereço; só os nomes de ESTATICOS existem lá. Nada de CDN: a CSP do painel é script-src 'self'
'unsafe-inline' (o JS inline das telas antigas ainda roda; script de fora, não). Cores dos clientes:
tokens --cli-0 a --cli-7 (casca.css), nunca hex solto.

Para os planos B e C: tirar de EM_BREVE o item que ganhar tela; pôr em ESTATICOS os arquivos novos;
registrar_busca() acrescenta fontes à paleta (o histórico)."""
from __future__ import annotations

import hashlib
import logging
import unicodedata
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .base import _e
from .cliente_ativo import NOME_TODOS, TODOS, ClienteAtivo, cor_de
from .estilo import JS
from .tema import CSS, JS_ANCORAS, SIMBOLO
from .vozes import descritores, iniciais

PASTA_ESTATICO = Path(__file__).parent / "estatico"
ESTATICOS: dict[str, str] = {
    "casca.css": "text/css",
    "casca.js": "text/javascript",
    "player.js": "text/javascript",
    "filtros.js": "text/javascript",
    "motores.js": "text/javascript",
    "tags.js": "text/javascript",
    "voz.js": "text/javascript",
}
CACHE_ESTATICO = "private, max-age=300"
SEMPRE = ("casca.js", "player.js")

# (id, rótulo, endereço, ícone). MARCA: a tela do cliente ativo (em Todos os clientes, a lista de clientes).
MARCA = "{marca}"
DO_CLIENTE = (("voz", "Criar voz", "/painel/voz", "voz"),
              ("video", "Criar vídeo", "/painel/video", "video"),
              ("historico", "Histórico", "/painel/historico", "hist"),
              ("revisao", "Revisão", "/painel/revisao", "rev"),
              ("marca", "Marca e receitas", MARCA, "marca"))
BIBLIOTECAS = (("vozes", "Vozes", "/painel/vozes", "voz"),
               ("efeitos", "Efeitos e blocos", "/painel/efeitos", "efeito"),
               ("receitas", "Receitas padrão", "/painel/receitas", "receita"))
OPERACAO = (("motores", "Fila e motores", "/painel/motores", "motor"),
            ("laboratorio", "Laboratório", "/painel/vozes/lab", "lab"),
            ("uso", "Uso e cotas", "/painel/uso", "uso"),
            ("clientes", "Clientes", "/painel/clientes", "clientes"))
ROTULOS = {i: r for grupo in (DO_CLIENTE, BIBLIOTECAS, OPERACAO) for i, r, _, _ in grupo}
EM_BREVE = {"video", "efeitos", "receitas"}   # Criar vídeo (D), Efeitos (E), Receitas padrão
BARRA_CEL = (("voz", "Voz", "/painel/voz", "voz"), ("historico", "Histórico", "/painel/historico", "hist"),
             ("efeitos", "Efeitos", "/painel/efeitos", "efeito"), ("motores", "Fila", "/painel/motores", "motor"))

_TRACOS = {
    "voz": '<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/>',
    "video": '<rect x="3" y="5" width="13" height="14" rx="2"/><path d="m16 10 5-3v10l-5-3"/>',
    "efeito": '<path d="M12 3l2.2 5.3L20 9l-4.4 3.8L17 19l-5-3-5 3 1.4-6.2L4 9l5.8-.7z"/>',
    "hist": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    "rev": '<path d="M4 5h16v11H8l-4 3z"/><path d="m9 10 2 2 4-4"/>',
    "marca": '<circle cx="8" cy="9" r="3"/><circle cx="16" cy="9" r="3"/><circle cx="12" cy="16" r="3"/>',
    "receita": '<path d="M6 3h9l3 3v15H6z"/><path d="M9 10h6M9 14h6M9 18h4"/>',
    "motor": '<rect x="4" y="4" width="16" height="6" rx="1.5"/><rect x="4" y="14" width="16" height="6" rx="1.5"/>'
             '<path d="M8 7h.01M8 17h.01"/>',
    "lab": '<path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9V3"/>',
    "uso": '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    "clientes": '<circle cx="9" cy="8" r="3"/><path d="M3 19c0-3 3-5 6-5s6 2 6 5M16 5a3 3 0 010 6M21 19c0-2-1-4-3-4.5"/>',
    "busca": '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4-4"/>',
    "x": '<path d="M6 6l12 12M18 6 6 18"/>',
    "menu": '<path d="M4 7h16M4 12h16M4 17h16"/>',
    "seta": '<path d="m8 10 4 4 4-4"/>',
}
_CHEIOS = {"play": '<path d="M7 4.5v15l12-7.5z"/>',
           "pause": '<rect x="6" y="4.5" width="4" height="15" rx="1"/><rect x="14" y="4.5" width="4" height="15" rx="1"/>'}
SPRITE = ('<svg width="0" height="0" style="position:absolute" aria-hidden="true" focusable="false">'
          + "".join(f'<symbol id="ci-{n}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
                    f'stroke-linecap="round" stroke-linejoin="round">{d}</symbol>' for n, d in _TRACOS.items())
          + "".join(f'<symbol id="ci-{n}" viewBox="0 0 24 24" fill="currentColor">{d}</symbol>'
                    for n, d in _CHEIOS.items())
          + "</svg>")


def _ic(nome: str) -> str:
    return f'<svg aria-hidden="true" focusable="false"><use href="#ci-{nome}"/></svg>'


PLAYER = ('<div class="casca-player" id="casca-player" role="region" aria-label="Player" hidden>'
          '<div class="casca-quem"><button class="casca-play" type="button" id="casca-pl-botao" aria-label="Tocar">'
          + _ic("play") + '</button><span class="casca-pl-txt"><b id="casca-pl-titulo"></b>'
          '<span class="casca-sub" id="casca-pl-sub"></span></span></div>'
          '<div class="casca-faixa"><span class="casca-num" id="casca-pl-t">0:00</span>'
          '<canvas id="casca-pl-onda" role="slider" tabindex="0" aria-label="Posição no áudio" aria-valuemin="0" '
          'aria-valuemax="100" aria-valuenow="0" aria-valuetext="0:00 de 0:00"></canvas>'
          '<span class="casca-num" id="casca-pl-d">0:00</span></div>'
          '<button class="casca-icone" type="button" id="casca-pl-fechar" aria-label="Fechar o player">' + _ic("x")
          + '</button><audio id="casca-audio" preload="none" aria-label="Áudio do player"></audio></div>')

PALETA = ('<div class="casca-veu" id="casca-paleta" hidden><div class="casca-paleta" role="dialog" aria-modal="true" '
          'aria-label="Buscar ou ir para"><div class="casca-ent">' + _ic("busca")
          + '<input id="casca-pq" type="search" placeholder="Telas, clientes e vozes…" autocomplete="off" '
          'spellcheck="false" aria-label="Buscar" aria-controls="casca-pres" aria-autocomplete="list">'
          '<kbd>Esc</kbd></div><div class="casca-res" id="casca-pres" role="listbox" aria-label="Resultados"></div>'
          '</div></div>')


@lru_cache(maxsize=None)
def versao(arquivo: str) -> str:
    """Hash curto do conteúdo: muda o endereço (?v=) a cada versão nova do arquivo."""
    return hashlib.sha256((PASTA_ESTATICO / arquivo).read_bytes()).hexdigest()[:10]


def url_estatico(arquivo: str) -> str:
    return f"/painel/estatico/{arquivo}?v={versao(arquivo)}"


def _item(id_: str, rotulo: str, href: str, icone: str, ativo: str, aviso: str | None) -> str:
    if id_ in EM_BREVE:
        return (f'<span class="casca-item casca-em-breve" aria-disabled="true" data-menu="{id_}">{_ic(icone)}'
                f'{_e(rotulo)}<span class="casca-cont">em breve</span></span>')
    atual = ' aria-current="page"' if id_ == ativo else ""
    cont = f'<span class="casca-cont casca-alerta">{_e(aviso)}</span>' if aviso else ""
    return f'<a class="casca-item" href="{_e(href)}" data-menu="{id_}"{atual}>{_ic(icone)}{_e(rotulo)}{cont}</a>'


def _avatar(cliente_id: str | None, nome: str) -> str:
    letras = "∗" if cliente_id is None else iniciais(nome)
    return f'<span class="casca-av" style="background:{_e(cor_de(cliente_id))}" aria-hidden="true">{_e(letras)}</span>'


def _seletor(cliente: ClienteAtivo, clientes: list[tuple[str, str]], csrf: str) -> str:
    """<details> abre sem JS. Com CSRF, cada cliente é um botão do formulário POST /painel/cliente-ativo (grava o
    cookie); sem CSRF, um link ?cliente= (vale só para aquela página)."""
    opcoes: list[tuple[str | None, str]] = [(None, NOME_TODOS), *clientes]

    def atual(cid: str | None) -> str:
        return ' aria-current="true"' if cid == cliente.id else ""

    def depois(cid: str | None) -> str:
        return "<hr>" if cid is None else ""

    if csrf:
        botoes = "".join(f'<button type="submit" name="cliente" value="{_e(cid or TODOS)}"{atual(cid)}>'
                         f'{_avatar(cid, nome)}<span>{_e(nome)}</span></button>{depois(cid)}' for cid, nome in opcoes)
        lista = (f'<form method="post" action="/painel/cliente-ativo" id="casca-form-cliente">'
                 f'<input type="hidden" name="csrf" value="{_e(csrf)}">{botoes}</form>')
    else:
        lista = "".join(f'<a href="?cliente={quote(cid or TODOS)}"{atual(cid)}>{_avatar(cid, nome)}'
                        f'<span>{_e(nome)}</span></a>{depois(cid)}' for cid, nome in opcoes)
    sub = "visão do time" if cliente.id is None else "cliente ativo"
    return (f'<details class="casca-seletor"><summary>{_avatar(cliente.id, cliente.nome)}'
            f'<span class="casca-quem-e"><b>{_e(cliente.nome)}</b><span class="casca-sub">{sub} · trocar</span></span>'
            '<svg class="casca-seta" aria-hidden="true" focusable="false"><use href="#ci-seta"/></svg></summary>'
            f'<div class="casca-pop">{lista}<hr><a href="/painel/clientes">Ver a lista de clientes</a></div></details>')


def _cota(cliente: ClienteAtivo, cota: tuple[int, int] | None) -> str:
    if cota is None or cliente.id is None:
        return ""
    usadas, limite = int(cota[0]), max(1, int(cota[1]))
    pct = min(100, round(usadas * 100 / limite))
    alerta = " casca-alerta" if usadas * 100 >= limite * 80 else ""   # aviso a partir de 80%
    return (f'<div class="casca-cota{alerta}"><span>Gerações hoje · <b>{usadas} de {limite}</b></span>'
            f'<div class="casca-barra" role="progressbar" aria-label="Gerações hoje" aria-valuemin="0" '
            f'aria-valuemax="{limite}" aria-valuenow="{min(usadas, limite)}"><i style="width:{pct}%"></i></div></div>')


def _trilho(ativo: str, cliente: ClienteAtivo, clientes: list[tuple[str, str]], cota: tuple[int, int] | None,
            avisos: dict[str, str], csrf: str) -> str:
    marca = f"/painel/c/{quote(cliente.id)}" if cliente.id else "/painel/clientes"

    def grupo(itens: tuple[tuple[str, str, str, str], ...]) -> str:
        return "".join(_item(i, r, marca if h == MARCA else h, ic, ativo, avisos.get(i)) for i, r, h, ic in itens)

    return ('<aside class="casca-trilho" id="casca-trilho" aria-label="Menu do estúdio">'
            f'<a class="casca-marca" href="/painel">{SIMBOLO}<span>Cubo Studio<small>produção audiovisual</small></span></a>'
            f'<button class="casca-atalho" type="button" data-abre-paleta>{_ic("busca")}Buscar ou ir para'
            '<kbd>Ctrl K</kbd></button>'
            f'<div class="casca-bloco">{_seletor(cliente, clientes, csrf)}'
            f'<nav class="casca-nivel" aria-label="Do cliente">{grupo(DO_CLIENTE)}</nav>{_cota(cliente, cota)}</div>'
            '<nav class="casca-nivel" aria-label="Bibliotecas"><span class="casca-nivel-tit">Bibliotecas '
            f'<span class="casca-glob">todos os clientes</span></span>{grupo(BIBLIOTECAS)}</nav>'
            '<nav class="casca-nivel" aria-label="Operação"><span class="casca-nivel-tit">Operação</span>'
            f'{grupo(OPERACAO)}</nav></aside>')


def _topo(titulo: str, escopo: str, cor: str) -> str:
    return ('<header class="casca-topo">'
            '<button class="casca-icone casca-so-cel" type="button" id="casca-abre-menu" aria-label="Abrir o menu" '
            f'aria-controls="casca-trilho" aria-expanded="false">{_ic("menu")}</button>'
            f'<div class="casca-migalha"><span class="casca-esc"><span class="casca-ponto" style="background:{_e(cor)}" '
            f'aria-hidden="true"></span>{_e(escopo)}</span><span aria-hidden="true">/</span><h1>{_e(titulo)}</h1></div>'
            '<div class="casca-dir"><button class="casca-busca" type="button" data-abre-paleta '
            f'aria-label="Buscar (Ctrl K)">{_ic("busca")}<span>Buscar</span><kbd>/</kbd></button></div></header>')


def _barra_cel(ativo: str) -> str:
    itens = []
    for id_, rotulo, href, ic in BARRA_CEL:
        if id_ in EM_BREVE:
            itens.append(f'<span aria-disabled="true" title="em breve">{_ic(ic)}{_e(rotulo)}</span>')
        else:
            atual = ' aria-current="page"' if id_ == ativo else ""
            itens.append(f'<a href="{href}"{atual}>{_ic(ic)}{_e(rotulo)}</a>')
    return ('<nav class="casca-barra-cel" aria-label="Atalhos do estúdio">' + "".join(itens)
            + '<button type="button" id="casca-mais" aria-controls="casca-trilho" aria-expanded="false">'
            + _ic("menu") + "Mais</button></nav>")


def pagina(*, titulo: str, corpo: str, ativo: str, cliente: ClienteAtivo, clientes: list[tuple[str, str]],
           global_: bool = False, cota: tuple[int, int] | None = None, avisos_menu: dict[str, str] | None = None,
           scripts: tuple[str, ...] = (), csrf: str = "", css: str = "", js: str = "", cabeca: str = "") -> str:
    """HTML completo de uma tela.

    ativo: id do item do menu (ROTULOS). cliente: o cliente ativo (cliente_ativo.ler). clientes: (id, nome) na ordem
    do seletor. global_: tela das bibliotecas/operação (o topo diz "Estúdio"). cota: (usadas, limite) do dia do
    cliente ativo. avisos_menu: texto ao lado de um item ({"historico": "4 expiram"}). scripts: arquivos .js de
    painel/estatico/ além de casca.js e player.js. csrf: sem ele o seletor troca por link (?cliente=), sem gravar o
    cookie. css/js/cabeca: extras da tela (CSS e JS inline, algo no <head>); o JS da tela é o último inline."""
    if ativo not in ROTULOS:
        raise ValueError(f"item de menu desconhecido: {ativo!r}")
    fora = [s for s in scripts if s not in ESTATICOS or not s.endswith(".js")]
    if fora:
        raise ValueError(f"script fora de painel/estatico/: {fora!r}")
    escopo, cor = ("Estúdio", "var(--suave)") if global_ else (cliente.nome, cliente.cor)
    tags = "".join(f'<script src="{_e(url_estatico(s))}" defer></script>'
                   for s in dict.fromkeys(SEMPRE + tuple(scripts)))
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<meta name="color-scheme" content="light dark">
<title>{_e(titulo)} · Cubo Studio</title>{cabeca}<style>{CSS}{css}</style>
<link rel="stylesheet" href="{_e(url_estatico("casca.css"))}"></head><body>{SPRITE}
<a class="pular" href="#conteudo">Pular para o conteúdo</a>
<div class="casca">{_trilho(ativo, cliente, clientes, cota, avisos_menu or {}, csrf)}<div class="casca-area">{_topo(titulo, escopo, cor)}
<main><span id="conteudo" tabindex="-1"></span>{corpo}</main></div></div>
{PLAYER}{_barra_cel(ativo)}{PALETA}<div class="casca-veu-menu" id="casca-veu-menu" hidden></div>
{JS}{JS_ANCORAS}{js}{tags}</body></html>"""


# ---- busca universal (GET /painel/busca?q=)

# (título, sub, endereço, palavras a mais, só com um cliente ativo)
TELAS_BUSCA = (
    ("Criar voz", "do cliente", "/painel/voz", "gerar narracao tts", False),
    ("Histórico", "do cliente", "/painel/historico", "geracoes 30 dias estrela guardados", False),
    ("Revisão", "do cliente", "/painel/revisao", "videos previas entregas comparar", False),
    ("Quadro de aprovação", "do cliente", "/painel/quadro", "kanban aprovar reprovar", False),
    ("Marca e receitas", "do cliente", "/painel/c/" + MARCA, "cores logo fontes projetos", True),
    ("Biblioteca de vozes", "biblioteca", "/painel/vozes", "catalogo", False),
    ("Fila e motores", "operação", "/painel/motores", "jobs gpu fila rodando", False),
    ("Laboratório de vozes", "operação", "/painel/vozes/lab", "desenhar clonar", False),
    ("Clientes", "operação", "/painel/clientes", "cadastro lista", False),
)
LIMITE_BUSCA = 14
POR_GRUPO = 5
_FONTES: list[Callable[[str, ClienteAtivo], list[dict[str, Any]]]] = []


def normalizar(texto: str) -> str:
    """Minúsculas e sem acento: "Laboratório" casa com "laboratorio"."""
    return "".join(c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c))


def registrar_busca(fonte: Callable[[str, ClienteAtivo], list[dict[str, Any]]]) -> None:
    """Acrescenta uma fonte à paleta (B e C: o histórico). fonte(q, cliente_ativo) devolve itens {grupo, titulo,
    sub, url}; entram no máximo 5 por fonte. Registrar de novo uma função de mesmo módulo e nome (o painel é
    montado outra vez, como nos testes) troca a anterior em vez de duplicar."""
    chave = (fonte.__module__, fonte.__qualname__)
    _FONTES[:] = [f for f in _FONTES if (f.__module__, f.__qualname__) != chave] + [fonte]


def _valido(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict) or not all(isinstance(item.get(c), str) for c in ("grupo", "titulo", "url")):
        return None
    if not item["url"].startswith("/painel"):
        return None
    return {**item, "sub": item["sub"] if isinstance(item.get("sub"), str) else ""}


def buscar(q: str, cliente: ClienteAtivo, clientes: dict[str, str], vozes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Itens da paleta, na ordem: telas, clientes, vozes, fontes registradas; no máximo 14. Sem termo, só as telas.
    clientes: {id: nome}. vozes: listar_vozes() do catálogo (compartilhadas)."""
    termo = normalizar(q.strip())[:100]

    def casa(*textos: str) -> bool:
        return termo in normalizar(" ".join(textos))

    itens: list[dict[str, Any]] = [
        {"grupo": "Ir para", "titulo": t, "sub": s, "url": u.replace(MARCA, cliente.id or "")}
        for t, s, u, extras, so_cliente in TELAS_BUSCA if (cliente.id or not so_cliente) and casa(t, extras)]
    if not termo:
        return itens[:LIMITE_BUSCA]
    itens = itens[:POR_GRUPO]
    opcoes = [(TODOS, NOME_TODOS), *sorted(clientes.items(), key=lambda x: (x[1].casefold(), x[0]))]
    itens += [{"grupo": "Clientes", "titulo": f"Trocar para {nome}",
               "sub": "cliente ativo" if cid == (cliente.id or TODOS) else "",
               "url": "/painel/clientes" if cid == TODOS else f"/painel/c/{cid}", "cliente": cid}
              for cid, nome in opcoes if casa(nome, cid)][:POR_GRUPO]
    itens += [{"grupo": "Vozes", "titulo": v["nome"], "sub": descritores(v) or "voz", "url": "/painel/vozes",
               "tocar": f"/painel/voz/{v['grupo']}/{v['slug']}" + (".amostra.wav" if v.get("amostra") else ".wav")}
              for v in vozes if casa(v["nome"], descritores(v))][:POR_GRUPO]
    for fonte in list(_FONTES):
        try:
            achados = fonte(q.strip(), cliente)
        except Exception:  # uma fonte quebrada não derruba a paleta
            logging.getLogger("studio_api.painel").exception("fonte da busca falhou")
            continue
        itens += [i for i in map(_valido, achados or []) if i is not None][:POR_GRUPO]
    return itens[:LIMITE_BUSCA]
