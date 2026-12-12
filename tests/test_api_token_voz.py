# tests/test_api_token_voz.py — token restrito às capacidades de voz (acesso externo, ex.: Hermes na VPS)
import pytest

from falsos import AUTH, QUINTA_12H, MotorFalso, cap, video

TOKEN_VOZ = "v" * 40
VOZ = {"Authorization": f"Bearer {TOKEN_VOZ}"}


def voz() -> MotorFalso:
    return MotorFalso("motor-voz", "http://motor-voz:8000",
                      [cap("falar", vram_mb=3000), cap("clonar-voz", vram_mb=3000),
                       cap("listar-vozes", pesada=False)], vram_livre_mb=10000)


@pytest.fixture
def cliente(montar, root):
    (root / "trabalho" / "hermes").mkdir()
    (root / "trabalho" / "hermes" / "amostra.wav").write_bytes(b"wav")
    (root / "entrada" / "segredo.txt").write_text("não pode ler")
    c, _ = montar(voz(), video(), token_voz=TOKEN_VOZ)
    return c


def test_sem_token_voz_configurado_ele_nao_entra(montar):
    c, _ = montar(voz())
    assert c.get("/estado", headers=VOZ).status_code == 401


def test_token_voz_ve_estado_sem_ids_de_jobs(cliente):
    job = cliente.post("/jobs", headers=AUTH, json={"capacidade": "renderizar-hyperframes"}).json()["id"]
    r = cliente.get("/estado", headers=VOZ)
    assert r.status_code == 200
    trava = r.json()["trava"]
    assert trava["ocupada"] is True and "job" not in trava
    assert trava["por_motor"] == {"motor-video": True}
    assert job not in r.text


def test_token_voz_nao_le_job_de_voz_criado_por_outro_token(montar, root):
    c, _ = montar(voz(), token_voz=TOKEN_VOZ, token_mcp="m" * 40)
    mcp = {"Authorization": f"Bearer {'m' * 40}"}
    do_mcp = c.post("/jobs", headers=mcp, json={"capacidade": "listar-vozes"}).json()["id"]
    do_voz = c.post("/jobs", headers=VOZ, json={"capacidade": "listar-vozes"}).json()["id"]
    (root / "trabalho" / do_mcp / "saida" / "vozes.json").write_text("{}")
    assert c.get(f"/jobs/{do_mcp}", headers=VOZ).status_code == 403
    assert c.get(f"/arquivos/trabalho/{do_mcp}/saida/vozes.json", headers=VOZ).status_code == 403
    assert c.delete(f"/jobs/{do_mcp}", headers=VOZ).status_code == 403
    assert c.get(f"/jobs/{do_voz}", headers=mcp).status_code == 403
    assert c.get(f"/jobs/{do_voz}", headers=VOZ).status_code == 200
    assert c.get(f"/jobs/{do_mcp}", headers=mcp).status_code == 200


def test_escopo_de_origem_fica_no_job_e_no_status(cliente, root):
    import json
    job = cliente.post("/jobs", headers=VOZ, json={"capacidade": "listar-vozes"}).json()
    assert job["escopo_origem"] == "voz"
    gravado = json.loads((root / "trabalho" / job["id"] / "job.json").read_text(encoding="utf-8"))
    assert gravado["escopo_origem"] == "voz"
    assert cliente.post("/jobs", headers=AUTH, json={"capacidade": "cortar"}).json()["escopo_origem"] == "total"


def test_token_voz_nao_ve_capacidades(cliente):
    assert cliente.get("/capacidades", headers=VOZ).status_code == 403


def test_token_voz_cria_job_de_voz(cliente):
    assert cliente.post("/jobs", headers=VOZ, json={"capacidade": "listar-vozes"}).status_code == 202
    assert cliente.post("/jobs", headers=VOZ, json={"capacidade": "falar", "parametros": {"voz": "x"}}).status_code == 202


def test_token_voz_recusa_outras_capacidades(cliente):
    r = cliente.post("/jobs", headers=VOZ, json={"capacidade": "cortar"})
    assert r.status_code == 403
    assert r.json()["codigo"] == "PROIBIDO"


def test_token_voz_so_usa_entradas_de_trabalho_hermes(cliente):
    ok = {"capacidade": "clonar-voz", "entradas": ["trabalho/hermes/amostra.wav"],
          "parametros": {"nome": "x", "consentimento": True}}
    assert cliente.post("/jobs", headers=VOZ, json=ok).status_code == 202
    fora = {"capacidade": "falar", "entradas": ["entrada/segredo.txt"], "parametros": {"voz": "x"}}
    assert cliente.post("/jobs", headers=VOZ, json=fora).status_code == 403


def test_token_voz_le_status_e_saida_so_de_jobs_de_voz(cliente, root):
    job_voz = cliente.post("/jobs", headers=VOZ, json={"capacidade": "listar-vozes"}).json()["id"]
    job_corte = cliente.post("/jobs", headers=AUTH, json={"capacidade": "cortar"}).json()["id"]
    (root / "trabalho" / job_voz / "saida" / "vozes.json").write_text("{}")
    (root / "trabalho" / job_corte / "saida" / "corte.mp4").write_bytes(b"mp4")

    assert cliente.get(f"/jobs/{job_voz}", headers=VOZ).status_code == 200
    assert cliente.get(f"/jobs/{job_corte}", headers=VOZ).status_code == 403
    assert cliente.get(f"/arquivos/trabalho/{job_voz}/saida/vozes.json", headers=VOZ).status_code == 200
    assert cliente.get(f"/arquivos/trabalho/{job_corte}/saida/corte.mp4", headers=VOZ).status_code == 403
    assert cliente.get(f"/arquivos/trabalho/{job_voz}/job.json", headers=VOZ).status_code == 403
    assert cliente.get("/arquivos/entrada/segredo.txt", headers=VOZ).status_code == 403


