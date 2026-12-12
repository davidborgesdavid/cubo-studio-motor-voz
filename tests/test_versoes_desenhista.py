"""Versões das vozes do desenhista (desenhista/vozes.py): layout <grupo>/<slug>/versoes/vN/, migração preguiçosa
das vozes antigas (lidas como v1), ativar, renomear e apagar versão. Só pastas em tmp_path, sem torch."""
import json
import threading

import pytest

from desenhista import vozes as V


def _voz(raiz, grupo, pasta, nome=None, **extra):
    destino = raiz / grupo / pasta
    destino.mkdir(parents=True)
    (destino / "referencia.wav").write_bytes(b"RIFF-original")
    voz = {"nome": nome or pasta, "idioma": "pt", "texto_referencia": "Oi.", **extra}
    (destino / "voz.json").write_text(json.dumps(voz, ensure_ascii=False), encoding="utf-8")
    return destino


def _ler(caminho):
    return json.loads(caminho.read_text(encoding="utf-8"))


@pytest.fixture
def raiz(tmp_path):
    r = tmp_path / "vozes-omni"
    _voz(r, "compartilhadas", "cubo-doce-1", "Cubo Doce 1",
         descricao="Voz desenhada (OmniVoice, semente 7, 2026-12-04T10:00:00+00:00): female, young adult",
         velocidade=0.9, criada_em="2026-12-04T10:00:00+00:00")
    _voz(r, "ornamentare", "voz-orna", "Voz Orna",
         descricao="Consentimento declarado via cubo-studio em 2026-12-05T10:00:00+00:00.")
    return r


def _escrever(texto="Nova referência.", conteudo=b"RIFF-nova", **meta):
    def escrever(pasta):
        (pasta / "referencia.wav").write_bytes(conteudo)
        return {"texto_referencia": texto, "idioma": "pt", **meta}
    return escrever


# ---- leitura de voz antiga (sem versões) -----------------------------------------------------------------------

