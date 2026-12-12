# tests/test_api_trava.py
from datetime import timedelta

import pytest

from falsos import AUTH, definir_status, gpu, transcricao, video

TRANSCREVER = {"capacidade": "transcrever", "entradas": ["entrada/podcast.mp4"]}
RENDER = {"capacidade": "renderizar-hyperframes"}
CORTAR = {"capacidade": "cortar"}


@pytest.fixture(params=["sem_cache", "cache_1.5s"])
def montar(request, montar):
    """Cada teste roda também com o cache da varredura de trabalho/ ligado (1,5 s) e o relógio dele congelado: a
    varredura só se renova pelas escritas da central; o que o "motor" grava no disco tem de valer sem esperar."""
    if request.param == "sem_cache":
        return montar

    def com_cache(*motores, **extra):
        return montar(*motores, **{"jobs_cache_s": 1.5, "relogio_cache": lambda: 0.0, **extra})

    return com_cache


def post(cliente, corpo):
    return cliente.post("/jobs", headers=AUTH, json=corpo)


def test_segundo_job_pesado_recebe_409(montar):
    cliente, _ = montar(transcricao(), video())
    primeiro = post(cliente, TRANSCREVER).json()["id"]
    resposta = post(cliente, TRANSCREVER)
    assert resposta.status_code == 409
    corpo = resposta.json()
    assert corpo["codigo"] == "OCUPADO"
    assert corpo["detalhes"]["job_atual"] == primeiro


def test_trava_libera_quando_job_termina(montar, root):
    cliente, _ = montar(transcricao(), video())
    primeiro = post(cliente, TRANSCREVER).json()["id"]
    definir_status(root, primeiro, "concluido")
    assert post(cliente, TRANSCREVER).status_code == 202


def test_job_leve_nao_usa_a_trava_pesada(montar):
    cliente, _ = montar(transcricao(), video())
    assert post(cliente, TRANSCREVER).status_code == 202
    assert post(cliente, CORTAR).status_code == 202


def test_limite_de_leves(montar, root):
    cliente, _ = montar(video())
    a = post(cliente, CORTAR).json()["id"]
    assert post(cliente, CORTAR).status_code == 202
    resposta = post(cliente, CORTAR)
    assert resposta.status_code == 409
    assert resposta.json()["detalhes"]["max_leves"] == 2
    definir_status(root, a, "concluido")
    assert post(cliente, CORTAR).status_code == 202


def test_motor_morto_vira_erro_e_libera_a_trava(montar):
    motor = transcricao()
    cliente, relogio = montar(motor, video())
    job_id = post(cliente, TRANSCREVER).json()["id"]
    motor.vivo = False
    status = cliente.get(f"/jobs/{job_id}", headers=AUTH).json()
    assert status["status"] != "erro"
    assert post(cliente, TRANSCREVER).status_code == 409
    relogio.agora += timedelta(seconds=61)
    status = cliente.get(f"/jobs/{job_id}", headers=AUTH).json()
    assert status["status"] == "erro"
    assert status["erro"]["codigo"] == "MOTOR_INDISPONIVEL"
    motor.vivo = True  # volta: a vaga do motor já foi liberada pelo erro
    assert post(cliente, TRANSCREVER).status_code == 202


def test_um_blip_de_health_nao_libera_a_trava(montar):
    motor = transcricao()
    cliente, relogio = montar(motor, video())
    job_id = post(cliente, TRANSCREVER).json()["id"]
    motor.vivo = False
    assert cliente.get(f"/jobs/{job_id}", headers=AUTH).json()["status"] != "erro"
    relogio.agora += timedelta(seconds=40)
    motor.vivo = True
    assert cliente.get(f"/jobs/{job_id}", headers=AUTH).json()["status"] != "erro"
    relogio.agora += timedelta(seconds=40)
    motor.vivo = False
    assert cliente.get(f"/jobs/{job_id}", headers=AUTH).json()["status"] != "erro"
    assert post(cliente, TRANSCREVER).status_code == 409


