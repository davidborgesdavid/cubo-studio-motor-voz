"""Tela do histórico de gerações (/painel/historico): HTML e CSS. As rotas ficam em historico_rotas.py.

Sem JS próprio: filtros num GET, estrela/título/preferida e lote em POST com CSRF (como o resto do painel). O player
da casca (player.js, plano A) toca o que tem data-tocar-url. As caixas de seleção usam form="hist-lote" e nome
"j:<id>" (o ler_formulario fica só com o 1º valor de cada nome, então cada job tem o seu).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from ..historico import PERIODOS, ROTULOS_TIPO, agrupar, rotulo_expiracao
from .base import _e
from .estilo import cabecalho

GERAR_DE_NOVO = frozenset({"falar", "desenhar-voz", "videos-blocos-amostra"})  # mesmos parametros, semente nova
TOCAVEL = (".mp3", ".wav", ".mp4")
IMAGEM = (".jpg", ".jpeg", ".png", ".webp")
ROTULOS_PERIODO = {"": "Qualquer data", "hoje": "Hoje", "7": "7 dias", "30": "30 dias"}
assert set(ROTULOS_PERIODO) - {""} == set(PERIODOS)

CSS_HISTORICO = """
.hist-filtros{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:end;margin:12px 0}
.hist-filtros label{display:flex;flex-direction:column;gap:4px;font-size:13px}
.hist-filtros .hist-check{flex-direction:row;align-items:center}
.hist-aviso{padding:8px 12px;border-radius:var(--raio-p);background:var(--aviso-fundo);color:var(--aviso);border:1px solid var(--aviso-borda)}
.hist-ok{padding:8px 12px;border-radius:var(--raio-p);background:var(--ok-fundo);color:var(--ok);border:1px solid var(--ok-borda)}
.hist-lote{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:8px 0 16px}
.hist-grupo h2{font-size:14px;margin:18px 0 6px;color:var(--suave)}
.hist-lista{list-style:none;margin:0;padding:0}
.hist-linha{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;padding:8px 0;border-bottom:1px solid var(--borda)}
.hist-tocar{min-width:44px;min-height:44px;display:inline-flex;align-items:center;justify-content:center}
.hist-info{flex:1 1 220px;display:flex;flex-direction:column;min-width:0}
.hist-info b{overflow-wrap:anywhere}
.hist-exp{font-size:13px;color:var(--suave)}
.hist-exp.ambar{color:var(--aviso);font-weight:600}
.hist-exp.guardado{color:var(--acento)}
.hist-pref{font-size:12px;padding:0 6px;border:1px solid var(--borda);border-radius:999px;align-self:flex-start}
.hist-estrela button{min-width:44px;min-height:44px;font-size:20px;background:none;border:0;cursor:pointer}
.hist-mais summary{cursor:pointer;min-height:44px;display:flex;align-items:center}
.hist-mais form{display:flex;gap:6px;margin:6px 0}
.hist-confirma{margin:8px 0 12px}
.perigo,.perigo-leve{display:inline-flex;align-items:center;min-height:44px;background:transparent;color:var(--perigo);
  border:1px solid var(--perigo-borda);border-radius:10px;padding:0 14px;font:inherit;font-size:14px;font-weight:500;cursor:pointer}
