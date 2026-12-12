from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from .erros import ApiErro


@dataclass(frozen=True)
class CapacidadeInfo:
    nome: str
    motor: str
    url: str
    pesada: bool
    vram_mb: int
    parametros: dict[str, Any]


class Registro:
    """Mapa capacidade → motores, montado a partir do /manifest de cada motor."""

    def __init__(self, http: httpx.Client, urls: list[str], padroes: dict[str, str]):
        self._http = http
        self._urls = [u.rstrip("/") for u in urls]
        self._padroes = dict(padroes)
        self._caps: dict[str, dict[str, CapacidadeInfo]] = {}
        self._motores: dict[str, str] = {}
        self.erros: dict[str, str] = {}

    def atualizar(self) -> None:
        caps: dict[str, dict[str, CapacidadeInfo]] = {}
        motores: dict[str, str] = {}
        erros: dict[str, str] = {}
        for url in self._urls:
            try:
                resposta = self._http.get(f"{url}/manifest", timeout=5.0)
                resposta.raise_for_status()
                manifest = resposta.json()
                nome = manifest["nome"]
                motores[nome] = url
                for c in manifest["capacidades"]:
                    caps.setdefault(c["nome"], {})[nome] = CapacidadeInfo(
                        nome=c["nome"],
                        motor=nome,
                        url=url,
                        pesada=bool(c["pesada"]),
                        vram_mb=int(c.get("vram_mb", 0)),
                        parametros=c.get("parametros", {"type": "object"}),
                    )
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as erro:
                erros[url] = str(erro) or type(erro).__name__
        self._caps, self._motores, self.erros = caps, motores, erros

    def resolver(self, capacidade: str, motor: str | None = None) -> CapacidadeInfo:
        if capacidade not in self._caps:
            self.atualizar()
        opcoes = self._caps.get(capacidade)
        if not opcoes:
            raise ApiErro(400, "ENTRADA_INVALIDA", f"capacidade desconhecida: {capacidade}",
                          {"disponiveis": sorted(self._caps)})
        nome = motor or self._padroes.get(capacidade)
        if nome is None:
            if len(opcoes) != 1:
                raise ApiErro(400, "ENTRADA_INVALIDA",
                              f"'{capacidade}' tem vários motores e nenhum padrão; informe o motor",
                              {"motores": sorted(opcoes)})
            nome = next(iter(opcoes))
        if nome not in opcoes:
            raise ApiErro(400, "ENTRADA_INVALIDA", f"o motor '{nome}' não oferece '{capacidade}'",
                          {"motores": sorted(opcoes)})
        return opcoes[nome]

    def info(self, capacidade: str, motor: str) -> CapacidadeInfo | None:
        return self._caps.get(capacidade, {}).get(motor)

    def url_do_motor(self, nome: str) -> str | None:
        return self._motores.get(nome)

    def urls(self) -> list[str]:
        return list(self._motores.values())

    def listar(self) -> dict[str, Any]:
        capacidades = {}
        for nome_cap, opcoes in sorted(self._caps.items()):
            padrao = self._padroes.get(nome_cap) or (next(iter(opcoes)) if len(opcoes) == 1 else None)
            capacidades[nome_cap] = {
                "padrao": padrao,
                "motores": {
                    n: {"pesada": i.pesada, "vram_mb": i.vram_mb, "parametros": i.parametros}
                    for n, i in sorted(opcoes.items())
                },
            }
        return {"capacidades": capacidades, "motores_com_erro": self.erros}