def test_job_perdido_pelo_motor_libera_a_trava(montar):
    motor = transcricao()
    cliente, _ = montar(motor, video())
    job_id = post(cliente, TRANSCREVER).json()["id"]
    motor.jobs_ativos.clear()
    status = cliente.get(f"/jobs/{job_id}", headers=AUTH).json()
    assert status["status"] == "erro"
    assert status["erro"]["codigo"] == "MOTOR_PERDEU_JOB"
    assert post(cliente, TRANSCREVER).status_code == 202


def test_recuperacao_com_motor_fora_do_ar_assume_pesado(montar):
    motor, motor_video = transcricao(), video()
    cliente_antigo, _ = montar(motor, motor_video)
    assert post(cliente_antigo, TRANSCREVER).status_code == 202
    motor.vivo = False
    cliente_novo, _ = montar(motor, motor_video)
    motor.vivo = True
    assert post(cliente_novo, TRANSCREVER).status_code == 409


def test_409_traz_previsao_de_fim(montar):
    cliente, _ = montar(video())
    post(cliente, {**RENDER, "estimativa_s": 600})
    corpo = post(cliente, RENDER).json()
    assert corpo["detalhes"]["previsao_fim"] == "2026-11-12T10:10:00-03:00"


def test_409_sem_estimativa_previsao_nula(montar):
    cliente, _ = montar(video())
    post(cliente, RENDER)
    assert post(cliente, RENDER).json()["detalhes"]["previsao_fim"] is None


def test_estimativa_gravada_em_job_e_status(montar, root):
    import json
    cliente, _ = montar(video())
    status = post(cliente, {**RENDER, "estimativa_s": 90}).json()
    assert status["estimativa_s"] == 90
    job = json.loads((root / "trabalho" / status["id"] / "job.json").read_text(encoding="utf-8"))
    assert job["estimativa_s"] == 90


def test_estimativa_invalida_400(montar):
    cliente, _ = montar(video())
    assert post(cliente, {**RENDER, "estimativa_s": -1}).status_code == 400
    assert post(cliente, {**RENDER, "estimativa_s": 8 * 24 * 3600}).status_code == 400


def test_trava_sobrevive_ao_reinicio_da_central(montar):
    motor, motor_video = transcricao(), video()
    cliente_antigo, _ = montar(motor, motor_video)
    assert post(cliente_antigo, TRANSCREVER).status_code == 202
    cliente_novo, _ = montar(motor, motor_video)
    assert post(cliente_novo, TRANSCREVER).status_code == 409


def _reiniciar_com_lixo(montar, root, escrever):
    motor, motor_video = transcricao(), video()
    escrever(root / "trabalho")
    cliente, _ = montar(motor, motor_video)
    return cliente


def test_status_json_fora_de_pasta_de_job_e_ignorado(montar, root):
    import json
    pasta = root / "trabalho" / "minha"
    pasta.mkdir()
    (pasta / "status.json").write_text(json.dumps({
        "id": "x", "capacidade": "transcrever", "motor": "motor-transcricao", "status": "rodando"}), encoding="utf-8")
    cliente, _ = montar(transcricao(), video())
    assert cliente.get("/estado", headers=AUTH).status_code == 200
    assert post(cliente, TRANSCREVER).status_code == 202


def test_status_json_vazio_ou_corrompido_nao_derruba_a_central(montar, root):
    for nome, conteudo in (("j_20261112_090000_aaaa", "{}"), ("j_20261112_090000_bbbb", "isto nao e json"),
                           ("j_20261112_090000_cccc", "[1, 2]")):
        pasta = root / "trabalho" / nome
        pasta.mkdir()
        (pasta / "status.json").write_text(conteudo, encoding="utf-8")
    cliente, _ = montar(transcricao(), video())
    assert cliente.get("/estado", headers=AUTH).status_code == 200
    assert post(cliente, TRANSCREVER).status_code == 202


