"""Loja de revisões do quadro: transições, motivo, histórico, escrita atômica e trava."""
import json
import os
import threading
import time
from datetime import UTC, datetime

import pytest

from studio_api.erros import ApiErro
from studio_api.quadro import Revisoes

AGORA = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
CHAVE = "orna/p1/entrega/v1.mp4"


@pytest.fixture
def loja(tmp_path):
    return Revisoes(tmp_path / "trabalho")


def test_sem_registro_a_versao_esta_em_produzido(loja):
    assert loja.status(CHAVE) == "produzido"
    assert loja.todas() == {}


def test_caminho_feliz_grava_historico(loja):
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    loja.mover(CHAVE, "cliente", "hermes-david", agora=AGORA)
    r = loja.mover(CHAVE, "aprovado", "david", agora=AGORA)
    assert r["status"] == "aprovado"
    hist = loja.todas()[CHAVE]["historico"]
    assert [(h["de"], h["para"], h["quem"]) for h in hist] == [
        ("produzido", "revisao", "david"), ("revisao", "cliente", "hermes-david"), ("cliente", "aprovado", "david")]
    assert hist[0]["quando"] == AGORA.isoformat() and hist[0]["motivo"] is None
    # está no disco, não só na memória
    assert Revisoes(loja.pasta.parent).status(CHAVE) == "aprovado"


@pytest.mark.parametrize("caminho", [
    ["revisao", "aprovado"], ["revisao", "reprovado"], ["revisao", "cliente", "reprovado"],
    ["revisao", "reprovado", "revisao", "cliente"]])
def test_transicoes_permitidas(loja, caminho):
    for para in caminho:
        loja.mover(CHAVE, para, "david", motivo="corte ruim" if para == "reprovado" else None, agora=AGORA)
    assert loja.status(CHAVE) == caminho[-1]


@pytest.mark.parametrize("antes,para", [
    ([], "cliente"), ([], "aprovado"), ([], "reprovado"), ([], "produzido"), (["revisao"], "revisao"),
    (["revisao"], "produzido"), (["revisao", "aprovado"], "reprovado"), (["revisao", "aprovado"], "cliente"),
    (["revisao", "cliente"], "revisao"), ([], "fila"), ([], "qualquer")])
def test_transicao_proibida_da_409_clara(loja, antes, para):
    for p in antes:
        loja.mover(CHAVE, p, "david", agora=AGORA)
    with pytest.raises(ApiErro) as e:
        loja.mover(CHAVE, para, "david", motivo="x", agora=AGORA)
    assert e.value.status == 409 and e.value.codigo == "TRANSICAO_INVALIDA"
    assert "não pode ir" in e.value.mensagem


@pytest.mark.parametrize("motivo", [None, "", "   ", "x" * 501])
def test_reprovar_exige_motivo_de_1_a_500(loja, motivo):
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    with pytest.raises(ApiErro) as e:
        loja.mover(CHAVE, "reprovado", "david", motivo=motivo, agora=AGORA)
    assert e.value.status == 400 and "motivo" in e.value.mensagem
    assert loja.status(CHAVE) == "revisao"


def test_motivo_fica_no_historico_e_como_ultimo_motivo(loja):
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    loja.mover(CHAVE, "reprovado", "david", motivo="  música alta demais  ", agora=AGORA)
    loja.mover(CHAVE, "revisao", "hermes-david", agora=AGORA)
    assert loja.ultimo_motivo(CHAVE) == "música alta demais"
    assert loja.ultimo_motivo("outra/p/entrega/x.mp4") is None


def test_de_diferente_do_atual_da_409(loja):
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    with pytest.raises(ApiErro) as e:
        loja.mover(CHAVE, "cliente", "david", de="produzido", agora=AGORA)
    assert e.value.status == 409 and "Revisão interna" in e.value.mensagem


def test_escrita_atomica_nao_deixa_temporario(loja):
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    # revisoes.lock fica de propósito no Linux (flock num arquivo fixo); temporário nenhum
    assert sorted(p.name for p in loja.pasta.iterdir() if p.name != "revisoes.lock") == ["revisoes.json"]
    dados = json.loads((loja.pasta / "revisoes.json").read_text(encoding="utf-8"))
    assert dados["revisoes"][CHAVE]["status"] == "revisao"


