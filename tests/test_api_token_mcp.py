# tests/test_api_token_mcp.py — token do MCP: voz + motor de vídeos (videos-*), mesmas regras de arquivo
import pytest

from falsos import AUTH, MotorFalso, cap, video

TOKEN_MCP = "m" * 40
MCP = {"Authorization": f"Bearer {TOKEN_MCP}"}


def videos() -> MotorFalso:
    return MotorFalso("motor-videos", "http://motor-videos:8000",
                      [cap("videos-render", pesada=True), cap("videos-manifesto", pesada=False)])


@pytest.fixture
def cliente(montar, root):
    (root / "entrada" / "segredo.txt").write_text("não pode ler")
    c, _ = montar(videos(), video(), token_mcp=TOKEN_MCP)
    return c


def test_mcp_cria_job_de_videos_e_recusa_outros_motores(cliente):
    assert cliente.post("/jobs", headers=MCP, json={"capacidade": "videos-manifesto"}).status_code == 202
    r = cliente.post("/jobs", headers=MCP, json={"capacidade": "cortar"})
    assert r.status_code == 403 and r.json()["codigo"] == "PROIBIDO"


def test_mcp_lista_so_as_capacidades_dele(cliente):
    r = cliente.get("/capacidades", headers=MCP)
    assert r.status_code == 200
    assert set(r.json()["capacidades"]) == {"videos-render", "videos-manifesto"}


def test_mcp_le_saida_de_videos_mas_nao_de_outros(cliente, root):
    job = cliente.post("/jobs", headers=MCP, json={"capacidade": "videos-manifesto"}).json()["id"]
    outro = cliente.post("/jobs", headers=AUTH, json={"capacidade": "cortar"}).json()["id"]
    (root / "trabalho" / job / "saida" / "resultado.json").write_text("{}")
    (root / "trabalho" / outro / "saida" / "corte.mp4").write_bytes(b"mp4")
    assert cliente.get(f"/jobs/{job}", headers=MCP).status_code == 200
    assert cliente.get(f"/jobs/{outro}", headers=MCP).status_code == 403
    assert cliente.get(f"/arquivos/trabalho/{job}/saida/resultado.json", headers=MCP).status_code == 200
    assert cliente.get(f"/arquivos/trabalho/{outro}/saida/corte.mp4", headers=MCP).status_code == 403
    assert cliente.get("/arquivos/entrada/segredo.txt", headers=MCP).status_code == 403


def test_mcp_so_envia_para_trabalho_hermes(cliente):
    assert cliente.put("/arquivos/trabalho/hermes/bruto.mp4", headers=MCP, content=b"x").status_code == 200
    assert cliente.put("/arquivos/trabalho/outro/bruto.mp4", headers=MCP, content=b"x").status_code == 403


# --- videos-apagar: só o painel (senha do David) cria; nenhum token, nem o completo -------------------------------

@pytest.fixture
def com_apagar(montar, root):
    m = MotorFalso("motor-videos", "http://motor-videos:8000",
                   [cap("videos-apagar", pesada=False), cap("videos-manifesto", pesada=False)])
    c, _ = montar(m, token_mcp=TOKEN_MCP)
    return c, m


@pytest.mark.parametrize("cabecalho", [MCP, AUTH])
def test_ninguem_cria_videos_apagar_pelo_post_jobs(com_apagar, root, cabecalho):
    c, m = com_apagar
    r = c.post("/jobs", headers=cabecalho, json={"capacidade": "videos-apagar",
                                                  "parametros": {"cliente": "a", "projeto": "p", "modo": "tudo"}})
    assert r.status_code == 403 and r.json()["codigo"] == "PROIBIDO"
    assert m.jobs_recebidos == [] and list((root / "trabalho").glob("j_*")) == []


def test_mcp_nem_enxerga_videos_apagar(com_apagar):
    from studio_api.app import capacidade_permitida
    c, _ = com_apagar
    assert "videos-apagar" not in c.get("/capacidades", headers=MCP).json()["capacidades"]
    assert capacidade_permitida("mcp", "videos-manifesto") and not capacidade_permitida("mcp", "videos-apagar")


def test_mcp_pode_criar_cliente_e_voz_nao():
    """criar_cliente (10/12): videos-cliente-novo é do token mcp (o MCP confere clientes ["*"]); o de voz não."""
    from studio_api.app import capacidade_permitida
    assert capacidade_permitida("mcp", "videos-cliente-novo")
    assert not capacidade_permitida("voz", "videos-cliente-novo")


