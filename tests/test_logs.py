"""Os logs da central (studio_api.*) saem no stdout do container em INFO (o uvicorn só configura os dele)."""
import logging

from studio_api.logs import configurar_log


def test_configurar_log_liga_info_do_studio_api_uma_vez(capsys):
    lg = logging.getLogger("studio_api")
    antes = list(lg.handlers)
    try:
        configurar_log()
        configurar_log()
        novos = [h for h in lg.handlers if h not in antes]
        assert len(novos) == 1 and lg.level == logging.INFO
        logging.getLogger("studio_api.historico").info("histórico: teste do registro")
        assert "histórico: teste do registro" in capsys.readouterr().err
    finally:
        for h in [h for h in lg.handlers if h not in antes]:
            lg.removeHandler(h)
        lg.setLevel(logging.NOTSET)
        lg.propagate = True
