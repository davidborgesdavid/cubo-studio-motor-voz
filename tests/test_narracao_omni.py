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
from motor.voz import MotorVoz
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
    nar.ligar_omni(OmniDoMotor(motor, ex, limite_fala_s=0.05))
    est = nar.estimar("p1", [Cena(id="c1", texto="Oi gente.")], voz="omnivoice:compartilhadas/cubo-doce-1")
    with pytest.raises(ErroDeJob) as e:
        nar.gerar("p1", est["orcamento"], 120)
    assert e.value.codigo == "OMNIVOICE_INDISPONIVEL"
    orc = nar._abrir("cubo", "p1", est["orcamento"])
    assert orc["estado"] == "falhou" and [p["estado"] for p in orc["pedidos"]] == ["a_enviar"]
    solta.set()
    ate(lambda: not ex.ocupado)
    nar.ligar_omni(OmniDoMotor(motor, ex))  # limite normal: a fala de verdade (ffmpeg) passa de 0,05 s
    assert nar.gerar("p1", est["orcamento"], 120)["situacao"] == "pronto"


# --- correções da revisão --------------------------------------------------------------------------------------------

def test_fala_leva_ao_desenhista_o_limite_restante(motor, desenhista_falso, root):
    ex = Executor(motor, root)
    OmniDoMotor(motor, ex, limite_fala_s=300).falar(VOZ, "cubo", "Oi.", 0, nada)
    OmniDoMotor(motor, ex, limite_fala_s=10).falar(VOZ, "cubo", "Oi.", 0, nada)
    [primeira, segunda] = [f["timeout_s"] for f in desenhista_falso.falas]
    assert 290 < primeira <= 300 and segunda == modulo.TIMEOUT_MINIMO_S == 60


def test_prazo_vencido_nao_fala_o_proximo_trecho(cliente_falso, desenhista_falso, root):
    relogio = RelogioMonotonico()
    original = desenhista_falso.falar

    def demorada(*args, **kwargs):  # cada trecho leva 100 s no relógio do motor
        relogio.t += 100
        return original(*args, **kwargs)
    desenhista_falso.falar = demorada
    m = MotorVoz(cliente_falso, timeout_s=30, intervalo_s=0.01, desenhista=desenhista_falso, relogio=relogio)
    with pytest.raises(ErroDeJob) as e:
        OmniDoMotor(m, Executor(m, root), limite_fala_s=150).falar(VOZ, "cubo", "Um. [pausa] Dois. [pausa] Tres.",
                                                                   0, nada)
    assert e.value.codigo == "OMNIVOICE_INDISPONIVEL"
    assert [f["timeout_s"] for f in desenhista_falso.falas] == [150, 60]


def test_fala_a_voz_exata_do_orcamento_mesmo_com_nome_repetido(motor, desenhista_falso, root):
    desenhista_falso.vozes.append({"nome": "Cubo Doce 1", "idioma": "pt", "descricao": "a da marca",
                                   "cliente": "cubo", "voz_id": "cubo/cubo-doce-1", "origem": "clonada",
                                   "ativa": "v1", "versoes": 1})
    OmniDoMotor(motor, Executor(motor, root)).falar(VOZ, "cubo", "Oi.", 0, nada)
    assert desenhista_falso.falas[0]["voz_id"] == "compartilhadas/cubo-doce-1"


@pytest.mark.parametrize("versao", ["v1", None])
def test_voz_que_sumiu_nunca_cai_no_voicebox(motor, cliente_falso, desenhista_falso, root, versao):
    cliente_falso.perfis["p-doce"] = {"id": "p-doce", "name": "Cubo Doce 1", "language": "pt", "voice_type": "cloned",
                                      "default_engine": "qwen", "sample_count": 1, "description": None}
    desenhista_falso.vozes = [v for v in desenhista_falso.vozes if v["voz_id"] != VOZ["voz_id"]]
    with pytest.raises(ErroDeJob) as e:
        OmniDoMotor(motor, Executor(motor, root)).falar({**VOZ, "versao": versao}, "cubo", "Oi.", 0, nada)
    assert e.value.codigo == "VOZ_INVALIDA"
    assert cliente_falso.pedidos == [] and desenhista_falso.falas == []


