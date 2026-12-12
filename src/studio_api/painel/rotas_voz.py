"""Rotas do estúdio de voz no painel: Biblioteca (/painel/vozes), amostras globais e Criar voz (/painel/voz*).
registrar_voz é chamada de dentro de registrar_painel, depois de tela() (recebe tela, entrar e csrf de lá)."""
from __future__ import annotations

import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from .. import historico
from ..cota import CotaEsgotada
from ..erros import ApiErro
from ..jobs import ESTADOS_FINAIS, ID_JOB
from ..voz_estudio import PedidoFalas, criar_falas
from . import casca, cliente_ativo
from .base import NOME
from .biblioteca import (CSS_BIB, PASTA_AMOSTRAS, corpo_biblioteca, faltando_amostra, favoritas, filtrar,
                         filtros_validos, som, todas_as_vozes, usavel_por)
from .laboratorio import AUDIO_SAIDA
from .protecao import FormularioRecusado, ler_formulario
from .voz import CSS_VOZ, catalogo_para_tela, corpo_criar_voz, estado_da_fala, fala_do_estudio
from .voz_motor import MotorDeVozFora
from .vozes import VERSAO as VERSAO_VOZ
from .vozes import descritores

COMPARACAO = re.compile(r"[0-9a-f]{12}")   # secrets.token_hex(6) do voz_estudio.criar_falas


