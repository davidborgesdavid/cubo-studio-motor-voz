"""Apagar pela tela do cliente: POST com senha, CSRF e origem; confirmação em <dialog> (ou página sem JS); o nome
digitado no "apagar projeto"; nunca com outro job do projeto na fila ou rodando; o job videos-apagar e o resultado."""
import json
import re

import pytest

from falsos import MotorFalso, cap, definir_status
from test_painel import HASH, OK, painel  # noqa: F401  (fixture que monta os arquivos do cliente orna)

FORM = {"content-type": "application/x-www-form-urlencoded"}
FETCH = {**FORM, "x-painel": "fetch"}


@pytest.fixture
def motor():
    return MotorFalso("motor-videos", "http://motor-videos:8000",
                      [cap("videos-apagar", pesada=False), cap("videos-render", pesada=True)])


@pytest.fixture
def tela(painel, montar, motor):  # noqa: F811
    cliente, _ = montar(motor, painel_senha_sha256=HASH)
    return cliente


def token(tela):
    html = tela.get("/painel/c/orna", auth=OK).text
    return re.search(r'name="csrf" value="([0-9a-f]+)"', html).group(1)


def postar(tela, cabecalhos=FORM, **campos):
    return tela.post("/painel/c/orna/apagar", data=campos, headers=cabecalhos, auth=OK, follow_redirects=False)


def jobs_criados(root):
    pasta = root / "trabalho"
    return [json.loads((p / "job.json").read_text(encoding="utf-8")) for p in sorted(pasta.glob("j_*"))
            if (p / "job.json").is_file()]


def job_existente(root, jid, capacidade, status, cliente="orna", projeto="p1", saida=None):
    p = root / "trabalho" / jid
    (p / "saida").mkdir(parents=True)
    (p / "job.json").write_text(json.dumps({"id": jid, "capacidade": capacidade, "motor": "motor-videos",
                                            "parametros": {"cliente": cliente, "projeto": projeto, "modo": "tudo"}}))
    (p / "status.json").write_text(json.dumps({"id": jid, "capacidade": capacidade, "motor": "motor-videos",
                                               "status": status, "progresso": 0.5, "etapa": "", "saidas": [],
                                               "erro": None}))
    if saida is not None:
        (p / "saida" / "resultado.json").write_text(json.dumps(saida), encoding="utf-8")


# --- a tela ------------------------------------------------------------------------------------------------------

def test_cartao_tem_os_dois_botoes_e_a_pagina_um_dialogo_proprio(tela):
    html = tela.get("/painel/c/orna", auth=OK).text
    cartao = re.search(r'<article[^>]*data-projeto="p1".*?</article>', html, re.S).group(0)
    assert cartao.count('action="/painel/c/orna/apagar"') == 2
    assert 'value="bruto"' in cartao and 'value="tudo"' in cartao
    assert "apagar material bruto" in cartao and "apagar projeto" in cartao
    assert '<dialog id="apagar-dialogo"' in html and "showModal" in html
    assert "confirm(" not in html


# --- sem JS: página de confirmação e 303 ---------------------------------------------------------------------------

def test_sem_js_bruto_pede_confirmacao_e_depois_cria_o_job(tela, root, motor):
    t = token(tela)
    r = postar(tela, csrf=t, projeto="p1", modo="bruto")
    assert r.status_code == 200 and "Sim, apagar" in r.text and 'name="confirmado" value="1"' in r.text
    assert jobs_criados(root) == []
    r = postar(tela, csrf=t, projeto="p1", modo="bruto", confirmado="1")
    assert r.status_code == 303
    assert re.fullmatch(r"/painel/c/orna\?apagando=j_\d{8}_\d{6}_[0-9a-f]{4}#projeto-p1", r.headers["location"])
    (job,) = jobs_criados(root)
    assert job["capacidade"] == "videos-apagar"
    assert job["parametros"] == {"cliente": "orna", "projeto": "p1", "modo": "bruto"}
    assert motor.jobs_recebidos == [job["id"]]


