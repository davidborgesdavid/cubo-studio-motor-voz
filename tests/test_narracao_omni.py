"""Fala OmniVoice da narração pelo `falar` do motor, ocupando a vaga de job. Desenhista falso, ffmpeg de verdade."""
import threading
import time

import pytest

from motor import narracao_omni as modulo
from motor.base import ErroDeJob
from motor.desenhista import DesenhistaIndisponivel
from motor.executor import Executor
from motor.narracao import Narracao, _Parada
from motor.narracao_omni import OmniDoMotor
from motor.narracao_texto import Cena
from tests.test_narracao import ElevenFalso, Relogio, mp3s, sem_espera  # noqa: F401 (fixtures)

VOZ = {"nome": "Cubo Doce 1", "voz_id": "compartilhadas/cubo-doce-1", "versao": "v1"}


def nada(_s):
    return None


def mp3_valido(dados):
    return dados[:3] in (b"ID3", b"\xff\xfb", b"\xff\xf3")


class RelogioMonotonico:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def ate(condicao, limite_s=10.0):
    fim = time.monotonic() + limite_s
    while not condicao():
        assert time.monotonic() < fim, "a condição não chegou"
        time.sleep(0.01)


def travar_fala(desenhista):
    """A fala do desenhista fica presa até o evento devolvido ser ligado (com teto de segurança)."""
    solta = threading.Event()
    original = desenhista.falar

    def presa(*args, **kwargs):
        solta.wait(10)
        return original(*args, **kwargs)
    desenhista.falar = presa
    return solta


def test_fala_pelo_falar_do_motor_e_devolve_mp3(motor, desenhista_falso, root):
    omni = OmniDoMotor(motor, Executor(motor, root))
    assert mp3_valido(omni.falar(VOZ, "cubo", "Oi gente.", 0, nada))
    f = desenhista_falso.falas[0]
    assert (f["voz_id"], f["cliente"], f["versao"], f["semente"]) == ("compartilhadas/cubo-doce-1", "cubo", "v1", 0)


def test_lista_a_biblioteca_e_fora_do_ar_e_indisponivel(motor, desenhista_falso, root):
    omni = OmniDoMotor(motor, Executor(motor, root))
    assert [v["voz_id"] for v in omni.listar()] == ["compartilhadas/cubo-doce-1", "ornamentare/voz-orna"]
    desenhista_falso.erro = DesenhistaIndisponivel("fora")
    for chamada in (omni.listar, lambda: omni.falar(VOZ, "cubo", "Oi.", 0, nada)):
        with pytest.raises(ErroDeJob) as e:
            chamada()
        assert e.value.codigo == "OMNIVOICE_INDISPONIVEL"


def test_versao_que_sumiu_e_voz_invalida(motor, desenhista_falso, root):
    ex = Executor(motor, root)
    with pytest.raises(ErroDeJob) as e:
        OmniDoMotor(motor, ex).falar({**VOZ, "versao": "v9"}, "cubo", "Oi.", 0, nada)
    assert e.value.codigo == "VOZ_INVALIDA" and desenhista_falso.falas == [] and not ex.ocupado


def test_espera_a_vaga_do_motor(motor, desenhista_falso, root):
    ex = Executor(motor, root)
    reserva = ex.reservar()
    reserva.__enter__()
    esperas = []

    def esperar(s):
        esperas.append(s)
        reserva.__exit__(None, None, None)
    assert mp3_valido(OmniDoMotor(motor, ex).falar(VOZ, "cubo", "Oi.", 0, esperar))
    assert esperas == [modulo.INTERVALO_VAGA_S] and not ex.ocupado


def test_vaga_que_nao_abre_vira_voz_ocupada(motor, desenhista_falso, root, monkeypatch):
    monkeypatch.setattr(modulo, "ESPERA_VAGA_S", 0)
    ex = Executor(motor, root)
    with ex.reservar():
        with pytest.raises(ErroDeJob) as e:
            OmniDoMotor(motor, ex).falar(VOZ, "cubo", "Oi.", 0, nada)
    assert e.value.codigo == "VOZ_OCUPADA" and desenhista_falso.falas == []


