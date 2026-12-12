"""Tarefa 12: um texto-fonte só para as instruções do MCP e a página /hermes."""
from conftest import HOST

from studio_mcp.instrucoes import GUIA


def test_instrucoes_e_hermes_saem_do_mesmo_guia(montar):
    http, s = montar()
    texto = s.iniciar()["result"]["instructions"]
    hermes = http.get("/hermes", headers={"Host": HOST}).text
    assert texto == GUIA
    corpo = GUIA.split("\n", 1)[1].strip()
    assert corpo in hermes, "a página /hermes repete o guia inteiro"


def test_guia_cobre_o_fluxo_e_as_regras(montar):
    _, s = montar()
    texto = s.iniciar()["result"]["instructions"]
    for termo in ("Prévia sempre na conversa", "folha de quadros", "\"aprovado\" explícito", "Nunca entregue sem",
                  "meus_jobs", "estado_estudio", "OmniVoice primeiro", "velocidade", "pronuncia",
                  "não reescreva o texto à mão", "Um pedido pesado por motor", "GPU grande", "ajustar(",
                  "consultar_de_novo_em_s", "criar_cliente(", "Falta a marca"):
        assert termo in texto, termo


def test_hermes_lista_todas_as_ferramentas(montar):
    http, s = montar()
    s.iniciar()
    hermes = http.get("/hermes", headers={"Host": HOST}).text
    nomes = {t["name"] for t in s.corpo(s.pedir("tools/list"))["result"]["tools"]}
    for nome in nomes:
        assert f"| `{nome}` |" in hermes, nome


def test_guia_explica_as_versoes_das_vozes(montar):
    _, s = montar()
    texto = s.iniciar()["result"]["instructions"]
    for termo in ("versao_ativa", "versao: \"v2\"", "laboratório do painel"):
        assert termo in texto, termo
