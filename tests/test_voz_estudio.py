"""Criar voz em várias vozes: limites, estilos, cota da marca antes de tudo, um job por voz, falha de uma não derruba
as outras."""
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from studio_api.cota import CotaEsgotada
from studio_api.erros import ApiErro
from studio_api.voz_estudio import (ESTILOS, exigir_marca_existente, ESTILOS_LIGADOS, MAX_CARACTERES, MAX_VOZES, PedidoFalas, criar_falas,
                                    expira_em, parametros_da_fala)


class CotaFalsa:
    def __init__(self, livre=10):
        self.livre = livre
        self.pedidos = []

    def verificar(self, cliente, quantos=1):
        self.pedidos.append((cliente, quantos))
        if quantos > self.livre:
            raise CotaEsgotada(cliente, 10 - self.livre, 10)

    def situacao(self, cliente):
        return {"usado": 10 - self.livre, "limite": 10, "aviso": False}


def _criar(falhar=(), quebrar=()):
    criados = []

    def criar(parametros, cliente):
        if parametros["voz"] in falhar:
            raise ApiErro(400, "ENTRADA_INVALIDA", f"voz {parametros['voz']} recusada")
        if parametros["voz"] in quebrar:
            raise OSError("disco cheio")
        criados.append((parametros, cliente))
        return {"id": f"j_20261212_100000_{len(criados):04x}", "status": "na_fila",
                "criado_em": "2026-12-12T13:00:00+00:00"}

    return criar, criados


def test_limites():
    assert MAX_VOZES == 4 and MAX_CARACTERES == 2500
    PedidoFalas(texto="Oi", vozes=["A", "B", "C", "D"], cliente="orna")
    for errado in [dict(vozes=[]), dict(vozes=["A", "a"]), dict(vozes=list("ABCDE")),
                   dict(texto="x" * 2501), dict(texto="  "), dict(velocidade=0.6), dict(velocidade=1.4),
                   dict(estilo="gritado"), dict(formato="ogg")]:
        with pytest.raises(ValidationError):
            PedidoFalas(**{"texto": "Oi", "vozes": ["A"], "cliente": "orna", **errado})


def test_parametros_da_fala():
    p = PedidoFalas(texto="Oi [pausa] tudo", vozes=["Helena"], cliente="orna", dono_vozes="orna",
                    pronuncia_cliente="orna", velocidade=1.1, semente=7)
    assert parametros_da_fala(p, "Helena", 7) == {
        "voz": "Helena", "texto": "Oi [pausa] tudo", "idioma": "pt", "formato": "wav", "cliente": "orna",
        "pronuncia_cliente": "orna", "velocidade": 1.1, "semente": 7}
    natural = parametros_da_fala(PedidoFalas(texto="Oi", vozes=["A"], cliente="x"), "A", None)
    assert natural == {"voz": "A", "texto": "Oi", "idioma": "pt", "formato": "wav"}   # o motor aplica os padrões


def test_cota_da_marca_de_todas_as_vozes_antes_de_criar_qualquer_job():
    criar, criados = _criar()
    cota = CotaFalsa(livre=2)
    with pytest.raises(CotaEsgotada):
        criar_falas(PedidoFalas(texto="Oi", vozes=["A", "B", "C"], cliente="hermes-david", pronuncia_cliente="orna"),
                    criar=criar, cota=cota)
    assert cota.pedidos == [("orna", 3)] and criados == []   # a marca (pronuncia_cliente), nunca quem pediu


def test_sem_marca_nao_passa_pela_cota():
    criar, criados = _criar()
    cota = CotaFalsa(livre=0)
    r = criar_falas(PedidoFalas(texto="Oi", vozes=["A"], cliente="hermes-david"), criar=criar, cota=cota)
    assert cota.pedidos == [] and len(criados) == 1 and r["cota"] is None


