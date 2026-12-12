"""Peças comuns às ferramentas: hora de São Paulo, esperas legíveis, sugestão de nome, anotações MCP e a prévia
na conversa (link + folha de quadros)."""
from __future__ import annotations

import difflib
import math
from datetime import UTC, datetime, timedelta, timezone
from pathlib import PurePosixPath
from typing import Any

from mcp.types import ImageContent, TextContent, ToolAnnotations

# Brasília sem horário de verão desde 2019: deslocamento fixo, sem depender do tzdata (Windows/container slim)
FUSO_SP = timezone(timedelta(hours=-3), "BRT")
NA_FILA = ("na_fila", "aceito")
CONSULTA_MIN_S = 20
CONSULTA_MAX_S = 600
FOLHA_MAX_BYTES = 600 * 1024  # o motor promete < 400 KB; acima disso não embute (o link basta)

MOTIVOS_ESPERA = {
    "motor_ocupado": "o motor está terminando outro pedido",
    "gpu_ocupada_outro_motor": "a GPU está com um trabalho grande de outro motor",
    "janela": "é o horário da produção da Cubo (dias úteis, 11h15–13h)",
    "vram": "falta memória livre na GPU",
}

# anotações MCP (o cliente usa para pedir confirmação e decidir se pode repetir)
LEITURA = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
CRIA = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
IDEMPOTENTE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                              open_world_hint=False)
DESTRUTIVA = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                             open_world_hint=False)
EXTERNA = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True)


def _instante(iso: Any) -> datetime | None:
    if not isinstance(iso, str) or not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def hora_sp(iso: Any, agora: datetime | None = None) -> str | None:
    """"13:05" (hoje), "amanhã 09:00" ou "12/12 09:00", no horário de São Paulo."""
    dt = _instante(iso)
    if dt is None:
        return None
    local, hoje = dt.astimezone(FUSO_SP), (agora or datetime.now(UTC)).astimezone(FUSO_SP).date()
    if local.date() <= hoje:
        return f"{local:%H:%M}"
    if local.date() == hoje + timedelta(days=1):
        return f"amanhã {local:%H:%M}"
    return f"{local:%d/%m %H:%M}"


def data_hora_sp(iso: Any) -> str | None:
    dt = _instante(iso)
    return f"{dt.astimezone(FUSO_SP):%d/%m %H:%M}" if dt else None


def dia_sp(iso: Any) -> str | None:
    """"11/01": o dia, no horário de São Paulo (para "fica no histórico até")."""
    dt = _instante(iso)
    return f"{dt.astimezone(FUSO_SP):%d/%m}" if dt else None


def aviso_historico(status: dict[str, Any]) -> dict[str, Any]:
    """Para as respostas de geração terminada: até quando fica no histórico (spec B) e a cota do dia da marca. Usa
    os campos "historico" e "cota" do GET /jobs/{id} da central; sem eles, nada."""
    extra: dict[str, Any] = {}
    hist = status.get("historico")
    if isinstance(hist, dict):
        if hist.get("guardado"):
            extra["historico"] = "guardado no histórico (★): não expira"
        elif dia_sp(hist.get("expira_em")):
            extra["historico"] = (f"fica no histórico até {dia_sp(hist['expira_em'])} "
                                  "(guarde com a estrela: historico acao=guardar)")
    cota = status.get("cota")
    if isinstance(cota, dict) and isinstance(cota.get("usado"), int) and isinstance(cota.get("limite"), int):
        resta = max(0, cota["limite"] - cota["usado"])
        extra["cota_do_dia"] = (f"{cota.get('cliente')}: {cota['usado']} de {cota['limite']} gerações hoje "
                                f"(restam {resta})" + ("; perto do limite, avise o usuário" if cota.get("aviso") else ""))
    return extra


def espera_legivel(status: dict[str, Any], agora: datetime | None = None) -> dict[str, Any]:
    """Para um job que não terminou: quando deve começar, a frase pronta e quando consultar de novo."""
    agora = agora or datetime.now(UTC)
    estimativa = status.get("estimativa_s") or 0
    progresso = status.get("progresso") or 0.0
    na_fila = status.get("status") in NA_FILA
    inicio = _instante(status.get("previsao_inicio"))
    motivo = MOTIVOS_ESPERA.get(str(status.get("bloqueado_por")))
    corpo: dict[str, Any] = {}
    if na_fila:
        hora = hora_sp(status.get("previsao_inicio"), agora) if inicio and inicio > agora else None
        if hora:
            corpo["comeca_por_volta_de"] = hora
        frase = "Está na fila" + (f" ({motivo})" if motivo else "")
        frase += f": começa por volta de {hora}." if hora else ": começa assim que o estúdio liberar."
        ate = (inicio - agora).total_seconds() if inicio and inicio > agora else estimativa / 4 or 60
    else:
        frase = "Em andamento" + (f" ({round(progresso * 100)}%)" if progresso else "") + "."
        ate = (estimativa * (1 - progresso) / 3) if estimativa else 60
    corpo["consultar_de_novo_em_s"] = int(min(CONSULTA_MAX_S, max(CONSULTA_MIN_S, math.ceil(ate))))
    corpo["para_o_usuario"] = frase + " O pedido já está garantido; eu acompanho e aviso quando ficar pronto."
    return corpo


def sugerir(errado: str, opcoes: list[str]) -> str | None:
    achados = difflib.get_close_matches((errado or "").strip().lower(), opcoes, n=1, cutoff=0.6)
    if achados:
        return achados[0]
    alvo = (errado or "").strip().lower()
    return next((o for o in opcoes if alvo and (alvo in o or o in alvo)), None)


def achar_folha(saidas: list[str], folha: Any) -> str | None:
    """A folha de quadros entre as saídas do job: pelo nome que o motor deu; senão, o jpg com "folha" no nome."""
    jpgs = [s for s in saidas if s.lower().endswith((".jpg", ".jpeg"))]
    if isinstance(folha, str) and folha:
        nome = PurePosixPath(folha).name
        achada = next((s for s in jpgs if PurePosixPath(s).name == nome), None)
        if achada:
            return achada
    return next((s for s in jpgs if "folha" in PurePosixPath(s).name.lower()), None)


def imagem_jpeg(dados: bytes) -> ImageContent | None:
    import base64
    if not dados or len(dados) > FOLHA_MAX_BYTES or not dados.startswith(b"\xff\xd8"):
        return None
    return ImageContent(type="image", data=base64.b64encode(dados).decode(), mime_type="image/jpeg")


Conteudo = list[TextContent | ImageContent]


def imagem_inline(dados: bytes) -> ImageContent | None:
    """JPEG ou PNG (pela assinatura, não pela extensão) para mostrar na conversa; grande demais = None (o link basta)."""
    import base64
    if not dados or len(dados) > FOLHA_MAX_BYTES:
        return None
    mime = "image/jpeg" if dados.startswith(b"\xff\xd8") else "image/png" if dados.startswith(b"\x89PNG\r\n\x1a\n") \
        else None
    return ImageContent(type="image", data=base64.b64encode(dados).decode(), mime_type=mime) if mime else None