def test_arquivo_torto_nao_quebra_a_leitura(loja):
    loja.pasta.mkdir(parents=True)
    for conteudo in ["{", "[]", '{"revisoes": []}', '{"revisoes": {"a": 1, "b": {"status": "inventado"}}}']:
        (loja.pasta / "revisoes.json").write_text(conteudo)
        assert loja.status("b") == "produzido"
        assert loja.todas() == {}


def test_duas_escritas_simultaneas_nao_perdem_evento(loja):
    chaves = [f"orna/p{i}/entrega/v.mp4" for i in range(20)]
    erros = []

    def mover(c):
        try:
            loja.mover(c, "revisao", "david", agora=AGORA)
        except Exception as e:  # pragma: no cover - só aparece se a trava falhar
            erros.append(e)

    fios = [threading.Thread(target=mover, args=(c,)) for c in chaves]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert not erros
    assert all(loja.status(c) == "revisao" for c in chaves)


def test_trava_de_outro_processo_e_respeitada_e_a_velha_e_descartada(loja, monkeypatch):
    import studio_api.quadro as q
    monkeypatch.setattr(q, "fcntl", None)  # caminho do Windows (O_EXCL), também quando a suíte roda no Linux
    loja.pasta.mkdir(parents=True)
    trava = loja.pasta / "revisoes.lock"
    trava.write_text("outro")
    monkeypatch.setattr(q, "TRAVA_ESPERA_S", 0.2)
    with pytest.raises(ApiErro) as e:
        loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    assert e.value.status == 503
    velho = time.time() - 120
    os.utime(trava, (velho, velho))
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    assert loja.status(CHAVE) == "revisao" and not trava.exists()


# --- arquivo corrompido nunca vira perda de dados -----------------------------------------------------------------

@pytest.mark.parametrize("conteudo", ["{", "[]", '{"revisoes": []}', "\x00\x01lixo"])
def test_mover_com_arquivo_ilegivel_recusa_guarda_copia_e_nao_grava(loja, conteudo):
    loja.pasta.mkdir(parents=True)
    (loja.pasta / "revisoes.json").write_text(conteudo, encoding="utf-8")
    with pytest.raises(ApiErro) as e:
        loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    assert e.value.status == 503 and "ilegível" in e.value.mensagem
    assert (loja.pasta / "revisoes.json").read_text(encoding="utf-8") == conteudo   # nada foi gravado
    copias = list(loja.pasta.glob("revisoes.json.corrompido-*"))
    assert len(copias) == 1 and copias[0].read_text(encoding="utf-8") == conteudo
    with pytest.raises(ApiErro):                                                     # tentar de novo não duplica
        loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    assert len(list(loja.pasta.glob("revisoes.json.corrompido-*"))) == 1
    assert loja.ler().ilegivel and loja.todas() == {}                               # a leitura tolerante segue


def test_registros_que_a_loja_nao_entende_sao_preservados(loja):
    loja.pasta.mkdir(parents=True)
    estranhos = {"b/x/entrega/y.mp4": {"status": "inventado", "historico": []}, "lixo": 7,
                 "c/x/entrega/y.mp4": {"status": "revisao", "historico": "não é lista"}}
    (loja.pasta / "revisoes.json").write_text(json.dumps({"versao": 1, "revisoes": estranhos}), encoding="utf-8")
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    gravado = json.loads((loja.pasta / "revisoes.json").read_text(encoding="utf-8"))["revisoes"]
    assert {k: gravado[k] for k in estranhos} == estranhos and gravado[CHAVE]["status"] == "revisao"
    assert not loja.ler().ilegivel


def test_registro_torto_da_propria_versao_nao_e_sobrescrito(loja):
    loja.pasta.mkdir(parents=True)
    torto = {"status": "inventado", "historico": [{"x": 1}]}
    (loja.pasta / "revisoes.json").write_text(json.dumps({"revisoes": {CHAVE: torto}}), encoding="utf-8")
    with pytest.raises(ApiErro) as e:
        loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    assert e.value.status == 503
    assert json.loads((loja.pasta / "revisoes.json").read_text(encoding="utf-8"))["revisoes"][CHAVE] == torto


