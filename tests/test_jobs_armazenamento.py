import json
import re
from datetime import UTC, datetime

import pytest

from studio_api.erros import ApiErro
from studio_api.jobs import Jobs
from studio_api.registro import CapacidadeInfo

INFO = CapacidadeInfo("transcrever", "motor-transcricao", "http://x:8000", True, 4000, {"type": "object"})
AGORA = datetime(2026, 11, 12, 13, 0, 5, tzinfo=UTC)


def test_criar_gera_pasta_job_e_status(tmp_path):
    jobs = Jobs(tmp_path)
    status = jobs.criar(INFO, ["entrada/a.mp4"], {"idioma": "pt"}, AGORA)
    assert re.fullmatch(r"j_20261112_130005_[0-9a-f]{4}", status["id"])
    assert status["status"] == "aceito"
    assert status["motor"] == "motor-transcricao"
    pasta = tmp_path / "trabalho" / status["id"]
    job = json.loads((pasta / "job.json").read_text(encoding="utf-8"))
    assert job["entradas"] == ["entrada/a.mp4"]
    assert job["parametros"] == {"idioma": "pt"}
    assert (pasta / "saida").is_dir()


def test_ler_devolve_o_status(tmp_path):
    jobs = Jobs(tmp_path)
    status = jobs.criar(INFO, [], {}, AGORA)
    assert jobs.ler(status["id"]) == status


@pytest.mark.parametrize("job_id", ["../x", "qualquer", "j_20261112_130005_zzzz"])
def test_id_invalido_404(tmp_path, job_id):
    with pytest.raises(ApiErro) as erro:
        Jobs(tmp_path).ler(job_id)
    assert erro.value.status == 404


def test_id_valido_inexistente_404(tmp_path):
    with pytest.raises(ApiErro) as erro:
        Jobs(tmp_path).ler("j_20261112_130005_abcd")
    assert erro.value.codigo == "NAO_ENCONTRADO"


def test_marcar_erro(tmp_path):
    jobs = Jobs(tmp_path)
    status = jobs.criar(INFO, [], {}, AGORA)
    novo = jobs.marcar_erro(status["id"], "MOTOR_INDISPONIVEL", "caiu")
    assert novo["status"] == "erro"
    assert novo["erro"] == {"codigo": "MOTOR_INDISPONIVEL", "mensagem": "caiu"}
    assert jobs.ler(status["id"])["status"] == "erro"


def test_marcar_erro_nao_sobrescreve_estado_final(tmp_path):
    jobs = Jobs(tmp_path)
    status = jobs.criar(INFO, [], {}, AGORA)
    caminho = tmp_path / "trabalho" / status["id"] / "status.json"
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    dados["status"] = "concluido"
    caminho.write_text(json.dumps(dados), encoding="utf-8")
    novo = jobs.marcar_erro(status["id"], "MOTOR_INDISPONIVEL", "caiu")
    assert novo["status"] == "concluido"
    assert jobs.ler(status["id"])["status"] == "concluido"


def test_nao_finalizados(tmp_path):
    jobs = Jobs(tmp_path)
    a = jobs.criar(INFO, [], {}, AGORA)
    b = jobs.criar(INFO, [], {}, AGORA)
    jobs.marcar_erro(a["id"], "X", "y")
    assert [s["id"] for s in jobs.nao_finalizados()] == [b["id"]]


def test_nao_finalizados_ignora_lixo(tmp_path):
    jobs = Jobs(tmp_path)
    valido = jobs.criar(INFO, [], {}, AGORA)
    base = tmp_path / "trabalho"
    for nome, conteudo in (("minha", '{"id": "x", "capacidade": "c", "motor": "m", "status": "rodando"}'),
                           ("j_20261112_090000_aaaa", "{}"),
                           ("j_20261112_090000_bbbb", "nao é json"),
                           ("j_20261112_090000_cccc", "[]"),
                           ("j_20261112_090000_dddd", '{"id": "j_20261112_090000_dddd"}')):
        (base / nome).mkdir()
        (base / nome / "status.json").write_text(conteudo, encoding="utf-8")
    assert [s["id"] for s in jobs.nao_finalizados()] == [valido["id"]]


def test_marcar_erro_usa_o_relogio_informado(tmp_path):
    jobs = Jobs(tmp_path)
    status = jobs.criar(INFO, [], {}, AGORA)
    novo = jobs.marcar_erro(status["id"], "X", "y", agora=datetime(2030, 1, 1, tzinfo=UTC))
    assert novo["atualizado_em"].startswith("2030-01-01")


