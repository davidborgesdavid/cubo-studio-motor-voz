"""Versões das vozes OmniVoice no motor: desenhar/clonar com versao_de, falar com versao, listar-vozes com
ativa/versoes/origem, a capacidade leve gerenciar-voz e o cliente HTTP do desenhista."""
import json

import httpx
import pytest

from motor.base import ErroDeJob, Job
from motor.desenhista import ClienteDesenhista
from tests.falso import escrever_wav

DESC = "masculino, adulto, grave"


def _job(tmp_path, capacidade, parametros, entradas=()):
    pasta = tmp_path / "trabalho" / "j1"
    (pasta / "saida").mkdir(parents=True, exist_ok=True)
    return Job(id="j1", capacidade=capacidade, entradas=list(entradas), parametros=parametros, pasta=pasta)


def _p(fracao, etapa=""):
    pass


def _erro(motor, job):
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(job, _p)
    return erro.value.codigo


def _json(saidas):
    return json.loads(saidas[-1].read_text(encoding="utf-8"))


@pytest.fixture
def amostra(tmp_path):
    caminho = tmp_path / "entrada" / "amostra.wav"
    caminho.parent.mkdir(parents=True, exist_ok=True)
    escrever_wav(caminho, segundos=1.0)
    return caminho


# ---- manifest ----------------------------------------------------------------------------------------------------

def test_capacidade_gerenciar_voz_e_leve(motor):
    caps = {c.nome: c for c in motor.capacidades}
    gerenciar = caps["gerenciar-voz"]
    assert not gerenciar.pesada and gerenciar.vram_mb == 0
    assert gerenciar.parametros["required"] == ["acao", "voz"]
    assert gerenciar.parametros["properties"]["acao"]["enum"] == ["listar_versoes", "ativar", "renomear",
                                                                  "apagar_versao"]
    assert motor.precisa_modelo("gerenciar-voz") is False and motor.precisa_modelo("falar") is True
    assert "versao" in caps["falar"].parametros["properties"]
    assert {"versao_de", "ativar", "nota"} <= set(caps["desenhar-voz"].parametros["properties"])
    assert {"versao_de", "ativar", "nota"} <= set(caps["clonar-voz"].parametros["properties"])


# ---- listar-vozes --------------------------------------------------------------------------------------------------

def test_listar_vozes_traz_ativa_versoes_e_origem(motor, desenhista_falso, tmp_path):
    desenhista_falso.vozes.append({"nome": "Antiga", "idioma": "pt", "cliente": "compartilhadas",
                                   "voz_id": "compartilhadas/antiga",
                                   "descricao": "Voz desenhada (OmniVoice, semente 1, x): male"})
    vozes = {v["nome"]: v for v in _json(motor.processar(_job(tmp_path, "listar-vozes", {}), _p))["vozes"]}
    assert (vozes["Cubo Doce 1"]["ativa"], vozes["Cubo Doce 1"]["versoes"], vozes["Cubo Doce 1"]["origem"]) == (
        "v1", 1, "desenhada")
    # desenhista sem os campos novos: ativa None, 1 versão e origem pelo prefixo da descrição
    assert (vozes["Antiga"]["ativa"], vozes["Antiga"]["versoes"], vozes["Antiga"]["origem"]) == (
        None, 1, "desenhada")                       # ativa ausente vai como None (não mascara "v1")
    assert "origem" not in vozes["David"]  # Voicebox: sem versões


# ---- desenhar-voz com versao_de ---------------------------------------------------------------------------------

def test_desenhar_nova_versao(motor, desenhista_falso, tmp_path):
    saidas = motor.processar(_job(tmp_path, "desenhar-voz", {"descricao": DESC, "versao_de": "cubo doce 1",
                                                             "semente": 5, "nota": "mais grave",
                                                             "velocidade": 0.95}), _p)
    criada = desenhista_falso.criadas[-1]
    assert criada["versao_de"] == "compartilhadas/cubo-doce-1" and criada["cliente"] == "compartilhadas"
    assert criada["ativar"] is True
    assert criada["metadados"] == {"origem": "desenhada", "atributos": DESC, "semente": 5, "nota": "mais grave",
                                   "velocidade": 0.95}
    assert criada["descricao"].startswith("Voz desenhada (")
    voz = _json(saidas)["voz"]
    assert (voz["nome"], voz["versao"], voz["ativa"], voz["cliente"]) == ("Cubo Doce 1", "v2", "v2",
                                                                         "compartilhadas")


