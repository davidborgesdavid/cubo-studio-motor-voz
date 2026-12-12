# tests/test_api_fila.py — fila de jobs pesados: nunca 409/423, espera a vez, a janela e a GPU livre
from datetime import datetime, timedelta

import pytest

from studio_api.controle import TENTAR_EM_S

from falsos import AUTH, QUINTA_12H, SP, definir_status, gpu, transcricao, video

TRANSCREVER = {"capacidade": "transcrever", "entradas": ["entrada/podcast.mp4"]}
RENDER = {"capacidade": "renderizar-hyperframes"}


@pytest.fixture(params=["sem_cache", "cache_1.5s"])
def montar(request, montar):
    """Cada teste roda também com o cache da varredura de trabalho/ ligado (1,5 s) e o relógio dele congelado: a
    varredura só se renova pelas escritas da central; o que o "motor" grava no disco tem de valer sem esperar."""
    if request.param == "sem_cache":
        return montar

    def com_cache(*motores, **extra):
        return montar(*motores, **{"jobs_cache_s": 1.5, "relogio_cache": lambda: 0.0, **extra})

    return com_cache


def montar_fila(montar, *motores, **extra):
    return montar(*motores, **{"fila": True, "fila_rodada_min_s": 0, **extra})


def test_job_pesado_com_vaga_vai_direto_para_o_motor(montar):
    motor = transcricao()
    cliente, _ = montar_fila(montar, motor)
    r = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert r.status_code == 202
    assert r.json()["status"] == "aceito"
    assert motor.jobs_recebidos == [r.json()["id"]]


def test_segundo_pesado_entra_na_fila_em_vez_de_409(montar, root):
    motor = transcricao()
    cliente, _ = montar_fila(montar, motor)
    primeiro = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    r = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert r.status_code == 202
    segundo = r.json()
    assert segundo["status"] == "na_fila" and segundo["posicao"] == 1
    assert "terminar" in segundo["etapa"]
    assert motor.jobs_recebidos == [primeiro]

    definir_status(root, primeiro, "concluido")
    motor.jobs_ativos.discard(primeiro)
    status = cliente.get(f"/jobs/{segundo['id']}", headers=AUTH).json()
    assert status["status"] == "aceito"
    assert motor.jobs_recebidos == [primeiro, segundo["id"]]


def test_motor_grava_concluido_e_a_proxima_rodada_despacha_sem_esperar_o_cache(montar, root):
    # o cache (relógio congelado no parâmetro cache_1.5s) guardou o 1º como "aceito"; o motor grava "concluido"
    # direto no disco (sem passar pela central): a rodada seguinte do laço já despacha o próximo pesado
    motor = transcricao()
    cliente, _ = montar_fila(montar, motor)
    primeiro = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    segundo = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    assert cliente.get("/estado", headers=AUTH).json()["trava"]["job"] == primeiro  # varredura em cache
    assert {j["id"]: j["status"] for j in cliente.get("/jobs", headers=AUTH).json()["jobs"]}[primeiro] == "aceito"
    definir_status(root, primeiro, "concluido")
    motor.jobs_ativos.discard(primeiro)
    cliente.app.state.avancar()  # uma rodada do laço da fila (o que roda a cada fila_intervalo_s)
    assert motor.jobs_recebidos == [primeiro, segundo]
    assert cliente.get(f"/jobs/{segundo}", headers=AUTH).json()["status"] == "aceito"


def test_na_janela_de_producao_espera_em_vez_de_423(montar):
    motor = transcricao()
    cliente, relogio = montar_fila(montar, motor, agora=QUINTA_12H)
    r = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert r.status_code == 202
    job = r.json()
    assert job["status"] == "na_fila" and "horário da produção" in job["etapa"]
    assert motor.jobs_recebidos == []

    relogio.agora = datetime(2026, 11, 12, 13, 1, tzinfo=SP)
    assert cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()["status"] == "aceito"
    assert motor.jobs_recebidos == [job["id"]]


