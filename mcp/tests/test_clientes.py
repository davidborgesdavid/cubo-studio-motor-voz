"""Tarefas 3 e 10: meus_clientes com nomes e erro de cliente que orienta (sugestão, sem identidade interna)."""
import json

from conftest import TOKEN_HERMES, sha


def _json(r):
    return json.loads(r["content"][0]["text"])


def test_meus_clientes_traz_nome_receitas_e_projetos_so_dos_liberados(montar):
    _, s = montar()
    s.iniciar()
    assert _json(s.chamar("meus_clientes")) == {"clientes": [
        {"cliente": "acme", "nome": "Acme Ltda", "receitas": ["pergunta", "narrado"], "receita_padrao": "pergunta",
         "projetos": 2}]}


def test_meus_clientes_com_todos_lista_o_catalogo(montar, cfg):
    cfg.clientes["hermes-david"].clientes = ["*"]
    _, s = montar()
    s.iniciar()
    assert [c["cliente"] for c in _json(s.chamar("meus_clientes"))["clientes"]] == ["acme", "ldelinda"]


def test_meus_clientes_sem_motor_cai_na_lista_do_token(montar, central):
    central.ocupado["videos-clientes"] = 99
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("meus_clientes"))
    assert r["clientes"] == [{"cliente": "acme"}] and "aviso" in r


def test_descricao_neutra(montar):
    _, s = montar()
    s.iniciar()
    d = {t["name"]: t for t in s.corpo(s.pedir("tools/list"))["result"]["tools"]}["meus_clientes"]["description"]
    assert "Hermes" not in d


def test_cliente_errado_sugere_e_lista_os_seus_sem_identidade(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("video", {"comando": "build", "cliente": "acm", "projeto": "x"})
    t = r["content"][0]["text"]
    assert r["isError"] and "NAO_ENCONTRADO" in t and "Você quis dizer 'acme'?" in t and "Seus clientes: acme" in t
    assert "hermes-david" not in t and "liberad" not in t
    r = s.chamar("produzir", {"cliente": "ldelinda", "fonte": "ldelinda-x.mov"})
    assert "NAO_ENCONTRADO" in r["content"][0]["text"] and "ldelinda" not in r["content"][0]["text"].split(".", 1)[1]


def test_todos_recusa_marca_que_nao_existe_com_sugestao(montar, cfg, central):
    cfg.clientes["hermes-david"].clientes = ["*"]
    _, s = montar()
    s.iniciar()
    r = s.chamar("video", {"comando": "build", "cliente": "acmee", "projeto": "x"})
    t = r["content"][0]["text"]
    assert r["isError"] and "Você quis dizer 'acme'?" in t and "(liberados: *)" not in t
    assert not any(j["capacidade"] == "videos-build" for j in central.jobs.values())


def test_catalogo_que_falhou_nao_vira_um_job_por_chamada(montar, central):
    central.ocupado["videos-clientes"] = 99
    _, s = montar()
    s.iniciar()
    s.chamar("meus_clientes")
    tentativas = central.ocupado["videos-clientes"]
    s.chamar("meus_clientes")
    assert central.ocupado["videos-clientes"] == tentativas, "falha recente: não tenta de novo por 60 s"
