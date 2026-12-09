"""Dicionário de pronúncia em camadas (cliente > global > regras) e o arquivo por cliente."""
import json
import time

import pytest

from motor.base import ErroDeJob
from motor.falado import normalizar
from motor.pronuncia import (MAX_PROIBIDAS, MAX_TERMOS, Dicionario, Pronuncias, combinar, dicionario_global,
                             proibidas_no_texto, termos_globais)


@pytest.fixture
def pron(tmp_path):
    return Pronuncias(tmp_path / "pronuncia")


def test_global_carrega_secoes_numa_tabela_so():
    termos = termos_globais()
    assert termos["lead"] == "lide" and termos["CNPJ"] == "cê ene pê jota" and termos["Sr."] == "senhor"
    assert not any(t.startswith("_") for t in termos)


def test_casamento_palavra_inteira_e_sem_maiusculas():
    d = Dicionario({"lead": "lide"})
    assert normalizar("LEAD, Lead e lead; leadership.", d).texto == "Lide, Lide e lide; leadership."


def test_sigla_com_vogal_so_casa_em_maiusculas():
    d = Dicionario({"IA": "i á", "CNPJ": "cê ene pê jota"})
    assert normalizar("A IA ia ver o cnpj.", d).texto == "A i á ia ver o cê ene pê jota."


def test_plural_automatico():
    d = Dicionario({"lead": "lide", "deal": "dil", "boss": "bós"})
    assert normalizar("Dois leads, dois deals, dois bosses.", d).texto == "Dois lides, dois dils, dois bosses."


def test_termo_com_varias_palavras_e_o_mais_longo_vence():
    d = Dicionario({"home": "rôume", "home office": "rôme ófici"})
    assert normalizar("Trabalho em home  office.", d).texto == "Trabalho em rôme ófici."


def test_combinar_cliente_vence_global():
    termos = combinar({"lead": "lide", "Meta Ads": "méta édis", "site": "sáiti"}, {"Lead": "líde", "ads": "ádis"})
    assert termos["Lead"] == "líde" and "lead" not in termos
    assert "Meta Ads" not in termos  # contém o termo do cliente: o do cliente decide
    assert termos["site"] == "sáiti"


def test_cliente_sem_arquivo_usa_so_o_global(pron):
    dic, proibidas = pron.dicionario("ornamentare")
    assert dic is dicionario_global() and proibidas == []


def test_adicionar_cria_arquivo_e_vale_no_normalizador(pron):
    pron.adicionar("ornamentare", "Ornamentare", "ornamentári")
    arquivo = pron.pasta / "ornamentare.json"
    assert json.loads(arquivo.read_text(encoding="utf-8")) == {"termos": {"Ornamentare": "ornamentári"},
                                                               "proibidas": []}
    dic, _ = pron.dicionario("ornamentare")
    assert normalizar("Bem-vindo à Ornamentare, gere leads.", dic).texto == \
        "Bem-vindo à Ornamentári, gere lides."


def test_cliente_sobrepoe_o_global(pron):
    pron.adicionar("cubo", "lead", "líd")
    dic, _ = pron.dicionario("cubo")
    assert normalizar("Gere leads e mais um lead.", dic).texto == "Gere líds e mais um líd."


def test_adicionar_de_novo_troca_sem_duplicar(pron):
    pron.adicionar("cubo", "Cubo", "cúbo")
    dados = pron.adicionar("cubo", "cubo", "cubu")
    assert dados["termos"] == {"cubo": "cubu"}


def test_remover(pron):
    pron.adicionar("cubo", "Cubo", "cúbo")
    dados, removido = pron.remover("cubo", "CUBO")
    assert removido and dados["termos"] == {}
    _, removido = pron.remover("cubo", "nada")
    assert not removido


def test_dicionario_recarrega_quando_o_arquivo_muda(pron):
    pron.adicionar("cubo", "Cubo", "cúbo")
    dic1, _ = pron.dicionario("cubo")
    assert dic1 is pron.dicionario("cubo")[0]  # cache
    pron.adicionar("cubo", "Suite", "suíti")
    dic2, _ = pron.dicionario("cubo")
    assert dic2.procurar("suite") == "suíti"


@pytest.mark.parametrize("cliente", ["../x", "a/b", "A", "", "x\n", "..", "a" * 51, None, 3])
def test_cliente_invalido(pron, cliente):
    with pytest.raises(ErroDeJob) as erro:
        pron.adicionar(cliente, "x", "xis")
    assert erro.value.codigo == "ENTRADA_INVALIDA"


@pytest.mark.parametrize("termo,falar_como", [
    ("", "a"), ("x" * 61, "a"), ("ok", ""), ("ok", "a" * 121), ("a\nb", "c"), ("ok", "1 2 3"), ("!!", "a"),
])
def test_limites_de_termo(pron, termo, falar_como):
    with pytest.raises(ErroDeJob) as erro:
        pron.adicionar("cubo", termo, falar_como)
    assert erro.value.codigo == "ENTRADA_INVALIDA"


