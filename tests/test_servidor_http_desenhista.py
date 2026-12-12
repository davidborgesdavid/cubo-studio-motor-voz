"""Servidor HTTP do desenhista (desenhista/servidor.py) de verdade, sem GPU: torch e soundfile falsos e um modelo
falso no lugar do OmniVoice. Cobre os endpoints de versões (10/12/2026), que antes só passaram por py_compile."""
import importlib
import io
import sys
import types
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PASTA = Path(__file__).resolve().parents[1] / "desenhista"
MODULOS = ("servidor", "vozes", "ocioso")


def _wav(segundos: float = 3.0, taxa: int = 24000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(taxa)
        w.writeframes(b"\x00\x00" * int(segundos * taxa))
    return buffer.getvalue()


def _soundfile_falso() -> types.ModuleType:
    sf = types.ModuleType("soundfile")

    def info(arquivo):
        with wave.open(arquivo, "rb") as w:
            return types.SimpleNamespace(duration=w.getnframes() / w.getframerate())

    def write(destino, audio, taxa, format="WAV", subtype="PCM_16"):  # noqa: A002 - mesma assinatura do soundfile
        with wave.open(destino, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(taxa)
            w.writeframes(b"".join(int(x * 32767).to_bytes(2, "little", signed=True) for x in audio))

    sf.info, sf.write = info, write
    return sf


def _torch_falso() -> types.ModuleType:
    torch = types.ModuleType("torch")
    torch.float16 = "float16"
    torch.manual_seed = lambda semente: None
    torch.cuda = types.SimpleNamespace(is_available=lambda: False, manual_seed_all=lambda semente: None,
                                       empty_cache=lambda: None, memory_reserved=lambda: 0)
    return torch


class ModeloFalso:
    def __init__(self):
        self.prompts: list[tuple[str, str]] = []
        self.geracoes: list[dict] = []

    def create_voice_clone_prompt(self, ref_audio, ref_text):
        self.prompts.append((ref_audio, ref_text))
        return ("prompt", ref_audio)

    def generate(self, text, language, voice_clone_prompt=None, instruct=None, speed=None):
        self.geracoes.append({"texto": text, "prompt": voice_clone_prompt, "velocidade": speed})
        return [[0.0] * 2400]


@pytest.fixture
def servidor(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "soundfile", _soundfile_falso())
    monkeypatch.setitem(sys.modules, "torch", _torch_falso())
    monkeypatch.setenv("VOZ_DESCARREGAR_APOS_S", "0")  # sem a thread do vigia
    vozes_dir = tmp_path / "vozes-omni"
    vozes_dir.mkdir()
    monkeypatch.setenv("DESENHISTA_VOZES", str(vozes_dir))
    monkeypatch.syspath_prepend(str(PASTA))
    for nome in MODULOS:
        sys.modules.pop(nome, None)
    modulo = importlib.import_module("servidor")
    modelo = ModeloFalso()
    monkeypatch.setattr(modulo, "_carregar", lambda: modelo)
    modulo.modelo_falso = modelo
    yield modulo
    for nome in MODULOS:
        sys.modules.pop(nome, None)


@pytest.fixture
def http(servidor):
    return TestClient(servidor.app)


def _criar(http, nome="Teste Lab", cliente="cubo", segundos=3.0, **extra):
    campos = {"nome": nome, "texto_referencia": "Oi, eu sou a voz de teste.", "descricao": "Voz desenhada (x): f",
              "idioma": "pt", "cliente": cliente, "origem": "desenhada", "semente": "1", **extra}
    return http.post("/vozes", data=campos, files={"audio": ("ref.wav", _wav(segundos), "audio/wav")})


def test_voz_nova_nasce_v1_no_layout_plano(http, servidor):
    r = _criar(http)
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["versao"] == "v1" and corpo["ativa"] == "v1" and corpo["voz_id"] == "cubo/teste-lab"
    pasta = servidor.VOZES_DIR / "cubo" / "teste-lab"
    assert (pasta / "referencia.wav").is_file() and not (pasta / "versoes").exists()


def test_referencia_fora_de_2_a_30_s_e_recusada(http):
    r = _criar(http, segundos=1.0)
    assert r.status_code == 422 and "2 a 30 s" in r.json()["detail"]
    assert _criar(http, nome="Outra", segundos=31.0).status_code == 422


def test_versao_de_cria_v2_ativa_e_migra_a_v1(http, servidor):
    _criar(http)
    raiz_antes = (servidor.VOZES_DIR / "cubo" / "teste-lab" / "referencia.wav").read_bytes()
    r = _criar(http, nome="ignorado", versao_de="cubo/teste-lab", nota="segunda", velocidade="1.1", semente="2")
    assert r.status_code == 200, r.text
    assert r.json()["versao"] == "v2" and r.json()["ativa"] == "v2" and r.json()["nome"] == "Teste Lab"
    pasta = servidor.VOZES_DIR / "cubo" / "teste-lab"
    assert (pasta / "versoes" / "v1" / "referencia.wav").is_file()
    assert (pasta / "versoes" / "v2" / "referencia.wav").is_file()
    assert (pasta / "referencia.wav").read_bytes() == raiz_antes          # a raiz nunca sai
    info = http.get("/vozes/cubo/teste-lab/versoes", params={"cliente": "cubo"}).json()
    assert [v["versao"] for v in info["versoes"]] == ["v1", "v2"] and info["ativa"] == "v2"
    v2 = info["versoes"][1]
    assert v2["nota"] == "segunda" and v2["velocidade"] == 1.1 and v2["semente"] == 2 and v2["ativa"] is True


def test_versao_de_de_outro_dono_nao_existe(http):
    _criar(http)
    assert _criar(http, nome="x", cliente="orna", versao_de="cubo/teste-lab").status_code == 404
    assert http.get("/vozes/cubo/teste-lab/versoes", params={"cliente": "orna"}).status_code == 404


def test_ativar_apagar_e_renomear(http, servidor):
    _criar(http)
    _criar(http, nome="x", versao_de="cubo/teste-lab")
    assert http.delete("/vozes/cubo/teste-lab/versoes/v2", params={"cliente": "cubo"}).status_code == 409  # ativa
    r = http.post("/vozes/cubo/teste-lab/ativar", json={"versao": "v1", "cliente": "cubo"})
    assert r.status_code == 200 and r.json()["ativa"] == "v1"
    assert http.post("/vozes/cubo/teste-lab/ativar", json={"versao": "v9", "cliente": "cubo"}).status_code == 404
    r = http.delete("/vozes/cubo/teste-lab/versoes/v2", params={"cliente": "cubo"})
    assert r.status_code == 200 and [v["versao"] for v in r.json()["versoes"]] == ["v1"]
    assert http.delete("/vozes/cubo/teste-lab/versoes/v1", params={"cliente": "cubo"}).status_code == 409  # única
    assert http.post("/vozes/cubo/teste-lab/ativar", json={"versao": "v1"}).status_code == 404   # sem dono
    _criar(http, nome="Outra Voz")
    assert http.post("/vozes/cubo/teste-lab/renomear",
                     json={"novo_nome": "Outra Voz", "cliente": "cubo"}).status_code == 409
    r = http.post("/vozes/cubo/teste-lab/renomear", json={"novo_nome": "Teste Lab R", "cliente": "cubo"})
    assert r.status_code == 200 and r.json()["nome"] == "Teste Lab R"
    assert (servidor.VOZES_DIR / "cubo" / "teste-lab-r").is_dir()
    assert not (servidor.VOZES_DIR / "cubo" / "teste-lab").exists()


def test_falar_usa_a_versao_pedida_ou_a_ativa(http, servidor):
    _criar(http)
    _criar(http, nome="x", versao_de="cubo/teste-lab", velocidade="1.2")
    pedido = {"voz": "Teste Lab", "cliente": "cubo", "texto": "Olá.", "idioma": "pt", "semente": 0}
    r = http.post("/falar", json={**pedido, "versao": "v1"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert "versoes" in servidor.modelo_falso.prompts[-1][0] and "v1" in servidor.modelo_falso.prompts[-1][0]
    http.post("/falar", json=pedido)                                        # sem versao: a ativa (v2)
    assert "v2" in servidor.modelo_falso.prompts[-1][0]
    assert servidor.modelo_falso.geracoes[-1]["velocidade"] == 1.2          # velocidade padrão da v2
    assert http.post("/falar", json={**pedido, "versao": "v9"}).status_code == 404
    assert http.post("/falar", json={**pedido, "cliente": "orna"}).status_code == 404


def test_listar_traz_ativa_e_versoes(http):
    _criar(http)
    _criar(http, nome="x", versao_de="cubo/teste-lab", ativar="false")
    voz = next(v for v in http.get("/vozes").json()["vozes"] if v["nome"] == "Teste Lab")
    assert voz["ativa"] == "v1" and voz["versoes"] == 2


# ---- revisão de 10/12: corridas com renomear/apagar, cache da raiz e travessia de pasta --------------------------

def test_versao_de_voz_que_sumiu_no_meio_do_pedido_da_404(http, servidor, monkeypatch):
    import shutil
    _criar(http)
    nova_versao = servidor.V.nova_versao

    def sumir_antes(pasta, *args, **kwargs):  # outro pedido apagou (ou renomeou) a voz depois do da_dona
        shutil.rmtree(pasta)
        return nova_versao(pasta, *args, **kwargs)

    monkeypatch.setattr(servidor.V, "nova_versao", sumir_antes)
    r = _criar(http, nome="x", versao_de="cubo/teste-lab")
    assert r.status_code == 404, r.text


def test_versao_de_com_raiz_ilegivel_da_409(http, servidor):
    _criar(http)
    _criar(http, nome="x", versao_de="cubo/teste-lab")
    (servidor.VOZES_DIR / "cubo" / "teste-lab" / "voz.json").write_text("{quebrado", encoding="utf-8")
    r = _criar(http, nome="x", versao_de="cubo/teste-lab")
    assert r.status_code == 409, r.text           # nova_versao recusa (não regrava a raiz sem o nome); nunca 500


def test_falar_com_voz_que_sumiu_depois_de_resolvida_da_404(http, servidor, monkeypatch):
    import shutil
    _criar(http)
    referencia = servidor.V.referencia

    def sumir_depois(pasta, *args, **kwargs):
        achada = referencia(pasta, *args, **kwargs)
        shutil.rmtree(pasta)
        return achada

    monkeypatch.setattr(servidor.V, "referencia", sumir_depois)
    r = http.post("/falar", json={"voz": "Teste Lab", "cliente": "cubo", "texto": "Olá.", "idioma": "pt",
                                  "semente": 0})
    assert r.status_code == 404, r.text


def test_migracao_esquece_so_o_prompt_da_raiz(http, servidor):
    _criar(http)
    pedido = {"voz": "Teste Lab", "cliente": "cubo", "texto": "Olá.", "idioma": "pt", "semente": 0}
    http.post("/falar", json=pedido)
    pasta = str(servidor.VOZES_DIR / "cubo" / "teste-lab")
    outra = ("C:/outra/voz", 1, 1)
    servidor._prompts[outra] = "de outra voz"
    assert any(c[0] == pasta for c in servidor._prompts)
    assert _criar(http, nome="x", versao_de="cubo/teste-lab").status_code == 200
    assert not any(c[0] == pasta for c in servidor._prompts)   # a raiz não é mais lida como v1
    assert outra in servidor._prompts


@pytest.mark.parametrize("metodo,caminho", [
    ("get", "/vozes/%2E%2E/cubo/versoes"),
    ("get", "/vozes/cubo/%2E%2E/versoes"),
    ("get", "/vozes/Cubo!/teste-lab/versoes"),
    ("delete", "/vozes/cubo/teste-lab/versoes/..%2F..%2Fcubo"),
    ("delete", "/vozes/cubo/teste-lab/versoes/%2E%2E"),
    ("delete", "/vozes/%2E%2E/vozes-omni/versoes/v1"),
])
def test_travessia_de_pasta_pelo_http_nao_acha_nada(http, servidor, metodo, caminho):
    _criar(http)
    _criar(http, nome="x", versao_de="cubo/teste-lab", ativar="false")
    r = getattr(http, metodo)(caminho, params={"cliente": "cubo"})
    assert r.status_code == 404, (r.status_code, r.text)
    pasta = servidor.VOZES_DIR / "cubo" / "teste-lab"
    assert (pasta / "versoes" / "v1").is_dir() and (pasta / "versoes" / "v2").is_dir()


def test_ativar_com_grupo_invalido_da_404(http):
    _criar(http)
    assert http.post("/vozes/..%2Fcubo/teste-lab/ativar", json={"versao": "v1", "cliente": "cubo"}).status_code \
        == 404


def test_amostra_gera_uma_vez_por_versao(http, servidor):
    _criar(http)
    r = http.post("/amostras", json={"voz_id": "cubo/teste-lab"})
    assert r.status_code == 200, r.text
    assert r.json() == {"voz_id": "cubo/teste-lab", "versao": "v1", "arquivo": "amostras/cubo/teste-lab/v1.wav",
                        "gerada": True}
    assert (servidor.VOZES_DIR / "amostras" / "cubo" / "teste-lab" / "v1.wav").is_file()
    assert servidor.modelo_falso.geracoes[-1]["texto"] == servidor.FRASE_AMOSTRA
    n = len(servidor.modelo_falso.geracoes)
    assert http.post("/amostras", json={"voz_id": "cubo/teste-lab"}).json()["gerada"] is False
    assert len(servidor.modelo_falso.geracoes) == n                       # já existia: não gera de novo
    assert http.post("/amostras", json={"voz_id": "cubo/teste-lab", "refazer": True}).json()["gerada"] is True
    _criar(http, nome="x", versao_de="cubo/teste-lab")                    # v2 ativa: amostra nova
    r = http.post("/amostras", json={"voz_id": "cubo/teste-lab"}).json()
    assert r["versao"] == "v2" and r["gerada"] is True
    lista = http.get("/vozes").json()["vozes"]
    assert next(v for v in lista if v["voz_id"] == "cubo/teste-lab")["amostra"] == "amostras/cubo/teste-lab/v2.wav"


def test_amostra_de_voz_ou_versao_que_nao_existe_da_404(http):
    _criar(http)
    assert http.post("/amostras", json={"voz_id": "cubo/nao-existe"}).status_code == 404
    assert http.post("/amostras", json={"voz_id": "cubo/teste-lab", "versao": "v9"}).status_code == 404
    assert http.post("/amostras", json={"voz_id": "../teste-lab"}).status_code == 404


def test_cliente_amostras_e_reservado(http):
    assert _criar(http, cliente="amostras").status_code == 422


def test_apagar_e_renomear_levam_a_amostra_junto(http, servidor):
    """Voz nova com o nome de uma apagada (ou renomeada) não herda a amostra velha (I2)."""
    amostras = servidor.VOZES_DIR / "amostras" / "cubo"
    _criar(http)
    assert http.post("/amostras", json={"voz_id": "cubo/teste-lab"}).status_code == 200
    assert (amostras / "teste-lab" / "v1.wav").is_file()
    assert http.delete("/vozes/Teste Lab").status_code == 200
    assert not (amostras / "teste-lab").exists()
    _criar(http)
    assert "amostra" not in next(v for v in http.get("/vozes").json()["vozes"] if v["voz_id"] == "cubo/teste-lab")
    assert http.post("/amostras", json={"voz_id": "cubo/teste-lab"}).status_code == 200
    r = http.post("/vozes/cubo/teste-lab/renomear", json={"novo_nome": "Teste Lab R", "cliente": "cubo"})
    assert r.status_code == 200
    assert not (amostras / "teste-lab").exists()
