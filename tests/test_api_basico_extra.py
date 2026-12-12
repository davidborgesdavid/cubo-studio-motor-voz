# tests/test_api_basico_extra.py
import pytest
from pydantic import ValidationError

from falsos import video
from studio_api.config import Settings


def test_docs_desligados(montar):
    cliente, _ = montar(video())
    assert cliente.get("/docs").status_code == 404
    assert cliente.get("/openapi.json").status_code == 404
    assert cliente.get("/redoc").status_code == 404


def test_token_curto_recusado(tmp_path):
    with pytest.raises(ValidationError):
        Settings(root=tmp_path, token="curto")


def test_token_nao_aparece_no_repr(tmp_path):
    assert "t" * 40 not in repr(Settings(root=tmp_path, token="t" * 40))
