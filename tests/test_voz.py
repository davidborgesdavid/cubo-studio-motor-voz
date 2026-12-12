"""Testes do adaptador motor-voz com o Voicebox falso."""
import json
import shutil
import wave
from pathlib import Path

import httpx
import pytest

from motor.base import ErroDeJob, Job, JobCancelado
from motor.vigia_voicebox import VigiaVoicebox
from motor.voicebox import ClienteVoicebox, ErroVoicebox, ModeloBaixando, VoiceboxIndisponivel
from motor.voz import MotorVoz
from tests.falso import escrever_wav


def _job(tmp_path, capacidade, parametros, entradas=()):
    pasta = tmp_path / "trabalho" / "j1"
    (pasta / "saida").mkdir(parents=True, exist_ok=True)
    return Job(id="j1", capacidade=capacidade, entradas=list(entradas), parametros=parametros, pasta=pasta)


def _progresso(fracao, etapa=""):
    pass


def _codigo(motor, job):
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(job, _progresso)
    return erro.value.codigo


# ---- manifest ------------------------------------------------------------------------------------------------

def test_capacidades_e_faixas(motor):
    caps = {c.nome: c for c in motor.capacidades}
    assert set(caps) == {"falar", "clonar-voz", "listar-vozes", "desenhar-voz", "pronuncia", "gerenciar-voz",
                         "amostra-voz"}
    assert caps["desenhar-voz"].pesada and caps["desenhar-voz"].parametros["required"] == ["descricao"]
    assert caps["falar"].pesada and caps["falar"].vram_mb > 0
    assert caps["clonar-voz"].pesada and caps["clonar-voz"].vram_mb > 0
    assert not caps["listar-vozes"].pesada and caps["listar-vozes"].vram_mb == 0
    assert caps["clonar-voz"].parametros["required"] == ["consentimento"]  # nome ou versao_de
    assert caps["falar"].parametros["properties"]["idioma"]["default"] == "pt"


# ---- listar-vozes --------------------------------------------------------------------------------------------

def test_listar_vozes(motor, tmp_path):
    job = _job(tmp_path, "listar-vozes", {"cliente": "ornamentare"})
    saidas = motor.processar(job, _progresso)
    assert saidas == [job.saida / "vozes.json"]
    vozes = json.loads(saidas[0].read_text(encoding="utf-8"))["vozes"]
    assert vozes == [{"id": "p-david", "nome": "David", "idioma": "pt", "tipo": "cloned",
                      "modelo_padrao": "chatterbox", "amostras": 1, "descricao": None, "cliente": "compartilhadas"},
                     {"id": "Cubo Doce 1", "nome": "Cubo Doce 1", "idioma": "pt", "tipo": "omnivoice",
                      "modelo_padrao": "omnivoice", "amostras": 1, "descricao": "doce", "cliente": "compartilhadas",
                      "origem": "desenhada", "ativa": "v1", "versoes": 1},
                     {"id": "Voz Orna", "nome": "Voz Orna", "idioma": "pt", "tipo": "omnivoice",
                      "modelo_padrao": "omnivoice", "amostras": 1, "descricao": "da loja", "cliente": "ornamentare",
                      "origem": "clonada", "ativa": "v1", "versoes": 1}]


def test_listar_vozes_sem_cliente_so_compartilhadas(motor, tmp_path):
    saidas = motor.processar(_job(tmp_path, "listar-vozes", {}), _progresso)
    assert [v["nome"] for v in json.loads(saidas[0].read_text(encoding="utf-8"))["vozes"]] == ["David", "Cubo Doce 1"]


@pytest.mark.parametrize("cliente,esperadas", [
    ("ornamentare", ["David", "Cubo Doce 1", "Voz Orna"]),
    ("prospecta", ["David", "Cubo Doce 1"]),  # a da Ornamentare some; as compartilhadas ficam
])
def test_listar_vozes_por_cliente(motor, tmp_path, cliente, esperadas):
    saidas = motor.processar(_job(tmp_path, "listar-vozes", {"cliente": cliente}), _progresso)
    assert [v["nome"] for v in json.loads(saidas[0].read_text(encoding="utf-8"))["vozes"]] == esperadas


def test_falar_recusa_voz_de_outro_cliente(motor, desenhista_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "Voz Orna", "texto": "oi", "cliente": "prospecta"})
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(job, _progresso)
    assert erro.value.codigo == "VOZ_NAO_ENCONTRADA" and desenhista_falso.falas == []


def test_falar_voz_do_cliente(motor, desenhista_falso, tmp_path):
    motor.processar(_job(tmp_path, "falar", {"voz": "Voz Orna", "texto": "oi", "cliente": "ornamentare"}), _progresso)
    fala = desenhista_falso.falas[0]
    # o motor manda a identidade exata (grupo/slug) e o cliente: o desenhista confere de novo
    assert (fala["voz"], fala["voz_id"], fala["cliente"]) == ("Voz Orna", "ornamentare/voz-orna", "ornamentare")


