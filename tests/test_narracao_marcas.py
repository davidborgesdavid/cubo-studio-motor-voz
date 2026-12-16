"""Narração por marca, voz por cena, OmniVoice e cadastro de voz. Nada aqui fala com a ElevenLabs."""
import json
import os
from pathlib import Path

import pytest

from motor import narracao as modulo
from motor.narracao import Narracao
from motor.narracao_texto import Cena
from motor.narracao_vozes import ELVIS
from tests.test_narracao import (C1, C2, C3, ESPERA, INCERTA, ROTEIRO, TODAS, ElevenFalso, Relogio,  # noqa: F401
                                 mp3s, recusa, sem_espera)
from tests.test_narracao_vozes import BIBLIOTECA, JORNAL_OMNI, JORNALISTA

ELVIS_ID = ("zNEsdgTUa3ndwKry8Xcq", "eleven_v3")
DESCONHECIDA = "NaoExiste12345678901"


class ElevenVarias(ElevenFalso):
    """Aceita qualquer voz e anota qual falou; confere o voice_id como a ElevenLabs."""

    def __init__(self, mp3s):
        super().__init__(mp3s)
        self.vozes_usadas = []

    def falar(self, texto, voz_id, modelo):
        self.vozes_usadas.append((voz_id, modelo))
        self.faladas.append(texto)
        acao = self.roteiro.pop(0) if self.roteiro else None
        if acao is not None:
            raise acao
        return self.fala(texto, len(texto), f"h{len(self.faladas)}")

    def conferir_voz(self, voz_id):
        return voz_id != DESCONHECIDA


@pytest.fixture
def eleven(mp3s):
    return ElevenVarias(mp3s)


@pytest.fixture
def pasta(tmp_path):
    return tmp_path / "narracao"


@pytest.fixture
def nar(eleven, pasta):
    n = Narracao(eleven, pasta, Relogio())
    (pasta / "vozes.json").write_text(json.dumps({"vozes": [dict(ELVIS), JORNALISTA]}))
    return n


def fazer(nar, cenas=TODAS, projeto="p1", cliente="cubo", **kw):
    orc = nar.estimar(projeto, cenas, cliente=cliente, **kw)["orcamento"]
    return orc, nar.gerar(projeto, orc, ESPERA, cliente=cliente)


# --- marca ----------------------------------------------------------------------------------------------------------

def test_mesmo_projeto_em_duas_marcas_nao_se_mistura(nar, eleven):
    a, _ = fazer(nar)
    b = nar.estimar("p1", TODAS, cliente="prospecta")
    # o texto que o Cubo já pagou, na mesma voz, serve à Prospecta sem gasto novo
    assert b["creditos_max"] == 0 and all(c["situacao"] == "guardada" for c in b["cenas"])
    assert b["gasto_no_projeto"] == 0
    recusa("ORCAMENTO_INVALIDO", nar.gerar, "p1", a, ESPERA, cliente="prospecta")
    recusa("ORCAMENTO_INVALIDO", nar.pacote, "p1", b["orcamento"])
    r = nar.gerar("p1", b["orcamento"], ESPERA, cliente="prospecta")
    assert r["situacao"] == "pronto" and r["gasto_no_projeto"] == 0 and len(eleven.faladas) == 1
    assert nar.conta("p1")["gasto_no_projeto"] == len(ROTEIRO)
    assert nar.conta("p1", cliente="prospecta")["gasto_no_projeto"] == 0


def test_gasto_de_outra_marca_fica_na_pasta_dela(nar, pasta):
    fazer(nar)
    fazer(nar, [Cena(id="c9", texto="Só da Prospecta.")], cliente="prospecta")
    assert (pasta / "gastos" / "p1.jsonl").is_file()
    assert (pasta / "gastos" / "prospecta" / "p1.jsonl").is_file()
    assert nar.conta("p1", cliente="prospecta")["gasto_no_projeto"] == len("Só da Prospecta.")
    assert nar.conta("p1")["gasto_no_projeto"] == len(ROTEIRO)
    chave = modulo._chave(*ELVIS_ID, "Só da Prospecta.")
    ind = json.loads((pasta / "vozes" / chave / "indice.json").read_text())
    assert list(ind["projetos"]) == ["prospecta/p1/c9"]
    assert "h2" in nar._ids_usados()  # o histórico da Prospecta conta como já usado


def test_orcamento_de_antes_da_marca_vale_como_cubo(nar, eleven, pasta):
    orc, _ = fazer(nar)
    caminho = pasta / "orcamentos" / f"{orc}.json"
    antigo = json.loads(caminho.read_text())
    antigo.pop("cliente")
    caminho.write_text(json.dumps(antigo))
    assert [c["id"] for c in nar.pacote("p1", orc)] == ["c1", "c2", "c3"]
    recusa("ORCAMENTO_INVALIDO", nar.pacote, "p1", orc, cliente="prospecta")
    assert nar.estimar("p1", TODAS)["creditos_max"] == 0 and len(eleven.faladas) == 1
    assert nar.conta("p1")["gasto_no_projeto"] == len(ROTEIRO)


@pytest.mark.parametrize("marca", ["Maiuscula", "vozes", "", "a/b"])
def test_marca_invalida(nar, marca):
    recusa("ENTRADA_INVALIDA", nar.estimar, "p1", TODAS, cliente=marca)
    recusa("ENTRADA_INVALIDA", nar.conta, "p1", cliente=marca)


