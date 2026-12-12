"""Sugestão de marca a partir do site do cliente (cadastro pelo MCP, 10/12). Só lê texto já baixado (a rede fica no
app, com as proteções do trazer): cores (#hex e rgb()) e famílias de fonte do HTML e de até 3 folhas de estilo https,
mais as famílias de um link do Google Fonts. Sugere primária (theme-color ou a cor saturada mais usada), fundo (o do
body, senão o mais usado entre os muito claros/escuros) e texto (o color do body, senão o mais usado com contraste
≥ 4,5 sobre o fundo que não seja a primária). Nada é gravado: o MCP mostra a sugestão e o usuário confirma.

Tudo aqui roda na central (um processo, GIL): o texto vem de site alheio e pode ser hostil. Por isso nada de regex
com repetição aberta que volte atrás: blocos CSS por uma varredura das chaves, tags pelo início e o ">" procurado num
trecho limitado, quantificadores com teto e o texto cortado em 512 KB antes das heurísticas (revisão 10/12)."""
from __future__ import annotations

import colorsys
import re
from collections import Counter
from collections.abc import Iterator
from urllib.parse import parse_qs, urljoin, urlsplit

MAX_FOLHAS = 3
MAX_TEXTO = 512 * 1024  # o que as heurísticas leem (HTML + folhas)
MAX_SELETOR = 300
MAX_CORPO = 8000
MAX_TAG = 4000
HEX = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
RGB = re.compile(r"rgba?\(\s{0,20}(\d{1,3})\s{0,20},\s{0,20}(\d{1,3})\s{0,20},\s{0,20}(\d{1,3})")
FAMILIA = re.compile(r"font-family\s{0,20}:\s{0,20}(\"[^\"]{1,100}\"[^;}]{0,200}|[^;}\"]{1,200})", re.IGNORECASE)
CHAVE = re.compile(r"[{}]")
INICIO_TAG = re.compile(r"<(link|meta)\b", re.IGNORECASE)
ATRIB = re.compile(r"""([A-Za-z][\w-]{0,40})\s{0,10}=\s{0,10}("([^"]{0,2000})"|'([^']{0,2000})')""")
GENERICAS = {"serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "inherit", "initial", "unset",
             "-apple-system", "blinkmacsystemfont", "ui-sans-serif", "ui-serif", "emoji", "segoe ui emoji", "var"}


def _hex(h: str) -> str:
    h = h.strip().lstrip("#").upper()
    return "#" + ("".join(c * 2 for c in h) if len(h) == 3 else h)


def cores_do_css(texto: str) -> Counter:
    c: Counter = Counter(_hex(m.group(0)) for m in HEX.finditer(texto))
    for m in RGB.finditer(texto):
        r, g, b = (min(255, int(x)) for x in m.groups())
        c[f"#{r:02X}{g:02X}{b:02X}"] += 1
    return c


def fontes_do_css(texto: str) -> list[str]:
    vistas: list[str] = []
    for m in FAMILIA.finditer(texto):
        primeira = m.group(1).split(",")[0].strip().strip("'\"").strip()
        if primeira and primeira.casefold() not in GENERICAS and not primeira.startswith("var(") and primeira not in vistas:
            vistas.append(primeira)
    return vistas


def blocos(css: str) -> Iterator[tuple[str, str]]:
    """(seletor, corpo) de cada bloco `seletor { corpo }` sem chave dentro, numa passada só pelas chaves. O bloco
    externo de um @media não sai (tem chave dentro); os de dentro saem. Seletor e corpo grandes demais são pulados."""
    inicio, abre, seletor = 0, -1, ""
    for m in CHAVE.finditer(css):
        if m.group() == "{":
            abre, seletor = m.start(), css[max(inicio, m.start() - MAX_SELETOR - 1):m.start()]
        elif abre >= 0:
            if m.start() - abre - 1 <= MAX_CORPO and len(seletor) <= MAX_SELETOR:
                yield seletor.strip(), css[abre + 1:m.start()]
            abre = -1
        inicio = m.start() + 1


