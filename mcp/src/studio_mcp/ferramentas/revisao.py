"""Quadro de revisão (escopo "videos"): ler o status das versões e movê-las, como o time faz no painel.

Usa o mesmo escopo do motor de vídeos: revisar faz parte do fluxo do reel (quem gera e entrega a marca pode dizer em
que pé está a versão) e vale só para as marcas em `clientes` do token. Marca de outro Hermes recebe a mesma resposta
de uma marca que não existe.
"""
from __future__ import annotations

import re
from typing import Any

from mcp.server.mcpserver import Context, MCPServer

from ..acesso import Acesso
from ..central import Central, ErroEstudio
from ..comum import data_hora_sp
from ..config import Settings
from ..links import caminho_versao, url_assinada

ESCOPO = "videos"
NOME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")
PARA = ("revisao", "cliente", "aprovado", "reprovado")
MOTIVO_MAX = 500
VERSAO_NAO_ENCONTRADA = "NAO_ENCONTRADO: versão não encontrada"


ACOES = {"produzido": "voltou para produzido", "revisao": "foi para revisão interna", "cliente": "foi para o cliente",
         "aprovado": "aprovado", "reprovado": "reprovado"}


def evento_curto(evento: dict[str, Any]) -> str:
    """'aprovado por claude-web-david em 07/12 14:03' (+ o motivo); sem mtime/tamanho do arquivo."""
    texto = f"{ACOES.get(str(evento.get('para')), str(evento.get('para')))} por {evento.get('quem') or '?'}"
    quando = data_hora_sp(evento.get("quando"))
    if quando:
        texto += f" em {quando}"
    if evento.get("motivo"):
        texto += f": {evento['motivo']}"
    return texto


def parte_segura(nome: object) -> bool:
    """Projeto e arquivo como estão na pasta (ex.: "Reel final.mp4"): só não podem ser caminho."""
    return isinstance(nome, str) and 0 < len(nome) <= 200 and nome not in (".", "..") \
        and not any(c in nome for c in ("/", "\\", "\0"))


