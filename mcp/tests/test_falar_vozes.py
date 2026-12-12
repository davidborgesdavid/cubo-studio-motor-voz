"""falar com vozes (até 4): N jobs pela central (cota de todas antes), um áudio por voz, falha isolada."""
import json

import pytest


def _texto(r):
    return json.loads(r["content"][0]["text"])


def test_varias_vozes_um_audio_por_voz(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("falar", {"texto": "Oi [pausa] tudo bem", "vozes": ["Helena", "Roberto"], "velocidade": 1.1,
                           "cliente": "acme"})
    corpo = _texto(r)
    assert [v["voz"] for v in corpo["vozes"]] == ["Helena", "Roberto"]
    assert all(v["status"] == "concluido" and v["url"].startswith("https://") and v["expira_em"] for v in corpo["vozes"])
    assert corpo["cota"] == {"cliente": "acme", "usado": 2, "limite": 50, "aviso": False}   # a cota é da marca
    assert corpo["cota_do_dia"].startswith("acme: 2 de 50")
    assert sum(1 for c in r["content"] if c["type"] == "audio") == 2
    pedido = central.falas_corpos[-1]
    assert pedido["vozes"] == ["Helena", "Roberto"] and pedido["texto"] == "Oi [pausa] tudo bem"
    assert pedido["cliente"] == "hermes-david" and pedido["velocidade"] == 1.1
    assert pedido["pronuncia_cliente"] == "acme" and pedido["dono_vozes"] == "cubo"


def test_marca_alheia_recusada_sem_criar_nada(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("falar", {"texto": "Oi", "vozes": ["A", "B"], "cliente": "ldelinda"})
    assert r.get("isError") and central.falas_corpos == []


def test_falha_de_uma_voz_nao_derruba_as_outras(montar, central):
    central.vozes_com_erro = {"Sumida"}
    _, s = montar()
    s.iniciar()
    corpo = _texto(s.chamar("falar", {"texto": "Oi", "vozes": ["Helena", "Sumida"]}))
    assert corpo["vozes"][0]["status"] == "concluido"
    assert corpo["vozes"][1] == {"voz": "Sumida", "erro": {"codigo": "VOZ_NAO_ENCONTRADA", "mensagem": "voz Sumida não existe"}}


@pytest.mark.parametrize("args,trecho", [
    ({"texto": "Oi"}, "voz"), ({"texto": "Oi", "voz": "A", "vozes": ["B"]}, "voz"),
    ({"texto": "Oi", "vozes": ["A", "B", "C", "D", "E"]}, "1 a 4"), ({"texto": "Oi", "vozes": ["A", "a"]}, "1 a 4"),
    ({"texto": "x" * 2501, "vozes": ["A"]}, "2500"), ({"texto": "Oi", "vozes": ["A"], "velocidade": 1.5}, "0.7"),
    ({"texto": "Oi", "vozes": ["A"], "versao": "v2"}, "versao")])
def test_recusas_sem_criar_nada(montar, central, args, trecho):
    _, s = montar()
    s.iniciar()
    r = s.chamar("falar", args)
    assert r.get("isError") and trecho in r["content"][0]["text"]
    assert central.falas_corpos == [] and not [c for c in central.corpos if c["capacidade"] == "falar"]


def test_cota_esgotada_volta_como_erro(montar, central):
    central.erro_falas = (429, {"codigo": "COTA_ESGOTADA", "mensagem": "cota do dia esgotada"})
    _, s = montar()
    s.iniciar()
    r = s.chamar("falar", {"texto": "Oi", "vozes": ["A", "B"]})
    assert r.get("isError") and "COTA_ESGOTADA" in r["content"][0]["text"]


def test_uma_voz_continua_como_antes(montar, central):
    _, s = montar()
    s.iniciar()
    corpo = _texto(s.chamar("falar", {"texto": "Oi", "voz": "David"}))
    assert corpo["job_id"] and central.falas_corpos == []


def test_descricao_lista_as_tags(montar):
    _, s = montar()
    s.iniciar()
    ferramentas = {f["name"]: f for f in s.corpo(s.pedir("tools/list"))["result"]["tools"]}
    descricao = ferramentas["falar"]["description"]
    for tag in ("[pausa]", "[pausa longa]", "{termo|pronúncia}", "[risada]", "[ôh!]", "[ãh?]", "[hmm]", "meio da frase"):
        assert tag in descricao, tag
    assert "vozes" in ferramentas["falar"]["inputSchema"]["properties"]


def test_voz_que_falha_no_motor_vira_erro_na_linha(montar, central):
    central.erro_job = {"codigo": "VOZ_NAO_ENCONTRADA", "mensagem": "sumiu"}
    _, s = montar()
    s.iniciar()
    r = s.chamar("falar", {"texto": "Oi", "vozes": ["A", "B"]})
    corpo = _texto(r)
    assert not r.get("isError") and [v["erro"]["codigo"] for v in corpo["vozes"]] == ["VOZ_NAO_ENCONTRADA"] * 2


def test_job_concluido_sem_audio_vira_erro_so_na_linha(montar, central):
    central.vozes_sem_audio = {"Muda"}
    _, s = montar()
    s.iniciar()
    r = s.chamar("falar", {"texto": "Oi", "vozes": ["Helena", "Muda", "Roberto"]})
    corpo = _texto(r)
    assert not r.get("isError")
    assert [v.get("status") for v in corpo["vozes"]] == ["concluido", None, "concluido"]
    assert "sem áudio" in corpo["vozes"][1]["erro"]["mensagem"] and corpo["vozes"][1]["job_id"]
    assert sum(1 for c in r["content"] if c["type"] == "audio") == 2


def test_limite_por_hora_so_conta_o_que_a_central_aceitou(montar, central):
    central.erro_falas = (429, {"codigo": "COTA_ESGOTADA", "mensagem": "cota do dia esgotada"})
    _, s = montar()   # jobs_por_hora=5
    s.iniciar()
    for _ in range(4):   # 8 vozes recusadas pela central: nenhuma conta no limite
        r = s.chamar("falar", {"texto": "Oi", "vozes": ["A", "B"]})
        assert "COTA_ESGOTADA" in r["content"][0]["text"]
    central.erro_falas = None
    central.vozes_com_erro = {"Sumida"}
    assert not s.chamar("falar", {"texto": "Oi", "vozes": ["A", "Sumida"]}).get("isError")   # conta 1 (só A)
    assert not s.chamar("falar", {"texto": "Oi", "vozes": ["B", "C", "D", "E"]}).get("isError")  # 1 + 4 = 5
    r = s.chamar("falar", {"texto": "Oi", "vozes": ["F"]})
    assert r.get("isError") and "LIMITE" in r["content"][0]["text"]


def test_limite_conferido_antes_de_chamar_a_central(montar, central):
    _, s = montar()   # jobs_por_hora=5
    s.iniciar()
    assert not s.chamar("falar", {"texto": "Oi", "vozes": ["A", "B", "C"]}).get("isError")
    r = s.chamar("falar", {"texto": "Oi", "vozes": ["D", "E", "F"]})          # 3 + 3 > 5
    assert r.get("isError") and "LIMITE" in r["content"][0]["text"] and len(central.falas_corpos) == 1


def test_uma_voz_pelo_mcp_tambem_vai_ate_2500_caracteres(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("falar", {"texto": "x" * 2501, "voz": "David"})
    assert r.get("isError") and "2500" in r["content"][0]["text"]
    assert not [c for c in central.corpos if c["capacidade"] == "falar"]
    assert not s.chamar("falar", {"texto": "x" * 2500, "voz": "David"}).get("isError")
