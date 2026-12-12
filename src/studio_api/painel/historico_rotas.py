"""Rotas do histórico no painel (spec B): a tela, estrela/título/preferida, os arquivos, o lote (guardar, baixar
.zip, apagar com confirmação), gerar de novo e a fonte da busca da casca. registrar_painel chama
registrar_historico depois de definir tela() (plano A)."""
from __future__ import annotations

import os
import secrets
import tempfile
import time
import zipfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from ..erros import ApiErro
from ..historico import MIDIA, PERIODOS, ROTULOS_TIPO, Filtro, Historico
from ..jobs import ID_JOB
from . import casca, cliente_ativo
from .base import _e
from .estilo import cabecalho
from .historico_tela import (CSS_HISTORICO, GERAR_DE_NOVO, TOCAVEL, corpo_confirmar_apagar, corpo_historico,
                             principal, url_arquivo)
from .protecao import FormularioRecusado, ler_formulario

LOTE_MAX = 200
LOTE_CORPO_MAX = 64 * 1024  # 200 caixas "j:<id>=1" cabem com folga
ZIP_MAX = 2 * 1024 ** 3
ZIP_VELHO_S = 3600  # .zip-* em trabalho/ com mais de 1 h: sobra de envio que caiu no meio (o lote seguinte apaga)
ACOES = {"estrela": {"guardado": True}, "tirar-estrela": {"guardado": False},
         "preferida": {"preferida": True}, "tirar-preferida": {"preferida": False}}
AVISOS = {"guardados": "Guardados com a estrela: não expiram mais.",
          "apagados": "Apagado do histórico.",
          "apagando": "Apagando: os vídeos saem do projeto pelo motor em instantes.",
          "parcial": "Parte não saiu agora (projeto ocupado ou motor fora); tente de novo daqui a pouco.",
          "pedido": "Pedido enviado: a geração nova aparece aqui quando terminar."}


def nova_semente() -> int:
    """Semente do "gerar de novo" (os testes trocam)."""
    return secrets.randbelow(2 ** 31 - 1) + 1


def voltar_seguro(valor: str) -> str:
    """Só volta para o próprio histórico (nunca para outro site)."""
    ok = valor.startswith("/painel/historico") and "//" not in valor and "\\" not in valor
    return valor if ok else "/painel/historico"


def com_aviso(voltar: str, chave: str) -> str:
    base, _, consulta = voltar.partition("?")
    pares = [(k, v) for k, v in parse_qsl(consulta) if k != "aviso"] + [("aviso", chave)]
    return f"{base}?{urlencode(pares)}"


class _ZipGrande(Exception):
    pass


