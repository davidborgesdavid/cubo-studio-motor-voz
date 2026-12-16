"""desenhar-voz: prévias do OmniVoice e a voz salva no desenhista a partir da prévia."""
import json

import httpx
import pytest

from motor.base import ErroDeJob, Job
from motor.desenhista import ClienteDesenhista, DesenhistaIndisponivel, ErroDesenhista
from motor.voz import TEXTO_REFERENCIA, MotorVoz

DESC = "masculino, adulto, grave"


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


def test_salva_a_voz_no_desenhista_com_a_referencia(motor, cliente_falso, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"descricao": DESC, "nome": "Locutor BR", "semente": 7,
                          "texto_referencia": "Fala, pessoal. Tudo certo por aí?"})
    saidas = motor.processar(job, _p)
    meta = json.loads(saidas[-1].read_text(encoding="utf-8"))
    # a referência é a própria prévia, com o texto exato (sem Whisper); nada vai para o Voicebox
    criada = desenhista_falso.criadas[0]
    assert (criada["nome"], criada["referencia"], criada["texto_referencia"]) == (
        "Locutor BR", "previa-s7.wav", "Fala, pessoal. Tudo certo por aí?")
    assert "semente 7" in criada["descricao"]
    assert "criar_perfil" not in cliente_falso.chamadas and "transcrever" not in cliente_falso.chamadas
    assert meta["voz"] == {"id": "Locutor BR", "nome": "Locutor BR", "modelo_padrao": "omnivoice",
                           "cliente": "compartilhadas", "versao": "v1", "ativa": "v1"}
    assert desenhista_falso.pedidos[0]["semente"] == 7


def test_salva_a_voz_na_pasta_do_cliente(motor, desenhista_falso, tmp_path):
    saidas = motor.processar(_job(tmp_path, {"descricao": DESC, "nome": "Locutora Orna", "cliente": "ornamentare"}), _p)
    assert desenhista_falso.criadas[0]["cliente"] == "ornamentare"
    assert json.loads(saidas[-1].read_text(encoding="utf-8"))["voz"]["cliente"] == "ornamentare"


def test_desenhar_aceita_compartilhadas_explicito(motor, desenhista_falso, tmp_path):
    saidas = motor.processar(_job(tmp_path, {"descricao": DESC, "nome": "Locutora", "cliente": "compartilhadas"}), _p)
    assert desenhista_falso.criadas[0]["cliente"] == "compartilhadas"
    assert json.loads(saidas[-1].read_text(encoding="utf-8"))["voz"]["cliente"] == "compartilhadas"


def test_criar_com_varias_variacoes_e_recusado(motor, desenhista_falso, tmp_path):
    assert _codigo(motor, _job(tmp_path, {"descricao": DESC, "nome": "X", "variacoes": 2})) == "ENTRADA_INVALIDA"
    assert desenhista_falso.pedidos == []


@pytest.mark.parametrize("nome", ["david", "cubo doce 1"])  # Voicebox ou OmniVoice
def test_nome_existente(motor, desenhista_falso, tmp_path, nome):
    assert _codigo(motor, _job(tmp_path, {"descricao": DESC, "nome": nome})) == "VOZ_JA_EXISTE"
    assert desenhista_falso.pedidos == []


@pytest.mark.parametrize("params", [
    {},
    {"descricao": "  "},
    {"descricao": DESC, "variacoes": 5},
    {"descricao": DESC, "semente": -1},
    {"descricao": DESC, "semente": True},
    {"descricao": DESC, "idioma": "he"},
    {"descricao": "x" * 301},
    {"descricao": DESC, "texto_referencia": "x" * 301},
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
        if pedido.url.path in ("/desenhar", "/falar"):
            return httpx.Response(200, content=b"RIFFxxxx")
        return httpx.Response(200, json={"descarregado": True})

    cliente = ClienteDesenhista("http://d:8100", transporte=httpx.MockTransport(tratar))
    destino = tmp_path / "a.wav"
    cliente.desenhar("voz", "oi", "pt", 3, destino)
    cliente.descarregar()
    cliente.falar("Cubo Doce 1", "oi", "pt", 0, 1.1, destino)
    cliente.falar("Voz Orna", "oi", "pt", 0, None, destino, voz_id="ornamentare/voz-orna", cliente="ornamentare")
    assert destino.read_bytes() == b"RIFFxxxx"
    assert vistos[0] == ("/desenhar", {"descricao": "voz", "texto": "oi", "idioma": "pt", "semente": 3})
    assert vistos[1][0] == "/descarregar"
    assert vistos[2] == ("/falar", {"voz": "Cubo Doce 1", "texto": "oi", "idioma": "pt", "semente": 0,
                                    "velocidade": 1.1})
    assert vistos[3] == ("/falar", {"voz": "Voz Orna", "texto": "oi", "idioma": "pt", "semente": 0,
                                    "voz_id": "ornamentare/voz-orna", "cliente": "ornamentare"})

    erro = ClienteDesenhista("http://d:8100", transporte=httpx.MockTransport(
        lambda r: httpx.Response(422, json={"detail": "idioma ruim"})))
    with pytest.raises(ErroDesenhista) as e:
        erro.desenhar("v", "t", "xx", 0, destino)
    assert e.value.status == 422 and e.value.detalhe == "idioma ruim"


def test_cliente_http_falar_com_timeout_proprio(tmp_path):
    vistos = []

    def tratar(pedido: httpx.Request) -> httpx.Response:
        vistos.append(pedido.extensions["timeout"]["read"])
        return httpx.Response(200, content=b"RIFFxxxx")

    cliente = ClienteDesenhista("http://d:8100", transporte=httpx.MockTransport(tratar))
    cliente.falar("Cubo Doce 1", "oi", "pt", 0, None, tmp_path / "a.wav")
    cliente.falar("Cubo Doce 1", "oi", "pt", 0, None, tmp_path / "a.wav", timeout_s=75.0)
    assert vistos == [1800.0, 75.0]


def test_cliente_http_vozes(tmp_path):
    def tratar(pedido: httpx.Request) -> httpx.Response:
        if pedido.method == "GET":
            return httpx.Response(200, json={"vozes": [{"nome": "A"}]})
        corpo = pedido.read()
        assert b'name="nome"' in corpo and b"Nova" in corpo and b'filename="r.wav"' in corpo
        return httpx.Response(200, json={"nome": "Nova"})

    cliente = ClienteDesenhista("http://d:8100", transporte=httpx.MockTransport(tratar))
    ref = tmp_path / "r.wav"
    ref.write_bytes(b"RIFF")
    assert cliente.listar_vozes() == [{"nome": "A"}]
    assert cliente.criar_voz("Nova", ref, "texto", "desc", "pt") == {"nome": "Nova"}
