"""Laboratório de vozes: do formulário da tela aos jobs do motor-voz (funções puras)."""
import json
import os

import pytest

from studio_api.painel.laboratorio import (
    AMOSTRA,
    MAX_ROTEIRO,
    PREVIA,
    Pedido,
    PedidoInvalido,
    descricao_do_desenho,
    entrada_do_lab,
    estado_lab,
    extensao_da_amostra,
    job_do_lab,
    limpar_amostras,
    montar_pedidos,
    texto_do_roteiro,
)


def test_listar_com_e_sem_dono():
    assert montar_pedidos({"acao": "listar", "cliente": "orna"}) == [Pedido("listar-vozes", {"cliente": "orna"})]
    assert montar_pedidos({"acao": "listar", "cliente": "compartilhadas"}) == [Pedido("listar-vozes", {})]
    with pytest.raises(PedidoInvalido):
        montar_pedidos({"acao": "listar", "cliente": "Orna!"})


def test_descricao_do_desenho():
    base = {"genero": "feminina", "idade": "jovem", "tom": "agudo"}
    assert descricao_do_desenho(base) == "feminina, jovem, agudo, sotaque brasileiro"
    assert descricao_do_desenho({**base, "sussurro": "1", "sotaque": "0"}) == "feminina, jovem, agudo, sussurro"
    with pytest.raises(PedidoInvalido):
        descricao_do_desenho({**base, "tom": "estridente"})
    with pytest.raises(PedidoInvalido):
        descricao_do_desenho({"genero": "feminina"})


def test_desenhar_previas():
    [p] = montar_pedidos({"acao": "desenhar", "genero": "masculino", "idade": "adulto", "tom": "grave",
                          "semente": "42", "variacoes": "3", "texto": "Oi, tudo bem?", "idioma": "pt"})
    assert p == Pedido("desenhar-voz", {"descricao": "masculino, adulto, grave, sotaque brasileiro", "semente": 42,
                                        "variacoes": 3, "idioma": "pt", "formato": "mp3",
                                        "texto_referencia": "Oi, tudo bem?"})


@pytest.mark.parametrize("campos", [{"variacoes": "5"}, {"variacoes": "0"}, {"semente": "-1"}, {"semente": "x"},
                                    {"texto": "a" * 301}, {"idioma": "xx"}])
def test_desenhar_recusa_fora_da_faixa(campos):
    base = {"acao": "desenhar", "genero": "feminina", "idade": "jovem", "tom": "agudo"}
    with pytest.raises(PedidoInvalido):
        montar_pedidos({**base, **campos})


def test_falar_gera_uma_variacao_por_semente():
    pedidos = montar_pedidos({"acao": "falar", "voz": "Helena", "versao": "v2", "texto": "Olá.", "semente": "7",
                              "variacoes": "3", "velocidade": "1,1", "normalizar": "1", "cliente": "orna",
                              "modelo": "", "tamanho_modelo": "", "instrucao": ""})
    assert [p.capacidade for p in pedidos] == ["falar"] * 3
    assert [p.parametros["semente"] for p in pedidos] == [7, 8, 9]
    assert pedidos[0].parametros == {"voz": "Helena", "texto": "Olá.", "formato": "mp3", "idioma": "pt",
                                     "normalizar": True, "versao": "v2", "velocidade": 1.1, "cliente": "orna",
                                     "pronuncia_cliente": "orna", "semente": 7}


def test_falar_voicebox_leva_modelo_tamanho_e_instrucao():
    [p] = montar_pedidos({"acao": "falar", "voz": "Cubo Ryan", "texto": "Oi.", "modelo": "qwen",
                          "tamanho_modelo": "0.6B", "instrucao": "animado", "normalizar": "0"})
    assert p.parametros["modelo"] == "qwen" and p.parametros["tamanho_modelo"] == "0.6B"
    assert p.parametros["instrucao"] == "animado" and p.parametros["normalizar"] is False


@pytest.mark.parametrize("campos", [{"versao": "2"}, {"velocidade": "2,5"}, {"velocidade": "rápido"},
                                    {"modelo": "gpt"}, {"voz": ""}, {"texto": ""}])
