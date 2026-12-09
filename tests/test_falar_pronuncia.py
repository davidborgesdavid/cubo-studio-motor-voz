"""falar com o texto como se fala (normalizar) e a capacidade leve pronuncia."""
import json

import pytest

from motor.base import ErroDeJob, Job
from motor.voz import MotorVoz


def _job(tmp_path, capacidade, parametros):
    pasta = tmp_path / "trabalho" / "j1"
    (pasta / "saida").mkdir(parents=True, exist_ok=True)
    return Job(id="j1", capacidade=capacidade, entradas=[], parametros=parametros, pasta=pasta)


def _progresso(fracao, etapa=""):
    pass


@pytest.fixture
def motor_p(cliente_falso, desenhista_falso, tmp_path):
    return MotorVoz(cliente_falso, timeout_s=30, intervalo_s=0.01, desenhista=desenhista_falso,
                    pronuncia_dir=tmp_path / "pronuncia")


def _meta(job):
    return json.loads((job.saida / "fala.json").read_text(encoding="utf-8"))


# ---- falar ---------------------------------------------------------------------------------------------------

def test_falar_voicebox_manda_o_texto_falado(motor_p, cliente_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Gere leads em SP por R$ 1.500."})
    motor_p.processar(job, _progresso)
    assert cliente_falso.pedidos[0]["text"] == "Gere lides em São Paulo por mil e quinhentos reais."
    meta = _meta(job)
    assert meta["normalizado"] is True
    assert meta["texto"] == "Gere leads em SP por R$ 1.500."
    assert meta["texto_falado"] == "Gere lides em São Paulo por mil e quinhentos reais."
    assert meta["avisos"] == []
    assert {"termo": "leads", "falado": "lides"} in meta["substituicoes"]


def test_falar_omnivoice_manda_o_texto_falado(motor_p, desenhista_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "Cubo Doce 1", "texto": "Live às 15h!"})
    motor_p.processar(job, _progresso)
    assert desenhista_falso.falas[0]["texto"] == "Laive às quinze horas!"
    assert _meta(job)["texto_falado"] == "Laive às quinze horas!"


