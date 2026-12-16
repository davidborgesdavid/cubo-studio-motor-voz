"""Cliente da ElevenLabs: sempre com transporte simulado, nunca fala com a API de verdade."""
import base64
import json
import logging

import httpx
import pytest
from pydantic import SecretStr

from motor.eleven import Eleven, ErroEleven, Fala, Saldo

CHAVE = "sk_SENTINELA_123"
TEXTO = "Texto secreto do roteiro [animado] com sentinela"
ALINH = {"characters": ["a"], "character_start_times_seconds": [0.0], "character_end_times_seconds": [0.1]}


def cliente(handler):
    return Eleven(SecretStr(CHAVE), transporte=httpx.MockTransport(handler))


def ok(custo=None, **extra):
    corpo = {"audio_base64": base64.b64encode(b"MP3").decode(), "alignment": ALINH, **extra}
    cab = {"character-cost": str(custo)} if custo is not None else {}
    return httpx.Response(200, json=corpo, headers=cab)


def test_falar_manda_o_pedido_certo_e_le_custo_do_cabecalho():
    vistos = []

    def handler(req):
        vistos.append(req)
        return ok(37, history_item_id="h1") if len(vistos) == 1 else ok()

    c = cliente(handler)
    fala = c.falar("Olá [animado]", "voz123", "eleven_v3")
    assert isinstance(fala, Fala)
    req = vistos[0]
    assert str(req.url) == "https://api.elevenlabs.io/v1/text-to-speech/voz123/with-timestamps?output_format=mp3_44100_128"
    assert req.method == "POST"
    assert req.headers["xi-api-key"] == CHAVE
    assert json.loads(req.content) == {"text": "Olá [animado]", "model_id": "eleven_v3", "language_code": "pt"}
    assert fala.audio == b"MP3" and fala.custo == 37 and fala.alinhamento == ALINH
    assert c.falar("x", "voz123", "eleven_v3").custo is None


@pytest.mark.parametrize("status,codigo,cobrado", [
    (401, "CHAVE_RECUSADA", "nao"), (403, "CHAVE_RECUSADA", "nao"),
    (402, "SALDO_INSUFICIENTE", "nao"), (429, "VOZ_OCUPADA", "nao"),
    (400, "ENTRADA_INVALIDA", "nao"), (422, "ENTRADA_INVALIDA", "nao"),
    (500, "VOZ_INCERTA", "talvez"), (302, "VOZ_INCERTA", "talvez"),
])
def test_erro_diz_se_cobrou_por_status(status, codigo, cobrado):
    c = cliente(lambda req: httpx.Response(status, json={"detail": "x"}))
    with pytest.raises(ErroEleven) as e:
        c.falar("oi", "v", "m")
    assert (e.value.codigo, e.value.cobrado) == (codigo, cobrado)


@pytest.mark.parametrize("exc,codigo,cobrado", [
    (httpx.ConnectError("x"), "VOZ_OCUPADA", "nao"),
    (httpx.ReadTimeout("x"), "VOZ_INCERTA", "talvez"),
    (httpx.RemoteProtocolError("x"), "VOZ_INCERTA", "talvez"),
])
def test_erro_diz_se_cobrou_por_excecao(exc, codigo, cobrado):
    def handler(req):
        raise exc

    with pytest.raises(ErroEleven) as e:
        cliente(handler).falar("oi", "v", "m")
    assert (e.value.codigo, e.value.cobrado) == (codigo, cobrado)


@pytest.mark.parametrize("corpo", [
    {"alignment": ALINH},
    {"audio_base64": base64.b64encode(b"MP3").decode()},
    {"audio_base64": "", "alignment": ALINH},
])
def test_200_sem_audio_ou_sem_alinhamento_e_incerto(corpo):
    c = cliente(lambda req: httpx.Response(200, json=corpo))
    with pytest.raises(ErroEleven) as e:
        c.falar("oi", "v", "m")
    assert (e.value.codigo, e.value.cobrado) == ("VOZ_INCERTA", "talvez")


def test_200_que_nao_e_json_e_incerto():
    c = cliente(lambda req: httpx.Response(200, content=b"<html>"))
    with pytest.raises(ErroEleven) as e:
        c.falar("oi", "v", "m")
    assert e.value.cobrado == "talvez"


@pytest.mark.parametrize("status", [400, 401])
@pytest.mark.parametrize("marca", ["quota_exceeded", "insufficient_credits"])
def test_400_de_saldo(status, marca):
    c = cliente(lambda req: httpx.Response(status, json={"detail": {"status": marca}}))
    with pytest.raises(ErroEleven) as e:
        c.falar("oi", "v", "m")
    assert (e.value.codigo, e.value.cobrado) == ("SALDO_INSUFICIENTE", "nao")


def test_saldo():
    def handler(req):
        assert str(req.url) == "https://api.elevenlabs.io/v1/user/subscription"
        return httpx.Response(200, json={"character_limit": 100000, "character_count": 2500,
                                         "next_character_count_reset_unix": 1767225600})

    s = cliente(handler).saldo()
    assert s == Saldo(restante=97500, limite=100000, renova_em="2025-12-31T21:00:00-03:00")