def test_voz_de_outra_marca_pelo_id_e_invalida(motor, desenhista_falso, root):
    voz = {"nome": "Voz Orna", "voz_id": "ornamentare/voz-orna", "versao": "v1"}
    with pytest.raises(ErroDeJob) as e:
        OmniDoMotor(motor, Executor(motor, root)).falar(voz, "cubo", "Oi.", 0, nada)
    assert e.value.codigo == "VOZ_INVALIDA" and desenhista_falso.falas == []


def test_parada_durante_a_fala_chega_como_parada_e_a_vaga_segue_com_a_fala(motor, desenhista_falso, root, tmp_path,
                                                                           mp3s, monkeypatch):
    monkeypatch.setattr(modulo, "PASSO_FALA_S", 0.01)
    solta = travar_fala(desenhista_falso)
    nar = Narracao(ElevenFalso(mp3s), tmp_path / "narracao", Relogio())
    esperas = []

    def esperar(s):
        esperas.append(s)
        nar.parar()
        nar._esperar(s)
    ex = Executor(motor, root)
    with pytest.raises(_Parada) as e:
        OmniDoMotor(motor, ex).falar(VOZ, "cubo", "Oi.", 0, esperar)
    assert type(e.value) is _Parada and esperas == [0]
    assert ex.ocupado  # a fala presa ainda usa a GPU
    solta.set()
    ate(lambda: not ex.ocupado)


def test_erro_qualquer_na_fala_vira_indisponivel(motor, root, monkeypatch):
    def quebra(job, progresso, **_):
        raise OSError("disco")
    monkeypatch.setattr(motor, "processar", quebra)
    ex = Executor(motor, root)
    with pytest.raises(ErroDeJob) as e:
        OmniDoMotor(motor, ex).falar(VOZ, "cubo", "Oi.", 0, nada)
    assert e.value.codigo == "OMNIVOICE_INDISPONIVEL" and not ex.ocupado


@pytest.mark.parametrize("valor, esperado", [(None, None), ("120", 120.0), ("abc", None), ("0", None), ("-5", None),
                                             ("nan", None), ("inf", None)])
def test_limite_do_ambiente(valor, esperado, caplog):
    env = {} if valor is None else {"NARRACAO_OMNI_LIMITE_S": valor}
    assert modulo.limite_do_ambiente(env) == (modulo.LIMITE_FALA_S if esperado is None else esperado)
    assert ("NARRACAO_OMNI_LIMITE_S" in caplog.text) == (valor is not None and esperado is None)


@pytest.mark.parametrize("campo,grupo,pode", [("ornamentare", "compartilhadas", True),
                                              ("compartilhadas", "ornamentare", False)])
def test_dono_pelo_grupo_igual_na_narracao_e_no_motor(motor, desenhista_falso, root, campo, grupo, pode):
    """Biblioteca com o campo `cliente` divergente do grupo do voz_id: o estimar (narração) e a fala (motor) decidem
    pela mesma regra, o grupo, e nunca divergem."""
    from motor.narracao_vozes import da_biblioteca, permitida
    v = {"nome": "Diverge", "idioma": "pt", "descricao": "", "cliente": campo, "voz_id": f"{grupo}/diverge",
         "origem": "clonada", "ativa": "v1", "versoes": 1}
    desenhista_falso.vozes.append(v)
    assert permitida(da_biblioteca(v), "cubo") is pode
    voz = {"nome": "Diverge", "voz_id": v["voz_id"], "versao": "v1"}
    if pode:
        assert mp3_valido(OmniDoMotor(motor, Executor(motor, root)).falar(voz, "cubo", "Oi.", 0, nada))
        assert desenhista_falso.falas[-1]["voz_id"] == v["voz_id"]
    else:
        with pytest.raises(ErroDeJob) as e:
            OmniDoMotor(motor, Executor(motor, root)).falar(voz, "cubo", "Oi.", 0, nada)
        assert e.value.codigo == "VOZ_INVALIDA" and desenhista_falso.falas == []
