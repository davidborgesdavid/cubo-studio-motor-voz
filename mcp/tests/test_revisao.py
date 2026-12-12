import json

from conftest import TOKEN_JOAO


def _json(resultado):
    return json.loads(resultado["content"][0]["text"])


def _texto(resultado):
    return resultado["content"][0]["text"]


def test_ferramentas_de_revisao_listadas_e_com_escopo_videos(montar):
    _, s = montar()
    s.iniciar()
    nomes = {t["name"] for t in s.corpo(s.pedir("tools/list"))["result"]["tools"]}
    assert {"revisao_listar", "revisao_mover"} <= nomes
    _, joao = montar(TOKEN_JOAO)   # só voz
    joao.iniciar()
    r = joao.chamar("revisao_listar", {"cliente": "acme"})
    assert r["isError"] and "PROIBIDO" in _texto(r)


def test_listar_traz_status_e_ultimo_motivo(montar):
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("revisao_listar", {"cliente": "acme"}))
    v1 = next(v for v in r["versoes"] if v["versao"] == "v1.mp4")
    assert v1["status"] == "reprovado" and v1["ultimo_motivo_reprovacao"] == "logo cortado"
    r = _json(s.chamar("revisao_listar", {"cliente": "acme", "projeto": "outro"}))
    assert r["versoes"] == []


def test_listar_marca_de_outro_igual_a_inexistente(montar, central):
    _, s = montar()
    s.iniciar()
    alheia = s.chamar("revisao_listar", {"cliente": "ldelinda"})        # existe, mas não é deste token
    assert ("GET", "/revisao") not in central.recebidos                  # nem chega a perguntar à central
    inexistente = s.chamar("revisao_listar", {"cliente": "naoexiste"})
    acme_sumiu = central.revisao.pop("acme")
    sem_versoes = s.chamar("revisao_listar", {"cliente": "acme"})       # liberada, mas a central não acha
    central.revisao["acme"] = acme_sumiu
    torto = s.chamar("revisao_listar", {"cliente": "../acme"})
    for r, nome in ((alheia, "ldelinda"), (inexistente, "naoexiste"), (sem_versoes, "acme"), (torto, "../acme")):
        assert r["isError"] and f"NAO_ENCONTRADO: cliente '{nome}' não encontrado." in _texto(r)
        assert _texto(r).endswith("Seus clientes: acme."), "só as marcas do próprio token aparecem"
    assert _texto(alheia).replace("ldelinda", "X") == _texto(inexistente).replace("naoexiste", "X")


def test_mover_manda_o_nome_do_token(montar, central):
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("revisao_mover", {"cliente": "acme", "projeto": "reel-1", "versao": "v1.mp4",
                                         "para": "revisao"}))
    assert r["status"] == "revisao"
    assert central.movidos[-1] == {"cliente": "acme", "projeto": "reel-1", "versao": "v1.mp4", "para": "revisao",
                                   "motivo": None, "quem": "hermes-david"}


def test_mover_marca_de_outro_igual_a_inexistente(montar, central):
    _, s = montar()
    s.iniciar()
    alheia = s.chamar("revisao_mover", {"cliente": "ldelinda", "projeto": "x", "versao": "v1.mp4", "para": "revisao"})
    inexistente = s.chamar("revisao_mover", {"cliente": "acme", "projeto": "reel-1", "versao": "v9.mp4",
                                             "para": "revisao"})
    assert alheia["isError"] and _texto(alheia) == _texto(inexistente)
    assert _texto(alheia).endswith("NAO_ENCONTRADO: versão não encontrada")
    assert all(m["cliente"] != "ldelinda" for m in central.movidos)


def test_mover_repassa_409_e_valida_entrada(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("revisao_mover", {"cliente": "acme", "projeto": "reel-1", "versao": "v2.mp4", "para": "aprovado"})
    assert r["isError"] and "TRANSICAO_INVALIDA" in _texto(r) and "não pode ir" in _texto(r)
    r = s.chamar("revisao_mover", {"cliente": "acme", "projeto": "reel-1", "versao": "v2.mp4", "para": "lixo"})
    assert r["isError"] and "ENTRADA_INVALIDA" in _texto(r)
    n = len(central.movidos)
    r = s.chamar("revisao_mover", {"cliente": "acme", "projeto": "reel-1", "versao": "v2.mp4", "para": "reprovado",
                                   "motivo": "x" * 501})
    assert r["isError"] and "motivo" in _texto(r)
    assert len(central.movidos) == n


def test_mover_aceita_nome_com_espaco_e_recusa_caminho(montar, central):
    _, s = montar()
    s.iniciar()
    central.revisao["acme"].append({"projeto": "Reel Natal", "versao": "versão final.mp4", "tipo": "entrega",
                                    "status": "produzido", "rotulo": "Produzido", "ultimo_motivo_reprovacao": None,
                                    "historico": []})
    r = _json(s.chamar("revisao_mover", {"cliente": "acme", "projeto": "Reel Natal", "versao": "versão final.mp4",
                                         "para": "revisao"}))
    assert r["status"] == "revisao"
    n = len(central.movidos)
    for ruim in [{"versao": "../v1.mp4"}, {"projeto": "a/b"}, {"versao": "x\y.mp4"}, {"versao": "v1.mov"}]:
        args = {"cliente": "acme", "projeto": "reel-1", "versao": "v1.mp4", "para": "revisao", **ruim}
        r = s.chamar("revisao_mover", args)
        assert r["isError"] and _texto(r).endswith("NAO_ENCONTRADO: versão não encontrada"), ruim
    assert len(central.movidos) == n


def test_nome_do_token_fora_do_padrao_falha_ao_carregar_a_config():
    import pytest
    from pydantic import ValidationError

    from conftest import sha
    from studio_mcp.config import Settings
    base = {"token_sha256": sha("x" * 40), "escopos": ["videos"], "clientes": ["acme"]}
    for nome in ["hermes david", "hermés", "a/b", "x" * 65, ""]:
        with pytest.raises(ValidationError):
            Settings(central_token="v" * 40, segredo_links="k" * 40, clientes={nome: base})
    Settings(central_token="v" * 40, segredo_links="k" * 40, clientes={"hermes-david.2_x": base})


def test_instrucoes_do_quadro_explicam_o_veredito_do_qc(montar):
    from conftest import HOST
    http, s = montar()
    texto = s.iniciar()["result"]["instructions"]
    hermes = http.get("/hermes", headers={"Host": HOST}).text
    d = {f["name"]: f for f in s.corpo(s.pedir("tools/list"))["result"]["tools"]}["revisao_listar"]["description"]
    for alvo in (texto, hermes, d):
        for termo in ("aviso_qc", "VERSAO_REPROVADA_QC", "sem conferência"):
            assert termo in alvo, termo
