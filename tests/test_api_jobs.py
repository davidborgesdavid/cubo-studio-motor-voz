# tests/test_api_jobs.py
import json

from falsos import AUTH, transcricao, video

PEDIDO = {"capacidade": "transcrever", "entradas": ["entrada/podcast.mp4"], "parametros": {"idioma": "pt"}}


def test_cria_job_pasta_e_despacha(montar, root):
    motor = transcricao()
    cliente, _ = montar(motor)
    resposta = cliente.post("/jobs", headers=AUTH, json=PEDIDO)
    assert resposta.status_code == 202, resposta.text
    status = resposta.json()
    assert status["status"] == "aceito"
    assert status["motor"] == "motor-transcricao"
    pasta = root / "trabalho" / status["id"]
    job = json.loads((pasta / "job.json").read_text(encoding="utf-8"))
    assert job["entradas"] == ["entrada/podcast.mp4"]
    assert job["parametros"] == {"idioma": "pt"}
    assert (pasta / "saida").is_dir()
    assert motor.jobs_recebidos == [status["id"]]


def test_get_job_devolve_status(montar):
    cliente, _ = montar(transcricao())
    job_id = cliente.post("/jobs", headers=AUTH, json=PEDIDO).json()["id"]
    resposta = cliente.get(f"/jobs/{job_id}", headers=AUTH)
    assert resposta.status_code == 200
    assert resposta.json()["id"] == job_id
    assert resposta.json()["status"] == "aceito"


def test_get_job_inexistente_404(montar):
    cliente, _ = montar(transcricao())
    assert cliente.get("/jobs/j_20261112_100000_abcd", headers=AUTH).status_code == 404
    assert cliente.get("/jobs/qualquer", headers=AUTH).json()["codigo"] == "NAO_ENCONTRADO"


def test_entrada_inexistente_400(montar):
    cliente, _ = montar(transcricao())
    resposta = cliente.post("/jobs", headers=AUTH, json={**PEDIDO, "entradas": ["entrada/nao-existe.mp4"]})
    assert resposta.status_code == 400
    assert resposta.json()["codigo"] == "ENTRADA_INVALIDA"


def test_entrada_fora_da_raiz_400(montar):
    cliente, _ = montar(transcricao())
    resposta = cliente.post("/jobs", headers=AUTH, json={**PEDIDO, "entradas": ["../segredo.txt"]})
    assert resposta.status_code == 400


def test_capacidade_desconhecida_400(montar):
    cliente, _ = montar(transcricao())
    resposta = cliente.post("/jobs", headers=AUTH, json={"capacidade": "voar"})
    assert resposta.status_code == 400
    assert resposta.json()["detalhes"]["disponiveis"] == ["transcrever"]


def test_pedido_malformado_400(montar):
    cliente, _ = montar(transcricao())
    resposta = cliente.post("/jobs", headers=AUTH, json={"entradas": "isso não é lista"})
    assert resposta.status_code == 400
    assert resposta.json()["codigo"] == "ENTRADA_INVALIDA"


def test_motor_recusa_job_502_e_trava_nao_fica_presa(montar, root):
    motor = transcricao()
    motor.falha_jobs = True
    cliente, _ = montar(motor, video())
    resposta = cliente.post("/jobs", headers=AUTH, json=PEDIDO)
    assert resposta.status_code == 502
    job_id = resposta.json()["detalhes"]["job"]
    assert cliente.get(f"/jobs/{job_id}", headers=AUTH).json()["status"] == "erro"
    resposta = cliente.post("/jobs", headers=AUTH, json={"capacidade": "renderizar-hyperframes"})
    assert resposta.status_code == 202