def test_timeout_no_despacho_com_job_ativo_no_motor_conta_como_aceito(montar):
    motor = transcricao()
    motor.timeout_apos_registrar = True
    cliente, _ = montar(motor, video())
    resposta = post(cliente, TRANSCREVER)
    assert resposta.status_code == 202
    assert resposta.json()["status"] == "aceito"
    assert post(cliente, TRANSCREVER).status_code == 409


def test_timeout_no_despacho_sem_job_no_motor_vira_erro(montar):
    motor = transcricao()
    motor.timeout_sem_registrar = True
    cliente, _ = montar(motor, video())
    resposta = post(cliente, TRANSCREVER)
    assert resposta.status_code == 502
    assert cliente.get(f"/jobs/{resposta.json()['detalhes']['job']}", headers=AUTH).json()["status"] == "erro"
    motor.timeout_sem_registrar = False
    assert post(cliente, TRANSCREVER).status_code == 202


def test_health_malformado_conta_como_falha_na_vivacidade(montar):
    motor = transcricao()
    cliente, relogio = montar(motor, video())
    job_id = post(cliente, TRANSCREVER).json()["id"]
    motor.health_bruto = ["isto", "nao", "e", "dict"]
    assert cliente.get(f"/jobs/{job_id}", headers=AUTH).json()["status"] != "erro"
    relogio.agora += timedelta(seconds=61)
    status = cliente.get(f"/jobs/{job_id}", headers=AUTH).json()
    assert status["erro"]["codigo"] == "MOTOR_INDISPONIVEL"


def test_pasta_de_job_apagada_libera_a_trava(montar, root):
    """Limpeza de trabalho/ (pelo OpenList) apaga a pasta do último job: a central não pode travar por isso."""
    import shutil
    cliente, _ = montar(transcricao(), video())
    pesado = post(cliente, TRANSCREVER).json()["id"]
    leve = post(cliente, CORTAR).json()["id"]
    shutil.rmtree(root / "trabalho" / pesado)
    shutil.rmtree(root / "trabalho" / leve)
    assert cliente.get("/estado", headers=AUTH).status_code == 200
    assert post(cliente, TRANSCREVER).status_code == 202


def test_pesados_de_motores_diferentes_rodam_juntos(montar):
    motor, motor_video = transcricao(), video()
    cliente, _ = montar(motor, motor_video)
    assert post(cliente, TRANSCREVER).status_code == 202
    assert post(cliente, RENDER).status_code == 202
    assert len(motor.jobs_recebidos) == 1 and len(motor_video.jobs_recebidos) == 1


def test_dois_jobs_de_gpu_grande_em_motores_diferentes_recebem_409(montar, root):
    motor, voz = transcricao(), gpu("motor-voz", "falar", 5000)
    cliente, _ = montar(motor, voz)
    primeiro = post(cliente, TRANSCREVER).json()["id"]
    resposta = post(cliente, {"capacidade": "falar"})
    assert resposta.status_code == 409 and resposta.json()["codigo"] == "OCUPADO"
    assert primeiro not in str(resposta.json())  # o job do outro motor pode ser de outro cliente
    assert voz.jobs_recebidos == []
    definir_status(root, primeiro, "concluido")
    assert post(cliente, {"capacidade": "falar"}).status_code == 202


def test_job_de_gpu_pequena_nao_espera_o_grande(montar):
    cliente, _ = montar(transcricao(), gpu("motor-videos", "videos-produzir-falso", 512))
    assert post(cliente, TRANSCREVER).status_code == 202
    assert post(cliente, {"capacidade": "videos-produzir-falso"}).status_code == 202


def test_motor_ocupado_com_job_leve_responde_409_e_nao_deixa_job(montar, root):
    motor = video()
    motor.aceita_jobs = False  # 409 OCUPADO do motor (vaga dele tomada por um job que a central não vê)
    cliente, _ = montar(motor)
    r = post(cliente, CORTAR)
    assert r.status_code == 409 and r.json()["codigo"] == "OCUPADO"
    assert r.json()["detalhes"]["tentar_em_s"] == 15
    assert "tente de novo" in r.json()["mensagem"]
    assert list((root / "trabalho").glob("j_*")) == []  # sem job de erro poluindo a lista
    assert cliente.app.state.controle._leves == set()
    motor.aceita_jobs = True
    assert post(cliente, CORTAR).status_code == 202