def test_apagar_projeto_exige_o_nome_digitado_tambem_no_servidor(tela, root):
    t = token(tela)
    r = postar(tela, csrf=t, projeto="p1", modo="tudo")
    assert r.status_code == 200 and 'name="confirmacao"' in r.text       # campo para digitar o nome
    for errado in ("", "p2", "P1", "p1 "):
        r = postar(tela, csrf=t, projeto="p1", modo="tudo", confirmado="1", confirmacao=errado)
        assert r.status_code == 400 and "nome do projeto" in r.text, errado
    assert jobs_criados(root) == []
    r = postar(tela, csrf=t, projeto="p1", modo="tudo", confirmado="1", confirmacao="p1")
    assert r.status_code == 303 and jobs_criados(root)[0]["parametros"]["modo"] == "tudo"


# --- com JS: fetch e JSON ------------------------------------------------------------------------------------------

def test_com_js_responde_json(tela, root):
    t = token(tela)
    r = postar(tela, FETCH, csrf=t, projeto="p1", modo="bruto", confirmado="1")
    assert r.status_code == 202 and r.json()["ok"] is True and r.json()["mensagem"] == "apagando…"
    assert r.json()["job"] == jobs_criados(root)[0]["id"]
    r = postar(tela, FETCH, csrf=t, projeto="p1", modo="tudo", confirmado="1", confirmacao="errado")
    assert r.status_code == 400 and r.json()["ok"] is False


# --- proteção -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("extra", [{"origin": "https://outro.site"}, {"origin": "null"}, {"sec-fetch-site": "cross-site"}])
def test_outra_origem_recusada(tela, root, extra):
    r = postar(tela, {**FORM, **extra}, csrf=token(tela), projeto="p1", modo="bruto", confirmado="1")
    assert r.status_code == 403 and jobs_criados(root) == []


def test_csrf_errado_formato_errado_e_sem_senha(tela, root):
    assert postar(tela, csrf="x" * 64, projeto="p1", modo="bruto", confirmado="1").status_code == 403
    r = tela.post("/painel/c/orna/apagar", json={"projeto": "p1"}, auth=OK)
    assert r.status_code == 415
    r = tela.post("/painel/c/orna/apagar", data={"projeto": "p1", "modo": "bruto"}, headers=FORM)
    assert r.status_code == 401
    assert jobs_criados(root) == []


@pytest.mark.parametrize("projeto,modo", [("../p1", "bruto"), ("marca", "tudo"), ("nao-existe", "bruto"),
                                          ("p1", "tudinho"), ("", "bruto")])
def test_projeto_ou_modo_invalido(tela, root, projeto, modo):
    r = postar(tela, csrf=token(tela), projeto=projeto, modo=modo, confirmado="1", confirmacao=projeto)
    assert r.status_code in (400, 404) and jobs_criados(root) == []


def test_cliente_inexistente(tela):
    r = tela.post("/painel/c/naoexiste/apagar", data={"csrf": token(tela), "projeto": "p1", "modo": "bruto"},
                  headers=FORM, auth=OK)
    assert r.status_code == 404


@pytest.mark.parametrize("estado", ["na_fila", "aceito", "rodando"])
def test_recusa_com_outro_job_do_projeto_na_fila_ou_rodando(tela, root, estado):
    job_existente(root, "j_20261206_140000_0001", "videos-render", estado)
    r = postar(tela, csrf=token(tela), projeto="p1", modo="bruto", confirmado="1")
    assert r.status_code == 409 and "j_20261206_140000_0001" in r.text
    assert [j["id"] for j in jobs_criados(root)] == ["j_20261206_140000_0001"]


def test_job_terminado_ou_de_outro_projeto_nao_atrapalha(tela, root):
    job_existente(root, "j_20261206_140000_0001", "videos-render", "concluido")
    job_existente(root, "j_20261206_140000_0002", "videos-render", "rodando", projeto="p9")
    job_existente(root, "j_20261206_140000_0003", "videos-render", "rodando", cliente="outro")
    assert postar(tela, csrf=token(tela), projeto="p1", modo="bruto", confirmado="1").status_code == 303


