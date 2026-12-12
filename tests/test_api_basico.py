from falsos import AUTH, transcricao, video


def test_saude_nao_exige_token(montar):
    cliente, _ = montar(video())
    resposta = cliente.get("/saude")
    assert resposta.status_code == 200
    assert resposta.json() == {"ok": True}


def test_sem_token_401(montar):
    cliente, _ = montar(video())
    resposta = cliente.get("/capacidades")
    assert resposta.status_code == 401
    assert resposta.json()["codigo"] == "NAO_AUTORIZADO"


def test_token_errado_401(montar):
    cliente, _ = montar(video())
    resposta = cliente.get("/capacidades", headers={"Authorization": "Bearer " + "x" * 40})
    assert resposta.status_code == 401


def test_capacidades(montar):
    cliente, _ = montar(transcricao(), video())
    corpo = cliente.get("/capacidades", headers=AUTH).json()
    assert set(corpo["capacidades"]) == {"transcrever", "renderizar-hyperframes", "cortar"}
    assert corpo["capacidades"]["transcrever"]["padrao"] == "motor-transcricao"
    assert corpo["motores_com_erro"] == {}
