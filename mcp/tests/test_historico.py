"""historico: as gerações dos últimos 30 dias (suas e das suas marcas), estrela e link; id alheio nunca sai."""
import json

from conftest import TOKEN_JOAO, TOKEN_SEM_VOZ


def _json(r):
    return json.loads(r["content"][0]["text"])


def _item(jid, quem, marca, **extra):
    return {"id": jid, "capacidade": "falar", "tipo": "voz", "titulo": f"fala {(jid or '')[-4:]}", "marca": marca,
            "quem": quem, "criado_em": "2026-12-12T15:00:00+00:00", "expira_em": "2027-01-11T15:00:00+00:00",
            "guardado": False, "preferida": False, "arquivos": [], **extra}


def test_listar_mostra_os_seus_e_os_das_suas_marcas(montar, central):
    central.historico_itens = [
        _item("j_20261212_150000_aaaa", "hermes-david", "acme"),
        _item("j_20261212_150000_bbbb", "hermes-david", None, guardado=True, expira_em=None),
        _item(None, None, "acme", titulo="de outra pessoa"),
        _item(None, None, "ldelinda", titulo="marca alheia"),
        _item("j_20261212_150000_cccc", "hermes-joao", None, titulo="do joão")]
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("historico", {"tipo": "voz", "periodo": "7", "expirando": True}))
    assert central.historico_params[-1] == {"tipo": "voz", "periodo": "7", "expira": "true", "quem": "hermes-david",
                                            "marcas": "acme"}
    titulos = [i["titulo"] for i in r["itens"]]
    assert titulos == ["fala aaaa", "fala bbbb", "de outra pessoa"] and r["total"] == 3
    meu, guardado, alheio = r["itens"]
    assert meu["job_id"] == "j_20261212_150000_aaaa" and meu["fica_ate"] == "11/01" and meu["cliente"] == "acme"
    assert guardado["fica_ate"] == "guardado (★)" and guardado["guardado"] is True
    assert alheio == {"de_outra_pessoa": True, "titulo": "de outra pessoa", "tipo": "voz", "cliente": "acme",
                      "criado": "12/12 12:00", "fica_ate": "11/01", "guardado": False}
    assert "cccc" not in json.dumps(r)


def test_listar_por_cliente_confere_a_marca(montar, central):
    _, s = montar()
    s.iniciar()
    _json(s.chamar("historico", {"cliente": "acme"}))
    assert central.historico_params[-1] == {"marca": "acme", "quem": "hermes-david", "marcas": "acme"}
    r = s.chamar("historico", {"cliente": "ldelinda"})
    assert r["isError"]


def test_guardar_tirar_estrela_e_link(montar, central):
    jid = "j_20261212_150000_aaaa"
    central.jobs[jid] = {"id": jid, "capacidade": "falar", "parametros": {}, "entradas": [],
                         "cliente": "hermes-david", "saidas": [f"trabalho/{jid}/saida/fala.mp3",
                                                               f"trabalho/{jid}/saida/fala.json"]}
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("historico", {"acao": "guardar", "job_id": jid}))
    assert r == {"job_id": jid, "guardado": True, "fica_ate": "guardado (★): não expira"}
    r = _json(s.chamar("historico", {"acao": "tirar_estrela", "job_id": jid}))
    assert r["guardado"] is False and r["fica_ate"] == "11/01"
    assert central.marcados == [(jid, {"guardado": True}), (jid, {"guardado": False})]
    r = _json(s.chamar("historico", {"acao": "link", "job_id": jid}))
    assert [a["nome"] for a in r["arquivos"]] == ["fala.mp3"] and "/a/" in r["arquivos"][0]["url"]


def test_guardar_so_o_seu_e_com_job_id(montar, central):
    jid = "j_20261212_150000_dddd"
    central.jobs[jid] = {"id": jid, "capacidade": "falar", "parametros": {}, "entradas": [], "cliente": "hermes-joao",
                         "saidas": []}
    _, s = montar()
    s.iniciar()
    r = s.chamar("historico", {"acao": "guardar", "job_id": jid})
    assert r["isError"] and "PROIBIDO" in r["content"][0]["text"]
    r = s.chamar("historico", {"acao": "guardar"})
    assert r["isError"] and "ENTRADA_INVALIDA" in r["content"][0]["text"]
    assert central.marcados == []


def test_escopos(montar, central):
    _, s = montar(TOKEN_JOAO)  # só voz: pode
    s.iniciar()
    assert not s.chamar("historico").get("isError")
    assert central.historico_params[-1] == {"quem": "hermes-joao"}  # sem marcas: só as dele
    _, s = montar(TOKEN_SEM_VOZ)
    s.iniciar()
    assert s.chamar("historico")["isError"]


from studio_mcp.comum import aviso_historico  # noqa: E402

FINAL = {"historico": {"expira_em": "2027-01-11T12:00:00-03:00", "guardado": False},
         "cota": {"cliente": "acme", "usado": 81, "limite": 100, "aviso": True}}


def test_aviso_historico():
    assert aviso_historico(FINAL) == {
        "historico": "fica no histórico até 11/01 (guarde com a estrela: historico acao=guardar)",
        "cota_do_dia": "acme: 81 de 100 gerações hoje (restam 19); perto do limite, avise o usuário"}
    assert aviso_historico({"historico": {"expira_em": None, "guardado": True}}) == {
        "historico": "guardado no histórico (★): não expira"}
    assert aviso_historico({"cota": {"cliente": "acme", "usado": 3, "limite": 100, "aviso": False}}) == {
        "cota_do_dia": "acme: 3 de 100 gerações hoje (restam 97)"}
    assert aviso_historico({}) == {}


def test_falar_diz_ate_quando_fica_e_a_cota(montar, central):
    central.status_final = FINAL
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("falar", {"texto": "Olá", "voz": "David"}))
    assert r["historico"].startswith("fica no histórico até 11/01")
    assert r["cota_do_dia"].startswith("acme: 81 de 100")


def test_falar_sem_os_campos_nao_inventa(montar, central):
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("falar", {"texto": "Olá", "voz": "David"}))
    assert "historico" not in r and "cota_do_dia" not in r
