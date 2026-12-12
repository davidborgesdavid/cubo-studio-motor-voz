import httpx
import pytest
from fastapi.testclient import TestClient

from falsos import QUINTA_10H, TOKEN, RedeFalsa
from studio_api.app import criar_app
from studio_api.config import Settings


class Relogio:
    def __init__(self, agora):
        self.agora = agora

    def __call__(self):
        return self.agora


@pytest.fixture
def root(tmp_path):
    for nome in ("entrada", "trabalho", "saida"):
        (tmp_path / nome).mkdir()
    (tmp_path / "entrada" / "podcast.mp4").write_bytes(b"video")
    return tmp_path.resolve()


@pytest.fixture
def montar(root):
    """montar(*motores_falsos, agora=..., **settings) -> (TestClient, Relogio)"""

    def _montar(*motores, agora=QUINTA_10H, em_fundo=None, baixador=None, baixar_texto=None, http_async=None, relogio_cache=None,
                **extra):
        """relogio_cache: relógio monotônico do cache de trabalho/ (ex.: lambda: 0.0 congela: a varredura só se
        renova pelas escritas da central)."""
        settings = Settings(root=root, token=TOKEN, motores=[m.url for m in motores],
                            **{"fila": False, "fila_intervalo_s": 0, "jobs_cache_s": 0, **extra})
        http = httpx.Client(transport=httpx.MockTransport(RedeFalsa(list(motores))))
        relogio = Relogio(agora)
        app = criar_app(settings, http=http, relogio=relogio,
                        em_fundo=em_fundo or (lambda tarefa: tarefa()), baixador=baixador, baixar_texto=baixar_texto, http_async=http_async,
                        **({"relogio_cache": relogio_cache} if relogio_cache else {}))
        return TestClient(app), relogio

    return _montar
