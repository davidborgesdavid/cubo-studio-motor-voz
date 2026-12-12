"""Senha do painel/Studio: 10 erros em 10 min do mesmo IP bloqueiam esse IP por 15 min (429)."""
import hashlib
from concurrent.futures import ThreadPoolExecutor

import pytest

import studio_api.painel as painel_mod
from studio_api.painel.protecao import LimiteTentativas

SENHA = "senha-de-teste"
OK = ("david", SENHA)
ERRADA = ("david", "errada")


class Relogio:
    def __init__(self):
        self.agora = 1000.0

    def __call__(self):
        return self.agora


@pytest.fixture
def relogio(monkeypatch):
    r = Relogio()
    monkeypatch.setattr(painel_mod, "RELOGIO_TENTATIVAS", r)
    return r


@pytest.fixture
def cliente(montar, relogio):
    c, _ = montar(painel_senha_sha256=hashlib.sha256(SENHA.encode()).hexdigest())
    return c


def ip(endereco):
    return {"Cf-Connecting-Ip": endereco}


def entrar(cliente, auth, cabecalhos=None):
    return cliente.get("/painel", auth=auth, headers=cabecalhos or {}, follow_redirects=False)


def test_dez_erros_bloqueiam_o_ip_por_15_min(cliente, relogio):
    for _ in range(10):
        assert entrar(cliente, ERRADA, ip("203.0.113.7")).status_code == 401
    r = entrar(cliente, OK, ip("203.0.113.7"))  # nem a senha certa entra enquanto bloqueado
    assert r.status_code == 429 and int(r.headers["retry-after"]) == 900
    assert entrar(cliente, OK, ip("198.51.100.9")).status_code == 303  # outro IP segue entrando
    relogio.agora += 899
    assert entrar(cliente, OK, ip("203.0.113.7")).status_code == 429
    relogio.agora += 2
    assert entrar(cliente, OK, ip("203.0.113.7")).status_code == 303


def test_erros_espalhados_alem_de_10_min_nao_bloqueiam(cliente, relogio):
    for _ in range(9):
        entrar(cliente, ERRADA, ip("203.0.113.7"))
    relogio.agora += 601
    assert entrar(cliente, ERRADA, ip("203.0.113.7")).status_code == 401
    assert entrar(cliente, OK, ip("203.0.113.7")).status_code == 303


def test_sem_credencial_nao_conta_e_sem_cloudflare_usa_o_ip_do_par(cliente):
    for _ in range(15):
        assert entrar(cliente, None).status_code == 401  # o navegador pede a senha: não é erro
    for _ in range(10):
        entrar(cliente, ERRADA)
    assert entrar(cliente, OK).status_code == 429
    assert entrar(cliente, OK, ip("198.51.100.9")).status_code == 303


def test_limite_e_seguro_entre_threads():
    limite = LimiteTentativas(relogio=lambda: 0.0)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: limite.falhou("1.2.3.4"), range(200)))
    assert limite.bloqueado("1.2.3.4") == 900
    assert limite.bloqueado("5.6.7.8") == 0


def test_muitos_ips_dentro_da_janela_nao_crescem_sem_limite():
    from studio_api.painel.protecao import LimiteTentativas
    agora = [0.0]
    limite = LimiteTentativas(maximo=10, janela_s=600, relogio=lambda: agora[0], max_ips=3)
    for n in range(10):  # todos ainda dentro da janela: o esquecer não libera nada
        agora[0] += 1
        limite.falhou(f"10.0.0.{n}")
    assert len(limite._falhas) <= 3
    assert "10.0.0.9" in limite._falhas and "10.0.0.0" not in limite._falhas  # o mais antigo sai primeiro


def test_despejo_sai_quem_errou_ha_mais_tempo_e_o_bloqueio_que_vence_primeiro():
    agora = [0.0]
    limite = LimiteTentativas(maximo=2, janela_s=600, bloqueio_s=900, relogio=lambda: agora[0], max_ips=3)
    for ip_ in ("a", "b", "c"):
        agora[0] += 1
        limite.falhou(ip_)
    agora[0] += 1
    limite.falhou("a")  # "a" errou de novo: bloqueado; "b" é agora quem errou há mais tempo
    agora[0] += 1
    limite.falhou("d")
    agora[0] += 1
    limite.falhou("e")
    assert "b" not in limite._falhas and {"c", "d", "e"} == set(limite._falhas)
    for ip_ in ("x", "y", "z", "w"):  # bloqueios: quando lota, sai o que libera primeiro
        agora[0] += 1
        limite.falhou(ip_)
        limite.falhou(ip_)
    assert len(limite._bloqueado_ate) <= 3 and limite.bloqueado("w") > 0 and limite.bloqueado("a") == 0


def test_ips_que_sairam_da_janela_sao_esquecidos_sem_varrer_todos():
    agora = [0.0]
    limite = LimiteTentativas(maximo=10, janela_s=10, relogio=lambda: agora[0], max_ips=2)
    limite.falhou("a")
    limite.falhou("b")
    agora[0] += 11  # "a" e "b" saíram da janela
    limite.falhou("c")
    assert set(limite._falhas) == {"c"}
