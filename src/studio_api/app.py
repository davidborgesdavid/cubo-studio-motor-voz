from __future__ import annotations

import logging
import re
import secrets
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from fastapi import Depends, FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import envios as envios_mod
from . import historico as historico_mod
from . import fontes_google, marca_site, voz_estudio
from .arquivos import GrandeDemais, gravar_limitado, ler_json
from .caminhos import resolver
from .config import Settings
from .cota import ARQUIVO as ARQUIVO_COTAS
from .cota import CAPACIDADES_COM_COTA, Cota, CotaEsgotada
from .controle import ENTREGANDO, Controle, bloqueio_da_etapa, etapa_visivel
from .envios import Envios
from .erros import ApiErro
from .historico import Historico
from .janela import JanelaProducao
from .jobs import ESTADOS_FINAIS, Jobs
from .painel import nomes_desenhados, registrar_painel
from .painel.editor import ConfigEditor, chave_do_cookie, eh_rota_do_editor, sessoes_abertas
from .painel.quadro import (achar_por_nome, assinatura, aviso_qc, chave_de, exigir_aprovavel, registro_de, seguro,
                            versoes)
from .quadro import ROTULOS, Revisoes, ultimo_motivo
from .registro import Registro
from .trazer import baixar


# nomes que só a central grava: os do job e, em trabalho/, a cota editável e o início da limpeza do histórico
RESERVADOS = frozenset({"job.json", "status.json", "log.txt", historico_mod.ARQUIVO, ARQUIVO_COTAS,
                        historico_mod.ARQUIVO_INICIO})
CAPACIDADES_VOZ = frozenset({"falar", "clonar-voz", "listar-vozes", "desenhar-voz"})
# só o MCP (que confere a marca do usuário): o token de voz não mexe no dicionário de pronúncia de ninguém
CAPACIDADES_SO_MCP = frozenset({"pronuncia"})
PREFIXO_VIDEOS = "videos-"
# só o painel (senha do David) cria: nenhum token, nem o completo, pede pelo POST /jobs; o job leva origem "painel"
# gerenciar-voz (versões das vozes OmniVoice): só o laboratório do painel, decisão de 10/12/2026
# amostra-voz (amostra global da Biblioteca de vozes, plano C): só a Biblioteca do painel, fora da cota e do histórico
SO_PAINEL = frozenset({"videos-apagar", "gerenciar-voz", "amostra-voz"})
# só a própria central cria (ao concluir um envio); job com origem "central" — nenhum token pede pelo POST /jobs
SO_CENTRAL = frozenset({"videos-receber"})
# opções que só o painel manda (decisão humana; o motor recusa de outra origem com PROIBIDO — revisão 08/12 I2)
OPCOES_SO_PAINEL = {"videos-entregar": frozenset({"forcar"})}
# exclusivos no projeto: abertos, bloqueiam qualquer videos-* dele; e só começam com o projeto sem videos-* aberto
EXCLUSIVOS = frozenset({"videos-apagar", "videos-produzir"})


def capacidade_permitida(escopo: str, capacidade: str | None) -> bool:
    """O que cada token restrito pode usar (o "total" usa tudo)."""
    if escopo == "total":
        return True
    if capacidade in SO_PAINEL or capacidade in SO_CENTRAL:
        return False
    if capacidade in CAPACIDADES_VOZ:
        return True
    if capacidade in CAPACIDADES_SO_MCP:
        return escopo == "mcp"
    return escopo == "mcp" and isinstance(capacidade, str) and capacidade.startswith(PREFIXO_VIDEOS)


def escopo_de_job_antigo(status: dict[str, Any], job: dict[str, Any]) -> str | None:
    """Jobs de antes do `escopo_origem` (migração na subida): painel/central pela origem; videos-*/pronuncia com
    `cliente` eram do MCP (o único token restrito que os pedia). Voz fica sem: voz e MCP pedem as mesmas
    capacidades e o `cliente` não diz qual token foi — só o completo vê esses."""
    origem = job.get("origem")
    if origem in ("painel", "central"):
        return origem
    capacidade = status.get("capacidade")
    if capacidade in CAPACIDADES_VOZ:
        return None
    cliente = status.get("cliente") or job.get("cliente")
    if cliente and capacidade_permitida("mcp", capacidade):
        return "mcp"
    return None


# Mídia das versões que o MCP linka (projetos/revisao_listar): só entregas/*.mp4|jpg, .tmp/previa-*.mp4|jpg e
# .tmp/*folha*.jpg de clientes/<marca>/projetos/<projeto>/. A marca do usuário o MCP confere antes de assinar o link.
_SEG = r"[^/\\\x00]"  # um caractere de nome: nem barra, nem contrabarra, nem NUL
MIDIA_MCP = re.compile(
    rf"clientes/[a-z0-9][a-z0-9_-]{{0,99}}/projetos/{_SEG}{{1,200}}/"
    rf"(?:entregas/{_SEG}{{1,200}}\.(?i:mp4|jpg)"
    rf"|\.tmp/previa-{_SEG}{{0,200}}\.(?i:mp4|jpg)"
    rf"|\.tmp/{_SEG}{{0,200}}folha{_SEG}{{0,200}}\.(?i:jpg))")


def midia_do_mcp(caminho: str) -> bool:
    """O caminho (relativo à raiz, com /) casa a regra da mídia das versões, sem segmentos "." ou ".."."""
    return MIDIA_MCP.fullmatch(caminho) is not None and not any(p in (".", "..") for p in caminho.split("/"))


# amostra global da biblioteca (vozes-omni/amostras/<grupo>/<slug>/<versao>.wav): o MCP devolve o link no listar_vozes
AMOSTRA_MCP = re.compile(r"vozes-omni/amostras/[a-z0-9][a-z0-9_-]{0,49}/[a-z0-9]+(?:-[a-z0-9]+)*/v[0-9]{1,4}\.wav")


def amostra_do_mcp(caminho: str) -> bool:
    return AMOSTRA_MCP.fullmatch(caminho) is not None and not any(p in (".", "..") for p in caminho.split("/"))


def projeto_da_midia(caminho: str) -> tuple[str, ...]:
    """("clientes", marca, "projetos", projeto) de um caminho que casa MIDIA_MCP."""
    return tuple(caminho.split("/")[:4])


NOME_PASTA = r"^[a-z0-9][a-z0-9_-]{0,99}$"


class PedidoMover(BaseModel):
    """Mover uma versão no quadro de revisão (o MCP manda o nome do token em `quem`)."""
    cliente: str = Field(pattern=NOME_PASTA)
    projeto: str = Field(min_length=1, max_length=200)  # qualquer nome da listagem (validado em achar_por_nome)
    versao: str = Field(min_length=1, max_length=200)
    para: str = Field(max_length=20)
    motivo: str | None = Field(default=None, max_length=2000)
    de: str | None = Field(default=None, max_length=20)
    quem: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")


