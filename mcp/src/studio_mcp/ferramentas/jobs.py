"""meus_jobs (escopos "videos" ou "voz"): o que está na fila, rodando e pronto nas últimas horas.

Mostra os jobs do próprio token e os das marcas liberadas para ele (o time trabalha junto na marca); job sem marca
(ex.: uma fala) só aparece para quem pediu. Id de job alheio nunca sai do MCP.
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from ..acesso import Acesso
from ..central import Central, ErroEstudio
from ..comum import LEITURA, data_hora_sp, espera_legivel
from ..config import Settings
from ..links import assinar

ID_JOB = re.compile(r"j_\d{8}_\d{6}_[0-9a-f]{4}")
PRONTO = "concluido"
LINKS_MAX = 10  # jobs concluídos com link da prévia por chamada (cada um lê o status completo)
NOMES = {"falar": "narração", "desenhar-voz": "desenho de voz", "clonar-voz": "clonagem de voz",
         "videos-entregar": "entrega"}


def registrar(mcp: MCPServer, central: Central, acesso: Acesso, cfg: Settings) -> None:
    def link(caminho: str) -> str:
        token = assinar(cfg.segredo_links.get_secret_value(), caminho, cfg.link_horas)
        return f"{cfg.url_publica.rstrip('/')}/a/{token}/{PurePosixPath(caminho).name}"

    def dono_e_marca(job: dict[str, Any]) -> tuple[str | None, str | None]:
        """GET /jobs: `cliente` = o usuário do MCP que pediu (nulo em job de outro token: painel, voz, total);
        `marca` = a pasta do cliente nos videos-* (nula em fala/voz)."""
        return job.get("cliente"), job.get("marca")

    async def link_previa(jid: str) -> dict[str, str] | None:
        try:
            saidas = (await central.ler_job(jid)).get("saidas") or []
        except ErroEstudio:
            return None
        previa = next((s for s in saidas if s.endswith(".mp4") and PurePosixPath(s).name.startswith("previa")), None)
        return {"nome": PurePosixPath(previa).name, "url": link(previa)} if previa else None

    @mcp.tool(title="Meus pedidos", annotations=LEITURA)
    async def meus_jobs(ctx: Context,
                        horas: Annotated[int, Field(ge=1, le=72,
                                                    description="Janela em horas, de 1 a 72 (padrão 24).")] = 24,
                        ) -> dict[str, Any]:
        """O que está na fila, rodando e pronto nas últimas `horas`: seus pedidos e os das suas marcas, com
        cliente, projeto, etapa, progresso, previsão de início (hora de São Paulo) e o link da prévia quando pronta.
        status: na_fila (esperando a vez), aceito (entregue ao motor, ainda não começou), rodando, concluido, erro.
        Use para responder "como está meu vídeo?" sem pedir nada de novo."""
        nome = acesso.exigir_algum(ctx, ("videos", "voz"))
        lista = cfg.clientes[nome].clientes
        itens: list[dict[str, Any]] = []
        links = 0
        for job in sorted(await central.listar_jobs(horas), key=lambda j: j.get("atualizado_em") or "", reverse=True):
            dono, marca = dono_e_marca(job)
            proprio = dono is not None and dono == nome and bool(job.get("id"))
            if not proprio and not (marca and ("*" in lista or marca in lista)):
                continue
            jid, cap = job.get("id"), str(job.get("capacidade") or "")
            etapa = job.get("etapa")
            if isinstance(etapa, str):
                etapa = ID_JOB.sub(lambda m: m.group(0) if proprio and m.group(0) == jid else "outro job", etapa)
            item: dict[str, Any] = {
                **({"job_id": jid} if proprio else {"de_outra_pessoa": True}),
                "o_que": NOMES.get(cap, cap.removeprefix("videos-")), "cliente": marca,
                "projeto": job.get("projeto"),
                "status": job.get("status"), "etapa": etapa or None, "progresso": job.get("progresso"),
                "atualizado": data_hora_sp(job.get("atualizado_em"))}
            if job.get("status") not in (PRONTO, "erro"):
                espera = espera_legivel(job)
                item |= {k: espera[k] for k in ("comeca_por_volta_de", "para_o_usuario") if k in espera}
            elif job.get("status") == PRONTO and proprio and cap in ("videos-produzir", "videos-previa") \
                    and links < LINKS_MAX:
                links += 1
                item["previa"] = await link_previa(jid)
            itens.append({k: v for k, v in item.items() if v is not None})
        resumo = {s: sum(1 for i in itens if i.get("status") == s) for s in ("na_fila", "aceito", "rodando", PRONTO, "erro")}
        return {"jobs": itens, "resumo": {k: v for k, v in resumo.items() if v},
                "url_expira_em_horas": cfg.link_horas}