def test_gpu_ocupada_pela_producao_espera(montar):
    motor = transcricao(vram_livre_mb=1000)
    cliente, _ = montar_fila(montar, motor)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    assert job["status"] == "na_fila" and "GPU" in job["etapa"]
    motor.vram_livre_mb = 10000
    assert cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()["status"] == "aceito"


def test_job_sem_gpu_passa_na_frente_de_um_que_espera_a_janela(montar):
    gpu, cpu = transcricao(), video()
    cliente, _ = montar_fila(montar, gpu, cpu, agora=QUINTA_12H)
    esperando = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    render = cliente.post("/jobs", headers=AUTH, json=RENDER).json()
    assert esperando["status"] == "na_fila"
    assert render["status"] == "aceito"  # não usa GPU: a janela não segura
    assert cpu.jobs_recebidos == [render["id"]] and gpu.jobs_recebidos == []


def test_fila_expira_depois_do_limite(montar):
    motor = transcricao(vram_livre_mb=1000)
    cliente, relogio = montar_fila(montar, motor, fila_max_h=1)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    relogio.agora = relogio.agora + timedelta(hours=2)
    status = cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()
    assert status["status"] == "erro" and status["erro"]["codigo"] == "FILA_EXPIRADA"


def test_estado_mostra_a_fila(montar):
    cliente, _ = montar_fila(montar, transcricao(), agora=QUINTA_12H)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    fila = cliente.get("/estado", headers=AUTH).json()["fila"]
    assert [f["id"] for f in fila] == [job["id"]]
    assert fila[0]["posicao"] == 1


def test_estado_do_mcp_esconde_id_e_cliente_dos_outros(montar):
    mcp = {"Authorization": f"Bearer {'m' * 40}"}
    voz = gpu("motor-voz", "falar", 5000)
    cliente, _ = montar_fila(montar, voz, agora=QUINTA_12H, token_mcp="m" * 40)
    meu = cliente.post("/jobs", headers=mcp, json={"capacidade": "falar", "cliente": "hermes-david"}).json()["id"]
    alheio = cliente.post("/jobs", headers=mcp, json={"capacidade": "falar", "cliente": "claude-web-x"}).json()["id"]
    r = cliente.get("/estado", headers=mcp)
    assert alheio not in r.text and meu not in r.text and "claude-web-x" not in r.text
    assert [(f["capacidade"], f["posicao"]) for f in r.json()["fila"]] == [("falar", 1), ("falar", 2)]
    # com ?cliente=, o MCP recebe o id e o cliente só dos jobs daquele usuário (mesmo segundo: a ordem varia)
    fila = cliente.get("/estado", headers=mcp, params={"cliente": "hermes-david"}).json()["fila"]
    meus = [f for f in fila if "id" in f]
    assert [(f["id"], f["cliente"]) for f in meus] == [(meu, "hermes-david")]
    assert len(fila) == 2 and all("cliente" not in f for f in fila if "id" not in f)


def test_reinicio_da_central_mantem_a_fila_e_nao_trava(montar, root):
    motor = transcricao(vram_livre_mb=1000)
    cliente, _ = montar_fila(montar, motor)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    motor.vram_livre_mb = 10000
    novo, _ = montar_fila(montar, motor)  # central nova lendo as mesmas pastas
    assert novo.get("/estado", headers=AUTH).json()["trava"]["ocupada"] is False
    assert novo.get(f"/jobs/{job['id']}", headers=AUTH).json()["status"] == "aceito"


def test_motor_fora_do_ar_nao_segura_a_fila(montar):
    gpu, cpu = transcricao(), video()
    cliente, _ = montar_fila(montar, gpu, cpu)
    gpu.vivo = False
    preso = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    assert preso["status"] == "na_fila" and "responder" in preso["etapa"]
    render = cliente.post("/jobs", headers=AUTH, json=RENDER).json()
    assert render["status"] == "aceito"