def test_falar_sem_normalizar(motor_p, cliente_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Gere leads em SP", "normalizar": False})
    motor_p.processar(job, _progresso)
    assert cliente_falso.pedidos[0]["text"] == "Gere leads em SP"
    meta = _meta(job)
    assert meta["normalizado"] is False and meta["substituicoes"] == [] and meta["texto_falado"] == "Gere leads em SP"


def test_falar_em_outro_idioma_nao_normaliza(motor_p, cliente_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Call me at 15h", "idioma": "en"})
    motor_p.processar(job, _progresso)
    assert cliente_falso.pedidos[0]["text"] == "Call me at 15h"


def test_falar_usa_o_dicionario_do_cliente(motor_p, desenhista_falso, tmp_path):
    motor_p.pronuncias.adicionar("ornamentare", "Ornamentare", "ornamentári")
    job = _job(tmp_path, "falar", {"voz": "Voz Orna", "texto": "Bem-vindo à Ornamentare.", "cliente": "ornamentare"})
    motor_p.processar(job, _progresso)
    assert desenhista_falso.falas[0]["texto"] == "Bem-vindo à Ornamentári."
    # outro cliente não enxerga o dicionário da Ornamentare
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Bem-vindo à Ornamentare.", "cliente": "prospecta"})
    motor_p.processar(job, _progresso)
    assert _meta(job)["texto_falado"] == "Bem-vindo à Ornamentare."


def test_falar_recusa_palavra_proibida(motor_p, cliente_falso, desenhista_falso, tmp_path):
    motor_p.pronuncias.proibir("ornamentare", "Ornamentari")
    job = _job(tmp_path, "falar", {"voz": "Voz Orna", "texto": "Na Ornamentari tem.", "cliente": "ornamentare",
                                   "normalizar": False})
    with pytest.raises(ErroDeJob) as erro:
        motor_p.processar(job, _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA" and "Ornamentari" in erro.value.mensagem
    assert desenhista_falso.falas == [] and "gerar" not in cliente_falso.chamadas


@pytest.mark.parametrize("parametros", [
    {"voz": "David", "texto": "Oi", "normalizar": "sim"},
    {"voz": "David", "texto": "🚀🔥"},
])
def test_falar_normalizar_invalido(motor_p, cliente_falso, tmp_path, parametros):
    with pytest.raises(ErroDeJob) as erro:
        motor_p.processar(_job(tmp_path, "falar", parametros), _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA" and "gerar" not in cliente_falso.chamadas


def test_manifest_anuncia_normalizar(motor_p):
    falar = next(c for c in motor_p.capacidades if c.nome == "falar")
    assert falar.parametros["properties"]["normalizar"]["default"] is True


# ---- capacidade pronuncia ------------------------------------------------------------------------------------

def _pronuncia(motor, tmp_path, parametros):
    job = _job(tmp_path, "pronuncia", parametros)
    saidas = motor.processar(job, _progresso)
    assert saidas == [job.saida / "pronuncia.json"]
    return json.loads(saidas[0].read_text(encoding="utf-8"))


def test_capacidade_pronuncia_leve(motor_p):
    cap = next(c for c in motor_p.capacidades if c.nome == "pronuncia")
    assert not cap.pesada and cap.vram_mb == 0 and cap.parametros["required"] == ["acao"]


def test_pronuncia_adicionar_listar_remover(motor_p, tmp_path):
    r = _pronuncia(motor_p, tmp_path, {"acao": "adicionar", "cliente": "cubo", "termo": "Cubo Suite",
                                       "falar_como": "cubo suíti"})
    assert r["dicionario"] == {"termos": {"Cubo Suite": "cubo suíti"}, "proibidas": []}
    r = _pronuncia(motor_p, tmp_path, {"acao": "listar", "cliente": "cubo"})
    assert r["global"]["lead"] == "lide" and r["dicionario"]["termos"] == {"Cubo Suite": "cubo suíti"}
    r = _pronuncia(motor_p, tmp_path, {"acao": "remover", "cliente": "cubo", "termo": "cubo suite"})
    assert r["removido"] is True and r["dicionario"]["termos"] == {}


def test_pronuncia_listar_sem_cliente(motor_p, tmp_path):
    r = _pronuncia(motor_p, tmp_path, {"acao": "listar"})
    assert r["global"]["CNPJ"] == "cê ene pê jota" and r["dicionario"] == {"termos": {}, "proibidas": []}


def test_pronuncia_testar_nao_gera_audio(motor_p, cliente_falso, desenhista_falso, tmp_path):
    motor_p.pronuncias.adicionar("cubo", "Cubo Suite", "cubo suíti")
    motor_p.pronuncias.proibir("cubo", "Cubosuite")
    r = _pronuncia(motor_p, tmp_path, {"acao": "testar", "cliente": "cubo",
                                       "texto": "A Cubo Suite gera 3x mais leads. Cubosuite!"})
    assert r["texto_falado"] == "A Cubo suíti gera três vezes mais lides. Cubosuite!"
    assert {"termo": "Cubo Suite", "falado": "Cubo suíti"} in r["substituicoes"]
    assert r["proibidas_encontradas"] == ["Cubosuite"]
    assert cliente_falso.pedidos == [] and desenhista_falso.falas == []


def test_pronuncia_proibir(motor_p, tmp_path):
    r = _pronuncia(motor_p, tmp_path, {"acao": "proibir", "cliente": "cubo", "termo": "Cubosuite"})
    assert r["dicionario"]["proibidas"] == ["Cubosuite"]


@pytest.mark.parametrize("parametros", [
    {},
    {"acao": "apagar"},
    {"acao": "adicionar", "termo": "a", "falar_como": "b"},              # sem cliente
    {"acao": "adicionar", "cliente": "cubo", "termo": "a"},              # sem falar_como
    {"acao": "adicionar", "cliente": "../etc", "termo": "a", "falar_como": "b"},
    {"acao": "remover", "cliente": "cubo"},                              # sem termo
    {"acao": "proibir", "cliente": "cubo", "termo": 3},
    {"acao": "testar"},
    {"acao": "testar", "texto": "x" * 5001},
])
def test_pronuncia_parametros_invalidos(motor_p, tmp_path, parametros):
    with pytest.raises(ErroDeJob) as erro:
        motor_p.processar(_job(tmp_path, "pronuncia", parametros), _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA"


# ---- integração 09/12: dicionário da marca, sem depender do Voicebox -----------------------------------------

def test_falar_usa_o_dicionario_de_pronuncia_cliente(motor_p, desenhista_falso, tmp_path):
    """O MCP manda o dono das vozes em `cliente` e a marca em `pronuncia_cliente`: o dicionário é o da marca."""
    motor_p.pronuncias.adicionar("ornamentare", "Ornamentare", "ornamentári")
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Bem-vindo à Ornamentare.", "cliente": "prospecta",
                                   "pronuncia_cliente": "ornamentare"})
    motor_p.processar(job, _progresso)
    assert _meta(job)["texto_falado"] == "Bem-vindo à Ornamentári."


def test_falar_pronuncia_cliente_invalido_e_recusado(motor_p, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Oi.", "pronuncia_cliente": "../x"})
    with pytest.raises(ErroDeJob) as erro:
        motor_p.processar(job, _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA"


def test_pronuncia_nao_precisa_do_voicebox(motor_p):
    assert motor_p.precisa_modelo("pronuncia") is False
    assert motor_p.precisa_modelo("falar") is True and motor_p.precisa_modelo("listar-vozes") is True


def test_pasta_de_pronuncia_padrao_fica_no_volume_de_trabalho(tmp_path):
    from pathlib import Path

    from motor.pronuncia import pasta_pronuncia
    assert pasta_pronuncia({"STUDIO_ROOT": str(tmp_path)}) == tmp_path / "trabalho" / "pronuncia"
    assert pasta_pronuncia({"STUDIO_ROOT": str(tmp_path), "PRONUNCIA_DIR": "/x"}) == Path("/x")


def test_falar_com_dicionario_do_cliente_corrompido_usa_o_global_e_avisa(motor_p, desenhista_falso, tmp_path):
    pasta = tmp_path / "pronuncia"
    pasta.mkdir(parents=True)
    (pasta / "acme.json").write_text("{quebrado", encoding="utf-8")
    job = _job(tmp_path, "falar", {"voz": "Cubo Doce 1", "texto": "Gere leads.", "pronuncia_cliente": "acme"})
    motor_p.processar(job, _progresso)
    meta = _meta(job)
    assert desenhista_falso.falas[0]["texto"] == "Gere lides."
    assert any("acme" in a for a in meta["avisos"])


def test_fala_json_traz_as_sobras_como_aviso(motor_p, desenhista_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "Cubo Doce 1", "texto": "Pré- e pós-venda."})
    motor_p.processar(job, _progresso)
    meta = _meta(job)
    assert meta["texto_falado"] == "Pré e pós-venda."
    assert any('"-"' in a for a in meta["avisos"])


def test_dicionario_cria_a_pasta_sob_demanda(cliente_falso, desenhista_falso, tmp_path):
    pasta = tmp_path / "trabalho" / "pronuncia"
    motor = MotorVoz(cliente_falso, timeout_s=30, intervalo_s=0.01, desenhista=desenhista_falso, pronuncia_dir=pasta)
    assert not pasta.exists()
    motor.pronuncias.adicionar("acme", "Acme", "ácme")
    assert (pasta / "acme.json").is_file()
