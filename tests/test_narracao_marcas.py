"""Narração por marca, voz por cena, OmniVoice e cadastro de voz. Nada aqui fala com a ElevenLabs."""
import json
import os
from pathlib import Path

import pytest

from motor import narracao as modulo
from motor.base import ErroDeJob
from motor.eleven import ErroEleven
from motor.narracao import Narracao
from motor.narracao_texto import Cena
from motor.narracao_vozes import AVISO_OMNIVOICE, ELVIS, FRASE_AMOSTRA
from tests.test_narracao import (C1, C2, C3, ESPERA, INCERTA, ROTEIRO, TODAS, ElevenFalso, Queda,  # noqa: F401
                                 Relogio, mp3s, recusa, sem_espera)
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


@pytest.mark.parametrize("campo, valor", [("voz_id", 7), ("modelo", None), ("motor", ["x"]), ("voz", 1)])
def test_orcamento_com_voz_da_cena_corrompida_e_isolado(nar, pasta, campo, valor):
    orc, _ = fazer(nar)
    caminho = pasta / "orcamentos" / f"{orc}.json"
    estragado = json.loads(caminho.read_text())
    estragado["cenas"][1][campo] = valor
    caminho.write_text(json.dumps(estragado))
    recusa("ORCAMENTO_INVALIDO", nar.pacote, "p1", orc)
    assert not caminho.exists() and caminho.with_name(caminho.name + ".ruim").exists()


# --- OmniVoice -------------------------------------------------------------------------------------------------------

class OmniFalso:
    def __init__(self, mp3s):
        self.mp3s, self.falas, self.erro, self.leituras = mp3s, [], None, 0
        self.vozes = [dict(v) for v in BIBLIOTECA]

    def listar(self):
        self.leituras += 1
        if self.erro is not None:
            raise self.erro
        return [dict(v) for v in self.vozes]

    def falar(self, voz, cliente, texto, semente, esperar):
        self.falas.append({"voz": voz, "cliente": cliente, "texto": texto, "semente": semente})
        return self.mp3s(50 + len(self.falas))


@pytest.fixture
def omni(mp3s):
    return OmniFalso(mp3s)


@pytest.fixture
def com_omni(nar, omni):
    nar.ligar_omni(omni)
    return nar


def test_cena_omnivoice_nao_custa_e_sai_sem_tempos(com_omni, eleven, omni):
    cenas = [TODAS[0], Cena(id="c2", texto=C2, voz=JORNAL_OMNI)]
    est = com_omni.estimar("p1", cenas, cliente="prospecta")
    assert est["creditos_max"] == len(C1) and est["pedidos"] == 2
    c2 = est["cenas"][1]
    assert (c2["motor"], c2["voz"], c2["creditos_max"]) == ("omnivoice", JORNAL_OMNI, 0)
    assert c2["duracao_estimada_s"] > 0
    assert AVISO_OMNIVOICE in est["avisos"]
    r = com_omni.gerar("p1", est["orcamento"], ESPERA, cliente="prospecta")
    assert r["situacao"] == "pronto" and r["gasto"] == len(C1)
    assert eleven.faladas == [C1]
    assert omni.falas == [{"voz": {"nome": "Prospecta - Jornalista", "voz_id": "compartilhadas/prospecta-jornalista",
                                   "versao": "v1"}, "cliente": "prospecta", "texto": C2, "semente": 0}]
    pac = {c["id"]: c for c in com_omni.pacote("p1", est["orcamento"], cliente="prospecta")}
    assert pac["c2"]["palavras"] is None and pac["c2"]["dur"] > 0 and pac["c2"]["mp3"]
    assert pac["c1"]["palavras"]
    assert set(pac["c2"]) == {"id", "dur", "texto", "palavras", "arquivo", "mp3"}


