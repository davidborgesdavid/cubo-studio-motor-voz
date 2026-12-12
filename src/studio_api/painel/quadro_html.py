"""HTML do quadro de revisão: cartões só texto, colunas com 20 cartões + "ver mais", painel lateral da versão."""
from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import quote, urlencode

from ..quadro import ROTULOS, ultimo_motivo
from .base import _e
from .cliente_ativo import TODOS
from .estilo import cabecalho
from .quadro import BLOQUEADOS_SE_REPROVADA, POR_PAGINA, Grupo, aviso_qc, chave_de
from .revisao import BRT, Versao, url_arquivo

HISTORICO_NA_TELA = 20
ROTULO_COMANDO = {"previa": "prévia", "render": "render", "entregar": "entrega"}
ACOES = {
    "produzido": (("revisao", "Mandar para revisão"),),
    "revisao": (("cliente", "Mandar ao cliente"), ("aprovado", "Aprovar"), ("reprovado", "Reprovar…")),
    "cliente": (("aprovado", "Aprovar"), ("reprovado", "Reprovar…")),
    "reprovado": (("revisao", "Voltar para revisão"),),
    "aprovado": (("revisao", "Desfazer aprovação (volta para revisão)"),),
}
SO_NO_LATERAL = {("aprovado", "revisao")}  # desfazer fica no painel lateral, longe de um clique sem querer


def ha(segundos: float) -> str:
    s = max(0, int(segundos))
    if s < 60:
        return "agora"
    if s < 3600:
        return f"há {s // 60} min"
    if s < 86400:
        return f"há {s // 3600} h"
    return f"há {s // 86400} d"


def url_versao(chave: str) -> str:
    return "/painel/quadro/versao?chave=" + quote(chave, safe="")


def _tipo(v: Versao) -> str:
    return "prévia" if v.tipo == "previa" else "entrega"


def _meta(v: Versao, agora: float) -> str:
    return " · ".join(x for x in (_tipo(v), f"receita {v.receita}", f"voz {v.voz}" if v.voz else "",
                                  ha(agora - v.mtime)) if x)


def _selo_qc(v: Versao) -> str:
    texto = aviso_qc(v)
    if not texto:
        return ""
    classe = "reprovada" if v.qc == "REPROVADO" else "forcada" if v.forcado else "sem-qc"
    return f'<span class="selo-qc {classe}">{_e(texto)}</span>'


def _form_acoes(chave: str, status: str, csrf: str, no_lateral: bool = False, nome: str = "",
                reprovada: bool = False) -> str:
    botoes = []
    for para, rotulo in ACOES.get(status, ()):
        if reprovada and para in BLOQUEADOS_SE_REPROVADA:  # o servidor também recusa (exigir_aprovavel)
            continue
        if para == "reprovado":
            if not no_lateral:  # reprovar pede o motivo: abre o painel lateral no formulário
                botoes.append(f'<a class="botao-sec" href="{_e(url_versao(chave))}#reprovar" data-abrir>{rotulo}</a>')
            continue
        if (status, para) in SO_NO_LATERAL and not no_lateral:
            continue
        confirmar = f' data-confirmar="Aprovar {_e(nome or chave)}?"' if para == "aprovado" else ""
        botoes.append(f'<button type="submit" name="para" value="{para}"{confirmar}>{rotulo}</button>')
    if not botoes:
        return ""
    return (f'<form class="acoes" method="post" action="/painel/quadro/mover">'
            f'<input type="hidden" name="chave" value="{_e(chave)}"><input type="hidden" name="de" value="{status}">'
            f'<input type="hidden" name="csrf" value="{_e(csrf)}">{"".join(botoes)}</form>')


def cartao_grupo(g: Grupo, agora: float, csrf: str, motivo: str | None) -> str:
    v = g.principal
    chave = chave_de(v)
    extra = f'<p class="motivo"><b>Motivo:</b> {_e(motivo)}</p>' if motivo and g.status == "reprovado" else ""
    if g.antigas:
        n = len(g.antigas)
        itens = "".join(f'<li><a href="{_e(url_versao(chave_de(a)))}" data-abrir>{_e(a.nome)} · {ha(agora - a.mtime)}</a>'
                        f'{_selo_qc(a)}</li>' for a in g.antigas)
        extra += (f'<details class="antigas"><summary>{n} {"versão antiga" if n == 1 else "versões antigas"}</summary>'
                  f'<ul>{itens}</ul></details>')
    return (f'<li class="cartao versao" data-chave="{_e(chave)}" data-status="{g.status}">'
            f'<h3><a class="abrir" href="{_e(url_versao(chave))}" data-abrir>{_e(v.cliente_nome)} · {_e(v.projeto)}'
            f' <span class="arq">{_e(v.nome)}</span></a></h3><div class="sub">{_e(_meta(v, agora))}</div>'
            f'<span class="selo-status">{ROTULOS[g.status]}</span>{_selo_qc(v)}{extra}'
            f'{_form_acoes(chave, g.status, csrf, nome=v.nome, reprovada=v.qc == "REPROVADO")}</li>')


