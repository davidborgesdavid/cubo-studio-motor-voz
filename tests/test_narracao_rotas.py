"""Rotas da narração. Nada aqui fala com a ElevenLabs: ou é um falso, ou o cliente real sobre transporte simulado."""
import base64
import fcntl
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from motor import narracao as modulo
from motor.app import criar_app
from motor.base import ErroDeJob, Motor
from motor.contrato import Capacidade
from motor.eleven import Eleven
from motor.narracao import Narracao
from motor.narracao_rotas import abrir_narracao, ler_chaves
from motor.narracao_vozes import FRASE_AMOSTRA
from motor.testes import esperar_status, preparar_job

CENTRAL = "c" * 40
SENTINELA = "sk_SENTINELA_9f3a7c1d2b"
BLOQUEIO = "fora-deste-servico"
H = {"x-narracao-chave": CENTRAL}
CENAS = [{"id": "c1", "texto": "Oi gente."}, {"id": "c2", "texto": "Vem pro Cubo!"}]


class MotorBloqueado(Motor):
    nome = "motor-bloqueado"
    versao = "0.0.1"
    capacidades = [Capacidade(nome="esperar", pesada=False)]

    def __init__(self):
        self.liberar = threading.Event()

    def processar(self, job, progresso):
        self.liberar.wait(120)
        return []


@pytest.fixture(scope="session")
def mp3_6s(tmp_path_factory):
    alvo = tmp_path_factory.mktemp("mp3") / "a.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=330:duration=6",
                    "-c:a", "libmp3lame", "-b:a", "128k", str(alvo)], check=True)
    return alvo.read_bytes()


def alinhar(texto):
    n = len(texto)
    passo = 5.5 / n
    return {"characters": list(texto),
            "character_start_times_seconds": [round(i * passo, 4) for i in range(n)],
            "character_end_times_seconds": [round((i + 1) * passo, 4) for i in range(n)]}


class ElevenFalso:
    def __init__(self, mp3):
        self.mp3, self.faladas = mp3, []

    def falar(self, texto, voz_id, modelo):
        from motor.eleven import Fala
        self.faladas.append(texto)
        return Fala(self.mp3, alinhar(texto), len(texto), f"h{len(self.faladas)}")

    def saldo(self):
        from motor.eleven import Saldo
        return Saldo(10_000, 100_000, "2027-01-01T00:00:00-03:00")

    def procurar(self, *a, **kw):
        return None

    def conferir_voz(self, voz_id):
        return voz_id != "NaoExiste12345678901"


@pytest.fixture(autouse=True)
def sem_espera(monkeypatch):
    monkeypatch.setattr(modulo, "ESPERA_HISTORICO_S", 0)


@pytest.fixture
def motor():
    m = MotorBloqueado()
    yield m
    m.liberar.set()


def montar(motor, tmp_path, narracao, chave=SecretStr(CENTRAL)):
    return criar_app(motor, tmp_path / "raiz", ocioso_s=0, max_simultaneos=2, vigia=False,
                     narracao=narracao, narracao_chave=chave)


@pytest.fixture
def raiz(tmp_path):
    (tmp_path / "raiz").mkdir()
    return (tmp_path / "raiz").resolve()


@pytest.fixture
def cliente(motor, raiz, tmp_path, mp3_6s):
    nar = Narracao(ElevenFalso(mp3_6s), tmp_path / "narracao")
    app = montar(motor, tmp_path, nar)
    with TestClient(app) as c:
        yield c
        motor.liberar.set()
        app.state.executor.aguardar()


# --- chave da central ----------------------------------------------------------------------------------------------

ROTAS = [("post", "/narracao/p1/estimar", {"cenas": CENAS}), ("post", "/narracao/p1/gerar", {"orcamento": "o_x"}),
         ("get", "/narracao/p1/pacote/o_x", None), ("get", "/narracao/p1", None)]


@pytest.mark.parametrize("metodo,url,corpo", ROTAS)
@pytest.mark.parametrize("cab", [{}, {"x-narracao-chave": "errada"}, {"x-narracao-chave": CENTRAL + "x"},
                                 {"x-narracao-chave": ""}])
def test_sem_chave_da_central_401(cliente, metodo, url, corpo, cab):
    r = getattr(cliente, metodo)(url, headers=cab, **({"json": corpo} if corpo else {}))
    assert r.status_code == 401
    assert r.json()["codigo"] == "NAO_AUTORIZADO"


def test_chave_e_comparada_em_tempo_constante(monkeypatch, cliente):
    vistos = []
    import hmac as h
    original = h.compare_digest
    monkeypatch.setattr("motor.narracao_rotas.hmac.compare_digest", lambda a, b: vistos.append(1) or original(a, b))
    cliente.get("/narracao/p1", headers=H)
    assert vistos


def test_sem_NARRACAO_CHAVE_as_rotas_nao_existem(motor, raiz, tmp_path):
    base = TestClient(criar_app(motor, raiz, ocioso_s=0, vigia=False))
    sem = TestClient(criar_app(motor, raiz, ocioso_s=0, vigia=False, narracao=None, narracao_chave=None))
    for metodo, url, corpo in ROTAS:
        assert getattr(sem, metodo)(url, headers=H, **({"json": corpo} if corpo else {})).status_code == 404
    assert sem.get("/health").json().keys() == base.get("/health").json().keys()
    assert "narracao" not in sem.get("/health").json()
    assert sem.get("/manifest").json() == base.get("/manifest").json()


def test_health_ganha_so_a_narracao(cliente):
    h = cliente.get("/health").json()
    assert h["narracao"] == {"ligada": True, "gerando": False}


# --- sem a chave da ElevenLabs ------------------------------------------------------------------------------------

def test_sem_ELEVENLABS_API_KEY(motor, raiz, tmp_path):
    nar = Narracao(None, tmp_path / "narracao")
    with TestClient(montar(motor, tmp_path, nar)) as c:
        for metodo, url, corpo in ROTAS:
            r = getattr(c, metodo)(url, headers=H, **({"json": corpo} if corpo else {}))
            assert r.status_code == 503, url
            assert r.json()["codigo"] == "NARRACAO_DESLIGADA"
            assert r.json()["mensagem"] == ("A voz da ElevenLabs não está ligada neste estúdio: falta a chave no "
                                            "servidor. Quem cuida disso é o Wellington.")
        assert c.get("/health").json()["narracao"] == {"ligada": False, "gerando": False}
        assert c.get("/manifest").status_code == 200
        job = preparar_job(raiz, "esperar", "motor-bloqueado", [], {})
        assert c.post("/jobs", json={"job_id": job}).status_code == 202
        motor.liberar.set()
    assert not (tmp_path / "narracao").exists()


