"""Tela do histórico no painel: HTML (esta tarefa) e rotas (tarefas 13, 14 e 16)."""
from datetime import timedelta
from zoneinfo import ZoneInfo

from historico_falsos import AGORA, jid, job_falso
from studio_api import historico as H
from studio_api.jobs import Jobs
from studio_api.painel import historico_tela as T

SP = ZoneInfo("America/Sao_Paulo")
CSRF = "c" * 64


def itens(root):
    return H.Historico(Jobs(root), root, relogio=lambda: AGORA).itens()


def test_linha_de_fala_toca_tem_estrela_baixar_e_gerar_de_novo(root):
    job_falso(root, jid(1), "falar", marca="orna", parametros={"texto": "Bom dia"}, saidas={"fala.mp3": b"a"})
    [it] = itens(root)
    html = T.linha(it, AGORA, SP, CSRF, "/painel/historico", {"orna": "Orna"})
    assert f'data-tocar-url="/painel/historico/{jid(1)}/arquivo/fala.mp3"' in html
    assert 'data-tocar-titulo="“Bom dia”"' in html
    assert f'name="j:{jid(1)}" value="1" form="hist-lote"' in html
    assert 'value="estrela" aria-pressed="false"' in html and "Voz · Orna · Painel · 12/12 12:00" in html
    assert f'href="/painel/historico/{jid(1)}/arquivo/fala.mp3?baixar=1"' in html
    assert f'action="/painel/historico/{jid(1)}/de-novo"' in html
    assert '<span class="hist-exp ">30 dias</span>' in html
    assert f'name="csrf" value="{CSRF}"' in html and 'name="titulo" maxlength="120"' in html


def test_linha_guardada_preferida_e_imagem(root):
    pasta = job_falso(root, jid(1), "outpaint", marca="orna", parametros={"cliente": "orna"}, saidas={"a.png": b"p"})
    H.marcar(pasta, guardado=True, preferida=True)
    [it] = itens(root)
    html = T.linha(it, AGORA, SP, CSRF, "/painel/historico", {})
    assert 'value="tirar-estrela" aria-pressed="true"' in html and "★ guardado" in html
    assert 'class="hist-pref">preferida' in html and 'value="tirar-preferida"' in html
    assert f'href="/painel/historico/{jid(1)}/arquivo/a.png" target="_blank"' in html
    assert "data-tocar-url" not in html and "de-novo" not in html


def test_linha_saindo_sem_estrela_nem_renomear(root):
    pasta = job_falso(root, jid(1), "videos-previa", marca="orna", parametros={"cliente": "orna", "projeto": "p1"},
                      saidas={"arquivos/previa-1.mp4": b"v"})
    H.marcar(pasta, expirando={"job": jid(9), "em": AGORA.isoformat()})
    [it] = itens(root)
    html = T.linha(it, AGORA, SP, CSRF, "/painel/historico", {})
    assert "apagando…" in html and "hist-estrela" not in html and "renomear" not in html


def test_corpo_agrupa_avisa_e_filtra(root):
    perto = AGORA - timedelta(days=28)
    job_falso(root, jid(1, perto), "falar", criado_em=perto, marca="orna")
    job_falso(root, jid(2), "falar", marca="orna")
    html = T.corpo_historico(itens=itens(root), agora=AGORA, fuso=SP, csrf=CSRF, voltar="/painel/historico",
                             filtros_pedidos={"tipo": "voz"}, marcas_todos=None, nomes={"orna": "Orna"}, expiram=1)
    assert html.index("<h2>Hoje</h2>") < html.index("<h2>Mais antigos</h2>")
    assert '1 geração expira em até 3 dias. <a href="/painel/historico?expira=1">Ver quais</a>' in html
    assert '<option value="voz" selected>Voz</option>' in html and 'name="marca"' not in html
    assert '<form id="hist-lote" class="hist-lote" method="post" action="/painel/historico/lote">' in html
    assert 'value="apagar"' in html and 'value="baixar"' in html and 'value="guardar"' in html
    todos = T.corpo_historico(itens=[], agora=AGORA, fuso=SP, csrf=CSRF, voltar="/painel/historico",
                              filtros_pedidos={"marca": "orna"}, marcas_todos={"orna": "Orna"}, nomes={}, expiram=0)
    assert '<option value="orna" selected>Orna</option>' in todos and "Nada no histórico com estes filtros." in todos
    assert "expira em até" not in todos


