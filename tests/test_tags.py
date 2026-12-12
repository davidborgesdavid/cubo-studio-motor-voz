"""Tags do roteiro (motor/tags.py): nenhuma tag chega crua ao modelo."""
import pytest

from motor.tags import SONS, SONS_LIBERADOS, Pausa, Trecho, analisar, catalogo, trocar_marcas


def _falas(roteiro):
    return [trocar_marcas(p.texto, roteiro.marcas) for p in roteiro.pedacos if isinstance(p, Trecho)]


def test_sem_tags_um_trecho_so():
    r = analisar("Olá, mundo.", omnivoice=True)
    assert r.pedacos == [Trecho("Olá, mundo.")] and r.avisos == [] and r.marcas == {}


def test_pausas_cortam_em_trechos():
    r = analisar("Oi. [pausa] Tudo bem? [pausa longa] Fim", omnivoice=False)
    assert r.pedacos == [Trecho("Oi."), Pausa(0.4), Trecho("Tudo bem?"), Pausa(1.0), Trecho("Fim")]
    assert r.resumo() == {"pausas": [0.4, 1.0], "sons": [], "pronuncias": 0}


def test_pausa_aceita_maiuscula_e_espacos():
    assert analisar("A [ Pausa   Longa ] B", omnivoice=True).pedacos == [Trecho("A"), Pausa(1.0), Trecho("B")]


def test_pausa_no_comeco_vira_silencio_antes():
    assert analisar("[pausa] Oi", omnivoice=True).pedacos == [Pausa(0.4), Trecho("Oi")]


def test_pronuncia_pontual_vira_marca_e_volta_depois():
    r = analisar("A {SGT|ésse gê tê} chegou", omnivoice=False)
    assert r.pronuncias == [{"termo": "SGT", "falado": "ésse gê tê"}]
    assert "{" not in r.pedacos[0].texto and "ésse" not in r.pedacos[0].texto  # só a marca passa pela normalização
    assert _falas(r) == ["A ésse gê tê chegou"]


def test_marca_resiste_a_maiuscula_da_normalizacao():
    r = analisar("{SGT|ésse gê tê} chegou", omnivoice=True)
    assert trocar_marcas(r.pedacos[0].texto.capitalize() + ".", r.marcas) == "ésse gê tê chegou."


def test_muitas_pronuncias_tem_marcas_distintas():
    texto = " ".join(f"{{t{i}|p{i}}}" for i in range(30))
    assert _falas(analisar(texto, omnivoice=True)) == [" ".join(f"p{i}" for i in range(30))]


@pytest.mark.parametrize("omnivoice", [True, False])
def test_emocao_sai_com_aviso(omnivoice):
    r = analisar("[animado]Que notícia![/animado] [calmo]Respira.[/calmo]", omnivoice=omnivoice)
    assert _falas(r) == ["Que notícia! Respira."]
    assert r.avisos == ["[animado] ainda não está disponível; o trecho saiu com a voz normal",
                        "[calmo] ainda não está disponível; o trecho saiu com a voz normal"]


@pytest.mark.parametrize("texto,tag", [("Olá [xyz] mundo", "[xyz]"), ("Olá [/pausa] mundo", "[/pausa]"),
                                       ("Olá [laughter] mundo", "[laughter]"), ("Olá [] mundo", "[]"),
                                       ("Olá [surprise-wa] mundo", "[surprise-wa]"),
                                       ("Olá [question-yi] mundo", "[question-yi]"),
                                       ("Olá [/risada] mundo", "[/risada]")])
def test_tag_desconhecida_sai_do_texto(texto, tag):
    r = analisar(texto, omnivoice=True)
    assert _falas(r) == ["Olá mundo"] and r.avisos == [f"tag desconhecida {tag} saiu do texto"]


def test_so_tags_fica_sem_trechos():
    assert analisar("[pausa] [animado]", omnivoice=True).trechos == []


def test_os_cinco_sons_aprovados_vem_ligados():
    assert SONS_LIBERADOS == frozenset({"risada", "suspiro", "surpresa", "pergunta", "desagrado"}) == frozenset(SONS)


@pytest.mark.parametrize("escrito,omni,nome", [
    ("risada", "[laughter]", "risada"), ("suspiro", "[sigh]", "suspiro"), ("ôh!", "[surprise-oh]", "surpresa"),
    ("ãh?", "[question-ah]", "pergunta"), ("hmm", "[dissatisfaction-hnn]", "desagrado"),
    ("surpresa", "[surprise-oh]", "surpresa"), ("pergunta", "[question-ah]", "pergunta"),
    ("ÔH!", "[surprise-oh]", "surpresa"), ("Risada", "[laughter]", "risada")])
def test_mapa_dos_sons(escrito, omni, nome):
    r = analisar(f"Bom [{escrito}] dia", omnivoice=True)
    assert _falas(r) == [f"Bom {omni} dia"] and r.sons == [nome] and r.avisos == []


def test_som_desligado_sai_com_aviso():
    r = analisar("Ah [ãh?] bom", omnivoice=True, sons_liberados=frozenset({"risada"}))
    assert _falas(r) == ["Ah bom"] and r.avisos == ["[ãh?] ainda não foi liberado (laboratório); saiu do texto"]


def test_som_em_voz_voicebox_sai_com_aviso():
    r = analisar("Ah [hmm] bom", omnivoice=False)
    assert _falas(r) == ["Ah bom"] and r.avisos == ["[hmm] só funciona nas vozes OmniVoice; saiu do texto"]


def test_som_na_borda_passa_mas_avisa():
    r = analisar("[surpresa] Que bom", omnivoice=True)
    assert _falas(r) == ["[surprise-oh] Que bom"]
    assert r.avisos == ["[ôh!] fica melhor no meio da frase (com texto antes e depois)"]


def test_catalogo():
    c = catalogo(frozenset({"risada"}))
    assert c["pausas"] == [{"tag": "pausa", "segundos": 0.4}, {"tag": "pausa longa", "segundos": 1.0}]
    assert c["pronuncia"] == "{termo|pronúncia}"
    assert {"tag": "risada", "nome": "risada", "omnivoice": "[laughter]", "liberado": True} in c["sons"]
    assert {"tag": "ôh!", "nome": "surpresa", "omnivoice": "[surprise-oh]", "liberado": False} in c["sons"]
    assert [s["tag"] for s in c["sons"]] == ["risada", "suspiro", "ôh!", "ãh?", "hmm"]
    assert c["emocoes"] == [{"tag": "animado", "disponivel": False}, {"tag": "calmo", "disponivel": False}]
    assert all(s["liberado"] for s in catalogo()["sons"])