def test_falar_recusa(campos):
    with pytest.raises(PedidoInvalido):
        montar_pedidos({"acao": "falar", "voz": "Helena", "texto": "Oi.", **campos})


def test_roteiro_ate_50_mil_caracteres():
    [p] = montar_pedidos({"acao": "roteiro", "voz": "Helena", "texto": "a" * MAX_ROTEIRO, "formato": "wav"})
    assert p.capacidade == "falar" and len(p.parametros["texto"]) == MAX_ROTEIRO
    assert p.parametros["formato"] == "wav" and "semente" not in p.parametros
    with pytest.raises(PedidoInvalido, match="50.000"):
        montar_pedidos({"acao": "roteiro", "voz": "Helena", "texto": "a" * (MAX_ROTEIRO + 1)})


def test_roteiro_markdown_vira_texto_falado():
    md = "# Título\n\nUm **negrito**, um _itálico_ e um [link](https://x.y).\n\n- item um\n- item dois\n\n> citação\n\n---\n"
    assert texto_do_roteiro(md, markdown=True) == "Título\n\nUm negrito, um itálico e um link.\n\nitem um\nitem dois\n\ncitação"
    assert texto_do_roteiro("# fica\r\n", markdown=False) == "# fica"
    with pytest.raises(PedidoInvalido):
        texto_do_roteiro("  \n", markdown=False)


def test_acao_desconhecida():
    with pytest.raises(PedidoInvalido):
        montar_pedidos({"acao": "apagar-tudo"})


DESENHO = {"genero": "feminina", "idade": "jovem", "tom": "agudo", "sotaque": "1"}
AMOSTRA_OK = "trabalho/painel-lab/20261210_101500_0a1b2c3d.wav"
PREVIA_OK = "trabalho/j_20261210_101500_abcd/saida/fala.mp3"


def test_salvar_desenho_como_voz_nova():
    [p] = montar_pedidos({"acao": "salvar", "modo": "nova", "origem": "desenho", "nome": "Lia", "dono_novo": "orna",
                          "semente": "9", "texto": "Oi.", "nota": "primeira", "velocidade": "0,9", **DESENHO})
    assert p == Pedido("desenhar-voz", {"nome": "Lia", "nota": "primeira", "velocidade": 0.9, "cliente": "orna",
                                        "descricao": "feminina, jovem, agudo, sotaque brasileiro", "semente": 9,
                                        "idioma": "pt", "formato": "mp3", "texto_referencia": "Oi."})


def test_salvar_desenho_como_versao_sem_ativar():
    [p] = montar_pedidos({"acao": "salvar", "modo": "versao", "origem": "desenho", "versao_de": "Lia",
                          "ativar": "0", "cliente": "orna", "semente": "3", **DESENHO})
    assert p.capacidade == "desenhar-voz"
    assert p.parametros["versao_de"] == "Lia" and p.parametros["ativar"] is False
    assert p.parametros["cliente"] == "orna" and "nome" not in p.parametros


def test_salvar_clone_de_amostra_exige_consentimento_e_dono():
    base = {"acao": "salvar", "modo": "nova", "origem": "amostra", "nome": "David 2", "dono_novo": "cubo",
            "amostra": AMOSTRA_OK, "transcricao": "Oi, eu sou o David."}
    with pytest.raises(PedidoInvalido, match="consentimento"):
        montar_pedidos(base)
    with pytest.raises(PedidoInvalido, match="cliente dono"):
        montar_pedidos({**base, "consentimento": "1", "dono_novo": "compartilhadas"})
    [p] = montar_pedidos({**base, "consentimento": "1"})
    assert p == Pedido("clonar-voz", {"nome": "David 2", "cliente": "cubo", "consentimento": True,
                                      "modelo_padrao": "omnivoice", "idioma": "pt",
                                      "transcricao": "Oi, eu sou o David."}, (AMOSTRA_OK,))


