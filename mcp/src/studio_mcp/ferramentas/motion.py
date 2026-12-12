"""Motion (escopo "videos"): o guia de escrita e o catálogo de telas do palco, para o modelo escrever o motion
(`produzir(receita="motion", decisoes={"motion": {...}})`). Os dois são comandos leves do motor (`videos-motion-guia`
e `videos-motion-telas`, sem cliente): o motor devolve os dados no resultado.json e o MCP só repassa, inteiro (o guia
tem ~58 KB; não há corte no caminho: o motor aceita até 8 MB de dados, a central serve o arquivo sem teto para o token
do MCP e o MCP não trunca o retorno)."""
from __future__ import annotations

import re
from typing import Any

from mcp.server.mcpserver import Context, MCPServer

from ..acesso import Acesso
from ..central import Central, ErroEstudio
from ..config import Settings

ESCOPO = "videos"
PREFIXO = "videos-"
LIMITE_LEVE_S = 60.0
TELA = re.compile(r"^[a-z0-9-]{1,60}$")  # o mesmo padrão do motor


def registrar(mcp: MCPServer, central: Central, acesso: Acesso, cfg: Settings) -> None:
    async def rodar(cmd: str, parametros: dict[str, Any], quem: str) -> dict[str, Any]:
        acesso.contar_job(quem)
        status = await central.job_leve(PREFIXO + cmd, parametros, quem, min(LIMITE_LEVE_S, cfg.espera_max_s))
        res = next((s for s in status.get("saidas", []) if s.endswith("resultado.json")), None)
        return await central.ler_json(res) if res else {}

    @mcp.tool()
    async def motion_guia(ctx: Context) -> dict[str, Any]:
        """O guia de escrita do motion (markdown, ~58 KB): como montar roteiro_md, cenas_ts e video_tsx, o que o
        palco oferece e as regras da marca. Leia inteiro ANTES de escrever um motion e siga o que ele manda."""
        quem = acesso.exigir(ctx, ESCOPO)
        dados = await rodar("motion-guia", {}, quem)
        return {"guia": dados.get("guia", "")}

    @mcp.tool()
    async def motion_telas(ctx: Context, tela: str | None = None) -> dict[str, Any]:
        """Catálogo das telas do CRM que o palco anima. Sem `tela`: a lista (id e título). Com `tela`: a ficha dela
        (contexto, fonte e as fábricas com exports e assinaturas que o video_tsx pode importar)."""
        quem = acesso.exigir(ctx, ESCOPO)
        if tela is not None and not TELA.fullmatch(tela):
            raise ErroEstudio("ENTRADA_INVALIDA: tela = o id de motion_telas (minúsculas, números e hífen)")
        dados = await rodar("motion-telas", {"tela": tela} if tela is not None else {}, quem)
        return {k: dados[k] for k in ("telas", "ficha") if k in dados}