def test_um_job_por_voz_com_a_mesma_semente_e_falha_isolada():
    criar, criados = _criar(falhar={"B"})
    r = criar_falas(PedidoFalas(texto="Oi", vozes=["A", "B", "C"], cliente="orna", pronuncia_cliente="orna",
                                nova_semente=True),
                    criar=criar, cota=CotaFalsa(), sortear=lambda: 42)
    assert [c[0]["voz"] for c in criados] == ["A", "C"] and {c[1] for c in criados} == {"orna"}
    assert {c[0]["semente"] for c in criados} == {42}
    assert [f["voz"] for f in r["falas"]] == ["A", "B", "C"]
    assert r["falas"][1] == {"voz": "B", "erro": {"codigo": "ENTRADA_INVALIDA", "mensagem": "voz B recusada"}}
    assert r["falas"][0]["job_id"] == "j_20261212_100000_0001" and r["falas"][0]["status"] == "na_fila"
    assert r["falas"][0]["expira_em"] == "2027-01-11T13:00:00+00:00"
    assert r["semente"] == 42 and r["cota"] == {"cliente": "orna", "usado": 0, "limite": 10, "aviso": False}
    assert len(r["comparacao"]) == 12


def test_expira_em_do_historico_da_central_tem_preferencia():
    def criar(parametros, cliente):
        return {"id": "j_20261212_100000_0001", "status": "na_fila", "criado_em": "2026-12-12T13:00:00+00:00",
                "historico": {"expira_em": "2027-01-20T10:00:00-03:00", "guardado": False}}

    r = criar_falas(PedidoFalas(texto="Oi", vozes=["A"], cliente="orna"), criar=criar, cota=CotaFalsa())
    assert r["falas"][0]["expira_em"] == "2027-01-20T10:00:00-03:00"


def test_expira_em():
    assert expira_em("2026-12-12T13:00:00+00:00") == "2027-01-11T13:00:00+00:00"
    assert expira_em(None) is None and expira_em("lixo") is None
    assert expira_em(datetime(2026, 12, 1, tzinfo=UTC).isoformat()) == "2026-12-31T00:00:00+00:00"


def test_so_natural_ligado_ate_a_aprovacao_de_ouvido():
    assert ESTILOS_LIGADOS == ("natural",) and set(ESTILOS) == {"natural", "locutor", "conversa"}
    for estilo in ("locutor", "conversa"):
        with pytest.raises(ValidationError, match="aguardando aprovação de ouvido"):
            PedidoFalas(texto="Oi", vozes=["A"], cliente="orna", estilo=estilo)


@pytest.mark.parametrize("marca", ["Orna", "orna.x", "-orna", "or na", "órna"])
def test_pronuncia_cliente_com_o_nome_do_historico(marca):
    with pytest.raises(ValidationError):   # senão marca_de não acha a marca e a fala escapa da cota
        PedidoFalas(texto="Oi", vozes=["A"], cliente="orna", pronuncia_cliente=marca)
    assert PedidoFalas(texto="Oi", vozes=["A"], cliente="x", pronuncia_cliente="orna-2").pronuncia_cliente == "orna-2"


def test_qualquer_excecao_de_uma_voz_vira_erro_na_linha():
    criar, criados = _criar(quebrar={"B"})
    r = criar_falas(PedidoFalas(texto="Oi", vozes=["A", "B", "C"], cliente="orna"), criar=criar, cota=CotaFalsa())
    assert [c[0]["voz"] for c in criados] == ["A", "C"]
    assert r["falas"][1]["voz"] == "B" and r["falas"][1]["erro"]["codigo"] == "ERRO_INTERNO"
    assert all(f.get("job_id") for f in (r["falas"][0], r["falas"][2]))


def test_exigir_marca_existente(tmp_path):
    (tmp_path / "orna").mkdir()
    (tmp_path / "orna" / "cliente.json").write_text("{}")
    (tmp_path / "vazia").mkdir()                       # pasta sem cliente.json não é cliente
    exigir_marca_existente(None, tmp_path)             # sem marca: nada a conferir
    exigir_marca_existente("orna", tmp_path)
    for marca in ("sumiu", "vazia"):
        with pytest.raises(ApiErro) as erro:
            exigir_marca_existente(marca, tmp_path)
        assert erro.value.status == 400 and erro.value.codigo == "ENTRADA_INVALIDA" and marca in erro.value.mensagem
