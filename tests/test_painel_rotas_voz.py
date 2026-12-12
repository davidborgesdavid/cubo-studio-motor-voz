"""Rotas do estúdio de voz no painel: Biblioteca (/painel/vozes), amostras, Criar voz (/painel/voz) e afins."""
import json
import re

import pytest
from falsos import MotorFalso, cap, definir_status
from test_painel import HASH, OK, painel  # noqa: F401

FETCH = {"content-type": "application/x-www-form-urlencoded", "x-painel": "fetch"}


@pytest.fixture
def estudio(painel, montar):  # noqa: F811
    motor = MotorFalso("motor-voz", "http://motor-voz:8000",
                       [cap("falar", vram_mb=0), cap("amostra-voz", vram_mb=0),
                        cap("listar-vozes", pesada=False), cap("pronuncia", pesada=False)])
    cliente, _ = montar(motor, painel_senha_sha256=HASH, fila=True, fila_rodada_min_s=0)
    return cliente


def token(estudio, rota="/painel/vozes"):
    return re.search(r'data-csrf="([0-9a-f]+)"', estudio.get(rota, auth=OK).text).group(1)


def jobs(root):
    return [json.loads((p / "job.json").read_text(encoding="utf-8"))
            for p in sorted((root / "trabalho").glob("j_*")) if (p / "job.json").is_file()]


def linha(html, voz_id):
    inicio = html.index(f'<tr data-voz="{voz_id}"')
    return html[inicio:html.index("</tr>", inicio)]


def test_biblioteca_em_tabela_com_todas_as_vozes(estudio):
    html = estudio.get("/painel/vozes", auth=OK).text
    assert "<table" in html and 'data-menu="vozes" aria-current="page"' in html
    assert {"compartilhadas/doce", "compartilhadas/pessoa", "cubo/david"} <= set(re.findall(r'<tr data-voz="([^"]+)"', html))
    assert "clone" in linha(html, "cubo/david") and "Usar com Orna" in linha(html, "compartilhadas/doce")
    assert "Orna" in linha(html, "compartilhadas/doce")            # favorita de (cliente.json antigo: "Doce")
    assert "filtros.js" in html and "voz.js" in html


def test_filtro_por_link(estudio):
    html = estudio.get("/painel/vozes?origem=clonada", auth=OK).text
    assert set(re.findall(r'<tr data-voz="([^"]+)"', html)) == {"compartilhadas/pessoa", "cubo/david"}


def test_amostra_global_toca_e_nome_estranho_da_404(estudio, root):
    alvo = root / "vozes-omni" / "amostras" / "compartilhadas" / "doce" / "v1.wav"
    alvo.parent.mkdir(parents=True)
    alvo.write_bytes(b"RIFFamostra")
    assert estudio.get("/painel/amostra/compartilhadas/doce/v1.wav", auth=OK).content == b"RIFFamostra"
    assert 'data-tocar-url="/painel/amostra/compartilhadas/doce/v1.wav"' in estudio.get("/painel/vozes", auth=OK).text
    for ruim in ["compartilhadas/doce/v1.mp3", "compartilhadas/doce/x.wav", "..%2F..%2Fx/doce/v1.wav"]:
        assert estudio.get(f"/painel/amostra/{ruim}", auth=OK).status_code == 404
    assert estudio.get("/painel/amostra/compartilhadas/doce/v1.wav").status_code == 401


def test_gerar_amostras_que_faltam_sem_repetir(estudio, root):
    csrf = token(estudio)
    r = estudio.post("/painel/vozes/amostras", data={"csrf": csrf}, headers=FETCH, auth=OK)
    assert r.status_code == 200 and r.json()["criados"] == 3
    criados = [j for j in jobs(root) if j["capacidade"] == "amostra-voz"]
    assert sorted(j["parametros"]["voz_id"] for j in criados) == ["compartilhadas/doce", "compartilhadas/pessoa",
                                                                   "cubo/david"]
    assert {j["cliente"] for j in criados} == {"painel"}
    assert estudio.post("/painel/vozes/amostras", data={"csrf": csrf}, headers=FETCH, auth=OK).json()["criados"] == 0
    assert estudio.post("/painel/vozes/amostras", data={"csrf": "x"}, headers=FETCH, auth=OK).status_code == 403


def test_pagina_de_90_vozes_fica_pequena(estudio, root):
    for i in range(90):
        v = root / "vozes-omni" / "compartilhadas" / f"v{i:02d}"
        v.mkdir(parents=True)
        (v / "voz.json").write_text(json.dumps({"nome": f"Voz {i}", "descricao": "Voz desenhada (OmniVoice): female"}))
        (v / "referencia.wav").write_bytes(b"RIFF")
    html = estudio.get("/painel/vozes", auth=OK).text
    assert html.count("<tr data-voz=") == 93 and len(html.encode()) < 200_000


class CatalogoFalso:
    def __init__(self, dados=None, aviso=None):
        self.dados = dados if dados is not None else {
            "vozes": [{"nome": "Helena", "tipo": "omnivoice", "descricao": "female"},
                      {"nome": "Cubo Ryan", "tipo": "cloned"}],
            "tags": {"pausas": [{"tag": "pausa", "segundos": 0.4}], "sons": [], "emocoes": []}}
        self.aviso = aviso
        self.donos = []

    def ler(self, dono):
        self.donos.append(dono)
        return self.dados, self.aviso


