"""Cliente assíncrono da central do cubo-studio (studio-api), pela rede interna."""
from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError


# o que fazer com o erro de job que o motor repassa com código próprio (revisão 08/12)
DICAS = {
    "TRAVADO": "outro processo está usando o projeto: espere um pouco e tente de novo, ou chame um humano; "
               "nunca apague a trava (.tmp/.lock)",
    "ENTRADA_INVALIDA": "o pedido tem um valor que o motor não aceita: corrija conforme a mensagem (veja "
                        "comandos_video) antes de pedir de novo; não repita o mesmo pedido",
    "MOTOR_PERDEU_JOB": "o motor reiniciou no meio do trabalho e o job se perdeu: peça de novo uma vez (as etapas "
                        "já feitas não se repetem); se perder de novo, chame um humano",
    "MOTOR_INDISPONIVEL": "o estúdio (ou um motor) está fora do ar agora: avise o usuário e tente de novo em alguns "
                          "minutos; não repita em sequência",
    "TEMPO_ESGOTADO": "o trabalho passou do tempo máximo e foi interrompido: tente de novo uma vez; se repetir, "
                      "chame um humano",
    "OCUPADO": "o motor está ocupado com outro pedido: espere o tempo sugerido e tente de novo (não é erro seu)",
}


class ErroEstudio(ToolError):
    """Erro com mensagem legível para o agente (o MCP repassa o texto de ToolError).

    `codigo` e `detalhes` ficam no objeto para quem chama decidir (ex.: OCUPADO com tentar_em_s)."""

    def __init__(self, mensagem: str, codigo: str | None = None, detalhes: dict[str, Any] | None = None):
        super().__init__(mensagem)
        self.codigo = codigo or (mensagem.split(":", 1)[0] if ":" in mensagem else None)
        self.detalhes = detalhes or {}


def com_dica(codigo: str | None, mensagem: str) -> str:
    dica = DICAS.get(str(codigo))
    return f"{mensagem} — {dica}" if dica and dica not in mensagem else mensagem


def _erro(r: httpx.Response) -> ErroEstudio:
    try:
        corpo = r.json()
    except ValueError:
        return ErroEstudio(f"HTTP {r.status_code} da central")
    codigo, msg, det = corpo.get("codigo"), corpo.get("mensagem"), corpo.get("detalhes") or {}
    if codigo == "JANELA_PRODUCAO":
        msg = f"{msg}. A GPU libera em {det.get('libera_em')}; tente de novo depois disso"
    elif codigo == "OCUPADO":
        prev, tentar = det.get("previsao_fim"), det.get("tentar_em_s")
        msg = f"{msg}. Outro job está rodando no motor" + (
            f"; tente de novo em {int(tentar)} s" if isinstance(tentar, (int, float)) else
            f"; previsão de fim {prev}" if prev else "; tente em alguns minutos")
    return ErroEstudio(com_dica(codigo, f"{codigo}: {msg}"), codigo, det)