def test_token_voz_so_envia_para_trabalho_hermes(cliente):
    assert cliente.put("/arquivos/trabalho/hermes/nova.wav", headers=VOZ, content=b"wav").status_code == 200
    assert cliente.put("/arquivos/trabalho/outro/nova.wav", headers=VOZ, content=b"wav").status_code == 403


def test_token_principal_continua_com_acesso_total(cliente):
    assert cliente.get("/capacidades", headers=AUTH).status_code == 200
    assert cliente.get("/arquivos/entrada/segredo.txt", headers=AUTH).status_code == 200


def test_token_voz_curto_recusado():
    from pydantic import ValidationError

    from studio_api.config import Settings
    with pytest.raises(ValidationError):
        Settings(root=".", token="t" * 40, token_voz="curto")


def test_token_voz_vazio_desliga():
    from studio_api.config import Settings
    assert Settings(root=".", token="t" * 40, token_voz="").token_voz is None


# ---- endereço público (túnel Cloudflare): só o token de voz ----------------------------------------------------

CF = {"Cf-Ray": "8f00000000000000-GRU", "Cf-Connecting-Ip": "203.0.113.7"}


def test_token_completo_recusado_pelo_tunel(cliente):
    r = cliente.get("/estado", headers={**AUTH, **CF})
    assert r.status_code == 403
    assert r.json()["codigo"] == "PROIBIDO"


def test_so_um_cabecalho_da_cloudflare_ja_basta(cliente):
    assert cliente.get("/estado", headers={**AUTH, "Cf-Connecting-Ip": "203.0.113.7"}).status_code == 403
    assert cliente.get("/estado", headers={**AUTH, "Cf-Ray": "x"}).status_code == 403


def test_token_mcp_recusado_pelo_tunel(montar):
    c, _ = montar(voz(), token_mcp="m" * 40)
    mcp = {"Authorization": f"Bearer {'m' * 40}"}
    assert c.get("/estado", headers=mcp).status_code == 200
    r = c.get("/estado", headers={**mcp, **CF})
    assert r.status_code == 403 and r.json()["codigo"] == "PROIBIDO"
    assert c.get("/estado", headers={**mcp, "Cf-Ray": "x"}).status_code == 403


def test_token_voz_funciona_pelo_tunel(cliente):
    assert cliente.get("/estado", headers={**VOZ, **CF}).status_code == 200


def test_token_completo_funciona_por_dentro(cliente):
    assert cliente.get("/estado", headers=AUTH).status_code == 200


def test_token_voz_so_cancela_job_de_voz(montar, root):
    c, _ = montar(voz(), video(), token_voz=TOKEN_VOZ, fila=True, fila_rodada_min_s=0, agora=QUINTA_12H)
    job_voz = c.post("/jobs", headers=VOZ, json={"capacidade": "falar", "parametros": {"voz": "x"}}).json()
    job_render = c.post("/jobs", headers=AUTH, json={"capacidade": "renderizar-hyperframes"}).json()
    assert c.delete(f"/jobs/{job_render['id']}", headers=VOZ).status_code == 403
    assert c.delete(f"/jobs/{job_voz['id']}", headers=VOZ).json()["erro"]["codigo"] == "CANCELADO"


def test_pronuncia_so_pelo_token_mcp(montar):
    from falsos import MotorFalso, cap, transcricao
    voz = MotorFalso("motor-voz", "http://motor-voz:8000", [cap("falar", vram_mb=0), cap("pronuncia", pesada=False)])
    cliente, _ = montar(voz, transcricao(), token_voz="v" * 40, token_mcp="m" * 40)
    corpo = {"capacidade": "pronuncia", "parametros": {"acao": "listar", "cliente": "acme"}, "cliente": "hermes-david"}
    r = cliente.post("/jobs", headers={"Authorization": f"Bearer {'m' * 40}"}, json=corpo)
    assert r.status_code == 202, r.text
    r = cliente.post("/jobs", headers={"Authorization": f"Bearer {'v' * 40}"}, json=corpo)
    assert r.status_code == 403 and r.json()["codigo"] == "PROIBIDO"


def test_gerenciar_voz_so_pelo_painel(montar):
    from falsos import AUTH, MotorFalso, cap
    voz = MotorFalso("motor-voz", "http://motor-voz:8000",
                     [cap("falar", vram_mb=0), cap("gerenciar-voz", pesada=False)])
    cliente, _ = montar(voz, token_voz="v" * 40, token_mcp="m" * 40)
    corpo = {"capacidade": "gerenciar-voz", "parametros": {"acao": "listar_versoes", "voz": "Doce"}}
    for cabecalho in (AUTH, {"Authorization": f"Bearer {'v' * 40}"}, {"Authorization": f"Bearer {'m' * 40}"}):
        r = cliente.post("/jobs", headers=cabecalho, json=corpo)
        assert r.status_code == 403 and r.json()["codigo"] == "PROIBIDO", cabecalho
        assert "/painel/vozes/lab" in r.json()["mensagem"]
    assert voz.jobs_recebidos == []