class LeveFalso:
    def __init__(self):
        self.pedidos = []

    def rodar(self, capacidade, parametros, arquivo):
        self.pedidos.append((capacidade, parametros))
        return {"dicionario": {"termos": {"SGT": "ésse gê tê"}, "proibidas": []}}


def gerar(estudio, **campos):
    dados = {"csrf": token(estudio, "/painel/voz?cliente=orna"), "texto": "Oi [pausa] tudo",
             "vozes": "Helena\nCubo Ryan", "cliente": "orna", **campos}
    return estudio.post("/painel/voz/gerar", data=dados, headers=FETCH, auth=OK)


def test_tela_criar_voz(estudio):
    html = estudio.get("/painel/voz?cliente=orna&voz=Helena", auth=OK).text
    assert 'data-menu="voz" aria-current="page"' in html and 'id="estudio-voz"' in html
    assert 'data-voz-inicial="Helena"' in html and "tags.js" in html and "voz.js" in html
    assert "Em construção" not in html


def test_catalogo_pelo_motor_com_cliente_ativo(estudio):
    falso = CatalogoFalso()
    estudio.app.state.catalogo_voz = falso
    r = estudio.get("/painel/voz/catalogo?cliente=orna", auth=OK).json()
    assert [v["nome"] for v in r["vozes"]] == ["Helena", "Cubo Ryan"] and r["fora"] is False
    assert falso.donos == ["orna"]
    estudio.app.state.catalogo_voz = CatalogoFalso(dados=None, aviso="motor de voz fora do ar: x")
    estudio.app.state.catalogo_voz.dados = None
    fora = estudio.get("/painel/voz/catalogo?cliente=orna", auth=OK).json()
    assert fora["fora"] is True and "fora do ar" in fora["aviso"]


def test_gerar_cria_um_job_por_voz_do_cliente(estudio, root):
    r = gerar(estudio, velocidade="1.1", estilo="natural")
    assert r.status_code == 200, r.text
    falas = [j for j in jobs(root) if j["capacidade"] == "falar"]
    assert sorted((j["parametros"]["voz"], j["cliente"], j["origem"]) for j in falas) == [
        ("Cubo Ryan", "orna", "painel"), ("Helena", "orna", "painel")]
    assert all(j["parametros"]["pronuncia_cliente"] == "orna" and j["parametros"]["cliente"] == "orna"
               and j["parametros"]["velocidade"] == 1.1 for j in falas)
    corpo = r.json()
    assert len(corpo["falas"]) == 2 and corpo["cota"]["cliente"] == "orna" and corpo["cota"]["usado"] == 2
    from studio_api import historico
    assert {historico.ler(root / "trabalho" / f["job_id"])["comparacao"] for f in corpo["falas"]} == {
        corpo["comparacao"]}


def test_gerar_com_a_cota_esgotada_nao_cria_nada(estudio, root):
    (root / "trabalho" / "cotas.json").write_text(json.dumps({"orna": 1}))
    r = gerar(estudio)
    assert r.status_code == 429 and "cota" in r.json()["erro"]
    assert [j for j in jobs(root) if j["capacidade"] == "falar"] == []


@pytest.mark.parametrize("campos,status", [({"cliente": "todos"}, 400), ({"cliente": "sumiu"}, 400),
                                           ({"vozes": "A\nB\nC\nD\nE"}, 400), ({"texto": "x" * 2501}, 400),
                                           ({"estilo": "locutor"}, 400), ({"csrf": "errado"}, 403)])
def test_gerar_recusa(estudio, root, campos, status):
    assert gerar(estudio, **campos).status_code == status
    assert [j for j in jobs(root) if j["capacidade"] == "falar"] == []


def test_estado_saida_e_marcar(estudio, root):
    ids = [f["job_id"] for f in gerar(estudio).json()["falas"]]
    estado = estudio.get("/painel/voz/estado?jobs=" + ",".join(ids), auth=OK).json()
    assert [f["id"] for f in estado["falas"]] == ids
    assert estudio.get("/painel/voz/estado?jobs=../x", auth=OK).status_code == 400
    saida = root / "trabalho" / ids[0] / "saida"
    saida.mkdir(parents=True, exist_ok=True)
    (saida / "fala.wav").write_bytes(b"RIFFfala")
    assert estudio.get(f"/painel/voz/saida/{ids[0]}/fala.wav", auth=OK).content == b"RIFFfala"
    baixar = estudio.get(f"/painel/voz/saida/{ids[0]}/fala.wav?baixar=1", auth=OK)
    assert "attachment" in baixar.headers["content-disposition"]
    assert estudio.get(f"/painel/voz/saida/{ids[0]}/job.json", auth=OK).status_code == 404
    # ✓ e ★ pela rota de marcação do histórico (plano B), como o voz.js faz: preferida numa, tirar das irmãs
    for jid in ids:  # a ✓ só aparece com a fala pronta
        definir_status(root, jid, "concluido")
    csrf = token(estudio, "/painel/voz")
    for jid, acao in [(ids[1], "preferida"), (ids[0], "tirar-preferida"), (ids[1], "estrela")]:
        r = estudio.post(f"/painel/historico/{jid}", data={"csrf": csrf, "acao": acao}, headers=FETCH, auth=OK)
        assert r.status_code == 200 and r.json()["ok"] is True
    from studio_api import historico
    assert [bool(historico.ler(root / "trabalho" / j).get("preferida")) for j in ids] == [False, True]
    assert historico.ler(root / "trabalho" / ids[1]).get("guardado") is True