class Central:
    def __init__(self, url: str, token: str, transporte: httpx.AsyncBaseTransport | None = None,
                 intervalo_s: float = 2.0):
        self._cliente = httpx.AsyncClient(base_url=url, headers={"Authorization": f"Bearer {token}"},
                                          timeout=30.0, transport=transporte)
        self.intervalo_s = intervalo_s

    async def _pedir(self, metodo: str, caminho: str, **kw: Any) -> httpx.Response:
        try:
            r = await self._cliente.request(metodo, caminho, **kw)
        except httpx.HTTPError as e:
            raise ErroEstudio(com_dica("MOTOR_INDISPONIVEL",
                                       f"MOTOR_INDISPONIVEL: central fora do ar ({type(e).__name__})")) from None
        if not r.is_success:
            raise _erro(r)
        return r

    async def capacidades(self) -> dict[str, Any]:
        return (await self._pedir("GET", "/capacidades")).json()

    async def estado(self, cliente: str | None = None) -> dict[str, Any]:
        """`cliente` = o usuário do MCP: a central só põe id e cliente nos jobs da fila que são dele."""
        return (await self._pedir("GET", "/estado", params={"cliente": cliente} if cliente else None)).json()

    async def criar_job(self, capacidade: str, parametros: dict[str, Any], entradas: list[str] | None = None,
                        cliente: str | None = None, estimativa_s: int = 0) -> str:
        corpo = {"capacidade": capacidade, "parametros": parametros, "entradas": entradas or [], "cliente": cliente,
                 "estimativa_s": estimativa_s}
        return (await self._pedir("POST", "/jobs", json=corpo)).json()["id"]

    async def criar_falas(self, corpo: dict[str, Any]) -> dict[str, Any]:
        """POST /voz/falas: 1 a 4 vozes com o mesmo texto; a central confere a cota da marca para todas antes de
        criar os jobs."""
        return (await self._pedir("POST", "/voz/falas", json=corpo)).json()

    async def revisao_listar(self, cliente: str) -> dict[str, Any]:
        return (await self._pedir("GET", "/revisao", params={"cliente": cliente})).json()

    async def revisao_mover(self, cliente: str, projeto: str, versao: str, para: str, motivo: str | None,
                            quem: str) -> dict[str, Any]:
        corpo = {"cliente": cliente, "projeto": projeto, "versao": versao, "para": para, "motivo": motivo,
                 "quem": quem}
        return (await self._pedir("POST", "/revisao/mover", json=corpo)).json()

    async def listar_jobs(self, horas: int = 24) -> list[dict[str, Any]]:
        return (await self._pedir("GET", "/jobs", params={"horas": horas})).json().get("jobs") or []

    async def historico(self, params: dict[str, str]) -> list[dict[str, Any]]:
        return (await self._pedir("GET", "/historico", params=params)).json().get("itens") or []

    async def marcar_historico(self, job_id: str, corpo: dict[str, Any]) -> dict[str, Any]:
        return (await self._pedir("POST", f"/historico/{job_id}", json=corpo)).json()

    async def job_leve(self, capacidade: str, parametros: dict[str, Any], cliente: str,
                       limite_s: float) -> dict[str, Any]:
        """Cria um job leve e espera terminar. Motor ocupado (409 OCUPADO com tentar_em_s): tenta de novo uma vez,
        se a espera couber no limite; senão o OCUPADO sobe para quem chamou."""
        fim = time.monotonic() + limite_s
        try:
            job_id = await self.criar_job(capacidade, parametros, cliente=cliente)
        except ErroEstudio as e:
            tentar = e.detalhes.get("tentar_em_s") if e.codigo == "OCUPADO" else None
            if not isinstance(tentar, (int, float)) or time.monotonic() + tentar >= fim:
                raise
            await asyncio.sleep(max(0.0, float(tentar)))
            job_id = await self.criar_job(capacidade, parametros, cliente=cliente)
        status = await self.esperar(job_id, max(0.0, fim - time.monotonic()))
        if status["status"] != "concluido":
            raise ErroEstudio(com_dica("TEMPO_ESGOTADO", f"TEMPO_ESGOTADO: {capacidade} não terminou a tempo"),
                              "TEMPO_ESGOTADO")
        return status

    async def ler_job(self, job_id: str) -> dict[str, Any]:
        return (await self._pedir("GET", f"/jobs/{job_id}")).json()

    async def cancelar(self, job_id: str) -> dict[str, Any]:
        return (await self._pedir("DELETE", f"/jobs/{job_id}")).json()

    async def esperar(self, job_id: str, limite_s: float) -> dict[str, Any]:
        """Status do job quando terminar ou quando passar `limite_s` (o que vier primeiro)."""
        fim = time.monotonic() + limite_s
        while True:
            status = (await self._pedir("GET", f"/jobs/{job_id}")).json()
            if status["status"] == "concluido":
                return status
            if status["status"] == "erro":
                erro = status.get("erro") or {}
                raise ErroEstudio(com_dica(erro.get("codigo"),
                                           f"job {job_id} falhou: {erro.get('codigo')}: {erro.get('mensagem')}"),
                                  str(erro.get("codigo")))
            if time.monotonic() >= fim:
                return status
            await asyncio.sleep(self.intervalo_s)

    async def ler_bytes(self, caminho: str) -> bytes:
        return (await self._pedir("GET", f"/arquivos/{caminho}")).content

    async def ler_json(self, caminho: str) -> Any:
        return (await self._pedir("GET", f"/arquivos/{caminho}")).json()

    async def enviar(self, caminho: str, dados: bytes) -> None:
        await self._pedir("PUT", f"/arquivos/{caminho}", content=dados)

    async def criar_envio(self, corpo: dict[str, Any]) -> dict[str, Any]:
        return (await self._pedir("POST", "/envios", json=corpo)).json()

    async def trazer_envio(self, corpo: dict[str, Any]) -> dict[str, Any]:
        return (await self._pedir("POST", "/envios/trazer", json=corpo)).json()

    async def marca_site(self, corpo: dict[str, Any]) -> dict[str, Any]:
        """Cadastro: cores e fontes lidas do site pela central (nada gravado)."""
        return (await self._pedir("POST", "/marca/site", json=corpo, timeout=90.0)).json()

    async def fontes_google(self, corpo: dict[str, Any]) -> dict[str, Any]:
        """Cadastro: família do Google Fonts (licença conferida) → envios trazer dos .woff2."""
        return (await self._pedir("POST", "/marca/fontes-google", json=corpo, timeout=90.0)).json()

    async def ler_envio(self, envio_id: str, quem: str) -> dict[str, Any]:
        return (await self._pedir("GET", f"/envios/{envio_id}", params={"quem": quem})).json()

    async def repassar(self, metodo: str, caminho: str, envio_id: str | None = None,
                       **kw: Any) -> tuple[int, dict[str, Any]]:
        """Pedido das rotas públicas /e/... (o curl/requests do Claude web): status e corpo da central como vieram.
        A central recusa uma parte (envio desconhecido ou fechado) sem ler o corpo e fecha a conexão: o httpx vê erro
        de escrita. Com `envio_id`, a situação do envio diz o código certo (404/409) em vez de 502."""
        try:
            r = await self._cliente.request(metodo, caminho, timeout=httpx.Timeout(30.0, read=120.0), **kw)
        except httpx.HTTPError as e:
            if envio_id is not None:
                explicado = await self._situacao(envio_id)
                if explicado is not None:
                    return explicado
            return 502, {"codigo": "MOTOR_INDISPONIVEL", "mensagem": f"central fora do ar ({type(e).__name__})"}
        try:
            corpo = r.json()
        except ValueError:
            corpo = {"codigo": "ERRO", "mensagem": f"HTTP {r.status_code} da central"}
        return r.status_code, corpo

    async def _situacao(self, envio_id: str) -> tuple[int, dict[str, Any]] | None:
        try:
            r = await self._cliente.get(f"/envios/{envio_id}/situacao", timeout=15.0)
        except httpx.HTTPError:
            return None
        if r.status_code == 404:
            return 404, {"codigo": "NAO_ENCONTRADO", "mensagem": "envio não encontrado"}
        try:
            estado = r.json().get("estado") if r.status_code == 200 else None
        except ValueError:
            return None
        if estado is not None and estado != "aberto":
            return 409, {"codigo": "ENVIO_FECHADO", "mensagem": f"o envio já está {estado}"}
        return None

    async def fluxo(self, caminho: str, faixa: str | None = None):
        """Abre o arquivo da central em streaming (para os links de download); `faixa` = cabeçalho Range."""
        pedido = self._cliente.build_request("GET", f"/arquivos/{caminho}",
                                             headers={"Range": faixa} if faixa else None)
        return await self._cliente.send(pedido, stream=True)
