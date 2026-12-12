"""videos-produzir e videos-apagar são exclusivos no projeto (mesma conferência, mesma trava)."""
from falsos import MotorFalso, cap

TOKEN_MCP = "m" * 40
MCP = {"Authorization": f"Bearer {TOKEN_MCP}"}
P = {"cliente": "acme", "projeto": "reel"}


def motor():
    return MotorFalso("motor-videos", "http://motor-videos:8000",
                      [cap("videos-produzir", pesada=True), cap("videos-build", pesada=False)])


def pedir(c, capacidade, parametros=P):
    return c.post("/jobs", headers=MCP, json={"capacidade": capacidade, "parametros": parametros})


def test_produzir_aberto_bloqueia_outro_comando_no_projeto(montar):
    c, _ = montar(motor(), token_mcp=TOKEN_MCP)
    assert pedir(c, "videos-produzir").status_code == 202
    r = pedir(c, "videos-build")
    assert r.status_code == 409 and r.json()["codigo"] == "PROJETO_OCUPADO"
    assert pedir(c, "videos-build", {"cliente": "acme", "projeto": "outro"}).status_code == 202


def test_produzir_respeita_o_horario_da_producao(montar):
    """Decisão do David (07/12): 2 vagas no motor, mas o produzir (GPU) nunca entra no horário da produção."""
    from datetime import datetime

    from falsos import SP
    gpu = MotorFalso("motor-videos", "http://motor-videos:8000",
                     [cap("videos-produzir", pesada=True, vram_mb=6000)], vram_livre_mb=20000)
    c, relogio = montar(gpu, token_mcp=TOKEN_MCP, fila=True, fila_rodada_min_s=0,
                        agora=datetime(2026, 11, 12, 10, 30, tzinfo=SP))  # quinta, 10h30
    corpo = {"capacidade": "videos-produzir", "parametros": P, "estimativa_s": 3600}
    job = c.post("/jobs", headers=MCP, json=corpo).json()
    assert job["status"] == "na_fila" and "horário da produção" in job["etapa"]  # 10h30 + 1 h toca 11h15
    assert gpu.jobs_recebidos == []
    relogio.agora = datetime(2026, 11, 12, 13, 1, tzinfo=SP)
    assert c.get(f"/jobs/{job['id']}", headers=MCP).json()["status"] == "aceito"


def test_produzir_espera_o_projeto_livre(montar):
    c, _ = montar(motor(), token_mcp=TOKEN_MCP)
    assert pedir(c, "videos-build").status_code == 202
    r = pedir(c, "videos-produzir")
    assert r.status_code == 409 and r.json()["codigo"] == "PROJETO_OCUPADO"
