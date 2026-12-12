"""API da central para o quadro de revisão: o MCP lê e move versões (tokens total e mcp; o de voz não)."""
import json
import os

import pytest

from falsos import AUTH

TOKEN_MCP = "m" * 40
TOKEN_VOZ = "v" * 40
MCP = {"Authorization": f"Bearer {TOKEN_MCP}"}
VOZ = {"Authorization": f"Bearer {TOKEN_VOZ}"}


@pytest.fixture
def cliente(montar, root):
    c = root / "clientes" / "orna"
    (c / "projetos" / "p1" / "entregas").mkdir(parents=True)
    (c / "projetos" / "p1" / ".tmp").mkdir()
    (c / "cliente.json").write_text(json.dumps({"nome": "Orna"}))
    (c / "projetos" / "p1" / "video.json").write_text(json.dumps({"receita": "narrado", "narracao": {"voz": "Pessoa"}}))
    (c / "projetos" / "p1" / "entregas" / "v1.mp4").write_bytes(b"mp4")
    (c / "projetos" / "p1" / ".tmp" / "previa-1.mp4").write_bytes(b"mp4")
    os.utime(c / "projetos" / "p1" / ".tmp" / "previa-1.mp4", (1_000, 1_000))
    app, _ = montar(token_mcp=TOKEN_MCP, token_voz=TOKEN_VOZ)
    return app


def mover(app, para, versao="v1.mp4", cab=MCP, **extra):
    corpo = {"cliente": "orna", "projeto": "p1", "versao": versao, "para": para, "quem": "hermes-david", **extra}
    return app.post("/revisao/mover", headers=cab, json=corpo)


def test_listar_versoes_com_status(cliente):
    r = cliente.get("/revisao", params={"cliente": "orna"}, headers=MCP)
    assert r.status_code == 200
    versoes = {v["versao"]: v for v in r.json()["versoes"]}
    assert versoes["v1.mp4"]["status"] == "produzido" and versoes["v1.mp4"]["tipo"] == "entrega"
    assert versoes["previa-1.mp4"]["rotulo"] == "Produzido"
    assert versoes["v1.mp4"]["voz"] == "outra voz"          # voz de pessoa real nunca sai
    assert versoes["v1.mp4"]["ultimo_motivo_reprovacao"] is None


def test_mover_e_ler_o_motivo(cliente, root):
    assert mover(cliente, "revisao").status_code == 200
    r = mover(cliente, "reprovado", motivo="logo cortado no fim")
    assert r.status_code == 200 and r.json()["status"] == "reprovado"
    v = next(x for x in cliente.get("/revisao", params={"cliente": "orna"}, headers=MCP).json()["versoes"]
             if x["versao"] == "v1.mp4")
    assert v["status"] == "reprovado" and v["ultimo_motivo_reprovacao"] == "logo cortado no fim"
    hist = v["historico"]
    assert hist[-1]["quem"] == "hermes-david" and hist[-1]["via"] == "mcp" and hist[-1]["de"] == "revisao"
    assert (root / "trabalho" / "revisao" / "revisoes.json").is_file()
    assert not any((root / "clientes").rglob("revisoes.json"))   # pastas dos clientes não mudam


def test_transicao_invalida_409_e_motivo_obrigatorio_400(cliente):
    r = mover(cliente, "aprovado")
    assert r.status_code == 409 and r.json()["codigo"] == "TRANSICAO_INVALIDA"
    mover(cliente, "revisao")
    assert mover(cliente, "reprovado").status_code == 400
    assert mover(cliente, "reprovado", motivo="x" * 501).status_code == 400


@pytest.mark.parametrize("campos", [{"versao": "nao.mp4"}, {"versao": "../v1.mp4"}, {"projeto": "zz"},
                                    {"cliente": "outro"}, {"cliente": "../orna"}, {"versao": "render-v1.mp4"}])
def test_versao_inexistente_404(cliente, campos):
    r = mover(cliente, "revisao", **campos)
    assert r.status_code in (400, 404)
    if r.status_code == 404:
        assert r.json()["mensagem"] == "versão não encontrada"


def test_listar_cliente_inexistente_404(cliente):
    for c in ["outro", "../orna", ""]:
        assert cliente.get("/revisao", params={"cliente": c}, headers=MCP).status_code in (400, 404)


def test_token_de_voz_nao_mexe_no_quadro(cliente):
    assert cliente.get("/revisao", params={"cliente": "orna"}, headers=VOZ).status_code == 403
    assert mover(cliente, "revisao", cab=VOZ).status_code == 403


def test_sem_token_401_e_token_total_funciona(cliente):
    assert cliente.get("/revisao", params={"cliente": "orna"}).status_code == 401
    r = mover(cliente, "revisao", cab=AUTH)
    assert r.status_code == 200 and r.json()["historico"][-1]["via"] == "total"


def test_put_nao_grava_no_arquivo_de_revisoes(cliente):
    r = cliente.put("/arquivos/trabalho/revisao/revisoes.json", headers=AUTH, content=b"{}")
    assert r.status_code in (400, 403)