def test_escrever_json_faz_fsync_antes_do_replace(tmp_path, monkeypatch):
    import studio_api.arquivos as arquivos
    ordem = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(arquivos.os, "fsync", lambda fd: (ordem.append("fsync"), real_fsync(fd))[1])
    monkeypatch.setattr(arquivos.os, "replace", lambda a, b: (ordem.append("replace"), real_replace(a, b))[1])
    arquivos.escrever_json(tmp_path / "x.json", {"a": 1})
    assert ordem[:2] == ["fsync", "replace"]
    assert json.loads((tmp_path / "x.json").read_text(encoding="utf-8")) == {"a": 1}


# --- cache da leitura ---------------------------------------------------------------------------------------------

def test_ler_usa_cache_pelo_mtime_e_mover_invalida(loja, monkeypatch):
    import pathlib
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    lidas = []
    real = pathlib.Path.read_text
    monkeypatch.setattr(pathlib.Path, "read_text", lambda self, *a, **k: (lidas.append(self.name), real(self, *a, **k))[1])
    assert loja.status(CHAVE) == "revisao"
    assert loja.status(CHAVE) == "revisao"
    assert lidas.count("revisoes.json") <= 1                        # a segunda leitura veio do cache
    loja.mover(CHAVE, "cliente", "david", agora=AGORA)
    assert loja.status(CHAVE) == "cliente"                           # mover invalida na hora
    # outro processo regravou o arquivo: mtime/tamanho mudam e a leitura volta ao disco
    dados = json.loads(real(loja.arquivo, encoding="utf-8"))
    dados["revisoes"][CHAVE]["status"] = "aprovado"
    loja.arquivo.write_text(json.dumps(dados) + " " * 7, encoding="utf-8")
    assert loja.status(CHAVE) == "aprovado"


def test_aprovado_pode_voltar_para_revisao(loja):
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    loja.mover(CHAVE, "aprovado", "david", agora=AGORA)
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)          # desfazer a aprovação
    assert loja.status(CHAVE) == "revisao"
    assert loja.todas()[CHAVE]["historico"][-1]["de"] == "aprovado"


# --- arquivo regravado com o mesmo nome -----------------------------------------------------------------------------

def test_arquivo_refeito_volta_a_produzido_com_evento_automatico(loja):
    a = {"mtime": 1000.0, "tamanho": 10}
    loja.mover(CHAVE, "revisao", "david", arquivo=a, agora=AGORA)
    loja.mover(CHAVE, "reprovado", "david", motivo="corte", arquivo=a, agora=AGORA)
    assert loja.todas()[CHAVE]["historico"][-1]["arquivo"] == a
    # o mp4 foi regravado com o mesmo nome: ao mover, a versão parte de Produzido
    with pytest.raises(ApiErro):
        loja.mover(CHAVE, "aprovado", "david", arquivo={"mtime": 2000.0, "tamanho": 12}, agora=AGORA)
    r = loja.mover(CHAVE, "revisao", "david", arquivo={"mtime": 2000.0, "tamanho": 12}, agora=AGORA)
    auto, ultimo = r["historico"][-2:]
    assert (auto["de"], auto["para"], auto["motivo"], auto["via"]) == ("reprovado", "produzido", "arquivo refeito", "auto")
    assert (ultimo["de"], ultimo["para"]) == ("produzido", "revisao")


def test_efetivo_mostra_produzido_quando_o_arquivo_mudou():
    from studio_api.quadro import efetivo
    reg = {"status": "aprovado", "arquivo": {"mtime": 1000.0, "tamanho": 10}, "historico": [{"para": "aprovado"}]}
    assert efetivo(reg, {"mtime": 1000.0004, "tamanho": 10}) is reg
    novo = efetivo(reg, {"mtime": 1500.0, "tamanho": 10})
    assert novo["status"] == "produzido" and novo["historico"][-1]["motivo"] == "arquivo refeito"
    assert reg["status"] == "aprovado"                            # não altera o registro guardado
    assert efetivo(None, {"mtime": 1, "tamanho": 1}) is None
    sem_assinatura = {"status": "revisao", "historico": []}       # registros antigos, sem "arquivo"
    assert efetivo(sem_assinatura, {"mtime": 1, "tamanho": 1}) is sem_assinatura


# --- trava: flock no Linux, O_EXCL no Windows; só apaga a trava que é dela ------------------------------------------

