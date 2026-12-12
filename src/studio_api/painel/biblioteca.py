"""Biblioteca de vozes (estúdio, C.4): todas as vozes OmniVoice numa tabela (ouvir, nome, gênero/idade/tom,
etiquetas, favorita de, dono, "Usar com <cliente>"), com filtros e a amostra global (a mesma frase em todas as
vozes, gerada pelo desenhista em vozes-omni/amostras/<grupo>/<slug>/<versao>.wav). Favoritas só lidas aqui:
clientes/<c>/marca/vozes.json ({"favoritas": [voz_id]}) e, das antigas, cliente.json "vozes" (nomes)."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from .base import COMPARTILHADAS, NOME, _e, _json, _lista_de_nomes
from .cliente_ativo import ClienteAtivo
from .estilo import cabecalho
from .vozes import FILTROS as FILTROS_ATRIBUTOS
from .vozes import GRUPO, TRADUZ, _atributos, descritores, listar_vozes, origem_da_voz, versao_ativa

PASTA_AMOSTRAS = "amostras"
ORIGENS = ["desenhada", "clonada"]
FILTROS = (*FILTROS_ATRIBUTOS, ("origem", "origem", ORIGENS))


def caminho_amostra(vozes_dir: Path, grupo: str, slug: str, versao: str) -> Path:
    return vozes_dir / PASTA_AMOSTRAS / grupo / slug / f"{versao}.wav"


def todas_as_vozes(vozes_dir: Path) -> list[dict[str, Any]]:
    """As vozes visíveis de todos os grupos (menos a pasta de amostras), com voz_id, versão ativa e amostra global."""
    saida: list[dict[str, Any]] = []
    if not vozes_dir.is_dir():
        return saida
    for grupo in sorted(p.name for p in vozes_dir.iterdir() if p.is_dir()):
        if grupo == PASTA_AMOSTRAS or not NOME.fullmatch(grupo):
            continue
        for v in listar_vozes(vozes_dir, grupo):
            if v["grupo"] != grupo:  # listar_vozes junta as compartilhadas: cada grupo entra uma vez só
                continue
            versao = versao_ativa(v["pasta"], v) or "v1"
            saida.append({**v, "voz_id": f"{grupo}/{v['slug']}", "versao": versao,
                          "amostra_global": caminho_amostra(vozes_dir, grupo, v["slug"], versao).is_file()})
    return sorted(saida, key=lambda v: (v["nome"].casefold(), v["voz_id"]))


def som(v: dict[str, Any]) -> tuple[str, str]:
    """(endereço do áudio, rótulo): amostra global da versão ativa > amostra antiga > referência."""
    if v.get("amostra_global"):
        return f"/painel/amostra/{v['grupo']}/{v['slug']}/{v['versao']}.wav", "amostra padrão"
    if v.get("amostra"):
        return f"/painel/voz/{v['grupo']}/{v['slug']}.amostra.wav", "amostra antiga"
    return f"/painel/voz/{v['grupo']}/{v['slug']}.wav", "referência"


def faltando_amostra(vozes: list[dict[str, Any]]) -> list[str]:
    return [v["voz_id"] for v in vozes if not v.get("amostra_global")]


def usavel_por(v: dict[str, Any], cliente_id: str | None) -> bool:
    """A voz serve ao cliente ativo: compartilhada ou do grupo dele (voz de outro cliente, nunca)."""
    return cliente_id is not None and v["grupo"] in (COMPARTILHADAS, cliente_id)


def favoritas(clientes_dir: Path, nomes: Mapping[str, str]) -> dict[str, list[str]]:
    """voz_id (ou "nome:<nome>" das antigas) -> ids dos clientes que a têm como favorita."""
    saida: dict[str, list[str]] = {}
    for cid in sorted(nomes):
        pasta = clientes_dir / cid
        lista = _json(pasta / "marca" / "vozes.json").get("favoritas")
        for voz_id in lista if isinstance(lista, list) else []:
            if isinstance(voz_id, str):
                saida.setdefault(voz_id, []).append(cid)
        for nome in _lista_de_nomes(_json(pasta / "cliente.json").get("vozes")):
            saida.setdefault("nome:" + nome.casefold(), []).append(cid)
    return saida


def favorita_de(v: dict[str, Any], favs: Mapping[str, list[str]]) -> list[str]:
    return list(dict.fromkeys([*favs.get(v["voz_id"], []), *favs.get("nome:" + v["nome"].casefold(), [])]))


def _atributos_pt(v: dict[str, Any]) -> dict[str, str]:
    return {GRUPO[a]: TRADUZ[a] for a in _atributos(v) if a in GRUPO}


def filtros_validos(query: Mapping[str, str], nomes: Mapping[str, str], grupos: set[str] | list[str]) -> dict[str, str]:
    validos = {chave: query[chave] for chave, _, valores in FILTROS if query.get(chave) in valores}
    if query.get("dono") in grupos:
        validos["dono"] = query["dono"]
    if query.get("de") in nomes:
        validos["de"] = query["de"]
    return validos


def filtrar(vozes: list[dict[str, Any]], filtros: Mapping[str, str],
            favs: Mapping[str, list[str]]) -> list[dict[str, Any]]:
    def passa(v: dict[str, Any]) -> bool:
        atributos = _atributos_pt(v)
        if any(chave in filtros and atributos.get(chave) != filtros[chave] for chave in ("genero", "idade", "tom")):
            return False
        if "origem" in filtros and (origem_da_voz(v) or "desenhada") != filtros["origem"]:
            return False
        if "dono" in filtros and v["grupo"] != filtros["dono"]:
            return False
        return "de" not in filtros or filtros["de"] in favorita_de(v, favs)
    return [v for v in vozes if passa(v)]


def _link(filtros: Mapping[str, str], chave: str, valor: str | None) -> str:
    novo = dict(filtros)
    if valor is None or novo.get(chave) == valor:
        novo.pop(chave, None)
    else:
        novo[chave] = valor
    return "/painel/vozes" + ("?" + urlencode(sorted(novo.items())) if novo else "")


def _chips(filtros: Mapping[str, str], chave: str, rotulo: str, opcoes: list[tuple[str, str]]) -> str:
    itens = []
    for valor, texto in opcoes:
        atual = filtros.get(chave) == valor
        itens.append(f'<a class="chip{" ativo" if atual else ""}" href="{_e(_link(filtros, chave, valor))}"'
                     f'{" aria-current=\"true\"" if atual else ""}>{_e(texto)}</a>')
    return f'<div class="bib-grupo"><span class="bib-rotulo">{_e(rotulo)}</span>{"".join(itens)}</div>'


def _linha(v: dict[str, Any], favs: Mapping[str, list[str]], cliente: ClienteAtivo, nomes: Mapping[str, str]) -> str:
    url, rotulo = som(v)
    nome = v["nome"]
    etiquetas = [v["colecao"]] if isinstance(v.get("colecao"), str) and v["colecao"].strip() else []
    etiquetas += [e for e in v.get("etiquetas") or [] if isinstance(e, str)][:6]
    chips = "".join(f'<span class="chip">{_e(e)}</span>' for e in etiquetas)
    de = ", ".join(nomes.get(c, c) for c in favorita_de(v, favs))
    dono = "compartilhada" if v["grupo"] == COMPARTILHADAS else nomes.get(v["grupo"], v["grupo"])
    if cliente.id is None:  # Todos os clientes: o botão abre o seletor (voz.js)
        usar = (f'<button type="button" class="botao-sec" data-escolher-cliente>'
                f'Usar com um cliente</button>')
    elif usavel_por(v, cliente.id):
        usar = (f'<a class="botao-sec" href="/painel/voz?{_e(urlencode({"cliente": cliente.id, "voz": nome}))}">'
                f'Usar com {_e(cliente.nome)}</a>')
    else:
        usar = ""
    return (f'<tr data-voz="{_e(v["voz_id"])}"><td><button type="button" class="bib-ouvir" '
            f'data-tocar-url="{_e(url)}" data-tocar-titulo="{_e(nome)}" data-tocar-sub="{_e(rotulo)}" '
            f'aria-label="Ouvir {_e(nome)} ({_e(rotulo)})">&#9654;</button></td>'
            f'<th scope="row">{_e(nome)}</th><td class="desc">{_e(descritores(v))}</td><td>{chips}</td>'
            f'<td>{_e(de)}</td><td>{_e(dono)}</td><td>{usar}</td></tr>')


def corpo_biblioteca(*, vozes: list[dict[str, Any]], total: int, favs: Mapping[str, list[str]],
                     filtros: Mapping[str, str], cliente: ClienteAtivo, nomes: Mapping[str, str],
                     grupos: list[str], faltando: int, csrf_token: str) -> str:
    botao = (f'<button type="button" class="botao-sec" id="bib-amostras" data-csrf="{_e(csrf_token)}">'
             f'Gerar amostras que faltam ({faltando})</button>') if faltando else ""
    topo = cabecalho("Vozes", f"{total} vozes · a amostra é a mesma frase em todas", extra=botao)
    blocos = [_chips(filtros, chave, rotulo, [(v, v) for v in valores]) for chave, rotulo, valores in FILTROS]
    blocos.append(_chips(filtros, "dono", "dono",
                         [(g, "compartilhadas" if g == COMPARTILHADAS else nomes.get(g, g)) for g in grupos]))
    blocos.append(_chips(filtros, "de", "favorita de", sorted(nomes.items(), key=lambda x: x[1].casefold())))
    limpar = '<a class="chip" href="/painel/vozes">limpar filtros</a>' if filtros else ""
    linhas = "".join(_linha(v, favs, cliente, nomes) for v in vozes)
    tabela = (f'<table><caption class="oculto">Vozes ({len(vozes)})</caption><thead><tr><th>Ouvir</th><th>Nome</th>'
              '<th>Gênero · idade · tom</th><th>Etiquetas</th><th>Favorita de</th><th>Dono</th><th></th></tr>'
              f'</thead><tbody>{linhas}</tbody></table>') if vozes else (
              '<p class="vazio">Nenhuma voz com esses filtros.</p>')
    return (f'{topo}<p class="sub" id="bib-aviso" role="status"></p>'
            f'<div class="bib-filtros" data-filtros="bib-tabela">{"".join(blocos)}{limpar}</div>'
            f'<div class="tabela-rolar" id="bib-tabela">{tabela}</div>')


CSS_BIB = """
.bib-filtros { display:flex; flex-wrap:wrap; gap:8px 18px; margin:0 0 14px; }
.bib-grupo { display:flex; flex-wrap:wrap; align-items:center; gap:6px; }
.bib-rotulo { font:500 11px/1.4 var(--mono); text-transform:uppercase; color:var(--suave); }
.bib-filtros .chip { text-decoration:none; min-height:32px; display:inline-flex; align-items:center; }
.bib-filtros .chip.ativo { background:var(--primaria); color:var(--sobre-primaria); }
.bib-ouvir { width:40px; height:40px; border-radius:50%; }
#bib-tabela td.desc { color:var(--suave); }
"""