def test_desenhar_nova_versao_sem_ativar(motor, desenhista_falso, tmp_path):
    saidas = motor.processar(_job(tmp_path, "desenhar-voz", {"descricao": DESC, "versao_de": "Voz Orna",
                                                             "cliente": "ornamentare", "ativar": False}), _p)
    assert desenhista_falso.criadas[-1]["ativar"] is False
    assert _json(saidas)["voz"]["ativa"] == "v1"


def test_desenhar_voz_nova_grava_metadados(motor, desenhista_falso, tmp_path):
    saidas = motor.processar(_job(tmp_path, "desenhar-voz", {"descricao": DESC, "nome": "Locutor", "semente": 3}), _p)
    assert desenhista_falso.criadas[-1]["metadados"]["origem"] == "desenhada"
    assert desenhista_falso.criadas[-1]["versao_de"] is None
    assert _json(saidas)["voz"]["versao"] == "v1"


@pytest.mark.parametrize("params,codigo", [
    ({"versao_de": "Ninguém"}, "VOZ_NAO_ENCONTRADA"),
    ({"versao_de": "David"}, "VOZ_NAO_ENCONTRADA"),                              # Voicebox: sem versões
    ({"versao_de": "Voz Orna"}, "VOZ_NAO_ENCONTRADA"),                           # de outro dono
    ({"versao_de": "Voz Orna", "cliente": "prospecta"}, "VOZ_NAO_ENCONTRADA"),
    ({"versao_de": "Cubo Doce 1", "cliente": "ornamentare"}, "ENTRADA_INVALIDA"),  # compartilhada: só sem cliente
    ({"versao_de": "Cubo Doce 1", "nome": "Outra"}, "ENTRADA_INVALIDA"),
    ({"versao_de": "Cubo Doce 1", "variacoes": 2}, "ENTRADA_INVALIDA"),
    ({"versao_de": "Cubo Doce 1", "ativar": "sim"}, "ENTRADA_INVALIDA"),
    ({"versao_de": "Cubo Doce 1", "nota": "x" * 301}, "ENTRADA_INVALIDA"),
    ({"versao_de": "Cubo Doce 1", "velocidade": 3}, "ENTRADA_INVALIDA"),
])
def test_desenhar_versao_de_recusas(motor, desenhista_falso, tmp_path, params, codigo):
    assert _erro(motor, _job(tmp_path, "desenhar-voz", {"descricao": DESC, **params})) == codigo
    assert desenhista_falso.pedidos == []  # recusa antes de gastar GPU


# ---- clonar-voz com versao_de -------------------------------------------------------------------------------------

def test_clonar_nova_versao(motor, desenhista_falso, tmp_path, amostra):
    saidas = motor.processar(_job(tmp_path, "clonar-voz", {"versao_de": "Voz Orna", "consentimento": True,
                                                           "cliente": "ornamentare", "transcricao": "Oi, tudo bem?",
                                                           "nota": "estúdio novo"}, [amostra]), _p)
    criada = desenhista_falso.criadas[-1]
    assert (criada["versao_de"], criada["cliente"], criada["texto_referencia"]) == (
        "ornamentare/voz-orna", "ornamentare", "Oi, tudo bem?")
    assert criada["metadados"]["origem"] == "clonada" and criada["metadados"]["nota"] == "estúdio novo"
    saida = _json(saidas)
    assert (saida["nome"], saida["versao"], saida["modelo_padrao"]) == ("Voz Orna", "v2", "omnivoice")


