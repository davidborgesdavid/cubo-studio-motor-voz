"""Criar voz em 1 a 4 vozes (estúdio, parte C): as regras ficam aqui; a central e o painel só chamam.

O texto (com tags) vai cru para o motor de voz, que é quem entende as tags. Aqui: limites do estúdio (4 vozes, 2.500
caracteres, velocidade 0,7–1,3), estilo -> instrução curta (o motor ignora nas vozes OmniVoice), uma semente para a
comparação inteira, a cota de TODAS as vozes conferida antes de criar qualquer job e um job `falar` por voz (a falha
de uma voz, qualquer que seja, vira erro só na linha dela).

A cota conta pela marca (historico.marca_de: no `falar`, pronuncia_cliente), nunca por quem pediu (o usuário do token
do MCP ou o painel). Sem marca, a fala não passa pela cota (como no POST /jobs)."""
from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from .erros import ApiErro
from .historico import NOME as NOME_MARCA
from .historico import RETENCAO, marca_de

log = logging.getLogger(__name__)

MAX_VOZES = 4
MAX_CARACTERES = 2500
VELOCIDADE_MIN, VELOCIDADE_MAX = 0.7, 1.3
# Instruções curtas no molde da receita aprovada (INSTRUCAO_PTBR do motor, 04/12). Natural = sem instrução (o motor
# aplica a receita). Locutor e Conversa ficam visíveis e desligados até alguém aprovar de ouvido no laboratório:
# para ligar, ponha o nome em ESTILOS_LIGADOS.
ESTILOS: dict[str, str | None] = {
    "natural": None,
    "locutor": "Brazilian Portuguese announcer, clear and confident, steady pace.",
    "conversa": "Brazilian Portuguese, relaxed and friendly, like talking to a friend.",
}
ESTILOS_LIGADOS: tuple[str, ...] = ("natural",)
AGUARDANDO_APROVACAO = "aguardando aprovação de ouvido"
_NOME = r"^[A-Za-z0-9_.-]+$"


class PedidoFalas(BaseModel):
    texto: str = Field(min_length=1, max_length=MAX_CARACTERES)
    vozes: list[str] = Field(min_length=1, max_length=MAX_VOZES)
    cliente: str = Field(max_length=64, pattern=_NOME)        # quem pede: o dono do job (não conta a cota)
    dono_vozes: str | None = Field(default=None, max_length=64, pattern=_NOME)  # `cliente` do motor (vozes dele)
    # a marca (dicionário e cota), com o NOME do histórico: senão marca_de não a acha e a fala escapa da cota
    pronuncia_cliente: str | None = Field(default=None, max_length=64, pattern=NOME_MARCA.pattern)
    velocidade: float | None = Field(default=None, ge=VELOCIDADE_MIN, le=VELOCIDADE_MAX)
    estilo: Literal["natural", "locutor", "conversa"] = "natural"
    semente: int | None = Field(default=None, ge=0, le=2**31 - 1)
    nova_semente: bool = False                               # "gerar de novo": sorteia uma
    formato: Literal["wav", "mp3"] = "wav"
    idioma: str = Field(default="pt", max_length=5)

    @field_validator("texto")
    @classmethod
    def _com_texto(cls, valor: str) -> str:
        if not valor.strip():
            raise ValueError("texto vazio")
        return valor

    @field_validator("estilo")
    @classmethod
    def _estilo_ligado(cls, valor: str) -> str:
        if valor not in ESTILOS_LIGADOS:
            raise ValueError(f"estilo {valor}: {AGUARDANDO_APROVACAO}")
        return valor

    @field_validator("vozes")
    @classmethod
    def _vozes(cls, valor: list[str]) -> list[str]:
        limpas = [v.strip() for v in valor]
        if any(not v or len(v) > 100 for v in limpas):
            raise ValueError("nome de voz vazio ou longo demais")
        if len({v.casefold() for v in limpas}) != len(limpas):
            raise ValueError("a mesma voz duas vezes")
        return limpas


def exigir_marca_existente(marca: str | None, clientes_dir: Path) -> None:
    """Token de voz (Hermes/MCP): pronuncia_cliente só de uma marca que existe (clientes/<marca>/cliente.json); senão
    400 ENTRADA_INVALIDA (a mesma regra do POST /jobs no falar). Sem marca, nada a conferir."""
    if marca is None:
        return
    if not (NOME_MARCA.fullmatch(marca) and (clientes_dir / marca / "cliente.json").is_file()):
        raise ApiErro(400, "ENTRADA_INVALIDA", f"pronuncia_cliente {marca!r} não é um cliente do estúdio")


def parametros_da_fala(pedido: PedidoFalas, voz: str, semente: int | None) -> dict[str, Any]:
    p: dict[str, Any] = {"voz": voz, "texto": pedido.texto, "idioma": pedido.idioma, "formato": pedido.formato}
    for chave, valor in (("cliente", pedido.dono_vozes), ("pronuncia_cliente", pedido.pronuncia_cliente),
                         ("velocidade", pedido.velocidade), ("instrucao", ESTILOS[pedido.estilo]),
                         ("semente", semente)):
        if valor is not None:
            p[chave] = valor
    return p


def expira_em(criado_em: str | None) -> str | None:
    """criado_em + o prazo do histórico (sem a carência da implantação: a central manda a dela quando tem)."""
    try:
        return (datetime.fromisoformat(str(criado_em)) + RETENCAO).isoformat()
    except ValueError:
        return None


def criar_falas(pedido: PedidoFalas, *, criar: Callable[[dict[str, Any], str], dict[str, Any]], cota: Any,
                sortear: Callable[[], int] = lambda: secrets.randbelow(2**31 - 1) + 1) -> dict[str, Any]:
    """criar(parametros, cliente) -> o status do job criado. A cota da marca (CotaEsgotada) sobe antes de qualquer
    job, contando todas as vozes."""
    marca = marca_de("falar", {"pronuncia_cliente": pedido.pronuncia_cliente})
    if marca:
        cota.verificar(marca, quantos=len(pedido.vozes))
    semente = sortear() if pedido.nova_semente else pedido.semente
    falas: list[dict[str, Any]] = []
    for voz in pedido.vozes:
        try:
            job = criar(parametros_da_fala(pedido, voz, semente), pedido.cliente)
            historico = job.get("historico") if isinstance(job.get("historico"), dict) else {}
            falas.append({"voz": voz, "job_id": job["id"], "status": job.get("status"),
                          "expira_em": historico.get("expira_em") or expira_em(job.get("criado_em"))})
        except ApiErro as erro:
            falas.append({"voz": voz, "erro": {"codigo": erro.codigo, "mensagem": erro.mensagem}})
        except Exception:  # nunca 500 com jobs pela metade: o erro fica na linha da voz
            log.exception("criar a fala da voz %r", voz)
            falas.append({"voz": voz, "erro": {"codigo": "ERRO_INTERNO", "mensagem": "falha ao criar a fala desta voz"}})
    return {"falas": falas, "semente": semente, "comparacao": secrets.token_hex(6),
            "cota": {"cliente": marca, **cota.situacao(marca)} if marca else None}
