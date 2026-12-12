"""Tarefa 10: erros que orientam (argumento faltando, manifesto sem projeto, dicas dos códigos do motor)."""
import json


def _texto(r):
    return r["content"][0]["text"]


def test_argumento_faltando_ou_de_tipo_errado_em_pt_br(montar):
    _, s = montar()
    s.iniciar()
    r = s.chamar("produzir", {})
    assert r["isError"] and _texto(r).startswith("ENTRADA_INVALIDA: falta o argumento 'cliente'")
    r = s.chamar("video", {"comando": "build", "cliente": "acme", "projeto": "x", "esperar_s": "muito"})
    assert r["isError"] and "'esperar_s' precisa ser um número inteiro" in _texto(r)
    for r in (s.chamar("produzir", {}), s.chamar("revisao_mover", {"cliente": "acme"})):
        assert "pydantic" not in _texto(r) and "Field required" not in _texto(r) and "Error executing" not in _texto(r)


def test_erro_proprio_sai_sem_o_prefixo_em_ingles(montar):
    _, s = montar()
    s.iniciar()
    r = s.chamar("video", {"comando": "apagar", "cliente": "acme", "projeto": "x"})
    assert _texto(r).startswith("ENTRADA_INVALIDA: comando inválido")


def test_manifesto_sem_projeto_lista_os_projetos(montar, central):
    central.leves["videos-projetos"] = {"projetos": [
        {"projeto": "reel-1", "atualizado_em": "2026-12-09T10:00:00+00:00", "versoes": []},
        {"projeto": "reel-2", "atualizado_em": "2026-12-08T10:00:00+00:00", "versoes": []}]}
    _, s = montar()
    s.iniciar()
    r = s.chamar("video", {"comando": "manifesto", "cliente": "acme"})
    assert r["isError"] and "manifesto precisa do projeto. Projetos de acme: reel-1, reel-2." in _texto(r)
    assert not any(c["capacidade"] == "videos-manifesto" for c in central.corpos)


def test_codigos_do_motor_vem_com_dica(montar, central):
    _, s = montar()
    s.iniciar()
    for codigo, trecho in (("MOTOR_PERDEU_JOB", "peça de novo uma vez"), ("TEMPO_ESGOTADO", "tente de novo uma vez"),
                           ("MOTOR_INDISPONIVEL", "fora do ar")):
        central.erro_job = {"codigo": codigo, "mensagem": "x"}
        r = s.chamar("video", {"comando": "build", "cliente": "acme", "projeto": "reel-1"})
        assert r["isError"] and codigo in _texto(r) and trecho in _texto(r), codigo
    central.erro_job = None
    central.erro_criar = (409, {"codigo": "OCUPADO", "mensagem": "motor ocupado", "detalhes": {"tentar_em_s": 45}})
    r = s.chamar("video", {"comando": "build", "cliente": "acme", "projeto": "reel-1"})
    assert "tente de novo em 45 s" in _texto(r) and "não é erro seu" in _texto(r)
