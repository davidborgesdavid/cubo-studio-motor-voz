"""Quadro de revisão (/painel/quadro): Fila → Produzindo → Produzido → Revisão interna → Com o cliente
(Aprovado e Reprovado só com o filtro). Um cartão por versão; o status vem de studio_api.quadro."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from ..conferencia import ROTULO_REPROVADA
from ..erros import ApiErro
from ..quadro import efetivo
from .base import NOME, liberado
from .revisao import Versao, versoes

COLUNAS = ("fila", "produzindo", "produzido", "revisao", "cliente")
FINAIS = ("aprovado", "reprovado")
POR_PAGINA = 20
# o QC reprovou o arquivo: não vai para o cliente nem é aprovado (reprovar e voltar para revisão continuam)
BLOQUEADOS_SE_REPROVADA = frozenset({"aprovado", "cliente"})
SEM_CONFERENCIA = "sem conferência"


def aviso_qc(v: Versao) -> str | None:
    """O selo da versão: REPROVADA, sem conferência, forçada pelo painel ou nada (QC aprovado ou com avisos)."""
    if v.qc == "REPROVADO":
        return ROTULO_REPROVADA + (" · forçada pelo painel" if v.forcado else "")
    if v.qc is None:
        return SEM_CONFERENCIA
    return "forçada pelo painel" if v.forcado else None


def exigir_aprovavel(v: Versao, para: str) -> None:
    """Servidor (painel e API do MCP): versão que o QC reprovou não vai para Aprovado nem para o cliente."""
    if v.qc == "REPROVADO" and para in BLOQUEADOS_SE_REPROVADA:
        raise ApiErro(409, "VERSAO_REPROVADA_QC",
                      f"{v.nome}: {ROTULO_REPROVADA} (o QC reprovou este arquivo); corrija e gere outra versão, "
                      "ou reprove no quadro")


def assinatura(v: Versao) -> dict[str, Any]:
    """mtime e tamanho do mp4: guardados em cada movimento para notar um arquivo refeito com o mesmo nome."""
    return {"mtime": round(v.mtime, 3), "tamanho": v.tamanho}


def registro_de(revisoes: dict[str, dict[str, Any]], v: Versao) -> dict[str, Any] | None:
    """Registro da versão como vale agora (arquivo refeito = Produzido)."""
    return efetivo(revisoes.get(chave_de(v)), assinatura(v))


def chave_de(v: Versao) -> str:
    """Chave estável da versão: cliente/projeto/tipo/arquivo. Nunca é usada como caminho."""
    return f"{v.cliente}/{v.projeto}/{v.tipo}/{v.nome}"


def seguro(clientes_dir: Path, v: Versao) -> bool:
    """O arquivo resolvido (symlinks seguidos) continua na pasta do cliente, numa pasta liberada."""
    try:
        pasta = (clientes_dir / v.cliente).resolve()
        alvo = (clientes_dir / v.cliente / Path(*PurePosixPath(v.rel).parts)).resolve()
        return alvo.is_relative_to(pasta) and liberado(alvo.relative_to(pasta).as_posix()) and alvo.is_file()
    except (OSError, ValueError):
        return False


def parte_segura(nome: object) -> bool:
    """Um nome de pasta ou arquivo como veio da listagem: qualquer texto, menos barra, byte nulo, '.' e '..'.
    (Projeto e arquivo não seguem o padrão NOME: "Reel final.mp4" é uma versão como outra qualquer; o que vale é
    estar na listagem de versoes() e passar por seguro().)"""
    return isinstance(nome, str) and 0 < len(nome) <= 200 and nome not in (".", "..") \
        and not any(c in nome for c in ("/", "\\", "\0"))


def _valida(cliente: str, projeto: str, arquivo: str) -> bool:
    return isinstance(cliente, str) and bool(NOME.fullmatch(cliente)) and parte_segura(projeto) \
        and parte_segura(arquivo) and arquivo.endswith(".mp4")


def achar_versao(clientes_dir: Path, desenhados: Any, chave: str, lista: list[Versao] | None = None) -> Versao | None:
    """Versão pela chave vinda do navegador: cada parte validada e só entre as versões listadas daquele cliente.
    `lista`: versões já lidas daquele cliente (evita varrer a pasta de novo)."""
    partes = chave.split("/") if isinstance(chave, str) else []
    if len(partes) != 4:
        return None
    cliente, projeto, tipo, arquivo = partes
    if tipo not in ("entrega", "previa") or not _valida(cliente, projeto, arquivo) \
            or (tipo == "previa" and not arquivo.startswith("previa-")):
        return None
    for v in (versoes(clientes_dir, desenhados, cliente=cliente) if lista is None else lista):
        if v.cliente == cliente and v.projeto == projeto and v.tipo == tipo and v.nome == arquivo:
            return v if seguro(clientes_dir, v) else None
    return None


def achar_por_nome(clientes_dir: Path, desenhados: Any, cliente: str, projeto: str, arquivo: str) -> Versao | None:
    """Versão pelo nome do arquivo (o que o MCP manda); entrega antes de prévia se as duas tiverem o mesmo nome."""
    if not _valida(cliente, projeto, arquivo):
        return None
    lista = versoes(clientes_dir, desenhados, cliente=cliente)  # uma varredura para os dois tipos
    for tipo in ("entrega", "previa"):
        v = achar_versao(clientes_dir, desenhados, f"{cliente}/{projeto}/{tipo}/{arquivo}", lista)
        if v:
            return v
    return None


@dataclass
class Grupo:
    """Um cartão: a versão; em Produzido, as versões antigas do mesmo projeto vêm recolhidas nele."""
    principal: Versao
    status: str
    antigas: list[Versao] = field(default_factory=list)


def montar_colunas(lista: list[Versao], revisoes: dict[str, dict[str, Any]], jobs: list[dict[str, Any]],
                   finais: bool, cliente: str = "") -> dict[str, list[Any]]:
    """{coluna: itens}: jobs (dict) em Fila/Produzindo; Grupo nas outras. `lista` já vem mais recente primeiro."""
    nomes = COLUNAS + (FINAIS if finais else ())
    colunas: dict[str, list[Any]] = {n: [] for n in nomes}
    for j in jobs:
        if (not cliente or j.get("cliente") == cliente) and j.get("coluna") in ("fila", "produzindo"):
            colunas[j["coluna"]].append(j)
    em_produzido: dict[tuple[str, str], Grupo] = {}
    for v in lista:
        if cliente and v.cliente != cliente:
            continue
        r = registro_de(revisoes, v)
        status = r["status"] if r else "produzido"
        if status not in colunas:
            continue
        if status == "produzido":
            g = em_produzido.get((v.cliente, v.projeto))
            if g:
                g.antigas.append(v)
                continue
            g = em_produzido[(v.cliente, v.projeto)] = Grupo(v, status)
            colunas[status].append(g)
        else:
            colunas[status].append(Grupo(v, status))
    return colunas


