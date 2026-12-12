"""Envio de arquivos (escopo "videos"): enviar_arquivo (partes por requests/curl em /e/...), trazer_arquivo (link https,
baixado pela central) e resultado_envio. O arquivo vai para brutos/ (bruto) ou para as pastas do cliente (material,
marca); quem põe no lugar é o motor de vídeos (videos-receber), depois de a central juntar e conferir.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from mcp.server.mcpserver import Context, MCPServer

from ..acesso import Acesso
from ..central import Central, ErroEstudio
from ..config import Settings

ESCOPO = "videos"
TIPOS = ("bruto", "material", "marca")
ID_ENVIO = re.compile(r"^[A-Za-z0-9_-]{32}$")
SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
FIM = frozenset({"concluido", "erro", "aberto"})  # estados em que esperar não muda nada


def instrucoes_envio(env: dict[str, Any], url_parte: str, url_concluir: str) -> str:
    return f"""Envie o arquivo em {env['partes']} parte(s) de {env['parte_bytes']} bytes (a última pode ser menor), em \
qualquer ordem; reenviar uma parte é seguro. Depois chame o concluir e, em seguida, resultado_envio("{env['id']}").
Validade: {env['expira_em']} (renova a cada parte recebida).

Python (Execução de código do Claude web; precisa da rede liberada para studio-mcp.cubosuite.com.br):
import requests
CAMINHO = "<caminho do arquivo>"
PARTE = {env['parte_bytes']}
with open(CAMINHO, "rb") as f:
    for n in range({env['partes']}):
        f.seek(n * PARTE)
        r = requests.put("{url_parte}".format(n=n), data=f.read(PARTE), timeout=600)
        r.raise_for_status()
requests.post("{url_concluir}", timeout=120).raise_for_status()

curl (terminal; macOS e Linux):
for n in $(seq 0 {env['partes'] - 1}); do
  dd if="<arquivo>" bs={env['parte_bytes']} skip="$n" count=1 2>/dev/null |
    curl -fsS -X PUT --data-binary @- "{url_parte.replace('{n}', '$n')}" || break
done
curl -fsS -X POST "{url_concluir}"

