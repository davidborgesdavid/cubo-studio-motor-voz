"""Fila e motores (/painel/motores): o que roda agora, a fila e o que terminou nas últimas 24 h. Só leitura.

Lê os status e os parâmetros dos jobs pelo Jobs da central (arquivos em trabalho/): nenhuma rede, nenhuma trava.
"Pedido por" vem do escopo de origem do job; "Cliente", da pasta do cliente nos parâmetros (o nome, se existir)."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .base import _e
from .estilo import cabecalho
from .quadro_html import ha
from ..controle import etapa_visivel
from ..jobs import ESTADOS_FINAIS, NA_FILA

ATIVOS = ("aceito", "rodando")
JANELA_TERMINADOS = timedelta(hours=24)
TERMINADOS_NA_TELA = 10
ATUALIZA_S = 15
MOTORES = {"motor-videos": "Vídeos", "motor-voz": "Voz"}
ORIGENS = {"mcp": "MCP (Claude)", "voz": "MCP de voz", "painel": "Painel", "total": "Central", "central": "Central"}
RESULTADOS = {"concluido": ("concluido", "concluído"), "erro": ("erro", "erro")}

CSS_MOTORES = """
.motores-secao h2 .n { margin-left:6px; vertical-align:middle; }
.motor-cartao { display:flex; flex-direction:column; gap:10px; }
.motor-cartao .linha { display:flex; align-items:center; justify-content:space-between; gap:12px; }
.motor-cartao h3 { margin:0; }
.motor-cartao .sub { margin:0; }
.motor-job { margin:0; font-size:14px; color:var(--suave); overflow-wrap:anywhere; }
.motor-barra { height:6px; overflow:hidden; border-radius:3px; background:var(--borda); }
.motor-barra i { display:block; height:100%; background:var(--primaria); }
.selo.selo-rodando { background:var(--realce); color:var(--acento); border-color:var(--borda-forte); margin-left:0; font-weight:600; }
.selo.selo-concluido { background:var(--ok-fundo); color:var(--ok); border-color:var(--ok-borda); margin-left:0; }
.selo.selo-erro { background:var(--erro-fundo); color:var(--erro); border-color:var(--erro-borda); margin-left:0; }
td.num { font-variant-numeric:tabular-nums; }
"""


def _instante(valor: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(valor))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else None


def _progresso(status: dict[str, Any]) -> int | None:
    p = status.get("progresso")
    ok = isinstance(p, (int, float)) and not isinstance(p, bool) and 0 <= p <= 1
    return round(p * 100) if ok else None


def dados_motores(jobs: Any, nomes: dict[str, str], agora: datetime) -> dict[str, list[dict[str, Any]]]:
    """{"rodando", "fila", "terminados"}: linhas prontas para a tela (fila na ordem de chegada; terminados, os 10
    mais novos das últimas 24 h)."""
    todos = jobs.todos()

    def linha(s: dict[str, Any]) -> dict[str, Any]:
        par = jobs.parametros(s["id"])
        marca, projeto = par.get("cliente"), par.get("projeto")
        motor = str(s.get("motor") or "")
        return {"capacidade": str(s.get("capacidade") or ""), "motor": MOTORES.get(motor, motor),
                "status": s.get("status"), "etapa": etapa_visivel(s), "progresso": _progresso(s),
                "cliente": nomes.get(marca, marca) if isinstance(marca, str) and marca else "—",
                "projeto": projeto if isinstance(projeto, str) else "",
                "origem": ORIGENS.get(str(s.get("escopo_origem") or ""), "—"),
                "criado": _instante(s.get("criado_em")), "atualizado": _instante(s.get("atualizado_em"))}

    desde = agora - JANELA_TERMINADOS
    terminados = []
    for s in todos:
        quando = _instante(s.get("atualizado_em"))
        if s.get("status") in ESTADOS_FINAIS and quando is not None and quando >= desde:
            terminados.append(linha(s))
    terminados.sort(key=lambda x: x["atualizado"], reverse=True)
    return {"rodando": [linha(s) for s in todos if s.get("status") in ATIVOS],
            "fila": [linha(s) for s in todos if s.get("status") == NA_FILA],
            "terminados": terminados[:TERMINADOS_NA_TELA]}


def _pedido(x: dict[str, Any]) -> str:
    return _e(x["capacidade"]) + (f' · <b>{_e(x["projeto"])}</b>' if x["projeto"] else "")


def _quando(d: datetime | None, agora: datetime) -> str:
    return ha((agora - d).total_seconds()) if d else "—"


def _tabela(colunas: tuple[str, ...], linhas: str) -> str:
    cab = "".join(f'<th scope="col">{_e(c)}</th>' for c in colunas)
    return f'<div class="tabela-rolar"><table><thead><tr>{cab}</tr></thead><tbody>{linhas}</tbody></table></div>'


def _secao(nome: str, titulo: str, n: int | None, corpo: str) -> str:
    conta = f' <span class="n">{n}</span>' if n is not None else ""
    return (f'<section class="motores-secao" aria-labelledby="m-{nome}"><h2 id="m-{nome}">{titulo}{conta}</h2>'
            f'{corpo}</section>')


def corpo_motores(d: dict[str, list[dict[str, Any]]], agora: datetime) -> str:
    cartoes = []
    for x in d["rodando"]:
        pct = x["progresso"]
        barra = (f'<div class="motor-barra" role="progressbar" aria-label="Progresso" aria-valuemin="0" '
                 f'aria-valuemax="100" aria-valuenow="{pct}"><i style="width:{pct}%"></i></div>'
                 if pct is not None else "")
        estado = "rodando" if x["status"] == "rodando" else "começando"
        detalhe = " · ".join([_e(x["etapa"] or "sem etapa informada")] + ([f"{pct}%"] if pct is not None else [])
                             + [_e(x["origem"])])
        cartoes.append(f'<article class="cartao motor-cartao"><div class="linha"><h3>{_e(x["motor"])}</h3>'
                       f'<span class="selo selo-rodando">{estado}</span></div>'
                       f'<p class="motor-job">{_pedido(x)} · {_e(x["cliente"])}</p>{barra}'
                       f'<p class="sub">{detalhe}</p></article>')
    rodando = f'<div class="grade">{"".join(cartoes)}</div>' if cartoes else '<p class="vazio">Nada rodando agora.</p>'

    if d["fila"]:
        linhas = "".join(
            f'<tr><td class="num">{i}</td><td>{_pedido(x)}</td><td>{_e(x["cliente"])}</td><td>{_e(x["motor"])}</td>'
            f'<td>{_e(x["origem"])}</td><td>{_quando(x["criado"], agora)}</td><td>{_e(x["etapa"] or "na fila")}</td></tr>'
            for i, x in enumerate(d["fila"], 1))
        fila = _tabela(("#", "Pedido", "Cliente", "Motor", "Pedido por", "Entrou", "Esperando"), linhas)
    else:
        fila = '<p class="vazio">A fila está vazia.</p>'

    if d["terminados"]:
        linhas = ""
        for x in d["terminados"]:
            classe, rotulo = RESULTADOS.get(str(x["status"]), ("erro", str(x["status"])))
            linhas += (f'<tr><td>{_pedido(x)}</td><td>{_e(x["cliente"])}</td>'
                       f'<td><span class="selo selo-{classe}">{_e(rotulo)}</span></td><td>{_e(x["origem"])}</td>'
                       f'<td>{_quando(x["atualizado"], agora)}</td></tr>')
        terminados = _tabela(("Pedido", "Cliente", "Resultado", "Pedido por", "Terminou"), linhas)
    else:
        terminados = '<p class="vazio">Nada terminou nas últimas 24 h.</p>'

    topo = cabecalho("Fila e motores", "O que roda agora no servidor, a fila e o que terminou nas últimas 24 h · "
                     f"atualiza sozinho a cada {ATUALIZA_S} s")
    # painel/estatico/motores.js troca as seções a cada ATUALIZA_S (sem recarregar a página: o player continua)
    return (topo + f'<div class="motores" data-atualiza-s="{ATUALIZA_S}">'
            + _secao("rodando", "Rodando agora", None, rodando)
            + _secao("fila", "Na fila", len(d["fila"]), fila)
            + _secao("terminados", "Terminados nas últimas 24 h", None, terminados) + '</div>')
