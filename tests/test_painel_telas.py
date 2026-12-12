"""Casca nas telas: cliente ativo (cookie), troca pelo seletor, /painel, telas em construção e telas atuais."""
import json
import re

import pytest

from test_painel import HASH, OK, painel  # noqa: F401


def outro_cliente(root, pasta="zeta", nome="Zeta"):
    c = root / "clientes" / pasta
    c.mkdir(parents=True)
    (c / "cliente.json").write_text(json.dumps({"nome": nome}))
    return c


def token(painel):  # noqa: F811
    html = painel.get("/painel/voz", auth=OK).text
    return re.search(r'name="csrf" value="([0-9a-f]{64})"', html).group(1)


def trocar(painel, valor, referer="http://testserver/painel/voz", csrf=None):  # noqa: F811
    return painel.post("/painel/cliente-ativo", data={"cliente": valor, "csrf": csrf or token(painel)},
                       headers={"referer": referer}, auth=OK, follow_redirects=False)


# --- /painel e telas em construção

def test_painel_abre_criar_voz_quando_ha_cliente(painel):  # noqa: F811
    r = painel.get("/painel", auth=OK, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/painel/voz"
    assert r.headers["cache-control"] == "private, no-store"


def test_painel_sem_cliente_abre_a_lista(montar):
    cliente, _ = montar(painel_senha_sha256=HASH)
    r = cliente.get("/painel", auth=OK, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/painel/clientes"


@pytest.mark.parametrize("rota,titulo,item", [("/painel/voz", "Criar voz", "voz")])
def test_telas_do_menu(painel, rota, titulo, item):  # noqa: F811
    r = painel.get(rota, auth=OK)
    assert r.status_code == 200 and f"<h1>{titulo}</h1>" in r.text and 'id="estudio-voz"' in r.text
    assert f'data-menu="{item}" aria-current="page"' in r.text
    assert 'Orna</span><span aria-hidden="true">/</span>' in r.text
    assert painel.get(rota).status_code == 401


# --- cliente ativo

def test_sem_cookie_o_ativo_e_o_primeiro_por_nome(painel, root):  # noqa: F811
    outro_cliente(root, "abc", "Aurora")
    assert "<b>Aurora</b>" in painel.get("/painel/voz", auth=OK).text


def test_cookie_e_query_escolhem_o_ativo(painel, root):  # noqa: F811
    outro_cliente(root)
    assert "<b>Zeta</b>" in painel.get("/painel/voz", auth=OK, headers={"cookie": "studio_cliente=zeta"}).text
    assert "<b>Orna</b>" in painel.get("/painel/voz?cliente=orna", auth=OK,
                                       headers={"cookie": "studio_cliente=zeta"}).text
    assert "<b>Todos os clientes</b>" in painel.get("/painel/voz", auth=OK,
                                                    headers={"cookie": "studio_cliente=todos"}).text
    assert "<b>Orna</b>" in painel.get("/painel/voz", auth=OK, headers={"cookie": "studio_cliente=sumiu"}).text


def test_seletor_tem_o_formulario_com_csrf(painel):  # noqa: F811
    html = painel.get("/painel/voz", auth=OK).text
    assert 'action="/painel/cliente-ativo" id="casca-form-cliente"' in html
    assert re.search(r'name="csrf" value="[0-9a-f]{64}"', html)


# --- troca pelo seletor (POST /painel/cliente-ativo)

def test_trocar_grava_o_cookie_e_volta_sem_o_cliente_da_query(painel, root):  # noqa: F811
    outro_cliente(root)
    r = trocar(painel, "zeta", "http://testserver/painel/revisao?cliente=orna&tipo=previa")
    assert r.status_code == 303 and r.headers["location"] == "/painel/revisao?tipo=previa"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("studio_cliente=zeta;") and "HttpOnly" in cookie and "Path=/painel" in cookie


def test_trocar_para_todos(painel):  # noqa: F811
    r = trocar(painel, "todos")
    assert r.status_code == 303 and r.headers["set-cookie"].startswith("studio_cliente=todos;")


def test_trocar_na_tela_do_cliente_abre_a_tela_do_escolhido(painel, root):  # noqa: F811
    outro_cliente(root)
    assert trocar(painel, "zeta", "http://testserver/painel/c/orna").headers["location"] == "/painel/c/zeta"


def test_trocar_vindo_de_outro_site_volta_ao_inicio(painel):  # noqa: F811
    assert trocar(painel, "orna", "https://malvado.example/painel/voz").headers["location"] == "/painel"


@pytest.mark.parametrize("valor", ["sumiu", "../orna", ""])
def test_trocar_para_quem_nao_e_cliente(painel, valor):  # noqa: F811
    r = trocar(painel, valor)
    assert r.status_code == 400 and "set-cookie" not in r.headers


def test_trocar_sem_csrf_certo_e_recusado(painel):  # noqa: F811
    r = trocar(painel, "orna", csrf="0" * 64)
    assert r.status_code == 403 and "set-cookie" not in r.headers


def test_trocar_pede_senha(painel):  # noqa: F811
    assert painel.post("/painel/cliente-ativo", data={"cliente": "orna"}).status_code == 401


# --- telas atuais na casca

A, B = "orna/projetos/p1/entregas/v1.mp4", "orna/projetos/p1/.tmp/previa-1.mp4"
TELAS = [("/painel/clientes", "clientes", "Estúdio"), ("/painel/c/orna", "marca", "Orna"),
         ("/painel/revisao", "revisao", "Orna"), (f"/painel/comparar?a={A}&b={B}", "revisao", "Orna"),
         ("/painel/quadro", "revisao", "Orna"), ("/painel/quadro/versao?chave=orna/p1/entrega/v1.mp4", "revisao", "Orna"),
         ("/painel/vozes", "vozes", "Estúdio"), ("/painel/vozes/lab", "laboratorio", "Estúdio")]


@pytest.mark.parametrize("rota,item,escopo", TELAS)
def test_telas_atuais_na_casca(painel, rota, item, escopo):  # noqa: F811
    r = painel.get(rota, auth=OK)
    assert r.status_code == 200, rota
    html = r.text
    assert 'id="casca-trilho"' in html and html.count("<h1") == 1
    assert f'data-menu="{item}" aria-current="page"' in html
    assert f'{escopo}</span><span aria-hidden="true">/</span>' in html
    assert 'class="migalhas"' not in html


def test_tela_do_cliente_mostra_aquele_cliente(painel, root):  # noqa: F811
    outro_cliente(root)
    html = painel.get("/painel/c/orna", auth=OK, headers={"cookie": "studio_cliente=zeta"}).text
    assert "<b>Orna</b>" in html and "<h1>Marca e receitas</h1>" in html
    assert "Revisar vídeos" in html and "cadastro aprovado (legado)" in html   # a linha de contexto continua


# --- Revisão e Quadro seguem o cliente ativo

def cliente_com_video(root):
    c = outro_cliente(root)
    (c / "projetos" / "x" / "entregas").mkdir(parents=True)
    (c / "projetos" / "x" / "video.json").write_text("{}")
    (c / "projetos" / "x" / "entregas" / "z.mp4").write_bytes(b"mp4")


@pytest.mark.parametrize("rota", ["/painel/revisao", "/painel/quadro"])
def test_segue_o_cliente_ativo(painel, root, rota):  # noqa: F811
    cliente_com_video(root)
    so_orna = painel.get(rota, auth=OK).text                      # sem cookie: o primeiro por nome (Orna)
    assert "v1.mp4" in so_orna and "z.mp4" not in so_orna
    so_zeta = painel.get(rota, auth=OK, headers={"cookie": "studio_cliente=zeta"}).text
    assert "z.mp4" in so_zeta and "v1.mp4" not in so_zeta
    todos = painel.get(rota, auth=OK, headers={"cookie": "studio_cliente=todos"}).text
    assert "z.mp4" in todos and "v1.mp4" in todos
    explicito = painel.get(f"{rota}?cliente=todos", auth=OK, headers={"cookie": "studio_cliente=zeta"}).text
    assert "z.mp4" in explicito and "v1.mp4" in explicito
    assert f'href="{rota}?cliente=todos' in so_orna                # o filtro "todos os clientes" é explícito


@pytest.mark.parametrize("rota", ["/painel/revisao", "/painel/quadro"])
@pytest.mark.parametrize("query", ["?cliente=", "?cliente=xyz"])
def test_cliente_vazio_ou_invalido_segue_o_cookie_como_a_casca(painel, root, rota, query):  # noqa: F811
    cliente_com_video(root)
    html = painel.get(rota + query, auth=OK, headers={"cookie": "studio_cliente=zeta"}).text
    assert "<b>Zeta</b>" in html                                     # a casca mostra o cliente do cookie
    assert "z.mp4" in html and "v1.mp4" not in html                # e o conteúdo é o dele


# --- telas de uma versão: o topo mostra o cliente dono da versão, não o do cookie

def test_comparar_mostra_o_cliente_da_versao(painel, root):  # noqa: F811
    outro_cliente(root)
    a, b = "orna/projetos/p1/entregas/v1.mp4", "orna/projetos/p1/.tmp/previa-1.mp4"
    html = painel.get("/painel/comparar", params={"a": a, "b": b}, auth=OK,
                      headers={"cookie": "studio_cliente=zeta"}).text
    assert "<b>Orna</b>" in html and "<b>Zeta</b>" not in html


def test_versao_do_quadro_mostra_o_cliente_da_versao(painel, root):  # noqa: F811
    outro_cliente(root)
    html = painel.get("/painel/quadro/versao", params={"chave": "orna/p1/entrega/v1.mp4"}, auth=OK,
                      headers={"cookie": "studio_cliente=zeta"}).text
    assert "<b>Orna</b>" in html and "<b>Zeta</b>" not in html