def test_projeto_todo_omnivoice_nao_le_saldo(com_omni, eleven, omni):
    est = com_omni.estimar("p1", TODAS, voz=JORNAL_OMNI, cliente="prospecta")
    assert est["creditos_max"] == 0 and est["saldo"] is None and eleven.leituras_saldo == 0
    assert est["pedidos"] == 3
    r = com_omni.gerar("p1", est["orcamento"], ESPERA, cliente="prospecta")
    assert r["situacao"] == "pronto" and r["gasto"] == 0 and eleven.faladas == []
    assert [f["texto"] for f in omni.falas] == [C1, C2, C3]


def test_omnivoice_guardada_nao_fala_de_novo_e_refazer_troca_a_semente(com_omni, omni):
    cenas = [Cena(id="c1", texto=C1, voz=JORNAL_OMNI)]
    orc, _ = fazer(com_omni, cenas, cliente="prospecta")
    antes = com_omni.pacote("p1", orc, cliente="prospecta")[0]["mp3"]
    est = com_omni.estimar("p1", cenas, cliente="prospecta")
    assert est["cenas"][0]["situacao"] == "guardada" and est["pedidos"] == 0
    com_omni.gerar("p1", est["orcamento"], ESPERA, cliente="prospecta")
    assert len(omni.falas) == 1
    orc2, _ = fazer(com_omni, cenas, cliente="prospecta", refazer=["c1"])
    assert [f["semente"] for f in omni.falas] == [0, 1]
    assert com_omni.pacote("p1", orc2, cliente="prospecta")[0]["mp3"] != antes


def test_omnivoice_de_outra_marca_e_recusada(com_omni):
    e = recusa("VOZ_INVALIDA", com_omni.estimar, "p1", TODAS, voz="omnivoice:ornamentare/voz-orna")
    assert e.vozes == ["elvis", JORNAL_OMNI]


def test_omnivoice_fora_do_ar_no_estimar(com_omni, omni):
    omni.erro = ErroDeJob("OMNIVOICE_INDISPONIVEL", "fora")
    recusa("OMNIVOICE_INDISPONIVEL", com_omni.estimar, "p1", TODAS, voz=JORNAL_OMNI)
    assert com_omni.estimar("p1", TODAS)["creditos_max"] == len(ROTEIRO)
    assert com_omni.vozes("cubo") == {"vozes": [{"voz": "elvis", "nome": "Elvis", "motor": "elevenlabs",
                                                 "dono": "compartilhadas"}],
                                      "aviso": "As vozes OmniVoice não responderam agora; a lista mostra só as da "
                                               "ElevenLabs."}


def test_voz_omnivoice_saiu_da_biblioteca_antes_do_gerar(com_omni, omni):
    est = com_omni.estimar("p1", TODAS, voz=JORNAL_OMNI, cliente="prospecta")
    omni.vozes = []
    e = recusa("VOZ_INVALIDA", com_omni.gerar, "p1", est["orcamento"], ESPERA, cliente="prospecta")
    assert omni.falas == [] and "c1" not in e.mensagem  # o id da cena veio do pedido: não volta


def test_sem_omnivoice_ligada_a_voz_e_invalida(nar):
    assert recusa("VOZ_INVALIDA", nar.estimar, "p1", TODAS, voz=JORNAL_OMNI).vozes == ["elvis"]


@pytest.mark.parametrize("campo, valor", [("omni_id", 3), ("versao", None)])
def test_orcamento_omnivoice_com_referencia_corrompida_e_isolado(com_omni, pasta, campo, valor):
    orc, _ = fazer(com_omni, [Cena(id="c1", texto=C1, voz=JORNAL_OMNI)], cliente="prospecta")
    caminho = pasta / "orcamentos" / f"{orc}.json"
    estragado = json.loads(caminho.read_text())
    estragado["cenas"][0][campo] = valor
    caminho.write_text(json.dumps(estragado))
    recusa("ORCAMENTO_INVALIDO", com_omni.pacote, "p1", orc, cliente="prospecta")
    assert not caminho.exists() and caminho.with_name(caminho.name + ".ruim").exists()