@pytest.mark.parametrize("params,codigo", [
    ({"versao_de": "Voz Orna", "cliente": "prospecta"}, "VOZ_NAO_ENCONTRADA"),
    ({"versao_de": "Cubo Doce 1", "cliente": "ornamentare"}, "ENTRADA_INVALIDA"),
    ({"versao_de": "Voz Orna", "cliente": "ornamentare", "nome": "Outra"}, "ENTRADA_INVALIDA"),
    ({"versao_de": "Voz Orna", "cliente": "ornamentare", "modelo_padrao": "qwen"}, "ENTRADA_INVALIDA"),
    ({"versao_de": "Voz Orna"}, "ENTRADA_INVALIDA"),  # sem cliente dono
    ({"cliente": "ornamentare", "modelo_padrao": "omnivoice"}, "ENTRADA_INVALIDA"),  # sem nome nem versao_de
])
def test_clonar_versao_de_recusas(motor, desenhista_falso, cliente_falso, tmp_path, amostra, params, codigo):
    job = _job(tmp_path, "clonar-voz", {"consentimento": True, "transcricao": "Oi", **params}, [amostra])
    assert _erro(motor, job) == codigo
    assert desenhista_falso.criadas == [] and "transcrever" not in cliente_falso.chamadas


# ---- falar com versao ------------------------------------------------------------------------------------------

def test_falar_sem_versao_usa_e_registra_a_ativa(motor, desenhista_falso, tmp_path):
    saidas = motor.processar(_job(tmp_path, "falar", {"voz": "Cubo Doce 1", "texto": "Oi"}), _p)
    assert desenhista_falso.falas[-1]["versao"] == "v1"
    assert _json(saidas)["versao"] == "v1"


def test_falar_versao_nao_ativa_usa_a_velocidade_dela(motor, desenhista_falso, tmp_path):
    desenhista_falso.adicionar_versao("compartilhadas/cubo-doce-1", velocidade=1.2, ativar=False)
    saidas = motor.processar(_job(tmp_path, "falar", {"voz": "Cubo Doce 1", "texto": "Oi", "versao": "v2"}), _p)
    assert (desenhista_falso.falas[-1]["versao"], desenhista_falso.falas[-1]["velocidade"]) == ("v2", 1.2)
    meta = _json(saidas)
    assert (meta["versao"], meta["velocidade"]) == ("v2", 1.2)


@pytest.mark.parametrize("params,codigo", [
    ({"voz": "Cubo Doce 1", "versao": "v9"}, "VERSAO_NAO_ENCONTRADA"),
    ({"voz": "Cubo Doce 1", "versao": "2"}, "ENTRADA_INVALIDA"),
    ({"voz": "David", "versao": "v1"}, "ENTRADA_INVALIDA"),  # Voicebox: sem versões
])
def test_falar_versao_recusas(motor, desenhista_falso, tmp_path, params, codigo):
    assert _erro(motor, _job(tmp_path, "falar", {"texto": "Oi", **params})) == codigo
    assert desenhista_falso.falas == []


# ---- gerenciar-voz -----------------------------------------------------------------------------------------------

def test_gerenciar_listar_versoes(motor, desenhista_falso, cliente_falso, tmp_path):
    desenhista_falso.adicionar_versao("compartilhadas/cubo-doce-1", ativar=False)
    cliente_falso.erro = RuntimeError("Voicebox não pode ser chamado")  # capacidade leve: só o desenhista
    saidas = motor.processar(_job(tmp_path, "gerenciar-voz", {"acao": "listar_versoes", "voz": "cubo doce 1"}), _p)
    assert saidas[-1].name == "gerenciar.json"
    info = _json(saidas)
    assert (info["acao"], info["voz_id"], info["ativa"]) == ("listar_versoes", "compartilhadas/cubo-doce-1", "v1")
    assert [v["versao"] for v in info["versoes"]] == ["v1", "v2"]


def test_gerenciar_ativar_e_apagar(motor, desenhista_falso, tmp_path):
    desenhista_falso.adicionar_versao("ornamentare/voz-orna", ativar=False)
    base = {"voz": "Voz Orna", "cliente": "ornamentare"}
    info = _json(motor.processar(_job(tmp_path / "a", "gerenciar-voz", {**base, "acao": "ativar",
                                                                        "versao": "v2"}), _p))
    assert info["ativa"] == "v2"
    info = _json(motor.processar(_job(tmp_path / "b", "gerenciar-voz", {**base, "acao": "apagar_versao",
                                                                        "versao": "v1"}), _p))
    assert [v["versao"] for v in info["versoes"]] == ["v2"]
    assert desenhista_falso.gestoes == [("ativar", "ornamentare/voz-orna", "v2", "ornamentare"),
                                        ("apagar_versao", "ornamentare/voz-orna", "v1", "ornamentare")]