def test_reinicio_devolve_para_a_fila_job_aceito_que_o_motor_nao_tem(montar):
    # o motor reiniciou junto (ou perdeu o job antes de começar): o job ainda não rodou, então volta para a fila
    motor = transcricao()
    antigo, _ = montar(motor, video(), fila=True, fila_rodada_min_s=0)
    job = post(antigo, TRANSCREVER).json()["id"]
    motor.jobs_ativos.clear()
    novo, _ = montar(motor, video(), fila=True, fila_rodada_min_s=0)
    assert novo.app.state.controle.jobs.ler(job)["status"] == "na_fila"
    assert novo.app.state.controle._pesados == {}
    assert novo.get(f"/jobs/{job}", headers=AUTH).json()["status"] == "aceito"
    assert motor.jobs_recebidos == [job, job]


def test_reinicio_com_job_rodando_que_o_motor_perdeu_continua_erro(montar, root):
    motor = transcricao()
    antigo, _ = montar(motor, video(), fila=True, fila_rodada_min_s=0)
    job = post(antigo, TRANSCREVER).json()["id"]
    definir_status(root, job, "rodando")  # já tinha começado: rodar de novo não é seguro
    motor.jobs_ativos.clear()
    novo, _ = montar(motor, video(), fila=True, fila_rodada_min_s=0)
    assert novo.get(f"/jobs/{job}", headers=AUTH).json()["erro"]["codigo"] == "MOTOR_PERDEU_JOB"


def test_reinicio_com_motor_fora_do_ar_nao_poe_job_leve_na_vaga_pesada(montar):
    motor_video = video()
    antigo, _ = montar(motor_video)
    assert post(antigo, CORTAR).status_code == 202
    motor_video.vivo = False
    novo, _ = montar(motor_video)
    controle = novo.app.state.controle
    assert controle._pesados == {} and len(controle._leves) == 1
    motor_video.vivo = True
    assert post(novo, RENDER).status_code == 202


def test_job_alem_do_teto_vira_tempo_esgotado_cancela_no_motor_e_libera_a_vaga(montar):
    motor = transcricao()
    cliente, relogio = montar(motor, video(), teto_min_s=3600)
    job = post(cliente, {**TRANSCREVER, "estimativa_s": 1800}).json()["id"]  # teto = max(3 × 1800, 3600) = 5400 s
    relogio.agora += timedelta(seconds=5000)
    assert cliente.get(f"/jobs/{job}", headers=AUTH).json()["status"] == "aceito"
    relogio.agora += timedelta(seconds=500)
    status = cliente.get(f"/jobs/{job}", headers=AUTH).json()
    assert status["status"] == "erro" and status["erro"]["codigo"] == "TEMPO_ESGOTADO"
    assert "90 min" in status["erro"]["mensagem"]
    assert "para no próximo passo" in status["erro"]["mensagem"]
    assert "foi cancelado no motor" not in status["erro"]["mensagem"]
    assert motor.jobs_cancelados == [job]
    assert cliente.app.state.controle._pesados == {}  # vaga liberada (11h31: a janela da produção segura o próximo)


def test_teto_sem_estimativa_usa_o_minimo_e_vale_na_vaga(montar):
    motor = transcricao()
    cliente, relogio = montar(motor, video(), teto_min_s=3600)
    post(cliente, TRANSCREVER)
    relogio.agora += timedelta(seconds=3601)
    assert post(cliente, TRANSCREVER).status_code == 202  # o primeiro estourou o teto: a vaga é liberada
    assert len(motor.jobs_cancelados) == 1


def test_teto_minimo_padrao_e_3_horas():
    # o motor de vídeos dá 3 h ao render e ao entregar (timeout_s): a central não pode cortar antes
    from studio_api.config import Settings
    assert Settings(root=".", token="t" * 40).teto_min_s == 10800