def test_confirmacao_de_apagar(root):
    job_falso(root, jid(1), "falar", parametros={"texto": "a"})
    job_falso(root, jid(2), "videos-previa", marca="orna", parametros={"cliente": "orna", "projeto": "p1"})
    html = T.corpo_confirmar_apagar(itens(root), CSRF, "/painel/historico?tipo=voz")
    assert "Apagar 2 gerações?" in html and "o arquivo da versão também sai do projeto" in html
    assert f'name="j:{jid(1)}" value="1"' in html and f'name="j:{jid(2)}" value="1"' in html
    assert 'name="confirmado" value="1"' in html and 'href="/painel/historico?tipo=voz">cancelar' in html


import json  # noqa: E402
import re  # noqa: E402

import pytest  # noqa: E402

from falsos import MotorFalso, cap  # noqa: E402
from test_painel import HASH, OK, painel  # noqa: E402,F401

FORM = {"content-type": "application/x-www-form-urlencoded"}
FETCH = {**FORM, "x-painel": "fetch"}


@pytest.fixture
def motor():
    return MotorFalso("motor-voz", "http://motor-voz:8000", [cap("falar", pesada=False)])


@pytest.fixture
def tela(painel, montar, motor, root):  # noqa: F811
    cliente, _ = montar(motor, painel_senha_sha256=HASH, agora=AGORA)
    job_falso(root, jid(1), "falar", marca="orna", saidas={"fala.mp3": b"ID3-orna"},
              parametros={"texto": "Bom dia, Orna", "pronuncia_cliente": "orna", "semente": 5})
    job_falso(root, jid(2), "videos-previa", marca="ita", parametros={"cliente": "ita", "projeto": "p9"},
              saidas={"arquivos/previa-1.mp4": b"mp4"})
    job_falso(root, jid(3), "desenhar-voz", parametros={"descricao": "grave"}, saidas={"previa-s0.mp3": b"a"},
              escopo_origem="mcp", cliente="hermes-david")
    return cliente


def csrf(tela, rota="/painel/historico"):
    return re.search(r'name="csrf" value="([0-9a-f]+)"', tela.get(rota, auth=OK).text).group(1)


def postar(tela, url, campos, cab=FORM):
    return tela.post(url, data=campos, headers=cab, auth=OK, follow_redirects=False)


def test_lista_do_cliente_ativo_e_de_todos(tela):
    html = tela.get("/painel/historico", auth=OK).text
    assert "“Bom dia, Orna”" in html and "Prévia · p9" not in html and "Desenho de voz" not in html
    assert 'data-menu="historico" aria-current="page"' in html and "Em construção" not in html
    assert f'data-tocar-url="/painel/historico/{jid(1)}/arquivo/fala.mp3"' in html
    assert 'name="marca"' not in html
    todos = tela.get("/painel/historico?cliente=todos", auth=OK).text
    assert all(t in todos for t in ("“Bom dia, Orna”", "Prévia · p9", "Desenho de voz: grave"))
    assert 'name="marca"' in todos
    so_orna = tela.get("/painel/historico?cliente=todos&marca=orna", auth=OK).text
    assert "“Bom dia, Orna”" in so_orna and "Prévia · p9" not in so_orna
    so_video = tela.get("/painel/historico?cliente=todos&tipo=video", auth=OK).text
    assert "Prévia · p9" in so_video and "“Bom dia, Orna”" not in so_video
    assert tela.get("/painel/historico").status_code == 401


