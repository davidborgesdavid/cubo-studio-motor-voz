"""Jobs leves do motor de voz para as telas do estúdio (listar-vozes, pronuncia): cria o job, espera pouco e lê o
JSON da saída. O catálogo da tela Criar voz fica 10 min em cache por dono das vozes; motor fora devolve a última
lista guardada com aviso (ou nada, e a tela desliga o gerar)."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..erros import ApiErro
from .base import _json


class MotorDeVozFora(Exception):
    """O motor não respondeu (fora do ar, ocupado demais ou erro)."""


class LeveDoMotor:
    def __init__(self, raiz: Path, criar: Callable[[str, dict[str, Any]], dict[str, Any]],
                 ler: Callable[[str], dict[str, Any]], *, dormir: Callable[[float], None] = time.sleep,
                 relogio: Callable[[], float] = time.monotonic, espera_s: float = 8.0):
        self.raiz, self.criar, self.ler = raiz, criar, ler
        self.dormir, self.relogio, self.espera_s = dormir, relogio, espera_s

    def rodar(self, capacidade: str, parametros: dict[str, Any], arquivo: str) -> dict[str, Any]:
        try:
            job = self.criar(capacidade, parametros)
        except ApiErro as erro:
            raise MotorDeVozFora(erro.mensagem) from None
        fim = self.relogio() + self.espera_s
        while True:
            try:
                status = self.ler(job["id"])
            except ApiErro as erro:
                raise MotorDeVozFora(erro.mensagem) from None
            estado = status.get("status")
            if estado == "concluido":
                dados = _json(self.raiz / "trabalho" / job["id"] / "saida" / arquivo)
                if not dados:
                    raise MotorDeVozFora(f"o motor de voz terminou sem {arquivo}")
                return dados
            if estado in ("erro", "cancelado"):
                erro = status.get("erro") if isinstance(status.get("erro"), dict) else {}
                raise MotorDeVozFora(str(erro.get("mensagem") or erro.get("codigo") or "o motor de voz falhou"))
            if self.relogio() >= fim:
                raise MotorDeVozFora("o motor de voz não respondeu a tempo")
            self.dormir(0.25)


class CatalogoMotor:
    VALIDADE_S = 600

    def __init__(self, leve: Any, relogio: Callable[[], float] = time.monotonic):
        self.leve, self.relogio = leve, relogio
        self._guardado: dict[str, tuple[float, dict[str, Any]]] = {}
        self._trava = threading.Lock()

    def ler(self, dono: str | None) -> tuple[dict[str, Any] | None, str | None]:
        """(vozes.json do motor, aviso). dono: o cliente ativo (as vozes dele + compartilhadas); None = Todos."""
        chave = dono or ""
        with self._trava:
            guardado = self._guardado.get(chave)
        if guardado and self.relogio() - guardado[0] < self.VALIDADE_S:
            return guardado[1], None
        try:
            dados = self.leve.rodar("listar-vozes", {"cliente": dono} if dono else {}, "vozes.json")
        except MotorDeVozFora as fora:
            if guardado:
                return guardado[1], f"o motor de voz não respondeu ({fora}); esta é a última lista guardada"
            return None, f"motor de voz fora do ar: {fora}"
        with self._trava:
            self._guardado[chave] = (self.relogio(), dados)
        return dados, None
