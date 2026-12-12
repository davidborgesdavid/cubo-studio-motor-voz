"""Painel dos clientes (/painel): marca, vozes, receitas e vídeos de cada cliente, para ver e escolher.

Não grava nada em clientes/: apagar (tela do cliente) só cria o job videos-apagar no motor. Senha própria (HTTP Basic, usuário "david"); só o hash SHA-256 da senha fica na configuração
(STUDIO_PAINEL_SENHA_SHA256). Sem hash configurado, o painel não existe (404).

Lê clientes/ e vozes-omni/ montados só para leitura. Arquivos servidos só de pastas liberadas (marca/, receitas/,
projetos/<p>/entregas/ e as prévias projetos/<p>/.tmp/previa-*.mp4), só com extensão de mídia. Lista de permitidos de
vozes: só as vozes do estúdio (desenhadas e clones, pelo campo `origem` ou, nas antigas, pela descrição); qualquer
outro nome de voz vira "outra voz".
"""
from __future__ import annotations

import hashlib
import math
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from starlette.concurrency import run_in_threadpool

from .base import (COMPARTILHADAS, MIDIA, NOME, USUARIO, _caminho_do_cliente, _e, _json, _lista_de_nomes,
                   liberado)
from . import casca
from . import cliente_ativo
from .estilo import CSS_LAB, JS_LAB, cabecalho, pagina
from .protecao import (FormularioRecusado, LimiteTentativas, conferir_binario, gerar_csrf, ip_do_pedido,
                       ler_formulario)
from ..arquivos import GrandeDemais, gravar_limitado
from ..erros import ApiErro
from ..jobs import ID_JOB
from ..quadro import ROTULOS, TRANSICOES, Revisoes, jobs_de_video, ultimo_motivo
from .quadro import (COLUNAS, FINAIS, achar_versao, assinatura, chave_de, exigir_aprovavel, montar_colunas,
                     registro_de)
from .quadro_estilo import CSS_QUADRO, JS_QUADRO
from .quadro_html import cartoes, fatia, ha, pagina_quadro, painel_versao
from .apagar import (APAGANDO, CAPACIDADE, CSS_APAGAR, DIALOGO, JS_APAGAR, MODOS, RESERVADOS, apagares_abertos,
                     area_apagar, estado_do_job, job_de_apagar, pagina_confirmacao)
from .cliente import (CSS_CLIENTE, CacheTamanhos, espaco_do_cliente, projetos_do_cliente, recolhido, secao_produzido,
                      texto_bytes)
from .editor import ENTRADA, area_editor, registrar_editor, sessoes_abertas, tem_composicao
from . import laboratorio as lab
from .laboratorio import (AUDIO_SAIDA, CORPO_LAB_MAX, PASTA_AMOSTRAS, PedidoInvalido, corpo_lab, entrada_do_lab,
                          estado_lab, extensao_da_amostra, job_do_lab, limpar_amostras, montar_pedidos)
from .historico_rotas import registrar_historico
from .rotas_voz import registrar_voz
from .voz_motor import CatalogoMotor, LeveDoMotor
from .motores import CSS_MOTORES, corpo_motores, dados_motores
from .uso import registrar_uso
from .receitas import receitas_do_cliente, secao_receitas
from .revisao import pagina_comparar, pagina_revisao, versoes
from .vozes import (_atributos, _cartao_voz, corpo_catalogo, listar_vozes,  # noqa: F401
                    nome_visivel, nomes_desenhados, nomes_visiveis, referencia_ativa, referencia_da_versao,
                    visivel_efetiva, VERSAO as VERSAO_VOZ)