Respostas das partes: 200 = recebida; 404 = envio não encontrado e 409/410 = envio fechado ou expirado (chame
enviar_arquivo de novo); 413 = parte maior que {env['parte_bytes']} bytes; 507 = disco do estúdio cheio (tente mais
tarde).
"""


def registrar(mcp: MCPServer, central: Central, acesso: Acesso, cfg: Settings) -> None:
    base = cfg.url_publica.rstrip("/")

    def espera(esperar_s: int) -> int:
        return max(0, min(esperar_s, cfg.espera_max_s))

    def conferir_tipo(tipo: str) -> None:
        if tipo not in TIPOS:
            raise ErroEstudio(f"ENTRADA_INVALIDA: tipo {tipo!r}; use bruto (vídeo/áudio gravado), material (b-roll, "
                              "música, imagem) ou marca (logo png/svg, fonte otf/ttf/woff2)")

    @mcp.tool()
    async def enviar_arquivo(ctx: Context, cliente: str, nome: str, tipo: str, tamanho: int,
                             sha256: str) -> dict[str, Any]:
        """Abre o envio de um arquivo para o estúdio e devolve as URLs das partes (50 MB cada) e as instruções.

        tipo: "bruto" (vídeo/áudio gravado: mp4, mov, m4a, wav; até 4 GB), "material" (b-roll, música, imagem; até 4 GB)
        ou "marca" (logo png/svg, fonte otf/ttf/woff2; até 50 MB). tamanho em bytes e sha256 do arquivo inteiro
        (calcule antes, na execução de código). Depois de enviar as partes e chamar o concluir: resultado_envio.
        """
        nome_token = acesso.exigir(ctx, ESCOPO)
        await acesso.exigir_marca(nome_token, cliente)
        conferir_tipo(tipo)
        if not isinstance(tamanho, int) or tamanho <= 0:
            raise ErroEstudio("ENTRADA_INVALIDA: tamanho em bytes (> 0)")
        if not SHA256.fullmatch(sha256 or ""):
            raise ErroEstudio("ENTRADA_INVALIDA: sha256 = 64 caracteres hexadecimais do arquivo inteiro")
        acesso.contar_job(nome_token)
        env = await central.criar_envio({"quem": nome_token, "cliente": cliente, "nome": nome, "tipo": tipo,
                                         "tamanho": tamanho, "sha256": sha256.lower()})
        url_parte = f"{base}/e/{env['id']}/{{n}}"
        url_concluir = f"{base}/e/{env['id']}/concluir"
        return {"envio_id": env["id"], "url_parte": url_parte, "url_concluir": url_concluir,
                "parte_bytes": env["parte_bytes"], "partes": env["partes"], "expira_em": env["expira_em"],
                "instrucoes": instrucoes_envio(env, url_parte, url_concluir)}

    @mcp.tool()
    async def trazer_arquivo(ctx: Context, cliente: str, nome: str, tipo: str, url: str) -> dict[str, Any]:
        """Reserva do enviar_arquivo: o estúdio baixa de um link https público que aponte direto para o arquivo
        (não para uma página de download do Drive ou do WeTransfer: se abrir uma página, volta TIPO_INVALIDO).
        Mesmos tipos e limites. Acompanhe com resultado_envio."""
        nome_token = acesso.exigir(ctx, ESCOPO)
        await acesso.exigir_marca(nome_token, cliente)
        conferir_tipo(tipo)
        if not isinstance(url, str) or not url.startswith("https://") or len(url) > 2000:
            raise ErroEstudio("ENTRADA_INVALIDA: só link https público (até 2000 caracteres)")
        acesso.contar_job(nome_token)
        env = await central.trazer_envio({"quem": nome_token, "cliente": cliente, "nome": nome, "tipo": tipo,
                                          "url": url})
        return {"envio_id": env["id"], "estado": env["estado"],
                "aviso": "baixando no estúdio; chame resultado_envio com este envio_id"}

    @mcp.tool()
    async def resultado_envio(ctx: Context, envio_id: str, esperar_s: int = 60) -> dict[str, Any]:
        """Estado de um envio: aberto (faltam partes), juntando/recebendo (conferindo), concluido (nome_final) ou erro."""
        nome_token = acesso.exigir(ctx, ESCOPO)
        if not isinstance(envio_id, str) or not ID_ENVIO.fullmatch(envio_id):
            raise ErroEstudio(f"NAO_ENCONTRADO: nenhum envio seu com o id {envio_id!r}")
        fim = time.monotonic() + espera(esperar_s)
        while True:
            e = await central.ler_envio(envio_id, nome_token)
            if e["estado"] in FIM or time.monotonic() >= fim:
                break
            await asyncio.sleep(central.intervalo_s)
        corpo: dict[str, Any] = {"envio_id": envio_id, "estado": e["estado"], "cliente": e.get("cliente"),
                                 "tipo": e.get("tipo")}
        if e["estado"] == "concluido":
            corpo |= {"nome_final": e.get("nome_final"), "destino": e.get("destino"),
                      "reaproveitado": e.get("reaproveitado")}
            corpo["proximo"] = (f'produzir(cliente="{e.get("cliente")}", fonte="{e.get("nome_final")}")'
                                if e.get("tipo") == "bruto" else "o arquivo já está nas pastas do cliente")
        elif e["estado"] == "erro":
            corpo["erro"] = e.get("erro")
        elif e["estado"] == "aberto":
            corpo |= {"recebidas": e.get("recebidas"), "partes": e.get("partes"),
                      "aviso": "faltam partes: reenvie as que faltam e chame o concluir"}
        else:
            corpo["aviso"] = (e.get("aviso") or "") + " ainda conferindo; chame resultado_envio de novo"
        return corpo