.perigo-leve:hover{background:var(--perigo-fundo)}
.perigo{background:var(--perigo-fundo);font-weight:600}
"""


def caminho_na_saida(item: dict[str, Any], midia: str) -> str:
    return midia.removeprefix(f"trabalho/{item['id']}/saida/")


def url_arquivo(item: dict[str, Any], midia: str, baixar: bool = False) -> str:
    return (f"/painel/historico/{item['id']}/arquivo/{quote(caminho_na_saida(item, midia))}"
            + ("?baixar=1" if baixar else ""))


def principal(item: dict[str, Any]) -> str | None:
    """A mídia que toca ou abre na linha: áudio ou vídeo primeiro, depois imagem."""
    for exts in (TOCAVEL, IMAGEM):
        for m in item["midia"]:
            if m.lower().endswith(exts):
                return m
    return None


def _ocultos(csrf: str, voltar: str) -> str:
    return f'<input type="hidden" name="csrf" value="{_e(csrf)}"><input type="hidden" name="voltar" value="{_e(voltar)}">'


def _opcoes(valores: dict[str, str], atual: str) -> str:
    return "".join(f'<option value="{_e(v)}"{" selected" if v == atual else ""}>{_e(r)}</option>'
                   for v, r in valores.items())


def barra_filtros(pedidos: dict[str, str], marcas: dict[str, str] | None) -> str:
    """pedidos: tipo, periodo, guardados, expira, marca (como vieram). marcas: {id: nome} só em "Todos os clientes"."""
    marca = ""
    if marcas is not None:
        marca = (f'<label>Cliente <select name="marca">{_opcoes({"": "Todos", **marcas}, pedidos.get("marca", ""))}'
                 '</select></label>')
    marcado = lambda chave: " checked" if pedidos.get(chave) == "1" else ""  # noqa: E731
    return ('<form class="hist-filtros" method="get" action="/painel/historico">'
            f'<label>Tipo <select name="tipo">{_opcoes({"": "Todos os tipos", **ROTULOS_TIPO}, pedidos.get("tipo", ""))}'
            '</select></label>'
            f'<label>Período <select name="periodo">{_opcoes(ROTULOS_PERIODO, pedidos.get("periodo", ""))}</select></label>'
            f'<label class="hist-check"><input type="checkbox" name="guardados" value="1"{marcado("guardados")}> ★ Guardados</label>'
            f'<label class="hist-check"><input type="checkbox" name="expira" value="1"{marcado("expira")}> Expiram em breve</label>'
            f'{marca}<button type="submit" class="botao-sec">Filtrar</button></form>')


def linha(item: dict[str, Any], agora: datetime, fuso: ZoneInfo, csrf: str, voltar: str,
          nomes: dict[str, str]) -> str:
    """Uma geração: selecionar, tocar/abrir, título, tipo · cliente · origem · hora, expiração, estrela, baixar,
    gerar de novo e (em "mais") renomear e preferida. Saindo (expirando): sem estrela nem edição."""
    jid, titulo = _e(item["id"]), _e(item["titulo"])
    texto, classe = rotulo_expiracao(item, agora, fuso)
    m = principal(item)
    if m and m.lower().endswith(TOCAVEL):
        abrir = (f'<button type="button" class="hist-tocar" data-tocar-url="{_e(url_arquivo(item, m))}" '
                 f'data-tocar-titulo="{titulo}" aria-label="Tocar {titulo}">▶</button>')
    elif m:
        abrir = (f'<a class="hist-tocar" href="{_e(url_arquivo(item, m))}" target="_blank" rel="noopener" '
                 f'aria-label="Abrir {titulo}">⤢</a>')
    else:
        abrir = '<span class="hist-tocar" aria-hidden="true">·</span>'
    marca = nomes.get(item["marca"], item["marca"]) if item["marca"] else ""
    sub = " · ".join(x for x in (ROTULOS_TIPO[item["tipo"]], marca, item["origem"],
                                 f"{item['criado_em'].astimezone(fuso):%d/%m %H:%M}") if x)
    ocultos = _ocultos(csrf, voltar)
    if item["expirando"]:
        estrela, mais = '<span class="hist-saindo">apagando…</span>', ""
    else:
        g = item["guardado"]
        estrela = (f'<form method="post" action="/painel/historico/{jid}" class="hist-estrela">{ocultos}'
                   f'<button type="submit" name="acao" value="{"tirar-estrela" if g else "estrela"}" '
                   f'aria-pressed="{"true" if g else "false"}" title="{"Tirar a estrela" if g else "Guardar (não expira)"}">'
                   f'{"★" if g else "☆"}</button></form>')
        p = item["preferida"]
        mais = ('<details class="hist-mais"><summary>mais</summary>'
                f'<form method="post" action="/painel/historico/{jid}">{ocultos}'
                f'<input name="titulo" maxlength="120" value="{titulo}" aria-label="Título">'
                '<button type="submit" name="acao" value="titulo" class="botao-sec">renomear</button></form>'
                f'<form method="post" action="/painel/historico/{jid}">{ocultos}'
                f'<button type="submit" name="acao" value="{"tirar-preferida" if p else "preferida"}" class="botao-sec">'
                f'{"tirar preferida" if p else "marcar como preferida"}</button></form></details>')
    baixar = f'<a class="botao-sec" href="{_e(url_arquivo(item, m, baixar=True))}">baixar</a>' if m else ""
    de_novo = (f'<form method="post" action="/painel/historico/{jid}/de-novo">{ocultos}'
               '<button type="submit" class="botao-sec">gerar de novo</button></form>'
               if item["capacidade"] in GERAR_DE_NOVO and not item["expirando"] else "")
    pref = '<span class="hist-pref">preferida</span>' if item["preferida"] else ""
    return (f'<li class="hist-linha" id="h-{jid}">'
            f'<input type="checkbox" name="j:{jid}" value="1" form="hist-lote" aria-label="Selecionar {titulo}">'
            f'{abrir}<div class="hist-info"><b>{titulo}</b>{pref}<span class="sub">{_e(sub)}</span></div>'
            f'<span class="hist-exp {classe}">{_e(texto)}</span>{estrela}{baixar}{de_novo}{mais}</li>')


def corpo_historico(*, itens: list[dict[str, Any]], agora: datetime, fuso: ZoneInfo, csrf: str, voltar: str,
                    filtros_pedidos: dict[str, str], marcas_todos: dict[str, str] | None, nomes: dict[str, str],
                    expiram: int, aviso: str = "") -> str:
    partes = [cabecalho("Histórico", "Tudo o que foi gerado nos últimos 30 dias. Com a estrela, não expira.")]
    if aviso:
        partes.append(f'<p class="hist-ok" role="status">{_e(aviso)}</p>')
    if expiram:
        texto = "1 geração expira" if expiram == 1 else f"{expiram} gerações expiram"
        partes.append(f'<p class="hist-aviso">{texto} em até 3 dias. <a href="/painel/historico?expira=1">Ver quais</a></p>')
    partes.append(barra_filtros(filtros_pedidos, marcas_todos))
    partes.append('<form id="hist-lote" class="hist-lote" method="post" action="/painel/historico/lote">'
                  f'{_ocultos(csrf, voltar)}<span>Com os selecionados:</span>'
                  '<button type="submit" name="acao" value="guardar" class="botao-sec">★ Guardar</button>'
                  '<button type="submit" name="acao" value="baixar" class="botao-sec">Baixar (.zip)</button>'
                  '<button type="submit" name="acao" value="apagar" class="perigo-leve">Apagar</button></form>')
    if not itens:
        partes.append('<p class="vazio">Nada no histórico com estes filtros.</p>')
    for grupo, lista in agrupar(itens, agora, fuso):
        partes.append(f'<section class="hist-grupo"><h2>{_e(grupo)}</h2><ul class="hist-lista">'
                      + "".join(linha(i, agora, fuso, csrf, voltar, nomes) for i in lista) + "</ul></section>")
    return "".join(partes)


def corpo_confirmar_apagar(itens: list[dict[str, Any]], csrf: str, voltar: str) -> str:
    """Confirmação na própria página (sem <dialog>): a lista, o aviso do vídeo e o POST de novo com confirmado=1."""
    n = len(itens)
    lista = "".join(f'<li>{_e(i["titulo"])}{" ★" if i["guardado"] else ""}</li>' for i in itens)
    campos = "".join(f'<input type="hidden" name="j:{_e(i["id"])}" value="1">' for i in itens)
    video = any(i["tipo"] == "video" for i in itens)
    return (cabecalho("Histórico", "Apagar do histórico")
            + f'<h2>Apagar {n} {"geração" if n == 1 else "gerações"}?</h2><ul class="hist-confirma">{lista}</ul>'
            + ('<p>Vídeos: o arquivo da versão também sai do projeto (o bruto e a configuração ficam; dá para '
               'renderizar de novo).</p>' if video else "")
            + '<p class="sub">Sem lixeira: o que sair não volta.</p>'
            + f'<form method="post" action="/painel/historico/lote">{_ocultos(csrf, voltar)}{campos}'
            + '<input type="hidden" name="acao" value="apagar"><input type="hidden" name="confirmado" value="1">'
            + f'<button type="submit" class="perigo">Apagar</button> <a class="botao-sec" href="{_e(voltar)}">cancelar</a>'
            + '</form>')