@pytest.mark.parametrize("cliente", [None, "prospecta"])
def test_falar_voz_com_dono_recusada_como_inexistente(motor, desenhista_falso, tmp_path, cliente):
    """Sem cliente (ou com outro), a voz com dono some: mesma mensagem de voz inexistente (não confirma que existe)."""
    extra = {"cliente": cliente} if cliente else {}

    def mensagem(voz):
        with pytest.raises(ErroDeJob) as erro:
            motor.processar(_job(tmp_path, "falar", {"voz": voz, "texto": "oi"} | extra), _progresso)
        assert erro.value.codigo == "VOZ_NAO_ENCONTRADA"
        return erro.value.mensagem.replace(voz, "<voz>")

    assert mensagem("Voz Orna") == mensagem("Ninguém")
    assert desenhista_falso.falas == []


def test_falar_voz_compartilhada_sem_cliente(motor, desenhista_falso, tmp_path):
    motor.processar(_job(tmp_path, "falar", {"voz": "Cubo Doce 1", "texto": "oi"}), _progresso)
    assert desenhista_falso.falas[0]["voz"] == "Cubo Doce 1"


@pytest.mark.parametrize("cliente", ["Ornamentare", "../x", "", "ornamentare" + chr(10), 7])
def test_cliente_invalido(motor, tmp_path, cliente):
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(_job(tmp_path, "listar-vozes", {"cliente": cliente}), _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA"


def test_listar_vozes_com_desenhista_fora(motor, desenhista_falso, tmp_path):
    from motor.desenhista import DesenhistaIndisponivel
    desenhista_falso.erro = DesenhistaIndisponivel("ConnectError")
    saidas = motor.processar(_job(tmp_path, "listar-vozes", {}), _progresso)
    dados = json.loads(saidas[0].read_text(encoding="utf-8"))
    assert [v["nome"] for v in dados["vozes"]] == ["David"] and "OmniVoice" in dados["aviso"]


# ---- falar ---------------------------------------------------------------------------------------------------

def test_falar_wav(motor, cliente_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "david", "texto": "  Olá, mundo.  "})
    saidas = motor.processar(job, _progresso)
    assert [s.name for s in saidas] == ["fala.wav", "fala.json"]
    with wave.open(str(saidas[0])) as w:
        assert w.getnframes() > 0
    pedido = cliente_falso.pedidos[0]
    assert pedido == {"profile_id": "p-david", "text": "Olá, mundo.", "language": "pt", "engine": None}
    meta = json.loads(saidas[1].read_text(encoding="utf-8"))
    assert meta["modelo"] == "chatterbox" and meta["idioma"] == "pt" and meta["arquivo"] == "fala.wav"


def test_falar_por_id_com_opcoes(motor, cliente_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "p-david", "texto": "Oi", "modelo": "qwen", "tamanho_modelo": "0.6B",
                                   "semente": 7, "instrucao": "animado", "idioma": "en"})
    motor.processar(job, _progresso)
    assert cliente_falso.pedidos[0] == {"profile_id": "p-david", "text": "Oi", "language": "en", "engine": "qwen",
                                        "model_size": "0.6B", "seed": 7, "instruct": "animado"}


def test_falar_texto_de_arquivo_txt(motor, cliente_falso, tmp_path):
    txt = tmp_path / "roteiro.txt"
    txt.write_text("Texto do roteiro.\n", encoding="utf-8")
    job = _job(tmp_path, "falar", {"voz": "David"}, [txt])
    motor.processar(job, _progresso)
    assert cliente_falso.pedidos[0]["text"] == "Texto do roteiro."


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="sem ffmpeg")
def test_falar_mp3(motor, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Oi", "formato": "mp3"})
    saidas = motor.processar(job, _progresso)
    assert [s.name for s in saidas] == ["fala.mp3", "fala.json"]
    assert saidas[0].stat().st_size > 0
    assert not (job.saida / "fala.wav").exists()


def _duracao(wav_path):
    with wave.open(str(wav_path), "rb") as w:
        return w.getnframes() / w.getframerate()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="sem ffmpeg")
def test_falar_voicebox_com_velocidade_acelera_o_audio(motor, tmp_path):
    base = _job(tmp_path / "a", "falar", {"voz": "David", "texto": "Oi"})
    normal = _duracao(motor.processar(base, _progresso)[0])
    job = _job(tmp_path / "b", "falar", {"voz": "David", "texto": "Oi", "velocidade": 1.25})
    saidas = motor.processar(job, _progresso)
    assert abs(_duracao(saidas[0]) - normal / 1.25) < 0.03
    assert json.loads(saidas[1].read_text(encoding="utf-8"))["velocidade"] == 1.25


def test_falar_voicebox_velocidade_1_nao_chama_o_ffmpeg(motor, tmp_path, monkeypatch):
    import motor.voz as modulo
    monkeypatch.setattr(modulo, "_atempo", lambda *a: pytest.fail("não devia chamar o atempo"))
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Oi", "velocidade": 1.0})
    saidas = motor.processar(job, _progresso)
    assert json.loads(saidas[1].read_text(encoding="utf-8"))["velocidade"] is None


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="sem ffmpeg/ffprobe")
def test_falar_voicebox_velocidade_duracao_e_a_do_arquivo_final(motor, cliente_falso, tmp_path, monkeypatch):
    gerar = cliente_falso.gerar

    def gerar_com_duracao_errada(pedido):
        g = gerar(pedido)
        cliente_falso.geracoes[g["id"]]["duration"] = 9.9  # o Voicebox mede antes do atempo
        return g

    monkeypatch.setattr(cliente_falso, "gerar", gerar_com_duracao_errada)
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Oi", "velocidade": 1.25, "formato": "mp3"})
    saidas = motor.processar(job, _progresso)
    assert saidas[0].name == "fala.mp3"
    duracao = json.loads(saidas[1].read_text(encoding="utf-8"))["duracao_s"]
    # medida do mp3 final, não 9.9 / 1.25; o mp3 soma o atraso/preenchimento do codificador (~50-80 ms no ffmpeg do
    # Debian, medido no laboratório em 12/12/2026)
    assert abs(duracao - 0.3 / 1.25) < 0.12


