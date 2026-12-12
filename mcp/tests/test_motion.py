"""Motion (11/12): guia e telas do palco (comandos leves do motor) e as decisões/mudanças `motion` do produzir/ajustar."""
import json

from conftest import TOKEN_JOAO, TOKEN_SEM_DONO

ARQUIVOS = {"roteiro_md": "# Roteiro\n", "cenas_ts": "export const cenas = [];\n", "video_tsx": "export default 1;\n"}
GUIA = "# Guia do motion\n" + "linha do guia com acentuação: ção, é, ü.\n" * 1500  # ~58 KB, como o do motor
FICHA = {"id": "funil", "titulo": "Funil", "contexto": "Tela do funil", "fonte": "inertia/pages/funil.vue",
         "fabricas": [{"arquivo": "fabrica.ts", "exports": ["funil"], "assinaturas": ["funil(opcoes)"]}]}


def _json(r):
    return json.loads(r["content"][0]["text"])


def _texto(r):
    return r["content"][0]["text"]


def _job(central, cap):
    return [j for j in central.jobs.values() if j["capacidade"] == cap][-1]


def test_motion_guia_devolve_o_guia_inteiro(montar, central):
    assert len(GUIA.encode()) > 55_000
    central.leves["videos-motion-guia"] = {"guia": GUIA, "comando": "motion-guia"}
    _, s = montar()
    s.iniciar()
    r = s.chamar("motion_guia")
    assert not r.get("isError"), r
    assert _json(r)["guia"] == GUIA, "o guia chega inteiro, sem corte"
    assert _job(central, "videos-motion-guia")["parametros"] == {}


def test_motion_telas_lista_e_ficha(montar, central):
    central.leves["videos-motion-telas"] = {"telas": [{"id": "funil", "titulo": "Funil"}]}
    _, s = montar()
    s.iniciar()
    assert _json(s.chamar("motion_telas"))["telas"][0]["id"] == "funil"
    assert _job(central, "videos-motion-telas")["parametros"] == {}
    central.leves["videos-motion-telas"] = {"ficha": FICHA}
    r = _json(s.chamar("motion_telas", {"tela": "funil"}))
    assert r["ficha"]["fabricas"][0]["arquivo"] == "fabrica.ts"
    assert _job(central, "videos-motion-telas")["parametros"] == {"tela": "funil"}


def test_motion_telas_recusa_tela_mal_formada_sem_chamar_o_motor(montar, central):
    _, s = montar()
    s.iniciar()
    for tela in ("../x", "Funil", "a b", "x" * 61, ""):
        r = s.chamar("motion_telas", {"tela": tela})
        assert r["isError"] and "ENTRADA_INVALIDA" in _texto(r), tela
    assert not [j for j in central.jobs.values() if j["capacidade"] == "videos-motion-telas"]


def test_motion_telas_desconhecida_volta_o_erro_do_motor(montar, central):
    central.erro_job = {"codigo": "ENTRADA_INVALIDA", "mensagem": "a tela xyz ainda não está no palco"}
    _, s = montar()
    s.iniciar()
    r = s.chamar("motion_telas", {"tela": "xyz"})
    assert r["isError"] and "a tela xyz ainda não está no palco" in _texto(r)


def test_motion_exige_o_escopo_videos(montar, central):
    for token in (TOKEN_JOAO, TOKEN_SEM_DONO):
        _, s = montar(token)
        s.iniciar()
        for nome, args in (("motion_guia", {}), ("motion_telas", {})):
            r = s.chamar(nome, args)
            assert r["isError"] and "PROIBIDO" in _texto(r), (token, nome)
    assert not [j for j in central.jobs.values() if j["capacidade"].startswith("videos-motion")]


def test_motion_guia_e_telas_aparecem_nas_ferramentas(montar):
    _, s = montar()
    s.iniciar()
    nomes = {t["name"] for t in s.corpo(s.pedir("tools/list"))["result"]["tools"]}
    assert {"motion_guia", "motion_telas"} <= nomes


