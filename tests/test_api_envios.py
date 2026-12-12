"""Rotas /envios: o MCP cria, manda as partes, conclui; a central junta e cria videos-receber (origem central)."""
import hashlib
import json

import pytest

from falsos import AUTH, MotorFalso, cap, definir_status
from studio_api import envios as E
from studio_api.erros import ApiErro

TOKEN_MCP = "m" * 40
MCP = {"Authorization": f"Bearer {TOKEN_MCP}"}
MOV = b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 16


def sha(b):
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
def api(montar, root, monkeypatch):
    monkeypatch.setattr(E, "PARTE_BYTES", 10)
    monkeypatch.setattr(E, "disco", lambda pasta: (1000, 500))  # (total, usado)
    (root / "clientes" / "acme").mkdir(parents=True)
    (root / "clientes" / "acme" / "cliente.json").write_text("{}")
    motor = MotorFalso("motor-videos", "http://motor-videos:8000",
                       [cap("videos-receber", pesada=False), cap("videos-build", pesada=False)])
    c, relogio = montar(motor, token_mcp=TOKEN_MCP, token_voz="v" * 40)
    return c, motor


def criar(c, **extra):
    corpo = {"quem": "hermes-david", "cliente": "acme", "nome": "Reel.mov", "tipo": "bruto",
             "tamanho": len(MOV), "sha256": sha(MOV), **extra}
    return c.post("/envios", headers=MCP, json=corpo)


def enviar(c, env):
    for n in reversed(range(env["partes"])):
        r = c.put(f"/envios/{env['id']}/partes/{n}", headers=MCP, content=MOV[n * 10:(n + 1) * 10])
        assert r.status_code == 200, r.text


def ver(c, env, quem="hermes-david"):
    return c.get(f"/envios/{env['id']}", headers=MCP, params={"quem": quem})


def test_envio_completo_cria_o_job_receber_com_origem_central(api, root):
    c, motor = api
    r = criar(c)
    assert r.status_code == 201, r.text
    env = r.json()
    assert "quem" not in env and env["estado"] == "aberto" and env["recebidas"] == 0
    enviar(c, env)
    r = c.post(f"/envios/{env['id']}/concluir", headers=MCP)
    assert r.status_code == 202
    v = ver(c, env).json()
    assert v["estado"] == "recebendo"
    job = json.loads((root / "trabalho" / v["job_id"] / "job.json").read_text(encoding="utf-8"))
    assert job["capacidade"] == "videos-receber" and job["origem"] == "central" and job["cliente"] == "hermes-david"
    assert job["entradas"] == [f"trabalho/envios/{env['id']}/arquivo"]
    assert job["parametros"] == {"cliente": "acme", "tipo": "bruto", "nome": "reel", "ext": "mov", "sha256": sha(MOV)}
    assert motor.jobs_recebidos == [v["job_id"]]
    saida = root / "trabalho" / v["job_id"] / "saida"
    (saida / "resultado.json").write_text(json.dumps({"nome_final": "acme-reel.mov", "destino": "brutos/acme-reel.mov",
                                                      "reaproveitado": False}))
    definir_status(root, v["job_id"], "concluido")
    v = ver(c, env).json()
    assert (v["estado"], v["nome_final"]) == ("concluido", "acme-reel.mov")
    assert not (root / "trabalho" / "envios" / env["id"] / "arquivo").exists()


def test_concluir_repetido_e_idempotente(api):
    c, motor = api
    env = criar(c).json()
    enviar(c, env)
    c.post(f"/envios/{env['id']}/concluir", headers=MCP)
    assert c.post(f"/envios/{env['id']}/concluir", headers=MCP).json()["estado"] == "recebendo"
    assert len(motor.jobs_recebidos) == 1


def test_motor_ocupado_deixa_juntado_e_a_consulta_tenta_de_novo(api):
    c, motor = api
    motor.aceita_jobs = False
    env = criar(c).json()
    enviar(c, env)
    c.post(f"/envios/{env['id']}/concluir", headers=MCP)
    motor.aceita_jobs = True
    v = ver(c, env).json()
    assert v["estado"] == "recebendo" and v["aviso"] is None


def test_sha_errado_vira_erro_do_envio(api):
    c, _ = api
    env = criar(c, sha256="0" * 64).json()
    enviar(c, env)
    c.post(f"/envios/{env['id']}/concluir", headers=MCP)
    v = ver(c, env).json()
    assert v["estado"] == "erro" and v["erro"]["codigo"] == "SHA256_DIFERENTE"


def test_recusas_de_acesso(api, root):
    c, _ = api
    env = criar(c).json()
    assert ver(c, env, quem="hermes-joao").status_code == 404
    assert criar(c, cliente="ninguem").status_code == 404
    assert c.post("/envios", headers={"Authorization": f"Bearer {'v' * 40}"}, json={}).status_code in (400, 403)
    assert c.put(f"/envios/{env['id']}/partes/0", headers={"Authorization": f"Bearer {'v' * 40}"},
                 content=b"x").status_code == 403
    for cabecalho in (MCP, AUTH):
        r = c.post("/jobs", headers=cabecalho, json={"capacidade": "videos-receber", "parametros": {}})
        assert r.status_code == 403 and r.json()["codigo"] == "PROIBIDO"
    assert "videos-receber" not in c.get("/capacidades", headers=MCP).json()["capacidades"]
    assert c.put("/arquivos/trabalho/envios/x/arquivo", headers=AUTH, content=b"x").status_code == 403


