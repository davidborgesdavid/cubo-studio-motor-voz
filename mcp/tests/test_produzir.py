import json

from conftest import HOST, TOKEN_JOAO


def _json(resultado):
    return json.loads(resultado["content"][0]["text"])


def _job(central):
    return next(j for j in central.jobs.values() if j["capacidade"] == "videos-produzir")


def test_produzir_cria_job_com_projeto_tirado_da_fonte_e_devolve_a_previa(montar, central):
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel-abril.mov"}))
    job = _job(central)
    assert job["parametros"] == {"cliente": "acme", "projeto": "reel-abril", "fonte": "acme-reel-abril.mov"}
    assert job["cliente"] == "hermes-david"
    assert r["estado"] == "previa" and r["previa"]["url"].startswith("https://studio-mcp.cubosuite.com.br/a/")
    assert (r["duracao_s"], r["receita"], r["projeto"]) == (31.5, "pergunta", "reel-abril")
    assert "entregar" in r["aviso"] and "pendencias" not in r
    assert job["estimativa_s"] == 1200, "a fila da central usa a estimativa para não invadir o horário da produção"


def test_produzir_pendente_devolve_pendencias_e_como_continuar(montar, central):
    central.produzir = {"estado": "pendente", "parou_antes_de": "camera", "receita": "pergunta", "motor": "seca",
                        "feitas": [{"etapa": "audio"}],
                        "pendencias": [{"chave": "audio.denoise", "sugestao": -42, "pergunta": "ruído?"}]}
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel.mov"}))
    assert r["estado"] == "pendente" and r["pendencias"][0]["chave"] == "audio.denoise"
    assert "decisoes" in r["aviso"] and "previa" not in r
    assert "espere o ok" in r["aviso"], "roteiro: o Claude propõe, o usuário aprova antes de retomar"


def test_produzir_repassa_decisoes_receita_e_voz(montar, central):
    _, s = montar()
    s.iniciar()
    meu = "j_20261203_120000_aaaa"
    central.jobs[meu] = {"id": meu, "capacidade": "falar", "cliente": "hermes-david", "saidas": []}
    s.chamar("produzir", {"cliente": "acme", "projeto": "nar", "receita": "narrado", "voz": "Camila Souza",
                          "decisoes": {"narracao_job": meu, "cta": True}})
    assert _job(central)["parametros"] == {"cliente": "acme", "projeto": "nar", "receita": "narrado",
                                           "voz": "Camila Souza", "decisoes": {"narracao_job": meu, "cta": True}}


def test_produzir_recusas(montar, central):
    _, s = montar()
    s.iniciar()
    alheio = "j_20261203_120000_bbbb"
    central.jobs[alheio] = {"id": alheio, "capacidade": "falar", "cliente": "hermes-joao", "saidas": []}
    for args, codigo in (
        ({"cliente": "ldelinda", "fonte": "ldelinda-x.mov"}, "NAO_ENCONTRADO"),
        ({"cliente": "acme", "fonte": "../x.mov"}, "ENTRADA_INVALIDA"),
        ({"cliente": "acme"}, "ENTRADA_INVALIDA"),
        ({"cliente": "acme", "projeto": "Reel_1"}, "ENTRADA_INVALIDA"),
        ({"cliente": "acme", "fonte": "acme-x.mov", "decisoes": {"cor": "hable"}}, "ENTRADA_INVALIDA"),
        ({"cliente": "acme", "fonte": "acme-x.mov", "decisoes": {"roteiro": "x" * 40_000}}, "ENTRADA_INVALIDA"),
        ({"cliente": "acme", "projeto": "nar", "decisoes": {"narracao_job": alheio}}, "NAO_ENCONTRADO"),
    ):
        r = s.chamar("produzir", args)
        assert r["isError"] and codigo in r["content"][0]["text"], args
    assert not any(j["capacidade"] == "videos-produzir" for j in central.jobs.values())
    _, joao = montar(TOKEN_JOAO)
    joao.iniciar()
    assert joao.chamar("produzir", {"cliente": "acme", "fonte": "acme-x.mov"})["isError"]


