"""Peças da tela Criar voz: estado de cada linha, catálogo para a tela e o HTML."""
import json
import wave

from studio_api import historico
from studio_api.painel.cliente_ativo import ClienteAtivo
from studio_api.painel.voz import catalogo_para_tela, corpo_criar_voz, estado_da_fala, fala_do_estudio


def _wav(destino):
    with wave.open(str(destino), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x10" * 8000)


def _job(tmp_path, origem="painel", capacidade="falar", fala=None):
    pasta = tmp_path / "trabalho" / "j_20261212_100000_0001"
    (pasta / "saida").mkdir(parents=True)
    (pasta / "job.json").write_text(json.dumps({"origem": origem, "capacidade": capacidade}))
    if fala is not None:
        _wav(pasta / "saida" / "fala.wav")
        (pasta / "saida" / "fala.json").write_text(json.dumps(fala))
    return pasta


def test_fala_do_estudio(tmp_path):
    assert fala_do_estudio(_job(tmp_path)) is True
    assert fala_do_estudio(_job(tmp_path / "b", origem="api")) is False
    assert fala_do_estudio(_job(tmp_path / "c", capacidade="listar-vozes")) is False


def test_estado_na_fila_erro_e_pronta(tmp_path):
    pasta = _job(tmp_path, fala={"arquivo": "fala.wav", "duracao_s": 1.0, "semente": 42,
                                 "avisos": ["[risada] ainda não foi liberado (laboratório); saiu do texto"]})
    jid = pasta.name
    assert estado_da_fala(jid, {"status": "na_fila", "posicao": 2}, pasta)["posicao"] == 2
    erro = estado_da_fala(jid, {"status": "erro", "erro": {"codigo": "X", "mensagem": "voz sumiu"}}, pasta)
    assert erro["estado"] == "erro" and erro["mensagem"] == "voz sumiu"
    pronta = estado_da_fala(jid, {"status": "concluido"}, pasta)
    assert pronta["url"] == f"/painel/voz/saida/{jid}/fala.wav" and pronta["baixar"].endswith("?baixar=1")
    assert len(pronta["picos"]) == 120 and pronta["semente"] == 42 and pronta["avisos"]
    assert pronta["preferida"] is False and pronta["guardado"] is False
    historico.marcar(pasta, preferida=True)
    assert estado_da_fala(jid, {"status": "concluido"}, pasta)["preferida"] is True


def test_concluido_sem_audio_vira_erro(tmp_path):
    pasta = _job(tmp_path)
    (pasta / "saida" / "fala.json").write_text(json.dumps({"arquivo": "../fora.wav"}))
    assert estado_da_fala(pasta.name, {"status": "concluido"}, pasta)["estado"] == "erro"


def test_catalogo_para_tela():
    dados = {"vozes": [{"nome": "Cubo Ryan", "tipo": "cloned", "descricao": "masculina"},
                       {"nome": "Helena", "tipo": "omnivoice", "descricao": "Voz desenhada (OmniVoice): female",
                        "amostra": "amostras/compartilhadas/helena/v1.wav"},
                       {"nome": "Bruno", "tipo": "omnivoice", "amostra": "amostras/../x.wav"}, "lixo"],
             "tags": {"sons": []}}
    c = catalogo_para_tela(dados)
    assert [v["nome"] for v in c["vozes"]] == ["Bruno", "Helena", "Cubo Ryan"]
    assert c["vozes"][1]["tocar"] == "/painel/amostra/compartilhadas/helena/v1.wav"
    assert "tocar" not in c["vozes"][0] and c["vozes"][2]["motor"] == "voicebox"
    assert c["tags"] == {"sons": []}


def test_corpo_tem_as_pecas_da_tela():
    html = corpo_criar_voz(ClienteAtivo("orna", "Orna <x>", "var(--cli-1)"), "Helena", "c" * 64)
    for parte in ['id="estudio-voz"', 'data-cliente="orna"', 'data-max-vozes="4"', 'data-max-caracteres="2500"',
                  'data-voz-inicial="Helena"', 'id="voz-paleta"', 'id="voz-espelho"', 'id="voz-texto"',
                  'id="voz-menu"', 'id="voz-gerar"', 'id="voz-linhas"', 'id="voz-vel"', 'id="voz-estilo"',
                  'id="voz-pron"', 'id="voz-lista"', 'maxlength="2500"', 'data-csrf="' + "c" * 64]:
        assert parte in html, parte
    assert "Orna &lt;x&gt;" in html
    assert '<option value="natural">Natural</option>' in html            # só o Natural ligado
    for estilo in ("locutor", "conversa"):
        assert f'<option value="{estilo}" disabled title="aguardando aprovação de ouvido">' in html, estilo
    todos = corpo_criar_voz(ClienteAtivo(None, "Todos os clientes", "x"), "", "c" * 64)
    assert 'data-cliente=""' in todos and "Escolha um cliente" in todos