def registrar(mcp: MCPServer, central: Central, acesso: Acesso, cfg: Settings) -> None:
    def liberada(nome: str, cliente: str) -> bool:
        lista = cfg.clientes[nome].clientes
        return bool(NOME.fullmatch(cliente or "")) and ("*" in lista or cliente in lista)

    async def pedir(chamada: Any, nao_encontrado: str) -> Any:
        try:
            return await chamada
        except ErroEstudio as e:
            if str(e).startswith("NAO_ENCONTRADO"):
                raise ErroEstudio(nao_encontrado) from None
            raise

    @mcp.tool()
    async def revisao_listar(ctx: Context, cliente: str, projeto: str | None = None) -> dict[str, Any]:
        """Versões (prévias e entregas) de uma marca com o status no quadro de revisão e o motivo da última
        reprovação. Leia `ultimo_motivo_reprovacao` antes de refazer uma versão reprovada. `qc`/`aviso_qc`: veredito
        do QC deste arquivo; REPROVADA não vai para aprovado nem cliente (VERSAO_REPROVADA_QC); "sem conferência" =
        sem veredito, avise o usuário antes de aprovar."""
        nome = acesso.exigir(ctx, ESCOPO)
        await acesso.exigir_marca(nome, cliente)
        try:
            dados = await central.revisao_listar(cliente)
        except ErroEstudio as e:
            if str(e).startswith("NAO_ENCONTRADO"):
                raise ErroEstudio(await acesso.marcas.nao_encontrado(nome, cliente), "NAO_ENCONTRADO") from None
            raise
        versoes = [enxuta(cliente, v) for v in dados.get("versoes", [])
                   if projeto is None or v.get("projeto") == projeto]
        return {"cliente": cliente, "versoes": versoes, "url_expira_em_horas": cfg.link_horas}

    def url(cliente: str, projeto: str, versao: str, tipo: str | None) -> str | None:
        if not (parte_segura(projeto) and parte_segura(versao)):
            return None
        return url_assinada(cfg.segredo_links.get_secret_value(), cfg.url_publica,
                            caminho_versao(cliente, projeto, versao, tipo), cfg.link_horas)

    def enxuta(cliente: str, v: dict[str, Any]) -> dict[str, Any]:
        corpo = {k: x for k, x in v.items() if k not in ("historico", "produzido_em")}
        corpo["url"] = url(cliente, v.get("projeto"), v.get("versao"), v.get("tipo"))
        if v.get("produzido_em"):
            corpo["produzido_em"] = data_hora_sp(v["produzido_em"])
        corpo["historico"] = [evento_curto(e) for e in v.get("historico") or [] if isinstance(e, dict)]
        return corpo

    @mcp.tool()
    async def projetos(ctx: Context, cliente: str) -> dict[str, Any]:
        """Projetos de uma marca, do mais recente ao mais antigo, com as versões de cada um: veredito do QC, status
        no quadro de revisão e o link (24 h) para ver cada versão. Use para achar o projeto certo antes de ajustar
        ou entregar."""
        nome = acesso.exigir(ctx, ESCOPO)
        await acesso.exigir_marca(nome, cliente)
        achados = await acesso.marcas.projetos(nome, cliente)
        if achados is None:
            raise ErroEstudio("MOTOR_INDISPONIVEL: o motor de vídeos não respondeu agora; tente de novo em instantes")
        try:  # o quadro diz se cada versão é prévia (.tmp) ou entrega; sem ele, vale o nome
            tipos = {(v.get("projeto"), v.get("versao")): v.get("tipo")
                     for v in (await central.revisao_listar(cliente)).get("versoes", [])}
        except ErroEstudio:
            tipos = {}
        lista = []
        for p in achados:
            versoes = [{**{k: v.get(k) for k in ("versao", "qc", "status_quadro")},
                        "url": url(cliente, p.get("projeto"), v.get("versao"), tipos.get((p.get("projeto"), v.get("versao"))))}
                       for v in p.get("versoes") or [] if isinstance(v, dict) and v.get("versao")]
            lista.append({"projeto": p.get("projeto"), "receita": p.get("receita"),
                          "atualizado": data_hora_sp(p.get("atualizado_em")), "versoes": versoes})
        return {"cliente": cliente, "projetos": lista, "url_expira_em_horas": cfg.link_horas}

    @mcp.tool()
    async def revisao_mover(ctx: Context, cliente: str, projeto: str, versao: str, para: str,
                            motivo: str | None = None) -> dict[str, Any]:
        """Move uma versão no quadro de revisão. `versao` é o nome do arquivo (ex.: v2.mp4 ou previa-3.mp4).
        `para`: revisao (revisão interna), cliente (com o cliente), aprovado, reprovado (exige `motivo`, 1–500
        caracteres). Caminhos: produzido → revisao → cliente → aprovado|reprovado; revisao → aprovado|reprovado;
        reprovado → revisao (versão refeita); aprovado → revisao (desfazer uma aprovação)."""
        nome = acesso.exigir(ctx, ESCOPO)
        if para not in PARA:
            raise ErroEstudio(f"ENTRADA_INVALIDA: para deve ser um de {', '.join(PARA)}")
        motivo = (motivo or "").strip() or None
        if para == "reprovado" and motivo is None:
            raise ErroEstudio(f"ENTRADA_INVALIDA: reprovar exige um motivo de 1 a {MOTIVO_MAX} caracteres")
        if motivo is not None and len(motivo) > MOTIVO_MAX:
            raise ErroEstudio(f"ENTRADA_INVALIDA: motivo com mais de {MOTIVO_MAX} caracteres")
        if not (liberada(nome, cliente) and parte_segura(projeto) and parte_segura(versao)
                and versao.endswith(".mp4")):
            raise ErroEstudio(VERSAO_NAO_ENCONTRADA)
        return await pedir(central.revisao_mover(cliente, projeto, versao, para, motivo, quem=nome),
                           VERSAO_NAO_ENCONTRADA)
