"""falar com tags no roteiro: pausa vira trechos emendados com silêncio, pronúncia pontual, sons só OmniVoice
liberados; nenhuma tag chega crua ao modelo."""
import json
import wave

import pytest

from motor.base import ErroDeJob, Job
from motor.voz import MotorVoz


def _job(tmp_path, parametros):
    pasta = tmp_path / "trabalho" / "j1"
    (pasta / "saida").mkdir(parents=True, exist_ok=True)
    return Job(id="j1", capacidade="falar", entradas=[], parametros=parametros, pasta=pasta)


def _progresso(fracao, etapa=""):
    pass


def _meta(job):
    return json.loads((job.saida / "fala.json").read_text(encoding="utf-8"))


def _quadros(arquivo):
    with wave.open(str(arquivo), "rb") as w:
        return w.getnframes()


@pytest.fixture
def motor_t(cliente_falso, desenhista_falso, tmp_path):
    return MotorVoz(cliente_falso, timeout_s=30, intervalo_s=0.01, desenhista=desenhista_falso,
                    pronuncia_dir=tmp_path / "pronuncia", sons_liberados=frozenset({"risada"}))


def test_omnivoice_com_pausa_gera_trechos_e_emenda(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Oi, tudo bem? [pausa] Agora vamos."})
    saidas = motor_t.processar(job, _progresso)
    assert [f["texto"] for f in desenhista_falso.falas] == ["Oi, tudo bem?", "Agora vamos."]
    assert [f["semente"] for f in desenhista_falso.falas] == [0, 0]
    assert saidas == [job.saida / "fala.wav", job.saida / "fala.json"]
    assert _quadros(saidas[0]) == 4800 + 6400 + 4800  # 0,3 s + 0,4 s de silêncio + 0,3 s (16 kHz)
    assert not list(job.saida.glob("fala.parte-*"))
    meta = _meta(job)
    assert meta["texto_falado"] == "Oi, tudo bem?\nAgora vamos."
    assert meta["tags"] == {"pausas": [0.4], "sons": [], "pronuncias": 0}


def test_pronuncia_pontual(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "A {SGT|ésse gê tê} chegou"})
    motor_t.processar(job, _progresso)
    assert desenhista_falso.falas[0]["texto"] == "A ésse gê tê chegou."
    assert {"termo": "SGT", "falado": "ésse gê tê"} in _meta(job)["substituicoes"]