def cartao_job(j: dict[str, Any], agora: float, nomes: dict[str, str]) -> str:
    try:
        idade = ha(agora - datetime.fromisoformat(j.get("criado_em") or "").timestamp())
    except (ValueError, TypeError):
        idade = ""
    erro = j.get("erro")
    estado = "na fila" if j["coluna"] == "fila" else ("" if erro else "produzindo")
    prog = j.get("progresso")
    pct = f"{round(prog * 100)}%" if isinstance(prog, (int, float)) and 0 < prog <= 1 and not erro else ""
    meta = " · ".join(x for x in (ROTULO_COMANDO.get(j["comando"], j["comando"]), estado, pct,
                                  "" if erro else j.get("etapa", ""), idade) if x)
    selo = f'<span class="selo-status erro">erro</span><p class="erro">{_e(erro)}</p>' if erro else ""
    return (f'<li class="cartao job" data-chave="{_e(j["id"])}"><h3>{_e(nomes.get(j["cliente"], j["cliente"]))} · '
            f'{_e(j["projeto"])}</h3><div class="sub">{_e(meta)}</div>{selo}</li>')


def _id(item: Any) -> str:
    return item["id"] if isinstance(item, dict) else chave_de(item.principal)


def fatia(itens: list[Any], depois: str = "") -> tuple[list[Any], str, int]:
    """Página de POR_PAGINA itens depois do cursor (id do último cartão já mostrado). KeyError se o cursor sumiu."""
    inicio = 0
    if depois:
        ids = [_id(i) for i in itens]
        if depois not in ids:
            raise KeyError(depois)
        inicio = ids.index(depois) + 1
    pagina = itens[inicio:inicio + POR_PAGINA]
    restantes = max(0, len(itens) - inicio - len(pagina))
    return pagina, (_id(pagina[-1]) if pagina and restantes else ""), restantes


def cartoes(itens: list[Any], agora: float, csrf: str, revisoes: dict[str, Any], nomes: dict[str, str]) -> str:
    saida = []
    for i in itens:
        if isinstance(i, dict):
            saida.append(cartao_job(i, agora, nomes))
        else:
            motivo = ultimo_motivo(revisoes.get(chave_de(i.principal))) if i.status == "reprovado" else None
            saida.append(cartao_grupo(i, agora, csrf, motivo))
    return "".join(saida)


def botao_mais(coluna: str, depois: str, restantes: int) -> str:
    if not depois:
        return ""
    return (f'<button type="button" class="mais" data-coluna="{coluna}" data-depois="{_e(depois)}">'
            f'ver mais ({restantes})</button>')


def pagina_quadro(colunas: dict[str, list[Any]], agora: float, csrf: str, revisoes: dict[str, Any],
                  nomes: dict[str, str], cliente: str, finais: bool) -> str:
    def link(**q: str) -> str:
        atual = {"cliente": cliente or TODOS, "finais": "1" if finais else "", **q}   # "todos" explícito
        qs = urlencode({k: v for k, v in atual.items() if v})
        return "/painel/quadro" + (f"?{qs}" if qs else "")

    def filtro(rotulo: str, ativo: bool, href: str) -> str:
        marca = ' aria-current="true"' if ativo else ""
        return f'<a class="filtro{" ativo" if ativo else ""}" href="{_e(href)}"{marca}>{_e(rotulo)}</a>'

    fc = filtro("todos os clientes", not cliente, link(cliente=TODOS)) + "".join(
        filtro(nome, cliente == pasta, link(cliente=pasta))
        for pasta, nome in sorted(nomes.items(), key=lambda x: x[1].casefold()))
    ff = filtro("mostrar aprovados e reprovados", finais, link(finais="" if finais else "1"))
    abas, secoes = [], []
    for i, (nome, itens) in enumerate(colunas.items()):
        rotulo = ROTULOS[nome]
        abas.append(f'<button type="button" role="tab" id="aba-{nome}" aria-controls="col-{nome}" '
                    f'aria-selected="{"true" if i == 0 else "false"}">{rotulo} <span class="n">{len(itens)}</span></button>')
        pagina, depois, restantes = fatia(itens)
        corpo = cartoes(pagina, agora, csrf, revisoes, nomes) or '<li class="vazio">nada aqui</li>'
        secoes.append(f'<section class="coluna" id="col-{nome}" data-coluna="{nome}" aria-labelledby="tit-{nome}">'
                      f'<h2 id="tit-{nome}">{rotulo} <span class="n">{len(itens)}</span></h2>'
                      f'<ol class="cartoes" id="lista-{nome}">{corpo}</ol>{botao_mais(nome, depois, restantes)}</section>')
    migalhas = (("Clientes", "/painel/clientes"),)
    if cliente and cliente in nomes:
        migalhas += ((nomes[cliente], f"/painel/c/{cliente}"),)
    topo = cabecalho("Quadro", "Um cartão por versão · abra o cartão para ver o vídeo, o histórico e mover",
                     migalhas=migalhas)
    return (f'{topo}<div class="barra-filtros">'
            f'<div class="grupo-filtro" role="group" aria-labelledby="q-cliente"><span class="rotulo" id="q-cliente">Cliente</span>{fc}</div>'
            f'<div class="grupo-filtro" role="group" aria-labelledby="q-ver"><span class="rotulo" id="q-ver">Ver</span>{ff}</div></div>'
            f'<div class="abas-quadro" role="tablist" aria-label="Colunas do quadro">{"".join(abas)}</div>'
            f'<div class="quadro" id="quadro" data-cliente="{_e(cliente)}" data-finais="{"1" if finais else ""}">'
            f'{"".join(secoes)}</div>'
            '<div class="fundo-lateral" id="fundo-lateral" hidden></div>'
            '<aside id="lateral" class="lateral" role="dialog" aria-modal="true" aria-labelledby="lateral-titulo" hidden>'
            '<div class="lateral-in"></div></aside>'
            '<div id="aviso" class="oculto" aria-live="polite"></div>'
            '<dialog id="confirmar" aria-labelledby="confirmar-titulo" aria-describedby="confirmar-texto">'
            '<h2 id="confirmar-titulo">Aprovar esta versão?</h2><p id="confirmar-texto"></p>'
            '<p class="sub">Dá para desfazer depois, no painel lateral da versão aprovada.</p>'
            '<div class="acoes"><button type="button" id="confirmar-sim">Aprovar</button>'
            '<button type="button" id="confirmar-nao">Cancelar</button></div></dialog>')