def test_gerar_omnivoice_le_a_biblioteca_uma_vez(com_omni, omni):
    est = com_omni.estimar("p1", TODAS, voz=JORNAL_OMNI, cliente="prospecta")
    antes = omni.leituras
    r = com_omni.gerar("p1", est["orcamento"], ESPERA, cliente="prospecta")
    assert r["situacao"] == "pronto" and len(omni.falas) == 3 and omni.leituras - antes == 1


def test_gerar_omnivoice_dono_pelo_grupo_e_sem_nome(com_omni, omni):
    """No gerar vale a mesma regra do estimar: o dono vem do grupo do voz_id, não do campo `cliente`; sem nome, o id."""
    est = com_omni.estimar("p1", [Cena(id="c1", texto=C1, voz=JORNAL_OMNI)], cliente="prospecta")
    omni.vozes = [{"cliente": "ornamentare", "voz_id": "compartilhadas/prospecta-jornalista", "ativa": "v1"}]
    r = com_omni.gerar("p1", est["orcamento"], ESPERA, cliente="prospecta")
    assert r["situacao"] == "pronto"
    assert omni.falas[0]["voz"] == {"nome": "compartilhadas/prospecta-jornalista",
                                    "voz_id": "compartilhadas/prospecta-jornalista", "versao": "v1"}


def test_gerar_omnivoice_de_outra_marca_nao_serve(com_omni, omni, pasta):
    """Orçamento que aponta para a voz de outra marca (mesmo que a biblioteca diga `compartilhadas`) é recusado."""
    est = com_omni.estimar("p1", [Cena(id="c1", texto=C1, voz=JORNAL_OMNI)], cliente="prospecta")
    caminho = pasta / "orcamentos" / f"{est['orcamento']}.json"
    orc = json.loads(caminho.read_text())
    orc["cenas"][0]["omni_id"] = "ornamentare/prospecta-jornalista"
    caminho.write_text(json.dumps(orc))
    omni.vozes = [{"nome": "Falsa", "cliente": "compartilhadas", "voz_id": "ornamentare/prospecta-jornalista",
                   "ativa": "v1"}]
    recusa("VOZ_INVALIDA", com_omni.gerar, "p1", est["orcamento"], ESPERA, cliente="prospecta")
    assert omni.falas == []


# --- cadastro de voz ElevenLabs --------------------------------------------------------------------------------------

def test_cadastrar_confere_grava_e_gera_a_amostra(nar, eleven, pasta):
    r = nar.cadastrar_voz("LocutorNovo123456789", "Locutor Novo", "prospecta")
    assert r == {"voz": "locutor-novo", "nome": "Locutor Novo", "motor": "elevenlabs", "dono": "prospecta",
                 "amostra_url": "narracao/amostras/locutor-novo.mp3", "creditos_amostra": len(FRASE_AMOSTRA)}
    assert eleven.faladas == [FRASE_AMOSTRA] and eleven.vozes_usadas == [("LocutorNovo123456789", "eleven_v3")]
    assert (pasta / "amostras" / "locutor-novo.mp3").stat().st_size > 0
    gasto = json.loads((pasta / "amostras" / "gastos.jsonl").read_text())
    assert (gasto["voz"], gasto["creditos"], gasto["historico_id"]) == ("locutor-novo", len(FRASE_AMOSTRA), "h1")
    assert "locutor-novo" in [v["voz"] for v in nar.vozes("prospecta")["vozes"]]
    assert "locutor-novo" not in [v["voz"] for v in nar.vozes("cubo")["vozes"]]
    de_novo = nar.cadastrar_voz("LocutorNovo123456789", "Locutor Novo", "prospecta")
    assert de_novo["creditos_amostra"] == 0 and len(eleven.faladas) == 1
    assert nar.conta("p1", cliente="prospecta")["gasto_no_projeto"] == 0  # amostra fora da conta dos projetos


