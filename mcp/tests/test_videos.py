import json

from conftest import TOKEN_JOAO


def _json(resultado):
    return json.loads(resultado["content"][0]["text"])


def test_ferramentas_de_video_so_para_quem_tem_o_escopo(montar):
    _, s = montar()
    s.iniciar()
    nomes = {t["name"] for t in s.corpo(s.pedir("tools/list"))["result"]["tools"]}
    assert {"meus_clientes", "comandos_video", "video", "resultado_video", "cancelar_video"} <= nomes
    _, joao = montar(TOKEN_JOAO)
    joao.iniciar()
    r = joao.chamar("meus_clientes")
    assert r["isError"] and "PROIBIDO" in r["content"][0]["text"]


def test_meus_clientes_e_comandos(montar):
    _, s = montar()
    s.iniciar()
    assert [c["cliente"] for c in _json(s.chamar("meus_clientes"))["clientes"]] == ["acme"]
    comandos = _json(s.chamar("comandos_video"))["comandos"]
    assert comandos["previa"] == {"pede": "projeto", "pesado": True, "altera": True,
                                  "opcoes": {"de": {"type": "string"}}}
    assert comandos["receitas"]["altera"] is False
    assert comandos["receitas"]["pede"] == "cliente"


def test_video_roda_no_cliente_liberado_e_devolve_links(montar, central):
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("video", {"comando": "render", "cliente": "acme", "projeto": "reel-1"}))
    assert r["status"] == "concluido" and r["projeto"] == "reel-1"
    assert [a["nome"] for a in r["arquivos"]] == ["output-v1.mp4"]
    assert r["arquivos"][0]["url"].startswith("https://studio-mcp.cubosuite.com.br/a/")
    job = next(iter(central.jobs.values()))
    assert job["capacidade"] == "videos-render" and job["cliente"] == "hermes-david"
    assert job["parametros"] == {"cliente": "acme", "projeto": "reel-1"}


def test_video_recusa_cliente_de_outro_hermes(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("video", {"comando": "build", "cliente": "ldelinda", "projeto": "x"})
    assert r["isError"] and "NAO_ENCONTRADO" in r["content"][0]["text"]
    r = s.chamar("video", {"comando": "build", "cliente": "../acme", "projeto": "x"})
    assert r["isError"]
    assert not any(j["capacidade"] == "videos-build" for j in central.jobs.values())


def test_resultado_video_so_dos_proprios_jobs(montar, central):
    _, s = montar()
    s.iniciar()
    central.lento = True
    r = _json(s.chamar("video", {"comando": "previa", "cliente": "acme", "projeto": "p", "esperar_s": 0}))
    assert r["status"] == "rodando" and "resultado_video" in r["aviso"]
    central.lento = False
    assert _json(s.chamar("resultado_video", {"job_id": r["job_id"]}))["status"] == "concluido"
    falar = central.jobs[r["job_id"]] | {"capacidade": "falar"}
    central.jobs["j_20261203_120000_ffff"] = falar | {"id": "j_20261203_120000_ffff"}
    r2 = s.chamar("resultado_video", {"job_id": "j_20261203_120000_ffff"})
    assert r2["isError"] and "NAO_ENCONTRADO" in r2["content"][0]["text"]


def test_narracao_so_com_job_de_fala_proprio(montar, central):
    _, s = montar()
    s.iniciar()
    meu = "j_20261203_120000_aaaa"
    alheio = "j_20261203_120000_bbbb"
    video = "j_20261203_120000_cccc"
    central.jobs[meu] = {"id": meu, "capacidade": "falar", "cliente": "hermes-david", "saidas": []}
    central.jobs[alheio] = {"id": alheio, "capacidade": "falar", "cliente": "hermes-joao", "saidas": []}
    central.jobs[video] = {"id": video, "capacidade": "videos-previa", "cliente": "hermes-david", "saidas": []}
    for job in (alheio, video, ["x"]):
        r = s.chamar("video", {"comando": "narracao", "cliente": "acme", "projeto": "p", "opcoes": {"job": job}})
        assert r["isError"] and "NAO_ENCONTRADO" in r["content"][0]["text"], job
    assert not any(j["capacidade"] == "videos-narracao" for j in central.jobs.values())
    r = _json(s.chamar("video", {"comando": "narracao", "cliente": "acme", "projeto": "p", "opcoes": {"job": meu}}))
    assert r["status"] == "concluido"
    assert any(j["capacidade"] == "videos-narracao" for j in central.jobs.values())


def test_mcp_so_roda_comandos_da_lista_fechada(montar, central):
    _, s = montar()
    s.iniciar()
    for comando in ("apagar", "alinhar", "inventado"):
        r = s.chamar("video", {"comando": comando, "cliente": "acme", "projeto": "reel-1",
                               "opcoes": {"modo": "tudo"}})
        assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"], comando
    assert central.jobs == {}


def test_comandos_video_nao_lista_o_que_esta_fora_da_lista(montar, central):
    central.caps_extra["videos-apagar"] = {"motores": {"motor-videos": {"pesada": False, "parametros": {
        "properties": {"cliente": {}, "projeto": {}, "modo": {"enum": ["bruto", "tudo"]}}}}}}
    _, s = montar()
    s.iniciar()
    assert "apagar" not in _json(s.chamar("comandos_video"))["comandos"]


def test_nome_com_quebra_de_linha_no_fim_recusado(montar, central):
    _, s = montar()
    s.iniciar()
    for args in ({"comando": "build", "cliente": "acme\n", "projeto": "reel-1"},
                 {"comando": "build", "cliente": "acme", "projeto": "reel-1\n"}):
        r = s.chamar("video", args)
        assert r["isError"] and ("ENTRADA_INVALIDA" in r["content"][0]["text"]
                                 or "NAO_ENCONTRADO" in r["content"][0]["text"]), args
    assert not any(j["capacidade"] == "videos-build" for j in central.jobs.values())


# revisão 08/12 (I1 do motor): a prévia avulsa volta com o veredito do QC; a reprovada, marcada e com o aviso
def test_previa_avulsa_repassa_qc_e_aviso_do_resultado(montar, central):
    central.resultado_extra = {"qc": {"veredito": "REPROVADO", "problemas": ["texto cortado"], "avisos": []},
                               "aviso": "REPROVADA – não enviar ao cliente"}
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("video", {"comando": "previa", "cliente": "acme", "projeto": "reel-1"}))
    assert r["qc"]["veredito"] == "REPROVADO" and r["aviso"] == "REPROVADA – não enviar ao cliente"