def test_jobs_leves_continuam_sem_fila(montar):
    motor = video()
    cliente, _ = montar_fila(montar, motor)
    r = cliente.post("/jobs", headers=AUTH, json={"capacidade": "cortar"})
    assert r.status_code == 202 and r.json()["status"] == "aceito"


def test_rede_da_fila_roda_fora_da_trava(montar):
    """Nenhuma chamada de rede de uma rodada da fila (/manifest, /health, POST) acontece com a trava segurada."""
    motor = transcricao(vram_livre_mb=1000)
    cliente, _ = montar_fila(montar, motor)
    controle = cliente.app.state.controle
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    vistos = []
    motor.espiao = lambda req: vistos.append((req.method, req.url.path, controle.lock.locked()))
    motor.vram_livre_mb = 10000
    cliente.app.state.avancar()
    assert ("POST", "/jobs", False) in vistos and ("GET", "/health", False) in vistos
    assert not any(travado for *_, travado in vistos), vistos
    assert motor.jobs_recebidos == [job["id"]]


def test_rodada_nao_faz_rede_com_a_trava_mesmo_com_o_motor_do_pesado_sumido(montar):
    motor = transcricao()
    cliente, _ = montar_fila(montar, motor)
    controle = cliente.app.state.controle
    cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    motor.vivo = False  # /manifest e /health falham: o motor do pesado sai do registro
    controle.registro.atualizar()
    travas = []
    original = controle.registro.atualizar
    controle.registro.atualizar = lambda: (travas.append(controle.lock.locked()), original())[1]
    motor.espiao = None
    cliente.app.state.avancar()
    assert all(not t for t in travas), travas


def test_cancelar_job_na_fila(montar):
    motor = transcricao(vram_livre_mb=1000)
    cliente, _ = montar_fila(montar, motor)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    r = cliente.delete(f"/jobs/{job['id']}", headers=AUTH)
    assert r.status_code == 200 and r.json()["erro"]["codigo"] == "CANCELADO"
    motor.vram_livre_mb = 10000
    cliente.app.state.avancar()  # rodada de verdade depois do cancelamento
    assert motor.jobs_recebidos == []
    assert cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()["erro"]["codigo"] == "CANCELADO"


def test_excecao_qualquer_no_envio_libera_a_vez(montar):
    motor = transcricao()
    cliente, _ = montar_fila(montar, motor)

    def quebra(req):
        if req.method == "POST":
            raise RuntimeError("cliente http fechado")

    motor.espiao = quebra
    r = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    assert r.status_code == 202  # o job existe: não devolver 500 (o cliente repetiria o pedido)
    assert cliente.get(f"/jobs/{r.json()['id']}", headers=AUTH).json()["erro"]["codigo"] == "MOTOR_INDISPONIVEL"
    controle = cliente.app.state.controle
    assert controle._pesados == {} and not controle._despachando
    motor.espiao = None
    assert cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["status"] == "aceito"


def test_etapa_nao_mostra_o_id_do_job_de_outro(montar):
    cliente, _ = montar_fila(montar, transcricao())
    primeiro = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    segundo = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    assert primeiro not in segundo["etapa"]


def test_get_de_job_na_fila_respeita_o_intervalo_minimo(montar):
    motor = transcricao(vram_livre_mb=1000)
    cliente, _ = montar_fila(montar, motor, fila_rodada_min_s=60)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    motor.vram_livre_mb = 10000
    assert cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()["status"] == "na_fila"
    assert motor.jobs_recebidos == []


def test_nao_cancela_job_que_ja_foi_para_o_motor(montar):
    cliente, _ = montar_fila(montar, transcricao())
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    r = cliente.delete(f"/jobs/{job['id']}", headers=AUTH)
    assert r.status_code == 409 and r.json()["codigo"] == "NAO_CANCELAVEL"