def test_atempo_nao_deixa_temporario_se_o_ffmpeg_nao_rodar(tmp_path, monkeypatch):
    import motor.voz as modulo
    wav = tmp_path / "fala.wav"
    escrever_wav(wav)
    tmp = tmp_path / "fala.vel.wav"

    def run_quebrado(cmd, **kw):
        tmp.write_bytes(b"meio arquivo")
        raise OSError("sem permissão")

    monkeypatch.setattr(modulo.shutil, "which", lambda nome: "ffmpeg")
    monkeypatch.setattr(modulo.subprocess, "run", run_quebrado)
    with pytest.raises(OSError):
        modulo._atempo(wav, 1.25)
    assert not tmp.exists()
    assert wav.exists()


@pytest.mark.parametrize("parametros", [
    {"texto": "Oi"},                                    # sem voz
    {"voz": "David"},                                   # sem texto nem .txt
    {"voz": "David", "texto": "   "},                   # texto vazio
    {"voz": "David", "texto": "Oi", "idioma": "xx"},
    {"voz": "David", "texto": "Oi", "modelo": "gpt"},
    {"voz": "David", "texto": "Oi", "formato": "ogg"},
    {"voz": "David", "texto": "Oi", "semente": -1},
    {"voz": "David", "texto": "x" * 50001},
])
def test_falar_parametros_invalidos(motor, cliente_falso, tmp_path, parametros):
    assert _codigo(motor, _job(tmp_path, "falar", parametros)) == "ENTRADA_INVALIDA"
    assert "gerar" not in cliente_falso.chamadas


def test_falar_voz_inexistente(motor, tmp_path):
    assert _codigo(motor, _job(tmp_path, "falar", {"voz": "Fulano", "texto": "Oi"})) == "VOZ_NAO_ENCONTRADA"


def test_falar_geracao_falhou_vira_falha_ferramenta(motor, cliente_falso, tmp_path):
    cliente_falso.estado_final = "failed"
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(_job(tmp_path, "falar", {"voz": "David", "texto": "Oi"}), _progresso)
    assert erro.value.codigo == "FALHA_FERRAMENTA"
    assert "CUDA out of memory" in erro.value.mensagem


@pytest.mark.parametrize(("excecao", "codigo"), [
    (VoiceboxIndisponivel("ConnectError"), "VOICEBOX_INDISPONIVEL"),
    (ErroVoicebox(500, "boom"), "FALHA_FERRAMENTA"),
    (ErroVoicebox(400, "Engine 'kokoro' does not support cloned voice profiles"), "ENTRADA_INVALIDA"),
])
def test_erros_do_voicebox_viram_codigos(motor, cliente_falso, tmp_path, excecao, codigo):
    cliente_falso.erro = excecao
    assert _codigo(motor, _job(tmp_path, "falar", {"voz": "David", "texto": "Oi"})) == codigo


def test_carregar_confere_o_voicebox(motor, cliente_falso):
    motor.carregar()
    assert cliente_falso.chamadas == ["saude"]
    cliente_falso.erro = VoiceboxIndisponivel("recusado")
    with pytest.raises(ErroDeJob) as erro:
        motor.carregar()
    assert erro.value.codigo == "VOICEBOX_INDISPONIVEL"


def test_falar_tempo_esgotado_cancela(cliente_falso, tmp_path):
    relogio = iter(range(0, 10000, 10))
    motor = MotorVoz(cliente_falso, timeout_s=25, intervalo_s=0, dormir=lambda s: None,
                     relogio=lambda: next(relogio))
    cliente_falso.consultas_ate_concluir = 10**6
    assert _codigo(motor, _job(tmp_path, "falar", {"voz": "David", "texto": "Oi"})) == "TEMPO_ESGOTADO"
    assert cliente_falso.canceladas == ["g-1"]


def test_job_cancelado_pela_central_cancela_no_voicebox(motor, cliente_falso, tmp_path):
    cliente_falso.consultas_ate_concluir = 10**6

    def progresso(fracao, etapa=""):
        if etapa == "gerando fala":
            raise JobCancelado()

    with pytest.raises(JobCancelado):
        motor.processar(_job(tmp_path, "falar", {"voz": "David", "texto": "Oi"}), progresso)
    assert cliente_falso.canceladas == ["g-1"]


# ---- clonar-voz ----------------------------------------------------------------------------------------------

@pytest.fixture
def amostra(tmp_path):
    caminho = tmp_path / "minha-voz.wav"
    escrever_wav(caminho, segundos=0.5)
    return caminho