def test_orcamento_com_marca_invalida_e_isolado(nar, pasta):
    orc, _ = fazer(nar)
    caminho = pasta / "orcamentos" / f"{orc}.json"
    estragado = json.loads(caminho.read_text())
    estragado["cliente"] = "../x"
    caminho.write_text(json.dumps(estragado))
    recusa("ORCAMENTO_INVALIDO", nar.pacote, "p1", orc)
    assert not caminho.exists() and caminho.with_name(caminho.name + ".ruim").exists()


def test_subpasta_de_marca_sem_leitura_falha_fechado(nar, pasta, monkeypatch):
    """Não dá para ler gastos/prospecta: os ids dela não podem sumir em silêncio (pagaria de novo uma voz achada)."""
    fazer(nar, [Cena(id="c9", texto="Só da Prospecta.")], cliente="prospecta")
    alvo = pasta / "gastos" / "prospecta"
    real_stat, real_listar = os.stat, os.listdir

    def stat(p, *a, **k):
        if Path(p) == alvo:
            raise PermissionError("x")
        return real_stat(p, *a, **k)

    def listar(p="."):
        if Path(p) == alvo:
            raise PermissionError("x")
        return real_listar(p)

    with monkeypatch.context() as m:
        m.setattr(modulo.os, "stat", stat)
        m.setattr(modulo.os, "listdir", listar)
        recusa("NARRACAO_FALHOU", nar._ids_usados)
    assert "h1" in nar._ids_usados()


# --- voz do cadastro -----------------------------------------------------------------------------------------------

def test_vozes_json_nasce_com_a_elvis(eleven, tmp_path):
    p = tmp_path / "nova"
    Narracao(eleven, p, Relogio())
    assert json.loads((p / "vozes.json").read_text())["vozes"] == [ELVIS]


def test_voz_de_outra_marca_e_recusada_com_a_lista(nar, eleven):
    assert recusa("VOZ_INVALIDA", nar.estimar, "p1", TODAS, voz="jornalista-eleven").vozes == ["elvis"]
    cenas = [Cena(id="c1", texto=C1, voz="jornalista-eleven")]
    assert recusa("VOZ_INVALIDA", nar.estimar, "p1", cenas).vozes == ["elvis"]
    assert nar.estimar("p1", cenas, cliente="prospecta")["creditos_max"] == len(C1)
    assert eleven.faladas == []


def test_voz_por_cena_vence_a_do_projeto_e_nao_junta_vozes_numa_tomada(nar, eleven):
    cenas = [TODAS[0], Cena(id="c2", texto=C2, voz="jornalista-eleven"), TODAS[2]]
    est = nar.estimar("p1", cenas, cliente="prospecta")
    assert est["pedidos"] == 3 and est["creditos_max"] == len(C1) + len(C2) + len(C3)
    assert [(c["id"], c["voz"], c["motor"]) for c in est["cenas"]] == [
        ("c1", "elvis", "elevenlabs"), ("c2", "jornalista-eleven", "elevenlabs"), ("c3", "elvis", "elevenlabs")]
    r = nar.gerar("p1", est["orcamento"], ESPERA, cliente="prospecta")
    assert r["situacao"] == "pronto"
    assert eleven.vozes_usadas == [ELVIS_ID, ("JornalistaVoz1234567", "eleven_v3"), ELVIS_ID]
    assert eleven.faladas == [C1, C2, C3]


def test_uma_voz_no_roteiro_inteiro_continua_numa_tomada(nar, eleven):
    est = nar.estimar("p1", TODAS, voz="jornalista-eleven", cliente="prospecta")
    assert est["pedidos"] == 1
    nar.gerar("p1", est["orcamento"], ESPERA, cliente="prospecta")
    assert eleven.vozes_usadas == [("JornalistaVoz1234567", "eleven_v3")] and eleven.faladas == [ROTEIRO]


def test_orcamento_sem_voz_nas_cenas_continua_valendo(nar, eleven, pasta):
    orc, _ = fazer(nar)
    caminho = pasta / "orcamentos" / f"{orc}.json"
    antigo = json.loads(caminho.read_text())
    antigo.pop("cliente")
    for c in antigo["cenas"]:
        for k in ("voz", "motor", "voz_id", "modelo"):
            c.pop(k)
    caminho.write_text(json.dumps(antigo))
    assert [c["id"] for c in nar.pacote("p1", orc)] == ["c1", "c2", "c3"]
    assert nar.estimar("p1", TODAS)["creditos_max"] == 0 and len(eleven.faladas) == 1


def test_lista_de_vozes_por_marca(nar):
    assert nar.vozes("prospecta") == {"vozes": [
        {"voz": "elvis", "nome": "Elvis", "motor": "elevenlabs", "dono": "compartilhadas"},
        {"voz": "jornalista-eleven", "nome": "Jornalista (ElevenLabs)", "motor": "elevenlabs", "dono": "prospecta"}]}
    assert [v["voz"] for v in nar.vozes("cubo")["vozes"]] == ["elvis"]
    assert [v["voz"] for v in nar.vozes(None)["vozes"]] == ["elvis"]
    recusa("ENTRADA_INVALIDA", nar.vozes, "Maiuscula")