def test_motor_sem_a_capacidade_vira_mensagem(painel, montar, root):  # noqa: F811
    velho = MotorFalso("motor-videos", "http://motor-videos:8000", [cap("videos-render")])
    tela, _ = montar(velho, painel_senha_sha256=HASH)
    r = postar(tela, csrf=token(tela), projeto="p1", modo="bruto", confirmado="1")
    assert r.status_code >= 400 and "videos-apagar" in r.text


# --- acompanhando o job ------------------------------------------------------------------------------------------

def test_estado_do_job_apagando_liberado_e_erro(tela, root):
    jid = "j_20261206_140000_00aa"
    job_existente(root, jid, "videos-apagar", "concluido",
                  saida={"texto": 'orna/p1 (tudo): liberados 1,2 GB\n{"bytes": 1288490189, "liberados": "1,2 GB", "aviso": null}'})
    r = tela.get(f"/painel/c/orna/apagar/{jid}", auth=OK)
    assert r.json() == {"estado": "concluido", "mensagem": "liberados 1,2 GB", "projeto": "p1"}
    jid2 = "j_20261206_140000_00ab"
    job_existente(root, jid2, "videos-apagar", "concluido",
                  saida={"texto": '{"bytes": 10, "liberados": "10 B", "aviso": "nenhuma entrega sobrou em p1"}'})
    assert tela.get(f"/painel/c/orna/apagar/{jid2}", auth=OK).json()["mensagem"] == \
        "liberados 10 B · atenção: nenhuma entrega sobrou em p1"
    jid3 = "j_20261206_140000_00ac"
    job_existente(root, jid3, "videos-apagar", "erro")
    st = root / "trabalho" / jid3 / "status.json"
    st.write_text(json.dumps({**json.loads(st.read_text()), "erro": {"codigo": "FALHA_FERRAMENTA",
                                                                     "mensagem": "outro comando está rodando"}}))
    r = tela.get(f"/painel/c/orna/apagar/{jid3}", auth=OK).json()
    assert r["estado"] == "erro" and "outro comando está rodando" in r["mensagem"]


def test_estado_so_de_job_de_apagar_do_proprio_cliente(tela, root):
    job_existente(root, "j_20261206_140000_0001", "videos-render", "concluido")
    job_existente(root, "j_20261206_140000_0002", "videos-apagar", "concluido", cliente="outro")
    for jid in ("j_20261206_140000_0001", "j_20261206_140000_0002", "j_x", "..%2F..%2Fsegredo"):
        assert tela.get(f"/painel/c/orna/apagar/{jid}", auth=OK).status_code == 404, jid


def test_pagina_mostra_apagando_e_se_atualiza_sem_js(tela, root, motor):
    jid = "j_20261206_140000_00aa"
    job_existente(root, jid, "videos-apagar", "rodando")
    motor.jobs_ativos.add(jid)
    html = tela.get(f"/painel/c/orna?apagando={jid}", auth=OK).text
    assert '<meta http-equiv="refresh"' in html
    assert re.search(r'<p class="aviso-apagar[^"]*apagando" role="status">p1: apagando…</p>', html)
    cartao = re.search(r'<article[^>]*data-projeto="p1".*?</article>', html, re.S).group(0)
    assert f'data-job="{jid}"' in cartao and 'action="/painel/c/orna/apagar"' not in cartao  # sem botões enquanto apaga
    definir_status(root, jid, "concluido")
    (root / "trabalho" / jid / "saida" / "resultado.json").write_text(json.dumps({"texto": '{"liberados": "3 KB"}'}))
    html = tela.get(f"/painel/c/orna?apagando={jid}", auth=OK).text
    assert "liberados 3 KB" in html and 'http-equiv="refresh"' not in html