def _declaracoes(corpo: str) -> dict[str, str]:
    d: dict[str, str] = {}
    for parte in corpo.split(";"):
        nome, _, valor = parte.partition(":")
        if valor:
            d[nome.strip().lower()] = valor.strip()
    return d


def _do_body(texto: str, props: tuple[str, ...]) -> str | None:
    """A primeira cor #hex de uma das `props` num bloco cujo seletor tem `body` (body, html body, html,body…)."""
    for seletor, corpo in blocos(texto):
        if not any(s.split()[-1:] == ["body"] for s in seletor.lower().split(",")):
            continue
        d = _declaracoes(corpo)
        for p in props:
            m = HEX.search(d.get(p, ""))
            if m:
                return _hex(m.group(0))
    return None


def tags(html: str, nome: str) -> Iterator[dict[str, str]]:
    """Atributos de cada <link>/<meta>: o ">" é procurado só nos MAX_TAG caracteres seguintes."""
    for m in INICIO_TAG.finditer(html):
        if m.group(1).lower() != nome:
            continue
        fim = html.find(">", m.end(), m.end() + MAX_TAG)
        if fim >= 0:
            yield _atributos(html[m.end():fim])


def _atributos(tag: str) -> dict[str, str]:
    return {m.group(1).lower(): (m.group(3) if m.group(3) is not None else m.group(4)) for m in ATRIB.finditer(tag)}


def folhas_de_estilo(html: str, base: str) -> list[str]:
    """<link rel=stylesheet>: só https (depois de resolver o relativo), sem o Google Fonts (lido à parte), até 3."""
    urls: list[str] = []
    for a in tags(html[:MAX_TEXTO], "link"):
        if "stylesheet" not in a.get("rel", "").lower() or not a.get("href"):
            continue
        try:
            u = urljoin(base, a["href"])
        except ValueError:
            continue
        if urlsplit(u).scheme == "https" and "fonts.googleapis.com" not in u and u not in urls:
            urls.append(u)
            if len(urls) == MAX_FOLHAS:
                break
    return urls


def google_fonts(html: str) -> list[str]:
    familias: list[str] = []
    for a in tags(html[:MAX_TEXTO], "link"):
        href = a.get("href", "")
        if "fonts.googleapis.com/css" not in href:
            continue
        for f in parse_qs(urlsplit(href.replace("&amp;", "&")).query).get("family", []):
            nome = f.split(":")[0].replace("+", " ").strip()
            if nome and nome not in familias:
                familias.append(nome)
    return familias


def _hls(h: str) -> tuple[float, float, float]:
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(r, g, b)


def _lum(h: str) -> float:
    def canal(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (canal(int(h[i:i + 2], 16) / 255) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contraste(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def sugerir(html: str, folhas: list[str]) -> dict:
    html = html[:MAX_TEXTO]
    tudo = (html + "\n" + "\n".join(f[:MAX_TEXTO] for f in folhas))[:MAX_TEXTO]
    ordem = [h for h, _ in cores_do_css(tudo).most_common()]
    tema = next((a.get("content") for a in tags(html, "meta") if a.get("name", "").lower() == "theme-color"), None)
    primaria = _hex(tema) if tema and HEX.fullmatch(tema.strip()) else next(
        (h for h in ordem if _hls(h)[2] >= 0.35 and 0.2 < _hls(h)[1] < 0.8), None)
    fundo = _do_body(tudo, ("background-color", "background")) or next(
        (h for h in ordem if _hls(h)[1] > 0.92 or _hls(h)[1] < 0.12), "#FFFFFF")
    cor_body = _do_body(tudo, ("color",))
    candidatos = ([cor_body] if cor_body else []) + [h for h in ordem if h != primaria]
    texto = next((h for h in candidatos if h != fundo and contraste(h, fundo) >= 4.5),
                 "#111111" if _lum(fundo) > 0.4 else "#FFFFFF")
    gf = google_fonts(html)
    fontes = [*fontes_do_css(tudo)]
    fontes += [f for f in gf if f not in fontes]
    return {"cores": {"primaria": primaria, "fundo": fundo, "texto": texto}, "paleta": ordem[:8],
            "fontes": fontes[:6], "google_fonts": gf}
