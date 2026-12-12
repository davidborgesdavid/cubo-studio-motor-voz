"""Erros que orientam: argumento faltando ou de tipo errado vira ENTRADA_INVALIDA em pt-BR (sem o texto cru do
pydantic nem o link errors.pydantic.dev) e o prefixo em inglês do SDK sai da mensagem."""
from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from pydantic import ValidationError

TIPOS = {"string": "um texto", "int": "um número inteiro", "float": "um número", "bool": "true ou false",
         "dict": "um objeto JSON ({chave: valor})", "list": "uma lista", "model": "um objeto JSON"}
LIMITES = {"greater_than_equal": "no mínimo {ge}", "greater_than": "maior que {gt}",
           "less_than_equal": "no máximo {le}", "less_than": "menor que {lt}",
           "string_too_long": "com no máximo {max_length} caracteres", "string_too_short": "com pelo menos {min_length} caracteres"}


def _parte(erro: dict[str, Any]) -> str:
    campo = ".".join(str(p) for p in erro.get("loc", ()) if p != "__root__") or "argumentos"
    tipo = str(erro.get("type", ""))
    if tipo == "missing":
        return f"falta o argumento '{campo}'"
    if tipo in LIMITES:
        try:
            return f"'{campo}' precisa ser {LIMITES[tipo].format(**(erro.get('ctx') or {}))}"
        except (KeyError, IndexError):
            pass
    base = tipo.removesuffix("_type").removesuffix("_parsing").split("_")[0]
    if base in TIPOS:
        return f"'{campo}' precisa ser {TIPOS[base]}"
    if tipo == "extra_forbidden":
        return f"o argumento '{campo}' não existe"
    return f"'{campo}' tem um valor inválido"


def entrada_invalida(ferramenta: str, erro: ValidationError) -> str:
    partes = list(dict.fromkeys(_parte(e) for e in erro.errors()))
    return f"ENTRADA_INVALIDA: {'; '.join(partes)}. Veja os parâmetros de {ferramenta} e chame de novo."


class EstudioMCP(MCPServer):
    async def call_tool(self, name: str, arguments: dict[str, Any], context: Context | None = None) -> Any:
        try:
            return await super().call_tool(name, arguments, context)
        except UnexpectedToolError:
            raise
        except ToolError as e:
            if isinstance(e.__cause__, ValidationError):
                raise ToolError(entrada_invalida(name, e.__cause__)) from None
            texto = str(e)
            if texto == f"Unknown tool: {name}":
                raise ToolError(f"NAO_ENCONTRADO: a ferramenta {name!r} não existe") from None
            prefixo = f"Error executing tool {name}: "
            if texto.startswith(prefixo):
                raise ToolError(texto[len(prefixo):]) from None
            raise
