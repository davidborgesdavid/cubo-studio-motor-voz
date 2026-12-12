"""As marcas (clientes do estúdio) que cada token edita: catálogo do motor de vídeos (comando `clientes`, em cache) e
a checagem com sugestão ("Você quis dizer 'prospecta'?"). Marca de outro token = marca que não existe."""
from __future__ import annotations

import re
import time
from typing import Any

from .central import Central, ErroEstudio
from .comum import sugerir
from .config import Settings

NOME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")
CACHE_S = 600
FALHA_S = 60  # motor sem resposta: não tenta de novo a cada chamada (cada tentativa é um job)
LIMITE_S = 30


class Marcas:
    def __init__(self, central: Central, cfg: Settings):
        self.central = central
        self.cfg = cfg
        self._cache: tuple[float, list[dict[str, Any]]] | None = None
        self._falhou_em: float | None = None

    def lista(self, nome: str) -> list[str]:
        return self.cfg.clientes[nome].clientes

    def liberada(self, nome: str, cliente: str) -> bool:
        lista = self.lista(nome)
        return bool(NOME.fullmatch(cliente or "")) and ("*" in lista or cliente in lista)

    async def catalogo(self, nome: str) -> list[dict[str, Any]] | None:
        """Todas as marcas do motor (cache de 10 min); None se o motor não respondeu."""
        if self._cache and time.monotonic() - self._cache[0] < CACHE_S:
            return self._cache[1]
        if self._falhou_em is not None and time.monotonic() - self._falhou_em < FALHA_S:
            return self._cache[1] if self._cache else None
        try:
            status = await self.central.job_leve("videos-clientes", {}, nome,
                                                 min(LIMITE_S, self.cfg.espera_max_s))
            resultado = next((s for s in status.get("saidas", []) if s.endswith("resultado.json")), None)
            dados = await self.central.ler_json(resultado) if resultado else {}
        except ErroEstudio:
            self._falhou_em = time.monotonic()
            return self._cache[1] if self._cache else None
        self._falhou_em = None
        itens = [c for c in (dados.get("clientes") or []) if isinstance(c, dict) and isinstance(c.get("cliente"), str)]
        self._cache = (time.monotonic(), itens)
        return itens

    def invalidar(self) -> None:
        """Esquece o catálogo (ex.: depois do criar_cliente): a próxima leitura pede ao motor de novo."""
        self._cache = None
        self._falhou_em = None

    async def do_token(self, nome: str) -> tuple[list[dict[str, Any]], bool]:
        """(marcas liberadas com os dados do catálogo, catálogo disponível?)."""
        lista = self.lista(nome)
        cat = await self.catalogo(nome)
        if cat is None:
            return [{"cliente": c} for c in lista if c != "*"], False
        achadas = [c for c in cat if "*" in lista or c["cliente"] in lista]
        conhecidas = {c["cliente"] for c in achadas}
        return achadas + [{"cliente": c} for c in lista if c != "*" and c not in conhecidas], True

    async def nomes(self, nome: str) -> list[str]:
        return [c["cliente"] for c in (await self.do_token(nome))[0]]

    async def exigir(self, nome: str, cliente: str) -> None:
        """A marca precisa estar liberada para o token (e existir, quando o token vale para todas)."""
        lista = self.lista(nome)
        if NOME.fullmatch(cliente or "") and cliente in lista:
            return
        if NOME.fullmatch(cliente or "") and "*" in lista:
            cat = await self.catalogo(nome)
            if cat is None or any(c["cliente"] == cliente for c in cat):
                return  # sem catálogo, o motor responde se a marca não existir
        raise ErroEstudio(await self.nao_encontrado(nome, cliente), "NAO_ENCONTRADO")

    async def nao_encontrado(self, nome: str, cliente: Any) -> str:
        opcoes = await self.nomes(nome)
        texto = f"NAO_ENCONTRADO: cliente {str(cliente)!r} não encontrado."
        dica = sugerir(str(cliente), opcoes)
        if dica:
            texto += f" Você quis dizer {dica!r}?"
        if opcoes:
            texto += f" Seus clientes: {', '.join(opcoes)}."
        else:
            texto += " Chame meus_clientes para ver os seus."
        return texto

    async def projetos(self, nome: str, cliente: str) -> list[dict[str, Any]] | None:
        """Projetos da marca (comando projetos do motor); None se o motor não respondeu."""
        try:
            status = await self.central.job_leve("videos-projetos", {"cliente": cliente}, nome,
                                                 min(LIMITE_S, self.cfg.espera_max_s))
            resultado = next((s for s in status.get("saidas", []) if s.endswith("resultado.json")), None)
            dados = await self.central.ler_json(resultado) if resultado else {}
        except ErroEstudio:
            return None
        return sorted((p for p in dados.get("projetos") or [] if isinstance(p, dict) and p.get("projeto")),
                      key=lambda p: p.get("atualizado_em") or "", reverse=True)
