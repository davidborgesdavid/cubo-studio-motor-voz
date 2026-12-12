import threading

import pytest
from pydantic import ValidationError

from studio_api.arquivos import escrever_json, ler_json
from studio_api.config import Settings


def test_le_variaveis_de_ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("STUDIO_ROOT", str(tmp_path))
    monkeypatch.setenv("STUDIO_TOKEN", "x" * 40)
    monkeypatch.setenv("STUDIO_MOTORES", '["http://motor-video:8000"]')
    monkeypatch.setenv("STUDIO_PADROES", '{"transcrever": "motor-transcricao"}')
    s = Settings()
    assert s.root == tmp_path
    assert s.motores == ["http://motor-video:8000"]
    assert s.padroes == {"transcrever": "motor-transcricao"}
    assert s.janela_dias == [0, 1, 2, 3, 4]
    assert (s.janela_inicio, s.janela_fim) == ("11:15", "13:00")
    assert s.vram_margem_mb == 1024
    assert s.max_leves == 2


def test_token_curto_e_recusado(tmp_path):
    with pytest.raises(ValidationError):
        Settings(root=tmp_path, token="curto")


def test_json_ida_e_volta(tmp_path):
    caminho = tmp_path / "a.json"
    escrever_json(caminho, {"texto": "ação"})
    assert ler_json(caminho) == {"texto": "ação"}
    assert list(tmp_path.glob("*.tmp")) == []


def test_escritas_concorrentes_nao_corrompem(tmp_path):
    caminho = tmp_path / "status.json"
    escritos = [{"t": t, "i": i} for t in range(8) for i in range(50)]
    escrever_json(caminho, {"t": -1, "i": -1})
    erros = []

    def trabalhar(t):
        try:
            for i in range(50):
                escrever_json(caminho, {"t": t, "i": i})
        except Exception as e:  # noqa: BLE001
            erros.append(e)

    threads = [threading.Thread(target=trabalhar, args=(t,)) for t in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert erros == []
    assert ler_json(caminho) in escritos
    assert list(tmp_path.glob("*.tmp")) == []