def test_gerenciar_renomear(motor, desenhista_falso, tmp_path):
    info = _json(motor.processar(_job(tmp_path, "gerenciar-voz", {"acao": "renomear", "voz": "Cubo Doce 1",
                                                                  "novo_nome": "Cubo Doce Nova"}), _p))
    assert (info["nome"], info["voz_id"]) == ("Cubo Doce Nova", "compartilhadas/cubo-doce-nova")
    assert desenhista_falso.gestoes == [("renomear", "compartilhadas/cubo-doce-1", "Cubo Doce Nova", None)]


def test_gerenciar_renomear_com_voicebox_fora_continua(motor, desenhista_falso, cliente_falso, tmp_path):
    from motor.voicebox import VoiceboxIndisponivel
    cliente_falso.erro = VoiceboxIndisponivel("fora")
    motor.processar(_job(tmp_path, "gerenciar-voz", {"acao": "renomear", "voz": "Cubo Doce 1",
                                                     "novo_nome": "Outra"}), _p)
    assert desenhista_falso.gestoes[-1][0] == "renomear"


@pytest.mark.parametrize("params,codigo", [
    ({"acao": "listar_versoes"}, "ENTRADA_INVALIDA"),                               # sem voz
    ({"voz": "Cubo Doce 1"}, "ENTRADA_INVALIDA"),                                   # sem acao
    ({"acao": "sumir", "voz": "Cubo Doce 1"}, "ENTRADA_INVALIDA"),
    ({"acao": "listar_versoes", "voz": "David"}, "VOZ_NAO_ENCONTRADA"),             # Voicebox
    ({"acao": "listar_versoes", "voz": "Voz Orna"}, "VOZ_NAO_ENCONTRADA"),          # de outro dono
    ({"acao": "ativar", "voz": "Cubo Doce 1"}, "ENTRADA_INVALIDA"),                 # sem versao
    ({"acao": "ativar", "voz": "Cubo Doce 1", "versao": "v7"}, "VERSAO_NAO_ENCONTRADA"),
    ({"acao": "ativar", "voz": "Cubo Doce 1", "versao": "v1", "cliente": "ornamentare"}, "ENTRADA_INVALIDA"),
    ({"acao": "apagar_versao", "voz": "Cubo Doce 1", "versao": "v1"}, "ENTRADA_INVALIDA"),  # a única
    ({"acao": "renomear", "voz": "Cubo Doce 1"}, "ENTRADA_INVALIDA"),               # sem novo_nome
    ({"acao": "renomear", "voz": "Cubo Doce 1", "novo_nome": "voz orna"}, "VOZ_JA_EXISTE"),
    ({"acao": "renomear", "voz": "Cubo Doce 1", "novo_nome": "David"}, "VOZ_JA_EXISTE"),  # perfil do Voicebox
])
def test_gerenciar_recusas(motor, desenhista_falso, tmp_path, params, codigo):
    assert _erro(motor, _job(tmp_path, "gerenciar-voz", params)) == codigo
    assert desenhista_falso.gestoes == []


def test_gerenciar_apagar_a_ativa_e_recusado(motor, desenhista_falso, tmp_path):
    desenhista_falso.adicionar_versao("compartilhadas/cubo-doce-1")  # v2 ativa
    job = _job(tmp_path, "gerenciar-voz", {"acao": "apagar_versao", "voz": "Cubo Doce 1", "versao": "v2"})
    assert _erro(motor, job) == "ENTRADA_INVALIDA"
    assert desenhista_falso.gestoes == []


def test_gerenciar_sem_desenhista(cliente_falso, tmp_path):
    from motor.voz import MotorVoz
    motor = MotorVoz(cliente_falso, timeout_s=30, intervalo_s=0.01)
    job = _job(tmp_path, "gerenciar-voz", {"acao": "listar_versoes", "voz": "X"})
    assert _erro(motor, job) == "FALHA_FERRAMENTA"


# ---- cliente HTTP ----------------------------------------------------------------------------------------------