def registrar_historico(app: FastAPI, *, historico: Historico, entrar: Callable[..., None],
                        csrf: Callable[[], str], tela: Callable[..., HTMLResponse],
                        nomes_dos_clientes: Callable[[], dict[str, str]],
                        criar_job: Callable[..., dict[str, Any]] | None,
                        criar_apagar: Callable[[dict[str, str], str], dict[str, Any]] | None,
                        relogio: Callable[[], datetime]) -> None:

    def falha(request: Request, status: int, mensagem: str) -> HTMLResponse:
        corpo = (cabecalho("Histórico") + f'<p class="erro" role="alert">{_e(mensagem)}</p>'
                 '<p><a class="botao-sec" href="/painel/historico">voltar ao histórico</a></p>')
        return tela(request, "Histórico", corpo, "historico", css=CSS_HISTORICO, status_code=status)

    def item_ou_none(job_id: str) -> dict[str, Any] | None:
        try:
            return historico.item(historico.jobs.ler(job_id))
        except ApiErro:
            return None

    def arquivo_da_saida(job_id: str, rel: str) -> Path | None:
        """Um arquivo de mídia da saída de um job do histórico (concluído, de tipo do histórico, não escondido)."""
        if not ID_JOB.match(job_id) or item_ou_none(job_id) is None:
            return None
        saida = (historico.jobs.pasta(job_id) / "saida").resolve()
        alvo = (saida / rel).resolve()
        if not alvo.is_relative_to(saida) or not alvo.is_file() or alvo.suffix.lower() not in MIDIA:
            return None
        return alvo

    def limpar_zips_velhos() -> None:
        """Temporários .zip-* com mais de 1 h (download que caiu antes do BackgroundTask apagar)."""
        limite = time.time() - ZIP_VELHO_S
        for velho in historico.jobs.base.glob(".zip-*"):
            try:
                if velho.stat().st_mtime < limite:
                    velho.unlink()
            except OSError:
                pass

    def baixar_zip(request: Request, ids: list[str]) -> Response:
        """.zip sem compressão (mídia já comprimida) num temporário em trabalho/ (.zip-*: a varredura dos jobs
        ignora), apagado depois de enviado. Dentro do zip: <job>/<caminho relativo à saída> (nomes únicos). Passou
        de 2 GB: 413."""
        historico.jobs.base.mkdir(parents=True, exist_ok=True)
        fd, nome = tempfile.mkstemp(prefix=".zip-", suffix=".zip", dir=historico.jobs.base)
        os.close(fd)
        total = 0
        try:
            with zipfile.ZipFile(nome, "w", zipfile.ZIP_STORED) as z:
                for jid in ids:
                    item = item_ou_none(jid)
                    saida = (historico.jobs.pasta(jid) / "saida").resolve()
                    for m in item["midia"] if item else []:
                        arq = arquivo_da_saida(jid, m.removeprefix(f"trabalho/{jid}/saida/"))
                        if arq is None:
                            continue
                        total += arq.stat().st_size
                        if total > ZIP_MAX:
                            raise _ZipGrande
                        z.write(arq, f"{jid}/{arq.relative_to(saida).as_posix()}")
        except _ZipGrande:
            os.unlink(nome)
            return falha(request, 413, "o .zip passa de 2 GB; baixe em lotes menores")
        except BaseException:
            os.unlink(nome)
            raise
        quando = relogio().astimezone(historico.fuso)
        return FileResponse(nome, media_type="application/zip", filename=f"historico-{quando:%Y%m%d-%H%M}.zip",
                            background=BackgroundTask(os.unlink, nome))

    @app.post("/painel/historico/lote", dependencies=[Depends(entrar)], include_in_schema=False)
    async def lote_historico(request: Request) -> Response:
        """Guardar, Baixar (.zip) ou Apagar os selecionados. Apagar sem confirmado=1 mostra a confirmação na
        própria página; com, tira cada um (vídeo: a versão sai pelo motor, origem painel)."""
        try:
            campos = await ler_formulario(request, csrf(), maximo=LOTE_CORPO_MAX)
        except FormularioRecusado as recusa:
            return await run_in_threadpool(falha, request, recusa.status, recusa.mensagem)
        return await run_in_threadpool(lote_sincrono, request, campos)  # disco, zip e criar_apagar: fora do laço

    def lote_sincrono(request: Request, campos: dict[str, str]) -> Response:
        limpar_zips_velhos()
        ids = [k[2:] for k in campos if k.startswith("j:") and ID_JOB.match(k[2:])][:LOTE_MAX]
        voltar = voltar_seguro(campos.get("voltar", ""))
        acao = campos.get("acao", "")
        if acao not in ("guardar", "baixar", "apagar"):
            return falha(request, 400, "ação desconhecida")
        if not ids:
            return falha(request, 400, "nenhuma geração selecionada")
        if acao == "guardar":
            for jid in ids:
                try:
                    historico.aplicar(jid, {"guardado": True})
                except ApiErro:
                    pass  # saindo ou fora do histórico: os outros seguem
            return RedirectResponse(com_aviso(voltar, "guardados"), status_code=303)
        if acao == "baixar":
            return baixar_zip(request, ids)
        itens = [it for it in (item_ou_none(j) for j in ids) if it is not None]
        if not itens:
            return falha(request, 404, "nenhuma das gerações selecionadas está no histórico")
        if campos.get("confirmado") != "1":
            return tela(request, "Histórico", corpo_confirmar_apagar(itens, csrf(), voltar), "historico",
                        css=CSS_HISTORICO)
        if criar_apagar is None:
            return falha(request, 503, "apagar indisponível (central sem o motor de vídeos ligado ao painel)")
        resultados = []
        for it in itens:
            try:
                resultados.append(historico.apagar(it["id"], criar_apagar))
            except ApiErro:
                resultados.append("adiado")
        chave = "parcial" if "adiado" in resultados else "apagando" if "esperando" in resultados else "apagados"
        return RedirectResponse(com_aviso(voltar, chave), status_code=303)

    @app.get("/painel/historico", response_class=HTMLResponse, dependencies=[Depends(entrar)],
             include_in_schema=False)
    def pagina_historico(request: Request, tipo: str = "", periodo: str = "", guardados: str = "",
                         expira: str = "", marca: str = "", aviso: str = "") -> HTMLResponse:
        nomes = nomes_dos_clientes()
        ativo = cliente_ativo.ler(request, nomes)
        pedidos = {"tipo": tipo if tipo in ROTULOS_TIPO else "", "periodo": periodo if periodo in PERIODOS else "",
                   "guardados": "1" if guardados == "1" else "", "expira": "1" if expira == "1" else "",
                   "marca": marca if ativo.id is None and marca in nomes else ""}
        filtro = Filtro(tipo=pedidos["tipo"], periodo=pedidos["periodo"], guardados=bool(pedidos["guardados"]),
                        expirando=bool(pedidos["expira"]),
                        marca=ativo.id if ativo.id is not None else (pedidos["marca"] or None))
        voltar = voltar_seguro("/painel/historico" + (f"?{request.url.query}" if request.url.query else ""))
        corpo = corpo_historico(itens=historico.itens(filtro), agora=relogio(), fuso=historico.fuso, csrf=csrf(),
                                voltar=voltar, filtros_pedidos=pedidos,
                                marcas_todos=nomes if ativo.id is None else None, nomes=nomes,
                                expiram=historico.quantos_expiram(ativo.id), aviso=AVISOS.get(aviso, ""))
        return tela(request, "Histórico", corpo, "historico", css=CSS_HISTORICO)

    @app.get("/painel/historico/{job_id}/arquivo/{caminho:path}", dependencies=[Depends(entrar)],
             include_in_schema=False)
    def arquivo_historico(job_id: str, caminho: str, baixar: str = "") -> Response:
        alvo = arquivo_da_saida(job_id, caminho)
        if alvo is None:
            return Response("arquivo não encontrado", status_code=404)
        return FileResponse(alvo, filename=alvo.name) if baixar == "1" else FileResponse(alvo)

    @app.post("/painel/historico/{job_id}", dependencies=[Depends(entrar)], include_in_schema=False)
    async def marcar_historico(job_id: str, request: Request) -> Response:
        fetch = request.headers.get("x-painel") == "fetch"

        def erro(status: int, mensagem: str) -> Response:
            if fetch:
                return JSONResponse({"ok": False, "erro": mensagem}, status_code=status)
            return falha(request, status, mensagem)

        def marcar(campos: dict[str, str]) -> Response:
            acao = campos.get("acao", "")
            if acao == "titulo":
                mudar: dict[str, Any] = {"titulo": campos.get("titulo", "")}
            elif acao in ACOES:
                mudar = ACOES[acao]
            else:
                return erro(400, "ação desconhecida")
            if not ID_JOB.match(job_id):
                return erro(404, "geração não encontrada")
            try:
                item = historico.aplicar(job_id, mudar)
            except ApiErro as e:
                return erro(e.status, e.mensagem)
            if fetch:
                return JSONResponse({"ok": True, "guardado": item["guardado"], "preferida": item["preferida"],
                                     "titulo": item["titulo"]})
            return RedirectResponse(f"{voltar_seguro(campos.get('voltar', ''))}#h-{job_id}", status_code=303)

        try:
            campos = await ler_formulario(request, csrf())
        except FormularioRecusado as recusa:
            return await run_in_threadpool(erro, recusa.status, recusa.mensagem)
        return await run_in_threadpool(marcar, campos)  # disco e tela: fora do laço

    @app.post("/painel/historico/{job_id}/de-novo", dependencies=[Depends(entrar)], include_in_schema=False)
    async def gerar_de_novo(job_id: str, request: Request) -> Response:
        """Mesmos parametros e entradas, semente nova (se o pedido tinha "semente"; sem ela o motor sorteia), mesma
        marca (passa pela cota) e o título próprio, se houver."""
        try:
            campos = await ler_formulario(request, csrf())
        except FormularioRecusado as recusa:
            return await run_in_threadpool(falha, request, recusa.status, recusa.mensagem)
        return await run_in_threadpool(de_novo, request, job_id, campos)  # criar_job (rede ao motor): fora do laço

    def de_novo(request: Request, job_id: str, campos: dict[str, str]) -> Response:
        item = item_ou_none(job_id) if ID_JOB.match(job_id) else None
        if item is None:
            return falha(request, 404, "geração não encontrada")
        if item["capacidade"] not in GERAR_DE_NOVO or criar_job is None:
            return falha(request, 400, "esta geração não pode ser gerada de novo por aqui")
        parametros = dict(historico.parametros(job_id))
        if "semente" in parametros:
            parametros["semente"] = nova_semente()
        entradas = [e for e in historico.job(job_id).get("entradas") or [] if isinstance(e, str)]
        try:
            novo = criar_job(item["capacidade"], parametros, entradas, marca=item["marca"])
        except ApiErro as e:
            return falha(request, e.status, e.mensagem)
        if item["titulo_proprio"]:
            historico.marcar(novo["id"], titulo=item["titulo"])
        return RedirectResponse(com_aviso(voltar_seguro(campos.get("voltar", "")), "pedido"), status_code=303)

    def fonte_historico(q: str, cliente: cliente_ativo.ClienteAtivo) -> list[dict[str, Any]]:
        """Busca da casca: gerações do cliente ativo (ou de todos) cujo título casa com o termo; até 5."""
        termo = casca.normalizar(q.strip())
        if len(termo) < 2:
            return []
        achados = [it for it in historico.itens(Filtro(marca=cliente.id))
                   if termo in casca.normalizar(it["titulo"])][:5]
        saida = []
        for it in achados:
            m = principal(it)
            saida.append({"grupo": "Histórico", "titulo": it["titulo"],
                          "sub": f'{ROTULOS_TIPO[it["tipo"]]} · {it["criado_em"].astimezone(historico.fuso):%d/%m %H:%M}',
                          "url": f'/painel/historico#h-{it["id"]}',
                          **({"tocar": url_arquivo(it, m)} if m and m.lower().endswith(TOCAVEL) else {}),
                          **({"cliente": it["marca"]} if it["marca"] else {})})
        return saida

    casca.registrar_busca(fonte_historico)  # mesma função a cada montagem: troca, não duplica
