"""Tarefa 7: espera legível (hora de SP, frase pronta, quando consultar) e estimativa do produzir."""
import json
from datetime import UTC, datetime, timedelta

from studio_mcp.comum import espera_legivel, hora_sp

AGORA = datetime(2026, 12, 9, 14, 0, tzinfo=UTC)  # 11:00 em São Paulo


def _json(r):
    return json.loads(r["content"][0]["text"])


def test_hora_sp():
    assert hora_sp("2026-12-09T16:05:00+00:00", AGORA) == "13:05"
    assert hora_sp("2026-12-10T12:00:00+00:00", AGORA) == "amanhã 09:00"
    assert hora_sp("2026-12-12T12:00:00+00:00", AGORA) == "12/12 09:00"
    assert hora_sp(None, AGORA) is None and hora_sp("lixo", AGORA) is None


def test_espera_na_fila_diz_quando_comeca_e_o_motivo():
    st = {"status": "na_fila", "estimativa_s": 1200, "previsao_inicio": "2026-12-09T16:05:00+00:00",
          "bloqueado_por": "janela"}
    e = espera_legivel(st, AGORA)
    assert e["comeca_por_volta_de"] == "13:05"
    assert "começa por volta de 13:05" in e["para_o_usuario"] and "horário da produção" in e["para_o_usuario"]
    assert e["consultar_de_novo_em_s"] == 600, "longe: limita a 10 min"


def test_consulta_nunca_abaixo_de_20_s():
    e = espera_legivel({"status": "na_fila", "previsao_inicio": (AGORA + timedelta(seconds=3)).isoformat()}, AGORA)
    assert e["consultar_de_novo_em_s"] == 20
    e = espera_legivel({"status": "rodando", "progresso": 0.99, "estimativa_s": 60}, AGORA)
    assert e["consultar_de_novo_em_s"] == 20 and "99%" in e["para_o_usuario"]
    e = espera_legivel({"status": "rodando", "progresso": 0.1, "estimativa_s": 1200}, AGORA)
    assert e["consultar_de_novo_em_s"] == 360, "proporcional ao que falta da estimativa"


def test_produzir_na_fila_volta_com_a_espera_legivel(montar, central):
    central.lento = True
    inicio = (datetime.now(UTC) + timedelta(minutes=30)).isoformat()
    central.status_extra = {"status": "na_fila", "previsao_inicio": inicio, "bloqueado_por": "motor_ocupado"}
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel.mov", "esperar_s": 0}))
    assert r["status"] == "na_fila" and r["comeca_por_volta_de"] and r["consultar_de_novo_em_s"] >= 20
    assert "motor está terminando outro pedido" in r["para_o_usuario"]
    r = json.loads(s.chamar("falar", {"texto": "Oi", "voz": "David", "esperar_s": 0})["content"][0]["text"])
    assert r["comeca_por_volta_de"] and "para_o_usuario" in r


def test_estimativa_por_receita():
    from studio_mcp.ferramentas.videos import estimativa_produzir
    assert estimativa_produzir(None, {}) == 1200
    assert estimativa_produzir("narrado", {}) == 900
    assert estimativa_produzir(None, {"gancho": "x"}, ajuste=True) == 600