def test_saldo_erros():
    with pytest.raises(ErroEleven) as e:
        cliente(lambda req: httpx.Response(401, json={})).saldo()
    assert e.value.codigo == "CHAVE_RECUSADA"
    with pytest.raises(ErroEleven) as e:
        cliente(lambda req: httpx.Response(500, json={})).saldo()
    assert (e.value.codigo, e.value.cobrado) == ("SALDO_INDISPONIVEL", "nao")
    with pytest.raises(ErroEleven) as e:
        cliente(lambda req: httpx.Response(200, json={"x": 1})).saldo()
    assert e.value.codigo == "SALDO_INDISPONIVEL"


def _item(id, texto, alinh=True, de=100, ate=137):
    d = {"history_item_id": id, "text": texto, "character_count_change_from": de, "character_count_change_to": ate}
    if alinh:
        d["alignments"] = {"alignment": ALINH, "normalized_alignment": ALINH}
    return d


def test_procurar():
    chamadas = []

    def handler(req):
        chamadas.append(req)
        if req.url.path == "/v1/history":
            return httpx.Response(200, json={"history": [
                _item("outro", "texto diferente"), _item("usado", "oi"),
                _item("semalinh", "oi", alinh=False), _item("bom", "oi")]})
        assert req.url.path == "/v1/history/bom/audio"
        return httpx.Response(200, content=b"AUDIO")

    f = cliente(handler).procurar("oi", "voz1", "eleven_v3", 1700000000, {"usado"})
    q = chamadas[0].url.params
    assert (q["voice_id"], q["model_id"], q["source"], q["date_after_unix"]) == ("voz1", "eleven_v3", "TTS", "1700000000")
    assert f == Fala(audio=b"AUDIO", alinhamento=ALINH, custo=37, historico_id="bom")
    from motor.narracao_texto import palavras
    assert [p["texto"] for p in palavras(f.alinhamento)] == ["a"]
    assert "AUDIO" not in repr(f)


def test_procurar_alinhamento_defeituoso_nao_serve():
    ruins = [None, {}, {"alignment": None}, {"alignment": {"characters": ["a"]}},
             {"alignment": {"characters": ["a"], "character_start_times_seconds": [0.0],
                            "character_end_times_seconds": []}}, ALINH]
    for r in ruins:
        item = _item("x", "oi")
        item["alignments"] = r
        h = lambda req, item=item: httpx.Response(200, json={"history": [item]})
        assert cliente(h).procurar("oi", "v", "m", 0, set()) is None


def test_procurar_sem_resultado():
    sem = lambda req: httpx.Response(200, json={"history": [_item("a", "oi", alinh=False)]})
    assert cliente(sem).procurar("oi", "v", "m", 0, set()) is None
    assert cliente(lambda req: httpx.Response(500, json={})).procurar("oi", "v", "m", 0, set()) is None


@pytest.mark.parametrize("st", [401, 403])
def test_procurar_sem_permissao_avisa_que_a_chave_foi_recusada(st):
    with pytest.raises(ErroEleven) as e:
        cliente(lambda req: httpx.Response(st, json={})).procurar("oi", "v", "m", 0, set())
    assert (e.value.codigo, e.value.cobrado) == ("CHAVE_RECUSADA", "nao") and e.value.__context__ is None


def test_procurar_com_limite_superior():
    pedidos = []

    def handler(req):
        pedidos.append(req)
        if req.url.path != "/v1/history":
            return httpx.Response(200, content=b"AUDIO")
        fora, dentro = _item("fora", "oi"), _item("dentro", "oi")
        fora["date_unix"], dentro["date_unix"] = 300, 150
        return httpx.Response(200, json={"history": [fora, dentro]})

    assert cliente(handler).procurar("oi", "v", "m", 100, set(), ate=200).historico_id == "dentro"
    assert pedidos[0].url.params["date_before_unix"] == "200"
    assert cliente(handler).procurar("oi", "v", "m", 100, set()).historico_id == "fora"
    assert "date_before_unix" not in pedidos[2].url.params


def test_chave_e_corpo_nunca_aparecem(caplog):
    vazamento = {"detail": {"message": f"chave {CHAVE} texto {TEXTO}"}}
    caplog.set_level(logging.DEBUG)
    for status in (400, 401, 403, 429, 500):
        c = cliente(lambda req, s=status: httpx.Response(s, json=vazamento))
        with pytest.raises(ErroEleven) as e:
            c.falar(TEXTO, "v", "m")
        for visto in (str(e.value), repr(e.value), e.value.mensagem, repr(e.value.__cause__)):
            assert CHAVE not in visto and "sentinela" not in visto
        assert CHAVE not in repr(c)

    def cai(req):
        raise httpx.ReadTimeout(f"{CHAVE} {TEXTO}")

    with pytest.raises(ErroEleven) as e:
        cliente(cai).falar(TEXTO, "v", "m")
    assert CHAVE not in str(e.value) and repr(e.value.__cause__) == "None"
    assert CHAVE not in caplog.text and "sentinela" not in caplog.text


