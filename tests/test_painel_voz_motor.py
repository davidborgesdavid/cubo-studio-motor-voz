"""Jobs leves do motor de voz para as telas (listar-vozes, pronuncia) e o catálogo com 10 min de cache."""
import json

import pytest

from studio_api.erros import ApiErro
from studio_api.painel.voz_motor import CatalogoMotor, LeveDoMotor, MotorDeVozFora


class Relogio:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def dormir(self, s):
        self.t += s


def _leve(tmp_path, estados, saida=None, erro_criar=None):
    relogio = Relogio()
    pedidos = []

    def criar(capacidade, parametros):
        if erro_criar:
            raise erro_criar
        pedidos.append((capacidade, parametros))
        pasta = tmp_path / "trabalho" / "j1" / "saida"
        pasta.mkdir(parents=True, exist_ok=True)
        if saida is not None:
            (pasta / "vozes.json").write_text(json.dumps(saida))
        return {"id": "j1"}

    fila = list(estados)

    def ler(job_id):
        return fila.pop(0) if len(fila) > 1 else fila[0]

    return LeveDoMotor(tmp_path, criar, ler, dormir=relogio.dormir, relogio=relogio, espera_s=2), pedidos


def test_espera_concluir_e_le_o_json(tmp_path):
    leve, pedidos = _leve(tmp_path, [{"status": "na_fila"}, {"status": "rodando"}, {"status": "concluido"}],
                          saida={"vozes": [{"nome": "A"}]})
    assert leve.rodar("listar-vozes", {"cliente": "orna"}, "vozes.json") == {"vozes": [{"nome": "A"}]}
    assert pedidos == [("listar-vozes", {"cliente": "orna"})]


@pytest.mark.parametrize("estados,erro_criar,trecho", [
    ([{"status": "erro", "erro": {"codigo": "X", "mensagem": "quebrou"}}], None, "quebrou"),
    ([{"status": "rodando"}], None, "a tempo"),
    ([{"status": "concluido"}], ApiErro(503, "MOTOR_INDISPONIVEL", "motor fora"), "motor fora"),
])
def test_falhas_viram_motor_fora(tmp_path, estados, erro_criar, trecho):
    leve, _ = _leve(tmp_path, estados, saida={"vozes": []}, erro_criar=erro_criar)
    with pytest.raises(MotorDeVozFora) as fora:
        leve.rodar("listar-vozes", {}, "vozes.json")
    assert trecho in str(fora.value)


class LeveFalso:
    def __init__(self):
        self.chamadas = []
        self.fora = False

    def rodar(self, capacidade, parametros, arquivo):
        self.chamadas.append(parametros)
        if self.fora:
            raise MotorDeVozFora("ocupado")
        return {"vozes": [{"nome": f"v{len(self.chamadas)}"}]}


def test_catalogo_guarda_por_dono_e_avisa_quando_o_motor_cai():
    leve, relogio = LeveFalso(), Relogio()
    cat = CatalogoMotor(leve, relogio=relogio)
    assert cat.ler("orna") == ({"vozes": [{"nome": "v1"}]}, None)
    assert cat.ler("orna")[0] == {"vozes": [{"nome": "v1"}]} and len(leve.chamadas) == 1
    assert cat.ler(None)[0] == {"vozes": [{"nome": "v2"}]} and leve.chamadas[-1] == {}
    relogio.t = 601
    leve.fora = True
    dados, aviso = cat.ler("orna")
    assert dados == {"vozes": [{"nome": "v1"}]} and "última lista guardada" in aviso
    assert cat.ler("zeta") == (None, "motor de voz fora do ar: ocupado")