# compatível com o CSS/JS inline das páginas
CSP = ("default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'self' 'unsafe-inline'; "
       "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
CACHE_VERSOES_S = 10.0  # listagem de versões do quadro: novidade aparece em até 10 s
RELOGIO_CACHE = time.monotonic
RELOGIO_TENTATIVAS = time.monotonic  # limite de senha errada (os testes trocam)


def registrar_painel(app: FastAPI, raiz: Path, senha_sha256: str | None, revisoes: Revisoes | None = None,
                     relogio: Callable[[], datetime] | None = None,
                     criar_job: Callable[..., dict[str, Any]] | None = None,
                     ler_job: Callable[[str], dict[str, Any]] | None = None, jobs: Any = None,
                     editor: Any = None, trava_projetos: Any = None, historico_geracoes: Any = None,
                     cota_diaria: Any = None, criar_apagar: Callable[..., dict[str, Any]] | None = None,
                     criar_fala: Callable[[dict[str, Any], str], dict[str, Any]] | None = None) -> None:
    """criar_job/ler_job/jobs: a central (app.py) passa as funções dela; sem elas, apagar responde 503.
    criar_job(capacidade, parametros, entradas=(), marca=None): o laboratório passa as entradas do clonar-voz;
    marca = a pasta do cliente (histórico e cota).
    historico_geracoes/cota_diaria/criar_apagar: o histórico (studio_api.historico), a cota do dia e o criar do
    videos-apagar de uma versão (plano B).
    criar_fala(parametros, cliente): um job `falar` com o cliente ativo como dono (Criar voz, plano C; a cota e o
    histórico contam pela marca, parametros.pronuncia_cliente).
    editor: ConfigEditor (painel/editor.py) ou None (editor no Studio desligado)."""
    revisoes = revisoes or Revisoes(raiz / "trabalho", clientes_dir=raiz / "clientes")
    relogio = relogio or (lambda: datetime.now(UTC))
    clientes_dir = raiz / "clientes"
    vozes_dir = raiz / "vozes-omni"
    basico = HTTPBasic(realm="cubo-studio painel", auto_error=False)
    tentativas = LimiteTentativas(relogio=lambda: RELOGIO_TENTATIVAS())

    def entrar(request: Request, credenciais: HTTPBasicCredentials | None = Depends(basico)) -> None:
        """Senha do painel (e do Studio). 10 senhas erradas em 10 min do mesmo IP: 429 para esse IP por 15 min."""
        if not senha_sha256:
            raise HTTPException(404, "Not Found")
        ip = ip_do_pedido(request)
        falta = tentativas.bloqueado(ip)
        if falta:
            raise HTTPException(429, f"muitas senhas erradas deste endereço; espere {math.ceil(falta / 60)} min e "
                                     "tente de novo com a senha certa", headers={"Retry-After": str(falta)})
        ok = credenciais is not None and secrets.compare_digest(credenciais.username.encode(), USUARIO.encode()) \
            and secrets.compare_digest(hashlib.sha256(credenciais.password.encode()).hexdigest(), senha_sha256.lower())
        if not ok:
            if credenciais is not None:  # sem credencial é o navegador pedindo a senha, não um erro
                tentativas.falhou(ip)
            raise HTTPException(401, "senha do painel", headers={"WWW-Authenticate": 'Basic realm="cubo-studio painel"'})
        tentativas.acertou(ip)

    @app.middleware("http")
    async def cabecalhos_do_painel(request: Request, chamar):  # type: ignore[no-untyped-def]
        resposta = await chamar(request)
        caminho = request.url.path
        if caminho == "/painel" or caminho.startswith("/painel/"):
            # estático da casca (casca.css/js, player.js...): cache curto; o ?v=<hash> troca o endereço a cada versão
            if not (caminho.startswith("/painel/estatico/") and resposta.status_code == 200):
                resposta.headers["Cache-Control"] = "private, no-store"
            # a entrada do Studio (painel/editor.py) leva a CSP dela: o Studio usa iframes, workers e fontes que a
            # CSP do painel bloquearia
            if resposta.headers.get("content-type", "").startswith("text/html") and caminho != ENTRADA:
                resposta.headers["Content-Security-Policy"] = CSP
        return resposta

    def pasta_cliente(cliente: str) -> Path:
        pasta = clientes_dir / cliente
        if not NOME.fullmatch(cliente) or not (pasta / "cliente.json").is_file():
            raise HTTPException(404, "cliente não encontrado")
        return pasta

    def arquivo_url(cliente: str, rel: str) -> str:
        return f"/painel/arquivo/{cliente}/{quote(rel)}"

    @app.get("/painel", dependencies=[Depends(entrar)], include_in_schema=False)
    def inicio() -> RedirectResponse:
        """A entrada do estúdio é Criar voz (do cliente ativo); sem nenhum cliente cadastrado, a lista de clientes."""
        return RedirectResponse("/painel/voz" if nomes_dos_clientes() else "/painel/clientes", status_code=303)

    @app.get("/painel/estatico/{arquivo}", dependencies=[Depends(entrar)], include_in_schema=False)
    def estatico(arquivo: str) -> Response:
        """CSS e JS da casca (painel/estatico/). Só os nomes de casca.ESTATICOS; o nome nunca vira caminho livre."""
        tipo = casca.ESTATICOS.get(arquivo)
        if tipo is None:
            raise HTTPException(404, "arquivo não encontrado")
        return Response((casca.PASTA_ESTATICO / arquivo).read_bytes(), media_type=tipo,
                        headers={"Cache-Control": casca.CACHE_ESTATICO, "X-Content-Type-Options": "nosniff"})

    @app.get("/painel/revisao", response_class=HTMLResponse, dependencies=[Depends(entrar)], include_in_schema=False)
    def revisao(request: Request, tipo: str = "") -> HTMLResponse:
        cliente = filtro_da_tela(request)
        tipo = tipo if tipo in ("previa", "entrega") else ""
        lista = versoes(clientes_dir, nomes_visiveis(vozes_dir))
        nomes = sorted({(v.cliente, v.cliente_nome) for v in lista}, key=lambda x: x[1].casefold())
        return tela(request, "Revisão", pagina_revisao(lista, cliente, tipo, nomes), "revisao")

    @app.get("/painel/comparar", response_class=HTMLResponse, dependencies=[Depends(entrar)], include_in_schema=False)
    def comparar(request: Request, a: str, b: str) -> HTMLResponse:
        desenhados = nomes_visiveis(vozes_dir)
        por_chave = {f"{v.cliente}/{v.rel}": v for c in dict.fromkeys(x.split("/", 1)[0] for x in (a, b))
                     for v in versoes(clientes_dir, desenhados, cliente=c)}
        if a not in por_chave or b not in por_chave:
            raise HTTPException(404, "versão não encontrada")
        va, vb = por_chave[a], por_chave[b]
        dono = va.cliente if va.cliente == vb.cliente else cliente_ativo.TODOS  # o topo mostra o dono das versões
        return tela(request, "Comparar", pagina_comparar(va, vb), "revisao", cliente=dono)

    # ---- quadro de revisão
    chave_csrf = secrets.token_bytes(32)  # nova a cada início: um reinício só pede recarregar a página

    def csrf() -> str:
        return gerar_csrf(chave_csrf, senha_sha256)

    if editor is not None and senha_sha256:
        registrar_editor(app, editor, clientes_dir, entrar, csrf, jobs, trava_projetos)

    def nomes_dos_clientes() -> dict[str, str]:
        nomes = {}
        for pasta in sorted(clientes_dir.iterdir()) if clientes_dir.is_dir() else []:
            if NOME.fullmatch(pasta.name):
                c = _json(pasta / "cliente.json")
                if c:
                    nomes[pasta.name] = str(c.get("nome") or pasta.name)
        return nomes

    @app.get("/painel/busca", dependencies=[Depends(entrar)], include_in_schema=False)
    def busca(request: Request, q: str = "") -> JSONResponse:
        """Paleta da casca: {"itens": [{grupo, titulo, sub, url}, ...]} (no máximo 14). Vozes: só as do catálogo."""
        nomes = nomes_dos_clientes()
        vozes = sorted(listar_vozes(vozes_dir, COMPARTILHADAS), key=lambda v: v["nome"].casefold())
        return JSONResponse({"itens": casca.buscar(q[:200], cliente_ativo.ler(request, nomes), nomes, vozes)})

    def tela(request: Request, titulo: str, corpo: str, ativo: str, *, global_: bool = False,
             cliente: str | None = None, css: str = "", js: str = "", cabeca: str = "",
             scripts: tuple[str, ...] = (), cota: tuple[int, int] | None = None,
             avisos_menu: dict[str, str] | None = None, status_code: int = 200) -> HTMLResponse:
        """Toda tela do painel passa por aqui: o cliente ativo (cookie/?cliente=, ou `cliente`, na tela de um
        cliente), a lista do seletor, o CSRF do seletor e a casca. Os planos B e C acrescentam a cota e os avisos
        do menu aqui (um lugar só para todas as telas)."""
        nomes = nomes_dos_clientes()
        ativo_ = (cliente_ativo.escolher(cliente, nomes) if cliente else None) or cliente_ativo.ler(request, nomes)
        # plano B: a cota do dia do cliente ativo e o "N expiram" do menu, num lugar só para todas as telas
        if cota is None and cota_diaria is not None and ativo_.id is not None:
            situacao = cota_diaria.situacao(ativo_.id)
            cota = (situacao["usado"], situacao["limite"])
        if historico_geracoes is not None:
            expiram = historico_geracoes.quantos_expiram(ativo_.id)
            if expiram:
                avisos_menu = {"historico": f"{expiram} expira{'m' if expiram != 1 else ''}", **(avisos_menu or {})}
        lista = sorted(nomes.items(), key=lambda x: (x[1].casefold(), x[0]))
        return HTMLResponse(casca.pagina(titulo=titulo, corpo=corpo, ativo=ativo, cliente=ativo_, clientes=lista,
                                         global_=global_, cota=cota, avisos_menu=avisos_menu, scripts=scripts,
                                         csrf=csrf(), css=css, js=js, cabeca=cabeca),
                            status_code=status_code)

    @app.post("/painel/cliente-ativo", dependencies=[Depends(entrar)], include_in_schema=False)
    async def trocar_cliente(request: Request) -> Response:
        """Seletor da casca: grava o cookie do cliente ativo e volta para a página de onde veio (mesmo host)."""
        def falha(status: int, mensagem: str) -> Response:
            return pagina("Cliente · Cubo Studio", f'<h1>Não deu para trocar de cliente</h1><p>{_e(mensagem)}</p>'
                          '<p><a class="botao-sec" href="/painel">voltar</a></p>', status_code=status)

        try:
            campos = await ler_formulario(request, csrf())
        except FormularioRecusado as recusa:
            return falha(recusa.status, recusa.mensagem)
        escolhido = cliente_ativo.escolher(campos.get("cliente", ""), nomes_dos_clientes())
        if escolhido is None:
            return falha(400, "cliente não encontrado")
        resposta = RedirectResponse(cliente_ativo.voltar_para(request, escolhido.id), status_code=303)
        cliente_ativo.gravar(resposta, escolhido.id)
        return resposta

    if ler_job is not None and criar_job is not None:  # jobs leves do motor de voz (catálogo e pronúncia)
        app.state.leve_voz = LeveDoMotor(raiz, lambda capacidade, parametros: criar_job(capacidade, parametros),
                                         ler_job)
        app.state.catalogo_voz = CatalogoMotor(app.state.leve_voz)
    registrar_voz(app, raiz=raiz, entrar=entrar, tela=tela, csrf=csrf, nomes_dos_clientes=nomes_dos_clientes,
                  criar_job=criar_job, criar_fala=criar_fala, ler_job=ler_job, jobs=jobs, cota=cota_diaria)

    if historico_geracoes is not None:
        registrar_historico(app, historico=historico_geracoes, entrar=entrar, csrf=csrf, tela=tela,
                            nomes_dos_clientes=nomes_dos_clientes, criar_job=criar_job,
                            criar_apagar=criar_apagar, relogio=relogio)
    if cota_diaria is not None:
        registrar_uso(app, cota=cota_diaria, entrar=entrar, csrf=csrf, tela=tela,
                      nomes_dos_clientes=nomes_dos_clientes)

    @app.get("/painel/motores", response_class=HTMLResponse, dependencies=[Depends(entrar)], include_in_schema=False)
    def fila_e_motores(request: Request) -> HTMLResponse:
        """Só leitura: jobs rodando, a fila e os terminados nas últimas 24 h (arquivos da central, sem rede)."""
        if jobs is None:
            corpo = '<p class="vazio">O painel não está ligado à central de jobs.</p>'
        else:
            agora = relogio()
            corpo = corpo_motores(dados_motores(jobs, nomes_dos_clientes(), agora), agora)
        return tela(request, "Fila e motores", corpo, "motores", global_=True, css=CSS_MOTORES,
                    scripts=("motores.js",))

    tamanhos = CacheTamanhos()  # tamanho de cada projeto (scandir), por assinatura da pasta + TTL
    cache_versoes: dict[tuple[str, frozenset[str]], tuple[float, list]] = {}
    trava_cache = threading.Lock()

    def versoes_em_cache(cliente: str) -> list:
        """versoes() com TTL curto: a página, o "ver mais" e o painel lateral não varrem o disco a cada pedido.
        Só a listagem fica em cache; o status (revisoes.json) é relido sempre que o arquivo muda."""
        desenhados = frozenset(nomes_visiveis(vozes_dir))
        chave, agora = (cliente, desenhados), RELOGIO_CACHE()
        with trava_cache:
            achado = cache_versoes.get(chave)
            if achado and agora - achado[0] < CACHE_VERSOES_S:
                return achado[1]
        lista = versoes(clientes_dir, desenhados, cliente=cliente or None)
        with trava_cache:
            if len(cache_versoes) > 64:
                cache_versoes.clear()
            cache_versoes[chave] = (agora, lista)
        return lista

    def dados_quadro(cliente: str, finais: bool) -> tuple[dict[str, list], dict, dict[str, str]]:
        lista = versoes_em_cache(cliente)
        todas = revisoes.todas()
        jobs = jobs_de_video(raiz / "trabalho", relogio())
        return montar_colunas(lista, todas, jobs, finais, cliente), todas, nomes_dos_clientes()

    def filtro_cliente(cliente: str) -> str:
        return cliente if NOME.fullmatch(cliente or "-") else ""

    def filtro_da_tela(request: Request) -> str:
        """Revisão e Quadro: a mesma regra da casca (cliente_ativo.ler: ?cliente=, cookie, primeiro por nome).
        ?cliente= vazio ou que não é cliente cai no cookie; "" = todos os clientes (id None)."""
        return cliente_ativo.ler(request, nomes_dos_clientes()).id or ""

    @app.get("/painel/quadro", response_class=HTMLResponse, dependencies=[Depends(entrar)], include_in_schema=False)
    def quadro(request: Request, finais: str = "") -> HTMLResponse:
        cliente, ver_finais = filtro_da_tela(request), finais == "1"
        colunas, todas, nomes = dados_quadro(cliente, ver_finais)
        corpo = pagina_quadro(colunas, relogio().timestamp(), csrf(), todas, nomes, cliente, ver_finais)
        if revisoes.ler().ilegivel:
            corpo = ('<p class="erro" role="alert">Atenção: arquivo de revisões ilegível (trabalho/revisao/revisoes.json). '
                     'O quadro mostra tudo em Produzido e não grava mudanças até o arquivo ser consertado.</p>' + corpo)
        return tela(request, "Quadro", corpo, "revisao", css=CSS_QUADRO, js=JS_QUADRO)

    @app.get("/painel/quadro/coluna", response_class=HTMLResponse, dependencies=[Depends(entrar)],
             include_in_schema=False)
    def quadro_coluna(coluna: str, depois: str = "", cliente: str = "") -> HTMLResponse:
        """Fragmento com os próximos 20 cartões da coluna (ou os 20 primeiros, sem `depois`)."""
        if coluna not in COLUNAS + FINAIS:
            raise HTTPException(404, "coluna não encontrada")
        cliente = filtro_cliente(cliente)
        if coluna in ("fila", "produzindo"):  # refresh automático: só os jobs, sem varrer as versões
            todas, nomes = {}, nomes_dos_clientes()
            itens = [j for j in jobs_de_video(raiz / "trabalho", relogio())
                     if j["coluna"] == coluna and (not cliente or j["cliente"] == cliente)]
        else:
            colunas, todas, nomes = dados_quadro(cliente, True)
            itens = colunas[coluna]
        try:
            pagina_, proximo, restantes = fatia(itens, depois[:300])
        except KeyError:
            return HTMLResponse('<li class="vazio">A coluna mudou; recarregue a página.</li>', status_code=409)
        corpo = cartoes(pagina_, relogio().timestamp(), csrf(), todas, nomes) or \
            ('' if depois else '<li class="vazio">nada aqui</li>')
        return HTMLResponse(corpo, headers={"X-Depois": quote(proximo, safe="/"), "X-Restantes": str(restantes),
                                            "X-Total": str(len(itens))})

    @app.get("/painel/quadro/versao", response_class=HTMLResponse, dependencies=[Depends(entrar)],
             include_in_schema=False)
    def quadro_versao(request: Request, chave: str, parcial: str = "") -> HTMLResponse:
        cliente = chave.split("/", 1)[0] if isinstance(chave, str) else ""
        if not NOME.fullmatch(cliente):
            raise HTTPException(404, "versão não encontrada")
        lista = versoes_em_cache(cliente)  # uma varredura (ou nenhuma, se está em cache) para achar e comparar
        v = achar_versao(clientes_dir, None, chave, lista)
        if v is None:
            raise HTTPException(404, "versão não encontrada")
        registro = registro_de(revisoes.todas(), v) or {}
        anteriores = [x for x in lista if x.projeto == v.projeto and x.mtime < v.mtime]
        corpo = painel_versao(v, registro.get("status", "produzido"), registro.get("historico") or [],
                              ultimo_motivo(registro), anteriores[0] if anteriores else None,
                              csrf(), relogio().timestamp())
        if parcial == "1":
            return HTMLResponse(corpo)
        return tela(request, v.nome, f'<div class="lateral-pagina">{corpo}</div>', "revisao", cliente=v.cliente,
                    css=CSS_QUADRO, js=JS_QUADRO)

    def destino_do_quadro(voltar: str | None, request: Request) -> str:
        """Sem JS, mover e "Cancelar" voltam à visão de onde o usuário veio, com o mesmo filtro: o campo oculto
        "voltar" (da página de confirmação) ou o Referer; só endereços do painel; senão, o quadro."""
        for achado in (cliente_ativo.caminho_do_painel(voltar), cliente_ativo.origem(request)):
            if achado and not achado.split("?", 1)[0].startswith("/painel/quadro/mover"):
                return achado
        return "/painel/quadro"

    @app.post("/painel/quadro/mover", dependencies=[Depends(entrar)], include_in_schema=False)
    async def quadro_mover(request: Request) -> Response:
        por_fetch = request.headers.get("x-quadro") == "fetch"
        destino = destino_do_quadro(None, request)

        def pedir_confirmacao(v: Any, campos: dict[str, str]) -> Response:
            """Aprovar pede confirmação: com JS, o diálogo do quadro; sem JS, esta página."""
            if por_fetch:
                return JSONResponse({"ok": False, "confirmar": True, "mensagem": "confirme a aprovação"},
                                    status_code=409)
            ocultos = "".join(f'<input type="hidden" name="{k}" value="{_e(campos.get(k, ""))}">'
                              for k in ("chave", "de", "csrf"))
            # o "Sim, aprovar" sai desta página (o Referer passa a ser /painel/quadro/mover): a volta vai no campo
            ocultos += f'<input type="hidden" name="voltar" value="{_e(destino)}">'
            return pagina("Aprovar · Cubo Studio",
                          f'<h1>Aprovar {_e(v.nome)}?</h1><p class="sub">{_e(v.cliente_nome)} · {_e(v.projeto)}</p>'
                          f'<form method="post" action="/painel/quadro/mover" class="acoes">{ocultos}'
                          f'<input type="hidden" name="para" value="aprovado">'
                          f'<input type="hidden" name="confirmado" value="1"><button type="submit">Sim, aprovar</button>'
                          f'<a class="botao-sec" href="{_e(destino)}">Cancelar</a></form>', "/painel/quadro",
                          css=CSS_QUADRO)

        def falha(status: int, mensagem: str) -> Response:
            if por_fetch:
                return JSONResponse({"ok": False, "mensagem": mensagem}, status_code=status)
            return pagina("Quadro · Cubo Studio", f'<h1>Não deu para mover</h1><p>{_e(mensagem)}</p>'
                          f'<p><a class="botao-sec" href="{_e(destino)}">voltar ao quadro</a></p>', "/painel/quadro",
                          css=CSS_QUADRO, status_code=status)

        try:
            campos = await ler_formulario(request, csrf())
        except FormularioRecusado as recusa:
            return falha(recusa.status, recusa.mensagem)
        destino = destino_do_quadro(campos.get("voltar"), request)

        def aplicar() -> Response:
            # varre o disco e pode esperar a trava: roda numa thread, fora do event loop
            v = achar_versao(clientes_dir, nomes_visiveis(vozes_dir), campos.get("chave", ""))
            if v is None:
                return falha(404, "versão não encontrada")
            para = campos.get("para", "")
            try:
                exigir_aprovavel(v, para)  # antes da confirmação: REPROVADA nem chega a perguntar
            except ApiErro as erro:
                return falha(erro.status, erro.mensagem)
            if para == "aprovado" and campos.get("confirmado") != "1" \
                    and "aprovado" in TRANSICOES.get((registro_de(revisoes.todas(), v) or {}).get("status", "produzido"), ()):
                return pedir_confirmacao(v, campos)
            try:
                registro = revisoes.mover(chave_de(v), para, USUARIO, motivo=campos.get("motivo"),
                                          de=campos.get("de") or None, via="painel", agora=relogio(),
                                          arquivo=assinatura(v))
            except ApiErro as erro:
                return falha(erro.status, erro.mensagem)
            de = registro["historico"][-1]["de"]
            mensagem = f"{v.nome} ({v.projeto}) foi para {ROTULOS[para]}"
            if por_fetch:
                return JSONResponse({"ok": True, "chave": chave_de(v), "de": de, "para": para,
                                     "rotulo": ROTULOS[para], "mensagem": mensagem})
            return RedirectResponse(destino, status_code=303)

        return await run_in_threadpool(aplicar)

    def selo_cadastro(pasta: Path, c: dict) -> tuple[str, str]:
        """Selo do cadastro (10/12): com aprovacoes.json, o status que o motor grava em cliente.json (template.status);
        sem ele, _pendente na marca = pendente; senão aprovado (legado). O painel só lê: o hash quem confere é o motor."""
        if (pasta / "aprovacoes.json").is_file():
            t = c.get("template")
            st = t.get("status") if isinstance(t, dict) else None
            st = st if st in ("pendente", "aprovado", "alterado") else "pendente"
            return st, st
        m = _json(pasta / "marca" / "marca.json") or {}
        return ("pendente", "pendente") if "_pendente" in m else ("aprovado", "aprovado (legado)")

    @app.get("/painel/clientes", response_class=HTMLResponse, dependencies=[Depends(entrar)], include_in_schema=False)
    def clientes(request: Request) -> HTMLResponse:
        cartoes, total_proj, pendentes = [], 0, 0
        desenhados = nomes_visiveis(vozes_dir)
        lista = []
        for pasta in sorted(clientes_dir.iterdir()) if clientes_dir.is_dir() else []:
            c = _json(pasta / "cliente.json")
            if not c or not NOME.fullmatch(pasta.name):
                continue
            lista.append((str(c.get("nome") or pasta.name), pasta, c))
        for nome, pasta, c in sorted(lista, key=lambda x: x[0].casefold()):
            n_proj = sum(1 for p in (pasta / "projetos").glob("*/video.json") if not p.parent.name.startswith(".")) \
                if (pasta / "projetos").is_dir() else 0
            total_proj += n_proj
            classe, rotulo = selo_cadastro(pasta, c)
            pendentes += classe != "aprovado"
            voz = _e(nome_visivel(c.get('voz_padrao'), desenhados) or '—')
            insta = f'<span>{_e(c["instagram"])}</span>' if isinstance(c.get("instagram"), str) and c["instagram"] else ""
            cartoes.append(
                f'<a class="cartao cartao-cliente" href="/painel/c/{pasta.name}"><div class="linha"><h3>{_e(nome)}</h3>'
                f'<span class="selo selo-{classe}">{_e(rotulo)}</span></div>'
                f'<p class="dados"><span>{n_proj} projeto{"" if n_proj == 1 else "s"}</span>'
                f'<span>voz padrão: {voz}</span>{insta}</p>'
                f'<span class="ir" aria-hidden="true">abrir cliente →</span></a>')
        corpo = "".join(cartoes) or ('<p class="vazio">Nenhum cliente cadastrado ainda. Peça ao Claude para cadastrar '
                                     'o primeiro (marca, voz padrão e receitas).</p>')
        n = len(cartoes)
        partes = [f"{n} cliente{'' if n == 1 else 's'}", f"{total_proj} projeto{'' if total_proj == 1 else 's'}"]
        if pendentes:
            partes.append(f"{pendentes} cadastro{'' if pendentes == 1 else 's'} a revisar")
        topo = cabecalho("Clientes", " · ".join(partes),
                         extra='<a class="botao-sec" href="/painel/vozes">Catálogo de vozes</a>')
        return tela(request, "Clientes", f'{topo}<h2 class="oculto">Todos os clientes</h2><div class="grade">{corpo}</div>',
                    "clientes", global_=True)

    @app.get("/painel/c/{cliente}", response_class=HTMLResponse, dependencies=[Depends(entrar)], include_in_schema=False)
    def ver_cliente(request: Request, cliente: str, apagando: str = "") -> HTMLResponse:
        pasta = pasta_cliente(cliente)
        c = _json(pasta / "cliente.json")
        m = _json(pasta / _caminho_do_cliente(pasta, c.get("marca"), "marca/marca.json"))
        t = _json(pasta / _caminho_do_cliente(pasta, c.get("template"), "template/template.json"))
        nome_cliente = str(c.get("nome") or cliente)
        agora = time.time()
        receita_padrao = str(t.get("padrao") or "palco")
        projetos = projetos_do_cliente(pasta, tamanhos, receita_padrao, agora)
        espaco = espaco_do_cliente(pasta, projetos, tamanhos)
        classe, rotulo = selo_cadastro(pasta, c)
        insta = _e(c["instagram"]) if isinstance(c.get("instagram"), str) and c["instagram"] else ""
        atalhos = (f'<a class="botao-sec" href="/painel/revisao?cliente={cliente}">Revisar vídeos</a>'
                   f'<a class="botao-sec" href="/painel/quadro?cliente={cliente}">Quadro de aprovação</a>')
        partes = [cabecalho(nome_cliente, insta, migalhas=(("Clientes", "/painel/clientes"),), extra=atalhos,
                            selo=f'<p class="selo-cadastro"><span class="selo selo-{classe}">cadastro {_e(rotulo)}</span></p>')]
        ultimo = projetos[0].produzido_em if projetos else None
        voz_padrao = nome_visivel(c.get("voz_padrao"), nomes_visiveis(vozes_dir)) or "—"
        partes.append(
            '<dl class="resumo">'
            f'<div class="espaco"><dt>Espaço do cliente</dt><dd>{texto_bytes(espaco)}'
            '<span class="sub">medido há pouco; atualiza em alguns minutos</span></dd></div>'
            f'<div><dt>Projetos</dt><dd>{len(projetos)}</dd></div>'
            f'<div><dt>Último vídeo</dt><dd>{ha(agora - ultimo) if ultimo else "—"}</dd></div>'
            f'<div><dt>Voz padrão</dt><dd>{_e(voz_padrao)}</dd></div>'
            f'<div><dt>Receita padrão</dt><dd>{_e(receita_padrao)}</dd></div></dl>')

        # acompanhando um apagar (sem JS: a página se recarrega até o job terminar)
        cabeca = ""
        if apagando and ID_JOB.match(apagando) and job_de_apagar(raiz / "trabalho" / apagando, cliente) and ler_job:
            try:
                st = estado_do_job(ler_job(apagando), raiz / "trabalho" / apagando)
            except ApiErro:
                st = None
            if st:
                alvo = job_de_apagar(raiz / "trabalho" / apagando, cliente)
                if st["estado"] == "apagando":
                    cabeca = '<meta http-equiv="refresh" content="3">'
                partes.append(f'<p class="aviso-apagar estado-apagar {st["estado"]}" role="status">'
                              f'{_e(alvo)}: {_e(st["mensagem"])}</p>')

        # o que acabou de ser produzido, no topo, com os botões de apagar
        abertos = apagares_abertos(jobs, cliente) if jobs is not None else {}
        token = csrf()
        com_editor = editor is not None and senha_sha256
        no_studio = {s.get("projeto") for s in sessoes_abertas(editor) if s.get("cliente") == cliente}             if com_editor else set()

        def extra(p: Any) -> str:
            botao = area_editor(cliente, p.nome, token, p.nome in no_studio)                 if com_editor and tem_composicao(pasta, p.nome) else ""
            return botao + area_apagar(cliente, p, token, abertos.get(p.nome))

        do_cliente = versoes_em_cache(cliente)
        n_receitas = len(receitas_do_cliente(pasta, t)[0])
        padrao = c.get("voz_padrao")
        favoritas = _lista_de_nomes(c.get("vozes"))
        lista = listar_vozes(vozes_dir, cliente)
        por_nome = {v["nome"]: v for v in lista}
        fav = [por_nome[n] for n in favoritas if n in por_nome]
        fav += [v for v in lista if v["grupo"] == cliente and v["nome"] not in favoritas]  # vozes próprias do cliente

        def conta(n: int) -> str:
            return f' <span class="n">{n}</span>'
        partes.append('<nav class="subnav" aria-label="Seções do cliente">'
                      f'<a href="#produzido">Projetos{conta(len(projetos))}</a>'
                      f'<a href="#receitas">Receitas{conta(n_receitas)}</a>'
                      '<a href="#marca">Marca</a>'
                      f'<a href="#vozes">Vozes{conta(len(fav))}</a></nav>')
        partes.append(secao_produzido(cliente, projetos, agora, extra=extra))
        partes.append(DIALOGO)

        # o que muda pouco (identidade do cliente), embaixo e recolhido
        partes.append('<h2 class="titulo-grupo">Identidade do cliente</h2>')
        partes.append(recolhido("Receitas", secao_receitas(cliente, pasta, t, do_cliente).removeprefix("<h2>Receitas</h2>"),
                                "receitas", n_receitas))

        cores = m.get("cores") if isinstance(m.get("cores"), dict) else {}
        sw = "".join(f'<div class="cor"><div style="background:{_e(v)}"></div><span>{_e(k)}<br><code>{_e(v)}</code></span></div>'
                     for k, v in cores.items() if isinstance(v, str) and v.startswith("#") and len(v) in (4, 7))
        fontes = m.get("fontes") if isinstance(m.get("fontes"), dict) else {}
        nomes_f = [f.get("familia") for f in fontes.values() if isinstance(f, dict) and f.get("familia")]
        logo = m.get("logo")
        if isinstance(logo, dict):
            logo = logo.get("principal")
        logo_html = ""
        if isinstance(logo, str) and logo and "\0" not in logo:
            rel = logo if logo.startswith("marca/") else f"marca/{logo}"
            if liberado(rel) and PurePosixPath(rel).suffix.lower() in MIDIA and (pasta / rel).is_file():
                logo_html = f'<p><img class="logo-cliente" src="{arquivo_url(cliente, rel)}" alt="logo de {_e(nome_cliente)}"></p>'
        cta = m.get("cta") if isinstance(m.get("cta"), dict) else {}
        partes.append(recolhido("Marca", f"""{logo_html}<div class="cores">{sw or '<span class="vazio">sem cores</span>'}</div>
<dl class="ficha"><div><dt>Fontes</dt><dd>{_e(', '.join(nomes_f) or '—')}</dd></div><div><dt>Tema</dt><dd>{_e(m.get('tema') or '—')}</dd></div>
<div><dt>CTA</dt><dd>{_e(cta.get('texto') or '—')}{(' · ' + _e(cta.get('apoio'))) if cta.get('apoio') else ''}</dd></div></dl>""",
                                "marca"))

        itens = [_cartao_voz(v, "<span class='selo'>padrão</span>" if v["nome"] == padrao else "") for v in fav]
        faltam = sum(1 for n in favoritas if n not in por_nome)
        aviso = f'<p class="sub">{faltam} favorita(s) não achada(s) no catálogo</p>' if faltam else ""
        partes.append(recolhido("Vozes favoritas", (f'<div class="grade">{"".join(itens)}</div>' if itens else
                      '<p class="vazio">Nenhuma favorita ainda. Escolha 2 ou 3 no catálogo de vozes e peça ao Claude para favoritar.</p>') + aviso +
                      '<p class="sub"><a href="/painel/vozes">ver o catálogo de vozes →</a></p>', "vozes", len(fav)))
        return tela(request, "Marca e receitas", "".join(partes), "marca", cliente=cliente,
                    css=CSS_CLIENTE + CSS_APAGAR, js=JS_APAGAR, cabeca=cabeca)

    @app.post("/painel/c/{cliente}/apagar", dependencies=[Depends(entrar)], include_in_schema=False)
    async def apagar_projeto(cliente: str, request: Request) -> Response:
        """Cria o job videos-apagar (o motor apaga; aqui clientes/ é só leitura). Com JS (X-Painel: fetch): JSON;
        sem JS: página de confirmação e 303 de volta para a tela do cliente, que acompanha o job."""
        por_fetch = request.headers.get("x-painel") == "fetch"

        def falha(status: int, mensagem: str) -> Response:
            if por_fetch:
                return JSONResponse({"ok": False, "mensagem": mensagem}, status_code=status)
            volta = f"/painel/c/{cliente}" if NOME.fullmatch(cliente) else "/painel/clientes"
            return pagina("Apagar · Cubo Studio", f'<h1>Não deu para apagar</h1><p>{_e(mensagem)}</p>'
                          f'<p><a class="botao-sec" href="{volta}">voltar</a></p>', "/painel/clientes",
                          css=CSS_APAGAR, status_code=status)

        try:
            pasta = pasta_cliente(cliente)
        except HTTPException:
            return falha(404, "cliente não encontrado")
        try:
            campos = await ler_formulario(request, csrf())
        except FormularioRecusado as recusa:
            return falha(recusa.status, recusa.mensagem)

        def aplicar() -> Response:
            projeto, modo = campos.get("projeto", ""), campos.get("modo", "")
            if modo not in MODOS:
                return falha(400, "modo inválido (bruto ou tudo)")
            if not NOME.fullmatch(projeto) or projeto in RESERVADOS:
                return falha(400, "nome de projeto inválido")
            dir_projeto = pasta / "projetos" / projeto
            if dir_projeto.is_symlink() or not dir_projeto.is_dir():
                return falha(404, "projeto não encontrado")
            if campos.get("confirmado") != "1":
                if por_fetch:
                    return JSONResponse({"ok": False, "confirmar": True, "mensagem": "confirme antes de apagar"},
                                        status_code=409)
                alvo = next((p for p in projetos_do_cliente(pasta, tamanhos) if p.nome == projeto), None)
                if alvo is None:
                    return falha(404, "projeto não encontrado")
                return pagina("Apagar · Cubo Studio", pagina_confirmacao(cliente, alvo, modo, csrf()),
                              "/painel/clientes", css=CSS_APAGAR)
            if modo == "tudo" and campos.get("confirmacao", "") != projeto:
                return falha(400, f"para apagar o projeto, digite o nome do projeto exatamente: {projeto}")
            if criar_job is None or jobs is None:
                return falha(503, "o painel não está ligado à central de jobs")
            try:  # a central confere, sob a trava dela, que nenhum videos-* do projeto está aberto
                status = criar_job(CAPACIDADE, {"cliente": cliente, "projeto": projeto, "modo": modo})
            except ApiErro as erro:
                return falha(erro.status if erro.status >= 400 else 502,
                             f"não deu para criar o job {CAPACIDADE}: {erro.mensagem}")
            tamanhos.esquecer(dir_projeto)
            if por_fetch:
                return JSONResponse({"ok": True, "job": status["id"], "mensagem": APAGANDO}, status_code=202)
            return RedirectResponse(f"/painel/c/{cliente}?apagando={status['id']}#projeto-{projeto}", status_code=303)

        return await run_in_threadpool(aplicar)

    @app.get("/painel/c/{cliente}/apagar/{job_id}", dependencies=[Depends(entrar)], include_in_schema=False)
    def estado_apagar(cliente: str, job_id: str) -> JSONResponse:
        """Estado do job videos-apagar deste cliente: apagando | concluido (liberados X) | erro."""
        pasta_job = raiz / "trabalho" / job_id
        projeto = job_de_apagar(pasta_job, cliente) if NOME.fullmatch(cliente) and ID_JOB.match(job_id) else None
        if projeto is None or ler_job is None:
            raise HTTPException(404, "job não encontrado")
        try:
            st = estado_do_job(ler_job(job_id), pasta_job)
        except ApiErro:
            raise HTTPException(404, "job não encontrado") from None
        if st["estado"] == "concluido":
            tamanhos.esquecer(clientes_dir / cliente / "projetos" / projeto)
        return JSONResponse({**st, "projeto": projeto})

    # ---- laboratório de vozes (/painel/vozes/lab): cada ação é um job do motor-voz com origem "painel"
    @app.get("/painel/vozes/lab", response_class=HTMLResponse, dependencies=[Depends(entrar)], include_in_schema=False)
    def laboratorio(request: Request) -> HTMLResponse:
        clientes = sorted(nomes_dos_clientes().items(), key=lambda x: x[1].casefold())
        return tela(request, "Laboratório de vozes", corpo_lab(clientes, csrf()), "laboratorio", global_=True,
                    css=CSS_LAB, js=JS_LAB)

    @app.post("/painel/vozes/lab/acao", dependencies=[Depends(entrar)], include_in_schema=False)
    async def lab_acao(request: Request) -> JSONResponse:
        """Formulário da tela (só por fetch, com CSRF) -> um ou mais jobs. Devolve {"ok", "jobs": [ids]}."""
        def falha(status: int, mensagem: str, **extra: Any) -> JSONResponse:
            return JSONResponse({"ok": False, "mensagem": mensagem, **extra}, status_code=status)

        if request.headers.get("x-painel") != "fetch":
            return falha(400, "o laboratório precisa de JavaScript")
        try:
            campos = await ler_formulario(request, csrf(), maximo=CORPO_LAB_MAX)
        except FormularioRecusado as recusa:
            return falha(recusa.status, recusa.mensagem)

        def aplicar() -> JSONResponse:
            try:
                pedidos = montar_pedidos(campos)
            except PedidoInvalido as erro:
                return falha(400, str(erro))
            if any(not entrada_do_lab(raiz, e) for p in pedidos for e in p.entradas):
                return falha(400, "áudio de origem não encontrado; gere ou envie de novo")
            if criar_job is None:
                return falha(503, "o painel não está ligado à central de jobs")
            ids: list[str] = []
            for p in pedidos:
                try:
                    status = criar_job(p.capacidade, p.parametros, p.entradas)
                except ApiErro as erro:  # codigo/detalhes vão junto: com OCUPADO + tentar_em_s a tela tenta de novo
                    return falha(erro.status if erro.status >= 400 else 502,
                                 f"não deu para criar o job {p.capacidade}: {erro.mensagem}",
                                 codigo=erro.codigo, detalhes=erro.detalhes, jobs=ids)  # ids: os que já nasceram
                ids.append(status["id"])
            return JSONResponse({"ok": True, "jobs": ids}, status_code=202)

        return await run_in_threadpool(aplicar)

    @app.get("/painel/vozes/lab/job/{job_id}", dependencies=[Depends(entrar)], include_in_schema=False)
    def lab_estado(job_id: str) -> JSONResponse:
        """Estado de um job do laboratório (origem painel, capacidade de voz); qualquer outro é 404."""
        pasta_job = raiz / "trabalho" / job_id
        if not ID_JOB.match(job_id) or job_do_lab(pasta_job) is None or ler_job is None:
            raise HTTPException(404, "job não encontrado")
        try:
            status = ler_job(job_id)
        except ApiErro:
            raise HTTPException(404, "job não encontrado") from None
        return JSONResponse(estado_lab(job_id, status, pasta_job))

    @app.post("/painel/vozes/lab/amostra", dependencies=[Depends(entrar)], include_in_schema=False)
    async def lab_amostra(request: Request, nome: str = "") -> JSONResponse:
        """Áudio para clonar (corpo binário, até 15 MB) -> trabalho/painel-lab/<data>_<hex>.<ext>. A tela manda o
        caminho devolvido no "salvar" (origem amostra). Envios com mais de 24 h são apagados aqui."""
        try:
            conferir_binario(request, csrf(), maximo=lab.MAX_AMOSTRA_BYTES)
        except FormularioRecusado as recusa:
            return JSONResponse({"ok": False, "mensagem": recusa.mensagem}, status_code=recusa.status)
        ext = extensao_da_amostra(nome)
        if ext is None:
            return JSONResponse({"ok": False, "mensagem": "formato de áudio não aceito (wav, mp3, m4a, ogg, flac, "
                                 "aac, webm, opus)"}, status_code=400)
        pasta = raiz / "trabalho" / PASTA_AMOSTRAS
        await run_in_threadpool(limpar_amostras, pasta, time.time())
        alvo = pasta / f"{relogio():%Y%m%d_%H%M%S}_{secrets.token_hex(4)}.{ext}"
        try:
            total = await gravar_limitado(alvo, request.stream(), lab.MAX_AMOSTRA_BYTES)
        except GrandeDemais:
            return JSONResponse({"ok": False, "mensagem": "áudio grande demais (até 15 MB)"}, status_code=413)
        return JSONResponse({"ok": True, "entrada": alvo.relative_to(raiz).as_posix(), "bytes": total})

    @app.get("/painel/vozes/lab/saida/{job_id}/{arquivo}", dependencies=[Depends(entrar)], include_in_schema=False)
    def lab_saida(job_id: str, arquivo: str, baixar: str = "") -> FileResponse:
        """Áudio da saída de um job do laboratório (origem painel). FileResponse responde Range (player e download)."""
        if not (ID_JOB.match(job_id) and AUDIO_SAIDA.fullmatch(arquivo)):
            raise HTTPException(404, "arquivo não encontrado")
        pasta_job = raiz / "trabalho" / job_id
        if job_do_lab(pasta_job) is None:
            raise HTTPException(404, "arquivo não encontrado")
        try:
            saida = (pasta_job / "saida").resolve()
            alvo = (saida / arquivo).resolve()
            ok = alvo.is_relative_to(saida) and alvo.is_file()
        except (OSError, ValueError):
            ok = False
        if not ok:
            raise HTTPException(404, "arquivo não encontrado")
        tipo = "audio/mpeg" if alvo.suffix == ".mp3" else "audio/wav"
        cab = {"X-Content-Type-Options": "nosniff"}
        if baixar:
            return FileResponse(alvo, media_type=tipo, headers=cab, filename=f"{job_id}-{arquivo}")
        return FileResponse(alvo, media_type=tipo, headers=cab)

    @app.get("/painel/voz/{grupo}/{arquivo}", dependencies=[Depends(entrar)], include_in_schema=False)
    def ouvir(grupo: str, arquivo: str) -> FileResponse:
        amostra = arquivo.endswith(".amostra.wav")
        slug = arquivo.removesuffix(".amostra.wav") if amostra else arquivo.removesuffix(".wav")
        # nomes e extensão antes de qualquer acesso ao disco (NOME já recusa byte nulo, barra e ..)
        if not (NOME.fullmatch(grupo) and NOME.fullmatch(slug) and arquivo.endswith(".wav")):
            raise HTTPException(404, "voz não encontrada")
        pasta = vozes_dir / grupo / slug
        try:
            dado = _json(pasta / "voz.json")
            alvo = pasta / "amostra.wav" if amostra else referencia_ativa(pasta, dado)
            ok = visivel_efetiva(pasta, dado) and alvo.is_file()
        except (OSError, ValueError):
            ok = False
        if not ok:
            raise HTTPException(404, "voz não encontrada")
        return FileResponse(alvo, media_type="audio/wav")

    @app.get("/painel/voz/{grupo}/{slug}/versao/{arquivo}", dependencies=[Depends(entrar)], include_in_schema=False)
    def ouvir_versao(grupo: str, slug: str, arquivo: str) -> FileResponse:
        """Referência de uma versão (histórico do laboratório). Só voz visível; nomes antes de tocar no disco."""
        versao = arquivo.removesuffix(".wav")
        if not (NOME.fullmatch(grupo) and NOME.fullmatch(slug) and arquivo.endswith(".wav")
                and VERSAO_VOZ.match(versao)):
            raise HTTPException(404, "versão não encontrada")
        pasta = vozes_dir / grupo / slug
        try:
            alvo = referencia_da_versao(pasta, versao) if visivel_efetiva(pasta, _json(pasta / "voz.json")) else None
        except (OSError, ValueError):
            alvo = None
        if alvo is None:
            raise HTTPException(404, "versão não encontrada")
        return FileResponse(alvo, media_type="audio/wav")

    @app.get("/painel/arquivo/{cliente}/{caminho:path}", dependencies=[Depends(entrar)], include_in_schema=False)
    def arquivo(cliente: str, caminho: str, request: Request) -> FileResponse:
        # nome do cliente, pasta liberada e extensão antes de qualquer acesso ao disco ou resolve()
        if not NOME.fullmatch(cliente) or "\0" in caminho or "\\" in caminho or not liberado(caminho) \
                or PurePosixPath(caminho).suffix.lower() not in MIDIA:
            raise HTTPException(404, "arquivo não encontrado")
        try:
            pasta = pasta_cliente(cliente).resolve()
            alvo = (pasta / Path(*PurePosixPath(caminho).parts)).resolve()
            # o caminho resolvido (symlinks seguidos) também tem de cair numa pasta liberada
            ok = alvo.is_relative_to(pasta) and liberado(alvo.relative_to(pasta).as_posix()) \
                and alvo.suffix.lower() in MIDIA and alvo.is_file()
        except (OSError, ValueError):
            ok = False
        if not ok:
            raise HTTPException(404, "arquivo não encontrado")
        cab = {"X-Content-Type-Options": "nosniff"}
        if alvo.suffix.lower() == ".svg":
            cab["Content-Security-Policy"] = "sandbox; script-src 'none'"
        return FileResponse(alvo, headers=cab)
