"""Painel /painel/quadro: colunas, cartões só texto, "ver mais", painel lateral, menu e escrita protegida."""
import json
import os
import re
from datetime import UTC, datetime

import pytest

from test_painel import CSP, HASH, OK, painel  # noqa: F401  (fixture do painel)

AGORA = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
V1 = "orna/p1/entrega/v1.mp4"
PREVIA = "orna/p1/previa/previa-1.mp4"


def mover_direto(root, chave, *passos):
    from studio_api.quadro import Revisoes
    loja = Revisoes(root / "trabalho")
    for p in passos:
        loja.mover(chave, p, "david", motivo="áudio estourado" if p == "reprovado" else None, agora=AGORA)


def job(root, jid, capacidade, status, cliente="orna", projeto="p1", erro=None):
    p = root / "trabalho" / jid
    p.mkdir(parents=True)
    (p / "job.json").write_text(json.dumps({"id": jid, "capacidade": capacidade,
                                            "parametros": {"cliente": cliente, "projeto": projeto}}))
    (p / "status.json").write_text(json.dumps({"id": jid, "capacidade": capacidade, "motor": "motor-videos",
                                               "status": status, "etapa": "aguardando a GPU", "erro": erro,
                                               "criado_em": "2026-12-06T14:00:00+00:00",
                                               "atualizado_em": datetime.now(UTC).isoformat()}))


def coluna(html, nome):
    m = re.search(rf'<section class="coluna" id="col-{nome}".*?</section>', html, re.S)
    assert m, nome
    return m.group(0)


# --- leitura -----------------------------------------------------------------------------------------------------

def test_quadro_pelo_endereco_com_revisao_marcada_no_menu(painel):
    r = painel.get("/painel/quadro", auth=OK)
    assert r.status_code == 200 and 'id="col-produzido"' in r.text
    assert 'data-menu="revisao" aria-current="page"' in r.text


def test_colunas_na_ordem_e_finais_escondidas(painel):
    html = painel.get("/painel/quadro", auth=OK).text
    ids = re.findall(r'<section class="coluna" id="col-([a-z]+)"', html)
    assert ids == ["fila", "produzindo", "produzido", "revisao", "cliente"]
    ids = re.findall(r'<section class="coluna" id="col-([a-z]+)"',
                     painel.get("/painel/quadro?finais=1", auth=OK).text)
    assert ids[-2:] == ["aprovado", "reprovado"]


def test_cartao_so_texto_sem_video_e_versoes_antigas_recolhidas(painel):
    html = painel.get("/painel/quadro", auth=OK).text
    produzido = coluna(html, "produzido")
    assert "Orna" in produzido and "p1" in produzido and "v1.mp4" in produzido and "narrado" in produzido
    assert "Doce" in produzido and "há " in produzido
    assert "<video" not in html                        # vídeo só no painel lateral
    assert "1 versão antiga" in produzido and "previa-1.mp4" in produzido   # a prévia é a antiga do p1


def test_status_em_texto_e_cartao_na_coluna_certa(painel, root):
    mover_direto(root, V1, "revisao")
    html = painel.get("/painel/quadro", auth=OK).text
    assert "v1.mp4" in coluna(html, "revisao") and "v1.mp4" not in coluna(html, "produzido")
    assert 'class="selo-status">Revisão interna<' in coluna(html, "revisao")
    mover_direto(root, V1, "reprovado")
    html = painel.get("/painel/quadro?finais=1", auth=OK).text
    rep = coluna(html, "reprovado")
    assert "v1.mp4" in rep and "áudio estourado" in rep


def test_jobs_de_video_em_fila_e_produzindo_com_erro(painel, root):
    job(root, "j_20261206_140000_0001", "videos-previa", "na_fila")
    job(root, "j_20261206_140000_0002", "videos-entregar", "erro", erro={"mensagem": "faltou <a> narração"})
    job(root, "j_20261206_140000_0003", "falar", "na_fila")
    html = painel.get("/painel/quadro", auth=OK).text
    assert "prévia" in coluna(html, "fila") and "Orna" in coluna(html, "fila")
    prod = coluna(html, "produzindo")
    assert ">erro<" in prod and "faltou &lt;a&gt; narração" in prod
    assert "falar" not in html


