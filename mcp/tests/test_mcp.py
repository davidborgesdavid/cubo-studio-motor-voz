import base64
import json
import time

from conftest import HOST, TOKEN_HERMES, TOKEN_JOAO, TOKEN_SEM_VOZ

from studio_mcp.links import assinar, verificar


def texto(resultado: dict) -> str:
    return next(c["text"] for c in resultado["content"] if c["type"] == "text")


# ---- acesso ---------------------------------------------------------------------------------------------------

def test_mcp_sem_token_401(montar):
    http, _ = montar(None)
    r = http.post("/mcp", headers={"Host": HOST}, json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert r.status_code == 401


def test_mcp_token_errado_401(montar):
    _, s = montar("errado" * 8)
    assert s.pedir("initialize").status_code == 401


def test_rota_desconhecida_404(montar):
    http, _ = montar()
    assert http.get("/arquivos/entrada/x", headers={"Host": HOST}).status_code == 404


def test_saude_sem_token(montar):
    http, _ = montar(None)
    assert http.get("/saude", headers={"Host": HOST}).json() == {"ok": True}


def test_instrucoes_hermes_publicas_sem_segredo(montar):
    http, _ = montar(None)
    r = http.get("/hermes", headers={"Host": HOST})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    assert "https://studio-mcp.cubosuite.com.br/mcp" in r.text and "${CUBO_STUDIO_MCP_TOKEN}" in r.text
    assert TOKEN_HERMES not in r.text


def test_lista_as_ferramentas_de_voz(montar):
    _, s = montar()
    s.iniciar()
    nomes = {t["name"] for t in s.corpo(s.pedir("tools/list"))["result"]["tools"]}
    assert {"falar", "listar_vozes", "resultado_fala", "clonar_voz", "estado_estudio", "desenhar_voz",
            "resultado_desenho"} <= nomes


def test_token_sem_escopo_de_voz_e_recusado(montar):
    _, s = montar(TOKEN_SEM_VOZ)
    s.iniciar()
    res = s.chamar("estado_estudio")
    assert res["isError"] and "PROIBIDO" in texto(res)


# ---- voz ------------------------------------------------------------------------------------------------------

def test_falar_devolve_audio_embutido_e_link(montar, central):
    http, s = montar()
    s.iniciar()
    res = s.chamar("falar", {"texto": "Olá", "voz": "David"})
    assert not res.get("isError"), res
    resumo = json.loads(texto(res))
    audio = next(c for c in res["content"] if c["type"] == "audio")
    assert base64.b64decode(audio["data"]) == b"ID3-audio"
    assert resumo["url"].startswith("https://studio-mcp.cubosuite.com.br/a/") and resumo["url"].endswith("/fala.mp3")
    caminho_url = resumo["url"].split("cubosuite.com.br", 1)[1]
    baixado = http.get(caminho_url, headers={"Host": HOST})
    assert baixado.status_code == 200 and baixado.content == b"ID3-audio"
    job = next(iter(central.jobs.values()))
    # pronuncia_cliente: a única marca do hermes-david (é ela que conta na cota)
    assert job["parametros"] == {"voz": "David", "texto": "Olá", "idioma": "pt", "formato": "mp3", "cliente": "cubo",
                                 "pronuncia_cliente": "acme"}


def test_falar_com_versao_manda_a_versao_ao_motor(montar, central):
    _, s = montar()
    s.iniciar()
    res = s.chamar("falar", {"texto": "Olá", "voz": "Helena", "versao": "v2"})
    assert not res.get("isError"), res
    job = next(iter(central.jobs.values()))
    assert job["parametros"]["versao"] == "v2"


def test_falar_recusa_versao_fora_do_formato(montar, central):
    _, s = montar()
    s.iniciar()
    res = s.chamar("falar", {"texto": "Olá", "voz": "Helena", "versao": "2"})
    assert res["isError"] and "ENTRADA_INVALIDA" in texto(res)
    assert not central.jobs


def test_falar_lento_devolve_job_id_e_resultado_fala_entrega(montar, central):
    _, s = montar()
    s.iniciar()
    central.lento = True
    resumo = json.loads(texto(s.chamar("falar", {"texto": "Oi", "voz": "David", "esperar_s": 0})))
    assert resumo["job_id"] and "resultado_fala" in resumo["aviso"]
    central.lento = False
    res = s.chamar("resultado_fala", {"job_id": resumo["job_id"]})
    assert any(c["type"] == "audio" for c in res["content"])


def test_falar_na_janela_de_producao_explica(montar, central):
    _, s = montar()
    s.iniciar()
    central.erro_criar = (423, {"codigo": "JANELA_PRODUCAO", "mensagem": "horário da produção",
                                "detalhes": {"libera_em": "2026-12-04T13:00:00-03:00"}})
    res = s.chamar("falar", {"texto": "Oi", "voz": "David"})
    assert res["isError"] and "2026-12-04T13:00" in texto(res)


def test_listar_vozes(montar):
    _, s = montar()
    s.iniciar()
    res = s.chamar("listar_vozes")
    assert "David" in texto(res)


def test_clonar_voz_envia_amostra_para_trabalho_hermes(montar, central):
    _, s = montar()
    s.iniciar()
    amostra = base64.b64encode(b"RIFF-wav").decode()
    res = s.chamar("clonar_voz", {"nome": "David", "amostra_base64": amostra, "nome_arquivo": "a.wav",
                                  "consentimento": True})
    assert not res.get("isError"), res
    enviados = [k for k in central.arquivos if k.startswith("trabalho/hermes/")]
    assert len(enviados) == 1 and central.arquivos[enviados[0]] == b"RIFF-wav"
    job = next(j for j in central.jobs.values() if j["capacidade"] == "clonar-voz")
    assert job["entradas"] == enviados


def test_clonar_voz_sem_consentimento_recusa(montar, central):
    _, s = montar()
    s.iniciar()
    res = s.chamar("clonar_voz", {"nome": "X", "amostra_base64": "AAAA", "nome_arquivo": "a.wav",
                                  "consentimento": False})
    assert res["isError"] and "CONSENTIMENTO" in texto(res)
    assert not central.jobs


def test_limite_de_jobs_por_hora(montar):
    _, s = montar()
    s.iniciar()
    for _ in range(5):
        assert not s.chamar("falar", {"texto": "a", "voz": "David"}).get("isError")
    res = s.chamar("falar", {"texto": "a", "voz": "David"})
    assert res["isError"] and "LIMITE" in texto(res)


# ---- links ----------------------------------------------------------------------------------------------------

def test_link_adulterado_ou_expirado_404(montar):
    http, _ = montar()
    bom = assinar("k" * 40, "trabalho/j/saida/fala.mp3", 24)
    corpo, assinatura = bom.split(".")
    outro = assinar("k" * 40, "entrada/segredo.txt", 24).split(".")[0]
    assert http.get(f"/a/{outro}.{assinatura}/x", headers={"Host": HOST}).status_code == 404
    velho = assinar("k" * 40, "trabalho/j/saida/fala.mp3", 1, agora=time.time() - 7200)
    assert http.get(f"/a/{velho}/fala.mp3", headers={"Host": HOST}).status_code == 404


def test_link_ida_e_volta():
    token = assinar("k" * 40, "trabalho/j/saida/fala.mp3", 24)
    assert verificar("k" * 40, token) == "trabalho/j/saida/fala.mp3"
    assert verificar("x" * 40, token) is None


# ---- dono dos jobs, cancelamento, clonagem e configuração -------------------------------------------------------

def test_resultado_fala_de_outro_cliente_e_recusado(montar, central):
    _, david = montar()
    david.iniciar()
    central.lento = True
    job_id = json.loads(texto(david.chamar("falar", {"texto": "Oi", "voz": "David", "esperar_s": 0})))["job_id"]
    assert central.jobs[job_id]["cliente"] == "hermes-david"
    central.lento = False
    _, joao = montar(TOKEN_JOAO)
    joao.iniciar()
    res = joao.chamar("resultado_fala", {"job_id": job_id})
    assert res["isError"] and "NAO_ENCONTRADO" in texto(res)
    assert not any(c["type"] == "audio" for c in res["content"])
    res = joao.chamar("cancelar_fala", {"job_id": job_id})
    assert res["isError"] and not central.jobs[job_id].get("cancelado")


def test_estado_nao_mostra_jobs_de_outros_clientes(montar, central):
    _, david = montar()
    david.iniciar()
    central.lento = True
    meu = json.loads(texto(david.chamar("falar", {"texto": "Oi", "voz": "David", "esperar_s": 0})))["job_id"]
    central.na_fila = True
    _, joao = montar(TOKEN_JOAO)
    joao.iniciar()
    estado = json.loads(texto(joao.chamar("estado_estudio")))
    assert estado["fila"] == [] and estado["fila_total"] == 1 and estado["trava"] == {"ocupada": True}
    estado = json.loads(texto(david.chamar("estado_estudio")))
    assert [f["id"] for f in estado["fila"]] == [meu]
    assert "ffff" not in json.dumps(estado)  # nem dentro da etapa
    assert central.estado_pedidos[-2:] == ["hermes-joao", "hermes-david"]  # o MCP manda o usuário à central


def test_cancelar_fala_do_proprio_cliente(montar, central):
    _, s = montar()
    s.iniciar()
    central.lento = True
    job_id = json.loads(texto(s.chamar("falar", {"texto": "Oi", "voz": "David", "esperar_s": 0})))["job_id"]
    res = s.chamar("cancelar_fala", {"job_id": job_id})
    assert not res.get("isError"), res
    assert central.jobs[job_id]["cancelado"] is True


def test_clonar_voz_exige_escopo_voz_clonar(montar, central):
    _, joao = montar(TOKEN_JOAO)
    joao.iniciar()
    amostra = base64.b64encode(b"RIFF-wav").decode()
    res = joao.chamar("clonar_voz", {"nome": "David", "amostra_base64": amostra, "nome_arquivo": "a.wav",
                                     "consentimento": True, "adicionar": True})
    assert res["isError"] and "voz-clonar" in texto(res)
    assert not central.jobs and not central.arquivos


def test_host_desconhecido_no_mcp_e_recusado(montar):
    http, s = montar()
    r = http.post("/mcp", headers={**s.base, "Host": "evil.example"},
                  json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code in (400, 421)


def test_mcp_hosts_vazio_usa_o_padrao(monkeypatch):
    from studio_mcp.config import Settings

    monkeypatch.setenv("MCP_HOSTS", "")
    monkeypatch.setenv("MCP_URL_PUBLICA", "")
    cfg = Settings(central_token="v" * 40, segredo_links="k" * 40,
                   clientes={"a": {"token_sha256": "0" * 64, "escopos": ["voz"]}})
    assert cfg.hosts == ["studio-mcp.cubosuite.com.br"]
    assert cfg.url_publica == "https://studio-mcp.cubosuite.com.br"


def test_etapa_com_id_de_outro_job_e_mascarada(montar, central):
    _, s = montar()
    s.iniciar()
    central.lento = True
    central.na_fila = True
    central.etapa = "aguardando o job j_20261203_000000_ffff (falar) terminar"
    resumo = json.loads(texto(s.chamar("falar", {"texto": "Oi", "voz": "David", "esperar_s": 0})))
    assert "j_20261203_000000_ffff" not in resumo["etapa"] and "outro job" in resumo["etapa"]
    estado = json.loads(texto(s.chamar("estado_estudio")))
    assert all("j_20261203_000000_ffff" not in f["etapa"] for f in estado["fila"])


# ---- desenhar voz ---------------------------------------------------------------------------------------------

def test_desenhar_voz_previa_com_audio_e_link(montar, central):
    _, s = montar(TOKEN_JOAO)  # escopo só "voz": prévia pode
    s.iniciar()
    res = s.chamar("desenhar_voz", {"descricao": "Locutor paulistano, 35 anos", "variacoes": 2})
    assert not res.get("isError"), res
    corpo = json.loads(texto(res))
    assert corpo["previas"][0]["url"].endswith("/previa-s0.mp3")
    assert base64.b64decode(next(c for c in res["content"] if c["type"] == "audio")["data"]) == b"ID3-previa"
    job = next(iter(central.jobs.values()))
    assert job["capacidade"] == "desenhar-voz" and job["cliente"] == "hermes-joao"
    assert job["parametros"] == {"descricao": "Locutor paulistano, 35 anos", "semente": 0, "variacoes": 2,
                                 "idioma": "pt", "formato": "mp3"}


def test_desenhar_voz_com_nome_exige_permissao_de_cadastrar(montar, central):
    _, s = montar(TOKEN_JOAO)
    s.iniciar()
    res = s.chamar("desenhar_voz", {"descricao": "Locutor", "nome": "Locutor BR", "semente": 7})
    assert res["isError"] and "PROIBIDO" in texto(res)
    assert not central.jobs


def test_desenhar_voz_cria_com_permissao_e_resultado_desenho(montar, central):
    _, s = montar()
    s.iniciar()
    central.lento = True
    pend = json.loads(texto(s.chamar("desenhar_voz", {"descricao": "Locutor", "nome": "Locutor BR",
                                                      "semente": 7, "esperar_s": 0})))
    assert "resultado_desenho" in pend["aviso"]
    job = central.jobs[pend["job_id"]]
    assert job["parametros"]["nome"] == "Locutor BR" and job["parametros"]["semente"] == 7
    central.lento = False
    res = s.chamar("resultado_desenho", {"job_id": pend["job_id"]})
    assert not res.get("isError") and json.loads(texto(res))["job_id"] == pend["job_id"]
    # resultado_desenho não serve para jobs de outra capacidade
    falar = json.loads(texto(s.chamar("falar", {"texto": "a", "voz": "David"})))
    assert s.chamar("resultado_desenho", {"job_id": falar["job_id"]})["isError"]


# ---- cliente_voz: o dono das vozes vem do token, nunca do Hermes ------------------------------------------------

def _ultimo(central, capacidade):
    return [j for j in central.jobs.values() if j["capacidade"] == capacidade][-1]


def test_cliente_voz_vai_ao_motor_em_todas_as_ferramentas_de_voz(montar, central):
    _, s = montar()
    s.iniciar()
    assert not s.chamar("listar_vozes").get("isError")
    assert not s.chamar("falar", {"texto": "Oi", "voz": "David Borges"}).get("isError")
    assert not s.chamar("desenhar_voz", {"descricao": "feminina, jovem"}).get("isError")
    amostra = base64.b64encode(b"RIFF-wav").decode()
    assert not s.chamar("clonar_voz", {"nome": "David", "amostra_base64": amostra, "nome_arquivo": "a.wav",
                                       "consentimento": True}).get("isError")
    for cap in ("listar-vozes", "falar", "desenhar-voz", "clonar-voz"):
        job = _ultimo(central, cap)
        assert job["parametros"]["cliente"] == "cubo", cap
        assert job["cliente"] == "hermes-david", cap   # o dono do job continua sendo o Hermes


def test_hermes_nao_escolhe_o_cliente_voz(montar, central):
    _, s = montar()
    s.iniciar()
    # em falar, `cliente` é a marca do texto (só o dicionário de pronúncia): o dono das vozes continua o do token
    s.chamar("falar", {"texto": "Oi", "voz": "X", "cliente": "acme"})
    assert s.chamar("falar", {"texto": "Oi", "voz": "X", "cliente": "outro"})["isError"]
    s.chamar("listar_vozes", {"cliente": "outro"})
    voz = [j for j in central.jobs.values() if j["capacidade"] in ("falar", "listar-vozes")]
    assert len(voz) == 2 and all(j["parametros"].get("cliente") == "cubo" for j in voz)
    nomes = s.corpo(s.pedir("tools/list"))["result"]["tools"]
    for t in nomes:
        if t["name"] in ("listar_vozes", "desenhar_voz", "clonar_voz"):
            assert "cliente" not in t["inputSchema"].get("properties", {}), t["name"]


def test_sem_cliente_voz_o_motor_so_ve_as_compartilhadas(montar, central):
    _, s = montar(TOKEN_JOAO)
    s.iniciar()
    s.chamar("listar_vozes")
    s.chamar("falar", {"texto": "Oi", "voz": "Doce"})
    assert all("cliente" not in j["parametros"] for j in central.jobs.values())


def test_clonar_sem_cliente_voz_e_recusado(montar, central):
    from conftest import TOKEN_SEM_DONO
    _, s = montar(TOKEN_SEM_DONO)
    s.iniciar()
    amostra = base64.b64encode(b"RIFF-wav").decode()
    res = s.chamar("clonar_voz", {"nome": "X", "amostra_base64": amostra, "nome_arquivo": "a.wav", "consentimento": True})
    assert res["isError"] and "este token não pode clonar voz: falta cliente_voz na configuração" in texto(res)
    assert not central.jobs and not any(k.startswith("trabalho/hermes/") for k in central.arquivos)


def test_cliente_voz_validado():
    import pytest
    from pydantic import ValidationError
    from studio_mcp.config import Cliente
    base = {"token_sha256": "a" * 64, "escopos": ["voz"]}
    assert Cliente(**base).cliente_voz is None
    assert Cliente(**base, cliente_voz="cubo").cliente_voz == "cubo"
    for ruim in ("Cubo", "../cubo", "", "-x", "a" * 51, "cu bo"):
        with pytest.raises(ValidationError):
            Cliente(**base, cliente_voz=ruim)
