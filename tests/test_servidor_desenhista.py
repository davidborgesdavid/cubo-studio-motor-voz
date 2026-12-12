"""Pastas e resolução de vozes do desenhista (desenhista/vozes.py).

O servidor.py importa torch/soundfile e o FastAPI dele pede python-multipart: nada disso está no ambiente do motor.
Por isso a parte de pastas fica em vozes.py (só biblioteca padrão), testada aqui direto com pastas em tmp_path.
"""
import json
import os
import threading

import pytest

from desenhista import vozes as V


def _voz(raiz, grupo, pasta, nome=None, **extra):
    destino = raiz / grupo / pasta if grupo else raiz / pasta
    destino.mkdir(parents=True)
    (destino / "referencia.wav").write_bytes(b"RIFF1234")
    voz = {"nome": nome or pasta, "idioma": "pt", "texto_referencia": "Oi.", **extra}
    (destino / "voz.json").write_text(json.dumps(voz, ensure_ascii=False), encoding="utf-8")
    return destino


@pytest.fixture
def raiz(tmp_path):
    r = tmp_path / "vozes-omni"
    _voz(r, "compartilhadas", "cubo-doce-1", "Cubo Doce 1")
    _voz(r, "ornamentare", "voz-orna", "Voz Orna")
    _voz(r, "cubo", "david", "David")
    return r


# ---- regex ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cliente,ok", [("ornamentare", True), ("x", True), ("x\n", False), ("X", False),
                                        ("../x", False), ("", False), (None, False), ("a" * 51, False)])
def test_cliente_valido_usa_fullmatch(cliente, ok):
    assert V.cliente_valido(cliente) is ok


def test_pasta_de_grupo_com_nome_invalido_e_ignorada(raiz):
    _voz(raiz, "Maiuscula", "x")
    if os.name != "nt":  # o Windows não cria pasta com quebra de linha no nome
        _voz(raiz, "intruso\n", "y")
    assert {g for g, _ in V.pastas(raiz)} == {"compartilhadas", "ornamentare", "cubo"}


# ---- resolução -----------------------------------------------------------------------------------------------

def test_resolve_por_grupo_e_slug(raiz):
    assert V.resolver(raiz, voz_id="ornamentare/voz-orna", cliente="ornamentare") == raiz / "ornamentare" / "voz-orna"
    assert V.resolver(raiz, voz_id="compartilhadas/cubo-doce-1") == raiz / "compartilhadas" / "cubo-doce-1"
    assert V.resolver(raiz, voz_id="compartilhadas/cubo-doce-1", cliente="ornamentare") is not None


@pytest.mark.parametrize("voz_id,cliente", [
    ("ornamentare/voz-orna", None),           # sem cliente: só compartilhadas
    ("ornamentare/voz-orna", "prospecta"),    # outro cliente
    ("cubo/david", "ornamentare"),
    ("ornamentare/nao-existe", "ornamentare"),
    ("ornamentare/../cubo/david", "ornamentare"),
    ("../cubo/david", None),
    ("compartilhadas/cubo-doce-1\n", None),
    ("ornamentare\n/voz-orna", "ornamentare\n"),
    ("cubo-doce-1", None),
])
def test_recusa_outro_grupo_e_ids_ruins(raiz, voz_id, cliente):
    assert V.resolver(raiz, voz_id=voz_id, cliente=cliente) is None


def test_por_nome_so_procura_no_cliente_e_compartilhadas(raiz):
    assert V.resolver(raiz, nome="Voz Orna") is None
    assert V.resolver(raiz, nome="Voz Orna", cliente="prospecta") is None
    assert V.resolver(raiz, nome="voz orna", cliente="ornamentare") == raiz / "ornamentare" / "voz-orna"
    assert V.resolver(raiz, nome="Cubo Doce 1") == raiz / "compartilhadas" / "cubo-doce-1"
    assert V.resolver(raiz, nome="David", cliente="cubo") == raiz / "cubo" / "david"


def test_slug_em_dois_grupos_avisa_e_prefere_o_do_cliente(raiz, caplog):
    _voz(raiz, "compartilhadas", "voz-orna", "Voz Orna")
    assert V.resolver(raiz, nome="Voz Orna", cliente="ornamentare") == raiz / "ornamentare" / "voz-orna"
    assert "voz-orna" in caplog.text and "mais de um grupo" in caplog.text
    assert V.resolver(raiz, nome="Voz Orna") == raiz / "compartilhadas" / "voz-orna"


def test_listar_traz_cliente_e_voz_id(raiz):
    lista = V.listar(raiz)
    assert [(v["nome"], v["cliente"], v["voz_id"]) for v in lista] == [
        ("Cubo Doce 1", "compartilhadas", "compartilhadas/cubo-doce-1"),
        ("David", "cubo", "cubo/david"),
        ("Voz Orna", "ornamentare", "ornamentare/voz-orna"),
    ]


# ---- layout antigo (VOZES_DIR/<slug>/voz.json, sem grupo) -----------------------------------------------------

def test_layout_antigo_conta_como_compartilhada(raiz):
    _voz(raiz, None, "helena", "Helena")
    assert ("Helena", "compartilhadas", "compartilhadas/helena") in [
        (v["nome"], v["cliente"], v["voz_id"]) for v in V.listar(raiz)]
    assert V.resolver(raiz, nome="Helena") == raiz / "helena"
    assert V.resolver(raiz, voz_id="compartilhadas/helena") == raiz / "helena"
    assert V.existe(raiz, "Helena")


def test_layout_antigo_perde_para_a_pasta_nova(raiz):
    _voz(raiz, None, "cubo-doce-1", "Cubo Doce 1")
    assert V.resolver(raiz, voz_id="compartilhadas/cubo-doce-1") == raiz / "compartilhadas" / "cubo-doce-1"


