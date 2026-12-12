"""Quem está chamando (token → cliente), escopos e limite de jobs por hora."""
from __future__ import annotations

import hashlib
import hmac
import re
import time
from collections import defaultdict, deque
from collections.abc import Mapping
from typing import Any, Protocol

from mcp.server.mcpserver import Context

from .central import ErroEstudio
from .config import Cliente

NOME_CLIENTE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")


def identificar(clientes: Mapping[str, Cliente], autorizacao: str | None) -> tuple[str, Cliente] | None:
    if not autorizacao or not autorizacao.lower().startswith("bearer "):
        return None
    recebido = hashlib.sha256(autorizacao[7:].strip().encode()).hexdigest()
    for nome, cliente in clientes.items():
        if hmac.compare_digest(recebido, cliente.token_sha256):
            return nome, cliente
    return None


class TokensOAuth(Protocol):
    def identidade(self, token: str) -> str | None: ...


class Acesso:
    def __init__(self, clientes: Mapping[str, Cliente], jobs_por_hora: int, marcas: Any = None,
                 oauth: TokensOAuth | None = None):
        self.clientes = clientes
        self.jobs_por_hora = jobs_por_hora
        self.marcas = marcas  # Marcas (catálogo do motor, com sugestão de nome); None = só a lista do token
        self.oauth = oauth  # tokens do OAuth com senha (claude.ai); None = desligado
        self._jobs: dict[str, deque[float]] = defaultdict(deque)

    def quem(self, autorizacao: str | None) -> tuple[str, Cliente] | None:
        """Bearer estático (Hermes) ou access token OAuth (vira MCP_OAUTH_IDENTIDADE)."""
        achado = identificar(self.clientes, autorizacao)
        if achado is None and self.oauth is not None and autorizacao and autorizacao.lower().startswith("bearer "):
            nome = self.oauth.identidade(autorizacao[7:].strip())
            if nome is not None:
                return nome, self.clientes[nome]
        return achado

    def exigir(self, ctx: Context, escopo: str) -> str:
        """Confere o token da chamada e o escopo; devolve o nome do cliente."""
        cabecalhos = ctx.headers or {}
        achado = self.quem(cabecalhos.get("authorization"))
        if achado is None:
            raise ErroEstudio("NAO_AUTORIZADO: token ausente ou inválido")
        nome, cliente = achado
        if escopo not in cliente.escopos:
            raise ErroEstudio(f"PROIBIDO: o token de {nome} não tem o escopo '{escopo}'")
        return nome

    def exigir_algum(self, ctx: Context, escopos: tuple[str, ...]) -> str:
        """Como exigir, mas basta um dos escopos."""
        for escopo in escopos[:-1]:
            try:
                return self.exigir(ctx, escopo)
            except ErroEstudio as e:
                if not str(e).startswith("PROIBIDO"):
                    raise
        return self.exigir(ctx, escopos[-1])

    def exigir_cliente(self, nome: str, cliente: str) -> None:
        """A marca (clientes/<c>) precisa estar na lista do token (["*"] = todas). Marca de outro = inexistente;
        a mensagem nunca diz o nome do token."""
        lista = self.clientes[nome].clientes
        if not NOME_CLIENTE.fullmatch(cliente or "") or ("*" not in lista and cliente not in lista):
            raise ErroEstudio(f"NAO_ENCONTRADO: cliente {str(cliente)!r} não encontrado. Chame meus_clientes para ver "
                              "os seus.")

    async def exigir_marca(self, nome: str, cliente: str) -> None:
        """Como exigir_cliente, com o catálogo do motor: sugere o nome certo e lista as marcas do usuário."""
        if self.marcas is None:
            self.exigir_cliente(nome, cliente)
        else:
            await self.marcas.exigir(nome, cliente)

    def contar_job(self, nome: str, agora: float | None = None) -> None:
        """Limite simples contra abuso: o túnel é o mesmo da produção da Cubo."""
        agora = agora or time.monotonic()
        self.verificar_jobs(nome, 1, agora)
        self._jobs[nome].append(agora)

    def verificar_jobs(self, nome: str, quantos: int, agora: float | None = None) -> None:
        """Confere se cabem `quantos` jobs na hora, sem contar (LIMITE se não cabem)."""
        agora = agora or time.monotonic()
        fila = self._jobs[nome]
        while fila and agora - fila[0] > 3600:
            fila.popleft()
        if len(fila) + quantos > self.jobs_por_hora:
            raise ErroEstudio(f"LIMITE: {self.jobs_por_hora} jobs por hora para {nome}; tente mais tarde")

    def registrar_jobs(self, nome: str, quantos: int, agora: float | None = None) -> None:
        """Conta jobs que a central já aceitou (conferidos antes com verificar_jobs): nunca recusa."""
        agora = agora or time.monotonic()
        self._jobs[nome].extend([agora] * quantos)