def test_salvar_clone_da_previa_anota_a_origem():
    [p] = montar_pedidos({"acao": "salvar", "modo": "versao", "origem": "previa", "versao_de": "Lia",
                          "cliente": "orna", "amostra": PREVIA_OK, "consentimento": "1", "derivada_de": "Cubo Ryan",
                          "transcricao": "Olá."})
    assert p.capacidade == "clonar-voz" and p.entradas == (PREVIA_OK,)
    assert p.parametros["nota"] == "derivada de Cubo Ryan" and p.parametros["versao_de"] == "Lia"
    assert p.parametros["ativar"] is True


@pytest.mark.parametrize("amostra", ["", "trabalho/hermes/x.wav", "trabalho/painel-lab/../job.json",
                                     "trabalho/painel-lab/20261210_101500_0a1b2c3d.exe",
                                     "trabalho/j_20261210_101500_abcd/saida/../job.json"])
def test_salvar_clone_recusa_audio_de_fora(amostra):
    for origem in ("amostra", "previa"):
        with pytest.raises(PedidoInvalido):
            montar_pedidos({"acao": "salvar", "modo": "nova", "origem": origem, "nome": "X", "dono_novo": "cubo",
                            "consentimento": "1", "amostra": amostra})
    assert AMOSTRA.fullmatch(AMOSTRA_OK) and PREVIA.fullmatch(PREVIA_OK)


def test_salvar_recusa_modo_ou_nome_faltando():
    with pytest.raises(PedidoInvalido):
        montar_pedidos({"acao": "salvar", "origem": "desenho", **DESENHO})
    with pytest.raises(PedidoInvalido):
        montar_pedidos({"acao": "salvar", "modo": "nova", "origem": "desenho", **DESENHO})
    with pytest.raises(PedidoInvalido):
        montar_pedidos({"acao": "salvar", "modo": "versao", "origem": "desenho", **DESENHO})


def test_gerenciar_listar_ativar_renomear():
    assert montar_pedidos({"acao": "gerenciar", "operacao": "listar_versoes", "voz": "Lia", "cliente": "orna"}) == [
        Pedido("gerenciar-voz", {"acao": "listar_versoes", "voz": "Lia", "cliente": "orna"})]
    [p] = montar_pedidos({"acao": "gerenciar", "operacao": "ativar", "voz": "Lia", "versao": "v2"})
    assert p.parametros == {"acao": "ativar", "voz": "Lia", "versao": "v2"}
    [p] = montar_pedidos({"acao": "gerenciar", "operacao": "renomear", "voz": "Lia", "novo_nome": "Lia Nova"})
    assert p.parametros["novo_nome"] == "Lia Nova"
    with pytest.raises(PedidoInvalido):
        montar_pedidos({"acao": "gerenciar", "operacao": "ativar", "voz": "Lia"})


def test_apagar_versao_exige_o_nome_digitado():
    base = {"acao": "gerenciar", "operacao": "apagar_versao", "voz": "Lia", "versao": "v1"}
    for errado in ("", "lia", "Lia ", "Li"):
        with pytest.raises(PedidoInvalido, match="digite o nome"):
            montar_pedidos({**base, "confirmacao": errado})
    [p] = montar_pedidos({**base, "confirmacao": "Lia"})
    assert p.parametros == {"acao": "apagar_versao", "voz": "Lia", "versao": "v1"}


def _job(raiz, jid, capacidade="falar", origem="painel", saidas=None):
    p = raiz / "trabalho" / jid
    (p / "saida").mkdir(parents=True)
    (p / "job.json").write_text(json.dumps({"id": jid, "capacidade": capacidade,
                                            **({"origem": origem} if origem else {})}))
    for nome, conteudo in (saidas or {}).items():
        (p / "saida" / nome).write_bytes(conteudo)
    return p


def test_job_do_lab_so_painel_e_capacidade_de_voz(tmp_path):
    assert job_do_lab(_job(tmp_path, "j_20261210_100000_aaaa"))["capacidade"] == "falar"
    assert job_do_lab(_job(tmp_path, "j_20261210_100000_bbbb", origem=None)) is None
    assert job_do_lab(_job(tmp_path, "j_20261210_100000_cccc", origem="mcp")) is None
    assert job_do_lab(_job(tmp_path, "j_20261210_100000_dddd", capacidade="videos-apagar")) is None
    assert job_do_lab(tmp_path / "trabalho" / "j_20261210_100000_eeee") is None