def test_filtro_de_cliente(painel, root):
    (root / "clientes" / "outro").mkdir()
    (root / "clientes" / "outro" / "cliente.json").write_text(json.dumps({"nome": "Outro"}))
    html = painel.get("/painel/quadro?cliente=outro", auth=OK).text
    assert "v1.mp4" not in html
    assert "v1.mp4" in painel.get("/painel/quadro?cliente=orna", auth=OK).text
    assert painel.get("/painel/quadro?cliente=../x", auth=OK).status_code == 200


def _muitos(root, n, projeto_por_versao=True):
    c = root / "clientes" / "orna" / "projetos"
    for i in range(n):
        p = c / (f"x{i:03d}" if projeto_por_versao else "x")
        (p / "entregas").mkdir(parents=True, exist_ok=True)
        (p / "video.json").write_text('{"receita": "narrado"}')
        f = p / "entregas" / f"v{i:03d}.mp4"
        f.write_bytes(b"mp4")
        os.utime(f, (5_000 + i, 5_000 + i))


def test_20_por_coluna_e_ver_mais_por_cursor(painel, root):
    _muitos(root, 45)
    html = painel.get("/painel/quadro", auth=OK).text
    prod = coluna(html, "produzido")
    assert prod.count('class="cartao versao"') == 20
    m = re.search(r'data-coluna="produzido" data-depois="([^"]+)"', prod)
    assert m and "ver mais" in prod
    r = painel.get("/painel/quadro/coluna", params={"coluna": "produzido", "depois": m.group(1)}, auth=OK)
    assert r.status_code == 200 and r.text.count('class="cartao versao"') == 20
    assert r.headers["cache-control"] == "private, no-store"
    vistos = set(re.findall(r'data-chave="([^"]+)"', prod)) & set(re.findall(r'data-chave="([^"]+)"', r.text))
    assert not vistos                                       # sem repetir cartão
    r2 = painel.get("/painel/quadro/coluna", params={"coluna": "produzido", "depois": r.headers["x-depois"]},
                    auth=OK)
    assert r2.text.count('class="cartao versao"') == 6 and r2.headers.get("x-depois", "") == ""


@pytest.mark.parametrize("params", [{"coluna": "nada"}, {"coluna": "produzido", "depois": "nao/existe/entrega/x.mp4"},
                                    {"coluna": "aprovado"}])
def test_coluna_invalida_ou_cursor_sumido(painel, params):
    r = painel.get("/painel/quadro/coluna", params=params, auth=OK)
    assert r.status_code in (200, 404, 409)
    if params["coluna"] == "aprovado":
        assert r.status_code == 200                            # finais existem como coluna paginável
    elif params["coluna"] == "nada":
        assert r.status_code == 404
    else:
        assert r.status_code == 409 and "recarregue" in r.text


def test_painel_lateral_com_video_historico_e_comparar(painel, root):
    mover_direto(root, V1, "revisao", "reprovado")
    r = painel.get("/painel/quadro/versao", params={"chave": V1, "parcial": "1"}, auth=OK)
    assert r.status_code == 200 and "<html" not in r.text
    assert '<video' in r.text and 'preload="metadata"' in r.text and 'aria-label="' in r.text
    assert "áudio estourado" in r.text and "david" in r.text and "Revisão interna" in r.text
    assert "/painel/comparar?a=" in r.text and "previa-1.mp4" in r.text    # comparar com a anterior
    cheia = painel.get("/painel/quadro/versao", params={"chave": V1}, auth=OK)
    assert "<html" in cheia.text and cheia.headers["content-security-policy"] == CSP


@pytest.mark.parametrize("chave", ["orna/p1/entrega/../../docs/base.png", "orna/p1/entrega/nao.mp4", "x",
                                   "orna/p1/previa/render-v1.mp4", "orna/p1/entrega/v1.mp4\0"])
def test_painel_lateral_so_versoes_validas(painel, chave):
    assert painel.get("/painel/quadro/versao", params={"chave": chave}, auth=OK).status_code == 404


@pytest.mark.parametrize("rota", ["/painel/quadro", "/painel/quadro/coluna?coluna=fila",
                                  f"/painel/quadro/versao?chave={V1}"])
def test_quadro_pede_senha_e_sem_cache(painel, rota):
    assert painel.get(rota).status_code == 401
    r = painel.get(rota, auth=OK)
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"