class PedidoHistorico(BaseModel):
    """Estrela (guardado), título e preferida de uma geração do histórico; só os campos enviados mudam."""
    model_config = ConfigDict(extra="forbid")
    guardado: bool | None = None
    titulo: str | None = Field(default=None, max_length=500)
    preferida: bool | None = None


class PedidoJob(BaseModel):
    capacidade: str
    motor: str | None = None
    entradas: list[str] = Field(default_factory=list)
    parametros: dict[str, Any] = Field(default_factory=dict)
    estimativa_s: int = Field(default=0, ge=0, le=7 * 24 * 3600)
    # quem pediu (ex.: cliente do MCP); quem chama usa para não entregar/cancelar job alheio
    cliente: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")


TipoEnvio = Literal["bruto", "material", "marca"]


class PedidoEnvio(BaseModel):
    """O MCP abre um envio em partes (quem = nome do token no MCP)."""
    quem: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    cliente: str = Field(pattern=NOME_PASTA)
    nome: str = Field(min_length=1, max_length=200)
    tipo: TipoEnvio
    tamanho: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class PedidoTrazer(BaseModel):
    """Reserva: a central baixa de um link https."""
    quem: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    cliente: str = Field(pattern=NOME_PASTA)
    nome: str = Field(min_length=1, max_length=200)
    tipo: TipoEnvio
    url: str = Field(min_length=8, max_length=2000)


class PedidoSite(BaseModel):
    """Cadastro: sugestão de marca lida do site (nada gravado)."""
    quem: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    cliente: str = Field(pattern=NOME_PASTA)
    url: str = Field(min_length=8, max_length=2000)


class PedidoFontes(BaseModel):
    """Cadastro: uma família do Google Fonts (licença conferida) vira envios trazer dos .woff2."""
    quem: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    cliente: str = Field(pattern=NOME_PASTA)
    familia: str = Field(min_length=1, max_length=60)


def agora_utc() -> datetime:
    return datetime.now(UTC)


# cadastro da marca (revisão 10/12): cada rota /marca/* tem um prazo total; cada leitura recebe o que resta, com teto
PRAZO_MARCA_S = 60.0
TETO_PAGINA_S = 30.0  # a página do site
TETO_PEQUENO_S = 10.0  # folha de estilo, METADATA.pb, CSS do Google Fonts


def agora_prazo() -> float:
    """Relógio do prazo das rotas /marca/* (os testes trocam)."""
    return time.monotonic()