def painel_versao(v: Versao, status: str, historico: list[Any], motivo: str | None,
                  anterior: Versao | None, csrf: str, agora: float) -> str:
    chave = chave_de(v)
    partes = [f'<div class="lateral-topo"><h2 id="lateral-titulo">{_e(v.cliente_nome)} · {_e(v.projeto)}</h2>'
              f'<a class="fechar botao-sec" href="/painel/quadro" data-fechar>Fechar</a></div>'
              f'<p class="sub">{_e(v.nome)} · {_e(_meta(v, agora))}</p><span class="selo-status">{ROTULOS[status]}</span>{_selo_qc(v)}'
              f'<video controls preload="metadata" playsinline aria-label="{_e(v.cliente_nome)} · {_e(v.projeto)} · '
              f'{_e(v.nome)}" src="{url_arquivo(v)}"></video>']
    if motivo and status == "reprovado":
        partes.append(f'<p class="motivo"><b>Motivo da reprovação:</b> {_e(motivo)}</p>')
    partes.append(_form_acoes(chave, status, csrf, no_lateral=True, nome=v.nome, reprovada=v.qc == "REPROVADO"))
    if any(p == "reprovado" for p, _ in ACOES.get(status, ())):
        partes.append(f'<form class="reprovar" id="reprovar" method="post" action="/painel/quadro/mover">'
                      f'<label for="motivo">Motivo da reprovação (o Claude lê para refazer)</label>'
                      f'<textarea id="motivo" name="motivo" required minlength="1" maxlength="500" rows="3"></textarea>'
                      f'<input type="hidden" name="chave" value="{_e(chave)}"><input type="hidden" name="de" value="{status}">'
                      f'<input type="hidden" name="csrf" value="{_e(csrf)}"><input type="hidden" name="para" value="reprovado">'
                      f'<button type="submit">Reprovar</button></form>')
    if anterior:
        q = urlencode({"a": f"{v.cliente}/{v.rel}", "b": f"{anterior.cliente}/{anterior.rel}"})
        partes.append(f'<p><a class="botao-sec" href="/painel/comparar?{_e(q)}">comparar com a anterior '
                      f'({_e(anterior.nome)})</a></p>')
    itens = []
    for h in reversed(historico[-HISTORICO_NA_TELA:]):
        if not isinstance(h, dict):
            continue
        try:
            quando = datetime.fromisoformat(str(h.get("quando"))).astimezone(BRT).strftime("%d/%m %H:%M")
        except ValueError:
            quando = ""
        mot = f' · “{_e(h.get("motivo"))}”' if h.get("motivo") else ""
        itens.append(f'<li>{quando} · <b>{_e(h.get("quem"))}</b>: {_e(ROTULOS.get(str(h.get("de")), h.get("de")))} → '
                     f'{_e(ROTULOS.get(str(h.get("para")), h.get("para")))}{mot}</li>')
    partes.append('<h3>Histórico</h3>' + (f'<ol class="historico">{"".join(itens)}</ol>' if itens else
                                          '<p class="vazio">Ainda não saiu de Produzido.</p>'))
    return "".join(partes)