def test_limite_de_termos_por_cliente(pron):
    pron.pasta.mkdir(parents=True)
    termos = {f"termo{i}": "falado" for i in range(MAX_TERMOS)}
    (pron.pasta / "cubo.json").write_text(json.dumps({"termos": termos, "proibidas": []}), encoding="utf-8")
    with pytest.raises(ErroDeJob):
        pron.adicionar("cubo", "novo", "nôvo")
    pron.adicionar("cubo", "termo1", "outro")  # trocar um existente pode


def test_escrita_atomica_sem_sobras(pron):
    pron.adicionar("cubo", "Cubo", "cúbo")
    assert [p.name for p in pron.pasta.iterdir()] == ["cubo.json"]


def test_arquivo_corrompido_cai_no_global_com_aviso(pron):
    pron.pasta.mkdir(parents=True)
    (pron.pasta / "cubo.json").write_text("{", encoding="utf-8")
    dic, proibidas, avisos = pron.dicionario_com_avisos("cubo")
    assert dic is dicionario_global() and proibidas == []
    assert len(avisos) == 1 and "cubo" in avisos[0] and "global" in avisos[0]
    assert pron.dicionario("cubo") == (dicionario_global(), [])
    # mexer no arquivo corrompido continua sendo erro claro (não sobrescreve o que o cliente tinha)
    with pytest.raises(ErroDeJob) as erro:
        pron.adicionar("cubo", "Cubo", "cúbo")
    assert erro.value.codigo == "FALHA_FERRAMENTA" and "cubo" in erro.value.mensagem


@pytest.mark.parametrize("termo", ["x", "a", "de", "Que", "EM"])
def test_termo_de_uma_letra_ou_palavra_comum_e_recusado(pron, termo):
    for acao in (lambda: pron.adicionar("cubo", termo, "algo"), lambda: pron.proibir("cubo", termo)):
        with pytest.raises(ErroDeJob) as erro:
            acao()
        assert erro.value.codigo == "ENTRADA_INVALIDA"


def test_remover_aceita_termo_antigo_que_hoje_seria_recusado(pron):
    pron.pasta.mkdir(parents=True)
    (pron.pasta / "cubo.json").write_text(json.dumps({"termos": {"de": "dê"}, "proibidas": []}), encoding="utf-8")
    dados, removido = pron.remover("cubo", "de")
    assert removido and dados["termos"] == {}


def test_proibidas(pron):
    pron.proibir("ornamentare", "Ornamentari")
    pron.proibir("ornamentare", "ornamentari")  # sem duplicar
    _, proibidas = pron.dicionario("ornamentare")
    assert proibidas == ["Ornamentari"]
    assert proibidas_no_texto("Na ornamentari tem.", proibidas) == ["Ornamentari"]
    assert proibidas_no_texto("Na Ornamentare tem.", proibidas) == []
    dados, removido = pron.remover("ornamentare", "ORNAMENTARI")
    assert removido and dados["proibidas"] == []


def test_sem_pasta_so_global():
    pron = Pronuncias(None)
    assert pron.dicionario("cubo")[0] is dicionario_global()
    with pytest.raises(ErroDeJob) as erro:
        pron.adicionar("cubo", "Cubo", "cúbo")
    assert erro.value.codigo == "FALHA_FERRAMENTA"


def test_dicionario_enorme_e_lido_com_limite_e_aviso(pron):
    pron.pasta.mkdir(parents=True)
    termos = {f"termo{i}x": "falado" for i in range(20000)}
    proibidas = [f"proibida{i}" for i in range(5000)]
    (pron.pasta / "cubo.json").write_text(json.dumps({"termos": termos, "proibidas": proibidas}), encoding="utf-8")
    inicio = time.perf_counter()
    dic, proib, avisos = pron.dicionario_com_avisos("cubo")
    normalizar("texto normal " * 300, dic)
    assert time.perf_counter() - inicio < 2.0
    assert len(proib) == MAX_PROIBIDAS
    assert "termo0x" in dic.termos and f"termo{MAX_TERMOS}x" not in dic.termos
    assert avisos and any(str(MAX_TERMOS) in a for a in avisos)
    assert pron.dicionario_com_avisos("cubo")[2] == avisos  # o aviso continua saindo com o cache
    assert len(pron.ler("cubo")["termos"]) == MAX_TERMOS


def test_termo_invalido_no_arquivo_e_ignorado_na_fala(pron):
    pron.pasta.mkdir(parents=True)
    dados = {"termos": {"de": "dê", "10": "dez mil", "Cubo": "cúbo", "x" * 80: "a"}, "proibidas": ["a", "Prospekta"]}
    (pron.pasta / "cubo.json").write_text(json.dumps(dados), encoding="utf-8")
    dic, proib, avisos = pron.dicionario_com_avisos("cubo")
    assert normalizar("O Cubo de 10 lojas.", dic).texto == "O Cúbo de dez lojas."
    assert proib == ["Prospekta"] and avisos


@pytest.mark.parametrize("termo", ["10", "2026", "1,5", "nós", "ainda", "Também", "pessoas", "fazer"])
def test_termo_so_de_numero_ou_palavra_frequente_e_recusado(pron, termo):
    with pytest.raises(ErroDeJob) as erro:
        pron.adicionar("cubo", termo, "algo")
    assert erro.value.codigo == "ENTRADA_INVALIDA"