def test_post_jobs_nunca_marca_origem_painel(com_apagar, root):
    import json
    c, _ = com_apagar
    r = c.post("/jobs", headers=AUTH, json={"capacidade": "videos-manifesto", "origem": "painel",
                                             "parametros": {"cliente": "a"}})
    assert r.status_code == 202
    job = json.loads((root / "trabalho" / r.json()["id"] / "job.json").read_text(encoding="utf-8"))
    assert job.get("origem") is None


# --- forcar do videos-entregar: decisão humana, só o painel manda (o motor recusa de outra origem com PROIBIDO) ------

@pytest.mark.parametrize("cabecalho", [MCP, AUTH])
@pytest.mark.parametrize("forcar", [True, "sim", 1])
def test_post_jobs_recusa_forcar_no_entregar(montar, root, cabecalho, forcar):
    m = MotorFalso("motor-videos", "http://motor-videos:8000", [cap("videos-entregar", pesada=True)])
    c, _ = montar(m, token_mcp=TOKEN_MCP)
    r = c.post("/jobs", headers=cabecalho, json={"capacidade": "videos-entregar",
                                                  "parametros": {"cliente": "a", "projeto": "p", "forcar": forcar}})
    assert r.status_code == 403 and r.json()["codigo"] == "PROIBIDO" and "painel" in r.json()["mensagem"]
    assert m.jobs_recebidos == [] and list((root / "trabalho").glob("j_*")) == []


@pytest.mark.parametrize("forcar", [{}, {"forcar": False}, {"forcar": None}])
def test_post_jobs_entregar_sem_forcar_passa(montar, root, forcar):
    m = MotorFalso("motor-videos", "http://motor-videos:8000", [cap("videos-entregar", pesada=True)])
    c, _ = montar(m, token_mcp=TOKEN_MCP)
    r = c.post("/jobs", headers=MCP, json={"capacidade": "videos-entregar",
                                            "parametros": {"cliente": "a", "projeto": "p", **forcar}})
    assert r.status_code == 202, r.text


# --- migração na subida: jobs de antes do escopo_origem --------------------------------------------------------------

def _job_antigo(root, job_id, capacidade, cliente=None, origem=None, status="concluido"):
    import json
    pasta = root / "trabalho" / job_id
    (pasta / "saida").mkdir(parents=True)
    job = {"id": job_id, "capacidade": capacidade, "motor": "motor-videos", "parametros": {}, "cliente": cliente,
           "criado_em": "2026-11-12T09:00:00-03:00"}
    if origem:
        job["origem"] = origem
    (pasta / "job.json").write_text(json.dumps(job), encoding="utf-8")
    (pasta / "status.json").write_text(json.dumps({
        "id": job_id, "capacidade": capacidade, "motor": "motor-videos", "status": status, "cliente": cliente,
        "criado_em": "2026-11-12T09:00:00-03:00", "atualizado_em": "2026-11-12T09:00:00-03:00"}), encoding="utf-8")
    (pasta / "saida" / "r.json").write_text("{}")


def test_subida_migra_escopo_origem_dos_jobs_antigos(montar, root):
    import json
    _job_antigo(root, "j_20261112_120000_0001", "videos-manifesto", cliente="ana")
    _job_antigo(root, "j_20261112_120000_0002", "videos-apagar", cliente="painel", origem="painel")
    _job_antigo(root, "j_20261112_120000_0003", "falar", cliente="ana")  # voz: não dá para saber o token
    _job_antigo(root, "j_20261112_120000_0004", "videos-manifesto")  # sem cliente: só o total
    _job_antigo(root, "j_20261112_120000_0005", "cortar", cliente="ana")  # capacidade que o mcp não usa
    c, _ = montar(videos(), video(), token_mcp=TOKEN_MCP)

    def escopo(n):
        return json.loads((root / "trabalho" / f"j_20261112_120000_000{n}" / "status.json").read_text()).get(
            "escopo_origem")

    assert [escopo(n) for n in range(1, 6)] == ["mcp", "painel", None, None, None]
    assert c.get("/jobs/j_20261112_120000_0001", headers=MCP).status_code == 200
    assert c.get("/arquivos/trabalho/j_20261112_120000_0001/saida/r.json", headers=MCP).status_code == 200
    assert c.get("/jobs/j_20261112_120000_0003", headers=MCP).status_code == 403
    antes = (root / "trabalho" / "j_20261112_120000_0001" / "status.json").read_text()
    montar(videos(), video(), token_mcp=TOKEN_MCP)  # idempotente: a segunda subida não muda nada
    assert (root / "trabalho" / "j_20261112_120000_0001" / "status.json").read_text() == antes
    assert [escopo(n) for n in range(1, 6)] == ["mcp", "painel", None, None, None]