def test_cliente_fica_no_status_e_na_fila_do_estado(montar):
    cliente, _ = montar_fila(montar, transcricao(), agora=QUINTA_12H)
    job = cliente.post("/jobs", headers=AUTH, json={**TRANSCREVER, "cliente": "hermes-david"}).json()
    assert job["cliente"] == "hermes-david"
    assert cliente.get("/estado", headers=AUTH).json()["fila"][0]["cliente"] == "hermes-david"
    r = cliente.post("/jobs", headers=AUTH, json={**TRANSCREVER, "cliente": "../x"})
    assert r.status_code == 400


def test_falha_no_despacho_libera_a_vez(montar):
    motor = transcricao()
    motor.falha_jobs = True
    cliente, _ = montar_fila(montar, motor)
    falhou = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    assert cliente.get(f"/jobs/{falhou['id']}", headers=AUTH).json()["erro"]["codigo"] == "MOTOR_INDISPONIVEL"
    motor.falha_jobs = False
    segundo = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    assert segundo["status"] == "aceito"


def test_posts_simultaneos_nunca_mandam_dois_pesados(montar):
    from concurrent.futures import ThreadPoolExecutor

    motor = transcricao()
    cliente, _ = montar_fila(montar, motor)
    with ThreadPoolExecutor(8) as pool:
        respostas = list(pool.map(lambda _: cliente.post("/jobs", headers=AUTH, json=TRANSCREVER), range(8)))
    assert all(r.status_code == 202 for r in respostas)
    assert len(motor.jobs_recebidos) == 1
    # o status devolvido pode ser de um instante antes da fila escolher o job; o gravado depois é o que vale
    finais = [cliente.app.state.controle.jobs.ler(r.json()["id"])["status"] for r in respostas]
    assert sorted(finais).count("aceito") == 1 and finais.count("na_fila") == 7


def test_laco_em_segundo_plano_anda_a_fila_sozinho(montar):
    import time

    motor = transcricao(vram_livre_mb=1000)
    cliente, _ = montar_fila(montar, motor, fila_intervalo_s=0.05)
    with cliente:  # liga o lifespan (laço da fila)
        job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
        motor.vram_livre_mb = 10000
        limite = time.monotonic() + 3
        while not motor.jobs_recebidos and time.monotonic() < limite:
            time.sleep(0.02)
    assert motor.jobs_recebidos == [job["id"]]


def test_gpu_ocupada_pelo_proprio_motor_nao_trava_a_fila(montar):
    # o modelo do motor ficou parado na GPU: a VRAM livre não basta, mas ele reaproveita o que já segura
    motor = transcricao(vram_livre_mb=3800)
    cliente, _ = montar_fila(montar, motor)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    assert job["status"] == "na_fila" and "GPU" in job["etapa"]
    motor.vram_residente_mb = {"transcrever": 4000}
    assert cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()["status"] == "aceito"


def test_fila_expirada_diz_quanto_esperou_e_o_que_esperava(montar):
    motor = transcricao(vram_livre_mb=1000)
    cliente, relogio = montar_fila(montar, motor, fila_max_h=1)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    assert "GPU" in job["etapa"]
    relogio.agora = relogio.agora + timedelta(hours=2)
    erro = cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()["erro"]
    assert erro["codigo"] == "FILA_EXPIRADA"
    assert "2,0 h" in erro["mensagem"] and "limite de 1 h" in erro["mensagem"]
    assert "aguardando a GPU liberar" in erro["mensagem"]


def test_fila_pesados_de_motores_diferentes_vao_juntos(montar):
    motor, motor_video = transcricao(), video()
    cliente, _ = montar_fila(montar, motor, motor_video)
    a = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    b = cliente.post("/jobs", headers=AUTH, json=RENDER).json()
    assert a["status"] == "aceito"
    assert cliente.get(f"/jobs/{b['id']}", headers=AUTH).json()["status"] == "aceito"
    assert motor.jobs_recebidos == [a["id"]] and motor_video.jobs_recebidos == [b["id"]]