def test_voz_antiga_e_lida_como_v1_sem_mexer_nos_arquivos(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    antes = sorted(p.name for p in pasta.iterdir())
    assert V.versoes(pasta) == ["v1"]
    assert V.ativa(pasta) == "v1"
    assert V.pasta_versao(pasta, "v1") == pasta
    assert V.pasta_versao(pasta, "v2") is None
    assert sorted(p.name for p in pasta.iterdir()) == antes


def test_metadados_estruturados_inferidos_da_descricao_antiga(raiz):
    desenhada = V.meta_versao(raiz / "compartilhadas" / "cubo-doce-1", "v1")
    assert desenhada["origem"] == "desenhada"
    assert desenhada["semente"] == 7 and desenhada["atributos"] == "female, young adult"
    assert desenhada["versao"] == "v1" and desenhada["velocidade"] == 0.9
    assert desenhada["descricao"].startswith("Voz desenhada (")
    clonada = V.meta_versao(raiz / "ornamentare" / "voz-orna", "v1")
    assert clonada["origem"] == "clonada" and clonada["semente"] is None


def test_listar_traz_ativa_versoes_e_origem(raiz):
    lista = {v["voz_id"]: v for v in V.listar(raiz)}
    doce = lista["compartilhadas/cubo-doce-1"]
    assert (doce["nome"], doce["ativa"], doce["versoes"], doce["origem"]) == ("Cubo Doce 1", "v1", 1, "desenhada")
    assert doce["velocidade"] == 0.9
    assert lista["ornamentare/voz-orna"]["origem"] == "clonada"


# ---- nova versão -----------------------------------------------------------------------------------------------

def test_nova_versao_migra_a_antiga_para_v1_e_cria_v2_ativa(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    meta = V.nova_versao(pasta, _escrever(origem="desenhada", atributos="male", semente=3, nota="mais grave"))
    assert meta["versao"] == "v2" and meta["origem"] == "desenhada" and meta["nota"] == "mais grave"
    assert V.versoes(pasta) == ["v1", "v2"] and V.ativa(pasta) == "v2"
    # a v1 é cópia fiel da voz antiga; a referência original continua na raiz
    assert (pasta / "versoes" / "v1" / "referencia.wav").read_bytes() == b"RIFF-original"
    assert (pasta / "referencia.wav").read_bytes() == b"RIFF-original"
    v1 = _ler(pasta / "versoes" / "v1" / "voz.json")
    assert v1["texto_referencia"] == "Oi." and v1["origem"] == "desenhada" and v1["semente"] == 7
    raiz_json = _ler(pasta / "voz.json")
    assert raiz_json["nome"] == "Cubo Doce 1" and raiz_json["ativa"] == "v2"
    assert raiz_json["texto_referencia"] == "Oi."  # campos antigos da raiz ficam (rollback do código antigo)
    assert V.pasta_versao(pasta, "v2") == pasta / "versoes" / "v2"
    assert "criada_em" in meta


def test_nova_versao_sem_ativar_mantem_a_ativa(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    V.nova_versao(pasta, _escrever(), ativar=False)
    assert V.ativa(pasta) == "v1"
    assert V.pasta_versao(pasta, "v1") == pasta / "versoes" / "v1"


def test_listar_usa_os_metadados_da_ativa(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    V.nova_versao(pasta, _escrever(texto="Segunda.", origem="clonada", velocidade=1.2))
    doce = next(v for v in V.listar(raiz) if v["voz_id"] == "compartilhadas/cubo-doce-1")
    assert (doce["nome"], doce["ativa"], doce["versoes"], doce["origem"], doce["texto_referencia"],
            doce["velocidade"]) == ("Cubo Doce 1", "v2", 2, "clonada", "Segunda.", 1.2)


def test_falha_ao_escrever_versao_nao_deixa_sobra(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"

    def quebrar(p):
        (p / "referencia.wav").write_bytes(b"x")
        raise OSError("disco cheio")

    with pytest.raises(OSError):
        V.nova_versao(pasta, quebrar)
    assert V.versoes(pasta) == ["v1"] and V.ativa(pasta) == "v1"
    assert [p.name for p in (pasta / "versoes").iterdir()] == ["v1"]


def test_versoes_concorrentes_ganham_numeros_diferentes(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    fios = [threading.Thread(target=V.nova_versao, args=(pasta, _escrever())) for _ in range(4)]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert V.versoes(pasta) == ["v1", "v2", "v3", "v4", "v5"]


def test_numero_de_versao_apagada_nao_e_reusado(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    V.nova_versao(pasta, _escrever(), ativar=False)
    V.apagar_versao(pasta, "v2")
    assert V.nova_versao(pasta, _escrever())["versao"] == "v3"


# ---- referência usada na fala ---------------------------------------------------------------------------------

def test_referencia_da_ativa_e_de_versao_pedida(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    V.nova_versao(pasta, _escrever(texto="Segunda."))
    caminho, meta = V.referencia(pasta)
    assert caminho == pasta / "versoes" / "v2" and meta["texto_referencia"] == "Segunda."
    caminho, meta = V.referencia(pasta, "v1")
    assert caminho == pasta / "versoes" / "v1" and meta["texto_referencia"] == "Oi."
    assert V.referencia(pasta, "v9") is None


def test_referencia_de_voz_antiga_e_a_raiz(raiz):
    pasta = raiz / "ornamentare" / "voz-orna"
    caminho, meta = V.referencia(pasta)
    assert caminho == pasta and meta["texto_referencia"] == "Oi."


def test_chave_do_prompt_difere_por_versao(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    V.nova_versao(pasta, _escrever())
    assert V.chave_prompt(V.pasta_versao(pasta, "v1")) != V.chave_prompt(V.pasta_versao(pasta, "v2"))


# ---- ativar / apagar --------------------------------------------------------------------------------------------

def test_ativar_troca_a_ativa(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    V.nova_versao(pasta, _escrever())
    V.ativar(pasta, "v1")
    assert V.ativa(pasta) == "v1"
    with pytest.raises(KeyError):
        V.ativar(pasta, "v7")


def test_ativar_v1_de_voz_antiga_nao_migra(raiz):
    pasta = raiz / "ornamentare" / "voz-orna"
    V.ativar(pasta, "v1")
    assert not (pasta / "versoes").exists()


def test_apagar_versao(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    V.nova_versao(pasta, _escrever())
    with pytest.raises(ValueError, match="ativa"):
        V.apagar_versao(pasta, "v2")
    V.apagar_versao(pasta, "v1")
    assert V.versoes(pasta) == ["v2"]
    assert (pasta / "referencia.wav").read_bytes() == b"RIFF-original"  # a original nunca sai
    with pytest.raises(KeyError):
        V.apagar_versao(pasta, "v1")


def test_apagar_a_unica_e_recusado(raiz):
    pasta = raiz / "ornamentare" / "voz-orna"
    with pytest.raises(ValueError, match="única"):
        V.apagar_versao(pasta, "v1")
    assert (pasta / "referencia.wav").is_file()


@pytest.mark.parametrize("versao", ["v0", "1", "v1/../x", "V1", "v01"])
def test_versao_invalida_nao_resolve(raiz, versao):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    V.nova_versao(pasta, _escrever())
    assert V.pasta_versao(pasta, versao) is None


def test_info_versoes(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    V.nova_versao(pasta, _escrever(nota="teste"), ativar=False)
    info = V.info_versoes(pasta, "compartilhadas")
    assert (info["nome"], info["voz_id"], info["cliente"], info["ativa"]) == (
        "Cubo Doce 1", "compartilhadas/cubo-doce-1", "compartilhadas", "v1")
    assert [(v["versao"], v["ativa"]) for v in info["versoes"]] == [("v1", True), ("v2", False)]
    assert info["versoes"][1]["nota"] == "teste"


# ---- renomear --------------------------------------------------------------------------------------------------

def test_renomear_move_a_pasta_e_guarda_o_nome(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    V.nova_versao(pasta, _escrever())
    nova = V.renomear(raiz, pasta, "Cubo Doce Nova")
    assert nova == raiz / "compartilhadas" / "cubo-doce-nova" and not pasta.exists()
    assert _ler(nova / "voz.json")["nome"] == "Cubo Doce Nova"
    assert V.versoes(nova) == ["v1", "v2"] and V.ativa(nova) == "v2"


def test_renomear_so_maiusculas_mantem_a_pasta(raiz):
    pasta = raiz / "ornamentare" / "voz-orna"
    assert V.renomear(raiz, pasta, "VOZ ORNA") == pasta
    assert _ler(pasta / "voz.json")["nome"] == "VOZ ORNA"


@pytest.mark.parametrize("nome", ["Voz Orna", "voz-orna", "  "])
def test_renomear_para_nome_de_outra_voz_ou_vazio(raiz, nome):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    with pytest.raises((FileExistsError, ValueError)):
        V.renomear(raiz, pasta, nome)
    assert pasta.is_dir()


# ---- donos ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("voz_id,cliente,ok", [
    ("ornamentare/voz-orna", "ornamentare", True),
    ("ornamentare/voz-orna", None, False),
    ("ornamentare/voz-orna", "prospecta", False),
    ("compartilhadas/cubo-doce-1", None, True),
    ("compartilhadas/cubo-doce-1", "ornamentare", False),  # vê, mas não é dona
])
def test_da_dona(raiz, voz_id, cliente, ok):
    assert (V.da_dona(raiz, voz_id, cliente) is not None) is ok


def test_metadados_do_pedido():
    assert V.metadados(origem="desenhada", atributos=" male ", semente=3, nota="", velocidade=None) == {
        "origem": "desenhada", "atributos": "male", "semente": 3, "nota": None, "velocidade": None}
    assert V.metadados(origem="", atributos="", semente=None, nota="x", velocidade=1.1)["origem"] is None


@pytest.mark.parametrize("campos", [{"origem": "inventada"}, {"velocidade": 2.5}, {"semente": -1},
                                    {"nota": "x" * 301}])
def test_metadados_invalidos(campos):
    base = {"origem": "clonada", "atributos": "", "semente": None, "nota": "", "velocidade": None}
    with pytest.raises(ValueError):
        V.metadados(**(base | campos))


def test_gravar_json_e_atomico(tmp_path):
    destino = tmp_path / "x.json"
    V.gravar_json(destino, {"a": 1})
    V.gravar_json(destino, {"a": 2})
    assert _ler(destino) == {"a": 2}
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


# ---- revisão de 10/12: versoes/ vazia, raiz ilegível, destino ocupado e queda no meio da migração ---------------

@pytest.mark.parametrize("lixo", [None, "lixo", "v1"])  # vazia, só pasta estranha, v1 incompleta (sem voz.json)
def test_versoes_sem_vn_valida_cai_para_a_raiz(raiz, lixo):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    (pasta / "versoes").mkdir()
    if lixo:
        (pasta / "versoes" / lixo).mkdir()
    assert V.versoes(pasta) == ["v1"] and V.ativa(pasta) == "v1"
    assert V.pasta_versao(pasta, "v1") == pasta
    assert V.referencia(pasta)[0] == pasta
    assert V.nova_versao(pasta, _escrever())["versao"] == "v2"
    assert V.versoes(pasta) == ["v1", "v2"] and V.ativa(pasta) == "v2"
    assert (pasta / "versoes" / "v1" / "referencia.wav").read_bytes() == b"RIFF-original"


def test_nova_versao_com_raiz_ilegivel_levanta_erro_e_nao_regrava(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    V.nova_versao(pasta, _escrever())
    (pasta / "voz.json").write_text("{quebrado", encoding="utf-8")
    with pytest.raises(ValueError):
        V.nova_versao(pasta, _escrever())
    assert (pasta / "voz.json").read_text(encoding="utf-8") == "{quebrado"
    assert V.versoes(pasta) == ["v1", "v2"]


def test_renomear_nao_sobrescreve_pasta_existente(raiz, monkeypatch):
    """No Linux, os.rename troca uma pasta vazia de destino sem erro; o renomear tem de recusar antes."""
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    sobra = raiz / "compartilhadas" / "cubo-doce-nova"   # pasta sem voz.json: existe() não a vê
    sobra.mkdir()
    rename = V.os.rename

    def rename_posix(origem, destino):
        destino = type(sobra)(destino)
        if destino.is_dir() and not any(destino.iterdir()):
            destino.rmdir()
        rename(origem, destino)

    monkeypatch.setattr(V.os, "rename", rename_posix)
    with pytest.raises(FileExistsError):
        V.renomear(raiz, pasta, "Cubo Doce Nova")
    assert pasta.is_dir() and sobra.is_dir() and not (sobra / "voz.json").exists()


def test_queda_antes_do_rename_da_migracao_nao_atrapalha(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    sobra = pasta / ".versoes.tmp-abc" / "v1"                # o processo caiu com a cópia pela metade
    sobra.mkdir(parents=True)
    (sobra / "referencia.wav").write_bytes(b"RIFF-orig")
    assert V.versoes(pasta) == ["v1"] and V.pasta_versao(pasta, "v1") == pasta
    assert V.nova_versao(pasta, _escrever())["versao"] == "v2"
    assert V.versoes(pasta) == ["v1", "v2"]


def test_queda_depois_do_rename_da_migracao_se_recupera(raiz):
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    v1 = pasta / "versoes" / "v1"                            # versoes/ pronta, mas a raiz não ganhou ativa
    v1.mkdir(parents=True)
    (v1 / "referencia.wav").write_bytes(b"RIFF-original")
    (v1 / "voz.json").write_text(json.dumps({"texto_referencia": "Oi.", "versao": "v1"}), encoding="utf-8")
    assert "ativa" not in _ler(pasta / "voz.json")
    assert V.versoes(pasta) == ["v1"] and V.ativa(pasta) == "v1"
    assert V.nova_versao(pasta, _escrever())["versao"] == "v2"
    raiz_json = _ler(pasta / "voz.json")
    assert raiz_json["ativa"] == "v2" and raiz_json["ultima_versao"] == 2 and raiz_json["nome"] == "Cubo Doce 1"


def test_renomear_apaga_a_amostra_do_slug_antigo(raiz):
    """A amostra velha não pode ser servida a uma voz nova que reuse o nome antigo (I2)."""
    pasta = raiz / "compartilhadas" / "cubo-doce-1"
    velha = raiz / V.PASTA_AMOSTRAS / "compartilhadas" / "cubo-doce-1"
    velha.mkdir(parents=True)
    (velha / "v1.wav").write_bytes(b"RIFF-amostra")
    outra = raiz / V.PASTA_AMOSTRAS / "ornamentare" / "voz-orna"
    outra.mkdir(parents=True)
    (outra / "v1.wav").write_bytes(b"RIFF-outra")
    V.renomear(raiz, pasta, "Cubo Doce Nova")
    assert not velha.exists()
    assert (outra / "v1.wav").is_file()


def test_renomear_sem_trocar_o_slug_mantem_a_amostra(raiz):
    pasta = raiz / "ornamentare" / "voz-orna"
    amostra = raiz / V.PASTA_AMOSTRAS / "ornamentare" / "voz-orna"
    amostra.mkdir(parents=True)
    (amostra / "v1.wav").write_bytes(b"RIFF-amostra")
    V.renomear(raiz, pasta, "VOZ ORNA")
    assert (amostra / "v1.wav").is_file()