def test_estrela_titulo_e_preferida(tela, root):
    t = csrf(tela)
    url = f"/painel/historico/{jid(1)}"
    r = postar(tela, url, {"csrf": t, "acao": "estrela", "voltar": "/painel/historico?tipo=voz"})
    assert r.status_code == 303 and r.headers["location"] == f"/painel/historico?tipo=voz#h-{jid(1)}"
    assert H.ler(root / "trabalho" / jid(1)) == {"guardado": True}
    assert "★ guardado" in tela.get("/painel/historico", auth=OK).text
    r = postar(tela, url, {"csrf": t, "acao": "titulo", "titulo": "  Abertura   nova "}, FETCH)
    assert r.json() == {"ok": True, "guardado": True, "preferida": False, "titulo": "Abertura nova"}
    postar(tela, url, {"csrf": t, "acao": "preferida"})
    postar(tela, url, {"csrf": t, "acao": "tirar-estrela"})
    assert H.ler(root / "trabalho" / jid(1)) == {"titulo": "Abertura nova", "preferida": True}
    assert postar(tela, url, {"csrf": "x", "acao": "estrela"}).status_code == 403
    assert postar(tela, url, {"csrf": t, "acao": "voar"}).status_code == 400
    assert postar(tela, "/painel/historico/j_20991231_000000_ffff", {"csrf": t, "acao": "estrela"}).status_code == 404
    r = postar(tela, url, {"csrf": t, "acao": "estrela", "voltar": "https://fora.com/x"})
    assert r.headers["location"] == f"/painel/historico#h-{jid(1)}"


def test_arquivos(tela):
    base = f"/painel/historico/{jid(1)}/arquivo"
    r = tela.get(f"{base}/fala.mp3", auth=OK)
    assert r.status_code == 200 and r.content == b"ID3-orna"
    assert "attachment" not in r.headers.get("content-disposition", "")
    assert tela.get(f"{base}/fala.mp3?baixar=1", auth=OK).headers["content-disposition"].startswith("attachment")
    assert tela.get(f"/painel/historico/{jid(2)}/arquivo/arquivos/previa-1.mp4", auth=OK).content == b"mp4"
    assert tela.get(f"{base}/nao-existe.mp3", auth=OK).status_code == 404
    assert tela.get(f"{base}/..%2Fjob.json", auth=OK).status_code == 404
    assert tela.get("/painel/historico/nada/arquivo/fala.mp3", auth=OK).status_code == 404
    assert tela.get(f"{base}/fala.mp3").status_code == 401


import io  # noqa: E402
import zipfile  # noqa: E402


def lote(tela, ids, acao, **extra):
    campos = {"csrf": csrf(tela), "acao": acao, "voltar": "/painel/historico?cliente=todos",
              **{f"j:{i}": "1" for i in ids}, **extra}
    return postar(tela, "/painel/historico/lote", campos)


def test_lote_guardar(tela, root):
    r = lote(tela, [jid(1), jid(2)], "guardar")
    assert r.status_code == 303 and r.headers["location"] == "/painel/historico?cliente=todos&aviso=guardados"
    assert H.ler(root / "trabalho" / jid(1)) == {"guardado": True} == H.ler(root / "trabalho" / jid(2))
    assert lote(tela, [], "guardar").status_code == 400
    assert lote(tela, [jid(1)], "voar").status_code == 400


def test_lote_baixar_zip(tela, root):
    r = lote(tela, [jid(1), jid(2)], "baixar")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert r.headers["content-disposition"].startswith('attachment; filename="historico-20261212-1200.zip"')
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert sorted(z.namelist()) == sorted([f"{jid(1)}/fala.mp3", f"{jid(2)}/arquivos/previa-1.mp4"])
        assert z.read(f"{jid(1)}/fala.mp3") == b"ID3-orna"
    assert not list((root / "trabalho").glob(".zip-*"))