def test_fila_motor_ocupado_nao_segura_o_outro(montar, root):
    # 2 de transcrição (o 2º espera) e depois 1 de render: o render passa na frente do 2º de transcrição
    motor, motor_video = transcricao(), video()
    cliente, _ = montar_fila(montar, motor, motor_video)
    a = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    b = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    c = cliente.post("/jobs", headers=AUTH, json=RENDER).json()["id"]
    assert cliente.get(f"/jobs/{c}", headers=AUTH).json()["status"] == "aceito"
    espera = cliente.get(f"/jobs/{b}", headers=AUTH).json()
    assert espera["status"] == "na_fila" and "terminar" in espera["etapa"]
    definir_status(root, a, "concluido")
    motor.jobs_ativos.discard(a)
    assert cliente.get(f"/jobs/{b}", headers=AUTH).json()["status"] == "aceito"


def test_estado_mostra_a_vaga_de_cada_motor(montar):
    motor, motor_video = transcricao(), video()
    cliente, _ = montar_fila(montar, motor, motor_video)
    a = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    b = cliente.post("/jobs", headers=AUTH, json=RENDER).json()["id"]
    cliente.get(f"/jobs/{b}", headers=AUTH)
    trava = cliente.get("/estado", headers=AUTH).json()["trava"]
    assert trava["ocupada"] is True
    assert trava["por_motor"] == {"motor-transcricao": a, "motor-video": b}


def test_fila_dois_jobs_de_gpu_grande_em_motores_diferentes_um_de_cada_vez(montar, root):
    # o modelo que ainda está carregando não aparece no vram_livre_mb: dois grandes juntos estouram os 12 GB
    motor = transcricao()  # transcrever: 4000 MB
    voz = gpu("motor-voz", "falar", 5000)
    cliente, _ = montar_fila(montar, motor, voz)
    a = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    b = cliente.post("/jobs", headers=AUTH, json={"capacidade": "falar"}).json()
    assert b["status"] == "na_fila" and b["etapa"] == "aguardando a GPU liberar (outro motor usando)"
    assert a not in b["etapa"] and voz.jobs_recebidos == []
    definir_status(root, a, "concluido")
    motor.jobs_ativos.discard(a)
    assert cliente.get(f"/jobs/{b['id']}", headers=AUTH).json()["status"] == "aceito"
    assert voz.jobs_recebidos == [b["id"]]


def test_fila_job_de_gpu_pequena_roda_junto_com_um_grande(montar):
    producao = gpu("motor-videos", "videos-produzir-falso", 512)
    voz = gpu("motor-voz", "falar", 5000)
    cliente, _ = montar_fila(montar, producao, voz)
    a = cliente.post("/jobs", headers=AUTH, json={"capacidade": "videos-produzir-falso"}).json()
    b = cliente.post("/jobs", headers=AUTH, json={"capacidade": "falar"}).json()
    assert a["status"] == "aceito"
    assert cliente.get(f"/jobs/{b['id']}", headers=AUTH).json()["status"] == "aceito"
    assert producao.jobs_recebidos == [a["id"]] and voz.jobs_recebidos == [b["id"]]


def test_posicao_conta_so_a_fila_do_mesmo_motor(montar):
    # um falar atrás de dois pesados de outro motor é o 1º da fila dele
    motor, motor_video = transcricao(), video()
    cliente, _ = montar_fila(montar, motor, motor_video)
    cliente.post("/jobs", headers=AUTH, json=RENDER)
    cliente.post("/jobs", headers=AUTH, json=RENDER)
    cliente.post("/jobs", headers=AUTH, json=RENDER)
    cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    segundo = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    assert segundo["status"] == "na_fila" and segundo["posicao"] == 1