@pytest.mark.parametrize("consentimento", [None, False, "true", 1])
def test_clonar_sem_consentimento_recusa_sem_chamar_o_voicebox(motor, cliente_falso, tmp_path, amostra,
                                                               consentimento):
    parametros = {"nome": "Eu"}
    if consentimento is not None:
        parametros["consentimento"] = consentimento
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(_job(tmp_path, "clonar-voz", parametros, [amostra]), _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA"
    assert "consentimento" in erro.value.mensagem
    assert cliente_falso.chamadas == []


def test_clonar_com_transcricao(motor, cliente_falso, tmp_path, amostra):
    job = _job(tmp_path, "clonar-voz", {"nome": "Eu", "consentimento": True, "transcricao": "Olá, sou eu.",
                                        "modelo_padrao": "chatterbox"}, [amostra])
    saidas = motor.processar(job, _progresso)
    assert saidas == [job.saida / "voz.json"]
    voz = json.loads(saidas[0].read_text(encoding="utf-8"))
    assert voz["nome"] == "Eu" and voz["idioma"] == "pt" and voz["perfil_criado"] is True
    assert voz["modelo_padrao"] == "chatterbox"
    assert voz["consentimento"]["declarado"] is True
    assert "transcrever" not in cliente_falso.chamadas
    perfil = cliente_falso.perfis[voz["id"]]
    assert "Consentimento declarado" in perfil["description"]
    assert cliente_falso.amostras == [(voz["id"], "minha-voz.wav", "Olá, sou eu.")]


def test_clonar_transcreve_e_espera_whisper_baixar(cliente_falso, tmp_path, amostra):
    motor = MotorVoz(cliente_falso, timeout_s=60, intervalo_s=0, dormir=lambda s: None)
    cliente_falso.baixando_whisper = 2
    job = _job(tmp_path, "clonar-voz", {"nome": "Eu", "consentimento": True}, [amostra])
    voz = json.loads(motor.processar(job, _progresso)[0].read_text(encoding="utf-8"))
    assert voz["amostra"]["transcricao"] == "Olá, esta é a minha voz."
    assert cliente_falso.chamadas.count("transcrever") == 3


def _baixando(status="downloading", erro=None):
    return {"downloads": [{"model_name": "whisper-base", "status": status, "error": erro}], "generations": []}


def test_clonar_transcreve_com_whisper_turbo_por_padrao(motor, cliente_falso, tmp_path, amostra):
    job = _job(tmp_path, "clonar-voz", {"nome": "Eu", "consentimento": True}, [amostra])
    motor.processar(job, _progresso)
    assert cliente_falso.whisper_usado == "turbo"


def test_clonar_nao_chama_transcribe_enquanto_whisper_carrega(cliente_falso, tmp_path, amostra):
    # Chamar /transcribe com a carga do 202 ainda rodando abre uma 2a carga paralela (pesos no device meta).
    motor = MotorVoz(cliente_falso, timeout_s=60, intervalo_s=0, dormir=lambda s: None)
    cliente_falso.baixando_whisper = 1
    cliente_falso.sequencia_tarefas = [_baixando(), _baixando(), {"downloads": [], "generations": []}]
    job = _job(tmp_path, "clonar-voz", {"nome": "Eu", "consentimento": True}, [amostra])
    motor.processar(job, _progresso)
    chamadas = [c for c in cliente_falso.chamadas if c in ("transcrever", "tarefas_ativas")]
    assert chamadas == ["transcrever", "tarefas_ativas", "tarefas_ativas", "tarefas_ativas", "transcrever"]


def test_clonar_falha_se_download_do_whisper_falhar(cliente_falso, tmp_path, amostra):
    motor = MotorVoz(cliente_falso, timeout_s=60, intervalo_s=0, dormir=lambda s: None)
    cliente_falso.baixando_whisper = 1
    cliente_falso.sequencia_tarefas = [_baixando("error", "disk full")]
    job = _job(tmp_path, "clonar-voz", {"nome": "Eu", "consentimento": True}, [amostra])
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(job, _progresso)
    assert erro.value.codigo == "FALHA_FERRAMENTA" and "disk full" in erro.value.mensagem
    assert cliente_falso.chamadas.count("transcrever") == 1


def test_clonar_descarrega_whisper_quebrado_e_tenta_de_novo(cliente_falso, tmp_path, amostra):
    motor = MotorVoz(cliente_falso, timeout_s=60, intervalo_s=0, dormir=lambda s: None)
    cliente_falso.modelos_estado.append({"model_name": "whisper-base", "loaded": True})
    cliente_falso.erros_transcrever = [ErroVoicebox(500, "Tensor on device meta is not on the expected device cuda:0!")]
    job = _job(tmp_path, "clonar-voz", {"nome": "Eu", "consentimento": True}, [amostra])
    voz = json.loads(motor.processar(job, _progresso)[0].read_text(encoding="utf-8"))
    assert voz["amostra"]["transcricao"] == "Olá, esta é a minha voz."
    assert cliente_falso.descarregados == ["whisper-base"]


def test_clonar_device_meta_repetido_vira_erro(cliente_falso, tmp_path, amostra):
    motor = MotorVoz(cliente_falso, timeout_s=60, intervalo_s=0, dormir=lambda s: None)
    meta = "Tensor on device meta is not on the expected device cuda:0!"
    cliente_falso.erros_transcrever = [ErroVoicebox(500, meta), ErroVoicebox(500, meta)]
    job = _job(tmp_path, "clonar-voz", {"nome": "Eu", "consentimento": True}, [amostra])
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(job, _progresso)
    assert erro.value.codigo == "FALHA_FERRAMENTA"
    assert cliente_falso.chamadas.count("transcrever") == 2


def test_clonar_nome_repetido(motor, cliente_falso, tmp_path, amostra):
    job = _job(tmp_path, "clonar-voz", {"nome": "david", "consentimento": True, "transcricao": "Oi"}, [amostra])
    assert _codigo(motor, job) == "VOZ_JA_EXISTE"
    assert "adicionar_amostra" not in cliente_falso.chamadas


def test_clonar_adicionar_amostra_em_perfil_existente(motor, cliente_falso, tmp_path, amostra):
    job = _job(tmp_path, "clonar-voz", {"nome": "David", "consentimento": True, "transcricao": "Oi",
                                        "adicionar": True}, [amostra])
    voz = json.loads(motor.processar(job, _progresso)[0].read_text(encoding="utf-8"))
    assert voz["id"] == "p-david" and voz["perfil_criado"] is False
    assert "criar_perfil" not in cliente_falso.chamadas


def test_clonar_amostra_recusada_apaga_perfil_novo(motor, cliente_falso, tmp_path, amostra):
    cliente_falso.erro_amostra = ErroVoicebox(400, "Invalid reference audio: Audio too long (maximum 30.0 seconds)")
    job = _job(tmp_path, "clonar-voz", {"nome": "Eu", "consentimento": True, "transcricao": "Oi"}, [amostra])
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(job, _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA" and "too long" in erro.value.mensagem
    assert "apagar_perfil" in cliente_falso.chamadas
    assert list(cliente_falso.perfis) == ["p-david"]


@pytest.mark.parametrize("entradas", ["nenhuma", "texto", "duas"])
def test_clonar_entradas_invalidas(motor, tmp_path, amostra, entradas):
    txt = tmp_path / "a.txt"
    txt.write_text("x", encoding="utf-8")
    lista = {"nenhuma": [], "texto": [txt], "duas": [amostra, amostra]}[entradas]
    job = _job(tmp_path, "clonar-voz", {"nome": "Eu", "consentimento": True}, lista)
    assert _codigo(motor, job) == "ENTRADA_INVALIDA"


# ---- descarregar e vigia -------------------------------------------------------------------------------------

def test_descarregar_pede_ao_voicebox(motor, cliente_falso):
    cliente_falso.modelos_estado[1]["loaded"] = True
    motor.descarregar()
    assert cliente_falso.descarregados == ["chatterbox-tts"]


def test_descarregar_nao_explode_com_voicebox_fora(motor, cliente_falso):
    cliente_falso.erro = VoiceboxIndisponivel("fora")
    motor.descarregar()  # só registra no log


def test_vigia_descarrega_depois_de_ocioso(cliente_falso):
    agora = [0.0]
    vigia = VigiaVoicebox(cliente_falso, ocioso_s=100, relogio=lambda: agora[0])
    cliente_falso.modelos_estado[0]["loaded"] = True
    assert vigia.passo() == []          # começa a contar
    agora[0] = 50
    assert vigia.passo() == []
    cliente_falso.tarefas = {"downloads": [], "generations": [{"task_id": "g"}]}
    agora[0] = 120
    assert vigia.passo() == []          # gerando: zera a contagem
    cliente_falso.tarefas = {"downloads": [], "generations": []}
    agora[0] = 130
    assert vigia.passo() == []
    agora[0] = 231
    assert vigia.passo() == ["qwen-tts-1.7B"]


def test_vigia_sem_modelo_carregado_nao_faz_nada(cliente_falso):
    vigia = VigiaVoicebox(cliente_falso, ocioso_s=0)
    assert vigia.passo() == [] and vigia.passo() == []
    assert cliente_falso.descarregados == []


# ---- cliente HTTP real (com transporte simulado) -------------------------------------------------------------

def test_cliente_http_caminhos(tmp_path):
    vistos = []

    def responder(pedido: httpx.Request) -> httpx.Response:
        vistos.append((pedido.method, pedido.url.path))
        rota = (pedido.method, pedido.url.path)
        if rota == ("GET", "/profiles"):
            return httpx.Response(200, json=[{"id": "p1", "name": "Eu"}])
        if rota == ("POST", "/generate"):
            assert json.loads(pedido.content)["profile_id"] == "p1"
            return httpx.Response(200, json={"id": "g1", "status": "generating"})
        if rota == ("GET", "/history/g1"):
            return httpx.Response(200, json={"id": "g1", "status": "completed"})
        if rota == ("GET", "/audio/g1"):
            return httpx.Response(200, content=b"RIFF....WAVE")
        if rota == ("POST", "/transcribe"):
            return httpx.Response(202, json={"detail": {"message": "Whisper model base is being downloaded",
                                                        "model_name": "whisper-base", "downloading": True}})
        if rota == ("POST", "/profiles/p1/samples"):
            assert b"reference_text" in pedido.content
            return httpx.Response(200, json={"id": "s1"})
        if rota == ("GET", "/models/status"):
            return httpx.Response(200, json={"models": [{"model_name": "chatterbox-tts", "loaded": True}]})
        if rota == ("POST", "/models/chatterbox-tts/unload"):
            return httpx.Response(200, json={"message": "ok"})
        return httpx.Response(404, json={"detail": "Profile not found"})

    cliente = ClienteVoicebox("http://voicebox:17493/", transporte=httpx.MockTransport(responder))
    assert cliente.listar_perfis()[0]["id"] == "p1"
    assert cliente.gerar({"profile_id": "p1", "text": "oi"})["id"] == "g1"
    assert cliente.geracao("g1")["status"] == "completed"
    destino = tmp_path / "a.wav"
    cliente.baixar_audio("g1", destino)
    assert destino.read_bytes() == b"RIFF....WAVE"
    audio = tmp_path / "s.wav"
    audio.write_bytes(b"x")
    with pytest.raises(ModeloBaixando) as baixando:
        cliente.transcrever(audio, "pt")
    assert baixando.value.modelo == "whisper-base"
    assert cliente.adicionar_amostra("p1", audio, "oi")["id"] == "s1"
    assert cliente.modelos()[0]["loaded"] is True
    cliente.descarregar_modelo("chatterbox-tts")
    with pytest.raises(ErroVoicebox) as erro:
        cliente.geracao("nao-existe")
    assert erro.value.status == 404 and erro.value.detalhe == "Profile not found"
    with pytest.raises(ErroVoicebox):
        cliente.baixar_audio("nao-existe", tmp_path / "b.wav")


def test_cliente_http_fora_do_ar():
    def recusar(pedido):
        raise httpx.ConnectError("recusado", request=pedido)

    cliente = ClienteVoicebox("http://voicebox:17493", transporte=httpx.MockTransport(recusar))
    with pytest.raises(VoiceboxIndisponivel):
        cliente.saude()


# ---- receita PT-BR das vozes prontas do Qwen -------------------------------------------------------------------

def _preset(cliente_falso):
    cliente_falso.perfis["p-ryan"] = {"id": "p-ryan", "name": "Cubo Ryan", "language": "pt", "voice_type": "preset",
                                      "preset_engine": "qwen_custom_voice", "preset_voice_id": "Ryan",
                                      "default_engine": "qwen_custom_voice", "sample_count": 0}


def test_voz_pronta_em_pt_recebe_a_receita(motor, cliente_falso, tmp_path):
    from motor.voz import INSTRUCAO_PTBR, SEMENTE_PTBR
    _preset(cliente_falso)
    motor.processar(_job(tmp_path, "falar", {"voz": "Cubo Ryan", "texto": "Fala, pessoal."}), _progresso)
    pedido = cliente_falso.pedidos[-1]
    assert pedido["instruct"] == INSTRUCAO_PTBR and pedido["seed"] == SEMENTE_PTBR


def test_receita_respeita_o_que_foi_pedido(motor, cliente_falso, tmp_path):
    _preset(cliente_falso)
    motor.processar(_job(tmp_path, "falar", {"voz": "Cubo Ryan", "texto": "Oi.", "instrucao": "Calmo.",
                                             "semente": 3}), _progresso)
    assert cliente_falso.pedidos[-1]["instruct"] == "Calmo." and cliente_falso.pedidos[-1]["seed"] == 3
    motor.processar(_job(tmp_path, "falar", {"voz": "Cubo Ryan", "texto": "Hi.", "idioma": "en"}), _progresso)
    assert "instruct" not in cliente_falso.pedidos[-1] and "seed" not in cliente_falso.pedidos[-1]
    motor.processar(_job(tmp_path, "falar", {"voz": "David", "texto": "Oi."}), _progresso)  # clonada: sem receita
    assert "instruct" not in cliente_falso.pedidos[-1]


# ---- vozes OmniVoice (desenhista) ----------------------------------------------------------------------------

def test_falar_com_voz_omnivoice(motor, cliente_falso, desenhista_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "cubo doce 1", "texto": " Oi, gente. ", "formato": "mp3",
                                   "velocidade": 1.1, "semente": 3})
    saidas = motor.processar(job, _progresso)
    assert [s.name for s in saidas] == ["fala.mp3", "fala.json"]
    assert desenhista_falso.falas == [{"voz": "Cubo Doce 1", "texto": "Oi, gente.", "idioma": "pt", "semente": 3,
                                       "velocidade": 1.1, "voz_id": "compartilhadas/cubo-doce-1", "cliente": None,
                                       "versao": "v1"}]
    meta = json.loads(saidas[1].read_text(encoding="utf-8"))
    assert meta["modelo"] == "omnivoice" and meta["voz"]["nome"] == "Cubo Doce 1"
    assert "gerar" not in cliente_falso.chamadas


def test_falar_omnivoice_semente_padrao_zero(motor, desenhista_falso, tmp_path):
    motor.processar(_job(tmp_path, "falar", {"voz": "Cubo Doce 1", "texto": "Oi."}), _progresso)
    assert desenhista_falso.falas[0]["semente"] == 0 and desenhista_falso.falas[0]["velocidade"] is None


def test_modelo_do_voicebox_ignora_a_voz_omnivoice(motor, cliente_falso, desenhista_falso, tmp_path):
    job = _job(tmp_path, "falar", {"voz": "David", "texto": "Oi.", "modelo": "chatterbox"})
    motor.processar(job, _progresso)
    assert desenhista_falso.falas == [] and "gerar" in cliente_falso.chamadas


@pytest.mark.parametrize("velocidade", [0.4, 2.5, True, "1"])
def test_velocidade_invalida(motor, tmp_path, velocidade):
    job = _job(tmp_path, "falar", {"voz": "Cubo Doce 1", "texto": "Oi.", "velocidade": velocidade})
    assert _codigo(motor, job) == "ENTRADA_INVALIDA"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg ausente")
def test_clonar_omnivoice_salva_no_desenhista(motor, cliente_falso, desenhista_falso, tmp_path, amostra):
    job = _job(tmp_path, "clonar-voz", {"nome": "Ana", "consentimento": True, "transcricao": "Oi, sou a Ana.",
                                        "modelo_padrao": "omnivoice", "cliente": "cubo"}, [amostra])
    saidas = motor.processar(job, _progresso)
    voz = json.loads(saidas[0].read_text(encoding="utf-8"))
    assert voz["modelo_padrao"] == "omnivoice" and voz["nome"] == "Ana" and voz["cliente"] == "cubo"
    criada = desenhista_falso.criadas[0]
    assert criada["cliente"] == "cubo"
    assert criada["referencia"] == "referencia.wav" and criada["texto_referencia"] == "Oi, sou a Ana."
    assert "Consentimento declarado" in criada["descricao"]
    assert "criar_perfil" not in cliente_falso.chamadas and not (job.saida / "referencia.wav").exists()


def _medir_referencia(desenhista_falso, monkeypatch):
    """Duração do WAV que o motor manda ao desenhista (o arquivo some depois do criar_voz)."""
    medidas = []
    original = desenhista_falso.criar_voz

    def medir(nome, referencia, *args, **kwargs):
        with wave.open(str(referencia), "rb") as w:
            medidas.append(w.getnframes() / w.getframerate())
        return original(nome, referencia, *args, **kwargs)

    monkeypatch.setattr(desenhista_falso, "criar_voz", medir)
    return medidas


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="sem ffmpeg/ffprobe")
def test_clonar_omnivoice_corta_amostra_longa_e_refaz_a_transcricao(motor, cliente_falso, desenhista_falso,
                                                                     tmp_path, monkeypatch):
    longa = tmp_path / "longa.wav"
    escrever_wav(longa, segundos=20.0)
    cliente_falso.texto_transcrito = "Trecho cortado."
    medidas = _medir_referencia(desenhista_falso, monkeypatch)
    job = _job(tmp_path, "clonar-voz", {"nome": "Ana", "consentimento": True, "modelo_padrao": "omnivoice",
                                        "transcricao": "O texto inteiro, de vinte segundos.", "cliente": "cubo"},
               [longa])
    voz = json.loads(motor.processar(job, _progresso)[0].read_text(encoding="utf-8"))
    assert 14.9 <= medidas[0] <= 15.01
    assert "cortada" in voz["aviso"] and "15 s" in voz["aviso"]
    assert desenhista_falso.criadas[0]["texto_referencia"] == "Trecho cortado."
    assert "amostra cortada em 15 s" in desenhista_falso.criadas[0]["metadados"]["nota"]   # fica no histórico


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="sem ffmpeg/ffprobe")
def test_clonar_omnivoice_corte_com_nota_de_300_nao_passa_do_limite(motor, cliente_falso, desenhista_falso, tmp_path):
    longa = tmp_path / "longa.wav"
    escrever_wav(longa, segundos=20.0)
    job = _job(tmp_path, "clonar-voz", {"nome": "Ana", "consentimento": True, "modelo_padrao": "omnivoice",
                                        "transcricao": "Texto.", "cliente": "cubo", "nota": "n" * 300}, [longa])
    motor.processar(job, _progresso)
    nota = desenhista_falso.criadas[0]["metadados"]["nota"]
    assert len(nota) <= 300 and nota.endswith("amostra cortada em 15 s") and nota.startswith("nnn")


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="sem ffmpeg/ffprobe")
def test_clonar_omnivoice_transcricao_falhou_nao_deixa_wav(motor, cliente_falso, desenhista_falso, tmp_path):
    longa = tmp_path / "longa.wav"
    escrever_wav(longa, segundos=20.0)
    cliente_falso.texto_transcrito = "   "          # a transcrição do trecho cortado volta vazia: erro
    job = _job(tmp_path, "clonar-voz", {"nome": "Ana", "consentimento": True, "modelo_padrao": "omnivoice",
                                        "transcricao": "Texto.", "cliente": "cubo"}, [longa])
    assert _codigo(motor, job) == "ENTRADA_INVALIDA"
    assert not (job.saida / "referencia.wav").exists() and desenhista_falso.criadas == []
    assert "transcrever" in cliente_falso.chamadas


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="sem ffmpeg/ffprobe")
def test_clonar_omnivoice_amostra_curta_fica_inteira(motor, cliente_falso, desenhista_falso, tmp_path, monkeypatch):
    curta = tmp_path / "curta.wav"
    escrever_wav(curta, segundos=5.0)
    medidas = _medir_referencia(desenhista_falso, monkeypatch)
    job = _job(tmp_path, "clonar-voz", {"nome": "Ana", "consentimento": True, "modelo_padrao": "omnivoice",
                                        "transcricao": "Oi, sou a Ana.", "cliente": "cubo"}, [curta])
    voz = json.loads(motor.processar(job, _progresso)[0].read_text(encoding="utf-8"))
    assert 4.9 <= medidas[0] <= 5.1 and "aviso" not in voz
    assert desenhista_falso.criadas[0]["texto_referencia"] == "Oi, sou a Ana."
    assert "transcrever" not in cliente_falso.chamadas


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="sem ffmpeg")
def test_cortar_wav_com_ffmpeg_travado_nao_deixa_temporario(tmp_path, monkeypatch):
    from motor import voz as modulo
    wav = tmp_path / "referencia.wav"
    escrever_wav(wav, segundos=1.0)

    def travar(cmd, oque):  # o ffmpeg começa a escrever e passa do tempo limite
        Path(cmd[-1]).write_bytes(b"pela metade")
        raise ErroDeJob("FALHA_FERRAMENTA", f"ffmpeg passou do tempo limite ao {oque}")

    monkeypatch.setattr(modulo, "_ffmpeg", travar)
    with pytest.raises(ErroDeJob):
        modulo._cortar_wav(wav, 0.5)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["referencia.wav"]