def test_espera_a_vaga_com_repeticao_ate_o_limite(motor, desenhista_falso, root):
    relogio = RelogioMonotonico()
    esperas = []

    def esperar(s):
        esperas.append(s)
        relogio.t += s
    ex = Executor(motor, root)
    with ex.reservar():
        with pytest.raises(ErroDeJob) as e:
            OmniDoMotor(motor, ex, relogio=relogio).falar(VOZ, "cubo", "Oi.", 0, esperar)
    assert e.value.codigo == "VOZ_OCUPADA" and desenhista_falso.falas == []
    assert esperas == [modulo.INTERVALO_VAGA_S] * int(modulo.ESPERA_VAGA_S / modulo.INTERVALO_VAGA_S)


def test_parada_durante_a_espera_da_vaga_chega_como_parada(motor, desenhista_falso, root, tmp_path, mp3s):
    nar = Narracao(ElevenFalso(mp3s), tmp_path / "narracao", Relogio())
    esperas = []

    def esperar(s):  # parar() acontece enquanto a fala espera a vaga
        esperas.append(s)
        nar.parar()
        nar._esperar(s)
    ex = Executor(motor, root)
    with ex.reservar():
        with pytest.raises(_Parada) as e:
            OmniDoMotor(motor, ex).falar(VOZ, "cubo", "Oi.", 0, esperar)
    assert type(e.value) is _Parada and len(esperas) == 1 and desenhista_falso.falas == []


def test_fala_travada_estoura_e_a_vaga_so_abre_quando_ela_acaba(motor, desenhista_falso, root):
    solta = travar_fala(desenhista_falso)
    ex = Executor(motor, root)
    with pytest.raises(ErroDeJob) as e:
        OmniDoMotor(motor, ex, limite_fala_s=0.05).falar(VOZ, "cubo", "Oi.", 0, nada)
    assert e.value.codigo == "OMNIVOICE_INDISPONIVEL"
    assert ex.ocupado  # a fala presa ainda usa a GPU: nenhum job entra junto
    solta.set()
    ate(lambda: not ex.ocupado)


def test_narracao_com_a_omnivoice_do_motor(motor, desenhista_falso, root, tmp_path, mp3s):
    nar = Narracao(ElevenFalso(mp3s), tmp_path / "narracao", Relogio())
    nar.ligar_omni(OmniDoMotor(motor, Executor(motor, root)))
    voz = "omnivoice:compartilhadas/cubo-doce-1"
    assert voz in [v["voz"] for v in nar.vozes("cubo")["vozes"]]
    assert "omnivoice:ornamentare/voz-orna" not in [v["voz"] for v in nar.vozes("cubo")["vozes"]]
    est = nar.estimar("p1", [Cena(id="c1", texto="Oi gente.")], voz=voz)
    assert nar.gerar("p1", est["orcamento"], 120)["situacao"] == "pronto"
    [c] = nar.pacote("p1", est["orcamento"])
    assert c["palavras"] is None and mp3_valido(c["mp3"])
    assert desenhista_falso.falas[0]["cliente"] == "cubo"


def test_narracao_com_fala_travada_falha_e_se_retoma(motor, desenhista_falso, root, tmp_path, mp3s):
    solta = travar_fala(desenhista_falso)
    ex = Executor(motor, root)
    nar = Narracao(ElevenFalso(mp3s), tmp_path / "narracao", Relogio())
    omni = OmniDoMotor(motor, ex, limite_fala_s=0.05)
    nar.ligar_omni(omni)
    est = nar.estimar("p1", [Cena(id="c1", texto="Oi gente.")], voz="omnivoice:compartilhadas/cubo-doce-1")
    with pytest.raises(ErroDeJob) as e:
        nar.gerar("p1", est["orcamento"], 120)
    assert e.value.codigo == "OMNIVOICE_INDISPONIVEL"
    orc = nar._abrir("cubo", "p1", est["orcamento"])
    assert orc["estado"] == "falhou" and [p["estado"] for p in orc["pedidos"]] == ["a_enviar"]
    solta.set()
    ate(lambda: not ex.ocupado)
    omni._limite_fala_s = 30  # a fala de verdade (ffmpeg) passa de 0,05 s
    assert nar.gerar("p1", est["orcamento"], 120)["situacao"] == "pronto"
