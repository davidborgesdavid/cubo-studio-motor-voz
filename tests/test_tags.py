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


# ---- revisão da parte C (12/12/2026): entradas malucas -------------------------------------------------------

@pytest.mark.parametrize("texto", ["Olá {a|[laughter]} mundo", "Olá {a|[pausa]} mundo", "Olá {[pausa]|x} mundo",
                                   "Olá {a]|b} mundo"])
@pytest.mark.parametrize("omnivoice", [True, False])
def test_pronuncia_com_colchete_e_recusada(texto, omnivoice):
    """C1: o lado falado (ou o termo) com colchete injetava tag crua no modelo."""
    r = analisar(texto, omnivoice=omnivoice)
    assert _falas(r) == ["Olá mundo"] and r.pronuncias == [] and r.marcas == {}
    assert len(r.avisos) == 1 and r.avisos[0].startswith("pronúncia inválida")


@pytest.mark.parametrize("texto,falado", [("Olá {SGT|} mundo", "Olá SGT mundo"), ("Olá {|ésse} mundo", "Olá ésse mundo"),
                                          ("Olá { |ésse} mundo", "Olá ésse mundo"), ("Olá {|} mundo", "Olá mundo")])
def test_pronuncia_com_lado_vazio_avisa_e_tira_as_chaves(texto, falado):
    """M4: {SGT|} e {|x} são pronúncia inválida: aviso e sem chaves nem barra."""
    r = analisar(texto, omnivoice=True)
    assert _falas(r) == [falado] and r.pronuncias == []
    assert len(r.avisos) == 1 and r.avisos[0].startswith("pronúncia inválida")


@pytest.mark.parametrize("texto", ["Olá [sem fechar mundo", "Olá ] solto [ mundo", "Olá {a|b sem fechar",
                                   "Olá {a|b|c} mundo", "Olá {a\n|b} mundo", "Olá [" + "x" * 90 + "] mundo"])
def test_simbolo_solto_sai_do_trecho(texto):
    """C2: colchete, chave e barra que sobraram não chegam ao modelo, normalizando ou não."""
    r = analisar(texto, omnivoice=True)
    assert r.trechos and not any(c in t for t in _falas(r) for c in "[]{}|")
    assert "símbolos soltos ([ ] { } |) saíram do texto" in r.avisos


def test_marca_escrita_a_mao_nao_vira_som():
    r = analisar("Olá [risada] xqsomrisadaxq e xqproaxq mundo", omnivoice=True)
    assert _falas(r) == ["Olá [laughter] e mundo"] and r.sons == ["risada"]


@pytest.mark.parametrize("texto", ["Olá 【pausa】 mundo", "Olá ［pausa］ mundo"])
def test_colchete_de_largura_cheia_vale_como_tag(texto):
    assert analisar(texto, omnivoice=True).pedacos == [Trecho("Olá"), Pausa(0.4), Trecho("mundo")]


@pytest.mark.parametrize("texto,segundos", [("A [pausa][pausa] B", 0.8), ("A [pausa] [pausa longa] B", 1.4),
                                            ("A [pausa longa][pausa longa][pausa longa][pausa longa] B", 3.0),
                                            ("A [pausa] [animado] [pausa] B", 0.8)])
def test_pausas_seguidas_viram_uma_ate_3s(texto, segundos):
    """I1: pausas seguidas somam (no máximo 3 s)."""
    r = analisar(texto, omnivoice=True)
    assert r.pedacos == [Trecho("A"), Pausa(segundos), Trecho("B")]
    assert r.resumo()["pausas"] == [segundos]


@pytest.mark.parametrize("omnivoice", [True, False])
def test_trecho_so_com_som_nao_vai_sozinho(omnivoice):
    """M3: "[pausa] [risada] [pausa]" não manda só o som ao modelo: sai com aviso e as pausas viram uma."""
    r = analisar("Oi. [pausa] [risada] [pausa] Tchau.", omnivoice=omnivoice)
    assert r.pedacos == [Trecho("Oi."), Pausa(0.8), Trecho("Tchau.")]
    assert r.sons == []
    if omnivoice:
        assert "[risada] sozinho, sem palavras em volta, saiu do texto (o som precisa de texto antes e depois)" \
            in r.avisos