def test_o_excl_so_apaga_a_trava_se_for_dela(loja, monkeypatch):
    import studio_api.quadro as q
    monkeypatch.setattr(q, "fcntl", None)
    trava = loja.pasta / "revisoes.lock"
    with loja._travar():
        assert trava.is_file()
        trava.write_text("de outro processo que achou a nossa velha")   # alguém tomou a trava no meio
    assert trava.read_text() == "de outro processo que achou a nossa velha"
    trava.unlink()
    with loja._travar():
        pass
    assert not trava.exists()


def test_flock_no_linux_usa_arquivo_fixo_e_nao_apaga(loja, monkeypatch):
    import studio_api.quadro as q

    class FcntlFalso:
        LOCK_EX, LOCK_NB, LOCK_UN = 2, 4, 8

        def __init__(self):
            self.chamadas = []
            self.ocupado = 2   # duas tentativas ocupadas antes de conseguir

        def flock(self, fd, op):
            self.chamadas.append(op)
            if op & self.LOCK_EX and self.ocupado:
                self.ocupado -= 1
                raise BlockingIOError

    falso = FcntlFalso()
    monkeypatch.setattr(q, "fcntl", falso)
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    assert falso.chamadas == [6, 6, 6, 8]                     # LOCK_EX|LOCK_NB até conseguir, depois LOCK_UN
    assert (loja.pasta / "revisoes.lock").is_file()            # arquivo de trava fixo: nunca é apagado
    assert loja.status(CHAVE) == "revisao"
    falso.ocupado = 10 ** 6
    monkeypatch.setattr(q, "TRAVA_ESPERA_S", 0.1)
    with pytest.raises(ApiErro) as e:
        loja.mover(CHAVE, "cliente", "david", agora=AGORA)
    assert e.value.status == 503


# --- histórico limitado e chaves órfãs ------------------------------------------------------------------------------

def test_historico_guarda_no_maximo_50_eventos_por_chave(loja):
    loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    for i in range(30):
        loja.mover(CHAVE, "reprovado", "david", motivo=f"vez {i}", agora=AGORA)
        loja.mover(CHAVE, "revisao", "david", agora=AGORA)
    hist = loja.todas()[CHAVE]["historico"]
    assert len(hist) == 50 and hist[-1]["para"] == "revisao" and hist[-2]["motivo"] == "vez 29"


def test_chave_orfa_sai_depois_de_30_dias_sumida(tmp_path):
    from datetime import timedelta
    clientes = tmp_path / "clientes"
    viva = clientes / "orna" / "projetos" / "p1" / "entregas" / "v1.mp4"
    viva.parent.mkdir(parents=True)
    viva.write_bytes(b"x")
    loja = Revisoes(tmp_path / "trabalho", clientes_dir=clientes)
    orfa, estranha = "orna/p9/entrega/sumiu.mp4", "chave/sem/formato"
    loja.pasta.mkdir(parents=True)
    registros = {orfa: {"status": "aprovado", "historico": []}, estranha: {"status": "revisao", "historico": []},
                 CHAVE: {"status": "reprovado", "historico": [], "sumiu_em": "2026-01-01T00:00:00+00:00"}}
    loja.arquivo.write_text(json.dumps({"revisoes": registros}), encoding="utf-8")
    loja.mover("orna/p1/entrega/v1.mp4", "revisao", "david", agora=AGORA)
    gravado = json.loads(loja.arquivo.read_text(encoding="utf-8"))["revisoes"]
    assert gravado[orfa]["sumiu_em"] == AGORA.isoformat()       # notou que sumiu: começa a contar
    assert estranha in gravado                                   # chave que não entende: preserva
    assert "sumiu_em" not in gravado[CHAVE]                     # existe de novo: para de contar
    depois = AGORA + timedelta(days=31)
    loja.mover("orna/p1/entrega/v1.mp4", "cliente", "david", agora=depois)
    gravado = json.loads(loja.arquivo.read_text(encoding="utf-8"))["revisoes"]
    assert orfa not in gravado and estranha in gravado and gravado["orna/p1/entrega/v1.mp4"]["status"] == "cliente"
    assert "sumiu_em" not in gravado["orna/p1/entrega/v1.mp4"]
