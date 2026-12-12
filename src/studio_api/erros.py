from __future__ import annotations

from typing import Any


class ApiErro(Exception):
    """Erro com resposta HTTP padronizada: {codigo, mensagem, detalhes}."""

    def __init__(self, status: int, codigo: str, mensagem: str, detalhes: dict[str, Any] | None = None):
        super().__init__(mensagem)
        self.status = status
        self.codigo = codigo
        self.mensagem = mensagem
        self.detalhes = detalhes or {}