def test_quadro_mostra_clone_pelo_nome(painel, root):
    c = root / "clientes" / "orna"
    (c / "projetos" / "p1" / "video.json").write_text(json.dumps({"receita": "narrado", "narracao": {"voz": "Pessoa"}}))
    for rota in ["/painel/quadro", f"/painel/quadro/versao?chave={V1}"]:
        html = painel.get(rota, auth=OK).text
        assert "Pessoa" in html and "David" not in html, rota


def test_acessibilidade_basica(painel):
    html = painel.get("/painel/quadro", auth=OK).text
    assert 'aria-live="polite"' in html and 'id="lateral"' in html and 'role="dialog"' in html
    assert "@media (max-width:767px)" in html and 'role="tablist"' in html
    assert ":focus-visible" in html


# --- escrita: senha + CSRF + Origin -------------------------------------------------------------------------------

def _csrf(painel):
    html = painel.get("/painel/quadro", auth=OK).text
    return re.search(r'name="csrf" value="([0-9a-f]{64})"', html).group(1)


def _post(painel, dados, auth=OK, **cab):
    return painel.post("/painel/quadro/mover", data=dados, auth=auth, headers=cab, follow_redirects=False)


def test_mover_pelo_painel_grava_david_e_volta_ao_quadro(painel, root):
    r = _post(painel, {"chave": V1, "para": "revisao", "de": "produzido", "csrf": _csrf(painel)})
    assert r.status_code == 303 and r.headers["location"].startswith("/painel/quadro")
    from studio_api.quadro import Revisoes
    hist = Revisoes(root / "trabalho").todas()[V1]["historico"]
    assert hist[-1]["quem"] == "david" and hist[-1]["via"] == "painel" and hist[-1]["para"] == "revisao"