def test_som_liberado_vira_tag_do_omnivoice(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Eu ri [risada] muito"})
    motor_t.processar(job, _progresso)
    assert desenhista_falso.falas[0]["texto"] == "Eu ri [laughter] muito."
    assert _meta(job)["tags"]["sons"] == ["risada"]


def test_som_nao_liberado_sai_com_aviso(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Ah [suspiro] bom"})
    motor_t.processar(job, _progresso)
    assert desenhista_falso.falas[0]["texto"] == "Ah bom."
    assert "[suspiro] ainda não foi liberado (laboratório); saiu do texto" in _meta(job)["avisos"]


def test_sem_normalizar_as_tags_tambem_saem(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "A {SGT|ésse gê tê} [pausa] B", "normalizar": False})
    motor_t.processar(job, _progresso)
    assert [f["texto"] for f in desenhista_falso.falas] == ["A ésse gê tê", "B"]


def test_so_tags_sem_texto_e_erro(motor_t, desenhista_falso, tmp_path):
    with pytest.raises(ErroDeJob) as erro:
        motor_t.processar(_job(tmp_path, {"voz": "Cubo Doce 1", "texto": "[pausa] [risada]"}), _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA" and desenhista_falso.falas == []


def test_sem_tags_continua_um_pedido_so(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Live às 15h!"})
    motor_t.processar(job, _progresso)
    assert [f["texto"] for f in desenhista_falso.falas] == ["Laive às quinze horas!"]
    assert "tags" not in _meta(job)


def test_voicebox_tira_som_e_emocao_mas_faz_a_pausa(motor_t, cliente_falso, tmp_path):
    job = _job(tmp_path, {"voz": "David", "texto": "[animado]Oi[/animado] [risada] tudo [pausa longa] certo"})
    saidas = motor_t.processar(job, _progresso)
    assert [p["text"] for p in cliente_falso.pedidos] == ["Oi tudo.", "Certo."]
    assert _quadros(saidas[0]) == 4800 + 16000 + 4800
    meta = _meta(job)
    assert meta["geracoes"] == ["g-1", "g-2"] and meta["geracao_id"] == "g-2"
    assert "[risada] só funciona nas vozes OmniVoice; saiu do texto" in meta["avisos"]
    assert "[animado] ainda não está disponível; o trecho saiu com a voz normal" in meta["avisos"]
    assert not list(job.saida.glob("fala.parte-*"))


@pytest.mark.parametrize("voz", ["David", "Cubo Doce 1"])
def test_tag_desconhecida_nunca_chega_ao_modelo(motor_t, cliente_falso, desenhista_falso, tmp_path, voz):
    job = _job(tmp_path, {"voz": voz, "texto": "Olá [xyz] mundo [/pausa] fim", "normalizar": False})
    motor_t.processar(job, _progresso)
    enviados = [p["text"] for p in cliente_falso.pedidos] + [f["texto"] for f in desenhista_falso.falas]
    assert enviados == ["Olá mundo fim"]
    assert "tag desconhecida [xyz] saiu do texto" in _meta(job)["avisos"]


def test_voicebox_sem_tags_continua_igual(motor_t, cliente_falso, tmp_path):
    job = _job(tmp_path, {"voz": "David", "texto": "Gere leads em SP"})
    motor_t.processar(job, _progresso)
    assert [p["text"] for p in cliente_falso.pedidos] == ["Gere lides em São Paulo."]
    meta = _meta(job)
    assert meta["geracao_id"] == "g-1" and "geracoes" not in meta and meta["duracao_s"] == 0.3


def test_listar_vozes_traz_as_tags_e_os_sons_ligados(motor_t, tmp_path):
    job = Job(id="j2", capacidade="listar-vozes", entradas=[], parametros={}, pasta=tmp_path / "trabalho" / "j2")
    (job.pasta / "saida").mkdir(parents=True)
    tags = json.loads(motor_t.processar(job, _progresso)[0].read_text(encoding="utf-8"))["tags"]
    assert {"tag": "risada", "nome": "risada", "omnivoice": "[laughter]", "liberado": True} in tags["sons"]
    assert {"tag": "hmm", "nome": "desagrado", "omnivoice": "[dissatisfaction-hnn]", "liberado": False} in tags["sons"]
    assert tags["pronuncia"] == "{termo|pronúncia}"


def test_motor_padrao_liga_os_cinco_sons(motor, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Nossa [ôh!] que bom [ãh?] e [hmm] enfim [suspiro] tchau"})
    motor.processar(job, _progresso)
    assert desenhista_falso.falas[0]["texto"] == (
        "Nossa [surprise-oh] que bom [question-ah] e [dissatisfaction-hnn] enfim [sigh] tchau.")
    assert _meta(job)["tags"]["sons"] == ["surpresa", "pergunta", "desagrado", "suspiro"]


def test_manifest_explica_as_tags(motor_t):
    falar = next(c for c in motor_t.capacidades if c.nome == "falar")
    descricao = falar.parametros["properties"]["texto"]["description"]
    assert "[pausa]" in descricao and "[ôh!]" in descricao and "meio da frase" in descricao


# ---- revisão da parte C (12/12/2026) ---------------------------------------------------------------------------

def _atempo_falso(chamadas):
    """Encolhe o WAV como o atempo faria (quadros / velocidade), sem ffmpeg."""
    def atempo(wav, velocidade):
        with wave.open(str(wav), "rb") as w:
            params, quadros = w.getparams(), w.readframes(w.getnframes())
        largura = params.sampwidth * params.nchannels
        n = round(len(quadros) / largura / velocidade)
        with wave.open(str(wav), "wb") as w:
            w.setparams(params)
            w.writeframes(quadros[:n * largura])
        chamadas.append((wav.name, velocidade))
    return atempo


def test_voicebox_pausa_nao_encolhe_com_a_velocidade(motor_t, cliente_falso, tmp_path, monkeypatch):
    """M2: a 1,3× a [pausa] continua com 0,4 s (a velocidade vale só para a fala de cada trecho)."""
    from motor import voz as modulo
    chamadas = []
    monkeypatch.setattr(modulo, "_atempo", _atempo_falso(chamadas))
    monkeypatch.setattr(modulo, "_duracao", lambda audio: 1.0)
    job = _job(tmp_path, {"voz": "David", "texto": "Olá [pausa] mundo", "velocidade": 1.3})
    saidas = motor_t.processar(job, _progresso)
    assert _quadros(saidas[0]) == 2 * round(4800 / 1.3) + 6400
    assert [v for _, v in chamadas] == [1.3, 1.3]
    assert _meta(job)["velocidade"] == 1.3


def test_voicebox_sem_pausa_ajusta_a_velocidade_uma_vez(motor_t, cliente_falso, tmp_path, monkeypatch):
    from motor import voz as modulo
    chamadas = []
    monkeypatch.setattr(modulo, "_atempo", _atempo_falso(chamadas))
    monkeypatch.setattr(modulo, "_duracao", lambda audio: 1.0)
    job = _job(tmp_path, {"voz": "David", "texto": "Olá mundo", "velocidade": 1.3})
    saidas = motor_t.processar(job, _progresso)
    assert chamadas == [("fala.wav", 1.3)] and _quadros(saidas[0]) == round(4800 / 1.3)


@pytest.mark.parametrize("voz", ["David", "Cubo Doce 1"])
def test_roteiro_com_mais_de_30_trechos_e_recusado(motor_t, cliente_falso, desenhista_falso, tmp_path, voz):
    """I1: teto de 30 trechos por roteiro."""
    texto = " [pausa] ".join(f"Frase {i}" for i in range(31))
    with pytest.raises(ErroDeJob) as erro:
        motor_t.processar(_job(tmp_path, {"voz": voz, "texto": texto}), _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA"
    assert "31 trechos" in str(erro.value) and "máximo 30" in str(erro.value)
    assert cliente_falso.pedidos == [] and desenhista_falso.falas == []


def test_roteiro_com_30_trechos_passa(motor_t, desenhista_falso, tmp_path, monkeypatch):
    from motor import voz as modulo
    monkeypatch.setattr(modulo, "_duracao", lambda audio: 1.0)
    texto = " [pausa] ".join(f"Frase {i}" for i in range(30))
    motor_t.processar(_job(tmp_path, {"voz": "Cubo Doce 1", "texto": texto, "normalizar": False}), _progresso)
    assert len(desenhista_falso.falas) == 30


def test_pausas_seguidas_somam_no_audio(motor_t, desenhista_falso, tmp_path):
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Oi [pausa][pausa] tchau"})
    saidas = motor_t.processar(job, _progresso)
    assert _quadros(saidas[0]) == 4800 + 12800 + 4800
    assert _meta(job)["tags"]["pausas"] == [0.8]


def test_trecho_so_com_som_nao_vai_ao_modelo(motor_t, desenhista_falso, tmp_path):
    """M3: "[pausa] [risada] [pausa]" não manda "[laughter]" sozinho ao OmniVoice."""
    job = _job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Oi. [pausa] [risada] [pausa] Tchau."})
    motor_t.processar(job, _progresso)
    assert [f["texto"] for f in desenhista_falso.falas] == ["Oi.", "Tchau."]
    meta = _meta(job)
    assert meta["tags"] == {"pausas": [0.8], "sons": [], "pronuncias": 0}
    assert any(a.startswith("[risada] sozinho") for a in meta["avisos"])


def test_dicionario_com_colchete_nao_vaza(motor_t, desenhista_falso, tmp_path, monkeypatch):
    """C2: a limpeza final roda depois da normalização (um dicionário com colchete também não passa)."""
    from motor import voz as modulo
    real = modulo.normalizar_texto

    def normalizar(texto, dicionario):
        resultado = real(texto, dicionario)
        resultado.texto = resultado.texto.replace("mundo", "[mundo]")
        return resultado
    monkeypatch.setattr(modulo, "normalizar_texto", normalizar)
    motor_t.processar(_job(tmp_path, {"voz": "Cubo Doce 1", "texto": "Olá [risada] mundo"}), _progresso)
    assert desenhista_falso.falas[0]["texto"] == "Olá [laughter] mundo."