def test_saldo_falha_de_rede_e_indisponivel_sem_cobranca():
    for exc in (httpx.ReadTimeout("x"), httpx.RemoteProtocolError("x"), httpx.ConnectError("x")):
        def handler(req, exc=exc):
            raise exc

        with pytest.raises(ErroEleven) as e:
            cliente(handler).saldo()
        assert (e.value.codigo, e.value.cobrado) == ("SALDO_INDISPONIVEL", "nao")


def test_erro_nao_guarda_a_requisicao_no_contexto():
    def cai(req):
        raise httpx.ReadTimeout(f"{CHAVE} {TEXTO}")

    c = cliente(cai)
    for chamada in (lambda: c.falar(TEXTO, "v", "m"), c.saldo):
        with pytest.raises(ErroEleven) as e:
            chamada()
        assert e.value.__context__ is None and e.value.__cause__ is None
    for st in (500, 200):
        h = lambda req, st=st: httpx.Response(st, json={})
        with pytest.raises(ErroEleven) as e:
            cliente(h).falar(TEXTO, "v", "m")
        assert e.value.__context__ is None
    h = lambda req: httpx.Response(200, content=b"nada")
    with pytest.raises(ErroEleven) as e:
        cliente(h).saldo()
    assert e.value.__context__ is None


def test_chave_com_espaco_e_aparada_e_invalida_nao_e_enviada():
    vistos = []

    def handler(req):
        vistos.append(req)
        return ok()

    Eleven(SecretStr(f"  {CHAVE}\n"), transporte=httpx.MockTransport(handler)).falar("oi", "v", "m")
    assert vistos[0].headers["xi-api-key"] == CHAVE
    for ruim in ("", "sk_á", "sk abc", "sk\nabc"):
        c = Eleven(SecretStr(ruim), transporte=httpx.MockTransport(handler))
        with pytest.raises(ErroEleven) as e:
            c.falar("oi", "v", "m")
        assert (e.value.codigo, e.value.cobrado) == ("CHAVE_RECUSADA", "nao")
        assert ruim.strip() == "" or ruim.strip() not in str(e.value)
    assert len(vistos) == 1


def test_404_e_entrada_invalida():
    c = cliente(lambda req: httpx.Response(404, json={}))
    with pytest.raises(ErroEleven) as e:
        c.falar("oi", "v", "m")
    assert (e.value.codigo, e.value.cobrado) == ("ENTRADA_INVALIDA", "nao")


def test_chave_nao_fica_em_variavel_local_dos_quadros():
    def cai(req):
        raise httpx.ReadTimeout("x")

    def sem_chave(erro):
        tb = erro.__traceback__
        while tb:
            if tb.tb_frame.f_code.co_filename.endswith("eleven.py"):
                for nome, v in tb.tb_frame.f_locals.items():
                    assert CHAVE not in (v if isinstance(v, str) else repr(v) if not isinstance(v, SecretStr) else ""), nome
            tb = tb.tb_next

    c = cliente(cai)
    for chamada in (lambda: c.falar("oi", "v", "m"), c.saldo, lambda: c._pedir("GET", "/x", 1.0)):
        with pytest.raises(ErroEleven) as e:
            chamada()
        sem_chave(e.value)
    with pytest.raises(ErroEleven) as e:
        cliente(lambda req: httpx.Response(500, json={})).falar("oi", "v", "m")
    sem_chave(e.value)


def test_conferir_voz_le_a_voz_na_conta():
    vistos = []

    def handler(req):
        vistos.append(req)
        return httpx.Response(200, json={"voice_id": "abc1234567890", "name": "x"})
    assert cliente(handler).conferir_voz("abc1234567890") is True
    assert str(vistos[0].url) == "https://api.elevenlabs.io/v1/voices/abc1234567890"
    assert vistos[0].method == "GET" and vistos[0].headers["xi-api-key"] == CHAVE


@pytest.mark.parametrize("status", [400, 404, 422])
def test_conferir_voz_que_nao_existe(status):
    assert cliente(lambda req: httpx.Response(status, json={"detail": "voice_not_found"})).conferir_voz(
        "abc1234567890") is False


@pytest.mark.parametrize("status,codigo", [(401, "CHAVE_RECUSADA"), (403, "CHAVE_RECUSADA"), (500, "VOZ_OCUPADA"),
                                           (429, "VOZ_OCUPADA")])
def test_conferir_voz_erro_nunca_diz_que_cobrou(status, codigo):
    with pytest.raises(ErroEleven) as e:
        cliente(lambda req: httpx.Response(status, json={})).conferir_voz("abc1234567890")
    assert (e.value.codigo, e.value.cobrado) == (codigo, "nao")


def test_conferir_voz_sem_rede_e_ocupada():
    def handler(req):
        raise httpx.ReadTimeout("x")
    with pytest.raises(ErroEleven) as e:
        cliente(handler).conferir_voz("abc1234567890")
    assert (e.value.codigo, e.value.cobrado) == ("VOZ_OCUPADA", "nao")


def test_conferir_voz_com_id_estranho_nem_pergunta():
    assert cliente(lambda req: pytest.fail("não devia pedir")).conferir_voz("../user") is False