@pytest.mark.parametrize("nome", ["David", "Cubo Doce 1"])
def test_clonar_omnivoice_nome_repetido(motor, tmp_path, amostra, nome):
    job = _job(tmp_path, "clonar-voz", {"nome": nome, "consentimento": True, "transcricao": "Oi.",
                                        "modelo_padrao": "omnivoice", "cliente": "cubo"}, [amostra])
    assert _codigo(motor, job) == "VOZ_JA_EXISTE"


@pytest.mark.parametrize("extra", [{}, {"cliente": "compartilhadas"}])
def test_clonar_omnivoice_exige_cliente_dono(motor, cliente_falso, desenhista_falso, tmp_path, amostra, extra):
    """Voz de pessoa real nunca vai para compartilhadas (todo cliente poderia usar)."""
    job = _job(tmp_path, "clonar-voz", {"nome": "Ana", "consentimento": True, "transcricao": "Oi.",
                                        "modelo_padrao": "omnivoice"} | extra, [amostra])
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(job, _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA"
    assert "voz de pessoa real precisa de um cliente dono" in erro.value.mensagem
    assert desenhista_falso.criadas == [] and cliente_falso.chamadas == []


@pytest.mark.parametrize("modelo", [None, "chatterbox"])
def test_clonar_no_voicebox_recusa_cliente(motor, cliente_falso, tmp_path, amostra, modelo):
    params = {"nome": "Ana", "consentimento": True, "transcricao": "Oi.", "cliente": "cubo"}
    job = _job(tmp_path, "clonar-voz", params | ({"modelo_padrao": modelo} if modelo else {}), [amostra])
    with pytest.raises(ErroDeJob) as erro:
        motor.processar(job, _progresso)
    assert erro.value.codigo == "ENTRADA_INVALIDA"
    assert "Voicebox não guarda dono; use o motor OmniVoice" in erro.value.mensagem
    assert cliente_falso.chamadas == []


def test_clonar_omnivoice_sem_desenhista(cliente_falso, tmp_path, amostra):
    motor = MotorVoz(cliente_falso, timeout_s=30, intervalo_s=0.01)
    job = _job(tmp_path, "clonar-voz", {"nome": "Ana", "consentimento": True, "modelo_padrao": "omnivoice",
                                        "cliente": "cubo"}, [amostra])
    assert _codigo(motor, job) == "FALHA_FERRAMENTA"


@pytest.mark.parametrize("pedido,esperada", [(None, 0.9), (1.2, 1.2)])
def test_falar_usa_a_velocidade_padrao_da_voz(motor, desenhista_falso, tmp_path, pedido, esperada):
    desenhista_falso.vozes.append({"nome": "Helena", "idioma": "pt", "descricao": "d", "cliente": "compartilhadas",
                                   "velocidade": 0.9})
    params = {"voz": "Helena", "texto": "oi"} | ({"velocidade": pedido} if pedido else {})
    motor.processar(_job(tmp_path, "falar", params), _progresso)
    assert desenhista_falso.falas[0]["velocidade"] == esperada


@pytest.mark.parametrize("valor,efetiva", [
    (0.9, 0.9), (2, 2.0), (0.4, None), (2.5, None), (True, None), ("0.9", None), (float("nan"), None),
    (float("inf"), None), (None, None),
])
def test_velocidade_do_voz_json_validada(motor, desenhista_falso, tmp_path, caplog, valor, efetiva):
    """Velocidade ruim no voz.json: registrada no log e ignorada; listar-vozes mostra só o valor efetivo."""
    desenhista_falso.vozes.append({"nome": "Helena", "idioma": "pt", "descricao": "d", "cliente": "compartilhadas",
                                   "velocidade": valor})
    saidas = motor.processar(_job(tmp_path, "listar-vozes", {}), _progresso)
    helena = next(v for v in json.loads(saidas[0].read_text(encoding="utf-8"))["vozes"] if v["nome"] == "Helena")
    assert helena.get("velocidade") == efetiva
    motor.processar(_job(tmp_path, "falar", {"voz": "Helena", "texto": "oi"}), _progresso)
    assert desenhista_falso.falas[0]["velocidade"] == efetiva
    if valor is not None and efetiva is None:
        assert "velocidade" in caplog.text and "Helena" in caplog.text
