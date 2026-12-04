"""desenhar-voz: prévias do Qwen VoiceDesign e criação do perfil clonado a partir da prévia."""
import json

import httpx
import pytest

from motor.base import ErroDeJob, Job
from motor.desenhista import ClienteDesenhista, DesenhistaIndisponivel, ErroDesenhista
from motor.voz import TEXTO_REFERENCIA, MotorVoz

DESC = "Locutor brasileiro, 35 anos, paulistano, voz grave e calorosa"


def _job(tmp_path, parametros):
    pasta = tmp_path / "trabalho" / "j1"
    (pasta / "saida").mkdir(parents=True, exist_ok=True)
    return Job(id="j1", capacidade="desenhar-voz", entradas=[], parametros=parametros, pasta=pasta)


def _p(fracao, etapa=""):
    pass


def _codigo(motor, job):
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(job, _p)
    return erro.value.codigo


def test_previas_com_sementes_seguidas(motor, cliente_falso, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"descricao": DESC, "semente": 10, "variacoes": 3, "formato": "wav"})
    saidas = motor.processar(job, _p)
    assert [s.name for s in saidas] == ["previa-s10.wav", "previa-s11.wav", "previa-s12.wav", "desenho.json"]
    assert [p["semente"] for p in desenhista_falso.pedidos] == [10, 11, 12]
    assert all(p["texto"] == TEXTO_REFERENCIA["pt"] and p["idioma"] == "pt" for p in desenhista_falso.pedidos)
    meta = json.loads(saidas[-1].read_text(encoding="utf-8"))
    assert meta["voz"] is None and [p["arquivo"] for p in meta["previas"]][0] == "previa-s10.wav"
    assert "criar_perfil" not in cliente_falso.chamadas  # prévia não mexe no Voicebox


def test_previa_mp3_por_padrao(motor, tmp_path):
    saidas = motor.processar(_job(tmp_path, {"descricao": DESC}), _p)
    assert [s.name for s in saidas] == ["previa-s0.mp3", "desenho.json"]
    assert saidas[0].is_file() and not (saidas[0].with_suffix(".wav")).exists()


def test_cria_perfil_clonado_com_a_referencia(motor, cliente_falso, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"descricao": DESC, "nome": "Locutor BR", "semente": 7,
                          "texto_referencia": "Fala, pessoal. Tudo certo por aí?"})
    saidas = motor.processar(job, _p)
    meta = json.loads(saidas[-1].read_text(encoding="utf-8"))
    perfil = next(p for p in cliente_falso.perfis.values() if p["name"] == "Locutor BR")
    assert perfil["default_engine"] == "qwen" and "semente 7" in perfil["description"]
    # a amostra é a própria prévia, com o texto exato (sem Whisper)
    assert cliente_falso.amostras == [(perfil["id"], "previa-s7.wav", "Fala, pessoal. Tudo certo por aí?")]
    assert "transcrever" not in cliente_falso.chamadas
    assert meta["voz"] == {"id": perfil["id"], "nome": "Locutor BR", "modelo_padrao": "qwen"}
    assert desenhista_falso.pedidos[0]["semente"] == 7


def test_criar_com_varias_variacoes_e_recusado(motor, desenhista_falso, tmp_path):
    assert _codigo(motor, _job(tmp_path, {"descricao": DESC, "nome": "X", "variacoes": 2})) == "ENTRADA_INVALIDA"
    assert desenhista_falso.pedidos == []


def test_nome_existente(motor, desenhista_falso, tmp_path):
    assert _codigo(motor, _job(tmp_path, {"descricao": DESC, "nome": "david"})) == "VOZ_JA_EXISTE"
    assert desenhista_falso.pedidos == []


def test_amostra_recusada_apaga_o_perfil(motor, cliente_falso, tmp_path):
    from motor.voicebox import ErroVoicebox
    cliente_falso.erro_amostra = ErroVoicebox(500, "falhou")
    assert _codigo(motor, _job(tmp_path, {"descricao": DESC, "nome": "Nova"})) == "FALHA_FERRAMENTA"
    assert all(p["name"] != "Nova" for p in cliente_falso.perfis.values())


@pytest.mark.parametrize("params", [
    {},
    {"descricao": "  "},
    {"descricao": DESC, "variacoes": 5},
    {"descricao": DESC, "semente": -1},
    {"descricao": DESC, "semente": True},
    {"descricao": DESC, "idioma": "he"},
    {"descricao": "x" * 1001},
])
def test_parametros_invalidos(motor, tmp_path, params):
    assert _codigo(motor, _job(tmp_path, params)) == "ENTRADA_INVALIDA"


def test_erros_do_desenhista(motor, desenhista_falso, tmp_path):
    desenhista_falso.erro = DesenhistaIndisponivel("ConnectError")
    assert _codigo(motor, _job(tmp_path, {"descricao": DESC})) == "FALHA_FERRAMENTA"
    desenhista_falso.erro = ErroDesenhista(422, "idioma")
    assert _codigo(motor, _job(tmp_path, {"descricao": DESC})) == "ENTRADA_INVALIDA"


def test_sem_desenhista_configurado(cliente_falso, tmp_path):
    motor = MotorVoz(cliente_falso, timeout_s=30, intervalo_s=0.01)
    assert _codigo(motor, _job(tmp_path, {"descricao": DESC})) == "FALHA_FERRAMENTA"


def test_descarregar_inclui_o_desenhista(motor, desenhista_falso):
    motor.descarregar()
    assert desenhista_falso.descarregamentos == 1


def test_cliente_http(tmp_path):
    vistos = []

    def tratar(pedido: httpx.Request) -> httpx.Response:
        vistos.append((pedido.url.path, json.loads(pedido.content or b"{}")))
        if pedido.url.path == "/desenhar":
            return httpx.Response(200, content=b"RIFFxxxx")
        return httpx.Response(200, json={"descarregado": True})

    cliente = ClienteDesenhista("http://d:8100", transporte=httpx.MockTransport(tratar))
    destino = tmp_path / "a.wav"
    cliente.desenhar("voz", "oi", "pt", 3, destino)
    cliente.descarregar()
    assert destino.read_bytes() == b"RIFFxxxx"
    assert vistos[0] == ("/desenhar", {"descricao": "voz", "texto": "oi", "idioma": "pt", "semente": 3})
    assert vistos[1][0] == "/descarregar"

    erro = ClienteDesenhista("http://d:8100", transporte=httpx.MockTransport(
        lambda r: httpx.Response(422, json={"detail": "idioma ruim"})))
    with pytest.raises(ErroDesenhista) as e:
        erro.desenhar("v", "t", "xx", 0, destino)
    assert e.value.status == 422 and e.value.detalhe == "idioma ruim"
