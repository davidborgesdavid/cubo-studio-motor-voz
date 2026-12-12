"""historico (escopos "videos" ou "voz"): as gerações dos últimos 30 dias, as suas e as das marcas liberadas para
o token (o time trabalha junto na marca), a estrela que guarda para sempre e o link para baixar. Id de geração
alheia nunca sai do MCP; guardar e baixar só o que é seu."""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any, Literal

from mcp.server.mcpserver import Context, MCPServer

from ..acesso import Acesso
from ..central import Central, ErroEstudio
from ..comum import data_hora_sp, dia_sp
from ..config import Settings
from ..links import assinar

ID_JOB = re.compile(r"^j_\d{8}_\d{6}_[0-9a-f]{4}$")
MIDIA = (".mp3", ".wav", ".mp4", ".jpg", ".jpeg", ".png", ".webp")
GUARDADO = "guardado (★)"


def registrar(mcp: MCPServer, central: Central, acesso: Acesso, cfg: Settings) -> None:
    def link(caminho: str) -> str:
        token = assinar(cfg.segredo_links.get_secret_value(), caminho, cfg.link_horas)
        return f"{cfg.url_publica.rstrip('/')}/a/{token}/{PurePosixPath(caminho).name}"

    async def meu_job(nome: str, job_id: str | None) -> dict[str, Any]:
        if not job_id or not ID_JOB.fullmatch(job_id):
            raise ErroEstudio("ENTRADA_INVALIDA: job_id é obrigatório em guardar, tirar_estrela e link (use o job_id "
                              "que historico acao=listar devolve)")
        status = await central.ler_job(job_id)
        if status.get("cliente") != nome:
            raise ErroEstudio("PROIBIDO: essa geração não é sua; só quem pediu guarda ou baixa (as das suas marcas "
                              "aparecem no listar, sem job_id)")
        return status

    @mcp.tool()
    async def historico(ctx: Context,
                        acao: Literal["listar", "guardar", "tirar_estrela", "link"] = "listar",
                        tipo: Literal["", "voz", "video", "animacao", "imagem"] = "",
                        periodo: Literal["", "hoje", "7", "30"] = "",
                        guardados: bool = False, expirando: bool = False,
                        cliente: str | None = None, job_id: str | None = None) -> dict[str, Any]:
        """Histórico de gerações (vozes, vídeos, animações e imagens) dos últimos 30 dias: o que passa disso é
        apagado sozinho, menos o que tiver estrela. listar: as suas e as das suas marcas, mais novas primeiro, com
        "fica_ate" (DD/MM) ou "guardado (★)". guardar: põe a estrela (não expira mais); tirar_estrela: volta a
        expirar em 30 dias da criação. link: links para baixar os arquivos de uma geração sua. Use quando o
        usuário pedir "aquela narração de ontem", "guarda essa" ou "o que vai expirar"."""
        nome = acesso.exigir_algum(ctx, ("videos", "voz"))
        if acao == "listar":
            if cliente:
                await acesso.exigir_marca(nome, cliente)
            lista = cfg.clientes[nome].clientes
            # a central filtra por quem e pelas marcas antes de cortar no limite; o filtro abaixo fica de garantia
            params = {"tipo": tipo, "periodo": periodo, "guardados": "true" if guardados else "",
                      "expira": "true" if expirando else "", "marca": cliente or "", "quem": nome,
                      "marcas": "*" if "*" in lista else ",".join(lista)}
            itens = []
            for it in await central.historico({k: v for k, v in params.items() if v}):
                proprio = bool(it.get("id")) and it.get("quem") == nome
                marca = it.get("marca")
                if not proprio and not (marca and ("*" in lista or marca in lista)):
                    continue
                item = {**({"job_id": it["id"]} if proprio else {"de_outra_pessoa": True}),
                        "titulo": it.get("titulo"), "tipo": it.get("tipo"), "cliente": marca,
                        "criado": data_hora_sp(it.get("criado_em")),
                        "fica_ate": GUARDADO if it.get("guardado") else dia_sp(it.get("expira_em")),
                        "guardado": bool(it.get("guardado"))}
                itens.append({k: v for k, v in item.items() if v is not None})
            return {"itens": itens, "total": len(itens)}
        status = await meu_job(nome, job_id)
        if acao in ("guardar", "tirar_estrela"):
            r = await central.marcar_historico(status["id"], {"guardado": acao == "guardar"})
            return {"job_id": status["id"], "guardado": bool(r.get("guardado")),
                    "fica_ate": f"{GUARDADO}: não expira" if r.get("guardado") else dia_sp(r.get("expira_em"))}
        arquivos = [s for s in status.get("saidas") or [] if isinstance(s, str) and s.lower().endswith(MIDIA)]
        return {"job_id": status["id"], "arquivos": [{"nome": PurePosixPath(s).name, "url": link(s)} for s in arquivos],
                "url_expira_em_horas": cfg.link_horas}