def test_migracao_nao_regrava_o_status_de_job_que_o_motor_esta_rodando(montar, root):
    # o motor regrava status.json enquanto roda: a central gravar nele na subida podia apagar o progresso do motor.
    # Job aberto (aceito/rodando): o escopo vai só para o job.json, que o motor não regrava
    import json
    for n, st in ((1, "rodando"), (2, "aceito"), (3, "na_fila"), (4, "erro")):
        _job_antigo(root, f"j_20261112_120000_000{n}", "videos-manifesto", cliente="ana", status=st)
    pasta = root / "trabalho"
    antes = {n: (pasta / f"j_20261112_120000_000{n}" / "status.json").read_text() for n in (1, 2)}
    motor = videos()
    motor.jobs_ativos |= {"j_20261112_120000_0001", "j_20261112_120000_0002"}  # o motor segue com eles
    c, _ = montar(motor, video(), token_mcp=TOKEN_MCP)
    for n in (1, 2):
        assert (pasta / f"j_20261112_120000_000{n}" / "status.json").read_text() == antes[n]
    for n in (1, 2, 3, 4):
        job = json.loads((pasta / f"j_20261112_120000_000{n}" / "job.json").read_text())
        assert job["escopo_origem"] == "mcp", n
    for n in (3, 4):  # na fila (só a central grava) e finais: também no status.json
        st = json.loads((pasta / f"j_20261112_120000_000{n}" / "status.json").read_text())
        assert st["escopo_origem"] == "mcp", n
    # o escopo do job.json vale nas consultas e na listagem do token do MCP
    assert c.get("/jobs/j_20261112_120000_0001", headers=MCP).status_code == 200
    (pasta / "j_20261112_120000_0001" / "saida" / "r.json").write_text("{}")
    assert c.get("/arquivos/trabalho/j_20261112_120000_0001/saida/r.json", headers=MCP).status_code == 200
    ids = {j["id"] for j in c.get("/jobs", headers=MCP, params={"horas": 168}).json()["jobs"]}
    assert {"j_20261112_120000_0001", "j_20261112_120000_0002"} <= ids
    # e a segunda subida continua sem tocar no status.json do job aberto
    montar(motor, video(), token_mcp=TOKEN_MCP)
    assert (pasta / "j_20261112_120000_0001" / "status.json").read_text() == antes[1]


# --- mídia das versões (links do projetos/revisao_listar): só o mcp, só entregas e prévias ---------------------------

@pytest.fixture
def com_midia(cliente, root):
    projeto = root / "clientes" / "acme" / "projetos" / "Reel final"
    (projeto / "entregas").mkdir(parents=True)
    (projeto / ".tmp").mkdir()
    (projeto / "entregas" / "v1.mp4").write_bytes(b"0123456789")
    (projeto / "entregas" / "v1.jpg").write_bytes(b"jpg")
    (projeto / "entregas" / "notas.txt").write_text("x")
    (projeto / ".tmp" / "previa-2.mp4").write_bytes(b"previa")
    (projeto / ".tmp" / "folha-2.jpg").write_bytes(b"folha")
    (projeto / ".tmp" / "rascunho.mp4").write_bytes(b"r")
    (projeto / "projeto.json").write_text("{}")
    (root / "clientes" / "acme" / "cliente.json").write_text("{}")
    return cliente


@pytest.mark.parametrize("rel", ["entregas/v1.mp4", "entregas/v1.jpg", ".tmp/previa-2.mp4", ".tmp/folha-2.jpg"])
def test_mcp_le_a_midia_das_versoes(com_midia, rel):
    r = com_midia.get(f"/arquivos/clientes/acme/projetos/Reel final/{rel}", headers=MCP)
    assert r.status_code == 200


@pytest.mark.parametrize("caminho", [
    "clientes/acme/projetos/Reel final/entregas/notas.txt",
    "clientes/acme/projetos/Reel final/.tmp/rascunho.mp4",
    "clientes/acme/projetos/Reel final/projeto.json",
    "clientes/acme/cliente.json",
    "clientes/acme/projetos/Reel final/entregas/sub/v1.mp4",
    "clientes/ACME/projetos/Reel final/entregas/v1.mp4",
])
def test_mcp_nao_le_outra_coisa_de_clientes(com_midia, caminho):
    assert com_midia.get(f"/arquivos/{caminho}", headers=MCP).status_code == 403