def test_motor_ocupado_devolve_o_pesado_para_a_fila(montar):
    # ex.: motor-voz com 1 vaga rodando um listar-vozes (leve): o falar espera, não vira erro
    motor = transcricao()
    motor.aceita_jobs = False  # 409 OCUPADO
    cliente, relogio = montar_fila(montar, motor)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    st = cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()
    assert st["status"] == "na_fila" and st["erro"] is None
    assert st["etapa"] == "aguardando o motor terminar o job atual"
    controle = cliente.app.state.controle
    assert controle._pesados == {} and not controle._despachando
    motor.aceita_jobs = True
    # o motor descansa TENTAR_EM_S depois do 409: antes disso a fila nem tenta
    assert cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()["status"] == "na_fila"
    relogio.agora += timedelta(seconds=TENTAR_EM_S)
    assert cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()["status"] == "aceito"
    assert motor.jobs_recebidos == [job["id"]]


def test_409_ocupado_com_o_proprio_job_ja_no_motor_conta_como_aceito(montar):
    import json as _json
    motor = transcricao()
    motor.aceita_jobs = False

    def ja_tem(req):  # "job já está em execução": o motor já tinha recebido este job
        if req.method == "POST":
            motor.jobs_ativos.add(_json.loads(req.content)["job_id"])

    motor.espiao = ja_tem
    cliente, _ = montar_fila(montar, motor)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    assert cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()["status"] == "aceito"


def test_modelo_carregado_nao_libera_a_vram_quando_o_motor_informa_o_residente(montar):
    # motor-voz: modelo_carregado fica verdadeiro 120 s depois de descarregar; o residente é o que vale
    motor = transcricao(vram_livre_mb=1500)  # sem o modelo: 4000 + margem não cabe; com ele, só a margem
    motor.modelo_carregado = True
    motor.vram_residente_mb = {}  # nada na GPU de verdade
    cliente, _ = montar_fila(montar, motor)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    assert job["status"] == "na_fila" and "GPU" in job["etapa"]
    motor.vram_residente_mb = {"transcrever": 4000}  # agora sim: o modelo dele já está na GPU
    assert cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()["status"] == "aceito"


def test_motor_antigo_sem_residente_continua_confiando_no_modelo_carregado(montar):
    motor = transcricao(vram_livre_mb=1000)
    motor.modelo_carregado = True
    cliente, _ = montar_fila(montar, motor)
    assert cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["status"] == "aceito"


def test_fila_libera_o_motor_quando_o_pesado_passa_do_teto(montar):
    motor = video()  # sem GPU: a janela da produção não segura
    cliente, relogio = montar_fila(montar, motor, teto_min_s=600)
    a = cliente.post("/jobs", headers=AUTH, json=RENDER).json()["id"]
    b = cliente.post("/jobs", headers=AUTH, json=RENDER).json()["id"]
    relogio.agora += timedelta(seconds=601)
    cliente.app.state.avancar()
    assert cliente.app.state.controle.jobs.ler(a)["erro"]["codigo"] == "TEMPO_ESGOTADO"
    assert motor.jobs_cancelados == [a] and motor.jobs_recebidos == [a, b]


# ---- previsão de início e motivo da espera (sem ids de outros jobs) ------------------------------------------------

def _get(cliente, job_id):
    return cliente.get(f"/jobs/{job_id}", headers=AUTH).json()


def test_previsao_soma_o_que_esta_a_frente_no_mesmo_motor(montar):
    cliente, relogio = montar_fila(montar, transcricao())
    cliente.post("/jobs", headers=AUTH, json={**TRANSCREVER, "estimativa_s": 600})
    relogio.agora += timedelta(seconds=1)  # ids no mesmo segundo não têm ordem garantida
    b = cliente.post("/jobs", headers=AUTH, json={**TRANSCREVER, "estimativa_s": 900}).json()["id"]
    relogio.agora += timedelta(seconds=1)
    c = cliente.post("/jobs", headers=AUTH, json={**TRANSCREVER, "estimativa_s": 300}).json()["id"]
    st = _get(cliente, b)
    assert st["bloqueado_por"] == "motor_ocupado"
    assert st["previsao_inicio"] == "2026-11-12T10:10:00-03:00"
    assert _get(cliente, c)["previsao_inicio"] == "2026-11-12T10:25:00-03:00"