def test_creditos_da_amostra_sao_os_da_elevenlabs(nar, eleven, pasta, monkeypatch):
    """O custo que a ElevenLabs informou na resposta, não o tamanho da frase; sem ele, o teto (estimado)."""
    real = eleven.fala
    monkeypatch.setattr(eleven, "fala", lambda texto, custo=None, hid=None: real(texto, 131, hid))
    assert nar.cadastrar_voz("LocutorNovo123456789", "Locutor Novo", "prospecta")["creditos_amostra"] == 131
    monkeypatch.setattr(eleven, "fala", lambda texto, custo=None, hid=None: real(texto, None, hid))
    assert nar.cadastrar_voz("OutroLocutor12345678", "Outro", "prospecta")["creditos_amostra"] == len(FRASE_AMOSTRA)
    linhas = [json.loads(x) for x in (pasta / "amostras" / "gastos.jsonl").read_text().splitlines()]
    assert [(g["creditos"], g["estimado"]) for g in linhas] == [(131, False), (len(FRASE_AMOSTRA), True)]


def test_amostra_que_falhou_fica_para_a_proxima(nar, eleven):
    eleven.roteiro = [INCERTA]
    recusa("VOZ_INCERTA", nar.cadastrar_voz, "LocutorNovo123456789", "Locutor Novo", "prospecta")
    assert "locutor-novo" in [v["voz"] for v in nar.vozes("prospecta")["vozes"]]
    r = nar.cadastrar_voz("LocutorNovo123456789", "Locutor Novo", "prospecta")
    assert r["creditos_amostra"] == len(FRASE_AMOSTRA) and len(eleven.faladas) == 2


def test_amostra_que_pode_ter_sido_cobrada_fica_anotada(nar, eleven, pasta):
    """Resposta perdida (pode ter cobrado): o teto fica anotado como incerto, para o gasto não sumir."""
    eleven.roteiro = [INCERTA]
    recusa("VOZ_INCERTA", nar.cadastrar_voz, "LocutorNovo123456789", "Locutor Novo", "prospecta")
    gasto = json.loads((pasta / "amostras" / "gastos.jsonl").read_text())
    assert (gasto["voz"], gasto["situacao"], gasto["creditos"], gasto["estimado"]) == (
        "locutor-novo", "incerto", len(FRASE_AMOSTRA), True)
    eleven.roteiro = [ErroEleven("VOZ_OCUPADA", "ocupada", "nao")]
    recusa("VOZ_OCUPADA", nar.cadastrar_voz, "LocutorNovo123456789", "Locutor Novo", "prospecta")
    assert len((pasta / "amostras" / "gastos.jsonl").read_text().splitlines()) == 1  # certeza de que não cobrou


def test_queda_entre_o_gasto_e_o_mp3_nao_perde_o_gasto(nar, eleven, pasta, monkeypatch):
    """Cada amostra paga deixa a sua linha de gasto, mesmo que o processo caia antes do mp3 chegar ao disco: o
    gasto vai primeiro, e a próxima tentativa (sem mp3) gera e anota de novo."""
    real = nar._cadastro._gravar_bytes

    def cai(caminho, dados):
        raise Queda()
    monkeypatch.setattr(nar._cadastro, "_gravar_bytes", cai)
    with pytest.raises(Queda):
        nar.cadastrar_voz("LocutorNovo123456789", "Locutor Novo", "prospecta")
    gastos = pasta / "amostras" / "gastos.jsonl"
    assert [json.loads(x)["historico_id"] for x in gastos.read_text().splitlines()] == ["h1"]
    assert not (pasta / "amostras" / "locutor-novo.mp3").exists()
    monkeypatch.setattr(nar._cadastro, "_gravar_bytes", real)
    r = nar.cadastrar_voz("LocutorNovo123456789", "Locutor Novo", "prospecta")
    assert r["creditos_amostra"] == len(FRASE_AMOSTRA) and len(eleven.faladas) == 2
    assert [json.loads(x)["historico_id"] for x in gastos.read_text().splitlines()] == ["h1", "h2"]