def registrar_voz(app: FastAPI, *, raiz: Path, entrar: Any, tela: Callable[..., HTMLResponse],
                  csrf: Callable[[], str], nomes_dos_clientes: Callable[[], dict[str, str]],
                  criar_job: Callable[..., dict[str, Any]] | None, criar_fala: Callable[..., dict[str, Any]] | None,
                  ler_job: Callable[[str], dict[str, Any]] | None, jobs: Any, cota: Any) -> None:
    vozes_dir = raiz / "vozes-omni"
    clientes_dir = raiz / "clientes"

    def recusa(status: int, mensagem: str) -> JSONResponse:
        return JSONResponse({"erro": mensagem}, status_code=status)

    # ---- Biblioteca

    @app.get("/painel/vozes", response_class=HTMLResponse, dependencies=[Depends(entrar)], include_in_schema=False)
    def biblioteca(request: Request) -> HTMLResponse:
        nomes = nomes_dos_clientes()
        todas = todas_as_vozes(vozes_dir)
        grupos = sorted({v["grupo"] for v in todas})
        favs = favoritas(clientes_dir, nomes)
        filtros = filtros_validos(request.query_params, nomes, grupos)
        corpo = corpo_biblioteca(vozes=filtrar(todas, filtros, favs), total=len(todas), favs=favs, filtros=filtros,
                                 cliente=cliente_ativo.ler(request, nomes), nomes=nomes, grupos=grupos,
                                 faltando=len(faltando_amostra(todas)), csrf_token=csrf())
        return tela(request, "Vozes", corpo, "vozes", global_=True, css=CSS_BIB, scripts=("filtros.js", "voz.js"))

    @app.get("/painel/amostra/{grupo}/{slug}/{arquivo}", dependencies=[Depends(entrar)], include_in_schema=False)
    def ouvir_amostra(grupo: str, slug: str, arquivo: str) -> FileResponse:
        versao = arquivo.removesuffix(".wav")
        if not (NOME.fullmatch(grupo) and grupo != PASTA_AMOSTRAS and NOME.fullmatch(slug)
                and arquivo.endswith(".wav") and VERSAO_VOZ.fullmatch(versao)):
            raise HTTPException(404, "amostra não encontrada")
        alvo = vozes_dir / PASTA_AMOSTRAS / grupo / slug / arquivo
        if not alvo.is_file():
            raise HTTPException(404, "amostra não encontrada")
        return FileResponse(alvo, media_type="audio/wav", headers={"cache-control": "private, max-age=300"})

    # trava em memória: voz_id -> job amostra-voz aberto que este painel criou. A lista de jobs pode vir do cache
    # (ainda sem o job do clique anterior); com a trava, um clique duplo nunca cria dois jobs para a mesma voz.
    amostras_abertas: dict[str, str] = {}
    trava_amostras = threading.Lock()

    def amostra_aberta(job_id: str) -> bool:
        try:
            return jobs.ler(job_id).get("status") not in ESTADOS_FINAIS
        except ApiErro:
            return False

    @app.post("/painel/vozes/amostras", dependencies=[Depends(entrar)], include_in_schema=False)
    async def pedir_amostras(request: Request) -> JSONResponse:
        """Um job amostra-voz por voz sem amostra da versão ativa (no máximo um aberto por voz_id)."""
        try:
            await ler_formulario(request, csrf())
        except FormularioRecusado as r:
            return recusa(r.status, r.mensagem)
        if criar_job is None or jobs is None:
            return recusa(503, "a central não passou a fila para o painel")
        criados, erros = 0, []
        with trava_amostras:
            for voz_id, job_id in list(amostras_abertas.items()):
                if not amostra_aberta(job_id):
                    del amostras_abertas[voz_id]
            abertos = {jobs.parametros(j["id"]).get("voz_id") for j in jobs.nao_finalizados()
                       if j.get("capacidade") == "amostra-voz"} | set(amostras_abertas)
            for v in todas_as_vozes(vozes_dir):
                if v.get("amostra_global") or v["voz_id"] in abertos:
                    continue
                try:
                    job = criar_job("amostra-voz", {"voz_id": v["voz_id"], "versao": v["versao"]})
                except ApiErro as erro:
                    erros.append(f"{v['nome']}: {erro.mensagem}")
                    continue
                criados += 1
                if isinstance(job, dict) and isinstance(job.get("id"), str):
                    amostras_abertas[v["voz_id"]] = job["id"]
        return JSONResponse({"criados": criados, "erros": erros[:10]})

    # ---- Criar voz

    def cliente_valido(valor: str | None) -> str | None:
        return valor if valor and valor in nomes_dos_clientes() else None

    @app.get("/painel/voz", response_class=HTMLResponse, dependencies=[Depends(entrar)], include_in_schema=False)
    def criar_voz(request: Request, voz: str = "") -> HTMLResponse:
        ativo = cliente_ativo.ler(request, nomes_dos_clientes())
        corpo = corpo_criar_voz(ativo, voz[:100], csrf())
        return tela(request, "Criar voz", corpo, "voz", css=CSS_VOZ, scripts=("tags.js", "voz.js"))

    @app.get("/painel/voz/catalogo", dependencies=[Depends(entrar)], include_in_schema=False)
    async def catalogo_voz(request: Request, cliente: str = "") -> JSONResponse:
        """Vozes (OmniVoice + Voicebox) e tags liberadas, do motor; a página carrega isto depois de abrir."""
        catalogo = getattr(request.app.state, "catalogo_voz", None)
        if catalogo is None:
            return JSONResponse({"vozes": [], "tags": None, "aviso": "a central não passou a fila para o painel",
                                 "fora": True})
        dados, aviso = await run_in_threadpool(catalogo.ler, cliente_valido(cliente))
        corpo = catalogo_para_tela(dados) if dados else {"vozes": [], "tags": None}
        return JSONResponse({**corpo, "aviso": aviso, "fora": dados is None})

    @app.post("/painel/voz/gerar", dependencies=[Depends(entrar)], include_in_schema=False)
    async def gerar_voz(request: Request) -> JSONResponse:
        try:
            campos = await ler_formulario(request, csrf())
        except FormularioRecusado as r:
            return recusa(r.status, r.mensagem)
        cliente = cliente_valido(campos.get("cliente"))
        if cliente is None:
            return recusa(400, "escolha um cliente para gerar (a pronúncia e as vozes são dele)")
        if criar_fala is None or cota is None:
            return recusa(503, "a central não passou a fila e a cota para o painel")
        try:
            pedido = PedidoFalas(
                texto=campos.get("texto", ""), vozes=[v for v in campos.get("vozes", "").splitlines() if v.strip()],
                cliente=cliente, dono_vozes=cliente, pronuncia_cliente=cliente,
                velocidade=float(campos["velocidade"]) if campos.get("velocidade") else None,
                estilo=campos.get("estilo") or "natural",
                semente=int(campos["semente"]) if campos.get("semente") else None,
                nova_semente=campos.get("nova_semente") == "1")
        except (ValidationError, ValueError) as erro:
            detalhe = erro.errors()[0]["msg"] if isinstance(erro, ValidationError) else str(erro)
            return recusa(400, f"pedido inválido: {detalhe}")
        try:
            resposta = criar_falas(pedido, criar=criar_fala, cota=cota)
        except CotaEsgotada as esgotada:
            return recusa(429, str(esgotada))
        # "Tentar de novo" de uma linha manda a comparação de onde veio: o job novo entra nela
        if COMPARACAO.fullmatch(campos.get("comparacao") or ""):
            resposta["comparacao"] = campos["comparacao"]
        for fala in resposta["falas"]:
            if fala.get("job_id"):
                historico.marcar(raiz / "trabalho" / fala["job_id"], comparacao=resposta["comparacao"])
        return JSONResponse(resposta)

    def pasta_da_fala(job_id: str) -> Path | None:
        if not ID_JOB.fullmatch(job_id):
            return None
        pasta = raiz / "trabalho" / job_id
        return pasta if fala_do_estudio(pasta) else None

    @app.get("/painel/voz/estado", dependencies=[Depends(entrar)], include_in_schema=False)
    def estado_voz(jobs: str = "") -> JSONResponse:
        ids = [j for j in jobs.split(",") if j][:8]
        pastas = [pasta_da_fala(j) for j in ids]
        if not ids or any(p is None for p in pastas) or ler_job is None:
            return recusa(400, "jobs inválidos")
        falas = []
        for job_id, pasta in zip(ids, pastas):
            try:
                status = ler_job(job_id)
            except ApiErro as erro:
                status = {"status": "erro", "erro": {"mensagem": erro.mensagem}}
            falas.append(estado_da_fala(job_id, status, pasta))
        return JSONResponse({"falas": falas})

    @app.get("/painel/voz/saida/{job_id}/{arquivo}", dependencies=[Depends(entrar)], include_in_schema=False)
    def saida_voz(job_id: str, arquivo: str, baixar: str = "") -> FileResponse:
        pasta = pasta_da_fala(job_id)
        if pasta is None or not AUDIO_SAIDA.fullmatch(arquivo) or not (pasta / "saida" / arquivo).is_file():
            raise HTTPException(404, "áudio não encontrado")
        alvo = pasta / "saida" / arquivo
        tipo = "audio/mpeg" if arquivo.endswith(".mp3") else "audio/wav"
        if baixar:
            return FileResponse(alvo, media_type=tipo, filename=f"{job_id}-{arquivo}")
        return FileResponse(alvo, media_type=tipo)

    @app.get("/painel/voz/pronuncia", dependencies=[Depends(entrar)], include_in_schema=False)
    async def pronuncia_voz(request: Request, cliente: str = "") -> JSONResponse:
        dono = cliente_valido(cliente)
        if dono is None:
            return JSONResponse({"regras": [], "aviso": "escolha um cliente para ver a pronúncia dele"})
        leve = getattr(request.app.state, "leve_voz", None)
        if leve is None:
            return JSONResponse({"regras": [], "aviso": "a central não passou a fila para o painel"})
        try:
            dados = await run_in_threadpool(leve.rodar, "pronuncia",
                                            {"acao": "listar", "cliente": dono}, "pronuncia.json")
        except MotorDeVozFora as fora:
            return JSONResponse({"regras": [], "aviso": f"motor de voz fora do ar: {fora}"})
        termos = (dados.get("dicionario") or {}).get("termos") or {}
        regras = [{"termo": t, "falado": f} for t, f in sorted(termos.items(), key=lambda x: x[0].casefold())
                  if isinstance(t, str) and isinstance(f, str)]
        return JSONResponse({"regras": regras})

    @app.post("/painel/voz/pronuncia", dependencies=[Depends(entrar)], include_in_schema=False)
    async def mudar_pronuncia(request: Request) -> JSONResponse:
        try:
            campos = await ler_formulario(request, csrf())
        except FormularioRecusado as r:
            return recusa(r.status, r.mensagem)
        dono, acao = cliente_valido(campos.get("cliente")), campos.get("acao")
        termo = (campos.get("termo") or "").strip()[:80]
        if dono is None or acao not in ("adicionar", "remover") or not termo:
            return recusa(400, "pedido de pronúncia inválido")
        parametros = {"acao": acao, "cliente": dono, "termo": termo}
        if acao == "adicionar":
            falar_como = (campos.get("falar_como") or "").strip()[:120]
            if not falar_como:
                return recusa(400, "diga como falar o termo")
            parametros["falar_como"] = falar_como
        leve = getattr(request.app.state, "leve_voz", None)
        if leve is None:
            return recusa(503, "a central não passou a fila para o painel")
        try:
            await run_in_threadpool(leve.rodar, "pronuncia", parametros, "pronuncia.json")
        except MotorDeVozFora as fora:
            return recusa(503, f"motor de voz fora do ar: {fora}")
        return JSONResponse({"ok": True})

    # ---- busca da casca: "usar voz" leva ao Criar voz com a voz marcada (só compartilhadas e do cliente ativo)
    def fonte_vozes(q: str, cliente: cliente_ativo.ClienteAtivo) -> list[dict[str, Any]]:
        termo = casca.normalizar(q.strip())
        if len(termo) < 2 or cliente.id is None:
            return []
        itens = []
        for v in todas_as_vozes(vozes_dir):
            if usavel_por(v, cliente.id) and termo in casca.normalizar(v["nome"]):
                url, _ = som(v)
                itens.append({"grupo": "Usar voz", "titulo": v["nome"], "sub": descritores(v) or "voz",
                              "url": "/painel/voz?" + urlencode({"voz": v["nome"]}), "tocar": url})
                if len(itens) == 5:
                    break
        return itens

    casca.registrar_busca(fonte_vozes)