def test_cliente_http_versoes(tmp_path):
    vistos = []

    def tratar(pedido: httpx.Request) -> httpx.Response:
        corpo = pedido.read()
        vistos.append((pedido.method, pedido.url.path, dict(pedido.url.params), corpo))
        if pedido.url.path == "/falar":
            return httpx.Response(200, content=b"RIFF")
        return httpx.Response(200, json={"ok": True})

    cliente = ClienteDesenhista("http://d:8100", transporte=httpx.MockTransport(tratar))
    ref = tmp_path / "r.wav"
    ref.write_bytes(b"RIFF")
    cliente.criar_voz("Voz Orna", ref, "Oi", "desc", "pt", "ornamentare", versao_de="ornamentare/voz-orna",
                      ativar=False, metadados={"origem": "clonada", "semente": None, "nota": "n", "velocidade": 1.1})
    metodo, caminho, _, corpo = vistos[-1]
    assert (metodo, caminho) == ("POST", "/vozes")
    for campo in (b'name="versao_de"', b"ornamentare/voz-orna", b'name="ativar"', b"false", b'name="origem"',
                  b'name="nota"', b'name="velocidade"', b"1.1"):
        assert campo in corpo
    assert b'name="semente"' not in corpo  # None não vai

    assert cliente.versoes("ornamentare/voz-orna", "ornamentare") == {"ok": True}
    assert vistos[-1][:3] == ("GET", "/vozes/ornamentare/voz-orna/versoes", {"cliente": "ornamentare"})
    cliente.ativar_versao("compartilhadas/x", "v2")
    assert vistos[-1][:2] == ("POST", "/vozes/compartilhadas/x/ativar")
    assert json.loads(vistos[-1][3]) == {"versao": "v2"}
    cliente.renomear_voz("compartilhadas/x", "Y", "cubo")
    assert vistos[-1][:2] == ("POST", "/vozes/compartilhadas/x/renomear")
    assert json.loads(vistos[-1][3]) == {"novo_nome": "Y", "cliente": "cubo"}
    cliente.apagar_versao("cubo/x", "v1", "cubo")
    assert vistos[-1][:3] == ("DELETE", "/vozes/cubo/x/versoes/v1", {"cliente": "cubo"})
    cliente.falar("X", "oi", "pt", 0, None, tmp_path / "a.wav", voz_id="cubo/x", cliente="cubo", versao="v3")
    assert json.loads(vistos[-1][3])["versao"] == "v3"


# ---- revisão de 10/12: 409 do desenhista ------------------------------------------------------------------------

def _recusar_409(desenhista_falso, monkeypatch, metodo, detalhe="já existe a voz"):
    from motor.desenhista import ErroDesenhista

    def recusar(*args, **kwargs):
        raise ErroDesenhista(409, detalhe)

    monkeypatch.setattr(desenhista_falso, metodo, recusar)


def test_409_ao_criar_voz_vira_voz_ja_existe(motor, desenhista_falso, tmp_path, monkeypatch):
    _recusar_409(desenhista_falso, monkeypatch, "criar_voz")   # corrida: outro pedido criou o mesmo nome
    job = _job(tmp_path, "desenhar-voz", {"descricao": DESC, "nome": "Nome Novo", "semente": 5})
    assert _erro(motor, job) == "VOZ_JA_EXISTE"


def test_409_ao_renomear_vira_voz_ja_existe(motor, desenhista_falso, tmp_path, monkeypatch):
    _recusar_409(desenhista_falso, monkeypatch, "renomear_voz")
    job = _job(tmp_path, "gerenciar-voz", {"acao": "renomear", "voz": "Cubo Doce 1", "novo_nome": "Livre"})
    assert _erro(motor, job) == "VOZ_JA_EXISTE"


def test_409_ao_apagar_versao_continua_entrada_invalida(motor, desenhista_falso, tmp_path, monkeypatch):
    desenhista_falso.adicionar_versao("compartilhadas/cubo-doce-1", ativar=False)
    _recusar_409(desenhista_falso, monkeypatch, "apagar_versao", "v2 é a versão ativa")
    job = _job(tmp_path, "gerenciar-voz", {"acao": "apagar_versao", "voz": "Cubo Doce 1", "versao": "v2"})
    assert _erro(motor, job) == "ENTRADA_INVALIDA"
