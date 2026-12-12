"""Uso e cotas (/painel/uso, tela global, spec B): gerações de hoje (fuso do servidor) e dos últimos 30 dias por
cliente e o limite do dia, editável. O limite vai para trabalho/cotas.json (clientes/ é só leitura na central)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from ..cota import LIMITE_MAX, Cota
from .base import _e
from .estilo import cabecalho
from .protecao import FormularioRecusado, ler_formulario

CSS_USO = """
.uso-tabela{width:100%;border-collapse:collapse;margin:12px 0}
.uso-tabela th,.uso-tabela td{text-align:left;padding:8px 6px;border-bottom:1px solid var(--borda)}
.uso-alerta{color:var(--aviso);font-weight:600}
.uso-form{display:flex;gap:6px;align-items:center}
.uso-form input{width:7em;min-height:44px}
.uso-msg{padding:8px 12px;border-radius:var(--raio-p);background:var(--ok-fundo);color:var(--ok);border:1px solid var(--ok-borda)}
@media (max-width:600px){.uso-tabela thead{display:none}.uso-tabela tr{display:block;padding:8px 0}
.uso-tabela th,.uso-tabela td{display:block;border:0;padding:2px 0}}
"""


def corpo_uso(linhas: list[dict[str, Any]], csrf: str, aviso: str = "", erro: bool = False) -> str:
    topo = cabecalho("Uso e cotas", "Gerações por cliente: hoje (horário de São Paulo) e nos últimos 30 dias. A "
                     "partir de 80% o painel e o MCP avisam; no limite, a central recusa até o dia virar.")
    msg = ((f'<p class="erro" role="alert">{_e(aviso)}</p>' if erro else f'<p class="uso-msg" role="status">{_e(aviso)}</p>')
           if aviso else "")
    if not linhas:
        return topo + msg + '<p class="vazio">Nenhum cliente cadastrado.</p>'
    corpo = "".join(
        f'<tr><th scope="row">{_e(lin["nome"])}</th>'
        f'<td class="{"uso-alerta" if lin["aviso"] else ""}">{lin["usado"]} de {lin["limite"]}</td><td>{lin["mes"]}</td>'
        f'<td><form method="post" action="/painel/uso" class="uso-form">'
        f'<input type="hidden" name="csrf" value="{_e(csrf)}"><input type="hidden" name="cliente" value="{_e(lin["id"])}">'
        f'<input type="number" name="limite" min="1" max="{LIMITE_MAX}" value="{lin["proprio"] or ""}" '
        f'placeholder="{lin["limite"]}" aria-label="Limite diário de {_e(lin["nome"])}">'
        '<button type="submit" class="botao-sec">salvar</button></form></td></tr>'
        for lin in linhas)
    return (topo + msg + '<table class="uso-tabela"><thead><tr><th scope="col">Cliente</th><th scope="col">Hoje</th>'
            '<th scope="col">30 dias</th><th scope="col">Limite por dia</th></tr></thead>'
            f'<tbody>{corpo}</tbody></table>'
            '<p class="sub">Campo vazio = o limite do cliente.json (cota_diaria) ou o padrão da central.</p>')


def registrar_uso(app: FastAPI, *, cota: Cota, entrar: Callable[..., None], csrf: Callable[[], str],
                  tela: Callable[..., HTMLResponse], nomes_dos_clientes: Callable[[], dict[str, str]]) -> None:

    def montar_tela(request: Request, aviso: str = "", status: int = 200) -> HTMLResponse:
        linhas = []
        for cid, nome in sorted(nomes_dos_clientes().items(), key=lambda x: (x[1].casefold(), x[0])):
            linhas.append({"id": cid, "nome": nome, **cota.situacao(cid), "mes": cota.uso_30_dias(cid),
                           "proprio": cota.limite_proprio(cid)})
        return tela(request, "Uso e cotas", corpo_uso(linhas, csrf(), aviso, erro=status >= 400), "uso", global_=True, css=CSS_USO,
                    status_code=status)

    @app.get("/painel/uso", response_class=HTMLResponse, dependencies=[Depends(entrar)], include_in_schema=False)
    def uso(request: Request, salvo: str = "") -> HTMLResponse:
        return montar_tela(request, "Limite salvo." if salvo == "1" else "")

    @app.post("/painel/uso", dependencies=[Depends(entrar)], include_in_schema=False)
    async def salvar_limite(request: Request) -> Response:
        try:
            campos = await ler_formulario(request, csrf())
        except FormularioRecusado as recusa:
            return await run_in_threadpool(montar_tela, request, recusa.mensagem, recusa.status)
        return await run_in_threadpool(salvar, request, campos)  # disco (cotas.json, contagem): fora do laço

    def salvar(request: Request, campos: dict[str, str]) -> Response:
        cliente = campos.get("cliente", "")
        if cliente not in nomes_dos_clientes():
            return montar_tela(request, "cliente não encontrado", 400)
        bruto = campos.get("limite", "").strip()
        try:
            cota.definir(cliente, int(bruto) if bruto else None)
        except ValueError:
            return montar_tela(request, f"o limite é um número de 1 a {LIMITE_MAX} (vazio volta ao padrão)", 400)
        return RedirectResponse("/painel/uso?salvo=1", status_code=303)
