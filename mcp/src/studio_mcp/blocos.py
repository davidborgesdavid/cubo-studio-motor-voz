"""Blocos HTML aprovados (fase 2c, desenho de 11/12 §5–6): o MCP confere só a FORMA dos pedidos e repassa ao motor,
que confere o conteúdo (catálogo, esquema de cada bloco, fala da transcrição, zona, limite com os fixos).

A barreira real contra HTML livre é a lista BRANCA do motor (blocos.js: só chaves conhecidas, só blocos do catálogo,
parâmetros do esquema, texto escapado no build). A lista `CODIGO` daqui (html, css, js, script, codigo…) é defesa a
mais, para a IA ouvir cedo e com clareza que HTML livre é proibido. A forma (tipos, tamanhos, profundidade) é
conferida ANTES de varrer o pedido, e a varredura é iterativa e limitada.

Também monta a resposta da amostra (corpo + imagem), comum à ferramenta blocos e ao resultado_video.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Any

from mcp.types import TextContent

from .central import Central, ErroEstudio
from .comum import Conteudo, imagem_inline

MAX_BLOCOS = 12          # por vídeo (receita + vídeo), igual ao motor (blocos.js MAX_BLOCOS)
MAX_CHAVES = 16          # chaves de um pedido (o motor aceita 13)
MAX_CHAVE = 40           # caracteres do nome de uma chave, de um parâmetro ou de um id
MAX_TEXTO = 200          # caracteres de um valor de texto (o maior "max" de parâmetro no motor é 200)
MAX_PARAMETROS = 30
MAX_JSON_LISTA = 16_000  # caracteres de uma lista de blocos inteira (vídeo ou receita)
MAX_JSON_PARAMETROS = 4_000  # caracteres dos parametros de uma amostra
MAX_PROFUNDIDADE = 8     # a varredura de chaves de código para aqui (a forma já limita a 4)
MAX_NOS = 5_000
ACOES = ("adicionar", "mudar", "remover")
CODIGO = frozenset({"html", "css", "js", "javascript", "script", "codigo", "código", "style"})
SEM_HTML = ("HTML livre é proibido nos blocos: use só um bloco aprovado do catálogo (\"bloco\": nome) com "
            "\"parametros\" de texto; a chave {chave!r} em {onde} não é aceita")
CAMPOS_AMOSTRA = ("bloco", "zona", "parametros", "exemplo_usado", "esquema", "pendencias", "ligados")
DESLIGADOS = ("os blocos estão desligados no servidor (STUDIO_BLOCOS=0): dá para ver o catálogo, mas vídeo com bloco "
              "não sai até um humano religar — avise o usuário")
AVISO_PENDENCIAS = ("a amostra tem pendências (ex.: contraste) — conte ao usuário, proponha a correção "
                    "(ex.: \"cor\": \"escura\") e mostre a amostra de novo antes de usar")
AVISO_IMAGEM_GRANDE = ("a imagem não coube na conversa (mais de 600 KB): mostre ao usuário o link em imagem.url")


def _erro(msg: str) -> ErroEstudio:
    return ErroEstudio(f"ENTRADA_INVALIDA: {msg}")


def _codigo(chave: Any) -> bool:
    return isinstance(chave, str) and chave.strip().lower() in CODIGO


def sem_codigo(valor: Any, onde: str) -> None:
    """Recusa chave de código (html, css, js, script, codigo…) em qualquer nível — iterativa, com teto de
    profundidade e de nós (estrutura funda ou grande demais também é recusada)."""
    pilha: list[tuple[Any, str, int]] = [(valor, onde, 0)]
    nos = 0
    while pilha:
        v, aqui, nivel = pilha.pop()
        nos += 1
        if nivel > MAX_PROFUNDIDADE or nos > MAX_NOS:
            raise _erro(f"{onde}: estrutura funda ou grande demais")
        if isinstance(v, dict):
            for k, x in v.items():
                if _codigo(k):
                    raise _erro(SEM_HTML.format(chave=k, onde=aqui))
                pilha.append((x, f"{aqui}.{k}", nivel + 1))
        elif isinstance(v, list):
            pilha.extend((x, f"{aqui}[{i}]", nivel + 1) for i, x in enumerate(v))


def _escalar(v: Any, onde: str) -> None:
    if v is None or isinstance(v, (bool, int, float)):
        return
    if isinstance(v, str):
        if len(v) > MAX_TEXTO:
            raise _erro(f"{onde}: texto com {len(v)} caracteres (até {MAX_TEXTO})")
        return
    raise _erro(f"{onde}: precisa ser texto, número, true/false ou null")


def _chave(k: Any, onde: str) -> None:
    if _codigo(k):
        raise _erro(SEM_HTML.format(chave=k, onde=onde))
    if not isinstance(k, str) or not 0 < len(k) <= MAX_CHAVE:
        raise _erro(f"{onde}: chave {str(k)[:MAX_CHAVE]!r}… inválida (1 a {MAX_CHAVE} caracteres)")


def _parametros(v: Any, onde: str) -> None:
    if not isinstance(v, dict) or len(v) > MAX_PARAMETROS:
        raise _erro(f"{onde}: precisa ser um objeto {{nome: texto}} (até {MAX_PARAMETROS})")
    for n, x in v.items():
        _chave(n, onde)
        _escalar(x, f"{onde}.{n}")


def _pedido(p: Any, onde: str, parcial: bool = False) -> None:
    """Um pedido de bloco: objeto com chaves curtas, valores simples e "parametros" = {nome: texto}."""
    if not isinstance(p, dict) or (not p and not parcial):
        raise _erro(f'{onde}: cada bloco é um objeto {{"bloco": nome, "parametros": {{…}}, …}}')
    if len(p) > MAX_CHAVES:
        raise _erro(f"{onde}: chaves demais ({len(p)}; até {MAX_CHAVES})")
    for k, v in p.items():
        _chave(k, onde)
        if k == "parametros":
            if not (v is None and parcial):
                _parametros(v, f"{onde}.parametros")
        else:
            _escalar(v, f"{onde}.{k}")


def _tamanho(valor: Any, onde: str, maximo: int) -> None:
    """Depois da forma (profundidade já limitada): o JSON inteiro cabe no teto."""
    n = len(json.dumps(valor, ensure_ascii=False))
    if n > maximo:
        raise _erro(f"{onde}: grande demais ({n} caracteres; até {maximo})")


def _lista(lista: Any, onde: str) -> None:
    if not isinstance(lista, list) or not lista:
        raise _erro(f"{onde}: lista com 1 a {MAX_BLOCOS} blocos")
    if len(lista) > MAX_BLOCOS:
        raise _erro(f"{onde}: {len(lista)} blocos — o máximo é {MAX_BLOCOS} por vídeo")
    for i, p in enumerate(lista):
        _pedido(p, f"{onde}[{i}]")


def conferir_video(valor: Any) -> None:
    """mudancas/decisoes "blocos": null (limpa), lista completa (substitui) ou {adicionar, mudar, remover}."""
    if valor is None:
        return
    if isinstance(valor, list):
        if not valor:
            raise _erro('blocos: lista vazia — para tirar todos os blocos do vídeo mande "blocos": null')
        _lista(valor, "blocos")
    else:
        if not isinstance(valor, dict) or not valor or set(valor) - set(ACOES):
            fora = sorted(str(k)[:MAX_CHAVE] for k in set(valor) - set(ACOES)) if isinstance(valor, dict) else []
            if any(_codigo(k) for k in fora):
                raise _erro(SEM_HTML.format(chave=next(k for k in fora if _codigo(k)), onde="blocos"))
            raise _erro('blocos: use {"adicionar": [...], "mudar": {id: {...}}, "remover": [ids]}, a lista completa '
                        f"(substitui) ou null (tira todos){f' — não existe: {fora}' if fora else ''}")
        if "adicionar" in valor:
            _lista(valor["adicionar"], "blocos.adicionar")
        if "mudar" in valor:
            mudar = valor["mudar"]
            if not isinstance(mudar, dict) or not mudar or len(mudar) > MAX_BLOCOS:
                raise _erro("blocos.mudar: {id: {chave: valor}} (ids de blocos deste vídeo)")
            for i, m in mudar.items():
                _chave(i, "blocos.mudar")
                if not isinstance(m, dict) or not m:
                    raise _erro(f'blocos.mudar.{i}: objeto com o que muda (ex.: {{"dura": 4}})')
                _pedido(m, f"blocos.mudar.{i}", parcial=True)
        if "remover" in valor:
            rem = valor["remover"]
            if not isinstance(rem, list) or not rem or len(rem) > MAX_BLOCOS \
                    or not all(isinstance(x, str) and 0 < len(x) <= MAX_CHAVE for x in rem):
                raise _erro("blocos.remover: lista de ids (ex.: [\"preco-de-por-1\"])")
    _tamanho(valor, "blocos", MAX_JSON_LISTA)
    sem_codigo(valor, "blocos")


def conferir_fixos(valor: Any, onde: str, vazia: bool = False) -> None:
    """blocos fixos da receita (opcoes.blocos / trocar.blocos): lista de {bloco, quando, dura?, parametros?}.
    vazia=True aceita [] e null (trocar: este vídeo sem os fixos / volta aos da receita)."""
    if vazia and (valor is None or valor == []):
        return
    _lista(valor, onde)
    _tamanho(valor, onde, MAX_JSON_LISTA)
    sem_codigo(valor, onde)


def conferir_parametros(valor: Any) -> None:
    """parametros da amostra (blocos amostra): {nome: texto|número|cor}, sem HTML livre; o motor confere o esquema."""
    if valor is None:
        return
    _parametros(valor, "parametros")
    _tamanho(valor, "parametros", MAX_JSON_PARAMETROS)
    sem_codigo(valor, "parametros")


# ── resposta (ferramenta blocos e resultado_video) ─────────────────────────────────────────────────────────────────
async def com_imagem(central: Central, link: Callable[[str], str], corpo: dict[str, Any], status: dict[str, Any],
                     dados: dict[str, Any]) -> Conteudo:
    """Corpo + a imagem do bloco (catálogo: PNG de um bloco ou folha JPEG; amostra: JPEG), achada pelo nome que o
    motor deu (folha/imagem). Sempre com o link em `imagem`; grande demais para a conversa = só o link, com aviso."""
    nomes = {PurePosixPath(x).name for x in (dados.get("folha"), dados.get("imagem")) if isinstance(x, str) and x}
    achada = next((s for s in status.get("saidas", []) if PurePosixPath(s).name in nomes), None)
    img = None
    if achada:
        corpo["imagem"] = {"nome": PurePosixPath(achada).name, "url": link(achada)}
        try:
            img = imagem_inline(await central.ler_bytes(achada))
        except ErroEstudio:
            img = None
        if img is None:
            corpo["aviso"] = f"{corpo['aviso']}; {AVISO_IMAGEM_GRANDE}" if corpo.get("aviso") else AVISO_IMAGEM_GRANDE
    conteudo: Conteudo = [TextContent(type="text", text=json.dumps(corpo, ensure_ascii=False))]
    if img:
        conteudo.append(img)
    return conteudo


def avisar_desligados(corpo: dict[str, Any], dados: dict[str, Any]) -> None:
    if dados.get("ligados") is False:
        corpo["aviso"] = f"{corpo['aviso']}; {DESLIGADOS}" if corpo.get("aviso") else DESLIGADOS


async def resposta_amostra(central: Central, link: Callable[[str], str], status: dict[str, Any]) -> Conteudo:
    """Amostra concluída (na hora ou pelo resultado_video): os campos do motor, os avisos e a imagem."""
    res = next((s for s in status.get("saidas", []) if s.endswith("resultado.json")), None)
    if not res:
        raise ErroEstudio("SAIDA_INVALIDA: a amostra do bloco terminou sem resultado.json — peça de novo; se repetir, "
                          "chame um humano", "SAIDA_INVALIDA")
    dados = await central.ler_json(res)
    corpo: dict[str, Any] = {"job_id": status["id"], "comando": "blocos-amostra", "status": status["status"],
                             **{k: dados.get(k) for k in CAMPOS_AMOSTRA}}
    corpo["para_o_usuario"] = ("Assim fica o bloco com a sua marca"
                               + (" (com valores de exemplo; diga os seus)" if dados.get("exemplo_usado") else "")
                               + ". Posso usar no vídeo?")
    if dados.get("pendencias"):
        corpo["aviso"] = AVISO_PENDENCIAS
    avisar_desligados(corpo, dados)
    return await com_imagem(central, link, corpo, status, dados)