def test_desligada_por_motivo_proprio(motor, raiz, tmp_path):
    nar = Narracao(None, tmp_path / "narracao")
    app = criar_app(motor, raiz, ocioso_s=0, vigia=False, narracao=nar, narracao_chave=SecretStr(CENTRAL),
                    narracao_motivo="a pasta não está disponível")
    r = TestClient(app).get("/narracao/p1", headers=H)
    assert r.status_code == 503 and "a pasta não está disponível" in r.json()["mensagem"]


# --- uso normal ----------------------------------------------------------------------------------------------------

def test_ciclo_completo(cliente):
    e = cliente.post("/narracao/p1/estimar", headers=H, json={"cenas": CENAS})
    assert e.status_code == 200
    orc = e.json()["orcamento"]
    g = cliente.post("/narracao/p1/gerar", headers=H, json={"orcamento": orc, "espera_s": 30})
    assert g.status_code == 200 and g.json()["situacao"] == "pronto"
    p = cliente.get(f"/narracao/p1/pacote/{orc}", headers=H)
    assert p.status_code == 200
    cenas = p.json()["cenas"]
    assert [c["id"] for c in cenas] == ["c1", "c2"]
    assert base64.b64decode(cenas[0]["mp3"])[:3] in (b"ID3", b"\xff\xfb", b"\xff\xf3")
    assert cenas[0]["arquivo"].startswith("c1-") and cenas[0]["arquivo"].endswith(".mp3")
    conta = cliente.get("/narracao/p1", headers=H)
    assert conta.status_code == 200 and conta.json()["gasto_no_projeto"] > 0


def test_falar_rodando_nao_bloqueia_narracao(cliente, raiz, motor):
    job = preparar_job(raiz, "esperar", "motor-bloqueado", [], {})
    assert cliente.post("/jobs", json={"job_id": job}).status_code == 202
    esperar_status(raiz, job, "rodando")
    assert cliente.get("/health").json()["ocupado"] is not None
    r = cliente.post("/narracao/p1/estimar", headers=H, json={"cenas": CENAS})
    assert r.status_code == 200


@pytest.mark.parametrize("codigo,http,cobrado", [
    ("ORCAMENTO_INVALIDO", 404, "nao"), ("SALDO_INSUFICIENTE", 402, "nao"), ("SALDO_INDISPONIVEL", 502, "nao"),
    ("CHAVE_RECUSADA", 502, "nao"), ("VOZ_OCUPADA", 429, "nao"), ("VOZ_INCERTA", 502, "talvez"),
    ("TEMPOS_INESPERADOS", 502, "sim"), ("FFMPEG_FALHOU", 502, "sim"), ("NARRACAO_FALHOU", 500, "talvez"),
    ("ENTRADA_INVALIDA", 400, "nao"), ("NARRACAO_DESLIGADA", 503, "nao"), ("VOZ_INVALIDA", 422, "nao"),
    ("VOZ_JA_EXISTE", 409, "nao"), ("OMNIVOICE_INDISPONIVEL", 503, "nao"),
])
def test_tabela_de_codigos(motor, raiz, tmp_path, codigo, http, cobrado):
    class Quebrada:
        ligada = True
        gerando = False

        def parar(self):
            pass

        def conta(self, projeto, **kw):
            raise ErroDeJob(codigo, "mensagem do erro")

    # pela rota por marca: nas antigas, os códigos novos viram os da central antiga (teste mais abaixo)
    with TestClient(montar(motor, tmp_path, Quebrada())) as c:
        r = c.get("/narracao/cubo/p1", headers=H)
    assert r.status_code == http
    corpo = r.json()
    assert corpo["codigo"] == codigo and corpo["cobrado"] == cobrado
    if codigo == "FFMPEG_FALHOU":
        assert "guardada" in corpo["mensagem"] and "não gasta" in corpo["mensagem"]


def test_erro_inesperado_e_500_sem_detalhe(motor, raiz, tmp_path, caplog):
    class Quebrada:
        ligada = True
        gerando = False

        def parar(self):
            pass

        def conta(self, projeto):
            raise RuntimeError("segredo-do-erro")

    with TestClient(montar(motor, tmp_path, Quebrada())) as c:
        with caplog.at_level(logging.DEBUG):
            r = c.get("/narracao/p1", headers=H)
    assert r.status_code == 500 and r.json()["codigo"] == "NARRACAO_FALHOU"
    assert "segredo-do-erro" not in r.text and "segredo-do-erro" not in caplog.text


# --- entrada ------------------------------------------------------------------------------------------------------

MARCA = "MARCA_UNICA_ENVIADA"


@pytest.mark.parametrize("nome", ["Maiusculo" + MARCA, "-comeca", "_x", "x" * 101 + MARCA, "a%20b" + MARCA, "a.b" + MARCA])
def test_projeto_invalido(cliente, nome):
    r = cliente.get(f"/narracao/{nome}", headers=H)
    assert r.status_code == 400 and r.json()["codigo"] == "ENTRADA_INVALIDA"
    assert MARCA not in r.text and nome not in r.text
    r = cliente.post(f"/narracao/{nome}/estimar", headers=H, json={"cenas": CENAS})
    assert r.status_code == 400 and MARCA not in r.text


@pytest.mark.parametrize("corpo", [
    {"cenas": CENAS, "campo_a_mais_" + MARCA: 1},
    {"cenas": [{"id": "c1", "texto": "oi", "extra" + MARCA: 1}]},
    {"cenas": "texto" + MARCA},
    {"cenas": CENAS, "inteira": "sim" + MARCA},
    {"cenas": CENAS, "refazer": "c1" + MARCA},
    ["lista" + MARCA],
    {},
])
def test_corpo_de_estimar_invalido(cliente, corpo):
    r = cliente.post("/narracao/p1/estimar", headers=H, json=corpo)
    assert r.status_code == 400 and r.json()["codigo"] == "ENTRADA_INVALIDA"
    assert MARCA not in r.text


@pytest.mark.parametrize("corpo", [{"orcamento": "o_x", "espera_s": 46}, {"orcamento": "o_x", "espera_s": -1},
                                   {"orcamento": "o_x", "espera_s": "5" + MARCA}, {"espera_s": 1},
                                   {"orcamento": "o_x" + MARCA, "extra": 1}, {"orcamento": 7},
                                   {"orcamento": "o_x", "espera_s": float("nan")}])
def test_corpo_de_gerar_invalido(cliente, corpo):
    r = cliente.post("/narracao/p1/gerar", headers=H, json=corpo) if corpo.get("espera_s") == corpo.get("espera_s") \
        else cliente.post("/narracao/p1/gerar", headers=H, content=b'{"orcamento":"o_x","espera_s":NaN}')
    assert r.status_code == 400 and MARCA not in r.text


