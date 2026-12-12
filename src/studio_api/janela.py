from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class JanelaProducao:
    """Horário em que jobs de GPU não podem rodar (pico da produção da Cubo).

    Janelas que cruzam a meia-noite (inicio >= fim) não são suportadas.
    """

    dias: tuple[int, ...]  # 0 = segunda ... 6 = domingo
    inicio: time
    fim: time
    fuso: ZoneInfo

    @classmethod
    def de_config(cls, dias: list[int], inicio: str, fim: str, fuso: str) -> JanelaProducao:
        t_inicio, t_fim = time.fromisoformat(inicio), time.fromisoformat(fim)
        if t_inicio >= t_fim:
            raise ValueError("janela inválida: inicio deve ser anterior a fim (janela que cruza a meia-noite não é suportada)")
        return cls(tuple(dias), t_inicio, t_fim, ZoneInfo(fuso))

    def liberacao(self, agora: datetime, duracao_s: int = 0) -> datetime | None:
        """Se um job iniciado `agora`, com essa duração, tocar a janela, devolve quando ela termina; senão None."""
        if agora.tzinfo is None:
            raise ValueError("`agora` precisa ter fuso horário")
        local = agora.astimezone(self.fuso)
        fim_job = local + timedelta(seconds=max(0, duracao_s))
        dia = local.date()
        while dia <= fim_job.date():
            if dia.weekday() in self.dias:
                ini = datetime.combine(dia, self.inicio, tzinfo=self.fuso)
                fim = datetime.combine(dia, self.fim, tzinfo=self.fuso)
                if local < fim and (fim_job > ini or local >= ini):
                    return fim
            dia += timedelta(days=1)
        return None