def test_voice_id_que_a_elevenlabs_nao_conhece(nar, eleven, pasta):
    antes = (pasta / "vozes.json").read_text()
    recusa("ENTRADA_INVALIDA", nar.cadastrar_voz, DESCONHECIDA, "Locutor Novo", "prospecta")
    assert (pasta / "vozes.json").read_text() == antes and eleven.faladas == []


def test_conferir_voz_que_falha_nao_cadastra(nar, eleven, pasta, monkeypatch):
    def recusada(voz_id):
        raise ErroEleven("CHAVE_RECUSADA", "sem permissão", "nao")
    monkeypatch.setattr(eleven, "conferir_voz", recusada)
    antes = (pasta / "vozes.json").read_text()
    recusa("CHAVE_RECUSADA", nar.cadastrar_voz, "LocutorNovo123456789", "Locutor Novo", "prospecta")
    assert (pasta / "vozes.json").read_text() == antes and eleven.faladas == []


def test_nome_repetido_com_outra_voz(nar, eleven):
    recusa("VOZ_JA_EXISTE", nar.cadastrar_voz, "OutraVoz12345678901", "Jornalista Eleven", "prospecta")
    assert eleven.faladas == []


def test_gasto_incerto_que_nao_grava_nao_esconde_o_erro_da_voz(nar, eleven, monkeypatch, caplog):
    """Erro de disco ao anotar o gasto incerto: o erro da ElevenLabs continua sendo o que volta, e o log diz."""
    def sem_disco(gasto):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(nar._cadastro, "anotar_gasto_amostra", sem_disco)
    eleven.roteiro = [INCERTA]
    with caplog.at_level("ERROR"):
        recusa("VOZ_INCERTA", nar.cadastrar_voz, "LocutorNovo123456789", "Locutor Novo", "prospecta")
    assert "locutor-novo" in caplog.text and str(len(FRASE_AMOSTRA)) in caplog.text


def test_cadastro_em_andamento_recusa_outro_na_hora(nar, eleven):
    """Outro cadastro com a trava na mão: VOZ_OCUPADA na hora, sem esperar a trava (nem gastar nada)."""
    import threading
    segura, solta = threading.Event(), threading.Event()

    def dono_da_trava():
        with nar._cadastro.trava:
            segura.set()
            solta.wait(30)
    t = threading.Thread(target=dono_da_trava)
    t.start()
    try:
        assert segura.wait(10)
        recusa("VOZ_OCUPADA", nar.cadastrar_voz, "LocutorNovo123456789", "Locutor Novo", "prospecta")
        assert eleven.faladas == []
    finally:
        solta.set()
        t.join()
    assert nar.cadastrar_voz("LocutorNovo123456789", "Locutor Novo", "prospecta")["creditos_amostra"] > 0


def test_rota_antiga_nao_gera_nem_entrega_omnivoice(com_omni, omni):
    """Orçamento cubo com cena OmniVoice (feito pela rota por marca): a rota antiga (só ElevenLabs) recusa."""
    cenas = [TODAS[0], Cena(id="c2", texto=C2, voz=JORNAL_OMNI)]
    orc = com_omni.estimar("p1", cenas)["orcamento"]
    recusa("ENTRADA_INVALIDA", com_omni.gerar, "p1", orc, ESPERA, so_elevenlabs=True)
    assert omni.falas == []
    assert com_omni.gerar("p1", orc, ESPERA)["situacao"] == "pronto"
    recusa("ENTRADA_INVALIDA", com_omni.pacote, "p1", orc, so_elevenlabs=True)
    assert len(com_omni.pacote("p1", orc)) == 2