def test_corpo_que_nao_e_json_e_corpo_grande(cliente):
    r = cliente.post("/narracao/p1/estimar", headers=H, content=b"{nao e json " + MARCA.encode())
    assert r.status_code == 400 and MARCA not in r.text
    r = cliente.post("/narracao/p1/estimar", headers=H, content=b"x" * 70_000 + MARCA.encode())
    assert r.status_code == 400 and MARCA not in r.text
    grande = '{"cenas":[{"id":"c1","texto":"' + "a" * 70_000 + '"}]}'
    r = cliente.post("/narracao/p1/estimar", headers={**H, "content-type": "application/json"}, content=grande)
    assert r.status_code == 400


def test_corpo_grande_sem_content_length(cliente):
    def pedaços():
        for _ in range(80):
            yield b" " * 1024
    r = cliente.post("/narracao/p1/estimar", headers=H, content=pedaços())
    assert r.status_code == 400


def test_id_de_orcamento_invalido_e_404(cliente):
    r = cliente.get("/narracao/p1/pacote/qualquer", headers=H)
    assert r.status_code == 404 and r.json()["codigo"] == "ORCAMENTO_INVALIDO"


# --- chave fora do ambiente ---------------------------------------------------------------------------------------

def test_chave_some_do_ambiente(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", SENTINELA)
    monkeypatch.setenv("NARRACAO_CHAVE", CENTRAL)
    eleven, central = ler_chaves(os.environ)
    assert eleven.get_secret_value() == SENTINELA and central.get_secret_value() == CENTRAL
    assert "ELEVENLABS_API_KEY" not in os.environ and "NARRACAO_CHAVE" not in os.environ
    assert SENTINELA not in repr(eleven) and SENTINELA not in str(eleven)
    fora = subprocess.run([sys.executable, "-c", "import os;print(os.environ.get('ELEVENLABS_API_KEY'),"
                           "os.environ.get('NARRACAO_CHAVE'), sorted(k for k in os.environ if 'ELEVEN' in k))"],
                          capture_output=True, text=True).stdout
    assert fora.strip() == "None None []"


def test_ler_chaves_com_dicionario():
    amb = {"ELEVENLABS_API_KEY": "  " + SENTINELA + "\n", "NARRACAO_CHAVE": CENTRAL, "OUTRA": "1"}
    eleven, central = ler_chaves(amb)
    assert amb == {"OUTRA": "1"}
    assert eleven.get_secret_value() == SENTINELA


@pytest.mark.parametrize("amb", [{}, {"ELEVENLABS_API_KEY": "", "NARRACAO_CHAVE": ""},
                                 {"ELEVENLABS_API_KEY": "  ", "NARRACAO_CHAVE": "   "}])
def test_vazio_e_ausente(amb):
    assert ler_chaves(dict(amb)) == (None, None)


def test_central_curta_desliga_so_a_narracao_e_nao_a_repete(caplog):
    amb = {"ELEVENLABS_API_KEY": SENTINELA, "NARRACAO_CHAVE": "curta" * 3}
    with caplog.at_level(logging.DEBUG):
        eleven, central = ler_chaves(amb)
    assert central is None
    assert "curta" not in caplog.text and SENTINELA not in caplog.text
    assert any(r.levelno == logging.ERROR for r in caplog.records)
    assert amb == {}  # as duas saem do ambiente mesmo assim


def test_valor_de_bloqueio_do_compose_e_ausente(caplog):
    amb = {"ELEVENLABS_API_KEY": BLOQUEIO, "NARRACAO_CHAVE": BLOQUEIO}
    with caplog.at_level(logging.DEBUG):
        assert ler_chaves(amb) == (None, None)
    avisos = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("ELEVENLABS_API_KEY" in m for m in avisos) and any("NARRACAO_CHAVE" in m for m in avisos)
    assert BLOQUEIO not in caplog.text


def _servicos_do_compose():
    """Variáveis de `environment` de cada serviço do compose (sem biblioteca de yaml)."""
    import re
    servicos, atual, em_env = {}, None, False
    for linha in (Path(__file__).parent.parent / "docker-compose.yml").read_text().splitlines():
        if re.match(r"^  [A-Za-z0-9_-]+:\s*$", linha):
            atual, em_env = linha.strip()[:-1], False
            servicos[atual] = {}
        elif re.match(r"^    \S", linha):
            em_env = linha.strip() == "environment:"
        elif atual and em_env and (m := re.match(r"^      - ([A-Z0-9_]+)=(.*)$", linha)):
            servicos[atual][m.group(1)] = m.group(2)
    return servicos


def test_compose_bloqueia_as_chaves_fora_do_motor():
    servicos = _servicos_do_compose()
    assert {"motor", "voicebox", "desenhista"} <= set(servicos)
    for nome, env in servicos.items():
        if nome == "motor":
            assert env["ELEVENLABS_API_KEY"] == "${ELEVENLABS_API_KEY:-}"
            assert env["NARRACAO_CHAVE"] == "${NARRACAO_CHAVE:-}"
            continue
        for var in ("ELEVENLABS_API_KEY", "NARRACAO_CHAVE"):
            assert env.get(var) == BLOQUEIO, (nome, var)


# --- trava de processo e pasta ------------------------------------------------------------------------------------

def test_segundo_processo_deixa_a_narracao_desligada(tmp_path, mp3_6s, caplog):
    pasta = tmp_path / "narracao"
    pasta.mkdir()
    outro = os.open(pasta / ".trava", os.O_RDWR | os.O_CREAT, 0o600)  # "outro processo": outra descrição de arquivo
    fcntl.flock(outro, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        with caplog.at_level(logging.WARNING):
            nar, motivo = abrir_narracao(pasta, SecretStr(SENTINELA))
        assert not nar.ligada and motivo
        assert any("narração" in r.message.lower() for r in caplog.records)
        assert SENTINELA not in caplog.text
    finally:
        os.close(outro)
    nar, motivo = abrir_narracao(pasta, SecretStr(SENTINELA))
    assert nar.ligada and motivo is None


def test_trava_vale_entre_processos_de_verdade(tmp_path):
    pasta = tmp_path / "narracao"
    codigo = ("import sys,time;from pathlib import Path;from pydantic import SecretStr;"
              "from motor.narracao_rotas import abrir_narracao;"
              "n,m=abrir_narracao(Path(sys.argv[1]),SecretStr('k'*10));print(n.ligada,flush=True);time.sleep(300)")
    p = subprocess.Popen([sys.executable, "-c", codigo, str(pasta)], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "True"
        nar, motivo = abrir_narracao(pasta, SecretStr(SENTINELA))
        assert not nar.ligada and motivo
    finally:
        p.kill()
        p.wait()
    assert abrir_narracao(pasta, SecretStr(SENTINELA))[0].ligada


def test_pasta_sem_permissao_desliga_sem_derrubar(tmp_path, caplog):
    pai = tmp_path / "fechada"
    pai.mkdir()
    pai.chmod(0o500)
    try:
        if os.access(pai, os.W_OK):
            pytest.skip("rodando como root")
        with caplog.at_level(logging.WARNING):
            nar, motivo = abrir_narracao(pai / "narracao", SecretStr(SENTINELA))
        assert not nar.ligada and motivo and SENTINELA not in caplog.text
    finally:
        pai.chmod(0o700)


def test_pasta_e_um_arquivo_desliga(tmp_path):
    (tmp_path / "narracao").write_text("x")
    nar, motivo = abrir_narracao(tmp_path / "narracao", SecretStr(SENTINELA))
    assert not nar.ligada and motivo


def test_sem_chave_da_eleven_nao_cria_pasta_nem_trava(tmp_path):
    nar, motivo = abrir_narracao(tmp_path / "narracao", None)
    assert not nar.ligada and not (tmp_path / "narracao").exists()


# --- a chave nunca aparece ---------------------------------------------------------------------------------------

def test_sentinela(motor, raiz, tmp_path, mp3_6s, caplog):
    modo = {"v": "ok"}

    def handler(req):
        assert req.headers["xi-api-key"] == SENTINELA
        if req.url.path.endswith("/subscription"):
            return httpx.Response(200, json={"character_limit": 100000, "character_count": 10,
                                             "next_character_count_reset_unix": 1800000000})
        if req.url.path == "/v1/history":
            return httpx.Response(200, json={"history": []})
        m = modo["v"]
        if m == "ok":
            return httpx.Response(200, headers={"character-cost": "9"}, json={
                "audio_base64": base64.b64encode(mp3_6s).decode(), "alignment": alinhar(json.loads(req.content)["text"]),
                "history_item_id": "h1"})
        if m == "timeout":
            raise httpx.ReadTimeout(f"tempo esgotado {SENTINELA}")
        if m == "conexao":
            raise httpx.ConnectError(f"sem rota {SENTINELA}")
        if m == "tempos":
            return httpx.Response(200, json={"audio_base64": base64.b64encode(mp3_6s).decode(),
                                             "alignment": alinhar("Outra coisa totalmente diferente aqui.")})
        return httpx.Response(int(m), json={"detail": f"chave {SENTINELA} recusada"})

    nar = Narracao(Eleven(SecretStr(SENTINELA), transporte=httpx.MockTransport(handler)), tmp_path / "narracao")
    corpos = []
    esperado = [("ok", 200), ("401", 502), ("403", 502), ("402", 402), ("429", 429), ("500", 502),
                ("timeout", 502), ("conexao", 429), ("tempos", 502)]
    with TestClient(montar(motor, tmp_path, nar)) as c, caplog.at_level(logging.DEBUG):
        for i, (m, http) in enumerate(esperado):
            modo["v"] = m
            proj = f"proj{i}"
            e = c.post(f"/narracao/{proj}/estimar", headers=H, json={"cenas": [{"id": "c1", "texto": f"Oi gente {i}."}]})
            corpos.append(e.text)
            assert e.status_code == 200, e.text
            g = c.post(f"/narracao/{proj}/gerar", headers=H, json={"orcamento": e.json()["orcamento"], "espera_s": 30})
            corpos.append(g.text)
            assert g.status_code == http, (m, g.text)
            if m == "ok":
                corpos.append(c.get(f"/narracao/{proj}/pacote/{e.json()['orcamento']}", headers=H).text)
            corpos.append(c.get(f"/narracao/{proj}", headers=H).text)
            corpos.append(c.get("/health").text)
        modo["v"] = "ok"
    assert all(SENTINELA not in t for t in corpos)
    assert SENTINELA not in caplog.text
    for arq in tmp_path.rglob("*"):
        if arq.is_file():
            assert SENTINELA.encode() not in arq.read_bytes(), arq


# --- parada ------------------------------------------------------------------------------------------------------

PARADA = '''
import os, sys, time, subprocess
from pathlib import Path
import uvicorn
from pydantic import SecretStr
from motor.app import criar_app
from motor.base import Motor
from motor.contrato import Capacidade
from motor.eleven import Fala
from motor.narracao import Narracao
from motor import narracao as m
m.ESPERA_HISTORICO_S = 0
base = Path(sys.argv[1])
mp3 = Path(sys.argv[2]).read_bytes()
class E:
    def falar(self, texto, voz_id, modelo):
        (base / "falando").write_text("1")
        fim = time.monotonic() + 120
        while not (base / "solta").exists() and time.monotonic() < fim:
            time.sleep(0.02)
        n = len(texto); p = 5.5 / n
        al = {"characters": list(texto), "character_start_times_seconds": [round(i * p, 4) for i in range(n)],
              "character_end_times_seconds": [round((i + 1) * p, 4) for i in range(n)]}
        return Fala(mp3, al, n, "h1")
    def saldo(self):
        from motor.eleven import Saldo
        return Saldo(10000, 100000, None)
    def procurar(self, *a, **k):
        return None
class N(Narracao):
    """Deixa no disco o que o teste precisa esperar, em vez de adivinhar o tempo."""
    def gerar(self, projeto, orcamento, espera_s=0, **kw):
        if espera_s > 1:
            (base / f"esperando-{orcamento}").write_text("1")
        return super().gerar(projeto, orcamento, espera_s, **kw)
    def parar(self):
        super().parar()
        (base / "parou").write_text("1")
class M(Motor):
    nome = "m"; versao = "1"; capacidades = [Capacidade(nome="x", pesada=False)]
    def processar(self, job, progresso): return []
app = criar_app(M(), base / "raiz", vigia=False, narracao=N(E(), base / "narracao"),
                narracao_chave=SecretStr("c" * 40))
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[3]), log_level="warning")
'''


def esperar_por(condicao, s=120):
    fim = time.monotonic() + s
    while not condicao() and time.monotonic() < fim:
        time.sleep(0.02)
    assert condicao()


def test_parada_espera_a_voz_em_andamento(tmp_path, mp3_6s):
    import socket
    import urllib.request
    (tmp_path / "raiz").mkdir()
    arq_mp3 = tmp_path / "a.mp3"
    arq_mp3.write_bytes(mp3_6s)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    porta = s.getsockname()[1]
    s.close()
    script = tmp_path / "parada.py"
    script.write_text(PARADA)
    p = subprocess.Popen([sys.executable, str(script), str(tmp_path), str(arq_mp3), str(porta)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def chamar(caminho, corpo=None):
        req = urllib.request.Request(f"http://127.0.0.1:{porta}{caminho}", headers={**H, "content-type": "application/json"},
                                     data=json.dumps(corpo).encode() if corpo is not None else None)
        return json.loads(urllib.request.urlopen(req, timeout=120).read())
    try:
        for _ in range(600):
            try:
                chamar("/health")
                break
            except OSError:
                time.sleep(0.1)
        orc = chamar("/narracao/p1/estimar", {"cenas": [{"id": "c1", "texto": "Oi gente."}]})["orcamento"]
        assert chamar("/narracao/p1/gerar", {"orcamento": orc, "espera_s": 0})["situacao"] == "gerando"
        esperar_por((tmp_path / "falando").exists)
        p.send_signal(signal.SIGTERM)
        esperar_por((tmp_path / "parou").exists)
        time.sleep(0.5)
        assert p.poll() is None  # parou de aceitar pedido, mas espera a voz que está no ar
        (tmp_path / "solta").write_text("1")
        p.wait(timeout=120)
        assert p.returncode in (0, -signal.SIGTERM)
        dados = json.loads((tmp_path / "narracao" / "orcamentos" / f"{orc}.json").read_text())
        assert dados["estado"] == "pronto"
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()


# --- parada e limite de esperas ----------------------------------------------------------------------------------

class NarracaoFalsa:
    ligada = True

    def __init__(self):
        self.chamadas = []
        self.solta = threading.Event()
        self.noar = 0

    @property
    def gerando(self):
        self.chamadas.append("gerando")
        return False

    def parar(self):
        self.chamadas.append("parar")

    def gerar(self, projeto, orcamento, espera_s=0, **kw):
        self.noar += 1
        self.solta.wait(120)
        return {"situacao": "gerando"}

    def conta(self, projeto):
        return {}


def test_parar_vem_antes_de_esperar(motor, raiz, tmp_path):
    n = NarracaoFalsa()
    with TestClient(montar(motor, tmp_path, n)):
        pass
    assert n.chamadas[0] == "parar" and "gerando" in n.chamadas


def test_vinte_gerar_esperando_nao_travam_o_servico(motor, raiz, tmp_path):
    import asyncio
    n = NarracaoFalsa()
    app = montar(motor, tmp_path, n)

    async def cenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            tarefas = [asyncio.create_task(c.post("/narracao/p1/gerar", headers=H,
                                                  json={"orcamento": "o_x", "espera_s": 1})) for _ in range(20)]
            for _ in range(1200):
                if n.noar == 8 and sum(t.done() for t in tarefas) == 12:
                    break
                await asyncio.sleep(0.05)
            assert (await c.get("/health")).status_code == 200
            assert sum(not t.done() for t in tarefas) == 8  # respondeu com as 8 vagas ainda presas
            prontas = [t.result() for t in tarefas if t.done()]
            assert n.noar == 8
            assert [(r.status_code, r.json()["codigo"], r.json()["cobrado"]) for r in prontas] == \
                [(429, "VOZ_OCUPADA", "nao")] * 12
            n.solta.set()
            await asyncio.gather(*tarefas)

    asyncio.run(cenario())


def test_parada_com_varios_pedidos_so_termina_o_que_esta_no_ar(tmp_path, mp3_6s):
    """Três cenas já gravadas, uma trocada e outra nova: dois pedidos por cena. Na parada, o que está no ar termina,
    o seguinte não é enviado e o orçamento fica retomável."""
    import socket
    import urllib.request
    (tmp_path / "raiz").mkdir()
    arq_mp3 = tmp_path / "a.mp3"
    arq_mp3.write_bytes(mp3_6s)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    porta = s.getsockname()[1]
    s.close()
    script = tmp_path / "parada.py"
    script.write_text(PARADA)
    p = subprocess.Popen([sys.executable, str(script), str(tmp_path), str(arq_mp3), str(porta)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def chamar(caminho, corpo=None):
        req = urllib.request.Request(f"http://127.0.0.1:{porta}{caminho}", headers={**H, "content-type": "application/json"},
                                     data=json.dumps(corpo).encode() if corpo is not None else None)
        return json.loads(urllib.request.urlopen(req, timeout=120).read())
    try:
        for _ in range(600):
            try:
                chamar("/health")
                break
            except OSError:
                time.sleep(0.1)
        cenas = [{"id": "c1", "texto": "Oi gente."}]
        (tmp_path / "solta").write_text("1")
        o1 = chamar("/narracao/p1/estimar", {"cenas": cenas})["orcamento"]
        assert chamar("/narracao/p1/gerar", {"orcamento": o1, "espera_s": 30})["situacao"] == "pronto"
        (tmp_path / "falando").unlink()
        (tmp_path / "solta").unlink()
        cenas2 = cenas + [{"id": "c2", "texto": "Segunda fala aqui."}, {"id": "c3", "texto": "Terceira fala aqui."}]
        o2 = chamar("/narracao/p1/estimar", {"cenas": cenas2})
        assert o2["pedidos"] == 2
        orc = o2["orcamento"]
        assert chamar("/narracao/p1/gerar", {"orcamento": orc, "espera_s": 0})["situacao"] == "gerando"
        esperar_por((tmp_path / "falando").exists)
        # um gerar ainda esperando na hora da parada
        import threading as th
        resp = {}

        def esperando():
            try:
                resp["r"] = chamar("/narracao/p1/gerar", {"orcamento": orc, "espera_s": 45})
            except Exception as e:  # noqa: BLE001
                resp["e"] = e
        t = th.Thread(target=esperando)
        t.start()
        esperar_por((tmp_path / f"esperando-{orc}").exists)
        p.send_signal(signal.SIGTERM)
        # O gerar que esperava 45 s é liberado com a voz ainda no ar, e não porque ela terminou.
        t.join(timeout=40)  # menos que os 45 s, senão ele sairia sozinho
        assert not t.is_alive() and not (tmp_path / "solta").exists()
        esperar_por((tmp_path / "parou").exists)
        (tmp_path / "solta").write_text("1")
        p.wait(timeout=120)
        dados = json.loads((tmp_path / "narracao" / "orcamentos" / f"{orc}.json").read_text())
        estados = [x["estado"] for x in dados["pedidos"]]
        assert estados.count("a_enviar") == 1 and dados["estado"] != "pronto", estados
        assert not [x for x in dados["pedidos"] if x["estado"] in ("enviado", "incerto")], estados
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()


# --- prazo da parada e sinal -------------------------------------------------------------------------------------

@pytest.fixture
def sinais():
    antes = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    yield
    for s, h in antes.items():
        signal.signal(s, h)


def test_prazo_da_parada_conta_do_sinal(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from motor import app as app_mod
    agora = [1000.0]

    async def dormir(s):
        agora[0] += s

    class Sempre:
        gerando = True

    monkeypatch.setattr(app_mod, "time", SimpleNamespace(monotonic=lambda: agora[0]))
    monkeypatch.setattr(app_mod, "asyncio", SimpleNamespace(sleep=dormir))
    monkeypatch.setattr("motor.narracao_rotas.ESPERA_PARADA_S", 100.0)
    parada = app_mod._Parada()
    parada.desde = agora[0] - 90  # o sinal veio há 90 s: sobram 10
    asyncio.run(app_mod._esperar_geracao(Sempre(), parada))
    assert 1010 <= agora[0] < 1011
    # sem sinal, conta do próprio lifespan
    agora[0] = 1000.0
    asyncio.run(app_mod._esperar_geracao(Sempre(), app_mod._Parada()))
    assert 1100 <= agora[0] < 1101


def test_sinal_guarda_a_hora_so_na_primeira_vez(sinais):
    from motor import app as app_mod
    vistos = []
    signal.signal(signal.SIGTERM, lambda n, q: vistos.append(n))
    n = NarracaoFalsa()
    parada = app_mod._Parada()
    app_mod._parar_ao_receber_sinal(n, parada)
    signal.raise_signal(signal.SIGTERM)
    primeira = parada.desde
    assert primeira is not None and vistos == [signal.SIGTERM]
    time.sleep(0.05)
    signal.raise_signal(signal.SIGTERM)
    assert parada.desde == primeira


def test_uvicorn_recebe_o_sinal_mesmo_se_a_thread_falhar(sinais, monkeypatch):
    from motor import app as app_mod
    vistos = []
    signal.signal(signal.SIGTERM, lambda n, q: vistos.append(n))
    parada = app_mod._Parada()
    app_mod._parar_ao_receber_sinal(NarracaoFalsa(), parada)

    class Falha:
        def __init__(self, *a, **k):
            raise RuntimeError("sem thread")
    monkeypatch.setattr(app_mod.threading, "Thread", Falha)
    with pytest.raises(RuntimeError):
        signal.raise_signal(signal.SIGTERM)
    assert vistos == [signal.SIGTERM] and parada.desde is not None


# --- por marca --------------------------------------------------------------------------------------------------------

ROTAS_MARCA = [("post", "/narracao/prospecta/p1/estimar", {"cenas": CENAS}),
               ("post", "/narracao/prospecta/p1/gerar", {"orcamento": "o_x"}),
               ("get", "/narracao/prospecta/p1/pacote/o_x", None), ("get", "/narracao/prospecta/p1", None)]


@pytest.mark.parametrize("metodo,url,corpo", ROTAS_MARCA)
def test_rotas_por_marca_pedem_a_chave(cliente, metodo, url, corpo):
    r = getattr(cliente, metodo)(url, headers={}, **({"json": corpo} if corpo else {}))
    assert r.status_code == 401


def test_ciclo_por_marca_nao_mistura_com_o_cubo(cliente):
    e = cliente.post("/narracao/prospecta/p1/estimar", headers=H, json={"cenas": CENAS})
    assert e.status_code == 200
    orc = e.json()["orcamento"]
    g = cliente.post("/narracao/prospecta/p1/gerar", headers=H, json={"orcamento": orc, "espera_s": 30})
    assert g.status_code == 200 and g.json()["situacao"] == "pronto"
    assert cliente.get(f"/narracao/prospecta/p1/pacote/{orc}", headers=H).status_code == 200
    assert cliente.get(f"/narracao/p1/pacote/{orc}", headers=H).status_code == 404
    assert cliente.get("/narracao/prospecta/p1", headers=H).json()["gasto_no_projeto"] > 0
    assert cliente.get("/narracao/p1", headers=H).json()["gasto_no_projeto"] == 0
    assert cliente.get("/narracao/cubo/p1", headers=H).json() == cliente.get("/narracao/p1", headers=H).json()


@pytest.mark.parametrize("marca", ["Maiuscula" + MARCA, "-x", "vozes", "a.b" + MARCA])
def test_marca_invalida(cliente, marca):
    r = cliente.get(f"/narracao/{marca}/p1", headers=H)
    assert r.status_code == 400 and r.json()["codigo"] == "ENTRADA_INVALIDA" and MARCA not in r.text


def test_voz_de_outra_marca_vem_com_a_lista(cliente):
    r = cliente.post("/narracao/prospecta/p1/estimar", headers=H,
                     json={"cenas": CENAS, "voz": "omnivoice:ornamentare/voz-orna"})
    assert r.status_code == 422
    assert r.json() == {"codigo": "VOZ_INVALIDA", "mensagem": "Voz inválida para esta marca. Válidas: elvis.",
                        "cobrado": "nao", "vozes": ["elvis"]}
    r = cliente.post("/narracao/prospecta/p1/estimar", headers=H, json={"cenas": [{**CENAS[0], "voz": "thalita"}]})
    assert r.status_code == 422 and r.json()["vozes"] == ["elvis"]


# --- vozes da narração --------------------------------------------------------------------------------------------------

NOVA = {"voice_id": "LocutorNovo123456789", "nome": "Locutor Novo", "dono": "prospecta"}


def test_vozes_por_marca(cliente):
    r = cliente.get("/narracao/vozes?cliente=prospecta", headers=H)
    assert r.status_code == 200
    assert r.json() == {"vozes": [{"voz": "elvis", "nome": "Elvis", "motor": "elevenlabs", "dono": "compartilhadas"}]}
    assert cliente.get("/narracao/vozes", headers=H).status_code == 200


def test_cadastrar_voz_e_listar(cliente):
    r = cliente.post("/narracao/vozes", headers=H, json=NOVA)
    assert r.status_code == 200
    assert r.json() == {"voz": "locutor-novo", "nome": "Locutor Novo", "motor": "elevenlabs", "dono": "prospecta",
                        "amostra_url": "narracao/amostras/locutor-novo.mp3", "creditos_amostra": len(FRASE_AMOSTRA)}
    assert cliente.post("/narracao/vozes", headers=H, json=NOVA).json()["creditos_amostra"] == 0
    marca = [v["voz"] for v in cliente.get("/narracao/vozes?cliente=prospecta", headers=H).json()["vozes"]]
    cubo = [v["voz"] for v in cliente.get("/narracao/vozes?cliente=cubo", headers=H).json()["vozes"]]
    assert marca == ["elvis", "locutor-novo"] and cubo == ["elvis"]
    e = cliente.post("/narracao/prospecta/p1/estimar", headers=H, json={"cenas": CENAS, "voz": "locutor-novo"})
    assert e.status_code == 200


def test_cadastrar_recusas(cliente):
    r = cliente.post("/narracao/vozes", headers=H, json={**NOVA, "voice_id": "NaoExiste12345678901"})
    assert r.status_code == 400 and r.json()["codigo"] == "ENTRADA_INVALIDA" and r.json()["cobrado"] == "nao"
    assert cliente.post("/narracao/vozes", headers=H, json=NOVA).status_code == 200
    r = cliente.post("/narracao/vozes", headers=H, json={**NOVA, "voice_id": "OutraVoz12345678901"})
    assert r.status_code == 409 and r.json()["codigo"] == "VOZ_JA_EXISTE"
    assert cliente.post("/narracao/vozes", headers=H, json={**NOVA, "extra": 1}).status_code == 400
    assert cliente.post("/narracao/vozes", headers={}, json=NOVA).status_code == 401
    assert cliente.get("/narracao/vozes", headers={}).status_code == 401
    assert cliente.get("/narracao/vozes?cliente=Maiuscula", headers=H).status_code == 400


def test_cadastrar_voz_e_def_sincrona(cliente):
    """O cadastro segura a trava por até ~190 s: a rota roda no threadpool, nunca como corrotina no laço."""
    import inspect
    rotas = [r for r in cliente.app.routes if getattr(r, "path", None) == "/narracao/vozes"
             and "POST" in getattr(r, "methods", set())]
    assert len(rotas) == 1 and not inspect.iscoroutinefunction(rotas[0].endpoint)


def test_cadastro_demorado_nao_trava_o_servico(motor, raiz, tmp_path, mp3_6s):
    """Com a amostra presa na ElevenLabs (trava do cadastro na mão), a lista, a estimativa, a conta e o health
    respondem; quando a amostra chega, o cadastro termina."""
    import asyncio

    class ElevenLenta(ElevenFalso):
        def __init__(self, mp3):
            super().__init__(mp3)
            self.falando, self.solta = threading.Event(), threading.Event()

        def falar(self, texto, voz_id, modelo):
            if texto == FRASE_AMOSTRA:  # só a amostra fica presa; a narração fala normal
                self.falando.set()
                self.solta.wait(120)
            return super().falar(texto, voz_id, modelo)

    eleven = ElevenLenta(mp3_6s)
    app = montar(motor, tmp_path, Narracao(eleven, tmp_path / "narracao"))

    async def cenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            cadastro = asyncio.create_task(c.post("/narracao/vozes", headers=H, json=NOVA))
            for _ in range(600):
                if eleven.falando.is_set():
                    break
                await asyncio.sleep(0.02)
            assert eleven.falando.is_set()
            try:
                pedidos = [c.get("/health"), c.get("/narracao/vozes?cliente=prospecta", headers=H),
                           c.post("/narracao/prospecta/p1/estimar", headers=H, json={"cenas": CENAS}),
                           c.get("/narracao/p1", headers=H)]
                respostas = await asyncio.wait_for(asyncio.gather(*pedidos), 20)
                assert [r.status_code for r in respostas] == [200] * 4
                orc = respostas[2].json()["orcamento"]
                g = await asyncio.wait_for(c.post("/narracao/prospecta/p1/gerar", headers=H,
                                                  json={"orcamento": orc, "espera_s": 30}), 40)
                assert g.status_code == 200 and g.json()["situacao"] == "pronto"
                outro = await asyncio.wait_for(c.post("/narracao/vozes", headers=H, json={
                    **NOVA, "voice_id": "OutraVoz12345678901", "nome": "Outra"}), 5)
                assert (outro.status_code, outro.json()["codigo"], outro.json()["cobrado"]) == (
                    429, "VOZ_OCUPADA", "nao")
                assert not cadastro.done()
            finally:
                eleven.solta.set()
            r = await asyncio.wait_for(cadastro, 30)
            assert r.status_code == 200 and r.json()["creditos_amostra"] == len(FRASE_AMOSTRA)

    asyncio.run(cenario())


# --- compatibilidade das rotas antigas com a central de produção ------------------------------------------------------

CODIGOS_DA_CENTRAL_ANTIGA = {"NARRACAO_DESLIGADA", "ORCAMENTO_INVALIDO", "SALDO_INSUFICIENTE", "SALDO_INDISPONIVEL",
                             "CHAVE_RECUSADA", "VOZ_OCUPADA", "VOZ_INCERTA", "TEMPOS_INESPERADOS", "FFMPEG_FALHOU",
                             "NARRACAO_FALHOU", "ENTRADA_INVALIDA"}


@pytest.mark.parametrize("codigo,http_antiga,codigo_antigo,http_marca", [
    ("VOZ_INVALIDA", 400, "ENTRADA_INVALIDA", 422), ("VOZ_JA_EXISTE", 400, "ENTRADA_INVALIDA", 409),
    ("OMNIVOICE_INDISPONIVEL", 503, "NARRACAO_DESLIGADA", 503),
])
def test_codigo_novo_vira_antigo_nas_rotas_antigas(motor, raiz, tmp_path, codigo, http_antiga, codigo_antigo,
                                                   http_marca):
    from motor.narracao_vozes import VozInvalida

    class Quebrada:
        ligada = True
        gerando = False

        def parar(self):
            pass

        def conta(self, projeto, **kw):
            if codigo == "VOZ_INVALIDA":
                raise VozInvalida("Voz inválida para esta marca. Válidas: elvis.", ["elvis"])
            raise ErroDeJob(codigo, "mensagem do erro")

    with TestClient(montar(motor, tmp_path, Quebrada())) as c:
        antiga = c.get("/narracao/p1", headers=H)
        marca = c.get("/narracao/cubo/p1", headers=H)
    assert antiga.status_code == http_antiga
    assert set(antiga.json()) == {"codigo", "mensagem", "cobrado"}
    assert antiga.json()["codigo"] == codigo_antigo in CODIGOS_DA_CENTRAL_ANTIGA and antiga.json()["cobrado"] == "nao"
    if codigo == "VOZ_INVALIDA":
        assert "elvis" in antiga.json()["mensagem"]
    assert (marca.status_code, marca.json()["codigo"]) == (http_marca, codigo)


def test_voz_desconhecida_na_rota_antiga_e_entrada_invalida(cliente):
    r = cliente.post("/narracao/p1/estimar", headers=H, json={"cenas": CENAS, "voz": "thalita"})
    assert r.status_code == 400 and set(r.json()) == {"codigo", "mensagem", "cobrado"}
    assert r.json()["codigo"] == "ENTRADA_INVALIDA" and "elvis" in r.json()["mensagem"]


@pytest.mark.parametrize("corpo", [{"cenas": CENAS, "voz": "omnivoice:compartilhadas/prospecta-jornalista"},
                                   {"cenas": [{**CENAS[0], "voz": "omnivoice:compartilhadas/prospecta-jornalista"}]}])
def test_rota_antiga_recusa_voz_omnivoice(cliente, corpo):
    r = cliente.post("/narracao/p1/estimar", headers=H, json=corpo)
    assert (r.status_code, r.json()["codigo"], r.json()["cobrado"]) == (400, "ENTRADA_INVALIDA", "nao")
    assert "rotas por marca" in r.json()["mensagem"]


def test_rota_antiga_nao_gera_orcamento_com_omnivoice(motor, raiz, tmp_path, mp3_6s):
    from tests.test_narracao_vozes import BIBLIOTECA, JORNAL_OMNI

    class Omni:
        def listar(self):
            return [dict(v) for v in BIBLIOTECA]

        def falar(self, voz, cliente, texto, semente, esperar):
            return mp3_6s

    nar = Narracao(ElevenFalso(mp3_6s), tmp_path / "narracao")
    nar.ligar_omni(Omni())
    with TestClient(montar(motor, tmp_path, nar)) as c:
        orc = c.post("/narracao/cubo/p1/estimar", headers=H,
                     json={"cenas": [CENAS[0], {**CENAS[1], "voz": JORNAL_OMNI}]}).json()["orcamento"]
        r = c.post("/narracao/p1/gerar", headers=H, json={"orcamento": orc, "espera_s": 30})
        assert (r.status_code, r.json()["codigo"]) == (400, "ENTRADA_INVALIDA")
        g = c.post("/narracao/cubo/p1/gerar", headers=H, json={"orcamento": orc, "espera_s": 30})
        assert g.status_code == 200 and g.json()["situacao"] == "pronto"
        assert c.get(f"/narracao/p1/pacote/{orc}", headers=H).status_code == 400
        assert c.get(f"/narracao/cubo/p1/pacote/{orc}", headers=H).status_code == 200


def test_cadastro_nao_ocupa_as_vagas_da_narracao(motor, raiz, tmp_path):
    """Cadastro preso não toma vaga: as 8 esperas de `gerar` continuam todas disponíveis."""
    import asyncio

    class ComCadastro(NarracaoFalsa):
        def __init__(self):
            super().__init__()
            self.cadastrando = threading.Event()

        def cadastrar_voz(self, *a):
            self.cadastrando.set()
            self.solta.wait(120)
            return {}

    n = ComCadastro()
    app = montar(motor, tmp_path, n)

    async def cenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            cadastro = asyncio.create_task(c.post("/narracao/vozes", headers=H, json=NOVA))
            for _ in range(600):
                if n.cadastrando.is_set():
                    break
                await asyncio.sleep(0.02)
            tarefas = [asyncio.create_task(c.post("/narracao/p1/gerar", headers=H,
                                                  json={"orcamento": "o_x", "espera_s": 1})) for _ in range(8)]
            for _ in range(600):
                if n.noar == 8 or any(t.done() for t in tarefas):
                    break
                await asyncio.sleep(0.02)
            assert n.noar == 8 and not any(t.done() for t in tarefas)
            n.solta.set()
            await asyncio.gather(cadastro, *tarefas)

    asyncio.run(cenario())


# Tabela da central de produção (antes da marca): HTTP e cobrado de cada código, como ela conhece.
TABELA_DA_CENTRAL_ANTIGA = [
    ("ORCAMENTO_INVALIDO", 404, "nao"), ("SALDO_INSUFICIENTE", 402, "nao"), ("SALDO_INDISPONIVEL", 502, "nao"),
    ("CHAVE_RECUSADA", 502, "nao"), ("VOZ_OCUPADA", 429, "nao"), ("VOZ_INCERTA", 502, "talvez"),
    ("TEMPOS_INESPERADOS", 502, "sim"), ("FFMPEG_FALHOU", 502, "sim"), ("NARRACAO_FALHOU", 500, "talvez"),
    ("ENTRADA_INVALIDA", 400, "nao"), ("NARRACAO_DESLIGADA", 503, "nao"),
]


def test_codigos_novos_todos_tem_traducao_para_as_antigas():
    from motor.narracao_rotas import CODIGOS, CODIGOS_PARA_ANTIGAS
    assert {c for c, _, _ in TABELA_DA_CENTRAL_ANTIGA} == CODIGOS_DA_CENTRAL_ANTIGA
    assert set(CODIGOS) - set(CODIGOS_PARA_ANTIGAS) == CODIGOS_DA_CENTRAL_ANTIGA
    assert set(CODIGOS_PARA_ANTIGAS.values()) <= CODIGOS_DA_CENTRAL_ANTIGA


def _quebrada(codigo):
    class Quebrada:
        ligada = True
        gerando = False

        def parar(self):
            pass

        def conta(self, projeto, **kw):
            raise ErroDeJob(codigo, "mensagem do erro")
    return Quebrada()


@pytest.mark.parametrize("codigo,http,cobrado", TABELA_DA_CENTRAL_ANTIGA)
def test_tabela_de_codigos_nas_rotas_antigas(motor, raiz, tmp_path, codigo, http, cobrado):
    with TestClient(montar(motor, tmp_path, _quebrada(codigo))) as c:
        r = c.get("/narracao/p1", headers=H)
    assert (r.status_code, r.json()["codigo"], r.json()["cobrado"]) == (http, codigo, cobrado)
    assert set(r.json()) == {"codigo", "mensagem", "cobrado"}


def test_codigo_sem_equivalente_antigo_falha_fechado_nas_rotas_antigas(motor, raiz, tmp_path, monkeypatch):
    """Código novo que alguém esqueça de traduzir: a rota antiga responde NARRACAO_FALHOU, nunca o código novo."""
    from motor import narracao_rotas
    monkeypatch.setitem(narracao_rotas.CODIGOS, "CODIGO_FUTURO", (418, "nao"))
    with TestClient(montar(motor, tmp_path, _quebrada("CODIGO_FUTURO"))) as c:
        antiga = c.get("/narracao/p1", headers=H)
        marca = c.get("/narracao/cubo/p1", headers=H)
    assert (antiga.status_code, antiga.json()["codigo"], antiga.json()["cobrado"]) == (500, "NARRACAO_FALHOU", "talvez")
    assert "mensagem do erro" not in antiga.text
    assert (marca.status_code, marca.json()["codigo"]) == (418, "CODIGO_FUTURO")


def test_vozes_json_ilegivel_nao_derruba_a_elvis(cliente, tmp_path):
    """Produção (rota antiga, Elvis) continua de pé com o cadastro corrompido; cadastrar recusa sem tocar nele."""
    arquivo = tmp_path / "narracao" / "vozes.json"
    arquivo.write_text("{corrompido")
    r = cliente.post("/narracao/p1/estimar", headers=H, json={"cenas": CENAS})
    assert r.status_code == 200 and {c["voz"] for c in r.json()["cenas"]} == {"elvis"}
    assert [v["voz"] for v in cliente.get("/narracao/vozes", headers=H).json()["vozes"]] == ["elvis"]
    c = cliente.post("/narracao/vozes", headers=H, json=NOVA)
    assert (c.status_code, c.json()["codigo"]) == (500, "NARRACAO_FALHOU")
    assert arquivo.read_text() == "{corrompido"