def test_previsao_sem_estimativa_a_frente_e_nula(montar):
    cliente, _ = montar_fila(montar, transcricao())
    cliente.post("/jobs", headers=AUTH, json=TRANSCREVER)
    b = cliente.post("/jobs", headers=AUTH, json={**TRANSCREVER, "estimativa_s": 900}).json()["id"]
    st = _get(cliente, b)
    assert st["bloqueado_por"] == "motor_ocupado" and st["previsao_inicio"] is None


def test_previsao_na_janela_e_o_fim_dela(montar):
    cliente, _ = montar_fila(montar, transcricao(), agora=QUINTA_12H)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    st = _get(cliente, job)
    assert st["bloqueado_por"] == "janela" and st["previsao_inicio"] == "2026-11-12T13:00:00-03:00"


def test_gpu_ocupada_pela_producao_nao_tem_previsao(montar):
    cliente, _ = montar_fila(montar, transcricao(vram_livre_mb=1000))
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["id"]
    st = _get(cliente, job)
    assert st["bloqueado_por"] == "vram" and st["previsao_inicio"] is None


def test_previsao_com_gpu_grande_de_outro_motor(montar):
    voz = gpu("motor-voz", "falar", 5000)
    cliente, _ = montar_fila(montar, transcricao(), voz)
    a = cliente.post("/jobs", headers=AUTH, json={**TRANSCREVER, "estimativa_s": 1200}).json()["id"]
    b = cliente.post("/jobs", headers=AUTH, json={"capacidade": "falar", "estimativa_s": 60}).json()["id"]
    st = _get(cliente, b)
    assert st["bloqueado_por"] == "gpu_ocupada_outro_motor"
    assert st["previsao_inicio"] == "2026-11-12T10:20:00-03:00"
    assert a not in str(st)


def test_motor_que_recusa_409_nao_trava_a_fila_dos_outros_motores(montar):
    # A (transcrição) responde 409 OCUPADO; B (vídeo) livre: o render de B despacha mesmo com A na frente
    a, b = transcricao(), video()
    cliente, relogio = montar_fila(montar, a, b)
    a.aceita_jobs = False
    ja = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    relogio.agora += timedelta(seconds=1)
    jb = cliente.post("/jobs", headers=AUTH, json=RENDER).json()
    for _ in range(3):
        cliente.app.state.avancar()
    assert cliente.get(f"/jobs/{jb['id']}", headers=AUTH).json()["status"] == "aceito"
    assert b.jobs_recebidos == [jb["id"]]
    st = cliente.get(f"/jobs/{ja['id']}", headers=AUTH).json()
    assert st["status"] == "na_fila" and st["bloqueado_por"] == "motor_ocupado"


def test_previsao_do_job_devolvido_por_409_e_depois_do_descanso_do_motor(montar):
    motor = transcricao()
    motor.aceita_jobs = False
    cliente, _ = montar_fila(montar, motor)
    job = cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()
    st = cliente.get(f"/jobs/{job['id']}", headers=AUTH).json()
    assert st["bloqueado_por"] == "motor_ocupado"
    assert st["previsao_inicio"] == (datetime(2026, 11, 12, 10, 0, tzinfo=SP) + timedelta(seconds=TENTAR_EM_S)).isoformat()


def test_fila_tambem_mostra_entregando_ao_motor_no_despacho(montar, root):
    import json
    motor = transcricao()
    vistas = []

    def espiao(req):
        if req.method == "POST" and req.url.path == "/jobs":
            job_id = json.loads(req.content)["job_id"]
            vistas.append(json.loads((root / "trabalho" / job_id / "status.json").read_text(encoding="utf-8"))["etapa"])

    motor.espiao = espiao
    cliente, _ = montar_fila(montar, motor)
    assert cliente.post("/jobs", headers=AUTH, json=TRANSCREVER).json()["status"] == "aceito"
    assert vistas == ["entregando ao motor"]