def test_mover_por_fetch_responde_json(painel):
    r = _post(painel, {"chave": V1, "para": "revisao", "csrf": _csrf(painel)}, **{"X-Quadro": "fetch",
              "Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
    j = r.json()
    assert j["ok"] and j["de"] == "produzido" and j["para"] == "revisao" and "Revisão interna" in j["mensagem"]
    assert r.headers["cache-control"] == "private, no-store"


def test_reprovar_exige_motivo_e_transicao_invalida_409(painel):
    t = _csrf(painel)
    cab = {"X-Quadro": "fetch"}
    r = _post(painel, {"chave": V1, "para": "aprovado", "csrf": t}, **cab)
    assert r.status_code == 409 and "não pode ir" in r.json()["mensagem"]
    _post(painel, {"chave": V1, "para": "revisao", "csrf": t})
    r = _post(painel, {"chave": V1, "para": "reprovado", "csrf": t, "motivo": ""}, **cab)
    assert r.status_code == 400 and "motivo" in r.json()["mensagem"]
    r = _post(painel, {"chave": V1, "para": "reprovado", "csrf": t, "motivo": "música alta"}, **cab)
    assert r.status_code == 200
    r = _post(painel, {"chave": V1, "para": "revisao", "de": "produzido", "csrf": t}, **cab)
    assert r.status_code == 409                                          # a tela estava velha
    sem_js = _post(painel, {"chave": V1, "para": "aprovado", "csrf": t})
    assert sem_js.status_code == 409 and "<html" in sem_js.text and "não pode ir" in sem_js.text


@pytest.mark.parametrize("dados,cab,esperado", [
    ({"csrf": "0" * 64}, {}, 403),                                                   # token errado
    ({}, {}, 403),                                                                   # sem token
    ({"csrf": None}, {"Origin": "https://malvado.example"}, 403),                    # outra origem
    ({"csrf": None}, {"Origin": "null"}, 403),
    ({"csrf": None}, {"Sec-Fetch-Site": "cross-site"}, 403),
    ({"csrf": None}, {"Sec-Fetch-Site": "same-site"}, 403),
])
def test_escrita_recusa_clique_forjado(painel, root, dados, cab, esperado):
    corpo = {"chave": V1, "para": "revisao"}
    if "csrf" in dados:
        corpo["csrf"] = dados["csrf"] or _csrf(painel)
    r = _post(painel, corpo, **cab)
    assert r.status_code == esperado
    assert not (root / "trabalho" / "revisao" / "revisoes.json").exists()


def test_escrita_pede_a_senha(painel, root):
    t = _csrf(painel)
    assert _post(painel, {"chave": V1, "para": "revisao", "csrf": t}, auth=None).status_code == 401
    assert _post(painel, {"chave": V1, "para": "revisao", "csrf": t}, auth=("david", "x")).status_code == 401
    assert not (root / "trabalho" / "revisao" / "revisoes.json").exists()


def test_csrf_amarrado_a_senha(root, montar, painel):
    import hashlib
    t = _csrf(painel)
    outra = hashlib.sha256(b"outra").hexdigest()
    cliente2, _ = montar(painel_senha_sha256=outra)
    html = cliente2.get("/painel/quadro", auth=("david", "outra")).text
    assert t not in html


@pytest.mark.parametrize("chave", ["orna/p1/entrega/../../docs/base.png", "orna/p1/entrega/nao.mp4",
                                   "../../etc/passwd", "orna/p1/entrega/v1.mp4\0"])
def test_escrita_so_em_versao_valida(painel, root, chave):
    r = _post(painel, {"chave": chave, "para": "revisao", "csrf": _csrf(painel)})
    assert r.status_code == 404
    assert not (root / "trabalho" / "revisao" / "revisoes.json").exists()


def test_get_nunca_altera_estado(painel, root):
    assert painel.get("/painel/quadro/mover", params={"chave": V1, "para": "revisao"}, auth=OK).status_code == 405
    for rota in ["/painel/quadro", f"/painel/quadro/versao?chave={V1}&para=revisao",
                 "/painel/quadro/coluna?coluna=produzido&para=revisao"]:
        painel.get(rota, auth=OK)
    assert not (root / "trabalho" / "revisao").exists()


def test_corpo_grande_ou_tipo_errado_recusado(painel):
    t = _csrf(painel)
    r = painel.post("/painel/quadro/mover", content=b"chave=" + b"x" * 20_000 + b"&csrf=" + t.encode(), auth=OK,
                    headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 413
    r = painel.post("/painel/quadro/mover", json={"chave": V1, "para": "revisao", "csrf": t}, auth=OK)
    assert r.status_code == 415


def test_js_do_quadro(painel):
    html = painel.get("/painel/quadro", auth=OK).text
    assert "document.hidden" in html and "20000" in html            # refresh só com a aba visível, a cada 20 s
    assert "'Escape'" in html and ".focus()" in html                 # Esc fecha e devolve o foco
    assert "X-Quadro" in html and "matchMedia('(max-width: 767px)')" in html


# --- orçamento: 500 versões --------------------------------------------------------------------------------------

def test_quadro_com_500_versoes_rapido_e_pequeno(painel, root):
    import time
    c = root / "clientes" / "orna" / "projetos"
    revisoes = {}
    status = ["produzido", "revisao", "cliente", "aprovado", "reprovado"]
    for i in range(500):
        p = c / f"proj-{i // 5:03d}"
        (p / "entregas").mkdir(parents=True, exist_ok=True)
        (p / "video.json").write_text('{"receita": "narrado", "narracao": {"voz": "Doce"}}')
        f = p / "entregas" / f"v{i % 5}.mp4"
        f.write_bytes(b"mp4")
        os.utime(f, (10_000 + i, 10_000 + i))
        s = status[(i // 5) % 5]          # um status por projeto: Produzido recolhe as versões antigas
        if s != "produzido":
            revisoes[f"orna/{p.name}/entrega/{f.name}"] = {"status": s, "historico": [
                {"de": "revisao", "para": s, "quem": "david", "via": "painel", "quando": AGORA.isoformat(),
                 "motivo": "motivo de teste " * 10 if s == "reprovado" else None}]}
    (root / "trabalho" / "revisao").mkdir(parents=True)
    (root / "trabalho" / "revisao" / "revisoes.json").write_text(json.dumps({"versao": 1, "revisoes": revisoes}))
    for i in range(30):
        job(root, f"j_20261206_1400{i:02d}_00aa", "videos-previa", "na_fila" if i % 2 else "rodando",
            projeto=f"proj-{i:03d}")
    painel.get("/painel/quadro?finais=1", auth=OK)                   # aquece o cache das vozes desenhadas
    import studio_api.painel as p
    p.CACHE_VERSOES_S = 0.0  # mede a página fria: a listagem de versões é varrida de novo
    try:
        inicio = time.perf_counter()
        r = painel.get("/painel/quadro?finais=1", auth=OK)
        gasto = time.perf_counter() - inicio
    finally:
        p.CACHE_VERSOES_S = 10.0
    assert r.status_code == 200
    assert r.text.count('class="cartao versao"') <= 20 * 5 and r.text.count('class="mais"') >= 3
    assert len(r.content) < 160 * 1024, len(r.content)   # 144 KB de quadro + ~8 KB fixos da casca (menu, player)
    print(f"quadro 500 versões: {gasto * 1000:.0f} ms, {len(r.content) / 1024:.0f} KB")
    assert gasto < 0.3, f"{gasto * 1000:.0f} ms"


def test_quadro_com_arquivo_de_revisoes_ilegivel_avisa_e_nao_cai(painel, root):
    (root / "trabalho" / "revisao").mkdir(parents=True)
    (root / "trabalho" / "revisao" / "revisoes.json").write_text("{quebrado")
    r = painel.get("/painel/quadro", auth=OK)
    assert r.status_code == 200 and "arquivo de revisões ilegível" in r.text
    assert "v1.mp4" in coluna(r.text, "produzido")
    t = re.search(r'name="csrf" value="([0-9a-f]{64})"', r.text).group(1)
    m = painel.post("/painel/quadro/mover", data={"chave": V1, "para": "revisao", "csrf": t}, auth=OK,
                    headers={"X-Quadro": "fetch"})
    assert m.status_code == 503 and "ilegível" in m.json()["mensagem"]
    assert (root / "trabalho" / "revisao" / "revisoes.json").read_text() == "{quebrado"


def test_mover_nao_bloqueia_o_event_loop(painel, root, monkeypatch):
    """Esperando a trava (ou varrendo o disco), o POST roda fora do event loop: /saude responde na hora."""
    import asyncio
    import time

    import httpx

    import studio_api.quadro as q
    monkeypatch.setattr(q, "TRAVA_ESPERA_S", 1.0)
    t = _csrf(painel)
    (root / "trabalho" / "revisao").mkdir(parents=True)
    trava = root / "trabalho" / "revisao" / "revisoes.lock"
    trava.write_text("outro processo")
    if q.fcntl is not None:  # Linux: a trava é flock, o arquivo sozinho não segura nada
        segura = open(trava, "a+")
        q.fcntl.flock(segura.fileno(), q.fcntl.LOCK_EX | q.fcntl.LOCK_NB)
        monkeypatch.setattr(q, "_teste_trava_segura", segura, raising=False)

    async def rodar():
        transporte = httpx.ASGITransport(app=painel.app)
        async with httpx.AsyncClient(transport=transporte, base_url="http://testserver") as c:
            async def mover():
                return await c.post("/painel/quadro/mover", data={"chave": V1, "para": "revisao", "csrf": t},
                                    auth=OK, headers={"X-Quadro": "fetch"})

            inicio = time.perf_counter()

            async def saude():
                await asyncio.sleep(0.1)
                await c.get("/saude")
                return time.perf_counter() - inicio - 0.1   # atraso medido desde que /saude pediu a vez

            return await asyncio.gather(mover(), saude())

    r, gasto = asyncio.run(rodar())
    assert r.status_code == 503
    assert gasto < 0.5, f"/saude esperou {gasto:.2f} s"


def test_painel_move_versao_com_nome_fora_do_padrao(painel, root):
    p = root / "clientes" / "orna" / "projetos" / "Reel Natal"
    (p / "entregas").mkdir(parents=True)
    (p / "video.json").write_text("{}")
    (p / "entregas" / "Reel final.mp4").write_bytes(b"mp4")
    chave = "orna/Reel Natal/entrega/Reel final.mp4"
    html = painel.get("/painel/quadro", auth=OK).text
    assert f'data-chave="{chave}"' in html
    assert painel.get("/painel/quadro/versao", params={"chave": chave}, auth=OK).status_code == 200
    r = _post(painel, {"chave": chave, "para": "revisao", "csrf": _csrf(painel)}, **{"X-Quadro": "fetch"})
    assert r.status_code == 200 and r.json()["para"] == "revisao"


def test_quadro_varre_as_versoes_uma_vez_com_cache_curto(painel, root, monkeypatch):
    import studio_api.painel as p
    chamadas = []
    real = p.versoes
    monkeypatch.setattr(p, "versoes", lambda *a, **k: (chamadas.append(k.get("cliente")), real(*a, **k))[1])
    agora = [1000.0]
    monkeypatch.setattr(p, "RELOGIO_CACHE", lambda: agora[0])
    painel.get("/painel/quadro", auth=OK)
    painel.get("/painel/quadro", auth=OK)
    assert len(chamadas) == 1                                        # segunda página veio do cache
    chamadas.clear()
    for nome in ("fila", "produzindo"):                              # o refresh automático não varre versões
        assert painel.get(f"/painel/quadro/coluna?coluna={nome}", auth=OK).status_code == 200
    assert chamadas == []
    painel.get("/painel/quadro/versao", params={"chave": V1, "parcial": "1"}, auth=OK)
    assert len(chamadas) <= 1                                         # painel lateral: uma varredura, no máximo
    chamadas.clear()
    agora[0] += 11                                                    # passou o TTL: lê de novo
    painel.get("/painel/quadro", auth=OK)
    assert len(chamadas) == 1


def test_quadro_reflete_mover_na_hora_mesmo_com_cache(painel, root):
    painel.get("/painel/quadro", auth=OK)
    mover_direto(root, V1, "revisao")
    assert "v1.mp4" in coluna(painel.get("/painel/quadro", auth=OK).text, "revisao")


# --- aprovar pede confirmação; aprovado tem volta -------------------------------------------------------------------

def test_aprovar_pelo_painel_pede_confirmacao(painel, root):
    from studio_api.quadro import Revisoes
    mover_direto(root, V1, "revisao")
    t = _csrf(painel)
    sem_js = _post(painel, {"chave": V1, "para": "aprovado", "de": "revisao", "csrf": t})
    assert sem_js.status_code == 200 and 'name="confirmado" value="1"' in sem_js.text   # página de confirmação
    assert Revisoes(root / "trabalho").status(V1) == "revisao"
    js = _post(painel, {"chave": V1, "para": "aprovado", "csrf": t}, **{"X-Quadro": "fetch"})
    assert js.status_code == 409 and js.json()["confirmar"] is True
    assert Revisoes(root / "trabalho").status(V1) == "revisao"
    ok = _post(painel, {"chave": V1, "para": "aprovado", "csrf": t, "confirmado": "1"}, **{"X-Quadro": "fetch"})
    assert ok.status_code == 200 and Revisoes(root / "trabalho").status(V1) == "aprovado"


def test_dialogo_proprio_de_confirmacao_e_nunca_confirm(painel, root):
    mover_direto(root, V1, "revisao")
    html = painel.get("/painel/quadro", auth=OK).text
    assert '<dialog id="confirmar"' in html and "showModal" in html
    assert re.search(r'value="aprovado"[^>]*data-confirmar=', coluna(html, "revisao"))
    assert not re.search(r"(?<![\w.])confirm\(|window\.confirm", html)


def test_desfazer_aprovacao_so_no_painel_lateral(painel, root):
    mover_direto(root, V1, "revisao", "aprovado")
    html = painel.get("/painel/quadro?finais=1", auth=OK).text
    assert "Desfazer" not in coluna(html, "aprovado")
    lateral = painel.get("/painel/quadro/versao", params={"chave": V1, "parcial": "1"}, auth=OK).text
    assert "Desfazer aprovação" in lateral and 'value="revisao"' in lateral
    r = _post(painel, {"chave": V1, "para": "revisao", "de": "aprovado", "csrf": _csrf(painel)},
              **{"X-Quadro": "fetch"})
    assert r.status_code == 200 and r.json()["para"] == "revisao"


def test_mp4_regravado_volta_a_produzido_no_quadro_e_na_api(painel, root, monkeypatch):
    import studio_api.painel as p
    agora = [1000.0]
    monkeypatch.setattr(p, "RELOGIO_CACHE", lambda: agora[0])
    assert _post(painel, {"chave": V1, "para": "revisao", "csrf": _csrf(painel)},
                 **{"X-Quadro": "fetch"}).status_code == 200
    f = root / "clientes" / "orna" / "projetos" / "p1" / "entregas" / "v1.mp4"
    f.write_bytes(b"mp4 refeito")
    os.utime(f, (3_000, 3_000))
    agora[0] += 11
    html = painel.get("/painel/quadro", auth=OK).text
    assert "v1.mp4" in coluna(html, "produzido") and "v1.mp4" not in coluna(html, "revisao")
    lateral = painel.get("/painel/quadro/versao", params={"chave": V1, "parcial": "1"}, auth=OK).text
    assert "arquivo refeito" in lateral
    from studio_api.quadro import Revisoes
    hist = Revisoes(root / "trabalho").todas()[V1]["historico"]
    assert hist[-1]["arquivo"] == {"mtime": 2000.0, "tamanho": 3}    # GET não gravou nada


def test_painel_lateral_mostra_os_ultimos_20_eventos(painel, root):
    eventos = [{"de": "revisao", "para": "revisao", "quem": f"pessoa{i:02d}", "via": "painel",
                "quando": AGORA.isoformat(), "motivo": None} for i in range(35)]
    (root / "trabalho" / "revisao").mkdir(parents=True)
    (root / "trabalho" / "revisao" / "revisoes.json").write_text(
        json.dumps({"revisoes": {V1: {"status": "revisao", "historico": eventos}}}))
    html = painel.get("/painel/quadro/versao", params={"chave": V1, "parcial": "1"}, auth=OK).text
    historico = re.search(r'<ol class="historico">(.*?)</ol>', html, re.S).group(1)
    assert historico.count("<li>") == 20 and "pessoa34" in historico and "pessoa14" not in historico


# --- sem JS, mover e "Cancelar" voltam à visão de onde o usuário veio (com o mesmo filtro de cliente) -------------

DE_ONDE = "http://testserver/painel/quadro?cliente=todos&finais=1"


def test_mover_sem_js_volta_a_visao_de_origem(painel):
    r = _post(painel, {"chave": V1, "para": "revisao", "csrf": _csrf(painel)}, Referer=DE_ONDE)
    assert r.status_code == 303 and r.headers["location"] == "/painel/quadro?cliente=todos&finais=1"


@pytest.mark.parametrize("ref", ["https://malvado.example/painel/quadro", "http://testserver/fora",
                                 "http://testserver/painel/../x", "http://testserver/painel/quadro/mover", None])
def test_mover_sem_js_com_origem_que_nao_vale_volta_ao_quadro(painel, ref):
    cab = {"Referer": ref} if ref else {}
    r = _post(painel, {"chave": V1, "para": "revisao", "csrf": _csrf(painel)}, **cab)
    assert r.status_code == 303 and r.headers["location"] == "/painel/quadro"


def test_confirmacao_cancela_e_confirma_para_a_visao_de_origem(painel, root):
    mover_direto(root, V1, "revisao")
    t = _csrf(painel)
    pagina_ = _post(painel, {"chave": V1, "para": "aprovado", "csrf": t}, Referer=DE_ONDE).text
    assert 'href="/painel/quadro?cliente=todos&amp;finais=1">Cancelar</a>' in pagina_
    voltar = re.search(r'name="voltar" value="([^"]*)"', pagina_).group(1)
    assert voltar == "/painel/quadro?cliente=todos&amp;finais=1"
    # o "Sim, aprovar" sai da página de confirmação (o Referer agora é /painel/quadro/mover): vale o campo oculto
    ok = _post(painel, {"chave": V1, "para": "aprovado", "csrf": t, "confirmado": "1",
                        "voltar": "/painel/quadro?cliente=todos&finais=1"},
               Referer="http://testserver/painel/quadro/mover")
    assert ok.status_code == 303 and ok.headers["location"] == "/painel/quadro?cliente=todos&finais=1"


@pytest.mark.parametrize("voltar", ["https://malvado.example/", "//malvado.example/painel", "/painel/../x",
                                    "/fora", "/painel\\..\\x", "javascript:alert(1)"])
def test_campo_voltar_que_nao_vale_e_ignorado(painel, root, voltar):
    mover_direto(root, V1, "revisao")
    r = _post(painel, {"chave": V1, "para": "aprovado", "csrf": _csrf(painel), "confirmado": "1", "voltar": voltar})
    assert r.status_code == 303 and r.headers["location"] == "/painel/quadro"
