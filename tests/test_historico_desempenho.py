"""Desempenho do histórico e da cota (I3): com o cache quente, o que cada página do painel soma (lista do histórico,
"N expiram" e a cota do dia) fica bem abaixo de 100 ms com 2.000 jobs. Meta de projeto: < 20 ms; o teto do teste é
folgado para não falhar em máquina lenta."""
import time
from datetime import timedelta

import pytest

from historico_falsos import AGORA, inicio_antigo, jid, job_falso
from studio_api.cota import Cota
from studio_api.historico import Filtro, Historico
from studio_api.jobs import Jobs

N = 2000
CLIENTES = 30
CAPS = ("falar", "videos-previa", "outpaint", "desenhar-voz")


@pytest.fixture(scope="module")
def dois_mil(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("dois-mil")
    for i in range(N):
        quando = AGORA - timedelta(minutes=20 * i)
        c, cap = f"cli{i % CLIENTES}", CAPS[i % len(CAPS)]
        par = {"pronuncia_cliente": c, "texto": "olá " * 10} if cap == "falar" else {"cliente": c, "projeto": "p1"}
        job_falso(raiz, jid(i, quando), cap, criado_em=quando, marca=c, parametros=par)
    inicio_antigo(raiz)
    jobs = Jobs(raiz, cache_s=1.5, relogio=lambda: 0.0)  # relógio parado: a varredura só se renova pelas escritas
    hist = Historico(jobs, raiz, relogio=lambda: AGORA)
    cota = Cota(jobs, raiz, 100, marca=hist.marca, relogio=lambda: AGORA)
    return raiz, jobs, hist, cota


def _pagina(hist, cota):
    return (hist.itens(Filtro(marca="cli1")), hist.quantos_expiram("cli1"), hist.quantos_expiram(None),
            cota.situacao("cli1"))


def _medir(f, vezes=5):
    f()  # aquece
    inicio = time.perf_counter()
    for _ in range(vezes):
        f()
    return (time.perf_counter() - inicio) / vezes


def test_pagina_com_2000_jobs_e_cache_quente(dois_mil):
    _, _, hist, cota = dois_mil
    itens, *_ = _pagina(hist, cota)
    assert len(itens) == N // CLIENTES + (1 if N % CLIENTES > 1 else 0)
    gasto = _medir(lambda: _pagina(hist, cota))
    print(f"página do histórico, 2.000 jobs, cache quente: {gasto * 1000:.1f} ms")
    assert gasto < 0.1, f"{gasto * 1000:.0f} ms"


def test_uso_e_cotas_com_2000_jobs_e_cache_quente(dois_mil):
    _, _, _, cota = dois_mil
    clientes = [f"cli{k}" for k in range(CLIENTES)]
    gasto = _medir(lambda: [(cota.situacao(c), cota.uso_30_dias(c)) for c in clientes], vezes=2)
    print(f"uso e cotas, 30 clientes, cache quente: {gasto * 1000:.1f} ms")
    assert gasto < 0.1, f"{gasto * 1000:.0f} ms"
    assert cota.uso_hoje("cli0") == 2  # meio-dia em SP: i = 0..36 são de hoje; do cli0, 0 e 30


def test_marcar_e_escrita_do_jobs_renovam_o_cache(root):
    """Os caches (lista do histórico e contagem da cota) não escondem mudança: marcar e escrita da central valem já."""
    jobs = Jobs(root, cache_s=1.5, relogio=lambda: 0.0)
    hist = Historico(jobs, root, relogio=lambda: AGORA)
    cota = Cota(jobs, root, 100, marca=hist.marca, relogio=lambda: AGORA)
    for i in range(3):
        job_falso(root, jid(i), "falar", marca="cli1", parametros={"pronuncia_cliente": "cli1"})
    assert [it["guardado"] for it in hist.itens()] == [False] * 3 and cota.uso_hoje("cli1") == 3
    hist.marcar(jid(1), guardado=True)
    assert [it["guardado"] for it in hist.itens()] == [False, True, False]
    job_falso(root, jid(9), "falar", marca="cli1", parametros={"pronuncia_cliente": "cli1"})
    assert cota.uso_hoje("cli1") == 3 and len(hist.itens()) == 3  # o motor gravou: aparece quando a varredura vencer
    jobs.atualizar(jid(9))  # escrita da central: renova a varredura e, com ela, a lista e a contagem
    assert cota.uso_hoje("cli1") == 4 and len(hist.itens()) == 4