def test_pronuncia_do_cliente(estudio):
    leve = LeveFalso()
    estudio.app.state.leve_voz = leve
    r = estudio.get("/painel/voz/pronuncia?cliente=orna", auth=OK).json()
    assert r["regras"] == [{"termo": "SGT", "falado": "ésse gê tê"}]
    csrf = token(estudio, "/painel/voz")
    ok = estudio.post("/painel/voz/pronuncia", data={"csrf": csrf, "cliente": "orna", "acao": "adicionar",
                                                     "termo": "CRM", "falar_como": "cê érre ême"}, headers=FETCH, auth=OK)
    assert ok.status_code == 200
    assert leve.pedidos[-1] == ("pronuncia", {"acao": "adicionar", "cliente": "orna", "termo": "CRM",
                                              "falar_como": "cê érre ême"})
    assert estudio.post("/painel/voz/pronuncia", data={"csrf": csrf, "cliente": "orna", "acao": "proibir",
                                                       "termo": "x"}, headers=FETCH, auth=OK).status_code == 400


def test_usar_com_so_nas_vozes_do_cliente_ativo_ou_compartilhadas(estudio):
    html = estudio.get("/painel/vozes?cliente=orna", auth=OK).text
    assert "Usar com Orna" in linha(html, "compartilhadas/doce")
    assert 'href="/painel/voz?cliente=orna&amp;voz=Doce"' in linha(html, "compartilhadas/doce")
    assert "Usar com" not in linha(html, "cubo/david")          # voz de outro cliente: nada de "Usar com Orna"


def test_usar_com_todos_os_clientes_abre_o_seletor(estudio):
    html = estudio.get("/painel/vozes?cliente=todos", auth=OK).text
    for voz_id in ("compartilhadas/doce", "cubo/david"):
        assert 'data-escolher-cliente' in linha(html, voz_id) and "/painel/voz?" not in linha(html, voz_id)


def _busca(estudio, q, cliente):
    r = estudio.get("/painel/busca", params={"q": q, "cliente": cliente}, auth=OK)
    return [i for i in r.json()["itens"] if i["grupo"] == "Usar voz"]


def test_busca_usar_voz_so_com_vozes_do_cliente_ativo_ou_compartilhadas(estudio):
    assert [i["url"] for i in _busca(estudio, "doce", "orna")] == ["/painel/voz?voz=Doce"]
    assert _busca(estudio, "david", "orna") == []               # voz do grupo cubo não aparece para a Orna
    assert _busca(estudio, "doce", "todos") == []


def test_criar_voz_aceita_voz_na_url(estudio):
    html = estudio.get("/painel/voz?voz=Doce", auth=OK).text
    assert 'data-voz-inicial="Doce"' in html


def test_clique_duplo_nas_amostras_nao_repete_mesmo_com_a_lista_de_jobs_atrasada(estudio, root, monkeypatch):
    from studio_api.jobs import Jobs
    monkeypatch.setattr(Jobs, "nao_finalizados", lambda self, fresco=False: [])   # a lista em cache ainda não viu
    csrf = token(estudio)
    assert estudio.post("/painel/vozes/amostras", data={"csrf": csrf}, headers=FETCH, auth=OK).json()["criados"] == 3
    assert estudio.post("/painel/vozes/amostras", data={"csrf": csrf}, headers=FETCH, auth=OK).json()["criados"] == 0
    criados = [j for j in jobs(root) if j["capacidade"] == "amostra-voz"]
    assert len(criados) == 3
    doce = next(j for j in criados if j["parametros"]["voz_id"] == "compartilhadas/doce")
    definir_status(root, doce["id"], "erro")                     # o job da Doce acabou (sem amostra): pode pedir de novo
    assert estudio.post("/painel/vozes/amostras", data={"csrf": csrf}, headers=FETCH, auth=OK).json()["criados"] == 1


def test_tentar_de_novo_entra_na_mesma_comparacao(estudio, root):
    from studio_api import historico
    primeira = gerar(estudio).json()
    r = gerar(estudio, vozes="Helena", comparacao=primeira["comparacao"])
    assert r.status_code == 200 and r.json()["comparacao"] == primeira["comparacao"]
    assert historico.ler(root / "trabalho" / r.json()["falas"][0]["job_id"])["comparacao"] == primeira["comparacao"]
    lixo = gerar(estudio, vozes="Helena", comparacao="../x").json()["comparacao"]
    assert lixo != "../x" and len(lixo) == 12