def test_motor_sem_delete_de_job_nao_vira_aviso_no_log(montar, caplog):
    # os motores não têm DELETE /jobs/{id}: 404/405 é o esperado, não um problema
    import httpx
    motor = transcricao()
    original = motor.responder

    def sem_delete(req):
        if req.method == "DELETE":
            return httpx.Response(405)
        return original(req)

    motor.responder = sem_delete
    cliente, relogio = montar(motor, video(), teto_min_s=3600)
    job = post(cliente, TRANSCREVER).json()["id"]
    relogio.agora += timedelta(seconds=3601)
    with caplog.at_level("WARNING", logger="studio_api.fila"):
        assert cliente.get(f"/jobs/{job}", headers=AUTH).json()["erro"]["codigo"] == "TEMPO_ESGOTADO"
    assert not [r for r in caplog.records if r.levelname == "WARNING"]


def test_delete_com_erro_inesperado_do_motor_avisa_no_log(montar, caplog):
    import httpx
    motor = transcricao()
    original = motor.responder
    motor.responder = lambda req: httpx.Response(500) if req.method == "DELETE" else original(req)
    cliente, relogio = montar(motor, video(), teto_min_s=3600)
    job = post(cliente, TRANSCREVER).json()["id"]
    relogio.agora += timedelta(seconds=3601)
    with caplog.at_level("WARNING", logger="studio_api.fila"):
        cliente.get(f"/jobs/{job}", headers=AUTH)
    assert [r for r in caplog.records if r.levelname == "WARNING"]


def _etapa_no_post(motor, root):
    """Espia o POST ao motor: a etapa gravada no status.json do job naquele instante (o que GET /jobs mostraria)."""
    import json
    vistas = []

    def espiao(req):
        if req.method == "POST" and req.url.path == "/jobs":
            job_id = json.loads(req.content)["job_id"]
            status = json.loads((root / "trabalho" / job_id / "status.json").read_text(encoding="utf-8"))
            vistas.append((status["status"], status["etapa"]))

    motor.espiao = espiao
    return vistas


def test_enquanto_despacha_o_job_mostra_entregando_ao_motor(montar, root):
    # janela entre criar a pasta e o motor responder (até 10 s): quem lista vê que o job ainda não foi aceito pelo motor
    motor = transcricao()
    vistas = _etapa_no_post(motor, root)
    cliente, _ = montar(motor, video())
    assert post(cliente, TRANSCREVER).status_code == 202
    assert vistas == [("aceito", "entregando ao motor")]


def test_motor_ocupado_no_despacho_apaga_o_job_que_estava_entregando(montar, root):
    motor = transcricao()
    vistas = _etapa_no_post(motor, root)
    motor.aceita_jobs = False
    cliente, _ = montar(motor, video())
    assert post(cliente, TRANSCREVER).status_code == 409
    assert vistas == [("aceito", "entregando ao motor")] and list((root / "trabalho").glob("j_*")) == []


def test_etapa_entregando_some_quando_o_job_ja_esta_rodando(montar, root):
    # os motores gravam a etapa ao começar ("carregando modelo"/"processando"); se um não gravar, a leitura não mostra
    # "entregando ao motor" num job rodando ou terminado (campo derivado: o status.json do motor não é regravado)
    import json
    motor = transcricao()
    cliente, _ = montar(motor, video())
    job = post(cliente, TRANSCREVER).json()["id"]
    arquivo = root / "trabalho" / job / "status.json"
    status = json.loads(arquivo.read_text(encoding="utf-8"))
    status.update(status="rodando", etapa="entregando ao motor")
    arquivo.write_text(json.dumps(status), encoding="utf-8")
    lista = cliente.get("/jobs", headers=AUTH).json()["jobs"]
    assert next(j for j in lista if j["id"] == job)["etapa"] == ""
    assert cliente.get(f"/jobs/{job}", headers=AUTH).json()["etapa"] == ""
    assert json.loads(arquivo.read_text(encoding="utf-8"))["etapa"] == "entregando ao motor"  # não regravou