def test_resultado_sem_qc_nem_aviso_nao_inventa_os_campos(montar, central):
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("video", {"comando": "build", "cliente": "acme", "projeto": "reel-1"}))
    assert "qc" not in r and "aviso" not in r


def test_master_nao_e_mais_remoto(montar, central):
    from studio_mcp.ferramentas.videos import COMANDOS
    assert "master" not in COMANDOS
    _, s = montar()
    s.iniciar()
    r = s.chamar("video", {"comando": "master", "cliente": "acme", "projeto": "reel-1"})
    assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"]
    assert central.jobs == {}


# revisão 08/12 (I2 do motor): forcar a entrega é decisão humana, só pelo painel (job com origem "painel")
def test_mcp_nunca_manda_forcar_nem_origem(montar, central):
    _, s = montar()
    s.iniciar()
    for opcoes in ({"forcar": True}, {"forcar": False}, {"origem": "painel"}, {"forcar": "sim", "timeout_min": 5}):
        r = s.chamar("video", {"comando": "render", "cliente": "acme", "projeto": "reel-1", "opcoes": opcoes})
        assert r["isError"] and "PROIBIDO" in r["content"][0]["text"] and "painel" in r["content"][0]["text"], opcoes
    assert central.jobs == {}
    _json(s.chamar("video", {"comando": "render", "cliente": "acme", "projeto": "reel-1"}))
    assert central.corpos and all("origem" not in c and "forcar" not in c["parametros"] for c in central.corpos)


def test_travado_vem_com_o_que_fazer(montar, central):
    central.erro_job = {"codigo": "TRAVADO", "mensagem": "outro pp está usando o projeto"}
    _, s = montar()
    s.iniciar()
    r = s.chamar("video", {"comando": "build", "cliente": "acme", "projeto": "reel-1"})
    texto = r["content"][0]["text"]
    assert r["isError"] and "TRAVADO" in texto and "tente de novo" in texto and "nunca apague a trava" in texto


# entregar pelo video pularia as checagens da ferramenta entregar (última prévia, versão, quadro, trava, confirmação)
def test_video_recusa_entregar_e_aponta_a_ferramenta(montar, central):
    _, s = montar()
    s.iniciar()
    for args in ({"comando": "entregar", "cliente": "acme", "projeto": "reel-1"},
                 {"comando": "entregar", "cliente": "acme"},
                 {"comando": "entregar", "cliente": "acme", "projeto": "reel-1", "opcoes": {"versao": "v2"}}):
        r = s.chamar("video", args)
        texto = r["content"][0]["text"]
        assert r["isError"] and "ENTRADA_INVALIDA" in texto and "entregar(cliente, projeto" in texto, args
    assert central.jobs == {}


def test_comandos_video_marca_entregar_com_a_ferramenta_propria(montar, central):
    central.caps_extra["videos-entregar"] = {"motores": {"motor-videos": {"pesada": True, "parametros": {
        "properties": {"cliente": {}, "projeto": {}, "versao": {"type": "string"}}}}}}
    _, s = montar()
    s.iniciar()
    comandos = _json(s.chamar("comandos_video"))["comandos"]
    assert "use a ferramenta entregar" in comandos["entregar"]["nota"]
    assert "nota" not in comandos["previa"]
