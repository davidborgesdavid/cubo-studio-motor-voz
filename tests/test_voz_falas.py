"""POST /voz/falas (N jobs falar), amostra-voz só do painel, amostra global legível pelo token do MCP."""
import json

from falsos import AUTH, MotorFalso, cap

MCP = {"Authorization": "Bearer " + "m" * 40}


def _motor():
    return MotorFalso("motor-voz", "http://motor-voz:8000", [cap("falar", vram_mb=0), cap("amostra-voz", vram_mb=0)])


def _jobs(root):
    return [json.loads((p / "job.json").read_text(encoding="utf-8"))
            for p in sorted((root / "trabalho").glob("j_*")) if (p / "job.json").is_file()]


def test_cria_um_job_falar_por_voz(montar, root):
    api, _ = montar(_motor(), fila=True)
    r = api.post("/voz/falas", headers=AUTH, json={"texto": "Oi [pausa] tudo", "vozes": ["A", "B"],
                                                     "cliente": "orna", "pronuncia_cliente": "orna"})
    assert r.status_code == 202, r.text
    corpo = r.json()
    assert [f["voz"] for f in corpo["falas"]] == ["A", "B"] and all(f["job_id"] for f in corpo["falas"])
    assert all(f["expira_em"] for f in corpo["falas"])
    assert corpo["cota"]["cliente"] == "orna" and corpo["cota"]["usado"] == 2
    jobs = _jobs(root)
    assert sorted((j["capacidade"], j["parametros"]["voz"], j["cliente"]) for j in jobs) == [
        ("falar", "A", "orna"), ("falar", "B", "orna")]
    assert jobs[0]["parametros"]["texto"] == "Oi [pausa] tudo"     # as tags vão cruas: quem trata é o motor


def _marca(root, nome="orna"):
    (root / "clientes" / nome).mkdir(parents=True)
    (root / "clientes" / nome / "cliente.json").write_text("{}")


def test_mcp_pede_e_a_cota_e_da_marca(montar, root):
    _marca(root)
    api, _ = montar(_motor(), fila=True, token_mcp="m" * 40)
    r = api.post("/voz/falas", headers=MCP, json={"texto": "Oi", "vozes": ["A", "B"], "cliente": "hermes-david",
                                                    "pronuncia_cliente": "orna"})
    assert r.status_code == 202, r.text
    assert r.json()["cota"]["cliente"] == "orna"
    assert {j["cliente"] for j in _jobs(root)} == {"hermes-david"}


def test_limites_viram_400(montar):
    api, _ = montar(_motor(), fila=True)
    for corpo in [{"texto": "x" * 2501, "vozes": ["A"], "cliente": "o"},
                  {"texto": "Oi", "vozes": list("ABCDE"), "cliente": "o"},
                  {"texto": "Oi", "vozes": ["A"], "cliente": "o", "velocidade": 2.0}]:
        r = api.post("/voz/falas", headers=AUTH, json=corpo)
        assert r.status_code == 400 and r.json()["codigo"] == "ENTRADA_INVALIDA"


def test_cota_esgotada_vira_429_sem_job(montar, root, monkeypatch):
    from studio_api import cota as modulo

    pedidos = []

    def esgotada(self, cliente, quantos=1):
        pedidos.append((cliente, quantos))
        raise modulo.CotaEsgotada(cliente, 9, 10)

    monkeypatch.setattr(modulo.Cota, "verificar", esgotada)
    api, _ = montar(_motor(), fila=True)
    r = api.post("/voz/falas", headers=AUTH, json={"texto": "Oi", "vozes": ["A", "B"], "cliente": "hermes",
                                                     "pronuncia_cliente": "orna"})
    assert r.status_code == 429 and r.json()["codigo"] == "COTA_ESGOTADA" and _jobs(root) == []
    assert r.json()["detalhes"] == {"usado": 9, "limite": 10} and pedidos == [("orna", 2)]


def test_amostra_voz_so_pelo_painel(montar):
    api, _ = montar(_motor(), fila=True)
    r = api.post("/jobs", headers=AUTH, json={"capacidade": "amostra-voz", "parametros": {"voz_id": "a/b"}})
    assert r.status_code == 403 and "/painel/vozes" in r.json()["mensagem"]


def test_mcp_le_a_amostra_global_e_nada_mais_em_vozes_omni(montar, root):
    api, _ = montar(_motor(), token_mcp="m" * 40)
    amostra = root / "vozes-omni" / "amostras" / "compartilhadas" / "doce" / "v1.wav"
    amostra.parent.mkdir(parents=True)
    amostra.write_bytes(b"RIFF")
    (root / "vozes-omni" / "compartilhadas" / "doce").mkdir(parents=True)
    (root / "vozes-omni" / "compartilhadas" / "doce" / "referencia.wav").write_bytes(b"RIFF")
    amostra.with_suffix(".mp3").write_bytes(b"ID3")
    ok = api.get("/arquivos/vozes-omni/amostras/compartilhadas/doce/v1.wav", headers=MCP)
    assert ok.status_code == 200 and ok.content == b"RIFF"
    for proibido in ["vozes-omni/compartilhadas/doce/referencia.wav",
                     "vozes-omni/amostras/compartilhadas/doce/v1.mp3"]:
        assert api.get(f"/arquivos/{proibido}", headers=MCP).status_code == 403, proibido


def test_token_de_voz_so_com_marca_que_existe_em_clientes(montar, root):
    _marca(root)
    api, _ = montar(_motor(), fila=True, token_mcp="m" * 40, token_voz="v" * 40)
    for cabecalho in (MCP, {"Authorization": "Bearer " + "v" * 40}):
        r = api.post("/voz/falas", headers=cabecalho, json={"texto": "Oi", "vozes": ["A"], "cliente": "hermes-david",
                                                            "pronuncia_cliente": "inventada"})
        assert r.status_code == 400 and r.json()["codigo"] == "ENTRADA_INVALIDA" and "inventada" in r.json()["mensagem"]
    assert _jobs(root) == []
    # token completo segue como antes (o painel e a produção criam a marca depois)
    r = api.post("/voz/falas", headers=AUTH, json={"texto": "Oi", "vozes": ["A"], "cliente": "orna",
                                                     "pronuncia_cliente": "inventada"})
    assert r.status_code == 202, r.text