# ---- cache curto da varredura de trabalho/ (todos, na_fila) -----------------------------------------------------

def _com_cache(tmp_path):
    agora = [100.0]
    return Jobs(tmp_path, cache_s=1.5, relogio=lambda: agora[0]), agora


def _gravar_status(tmp_path, job_id, **campos):
    caminho = tmp_path / "trabalho" / job_id / "status.json"
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    dados.update(campos)
    caminho.write_text(json.dumps(dados), encoding="utf-8")


def test_cache_serve_a_varredura_dentro_do_prazo_e_relê_depois(tmp_path):
    jobs, agora = _com_cache(tmp_path)
    job = jobs.criar(INFO, [], {}, AGORA)["id"]
    assert [s["status"] for s in jobs.todos()] == ["aceito"]
    _gravar_status(tmp_path, job, status="concluido")  # o motor grava direto no disco
    assert [s["status"] for s in jobs.todos()] == ["aceito"]  # dentro do prazo: a mesma varredura
    agora[0] += 1.6
    assert [s["status"] for s in jobs.todos()] == ["concluido"]


def test_escrita_da_central_invalida_o_cache(tmp_path):
    jobs, _ = _com_cache(tmp_path)
    primeiro = jobs.criar(INFO, [], {}, AGORA, na_fila=True)["id"]
    assert [s["id"] for s in jobs.na_fila()] == [primeiro]
    segundo = jobs.criar(INFO, [], {}, AGORA, na_fila=True)["id"]
    assert {s["id"] for s in jobs.na_fila()} == {primeiro, segundo}
    jobs.atualizar(primeiro, AGORA, status="aceito")
    assert [s["id"] for s in jobs.na_fila()] == [segundo]
    jobs.marcar_erro(segundo, "CANCELADO", "x", AGORA)
    assert jobs.na_fila() == []
    jobs.remover(primeiro)
    assert [s["id"] for s in jobs.todos()] == [segundo]


def test_cache_devolve_copias(tmp_path):
    jobs, _ = _com_cache(tmp_path)
    jobs.criar(INFO, [], {}, AGORA)
    jobs.todos()[0]["status"] = "estragado"
    assert jobs.todos()[0]["status"] == "aceito"


def test_cache_devolve_copias_profundas(tmp_path):
    jobs, _ = _com_cache(tmp_path)
    jobs.criar(INFO, [], {}, AGORA)
    jobs.todos()[0]["saidas"].append("estragado")
    jobs.todos()[0]["erro"] = {"codigo": "X"}
    assert jobs.todos()[0]["saidas"] == [] and jobs.todos()[0]["erro"] is None


def test_varredura_vencida_roda_uma_vez_so_para_pedidos_simultaneos(tmp_path, monkeypatch):
    # single-flight: N pedidos com o cache vencido esperam a mesma varredura em vez de N varreduras do disco
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    jobs, agora = _com_cache(tmp_path)
    jobs.criar(INFO, [], {}, AGORA)
    jobs.todos()
    agora[0] += 2  # venceu
    original, chamadas = jobs._varrer, []
    trava = threading.Lock()

    def varrer_devagar():
        with trava:
            chamadas.append(1)
        time.sleep(0.2)
        return original()

    monkeypatch.setattr(jobs, "_varrer", varrer_devagar)
    with ThreadPoolExecutor(8) as pool:
        resultados = list(pool.map(lambda _: jobs.todos(), range(8)))
    assert len(chamadas) == 1
    assert all([s["status"] for s in r] == ["aceito"] for r in resultados)


def test_varredura_fresca_nao_espera_nem_usa_a_compartilhada(tmp_path):
    jobs, _ = _com_cache(tmp_path)
    job = jobs.criar(INFO, [], {}, AGORA)["id"]
    jobs.todos()
    _gravar_status(tmp_path, job, status="concluido")
    assert [s["status"] for s in jobs.todos(fresco=True)] == ["concluido"]


def test_abertos_do_projeto_le_sempre_do_disco(tmp_path):
    # conflito de projeto decide se um videos-* pode começar: não pode usar a varredura velha
    jobs, _ = _com_cache(tmp_path)
    job = jobs.criar(INFO, [], {"cliente": "acme", "projeto": "p"}, AGORA)["id"]
    _gravar_status(tmp_path, job, capacidade="videos-build")
    jobs.todos()
    _gravar_status(tmp_path, job, status="concluido")
    assert jobs.abertos_do_projeto("acme", "p") == []