def test_produzir_varios_arquivos_vao_em_fontes_na_ordem_e_o_projeto_sai_da_primeira(montar, central):
    _, s = montar()
    s.iniciar()
    lista = ["acme-reel-parte2.mov", "acme-reel-parte1.mp4", "acme-reel-parte3.mov"]
    r = _json(s.chamar("produzir", {"cliente": "acme", "fontes": lista}))
    assert _job(central)["parametros"] == {"cliente": "acme", "projeto": "reel-parte2", "fontes": lista}
    assert r["estado"] == "previa"
    # sem limite de quantidade (o motor tem as guardas do bruto: duração, disco, tempo)
    central.jobs.clear()
    muitas = [f"acme-parte-{i:03d}.mov" for i in range(300)]
    s.chamar("produzir", {"cliente": "acme", "fontes": muitas, "projeto": "longo"})
    assert _job(central)["parametros"]["fontes"] == muitas


def test_produzir_pendente_de_varios_arquivos_ensina_a_mandar_a_lista_inteira_ou_so_o_projeto(montar, central):
    central.produzir = {"estado": "pendente", "parou_antes_de": "camera", "receita": "pergunta", "motor": "seca",
                        "feitas": [], "pendencias": [{"chave": "audio.denoise", "sugestao": -42, "pergunta": "ruído?"}]}
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("produzir", {"cliente": "acme", "fontes": ["acme-a.mov", "acme-b.mov"]}))
    assert "a mesma lista inteira em `fontes`, ou só o `projeto`" in r["aviso"] and "nunca só um dos arquivos" in r["aviso"]
    # a rodada das decisões só com o projeto: o motor segue a emenda
    central.jobs.clear()
    s.chamar("produzir", {"cliente": "acme", "projeto": "a", "decisoes": {"audio.denoise": -42}})
    assert _job(central)["parametros"] == {"cliente": "acme", "projeto": "a", "decisoes": {"audio.denoise": -42}}


def test_produzir_fontes_com_um_item_vira_fonte(montar, central):
    _, s = montar()
    s.iniciar()
    s.chamar("produzir", {"cliente": "acme", "fontes": ["acme-reel.mov"]})
    assert _job(central)["parametros"] == {"cliente": "acme", "projeto": "reel", "fonte": "acme-reel.mov"}


def test_produzir_fontes_recusas(montar, central):
    _, s = montar()
    s.iniciar()
    for args, trecho in (
        ({"cliente": "acme", "fonte": "acme-a.mov", "fontes": ["acme-b.mov", "acme-c.mov"]}, "não os dois"),
        ({"cliente": "acme", "fontes": []}, "lista com o nome_final"),
        ({"cliente": "acme", "fontes": ["acme-a.mov", "acme-a.mov"]}, "repetido (acme-a.mov)"),
        ({"cliente": "acme", "fontes": ["acme-a.mov", "ldelinda-b.mov"]}, "bruto de acme"),
        ({"cliente": "acme", "fontes": ["acme-a.mov", "../b.mov"]}, "fontes item 2"),
        ({"cliente": "acme", "fontes": [f"acme-{i:0140d}.mov" for i in range(1500)]}, "grande demais"),
    ):
        r = s.chamar("produzir", args)
        assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"] and trecho in r["content"][0]["text"], args
    assert not any(j["capacidade"] == "videos-produzir" for j in central.jobs.values())


def test_video_nao_roda_produzir_nem_receber(montar, central):
    _, s = montar()
    s.iniciar()
    for comando in ("produzir", "receber"):
        r = s.chamar("video", {"comando": comando, "cliente": "acme", "projeto": "reel"})
        assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"], comando