def test_instrucoes_ensinam_o_motion(montar):
    _, s = montar()
    texto = s.iniciar()["result"]["instructions"]
    for termo in ("motion_guia", "motion_telas", 'receita="motion"', "\"aprovado\""):
        assert termo in texto, termo
    assert "—" not in texto.split("## Motion")[1].split("\n## ")[0], "sem travessão no parágrafo do motion"


def test_produzir_motion_passa_as_decisoes_e_estima(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("produzir", {"cliente": "acme", "projeto": "motion-abril", "receita": "motion",
                              "decisoes": {"motion": ARQUIVOS}})
    assert not r.get("isError"), r
    job = _job(central, "videos-produzir")
    assert job["parametros"]["decisoes"] == {"motion": ARQUIVOS}
    assert job["parametros"]["receita"] == "motion"
    assert job["estimativa_s"] == 300


def _pedido_motion(video_tsx: str) -> dict:
    return {"cliente": "acme", "projeto": "motion-abril", "receita": "motion",
            "decisoes": {"motion": {**ARQUIVOS, "video_tsx": video_tsx}}}


def _tamanho_no_motor(central) -> int:
    return len(json.dumps(_job(central, "videos-produzir")["parametros"], ensure_ascii=False))


def test_produzir_motion_acima_de_32_mil_passa_ate_o_limite_do_pedido(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("produzir", _pedido_motion("x" * 50_000))  # bem acima do DECISOES_MAX dos outros motores
    assert not r.get("isError"), r
    assert _tamanho_no_motor(central) <= 64_000
    # texto cheio de aspas, quebras de linha e barras (escapadas no json) e acentos: a medida é a do motor
    pesado = ('"a"\n\\é' * 100 + "\n") * 60
    r = s.chamar("produzir", _pedido_motion(pesado[:55_000]))
    assert not r.get("isError"), r
    assert _tamanho_no_motor(central) <= 64_000, "o limite do MCP fica abaixo do 64 000 que o motor mede"


def test_produzir_motion_acima_do_limite_pede_para_encurtar(montar, central):
    _, s = montar()
    s.iniciar()
    antes = len([j for j in central.jobs.values() if j["capacidade"] == "videos-produzir"])
    r = s.chamar("produzir", _pedido_motion("x" * 59_500) | {"decisoes": {"motion": {
        **ARQUIVOS, "video_tsx": "x" * 59_500, "cenas_ts": "y" * 59_500}}})
    assert r["isError"] and "ENTRADA_INVALIDA" in _texto(r) and "63000" in _texto(r)
    assert "Encurte o motion" in _texto(r) and "ajustar separado" not in _texto(r)
    assert len([j for j in central.jobs.values() if j["capacidade"] == "videos-produzir"]) == antes


def test_outros_motores_seguem_com_32_mil(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("produzir", {"cliente": "acme", "fonte": "acme-x.mov", "decisoes": {"roteiro": "x" * 40_000}})
    assert r["isError"] and "32000" in _texto(r) and "Encurte o motion" not in _texto(r)


def test_ajustar_aceita_motion_com_so_os_arquivos_que_mudaram(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("ajustar", {"cliente": "acme", "projeto": "motion-abril",
                             "mudancas": {"motion": {"video_tsx": "export default 2;\n"}}})
    assert not r.get("isError"), r
    job = _job(central, "videos-produzir")
    assert job["parametros"]["decisoes"] == {"motion": {"video_tsx": "export default 2;\n"}}
    assert job["estimativa_s"] == 300
    for ruim in ({}, "texto", {"video_tsx": ""}):
        r = s.chamar("ajustar", {"cliente": "acme", "projeto": "motion-abril", "mudancas": {"motion": ruim}})
        assert r["isError"] and "ENTRADA_INVALIDA" in _texto(r), ruim
