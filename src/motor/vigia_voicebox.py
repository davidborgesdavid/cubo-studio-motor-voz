"""Vigia de VRAM do Voicebox.

O Voicebox v0.5.0 não descarrega modelo sozinho quando fica ocioso. Quando a UI (voz.cubosuite.com.br) é usada
direto, o executor do motor-voz nem fica sabendo, e o modelo ficaria na GPU compartilhada com a produção.
Este vigia consulta o Voicebox de tempos em tempos e, se há modelo carregado e nenhuma geração/download ativo
há `ocioso_s` segundos, pede para descarregar tudo.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping

from .voicebox import ClienteVoiceboxBase
from .voz import descarregar_modelos

log = logging.getLogger(__name__)

PADRAO_S = 600.0


def descarregar_apos_s(ambiente: Mapping[str, str]) -> float:
    """Segundos parado até descarregar. VOZ_DESCARREGAR_APOS_S (o mesmo do desenhista); VOICEBOX_OCIOSO_S é o
    nome antigo. 0 desliga."""
    valor = ambiente.get("VOZ_DESCARREGAR_APOS_S") or ambiente.get("VOICEBOX_OCIOSO_S")
    return float(valor) if valor else PADRAO_S


class VigiaVoicebox:
    def __init__(self, cliente: ClienteVoiceboxBase, ocioso_s: float,
                 relogio: Callable[[], float] = time.monotonic):
        self.cliente = cliente
        self.ocioso_s = ocioso_s
        self._relogio = relogio
        self._ocioso_desde: float | None = None

    def passo(self) -> list[str]:
        """Uma verificação. Devolve os modelos descarregados nesta passada (normalmente nenhum)."""
        agora = self._relogio()
        try:
            tarefas = self.cliente.tarefas_ativas()
            carregados = [m["model_name"] for m in self.cliente.modelos() if m.get("loaded")]
        except Exception:  # noqa: BLE001 - Voicebox fora do ar não derruba o vigia
            log.warning("vigia: Voicebox não respondeu")
            self._ocioso_desde = None
            return []
        ativo = bool(tarefas.get("generations")) or bool(tarefas.get("downloads"))
        if ativo or not carregados:
            self._ocioso_desde = None
            return []
        if self._ocioso_desde is None:
            self._ocioso_desde = agora
            return []
        if agora - self._ocioso_desde < self.ocioso_s:
            return []
        self._ocioso_desde = None
        feitos = descarregar_modelos(self.cliente)
        if feitos:
            log.info("vigia: Voicebox ocioso; descarregados %s", ", ".join(feitos))
        return feitos

    def iniciar(self, intervalo_s: float = 60.0) -> threading.Event:
        parar = threading.Event()

        def laco() -> None:
            while not parar.wait(intervalo_s):
                self.passo()

        threading.Thread(target=laco, daemon=True, name="vigia-voicebox").start()
        return parar