# ---- criação -------------------------------------------------------------------------------------------------

def _escrever(pasta, nome="Nova"):
    (pasta / "referencia.wav").write_bytes(b"RIFF")
    voz = {"nome": nome, "texto_referencia": "Oi."}
    (pasta / "voz.json").write_text(json.dumps(voz), encoding="utf-8")
    return voz


def test_criar_grava_na_pasta_final_sem_sobrar_temporaria(raiz):
    voz = V.criar(raiz, "prospecta", "Nova", _escrever)
    assert voz["nome"] == "Nova"
    assert sorted(p.name for p in (raiz / "prospecta").iterdir()) == ["nova"]
    assert V.resolver(raiz, nome="Nova", cliente="prospecta") == raiz / "prospecta" / "nova"


@pytest.mark.parametrize("nome", ["Voz Orna", "cubo doce 1"])  # nome único entre todos os grupos
def test_criar_duplicata_levanta_file_exists(raiz, nome):
    with pytest.raises(FileExistsError):
        V.criar(raiz, "prospecta", nome, _escrever)
    assert not (raiz / "prospecta").exists() or list((raiz / "prospecta").iterdir()) == []


def test_criar_falha_ao_escrever_limpa_a_temporaria(raiz):
    def quebrar(pasta):
        (pasta / "referencia.wav").write_bytes(b"RIFF")
        raise OSError("disco cheio")

    with pytest.raises(OSError):
        V.criar(raiz, "prospecta", "Nova", quebrar)
    assert list((raiz / "prospecta").iterdir()) == []


def test_criar_concorrente_so_um_vence(raiz):
    barreira = threading.Barrier(2)
    resultados = []

    def escrever(pasta):
        barreira.wait()  # os dois já passaram pela checagem rápida e escrevem ao mesmo tempo
        return _escrever(pasta)

    def tentar():
        try:
            V.criar(raiz, "prospecta", "Nova", escrever)
            resultados.append("ok")
        except FileExistsError:
            resultados.append("409")

    fios = [threading.Thread(target=tentar) for _ in range(2)]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert sorted(resultados) == ["409", "ok"]
    assert [p.name for p in (raiz / "prospecta").iterdir()] == ["nova"]


def test_temporaria_nao_aparece_como_voz(raiz):
    _voz(raiz, "prospecta", ".nova.tmp-abc", "Nova")
    assert V.resolver(raiz, nome="Nova", cliente="prospecta") is None
    assert "Nova" not in [v["nome"] for v in V.listar(raiz)]


# ---- cache de prompt -----------------------------------------------------------------------------------------

def test_chave_do_prompt_muda_com_a_referencia(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    antes = V.chave_prompt(pasta)
    (pasta / "referencia.wav").write_bytes(b"RIFF-outra-referencia")
    depois = V.chave_prompt(pasta)
    assert antes != depois and antes[0] == depois[0]


def test_nome_do_voz_json_diferente_da_pasta_avisa(raiz, caplog):
    pasta = _voz(raiz, "compartilhadas", "marta", "Outro Nome")
    voz = V.ler_voz(pasta)
    assert voz["nome"] == "Outro Nome"
    assert "marta" in caplog.text and "Outro Nome" in caplog.text
    assert V.resolver(raiz, nome="marta") == pasta  # resolve pelo nome da pasta


# ---- velocidade padrão ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("valor,efetiva", [(0.9, 0.9), (2, 2.0), (None, None), (0.4, None), (True, None),
                                           ("0.9", None), (float("nan"), None)])
def test_velocidade_padrao(valor, efetiva):
    assert V.velocidade_padrao({"nome": "X", "velocidade": valor}) == efetiva


@pytest.mark.parametrize("pedida,esperada", [(None, 0.9), (1.3, 1.3)])
def test_velocidade_do_pedido_vence_a_padrao(pedida, esperada):
    assert V.velocidade_efetiva(pedida, {"nome": "X", "velocidade": 0.9}) == esperada


# ---- amostras globais (biblioteca de vozes, 12/12/2026) ---------------------------------------------------------

def test_amostras_nao_e_grupo_de_vozes(raiz):
    assert V.cliente_valido("amostras") is False
    (raiz / "amostras" / "compartilhadas" / "cubo-doce-1").mkdir(parents=True)
    assert "amostras" not in {g for g, _ in V.pastas(raiz)}


def test_caminho_e_gravacao_da_amostra(raiz):
    destino = V.caminho_amostra(raiz, "compartilhadas/cubo-doce-1", "v1")
    assert destino == raiz / "amostras" / "compartilhadas" / "cubo-doce-1" / "v1.wav"
    V.gravar_amostra(destino, b"RIFF")
    assert destino.read_bytes() == b"RIFF" and not list(destino.parent.glob(".*"))
    for voz_id, versao in [("../x", "v1"), ("compartilhadas/../x", "v1"), ("compartilhadas/x", "2"),
                           ("amostras/x", "v1"), ("a/b/c", "v1"), ("Compartilhadas/x", "v1")]:
        assert V.caminho_amostra(raiz, voz_id, versao) is None, voz_id


def test_listar_traz_a_amostra_da_versao_ativa(raiz):
    doce = next(v for v in V.listar(raiz) if v["voz_id"] == "compartilhadas/cubo-doce-1")
    assert "amostra" not in doce
    V.gravar_amostra(V.caminho_amostra(raiz, "compartilhadas/cubo-doce-1", "v1"), b"RIFF")
    doce = next(v for v in V.listar(raiz) if v["voz_id"] == "compartilhadas/cubo-doce-1")
    assert doce["amostra"] == "amostras/compartilhadas/cubo-doce-1/v1.wav"
