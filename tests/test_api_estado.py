# tests/test_api_estado.py
from falsos import AUTH, QUINTA_12H, transcricao, video


def test_estado_livre(montar):
    cliente, _ = montar(transcricao())
    corpo = cliente.get("/estado", headers=AUTH).json()
    assert corpo["trava"] == {"ocupada": False, "job": None, "por_motor": {}}
    assert corpo["leves_ativos"] == 0
    assert corpo["janela"] == {"bloqueada_agora": False, "libera_em": None}
    assert corpo["gpu"]["vram_livre_mb"] == 10000


def test_estado_ocupado_e_na_janela(montar):
    cliente, _ = montar(video(), agora=QUINTA_12H)
    job_id = cliente.post("/jobs", headers=AUTH, json={"capacidade": "renderizar-hyperframes"}).json()["id"]
    corpo = cliente.get("/estado", headers=AUTH).json()
    assert corpo["trava"] == {"ocupada": True, "job": job_id, "por_motor": {"motor-video": job_id}}
    assert corpo["janela"]["bloqueada_agora"] is True
    assert corpo["gpu"] is None