def criar_app(settings: Settings, http: httpx.Client | None = None,
              relogio: Callable[[], datetime] = agora_utc,
              em_fundo: Callable[[Callable[[], None]], None] | None = None,
              baixador: Callable[[str, Any, int], tuple[int, str]] | None = None,
              baixar_texto: Callable[..., bytes] | None = None,
              http_async: httpx.AsyncClient | None = None,
              relogio_cache: Callable[[], float] = time.monotonic) -> FastAPI:
    """relogio_cache: o relógio monotônico do cache da varredura de trabalho/ (os testes o congelam)."""
    http = http or httpx.Client(timeout=10.0)
    raiz = settings.root.resolve()
    limite_bytes = settings.max_arquivo_mb * 1024 * 1024
    editor = None  # editor no Studio (painel/editor.py): só com URL do motor, chave e o painel ligado
    if settings.editor_motor_url and settings.editor_chave and settings.painel_senha_sha256:
        chave = settings.editor_chave.get_secret_value()
        editor = ConfigEditor(
            motor_url=settings.editor_motor_url.rstrip("/"), chave=chave,
            chave_cookie=chave_do_cookie(chave, settings.painel_senha_sha256), http=http,
            http_async=http_async or httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=None), trust_env=False),
            max_corpo=limite_bytes)
    registro = Registro(http, settings.motores, settings.padroes)
    registro.atualizar()
    jobs = Jobs(raiz, cache_s=settings.jobs_cache_s, relogio=relogio_cache)
    jobs.migrar_escopo_origem(escopo_de_job_antigo)  # antes de recuperar: idempotente, a cada subida
    historico = Historico(jobs, raiz, relogio=relogio, fuso=settings.fuso)
    historico.garantir_inicio()  # a carência da implantação vale desde a subida, não só depois do 1º passe
    cota = Cota(jobs, raiz, settings.cota_padrao, marca=historico.marca, relogio=relogio, fuso=settings.fuso)
    janela = JanelaProducao.de_config(settings.janela_dias, settings.janela_inicio, settings.janela_fim, settings.fuso)
    controle = Controle(jobs, http, registro, settings.max_leves, relogio, settings.motor_tolerancia_s,
                        settings.teto_min_s)
    controle.recuperar(fila=settings.fila)
    envios = Envios(raiz, relogio)
    em_fundo = em_fundo or (lambda tarefa: threading.Thread(target=tarefa, name="envio", daemon=True).start())
    if baixador is None:
        def baixador(url: str, destino: Any, limite: int) -> tuple[int, str]:
            envio_id = destino.parent.name  # trabalho/envios/<id>/arquivo: o disco é conferido no meio do download
            # trust_env=False: sem proxy do ambiente (o IP do par conferido tem de ser o do servidor de verdade)
            with httpx.Client(timeout=httpx.Timeout(30.0), headers={"User-Agent": "cubo-studio/1"},
                              trust_env=False) as cliente:
                return baixar(url, destino, limite, cliente,
                              conferir=lambda _total: envios.exigir_disco(envio_id))
    if baixar_texto is None:
        def baixar_texto(url: str, limite: int, ua: str | None = None, max_s: float = TETO_PAGINA_S) -> bytes:
            """Página/CSS/METADATA pequenos (cadastro da marca): as mesmas proteções do trazer (só https na 443, IP
            público, redirecionamento conferido, IP do par conferido), em memória até `limite`, `max_s` no máximo."""
            (raiz / "trabalho").mkdir(parents=True, exist_ok=True)
            with (tempfile.TemporaryDirectory(dir=raiz / "trabalho", prefix=".marca-") as d,
                  httpx.Client(timeout=httpx.Timeout(min(20.0, max_s)),
                               headers={"User-Agent": ua or "cubo-studio/1"}, trust_env=False) as cliente):
                destino = Path(d) / "texto"
                baixar(url, destino, limite, cliente, max_s=max_s)
                return destino.read_bytes()

    def com_prazo(prazo_s: float = PRAZO_MARCA_S) -> Callable[..., bytes]:
        """baixar_texto com o prazo total da rota: cada leitura recebe o que resta (até o teto dela); passou, 408."""
        fim = agora_prazo() + prazo_s

        def ler(url: str, limite: int, ua: str | None = None, teto: float = TETO_PEQUENO_S) -> bytes:
            restante = fim - agora_prazo()
            if restante <= 0:
                raise ApiErro(408, "DOWNLOAD_LENTO", f"a leitura passou de {int(prazo_s)} s; tente de novo em instantes")
            return baixar_texto(url, limite, ua=ua, max_s=min(teto, restante))
        return ler

    def publico_recusado(request: Request) -> None:
        # A Cloudflare sempre põe esses cabeçalhos em quem chega pelo túnel público; forjá-los por dentro só
        # restringe. Os tokens completo e do MCP ficam só na rede interna (Tailscale / rede do compose).
        if "cf-ray" in request.headers or "cf-connecting-ip" in request.headers:
            raise ApiErro(403, "PROIBIDO", "o endereço público só aceita o token de voz")

    def autenticar(request: Request) -> None:
        if request.url.path == "/saude" or request.url.path == "/painel" or request.url.path.startswith("/painel/")                 or (editor is not None and eh_rota_do_editor(request.url.path)):
            return  # o painel tem a senha dele (painel.py); as rotas de raiz do Studio, o cookie do editor
        recebido = request.headers.get("authorization", "").encode()
        esperado = f"Bearer {settings.token.get_secret_value()}".encode()
        if secrets.compare_digest(recebido, esperado):
            publico_recusado(request)
            request.state.escopo = "total"
            return
        for escopo, token in (("voz", settings.token_voz), ("mcp", settings.token_mcp)):
            if token is not None and secrets.compare_digest(recebido, f"Bearer {token.get_secret_value()}".encode()):
                if escopo == "mcp":  # o servidor MCP fala com a central pela rede interna (http://api:8000)
                    publico_recusado(request)
                request.state.escopo = escopo
                return
        raise ApiErro(401, "NAO_AUTORIZADO", "token ausente ou inválido")

    pasta_voz = raiz / "trabalho" / "hermes"

    def escopo_de(request: Request) -> str:
        return getattr(request.state, "escopo", "total")

    def so_voz(request: Request) -> bool:
        """Token restrito (voz ou mcp): só as capacidades dele e só trabalho/hermes/."""
        return escopo_de(request) != "total"

    def proibido(mensagem: str) -> ApiErro:
        return ApiErro(403, "PROIBIDO", mensagem)

    def job_do_escopo(job_id: str, request: Request) -> bool:
        """Token restrito só vê job criado pelo mesmo token (escopo_origem) e de capacidade dele. Job antigo, sem
        escopo_origem, só o token completo vê."""
        escopo = escopo_de(request)
        try:
            status = jobs.ler(job_id)
        except ApiErro:
            return False
        return status.get("escopo_origem") == escopo and capacidade_permitida(escopo, status.get("capacidade"))

    fila_max_s = settings.fila_max_h * 3600

    def avancar(intervalo_minimo_s: float = 0.0) -> None:
        controle.avancar_fila(janela, settings.vram_margem_mb, fila_max_s, intervalo_minimo_s)

    @asynccontextmanager
    async def ciclo(_app: FastAPI):
        parar = threading.Event()
        if settings.fila_intervalo_s > 0:  # sem a fila, o laço ainda avança e limpa os envios
            def laco() -> None:
                while not parar.wait(settings.fila_intervalo_s):
                    try:
                        if settings.fila:
                            avancar()
                        limpar_envios()
                    except Exception:  # o laço não pode morrer; o próximo tique tenta de novo
                        logging.getLogger("studio_api.fila").exception("erro ao avançar a fila")
                    try:
                        historico.talvez_limpar(criar_apagar_versao)  # no máximo uma vez por hora (spec B)
                    except Exception:
                        logging.getLogger("studio_api.historico").exception("erro na limpeza do histórico")
            threading.Thread(target=laco, name="fila", daemon=True).start()
        yield
        parar.set()

    app = FastAPI(title="cubo-studio api", dependencies=[Depends(autenticar)], lifespan=ciclo,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.controle = controle  # testes de concorrência olham a trava
    revisoes = Revisoes(raiz / "trabalho", clientes_dir=raiz / "clientes")
    # conferir conflito de projeto + criar o job (ou abrir o Studio), sem outro pedido no meio
    trava_projetos = threading.Lock()
    app.state.trava_projetos = trava_projetos
    # o painel cria e lê jobs pelas mesmas funções das rotas (definidas abaixo; só são chamadas depois)
    registrar_painel(app, raiz, settings.painel_senha_sha256, revisoes=revisoes, relogio=relogio,
                     criar_job=lambda capacidade, parametros, entradas=(), marca=None: criar_job_de(
                         PedidoJob(capacidade=capacidade, parametros=parametros, entradas=list(entradas),
                                   cliente="painel"), origem="painel", marca=marca),
                     ler_job=lambda job_id: ler_job_de(job_id), jobs=jobs, editor=editor,
                     trava_projetos=trava_projetos, historico_geracoes=historico, cota_diaria=cota,
                     criar_apagar=lambda versao, origem: criar_apagar_versao(versao, origem),
                     criar_fala=lambda parametros, cliente: com_historico(criar_job_de(
                         PedidoJob(capacidade="falar", parametros=parametros, cliente=cliente), origem="painel")))
    app.state.avancar = avancar
    app.state.limpar_historico = lambda: limpar_historico()  # um passe já (testes e manutenção)

    @app.exception_handler(ApiErro)
    def _erro_api(_request: Request, erro: ApiErro) -> JSONResponse:
        return JSONResponse(status_code=erro.status,
                            content={"codigo": erro.codigo, "mensagem": erro.mensagem, "detalhes": erro.detalhes})

    @app.exception_handler(RequestValidationError)
    def _erro_validacao(_request: Request, erro: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=400, content={
            "codigo": "ENTRADA_INVALIDA",
            "mensagem": "pedido inválido",
            "detalhes": {"erros": jsonable_encoder(erro.errors())},
        })

    @app.get("/saude")
    def saude() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/capacidades")
    def capacidades(request: Request) -> dict[str, Any]:
        if escopo_de(request) == "voz":
            raise proibido("o token de voz não lista capacidades")
        registro.atualizar()
        lista = registro.listar()
        if so_voz(request):  # mcp: só o que ele pode usar, sem os erros dos motores
            lista = {"capacidades": {n: c for n, c in lista["capacidades"].items()
                                     if capacidade_permitida(escopo_de(request), n)}, "motores_com_erro": []}
        return lista

    @app.get("/estado")
    def estado(request: Request, cliente: str = "") -> dict[str, Any]:
        """Token restrito: sem ids de jobs nas vagas; na fila, id e cliente só dos jobs do `cliente` pedido (o MCP
        manda o usuário dele) e do mesmo escopo; dos outros, só capacidade, etapa e posição."""
        escopo = escopo_de(request)
        total = escopo == "total"
        saudes = controle.saudes_em_uso()  # rede sem a trava
        with controle.lock:
            por_motor = controle.pesados_atuais(saudes)
            leves = controle.leves_ativos(saudes)
        controle.cancelar_esgotados()
        libera = janela.liberacao(relogio())
        if total:  # job = o 1º (compatível com quem lia a vaga única); por_motor = a vaga de cada motor
            trava = {"ocupada": bool(por_motor), "job": next(iter(por_motor.values()), None), "por_motor": por_motor}
        else:
            trava = {"ocupada": bool(por_motor), "por_motor": {m: True for m in por_motor}}
        fila = []
        posicoes: dict[str, int] = {}
        for s in jobs.na_fila():
            posicoes[s["motor"]] = posicoes.get(s["motor"], 0) + 1
            item = {"capacidade": s["capacidade"], "etapa": s.get("etapa", ""), "posicao": posicoes[s["motor"]]}
            if total or (cliente and s.get("cliente") == cliente and s.get("escopo_origem") == escopo):
                item = {"id": s["id"], **item, "cliente": s.get("cliente")}
            fila.append(item)
        return {
            "trava": trava,
            "leves_ativos": leves,
            "max_leves": settings.max_leves,
            "janela": {"bloqueada_agora": libera is not None, "libera_em": libera.isoformat() if libera else None},
            "gpu": controle.gpu_info(),
            "fila": fila,
        }

    @app.post("/jobs", status_code=202)
    def criar_job(pedido: PedidoJob, request: Request) -> dict[str, Any]:
        if pedido.capacidade in SO_PAINEL:  # primeiro: a mesma resposta para os três tokens
            tela = {"gerenciar-voz": "/painel/vozes/lab", "amostra-voz": "/painel/vozes"}.get(
                pedido.capacidade, "/painel/c/<cliente>")
            raise proibido(f"{pedido.capacidade} só pelo painel da central ({tela})")
        voz = so_voz(request)
        if voz and not capacidade_permitida(escopo_de(request), pedido.capacidade):
            raise proibido(f"o token de voz não pode usar a capacidade {pedido.capacidade!r}")
        if pedido.capacidade in SO_CENTRAL:
            raise proibido(f"{pedido.capacidade} só a central cria (ao concluir um envio)")
        so_painel = sorted(k for k in OPCOES_SO_PAINEL.get(pedido.capacidade, ())
                           if pedido.parametros.get(k) not in (None, False))
        if so_painel:
            raise proibido(f"{', '.join(so_painel)} só pelo painel da central (decisão humana): mostre os problemas e "
                           "peça a decisão; o humano força pelo painel ou pede a correção")
        marca = pedido.parametros.get("pronuncia_cliente") if pedido.capacidade == "falar" else None
        if escopo_de(request) == "voz" and marca is not None:  # a marca da cota: só a de um cliente cadastrado
            if not (isinstance(marca, str) and historico_mod.NOME.fullmatch(marca)
                    and (raiz / "clientes" / marca).is_dir()):
                raise ApiErro(400, "ENTRADA_INVALIDA", "pronuncia_cliente: o id de um cliente cadastrado (clientes/)")
        return criar_job_de(pedido, voz, escopo_origem=escopo_de(request))

    @app.post("/voz/falas", status_code=202)
    def criar_falas(pedido: voz_estudio.PedidoFalas, request: Request) -> dict[str, Any]:
        """Criar voz em 1 a 4 vozes: confere a cota da marca (pronuncia_cliente) para todas antes e cria um job
        `falar` por voz (a falha de uma voz vira erro só na linha dela). Token completo e MCP; o painel chama
        voz_estudio direto."""
        escopo = escopo_de(request)
        if so_voz(request) and not capacidade_permitida(escopo, "falar"):
            raise proibido("este token não pode usar a capacidade 'falar'")
        if so_voz(request):  # token de voz (Hermes/MCP): só marca que existe em clientes/
            voz_estudio.exigir_marca_existente(pedido.pronuncia_cliente, raiz / "clientes")

        def criar(parametros: dict[str, Any], cliente: str) -> dict[str, Any]:
            return com_historico(criar_job_de(PedidoJob(capacidade="falar", parametros=parametros, cliente=cliente),
                                              so_voz(request), escopo_origem=escopo))

        try:
            return voz_estudio.criar_falas(pedido, criar=criar, cota=cota)
        except CotaEsgotada as e:
            raise ApiErro(429, "COTA_ESGOTADA", str(e), {"usado": e.usado, "limite": e.limite}) from None


    def conflito_de_projeto(pedido: PedidoJob) -> None:
        """videos-apagar e videos-produzir são exclusivos no projeto: aberto, um deles bloqueia qualquer videos-* do
        projeto; e um deles novo espera todo videos-* aberto do projeto terminar. Vale para /jobs (token completo e
        MCP) e para o painel."""
        par = pedido.parametros
        cliente, projeto = par.get("cliente"), par.get("projeto")
        if not (pedido.capacidade.startswith(PREFIXO_VIDEOS) and isinstance(cliente, str) and isinstance(projeto, str)):
            return
        abertos = jobs.abertos_do_projeto(cliente, projeto)
        if pedido.capacidade not in EXCLUSIVOS:
            abertos = [j for j in abertos if j.get("capacidade") in EXCLUSIVOS]
        if abertos:
            lista = ", ".join(f'{j.get("capacidade")} {j["id"]} ({j.get("status")})' for j in abertos[:5])
            raise ApiErro(409, "PROJETO_OCUPADO",
                          f"há job deste projeto na fila ou rodando: {lista}. Espere terminar.",
                          {"jobs": [j["id"] for j in abertos]})
        # o Studio grava em projetos/<p>/public: um videos-* ao mesmo tempo estragaria o projeto (o motor confere de novo)
        if editor is not None and any(s.get("cliente") == cliente and s.get("projeto") == projeto
                                      for s in sessoes_abertas(editor)):
            raise ApiErro(409, "PROJETO_OCUPADO",
                          "o projeto está aberto no Studio; feche pelo painel (ou ele fecha sozinho depois de 20 min parado)")

    def conferir_cota(capacidade: str, marca: str | None) -> None:
        if not marca and capacidade in CAPACIDADES_COM_COTA:  # sem marca não há cota a conferir: passa, registrado
            logging.getLogger("studio_api.cota").info("geração sem marca (fora da cota): %s", capacidade)
        if marca and capacidade in CAPACIDADES_COM_COTA:
            try:
                cota.verificar(marca)
            except CotaEsgotada as e:
                raise ApiErro(429, "COTA_ESGOTADA", str(e), {"usado": e.usado, "limite": e.limite}) from None

    def criar_job_de(pedido: PedidoJob, voz: bool = False, origem: str | None = None,
                     escopo_origem: str | None = None, marca: str | None = None) -> dict[str, Any]:
        """Cria (ou põe na fila) e despacha um job; o painel usa direto, com a senha dele no lugar do token.
        escopo_origem: o token que pediu; sem token (painel, central), a origem. marca: a pasta do cliente (sem
        ela, deduzida dos parametros: historico.marca_de); job de geração com marca passa pela cota do dia (a cota
        conta pela marca, nunca pelo usuário do token)."""
        escopo_origem = escopo_origem or origem
        marca = marca or historico_mod.marca_de(pedido.capacidade, pedido.parametros)
        conferir_cota(pedido.capacidade, marca)
        if not pedido.capacidade.startswith(PREFIXO_VIDEOS):
            return criar_job_sem_trava(pedido, voz, origem, escopo_origem, marca)
        with trava_projetos:
            conflito_de_projeto(pedido)
            return criar_job_sem_trava(pedido, voz, origem, escopo_origem, marca)

    def criar_job_sem_trava(pedido: PedidoJob, voz: bool, origem: str | None,
                            escopo_origem: str | None, marca: str | None = None) -> dict[str, Any]:
        info = registro.resolver(pedido.capacidade, pedido.motor)
        entradas = []
        for relativo in pedido.entradas:
            caminho = resolver(raiz, relativo)
            if voz and not caminho.is_relative_to(pasta_voz):
                raise proibido("o token de voz só usa entradas de trabalho/hermes/")
            if origem != "painel" and caminho.is_relative_to(raiz / "trabalho" / "painel-lab"):
                raise proibido("trabalho/painel-lab/ é do laboratório de vozes (só o painel usa como entrada)")
            if not caminho.exists():
                raise ApiErro(400, "ENTRADA_INVALIDA", f"entrada não existe: {relativo}")
            entradas.append(caminho.relative_to(raiz).as_posix())
        agora = relogio()
        if settings.fila and info.pesada:
            status = jobs.criar(info, entradas, pedido.parametros, agora, pedido.estimativa_s, na_fila=True,
                                cliente=pedido.cliente, origem=origem, escopo_origem=escopo_origem, marca=marca)
            try:
                avancar()
            except Exception:  # o job já existe e o laço tenta de novo: não devolver 500 (o cliente repetiria)
                logging.getLogger("studio_api.fila").exception("erro ao avançar a fila")
            return com_previsao(controle.consultar(status["id"]))
        if info.vram_mb > 0:
            libera = janela.liberacao(agora, pedido.estimativa_s)
            if libera:
                raise ApiErro(423, "JANELA_PRODUCAO", "horário reservado para a produção da Cubo",
                              {"libera_em": libera.isoformat()})
        saudes = controle.saudes_em_uso()  # rede (/health) sem a trava
        try:
            with controle.lock:
                controle.verificar_vaga(info, saudes)
        finally:
            controle.cancelar_esgotados()  # job que passou do teto liberou a vaga: DELETE no motor, sem a trava
        if info.vram_mb > 0:
            controle.verificar_vram(info, settings.vram_margem_mb)
        with controle.lock:
            controle.verificar_vaga(info, saudes)  # outra requisição pode ter ocupado a vaga durante a sonda de VRAM
            status = jobs.criar(info, entradas, pedido.parametros, agora, pedido.estimativa_s,
                                cliente=pedido.cliente, origem=origem, escopo_origem=escopo_origem,
                                etapa=ENTREGANDO, marca=marca)  # até o motor responder (a janela do 409 abaixo)
            controle.reservar(status["id"], info)
        # POST ao motor sem a trava; a vaga já é deste job. Motor sem vaga (409): o despachar apaga a pasta recém-criada
        # (ver a janela em Controle.despachar) e devolve 409 com tentar_em_s
        controle.despachar(status["id"], info)
        return status

    def criar_apagar_versao(versao: dict[str, str], origem: str) -> dict[str, Any]:
        """videos-apagar só do arquivo de uma versão (histórico: expiração ou o Apagar do painel). A origem vai no
        job.json; o motor só aceita "expiracao" neste modo. Projeto ocupado = ApiErro 409 (a limpeza adia)."""
        pedido = PedidoJob(capacidade="videos-apagar", cliente=origem, parametros={
            "cliente": versao["cliente"], "projeto": versao["projeto"], "modo": "versao",
            "tipo": versao["tipo"], "versao": versao["arquivo"]})
        return criar_job_de(pedido, origem=origem)

    def limpar_historico() -> dict[str, int]:
        return historico.limpar(criar_apagar_versao)

    @app.get("/jobs")
    def listar_jobs(request: Request, horas: int = Query(24, ge=1, le=168)) -> dict[str, Any]:
        """Jobs ativos (na_fila, aceito, rodando) + finalizados nas últimas `horas`, mais novos primeiro, no máximo
        100. Total vê tudo; mcp, as capacidades dele (o MCP filtra por usuário), com id e cliente só dos que ele criou;
        voz, só os que ele criou. `marca` = parametros.cliente dos videos-*. Só lê
        arquivos: nenhuma rede, e a trava só para copiar as vagas (previsão)."""
        escopo = escopo_de(request)
        desde = relogio() - timedelta(hours=horas)

        def visivel(s: dict[str, Any]) -> bool:
            if escopo == "total":
                return True
            if escopo == "voz" and s.get("escopo_origem") != "voz":
                return False
            return capacidade_permitida(escopo, s.get("capacidade"))

        def recente(s: dict[str, Any]) -> bool:
            try:
                return datetime.fromisoformat(s["atualizado_em"]) >= desde
            except (KeyError, TypeError, ValueError):
                return False

        lista = sorted((s for s in jobs.todos() if visivel(s) and (s.get("status") not in ESTADOS_FINAIS
                                                                    or recente(s))),
                       key=lambda s: s["id"], reverse=True)[:100]
        previsoes = controle.previsoes(janela) if any(s.get("status") == "na_fila" for s in lista) else {}

        def item(s: dict[str, Any]) -> dict[str, Any]:
            progresso = s.get("progresso")
            ok = isinstance(progresso, (int, float)) and not isinstance(progresso, bool) and 0 <= progresso <= 1
            parametros = jobs.parametros(s["id"])
            projeto = parametros.get("projeto")
            # marca = a pasta do cliente nos videos-*; fala/voz não têm marca (parametros.cliente é o dono das vozes)
            marca = parametros.get("cliente") if str(s.get("capacidade") or "").startswith(PREFIXO_VIDEOS) else None
            na_fila = s.get("status") == "na_fila"
            # token restrito: id e `cliente` (quem pediu) só dos jobs que ele mesmo criou; o MCP filtra o usuário
            # pelo `cliente`, então o de outro token (voz, painel, total) nunca pode casar
            meu = escopo == "total" or s.get("escopo_origem") == escopo
            return {
                "id": s["id"] if meu else None, "capacidade": s.get("capacidade"), "status": s.get("status"),
                "etapa": etapa_visivel(s), "progresso": float(progresso) if ok else None,
                "cliente": s.get("cliente") if meu else None, "projeto": projeto if isinstance(projeto, str) else None,
                "marca": marca if isinstance(marca, str) else None,
                "criado_em": s.get("criado_em"), "atualizado_em": s.get("atualizado_em"),
                "estimativa_s": s.get("estimativa_s", 0),
                "previsao_inicio": previsoes.get(s["id"]) if na_fila else None,
                "bloqueado_por": bloqueio_da_etapa(s.get("etapa")) if na_fila else None,
            }

        return {"jobs": [item(s) for s in lista]}

    def com_historico(status: dict[str, Any]) -> dict[str, Any]:
        """Extras para quem gera (MCP): até quando fica no histórico e a cota do dia da marca."""
        cap = str(status.get("capacidade") or "")
        extra: dict[str, Any] = {}
        if cap in historico_mod.TIPOS and "id" in status:
            marcado = historico.marcas(status["id"])
            fim = historico.expira_em(status, marcado)
            extra["historico"] = {"expira_em": fim.astimezone(ZoneInfo(settings.fuso)).isoformat() if fim else None,
                                  "guardado": bool(marcado.get("guardado"))}
        marca = historico.marca(status) if "id" in status else None
        if marca and cap in CAPACIDADES_COM_COTA:
            extra["cota"] = {"cliente": marca, **cota.situacao(marca)}
        return {**status, **extra}

    @app.get("/jobs/{job_id}")
    def ler_job(job_id: str, request: Request) -> dict[str, Any]:
        if so_voz(request) and not job_do_escopo(job_id, request):
            raise proibido("este token só consulta jobs criados por ele; use o token que criou o job")
        return com_historico(ler_job_de(job_id))

    @app.get("/historico")
    def listar_historico(request: Request, tipo: str = "", periodo: str = "", guardados: bool = False,
                         expira: bool = False, marca: str = "", quem: str = "", marcas: str = "",
                         limite: int = Query(100, ge=1, le=200)) -> dict[str, Any]:
        """Gerações dos últimos 30 dias (spec B), mais novas primeiro. Visibilidade igual à do GET /jobs: total vê
        tudo; mcp, as capacidades dele, com id, quem e arquivos só das que ele criou; voz, só as dele. quem/marcas
        (o MCP: o usuário e as marcas do token, separadas por vírgula; * = qualquer marca): só as de quem pediu
        (entre as que o token criou) ou de uma das marcas. Tudo filtrado antes do limite."""
        if tipo and tipo not in historico_mod.ROTULOS_TIPO:
            raise ApiErro(400, "ENTRADA_INVALIDA", f"tipo: um de {', '.join(historico_mod.ROTULOS_TIPO)}")
        if periodo and periodo not in historico_mod.PERIODOS:
            raise ApiErro(400, "ENTRADA_INVALIDA", "periodo: hoje, 7 ou 30")
        escopo = escopo_de(request)
        filtro = historico_mod.Filtro(tipo=tipo, periodo=periodo, guardados=guardados, expirando=expira,
                                      marca=marca or None)

        def visivel(it: dict[str, Any]) -> bool:
            if escopo == "total":
                return True
            if escopo == "voz" and it["escopo_origem"] != "voz":
                return False
            return capacidade_permitida(escopo, it["capacidade"])

        lista_marcas = {m for m in marcas.split(",") if m}

        def do_pedido(it: dict[str, Any]) -> bool:
            if not quem and not lista_marcas:
                return True
            meu = escopo == "total" or it["escopo_origem"] == escopo
            if quem and meu and it["quem"] == quem:
                return True
            return bool(it["marca"]) and ("*" in lista_marcas or it["marca"] in lista_marcas)

        itens = [it for it in historico.itens(filtro) if visivel(it) and do_pedido(it)][:limite]
        return {"itens": [historico_mod.para_json(it, escopo == "total" or it["escopo_origem"] == escopo)
                          for it in itens]}

    @app.post("/historico/{job_id}")
    def marcar_historico(job_id: str, pedido: PedidoHistorico, request: Request) -> dict[str, Any]:
        if so_voz(request) and not job_do_escopo(job_id, request):
            raise proibido("este token só marca gerações criadas por ele")
        return historico_mod.para_json(historico.aplicar(job_id, pedido.model_dump(exclude_unset=True)), True)

    def com_previsao(status: dict[str, Any]) -> dict[str, Any]:
        """Job na fila: previsão de início (estimativa) e o motivo da espera, sem ids de outros jobs. A etapa sai
        derivada (etapa_visivel)."""
        if status.get("etapa") != etapa_visivel(status):
            status = {**status, "etapa": etapa_visivel(status)}
        if status.get("status") != "na_fila":
            return status
        return {**status, "previsao_inicio": controle.previsoes(janela).get(status["id"]),
                "bloqueado_por": bloqueio_da_etapa(status.get("etapa"))}

    def ler_job_de(job_id: str) -> dict[str, Any]:
        if settings.fila and jobs.ler(job_id).get("status") == "na_fila":
            avancar(settings.fila_rodada_min_s)
        return com_previsao(controle.consultar(job_id))

    @app.delete("/jobs/{job_id}")
    def cancelar_job(job_id: str, request: Request) -> dict[str, Any]:
        if so_voz(request) and not job_do_escopo(job_id, request):
            raise proibido("este token só cancela jobs criados por ele; use o token que criou o job")
        with controle.lock:
            return controle.cancelar(job_id)

    @app.get("/arquivos/{caminho:path}")
    def ler_arquivo(caminho: str, request: Request) -> FileResponse:
        alvo = resolver(raiz, caminho)
        if so_voz(request):
            partes = alvo.relative_to(raiz).parts
            permitido = (len(partes) >= 4 and partes[0] == "trabalho" and partes[2] == "saida"
                         and job_do_escopo(partes[1], request))
            # mcp: também a mídia das versões; o pedido E o caminho resolvido (symlinks seguidos) casam a regra, e o
            # resolvido fica na mesma marca e no mesmo projeto do pedido (o MCP só conferiu a marca do pedido: um
            # symlink para a mídia de outra marca casaria a regra)
            resolvido = alvo.relative_to(raiz).as_posix()
            # e a amostra global das vozes, só se o caminho resolvido for o mesmo (symlink não vale)
            midia = escopo_de(request) == "mcp" and (
                (midia_do_mcp(caminho) and midia_do_mcp(resolvido)
                 and projeto_da_midia(resolvido) == projeto_da_midia(caminho))
                or (amostra_do_mcp(caminho) and resolvido == caminho))
            if not (permitido or midia):
                raise proibido("este token só lê a saída (trabalho/<job>/saida/) de jobs criados por ele"
                               + (" e a mídia das versões (entregas e prévias) e as amostras das vozes" if escopo_de(request) == "mcp" else ""))
        if not alvo.is_file():
            raise ApiErro(404, "NAO_ENCONTRADO", f"arquivo não encontrado: {caminho}")
        # FileResponse é streaming (com Range): os tokens completo e do MCP baixam qualquer tamanho (links de entrega
        # passam de max_arquivo_mb). Só o token de voz, aberto pelo túnel público, mantém o teto.
        tamanho = alvo.stat().st_size
        if escopo_de(request) == "voz" and tamanho > limite_bytes:
            raise ApiErro(400, "ENTRADA_INVALIDA", "arquivo grande demais para a API; use o OpenList",
                          {"bytes": tamanho, "limite_bytes": limite_bytes})
        return FileResponse(alvo)

    @app.put("/arquivos/{caminho:path}")
    async def enviar_arquivo(caminho: str, request: Request) -> dict[str, Any]:
        alvo = resolver(raiz, caminho)
        if so_voz(request) and not alvo.is_relative_to(pasta_voz):
            raise proibido("o token de voz só envia para trabalho/hermes/")
        trabalho = raiz / "trabalho"
        if not alvo.is_relative_to(trabalho):
            raise ApiErro(400, "ENTRADA_INVALIDA", "só é permitido enviar arquivos para trabalho/")
        partes = alvo.relative_to(trabalho).parts
        if not partes or alvo.is_dir():
            raise ApiErro(400, "ENTRADA_INVALIDA", "o destino precisa ser um arquivo")
        if partes[0].lower() == "revisao":  # status do quadro: só a central grava (com trava)
            raise proibido("trabalho/revisao/ é do quadro de revisão")
        if partes[0].lower() == "envios":  # partes e arquivos dos envios: só pelas rotas /envios
            raise proibido("trabalho/envios/ é dos envios (use /envios)")
        if partes[0].lower() == "painel-lab":  # amostras do laboratório: só pela rota do painel (com CSRF)
            raise proibido("trabalho/painel-lab/ é do laboratório de vozes (use o painel)")
        if alvo.name.lower() in RESERVADOS:
            raise ApiErro(400, "ENTRADA_INVALIDA", f"nome reservado do job: {alvo.name}")
        excedeu = ApiErro(400, "ENTRADA_INVALIDA", "arquivo grande demais para a API; use o OpenList ou o SSH",
                          {"limite_bytes": limite_bytes})
        declarado = request.headers.get("content-length", "")
        if declarado.isdigit() and int(declarado) > limite_bytes:
            raise excedeu
        try:
            alvo.parent.mkdir(parents=True, exist_ok=True)
        except (FileExistsError, NotADirectoryError):
            raise ApiErro(400, "ENTRADA_INVALIDA", "um componente do caminho de destino é um arquivo") from None
        try:
            total = await gravar_limitado(alvo, request.stream(), limite_bytes)
        except GrandeDemais:
            raise excedeu from None
        return {"caminho": alvo.relative_to(raiz).as_posix(), "bytes": total}

    # ---- envio de arquivos (o MCP repassa as partes; a central junta, confere e pede o videos-receber ao motor)
    log_envios = logging.getLogger("studio_api.envios")

    def so_envio(request: Request) -> None:
        if escopo_de(request) not in ("total", "mcp"):
            raise proibido("este token não envia arquivos")

    def cliente_existe(cliente: str) -> None:
        if not (raiz / "clientes" / cliente / "cliente.json").is_file():
            raise ApiErro(404, "NAO_ENCONTRADO", "cliente não encontrado")

    def ler_resultado_de(job_id: str) -> dict[str, Any]:
        return ler_json(raiz / "trabalho" / job_id / "saida" / "resultado.json")

    def limpar_envios() -> None:
        envios.limpar(ler_job_de, ler_resultado_de)

    def criar_job_receber(envio_id: str) -> None:
        envio = envios.tomar_para_receber(envio_id)  # duas consultas ao mesmo "juntado" não criam dois jobs
        if envio is None:
            return
        pedido = PedidoJob(capacidade="videos-receber", entradas=[f"trabalho/envios/{envio_id}/arquivo"],
                           parametros={"cliente": envio["cliente"], "tipo": envio["tipo"], "nome": envio["slug"],
                                       "ext": envio["ext"], "sha256": envio["sha256"]}, cliente=envio["quem"])
        try:
            status = criar_job_de(pedido, origem="central")
        except ApiErro as erro:
            if erro.status >= 500 or erro.codigo in ("OCUPADO", "JANELA_PRODUCAO"):  # devolve para a próxima consulta
                envios.marcar(envio_id, estado="juntado",
                              aviso=f"{erro.codigo}: {erro.mensagem} (tento de novo na próxima consulta)")
                return
            raise
        envios.marcar(envio_id, estado="recebendo", job_id=status["id"], aviso=None)

    def em_fundo_seguro(envio_id: str, tarefa: Callable[[], None]) -> None:
        def rodar() -> None:
            try:
                tarefa()
            except ApiErro as erro:
                envios.marcar(envio_id, estado="erro", erro={"codigo": erro.codigo, "mensagem": erro.mensagem})
            except Exception as erro:  # a thread não pode morrer calada: o envio vira erro legível
                log_envios.exception("envio %s falhou", envio_id)
                envios.marcar(envio_id, estado="erro",
                              erro={"codigo": "FALHA_ENVIO", "mensagem": f"{type(erro).__name__}: {erro}"})
        em_fundo(rodar)

    @app.post("/envios", status_code=201)
    def criar_envio(pedido: PedidoEnvio, request: Request) -> dict[str, Any]:
        so_envio(request)
        cliente_existe(pedido.cliente)
        limpar_envios()
        return envios.vista(envios.criar(pedido.quem, pedido.cliente, pedido.nome, pedido.tipo, pedido.tamanho,
                                         pedido.sha256))

    def comecar_trazer(quem: str, cliente: str, nome: str, tipo: str, url: str) -> dict[str, Any]:
        """Envio trazer: a central baixa (proteções do trazer) em fundo e cria o videos-receber."""
        return baixar_em_fundo(envios.criar(quem, cliente, nome, tipo, origem="url", url=url), url, tipo)

    def baixar_em_fundo(envio: dict[str, Any], url: str, tipo: str, limite: int | None = None) -> dict[str, Any]:
        def tarefa() -> None:
            envios.exigir_disco(envio["id"])  # o disco pode ter enchido entre o pedido e o download
            total, sha = baixador(url, envios.pasta(envio["id"]) / "arquivo", limite or envios_mod.LIMITE[tipo])
            envios.conferir(envio["id"], total, sha)
            criar_job_receber(envio["id"])
        em_fundo_seguro(envio["id"], tarefa)
        return envios.vista(envios.bruto(envio["id"]))

    @app.post("/envios/trazer", status_code=202)
    def trazer_envio(pedido: PedidoTrazer, request: Request) -> dict[str, Any]:
        so_envio(request)
        cliente_existe(pedido.cliente)
        limpar_envios()
        return comecar_trazer(pedido.quem, pedido.cliente, pedido.nome, pedido.tipo, pedido.url)

    # ---- cadastro da marca pelo MCP (10/12): a rede fica aqui, nunca no motor
    @app.post("/marca/site")
    def marca_do_site(pedido: PedidoSite, request: Request) -> dict[str, Any]:
        so_envio(request)
        cliente_existe(pedido.cliente)
        if not pedido.url.startswith("https://"):
            raise ApiErro(400, "ENTRADA_INVALIDA", "site: só link https público")
        ler = com_prazo()
        html = ler(pedido.url, 2 * 1024 * 1024, ua=fontes_google.UA_WOFF2, teto=TETO_PAGINA_S).decode("utf-8", "replace")
        folhas = []
        for u in marca_site.folhas_de_estilo(html, pedido.url):
            try:
                folhas.append(ler(u, 1024 * 1024).decode("utf-8", "replace"))
            except ApiErro:  # folha que não baixa só fica de fora da sugestão
                continue
        return {"site": pedido.url, **marca_site.sugerir(html, folhas)}

    @app.post("/marca/fontes-google", status_code=202)
    def marca_fontes_google(pedido: PedidoFontes, request: Request) -> dict[str, Any]:
        """Até 6 envios de uma vez (um por face): passam por fora do limite de 2 envios abertos por `quem`, por isso
        o pedido só é aceito sem nenhum envio aberto desse `quem` (conferido e criado sob a mesma trava,
        Envios.criar_lote); cada .woff2 vai até 2 MB; a leitura toda (licença + CSS das faces) até 60 s."""
        so_envio(request)
        cliente_existe(pedido.cliente)
        familia = fontes_google.conferir_familia(pedido.familia)
        limpar_envios()
        if envios.abertos(pedido.quem):  # cedo, para não ler o Google à toa (o criar_lote confere de novo)
            raise ApiErro(409, "ENVIOS_ABERTOS",
                          f"há envio aberto para {pedido.quem} (arquivo ainda chegando ou fontes de um pedido "
                          "anterior sendo recebidas); espere concluir e peça as fontes de novo")
        ler = com_prazo()
        lic = fontes_google.licenca(ler, familia)
        achadas = fontes_google.faces(ler, familia)
        if not achadas:
            raise ApiErro(400, "FONTE_SEM_ARQUIVOS", f"\"{familia}\": nenhum .woff2 latino no Google Fonts")
        lote = envios.criar_lote(pedido.quem, pedido.cliente, "marca", [(f["arquivo"], f["url"]) for f in achadas])
        lista = [{**baixar_em_fundo(e, f["url"], "marca", fontes_google.LIMITE_WOFF2), "arquivo": f["arquivo"]}
                 for e, f in zip(lote, achadas, strict=True)]
        return {"familia": familia, "licenca": lic, "origem": "Google Fonts",
                "envios": [{"id": e["id"], "arquivo": e["arquivo"], "estado": e["estado"]} for e in lista]}

    @app.put("/envios/{envio_id}/partes/{n}")
    async def enviar_parte(envio_id: str, n: int, request: Request) -> dict[str, Any]:
        so_envio(request)
        return await envios.gravar_parte(envio_id, n, request.stream())

    @app.post("/envios/{envio_id}/concluir", status_code=202)
    def concluir_envio(envio_id: str, request: Request) -> dict[str, Any]:
        so_envio(request)
        _envio, comecou = envios.iniciar_conclusao(envio_id)
        if comecou:
            def tarefa() -> None:
                envios.juntar(envio_id)
                criar_job_receber(envio_id)
            em_fundo_seguro(envio_id, tarefa)
        return envios.vista(envios.bruto(envio_id))

    @app.get("/envios/{envio_id}/situacao")
    def situacao_envio(envio_id: str, request: Request) -> dict[str, Any]:
        """Só o estado (o envio_id é a credencial): o MCP explica uma parte cortada pela central (404 ou fechado)."""
        so_envio(request)
        return {"estado": envios.bruto(envio_id)["estado"]}

    @app.get("/envios/{envio_id}")
    def ler_envio(envio_id: str, request: Request, quem: str = "") -> dict[str, Any]:
        so_envio(request)
        envio = envios.ler(envio_id, quem)
        if envio["estado"] == "juntado":
            try:
                criar_job_receber(envio_id)
            except ApiErro as erro:
                envios.marcar(envio_id, estado="erro", erro={"codigo": erro.codigo, "mensagem": erro.mensagem})
            envio = envios.ler(envio_id, quem)
        envio = envios.atualizar(envio, ler_job_de, ler_resultado_de)
        return envios.vista(envio)

    # ---- quadro de revisão (o MCP lê e move versões; o painel usa a mesma loja com a senha dele)
    clientes_dir = raiz / "clientes"
    vozes_dir = raiz / "vozes-omni"

    def so_quadro(request: Request) -> None:
        if escopo_de(request) not in ("total", "mcp"):
            raise proibido("este token não usa o quadro de revisão")

    def item_versao(v: Any, todas: dict[str, Any]) -> dict[str, Any]:
        registro = registro_de(todas, v) or {}  # mp4 regravado com o mesmo nome = Produzido de novo
        status = registro.get("status", "produzido")
        historico = registro.get("historico") or []
        return {"projeto": v.projeto, "versao": v.nome, "tipo": v.tipo, "status": status, "rotulo": ROTULOS[status],
                "receita": v.receita, "voz": v.voz or None,
                "produzido_em": datetime.fromtimestamp(v.mtime, UTC).isoformat(),
                "ultimo_motivo_reprovacao": ultimo_motivo(registro), "historico": historico[-10:],
                # veredito do QC deste arquivo (None = sem conferência); REPROVADO não vai para aprovado nem cliente
                "qc": v.qc, "forcado": v.forcado, "aviso_qc": aviso_qc(v)}

    @app.get("/revisao")
    def listar_revisao(request: Request, cliente: str = "") -> dict[str, Any]:
        so_quadro(request)
        if not re.match(NOME_PASTA, cliente) or not (clientes_dir / cliente / "cliente.json").is_file():
            raise ApiErro(404, "NAO_ENCONTRADO", "cliente não encontrado")
        todas = revisoes.todas()
        lista = versoes(clientes_dir, nomes_desenhados(vozes_dir), cliente=cliente)
        # mesma checagem de /revisao/mover: o que não se pode mover também não aparece
        return {"cliente": cliente, "versoes": [item_versao(v, todas) for v in lista if seguro(clientes_dir, v)]}

    @app.post("/revisao/mover")
    def mover_revisao(pedido: PedidoMover, request: Request) -> dict[str, Any]:
        so_quadro(request)
        v = achar_por_nome(clientes_dir, nomes_desenhados(vozes_dir), pedido.cliente, pedido.projeto, pedido.versao)
        if v is None:
            raise ApiErro(404, "NAO_ENCONTRADO", "versão não encontrada")
        exigir_aprovavel(v, pedido.para)
        revisoes.mover(chave_de(v), pedido.para, pedido.quem, motivo=pedido.motivo, de=pedido.de,
                       via=escopo_de(request), agora=relogio(), arquivo=assinatura(v))
        return {"cliente": v.cliente, **item_versao(v, revisoes.todas())}

    return app