def test_token_de_voz_nao_le_midia_de_clientes(montar, root):
    projeto = root / "clientes" / "acme" / "projetos" / "p" / "entregas"
    projeto.mkdir(parents=True)
    (projeto / "v1.mp4").write_bytes(b"x")
    c, _ = montar(videos(), token_voz="z" * 40)
    r = c.get("/arquivos/clientes/acme/projetos/p/entregas/v1.mp4", headers={"Authorization": f"Bearer {'z' * 40}"})
    assert r.status_code == 403


def test_midia_das_versoes_aceita_range(com_midia):
    r = com_midia.get("/arquivos/clientes/acme/projetos/Reel final/entregas/v1.mp4",
                      headers={**MCP, "Range": "bytes=2-4"})
    assert r.status_code == 206 and r.content == b"234"


def test_mcp_baixa_midia_acima_do_max_arquivo_mb(montar, root):
    # link de entrega: o mp4 final passa de max_arquivo_mb e precisa abrir (inteiro e com Range)
    c, _ = montar(videos(), max_arquivo_mb=1, token_mcp=TOKEN_MCP)
    entregas = root / "clientes" / "acme" / "projetos" / "reel" / "entregas"
    entregas.mkdir(parents=True)
    (entregas / "final.mp4").write_bytes(b"0123456789" * (200 * 1024))
    caminho = "/arquivos/clientes/acme/projetos/reel/entregas/final.mp4"
    r = c.get(caminho, headers=MCP)
    assert r.status_code == 200 and len(r.content) == 2_048_000
    r = c.get(caminho, headers={**MCP, "Range": "bytes=10-14"})
    assert r.status_code == 206 and r.content == b"01234"


def _midia_de_outra_marca(root):
    alheia = root / "clientes" / "outra" / "projetos" / "p" / "entregas"
    alheia.mkdir(parents=True)
    (alheia / "v1.mp4").write_bytes(b"de outra marca")
    return alheia / "v1.mp4"


def test_midia_que_resolve_para_outra_marca_e_recusada(com_midia, root, monkeypatch):
    # roda em qualquer SO: o resolver devolve o que um symlink entre marcas devolveria (o MCP só confere a marca do
    # pedido; o caminho resolvido também casava MIDIA_MCP, mas de outra marca/projeto)
    import studio_api.app as app_mod
    alvo = _midia_de_outra_marca(root)
    original = app_mod.resolver

    def resolver(raiz, relativo):
        return alvo if relativo.endswith("entregas/v9.mp4") else original(raiz, relativo)

    monkeypatch.setattr(app_mod, "resolver", resolver)
    r = com_midia.get("/arquivos/clientes/acme/projetos/Reel final/entregas/v9.mp4", headers=MCP)
    assert r.status_code == 403
    # mesma marca e mesmo projeto (ex.: prévia que aponta para outro arquivo do projeto) continua valendo
    monkeypatch.setattr(app_mod, "resolver", lambda raiz, rel: original(raiz, rel.replace("v9.mp4", "v1.mp4")))
    assert com_midia.get("/arquivos/clientes/acme/projetos/Reel final/entregas/v9.mp4", headers=MCP).status_code == 200


def test_symlink_entre_marcas_e_recusado(com_midia, root):
    import os
    alvo = _midia_de_outra_marca(root)
    try:
        os.symlink(alvo, root / "clientes" / "acme" / "projetos" / "Reel final" / "entregas" / "v9.mp4")
    except (OSError, NotImplementedError):
        pytest.skip("sem permissão para criar symlink")
    assert com_midia.get("/arquivos/clientes/acme/projetos/Reel final/entregas/v9.mp4",
                         headers=MCP).status_code == 403


def test_midia_por_symlink_para_fora_e_recusada(com_midia, root):
    import os
    fora = root / "entrada" / "segredo.txt"
    try:
        os.symlink(fora, root / "clientes" / "acme" / "projetos" / "Reel final" / "entregas" / "v9.mp4")
    except (OSError, NotImplementedError):
        pytest.skip("sem permissão para criar symlink")
    assert com_midia.get("/arquivos/clientes/acme/projetos/Reel final/entregas/v9.mp4",
                         headers=MCP).status_code == 403