def test_apagando_com_id_torto_e_ignorado(tela):
    html = tela.get("/painel/c/orna?apagando=../../x", auth=OK).text
    assert 'http-equiv="refresh"' not in html and 'class="aviso-apagar' not in html


def test_job_do_painel_leva_origem_painel(tela, root):
    postar(tela, csrf=token(tela), projeto="p1", modo="bruto", confirmado="1")
    assert jobs_criados(root)[0]["origem"] == "painel"


# --- revisão 5: apagar aberto bloqueia qualquer videos-* do projeto (e vice-versa), por qualquer caminho -------------

def test_com_apagar_aberto_nenhum_outro_job_de_video_do_projeto_entra(tela, root):
    from falsos import AUTH
    job_existente(root, "j_20261206_140000_00aa", "videos-apagar", "rodando")
    r = tela.post("/jobs", headers=AUTH, json={"capacidade": "videos-render",
                                                "parametros": {"cliente": "orna", "projeto": "p1"}})
    assert r.status_code == 409 and "j_20261206_140000_00aa" in r.json()["mensagem"]
    r = tela.post("/jobs", headers=AUTH, json={"capacidade": "videos-render",
                                                "parametros": {"cliente": "orna", "projeto": "p2"}})
    assert r.status_code == 202                                   # outro projeto segue normal


def test_apagar_terminado_nao_bloqueia(tela, root):
    from falsos import AUTH
    job_existente(root, "j_20261206_140000_00aa", "videos-apagar", "concluido")
    r = tela.post("/jobs", headers=AUTH, json={"capacidade": "videos-render",
                                                "parametros": {"cliente": "orna", "projeto": "p1"}})
    assert r.status_code == 202


def test_pasta_com_ponto_nao_aparece_em_lugar_nenhum(tela, root):
    lixo = root / "clientes" / "orna" / "projetos" / ".apagando-p1-123"
    (lixo / "entregas").mkdir(parents=True)
    (lixo / "video.json").write_text("{}")
    (lixo / "entregas" / "fantasma.mp4").write_bytes(b"mp4")
    for rota in ("/painel/c/orna", "/painel/revisao", "/painel/quadro"):
        html = tela.get(rota, auth=OK).text
        assert "fantasma.mp4" not in html and ".apagando" not in html, rota
    assert re.search(r"\b1 projeto\b(?!s)", tela.get("/painel/clientes", auth=OK).text)  # a pasta com ponto não conta


# --- revisão 7: falha no meio mostra o que já saiu ----------------------------------------------------------------

def test_erro_com_parcial_mostra_o_que_ja_saiu(tela, root):
    jid = "j_20261206_140000_00ad"
    job_existente(root, jid, "videos-apagar", "erro")
    st = root / "trabalho" / jid / "status.json"
    mensagem = ("node saiu com código 1; veja log.txt\norna/p1: …\n"
                '{"parcial": true, "bytes": 1288490189, "liberados": "1,2 GB", "removidos": [], "erro": "EBUSY: gerado/x"}\n'
                "EBUSY: gerado/x")
    st.write_text(json.dumps({**json.loads(st.read_text()), "erro": {"codigo": "FALHA_FERRAMENTA", "mensagem": mensagem}}))
    r = tela.get(f"/painel/c/orna/apagar/{jid}", auth=OK).json()
    assert r["estado"] == "erro"
    assert r["mensagem"] == "apagou 1,2 GB antes de falhar: EBUSY: gerado/x"


# --- revisão 9: nome com quebra de linha no fim ("p1\n") não passa ($ do re.match aceita) ---------------------------

def test_nome_com_quebra_de_linha_no_fim_e_invalido(tela, root):
    from studio_api.painel.base import NOME
    assert NOME.fullmatch("p1") and not NOME.fullmatch("p1\n")
    r = postar(tela, csrf=token(tela), projeto="p1\n", modo="bruto", confirmado="1", confirmacao="p1\n")
    assert r.status_code == 400 and jobs_criados(root) == []
