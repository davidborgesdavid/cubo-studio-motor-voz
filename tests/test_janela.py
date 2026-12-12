from datetime import UTC, datetime

import pytest
from zoneinfo import ZoneInfo

from studio_api.janela import JanelaProducao

SP = ZoneInfo("America/Sao_Paulo")
JANELA = JanelaProducao.de_config([0, 1, 2, 3, 4], "11:15", "13:00", "America/Sao_Paulo")


def quinta(h, m=0):
    return datetime(2026, 11, 12, h, m, tzinfo=SP)


def test_dentro_da_janela_bloqueia_ate_o_fim():
    assert JANELA.liberacao(quinta(12)) == datetime(2026, 11, 12, 13, 0, tzinfo=SP)


def test_inicio_exato_bloqueia():
    assert JANELA.liberacao(quinta(11, 15)) is not None


def test_fim_exato_libera():
    assert JANELA.liberacao(quinta(13)) is None


def test_antes_da_janela_libera():
    assert JANELA.liberacao(quinta(10)) is None


def test_estimativa_que_invade_a_janela_bloqueia():
    assert JANELA.liberacao(quinta(11), duracao_s=1800) is not None


def test_estimativa_que_termina_antes_libera():
    assert JANELA.liberacao(quinta(11), duracao_s=600) is None


def test_fim_de_semana_libera():
    assert JANELA.liberacao(datetime(2026, 11, 14, 12, 0, tzinfo=SP)) is None


def test_aceita_horario_em_utc():
    assert JANELA.liberacao(datetime(2026, 11, 12, 15, 0, tzinfo=UTC)) is not None


def test_inicio_nao_anterior_ao_fim_e_recusado():
    with pytest.raises(ValueError):
        JanelaProducao.de_config([0], "13:00", "11:15", "America/Sao_Paulo")
    with pytest.raises(ValueError):
        JanelaProducao.de_config([0], "11:15", "11:15", "America/Sao_Paulo")


def test_horario_sem_fuso_e_recusado():
    with pytest.raises(ValueError):
        JANELA.liberacao(datetime(2026, 11, 12, 12, 0))


def test_duracao_negativa_vira_zero():
    assert JANELA.liberacao(quinta(10), duracao_s=-99999) is None