@pytest.fixture
def api_trazer(montar, root, monkeypatch):
    monkeypatch.setattr(E, "disco", lambda pasta: (1000, 500))  # (total, usado)
    (root / "clientes" / "acme").mkdir(parents=True)
    (root / "clientes" / "acme" / "cliente.json").write_text("{}")
    pedidos = []

    def baixador(url, destino, limite):
        pedidos.append((url, limite))
        if "interno" in url:
            raise ApiErro(400, "URL_PROIBIDA", "interno")
        destino.write_bytes(MOV)
        return len(MOV), sha(MOV)
    motor = MotorFalso("motor-videos", "http://motor-videos:8000", [cap("videos-receber", pesada=False)])
    c, _ = montar(motor, token_mcp=TOKEN_MCP, baixador=baixador)
    return c, pedidos


def trazer(c, url):
    return c.post("/envios/trazer", headers=MCP, json={"quem": "hermes-david", "cliente": "acme", "nome": "Reel.mov",
                                                       "tipo": "bruto", "url": url})


def test_trazer_baixa_confere_e_cria_o_receber(api_trazer, root):
    c, pedidos = api_trazer
    r = trazer(c, "https://drive.google.com/uc?id=1")
    assert r.status_code == 202, r.text
    v = c.get(f"/envios/{r.json()['id']}", headers=MCP, params={"quem": "hermes-david"}).json()
    assert v["estado"] == "recebendo" and v["tamanho"] == len(MOV)
    assert pedidos == [("https://drive.google.com/uc?id=1", E.LIMITE["bruto"])]


def test_trazer_url_proibida_vira_erro(api_trazer):
    c, _ = api_trazer
    r = trazer(c, "https://interno/x")
    v = c.get(f"/envios/{r.json()['id']}", headers=MCP, params={"quem": "hermes-david"}).json()
    assert v["estado"] == "erro" and v["erro"]["codigo"] == "URL_PROIBIDA"


def test_trazer_confere_o_disco_antes_de_baixar(montar, root, monkeypatch):
    monkeypatch.setattr(E, "disco", lambda pasta: (1000, 500))
    (root / "clientes" / "acme").mkdir(parents=True)
    (root / "clientes" / "acme" / "cliente.json").write_text("{}")
    tarefas, baixados = [], []
    motor = MotorFalso("motor-videos", "http://motor-videos:8000", [cap("videos-receber", pesada=False)])
    c, _ = montar(motor, token_mcp=TOKEN_MCP, em_fundo=tarefas.append,
                  baixador=lambda url, destino, limite: baixados.append(url))
    env = trazer(c, "https://drive.google.com/uc?id=1").json()
    monkeypatch.setattr(E, "disco", lambda pasta: (1000, 900))  # encheu entre o pedido e o download
    tarefas.pop()()
    v = c.get(f"/envios/{env['id']}", headers=MCP, params={"quem": "hermes-david"}).json()
    assert v["estado"] == "erro" and v["erro"]["codigo"] == "DISCO_CHEIO" and baixados == []


def test_baixar_confere_o_disco_no_meio(tmp_path):
    import httpx
    from studio_api import trazer as T
    vistos = []

    def conferir(total):
        vistos.append(total)
        if total >= 4:
            raise ApiErro(507, "DISCO_CHEIO", "cheio")
    resolver = lambda host, porta, **kw: [(2, 1, 6, "", ("93.184.216.34", porta))]  # noqa: E731
    gotas = (b"ab" for _ in range(5))
    cliente = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=gotas)))
    with pytest.raises(ApiErro) as e:
        T.baixar("https://exemplo.com/v", tmp_path / "a", 100, cliente, resolver=resolver, exigir_par=False,
                 conferir=conferir, conferir_a_cada=3)
    assert e.value.codigo == "DISCO_CHEIO" and not (tmp_path / "a").exists() and vistos == [4]


def test_limpeza_avanca_o_recebendo_sem_ninguem_consultar(api, root):
    c, _ = api
    env = criar(c).json()
    enviar(c, env)
    c.post(f"/envios/{env['id']}/concluir", headers=MCP)
    job_id = E.Envios(root, None).bruto(env["id"])["job_id"]
    saida = root / "trabalho" / job_id / "saida"
    (saida / "resultado.json").write_text(json.dumps({"nome_final": "acme-reel.mov", "destino": "brutos/acme-reel.mov"}))
    definir_status(root, job_id, "concluido")
    criar(c, nome="Outro.mov")  # qualquer passo de limpeza (aqui, o próximo envio) avança os recebendo
    assert E.Envios(root, None).bruto(env["id"])["estado"] == "concluido"
    assert not (root / "trabalho" / "envios" / env["id"] / "arquivo").exists()


def test_situacao_do_envio_pelo_id(api):
    c, _ = api
    env = criar(c).json()
    assert c.get(f"/envios/{env['id']}/situacao", headers=MCP).json() == {"estado": "aberto"}
    assert c.get(f"/envios/{'z' * 32}/situacao", headers=MCP).status_code == 404