def test_lote_baixar_nomes_unicos_e_limpa_zips_velhos(tela, root):
    """M5: dentro do zip, o caminho relativo à saída (dois x.mp3 em pastas diferentes não colidem); cada lote apaga
    os .zip-* com mais de 1 h (download que caiu) e deixa os recentes."""
    import os
    import time
    job_falso(root, jid(4), "falar", marca="orna", saidas={"a/x.mp3": b"A", "b/x.mp3": b"B"})
    velho, novo = root / "trabalho" / ".zip-velho.zip", root / "trabalho" / ".zip-novo.zip"
    velho.write_bytes(b"z")
    novo.write_bytes(b"z")
    os.utime(velho, (time.time() - 2 * 3600,) * 2)
    r = lote(tela, [jid(4)], "baixar")
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert sorted(z.namelist()) == [f"{jid(4)}/a/x.mp3", f"{jid(4)}/b/x.mp3"]
        assert z.read(f"{jid(4)}/b/x.mp3") == b"B"
    assert not velho.exists() and novo.exists()


def test_lote_baixar_sem_a_pasta_trabalho(tela, root):
    """M5: trabalho/ some (disco novo, limpeza à mão): o zip cria a pasta em vez de cair com 500."""
    import shutil
    t = csrf(tela)
    shutil.rmtree(root / "trabalho")
    r = postar(tela, "/painel/historico/lote", {"csrf": t, "acao": "baixar", f"j:{jid(1)}": "1"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"


def test_arquivo_so_de_geracao_do_historico(tela, root):
    """M6: a rota de arquivos do histórico não serve saída de job que não é do histórico."""
    job_falso(root, jid(5), "transcrever", saidas={"x.mp3": b"a"})
    job_falso(root, jid(6), "amostra-voz", saidas={"amostra.mp3": b"a"})
    job_falso(root, jid(7), "falar", status="rodando", saidas={"fala.mp3": b"a"})
    for j, nome in ((5, "x.mp3"), (6, "amostra.mp3"), (7, "fala.mp3")):
        assert tela.get(f"/painel/historico/{jid(j)}/arquivo/{nome}", auth=OK).status_code == 404
    assert tela.get(f"/painel/historico/{jid(1)}/arquivo/fala.mp3", auth=OK).status_code == 200


def test_rotas_do_historico_nao_travam_o_laco(tela, root, monkeypatch):
    """I2: o trabalho síncrono (aplicar, apagar, zip, criar_job) roda no threadpool, fora do laço de eventos."""
    import asyncio
    no_laco = []

    def espiao(original):
        def f(*a, **k):
            try:
                asyncio.get_running_loop()
                no_laco.append(original.__name__)
            except RuntimeError:
                pass
            return original(*a, **k)
        return f

    for nome in ("aplicar", "item", "apagar"):
        monkeypatch.setattr(H.Historico, nome, espiao(getattr(H.Historico, nome)))
    t = csrf(tela)
    postar(tela, f"/painel/historico/{jid(1)}", {"csrf": t, "acao": "estrela"})
    lote(tela, [jid(1)], "guardar")
    lote(tela, [jid(1)], "baixar")
    lote(tela, [jid(1)], "apagar")
    postar(tela, f"/painel/historico/{jid(1)}/de-novo", {"csrf": t})
    assert no_laco == []


def test_lote_baixar_passa_do_limite(tela, monkeypatch):
    from studio_api.painel import historico_rotas
    monkeypatch.setattr(historico_rotas, "ZIP_MAX", 5)
    r = lote(tela, [jid(1)], "baixar")
    assert r.status_code == 413 and "lotes menores" in r.text


def test_lote_apagar_pede_confirmacao_na_pagina(tela, root):
    r = lote(tela, [jid(1), jid(3)], "apagar")
    assert r.status_code == 200 and "Apagar 2 gerações?" in r.text
    assert f'name="j:{jid(1)}" value="1"' in r.text and 'name="confirmado" value="1"' in r.text
    assert (root / "trabalho" / jid(1)).exists()
    r = lote(tela, [jid(1), jid(3)], "apagar", confirmado="1")
    assert r.status_code == 303 and r.headers["location"].endswith("aviso=apagados")
    assert not (root / "trabalho" / jid(1)).exists() and not (root / "trabalho" / jid(3)).exists()
    assert (root / "trabalho" / jid(2)).exists()


def test_gerar_de_novo_com_semente_nova_e_mesma_marca(tela, root, monkeypatch, motor):
    from studio_api.painel import historico_rotas
    monkeypatch.setattr(historico_rotas, "nova_semente", lambda: 777)
    H.marcar(root / "trabalho" / jid(1), titulo="Abertura")
    r = postar(tela, f"/painel/historico/{jid(1)}/de-novo", {"csrf": csrf(tela), "voltar": "/painel/historico"})
    assert r.status_code == 303 and r.headers["location"] == "/painel/historico?aviso=pedido"
    [novo] = [p for p in (root / "trabalho").glob("j_*") if p.name not in {jid(1), jid(2), jid(3)}]
    job = json.loads((novo / "job.json").read_text(encoding="utf-8"))
    assert job["capacidade"] == "falar" and job["origem"] == "painel" and job["marca"] == "orna"
    assert job["parametros"] == {"texto": "Bom dia, Orna", "pronuncia_cliente": "orna", "semente": 777}
    assert H.ler(novo) == {"titulo": "Abertura"}
    assert novo.name in motor.jobs_recebidos


def test_gerar_de_novo_so_do_que_pode(tela):
    assert postar(tela, f"/painel/historico/{jid(2)}/de-novo", {"csrf": csrf(tela)}).status_code == 400
    assert postar(tela, f"/painel/historico/{jid(1)}/de-novo", {"csrf": "x"}).status_code == 403


def test_gerar_de_novo_respeita_a_cota(painel, montar, motor, root):  # noqa: F811
    cliente, _ = montar(motor, painel_senha_sha256=HASH, agora=AGORA, cota_padrao=1)
    job_falso(root, jid(1), "falar", marca="orna", parametros={"texto": "oi", "pronuncia_cliente": "orna"},
              saidas={"fala.mp3": b"a"})
    r = postar(cliente, f"/painel/historico/{jid(1)}/de-novo", {"csrf": csrf(cliente)})
    assert r.status_code == 429 and "cota de hoje do cliente orna acabou (1 de 1)" in r.text


def test_toda_tela_mostra_a_cota_e_quantos_expiram(painel, montar, root):  # noqa: F811
    cliente, _ = montar(painel_senha_sha256=HASH, agora=AGORA)
    perto = AGORA - timedelta(days=28)
    job_falso(root, jid(1, perto), "falar", criado_em=perto, marca="orna")
    job_falso(root, jid(2), "falar", marca="orna")
    for rota in ("/painel/historico", "/painel/voz"):
        html = cliente.get(rota, auth=OK).text
        assert "Gerações hoje · <b>1 de 100</b>" in html, rota
        assert re.search(r'data-menu="historico"[^>]*>.*?Histórico<span class="casca-cont casca-alerta">1 expira</span>',
                         html, re.S), rota
    assert "1 geração expira em até 3 dias" in cliente.get("/painel/historico", auth=OK).text
    todos = cliente.get("/painel/historico?cliente=todos", auth=OK).text
    assert "Gerações hoje" not in todos and "1 expira</span>" in todos


def test_busca_acha_no_historico(painel, montar, root):  # noqa: F811
    cliente, _ = montar(painel_senha_sha256=HASH, agora=AGORA)
    job_falso(root, jid(1), "falar", marca="orna", parametros={"texto": "Abertura da campanha"},
              saidas={"fala.mp3": b"a"})
    itens = cliente.get("/painel/busca?q=abertura", auth=OK).json()["itens"]
    assert [i for i in itens if i["grupo"] == "Histórico"] == [{
        "grupo": "Histórico", "titulo": "“Abertura da campanha”", "sub": "Voz · 12/12 12:00",
        "url": f"/painel/historico#h-{jid(1)}", "tocar": f"/painel/historico/{jid(1)}/arquivo/fala.mp3",
        "cliente": "orna"}]