def test_estado_concluido_traz_resultado_e_audios(tmp_path):
    jid = "j_20261210_100000_aaaa"
    pasta = _job(tmp_path, jid, saidas={"fala.mp3": b"ID3", "fala.json": json.dumps({"texto_falado": "oi"}).encode(),
                                        "log.txt": b"x"})
    e = estado_lab(jid, {"status": "concluido", "etapa": "", "progresso": 1.0}, pasta)
    assert e["estado"] == "concluido" and e["resultado"] == {"texto_falado": "oi"}
    assert e["audios"] == [{"arquivo": "fala.mp3", "url": f"/painel/vozes/lab/saida/{jid}/fala.mp3"}]


def test_estado_na_fila_e_erro(tmp_path):
    pasta = _job(tmp_path, "j_20261210_100000_aaaa")
    fila = estado_lab("j_20261210_100000_aaaa", {"status": "na_fila", "etapa": "esperando a GPU",
                                                 "previsao_inicio": "2026-12-10T14:00:00-03:00"}, pasta)
    assert fila["estado"] == "na_fila" and fila["previsao_inicio"] and "resultado" not in fila
    erro = estado_lab("j_20261210_100000_aaaa", {"status": "erro", "erro": {"codigo": "VERSAO_NAO_ENCONTRADA",
                                                                            "mensagem": "não tem v9"}}, pasta)
    assert erro["codigo"] == "VERSAO_NAO_ENCONTRADA" and erro["mensagem"] == "não tem v9"


def test_entrada_do_lab(tmp_path):
    (tmp_path / "trabalho" / "painel-lab").mkdir(parents=True)
    amostra = "trabalho/painel-lab/20261210_101500_0a1b2c3d.wav"
    assert not entrada_do_lab(tmp_path, amostra)                        # ainda não existe
    (tmp_path / amostra).write_bytes(b"RIFF")
    assert entrada_do_lab(tmp_path, amostra)
    _job(tmp_path, "j_20261210_100000_aaaa", saidas={"fala.wav": b"RIFF"})
    _job(tmp_path, "j_20261210_100000_bbbb", origem="mcp", saidas={"fala.wav": b"RIFF"})
    _job(tmp_path, "j_20261210_100000_cccc", capacidade="desenhar-voz", saidas={"fala.wav": b"RIFF"})
    assert entrada_do_lab(tmp_path, "trabalho/j_20261210_100000_aaaa/saida/fala.wav")
    assert not entrada_do_lab(tmp_path, "trabalho/j_20261210_100000_bbbb/saida/fala.wav")
    assert not entrada_do_lab(tmp_path, "trabalho/j_20261210_100000_cccc/saida/fala.wav")
    assert not entrada_do_lab(tmp_path, "trabalho/hermes/x.wav")


def test_extensao_e_limpeza_de_amostras(tmp_path):
    assert extensao_da_amostra("Minha Voz.WAV") == "wav" and extensao_da_amostra("a.m4a") == "m4a"
    assert extensao_da_amostra("a.exe") is None and extensao_da_amostra("semextensao") is None
    pasta = tmp_path / "painel-lab"
    pasta.mkdir()
    velha, nova = pasta / "velha.wav", pasta / "nova.wav"
    velha.write_bytes(b"x")
    nova.write_bytes(b"x")
    os.utime(velha, (1_000, 1_000))
    os.utime(nova, (100_000, 100_000))
    limpar_amostras(pasta, agora=100_000 + 60)
    assert not velha.exists() and nova.exists()


def test_fala_sem_dono_nao_manda_pronuncia():
    """Dono das vozes = cliente: a fala usa o dicionário de pronúncia dele (como o falar do MCP). Compartilhadas: sem."""
    for acao in ("falar", "roteiro"):
        [p] = montar_pedidos({"acao": acao, "voz": "Helena", "texto": "Oi.", "cliente": "compartilhadas"})
        assert "pronuncia_cliente" not in p.parametros and "cliente" not in p.parametros
        [p] = montar_pedidos({"acao": acao, "voz": "Helena", "texto": "Oi.", "cliente": "orna"})
        assert p.parametros["pronuncia_cliente"] == "orna"