def test_resultado_video_formata_o_produzir(montar, central):
    _, s = montar()
    s.iniciar()
    central.lento = True
    r = _json(s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel.mov", "esperar_s": 0}))
    assert r["status"] == "rodando" and "resultado_video" in r["aviso"]
    central.lento = False
    r = _json(s.chamar("resultado_video", {"job_id": r["job_id"]}))
    assert r["comando"] == "produzir" and r["estado"] == "previa"


def test_instrucoes_descrevem_o_fluxo_do_bruto_a_previa(montar):
    http, s = montar()
    texto = s.iniciar()["result"]["instructions"]
    for termo in ("enviar_arquivo", "resultado_envio", "trazer_arquivo", "produzir", "pendencias", "decisoes",
                  "Execução de código", "narracao_job", "entregar(cliente"):
        assert termo in texto, termo
    hermes = http.get("/hermes", headers={"Host": HOST}).text
    for termo in ("enviar_arquivo", "trazer_arquivo", "resultado_envio", "produzir"):
        assert f"`{termo}`" in hermes, termo
    assert "Do bruto à prévia" in hermes
    frase = "mostre o roteiro proposto e espere o ok antes de chamar produzir de novo"  # decisão do David (07/12)
    assert frase in texto and frase in hermes


def test_produzir_recusa_bruto_de_outra_marca(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("produzir", {"cliente": "acme", "fonte": "beta-reel.mov"})
    assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"] and "acme-" in r["content"][0]["text"]
    assert not any(j["capacidade"] == "videos-produzir" for j in central.jobs.values())


def test_fonte_que_ja_veio_com_o_prefixo_vale_e_o_projeto_tira_um_prefixo_so(montar, central):
    """O envio não duplica o prefixo (prospecta-teste-motor.mp4 → brutos/prospecta-teste-motor.mp4)."""
    _, s = montar()
    s.iniciar()
    _json(s.chamar("produzir", {"cliente": "acme", "fonte": "acme-teste-motor.mp4"}))
    assert _job(central)["parametros"] == {"cliente": "acme", "projeto": "teste-motor", "fonte": "acme-teste-motor.mp4"}


def test_instrucoes_explicam_o_prefixo_do_cliente_no_nome_final(montar):
    http, s = montar()
    texto = s.iniciar()["result"]["instructions"]
    hermes = http.get("/hermes", headers={"Host": HOST}).text
    for t in (texto, hermes):
        assert "<cliente>-<nome>" in t and "o prefixo não se repete" in t


# auditoria 07/12 (C1/C2 do motor): a prévia só sai com o QC aprovado; avisos de todas as etapas chegam ao Claude
ROTULO = "REPROVADA – não enviar ao cliente"
SAIDAS = [{"acao": "corrigir", "como": "decisoes.roteiro"}, {"acao": "edicao", "como": "descartar ou manter"},
          {"acao": "humano", "como": "chame um humano"}]


def _reprovado(central, **extra):
    central.produzir = {"estado": "reprovado", "receita": "pergunta", "motor": "seca", "feitas": [{"etapa": "previa"}],
                        "problemas": ["[00:03] tela preta por 1.2 s"], "previa_reprovada": ".tmp/previa-1.mp4",
                        "rotulo": ROTULO, "pergunta": "A prévia foi REPROVADA no QC ([00:03] tela preta). Pergunte.",
                        "saidas": SAIDAS,
                        "avisos": [{"etapa": "build", "nivel": "aviso", "texto": "título longo"}],
                        "qc": {"veredito": "REPROVADO", "problemas": ["[00:03] tela preta por 1.2 s"], "avisos": []},
                        **extra}


# revisão 08/12 (I3 do motor): a prévia reprovada volta marcada, com a pergunta e as saídas — nunca como pronta
def test_produzir_reprovado_devolve_a_previa_marcada_com_pergunta_e_saidas(montar, central, cfg):
    from studio_mcp.links import verificar
    _reprovado(central)
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel.mov"}))
    assert r["estado"] == "reprovado" and r["problemas"] == ["[00:03] tela preta por 1.2 s"]
    assert r["qc"]["veredito"] == "REPROVADO" and r["avisos"][0]["texto"] == "título longo"
    assert "previa" not in r, "prévia reprovada não sai como se estivesse pronta"
    marcada = r["previa_reprovada"]
    assert marcada["nome"] == "previa-REPROVADA.mp4" and marcada["rotulo"] == ROTULO
    # mesma proteção dos links de prévia: assinado (HMAC), servido em /a/, expira em link_horas
    assert marcada["url"].startswith("https://studio-mcp.cubosuite.com.br/a/")
    assert marcada["url"].endswith("/previa-REPROVADA.mp4") and r["url_expira_em_horas"] == cfg.link_horas
    token = marcada["url"].split("/a/", 1)[1].split("/", 1)[0]
    caminho = verificar(cfg.segredo_links.get_secret_value(), token)
    assert caminho == f"trabalho/{r['job_id']}/saida/arquivos/previa-REPROVADA.mp4"
    import time
    assert verificar(cfg.segredo_links.get_secret_value(), token, agora=time.time() + cfg.link_horas * 3600 + 60) is None
    assert (r["rotulo"], r["pergunta"], r["saidas"]) == (ROTULO, central.produzir["pergunta"], SAIDAS)
    assert "não envie ao cliente" in r["aviso"].lower() and "saidas" in r["aviso"]


def test_produzir_reprovado_sem_arquivo_marcado_nao_vira_link(montar, central):
    """Só o arquivo marcado -REPROVADA vira link; motor antigo (previa.mp4 sem marca) ou rótulo ausente: sem link."""
    _reprovado(central, rotulo=None)
    _, s = montar()
    s.iniciar()
    jid = _json(s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel.mov", "esperar_s": 0}))["job_id"]
    central.jobs[jid]["saidas"] = [f"trabalho/{jid}/saida/resultado.json", f"trabalho/{jid}/saida/arquivos/previa.mp4"]
    r = _json(s.chamar("resultado_video", {"job_id": jid}))
    assert r["previa_reprovada"] is None and "previa" not in r
    assert r["rotulo"] == ROTULO, "o rótulo vem do motor; na falta dele, o da central"


def test_produzir_previa_traz_avisos_e_qc(montar, central):
    central.produzir = {**(central.produzir or {}), "avisos": [{"etapa": "audio", "nivel": "aviso", "texto": "ruído alto"}],
                        "qc": {"veredito": "COM AVISOS", "problemas": [], "avisos": ["loudness"]}}
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel.mov"}))
    assert r["estado"] == "previa" and r["avisos"][0]["texto"] == "ruído alto" and r["qc"]["veredito"] == "COM AVISOS"


def test_instrucoes_e_produzir_explicam_avisos_qc_e_reprovado(montar):
    http, s = montar()
    texto = s.iniciar()["result"]["instructions"]
    hermes = http.get("/hermes", headers={"Host": HOST}).text
    ferramentas = {f["name"]: f for f in s.corpo(s.pedir("tools/list"))["result"]["tools"]}
    for alvo in (texto, hermes):
        for termo in ("avisos", "qc", "reprovado"):
            assert termo in alvo, termo
    d = ferramentas["produzir"]["description"]
    for termo in ("avisos", "qc", "reprovado"):
        assert termo in d, termo


def test_instrucoes_explicam_a_previa_reprovada_e_a_entrega_sem_forcar(montar):
    """Reprovado: link marcado + pergunta → mostrar ao usuário, nunca ao cliente, oferecer as saídas; entregar pelo MCP
    não força (o humano força pelo painel); master não é remoto; TRAVADO e ENTRADA_INVALIDA."""
    http, s = montar()
    texto = s.iniciar()["result"]["instructions"]
    hermes = http.get("/hermes", headers={"Host": HOST}).text
    d = {f["name"]: f for f in s.corpo(s.pedir("tools/list"))["result"]["tools"]}["produzir"]["description"]
    for alvo in (texto, hermes, d):
        for termo in ("REPROVADA", "nunca ao cliente", "pergunta", "saidas"):
            assert termo in alvo, termo
    for alvo in (texto, hermes):
        for termo in ("forcar", "painel", "TRAVADO", "ENTRADA_INVALIDA", "nunca apague a trava"):
            assert termo in alvo, termo
        assert "master" not in alvo.replace("masterização", "")


def test_produzir_decisao_edicao_descartar_ou_manter(montar, central):
    _, s = montar()
    s.iniciar()
    s.chamar("produzir", {"cliente": "acme", "projeto": "reel", "decisoes": {"edicao": "manter"}})
    assert _job(central)["parametros"]["decisoes"] == {"edicao": "manter"}
    r = s.chamar("produzir", {"cliente": "acme", "projeto": "reel", "decisoes": {"edicao": "apagar"}})
    assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"]
    from studio_mcp.ferramentas.videos import DECISOES
    assert "edicao" in DECISOES