def test_mover_versao_com_espaco_e_acento(cliente, root):
    p = root / "clientes" / "orna" / "projetos" / "Reel Natal"
    (p / "entregas").mkdir(parents=True)
    (p / "video.json").write_text("{}")
    (p / "entregas" / "versão final.mp4").write_bytes(b"mp4")
    r = cliente.post("/revisao/mover", headers=MCP, json={"cliente": "orna", "projeto": "Reel Natal",
                                                          "versao": "versão final.mp4", "para": "revisao",
                                                          "quem": "hermes-david"})
    assert r.status_code == 200 and r.json()["status"] == "revisao"
    for ruim in [{"projeto": "../orna"}, {"projeto": "a/b"}, {"versao": "../v1.mp4"}, {"versao": "a\b.mp4"}]:
        corpo = {"cliente": "orna", "projeto": "Reel Natal", "versao": "versão final.mp4", "para": "revisao",
                 "quem": "x", **ruim}
        assert cliente.post("/revisao/mover", headers=MCP, json=corpo).status_code in (400, 404), ruim


def test_api_mostra_produzido_quando_o_mp4_foi_regravado(cliente, root):
    assert mover(cliente, "revisao").status_code == 200
    f = root / "clientes" / "orna" / "projetos" / "p1" / "entregas" / "v1.mp4"
    f.write_bytes(b"outro conteudo")
    v = next(x for x in cliente.get("/revisao", params={"cliente": "orna"}, headers=MCP).json()["versoes"]
             if x["versao"] == "v1.mp4")
    assert v["status"] == "produzido" and v["historico"][-1]["motivo"] == "arquivo refeito"
    assert mover(cliente, "revisao").status_code == 200              # parte de Produzido de novo


def test_listar_usa_a_mesma_checagem_de_mover(cliente, root, monkeypatch):
    """/revisao não lista versão que /revisao/mover recusaria (symlink para fora, arquivo sumido...)."""
    import studio_api.app as app_mod
    real = app_mod.seguro
    monkeypatch.setattr(app_mod, "seguro", lambda d, v: v.nome != "v1.mp4" and real(d, v))
    nomes = [v["versao"] for v in cliente.get("/revisao", params={"cliente": "orna"}, headers=MCP).json()["versoes"]]
    assert nomes == ["previa-1.mp4"]


def test_listar_nao_mostra_symlink_para_fora(cliente, root, tmp_path_factory):
    fora = tmp_path_factory.mktemp("fora") / "segredo.mp4"
    fora.write_bytes(b"x")
    try:
        os.symlink(fora, root / "clientes" / "orna" / "projetos" / "p1" / "entregas" / "link.mp4")
    except OSError:
        pytest.skip("sem permissão para criar symlink neste Windows")
    nomes = [v["versao"] for v in cliente.get("/revisao", params={"cliente": "orna"}, headers=MCP).json()["versoes"]]
    assert "link.mp4" not in nomes


def test_clone_nunca_sai_pela_api_do_mcp(cliente, root):
    """Clones aparecem no painel (10/12), mas não na API que o MCP lê: /revisao e /revisao/mover dizem "outra voz"."""
    pasta = root / "vozes-omni" / "compartilhadas" / "pessoa"
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "voz.json").write_text(json.dumps({"nome": "Pessoa", "origem": "clonada",   # o campo novo não abre a API
                                                "descricao": "x | Consentimento declarado via cubo-studio em 2026"}))
    for cab in (MCP, AUTH):
        v = next(x for x in cliente.get("/revisao", params={"cliente": "orna"}, headers=cab).json()["versoes"]
                 if x["versao"] == "v1.mp4")
        assert v["voz"] == "outra voz", cab
    r = mover(cliente, "revisao")
    assert r.status_code == 200 and r.json()["voz"] == "outra voz" and "Pessoa" not in r.text


def _desenhada_com_versao_clonada(root, ativa):
    """Raiz desenhada (v1) e uma v2 clonada; `ativa` escolhe qual vale (como o motor faz)."""
    pasta = root / "vozes-omni" / "compartilhadas" / "pessoa"
    raiz = {"nome": "Pessoa", "descricao": "Voz desenhada (OmniVoice, semente 1): feminina", "ativa": ativa}
    for n, meta in (("v1", {"origem": "desenhada", "descricao": raiz["descricao"]}),
                    ("v2", {"origem": "clonada", "descricao": "x | Consentimento declarado via cubo-studio"})):
        (pasta / "versoes" / n).mkdir(parents=True, exist_ok=True)
        (pasta / "versoes" / n / "voz.json").write_text(json.dumps(meta))
        (pasta / "versoes" / n / "referencia.wav").write_bytes(b"RIFF")
    (pasta / "voz.json").write_text(json.dumps(raiz))
    (pasta / "referencia.wav").write_bytes(b"RIFF")


def _voz_na_revisao(cliente):
    return next(x for x in cliente.get("/revisao", params={"cliente": "orna"}, headers=MCP).json()["versoes"]
                if x["versao"] == "v1.mp4")["voz"]


@pytest.mark.parametrize("ativa", ["v2", None, "v9"])   # sem ativa válida, o motor usa a mais nova (a v2 clonada)
def test_desenhada_com_versao_clonada_ativa_nao_sai_pela_api(cliente, root, ativa):
    _desenhada_com_versao_clonada(root, ativa)
    assert _voz_na_revisao(cliente) == "outra voz"
    r = mover(cliente, "revisao")
    assert r.status_code == 200 and r.json()["voz"] == "outra voz" and "Pessoa" not in r.text


def test_desenhada_com_a_v1_desenhada_ativa_sai_pelo_nome(cliente, root):
    _desenhada_com_versao_clonada(root, "v1")
    assert _voz_na_revisao(cliente) == "Pessoa"
