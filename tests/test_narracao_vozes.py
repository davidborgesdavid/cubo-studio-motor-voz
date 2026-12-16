"""Cadastro das vozes da narração: lista curada da ElevenLabs no volume e vozes OmniVoice da biblioteca."""
import json

import pytest

from motor.base import ErroDeJob
from motor.narracao_vozes import ELVIS, CadastroVozes, VozInvalida, cliente_valido, da_biblioteca, slug

BIBLIOTECA = [
    {"nome": "Prospecta - Jornalista", "cliente": "compartilhadas", "voz_id": "compartilhadas/prospecta-jornalista",
     "ativa": "v1", "amostra": "amostras/compartilhadas/prospecta-jornalista/v1.wav"},
    {"nome": "Voz Orna", "cliente": "ornamentare", "voz_id": "ornamentare/voz-orna", "ativa": "v2"},
    {"nome": "Antiga sem id", "cliente": "compartilhadas"},
]
JORNALISTA = {"slug": "jornalista-eleven", "nome": "Jornalista (ElevenLabs)", "motor": "elevenlabs",
              "voice_id": "JornalistaVoz1234567", "modelo": "eleven_v3", "dono": "prospecta", "criada_em": None}
JORNAL_OMNI = "omnivoice:compartilhadas/prospecta-jornalista"


def _acrescentar(caminho, dados):
    with caminho.open("a") as f:
        f.write(json.dumps(dados) + "\n")


def novo(pasta, *registros):
    pasta.mkdir(parents=True, exist_ok=True)
    cad = CadastroVozes(pasta, gravar_json=lambda c, d: c.write_text(json.dumps(d)),
                        gravar_bytes=lambda c, b: c.write_bytes(b), acrescentar=_acrescentar)
    cad.garantir()
    if registros:
        (pasta / "vozes.json").write_text(json.dumps({"vozes": [dict(ELVIS), *registros]}))
    return cad


def recusa(codigo, f, *a, **kw):
    with pytest.raises(ErroDeJob) as e:
        f(*a, **kw)
    assert e.value.codigo == codigo
    return e.value


def test_sem_arquivo_nasce_com_a_elvis_e_nao_sobrescreve(tmp_path):
    cad = novo(tmp_path / "narracao")
    d = json.loads((tmp_path / "narracao" / "vozes.json").read_text())
    assert d == {"vozes": [{"slug": "elvis", "nome": "Elvis", "motor": "elevenlabs", "voice_id": "zNEsdgTUa3ndwKry8Xcq",
                            "modelo": "eleven_v3", "dono": "compartilhadas", "criada_em": None}]}
    (tmp_path / "narracao" / "vozes.json").write_text(json.dumps({"vozes": [dict(ELVIS), JORNALISTA]}))
    cad.garantir()
    assert [v.voz for v in cad.eleven()] == ["elvis", "jornalista-eleven"]
    assert (tmp_path / "narracao" / "amostras").is_dir()


def test_elvis_resolve_com_a_mesma_chave_de_antes(tmp_path):
    v = novo(tmp_path / "n").resolver("elvis", "cubo", lambda: pytest.fail("slug não lista a OmniVoice"))
    assert (v.voz, v.motor, v.voz_id, v.modelo, v.dono) == (
        "elvis", "elevenlabs", "zNEsdgTUa3ndwKry8Xcq", "eleven_v3", "compartilhadas")


def test_disponiveis_filtra_pelo_dono(tmp_path):
    cad = novo(tmp_path / "n", JORNALISTA)
    assert [v.voz for v in cad.disponiveis("prospecta", BIBLIOTECA)] == ["elvis", "jornalista-eleven", JORNAL_OMNI]
    assert [v.voz for v in cad.disponiveis("ornamentare", BIBLIOTECA)] == [
        "elvis", JORNAL_OMNI, "omnivoice:ornamentare/voz-orna"]
    assert [v.voz for v in cad.disponiveis(None, BIBLIOTECA)] == ["elvis", JORNAL_OMNI]


def test_voz_publica_traz_a_amostra(tmp_path):
    cad = novo(tmp_path / "n", JORNALISTA)
    (tmp_path / "n" / "amostras" / "jornalista-eleven.mp3").write_bytes(b"ID3")
    pub = {v.voz: v.publica() for v in cad.disponiveis("prospecta", BIBLIOTECA)}
    assert pub["elvis"] == {"voz": "elvis", "nome": "Elvis", "motor": "elevenlabs", "dono": "compartilhadas"}
    assert pub["jornalista-eleven"]["amostra_url"] == "narracao/amostras/jornalista-eleven.mp3"
    assert pub[JORNAL_OMNI] == {"voz": JORNAL_OMNI, "nome": "Prospecta - Jornalista", "motor": "omnivoice",
                                "dono": "compartilhadas",
                                "amostra_url": "vozes-omni/amostras/compartilhadas/prospecta-jornalista/v1.wav"}


def test_omnivoice_resolve_com_a_versao_ativa(tmp_path):
    v = novo(tmp_path / "n").resolver("omnivoice:ornamentare/voz-orna", "ornamentare", lambda: BIBLIOTECA)
    assert (v.motor, v.voz_id, v.modelo, v.omni_id, v.versao) == (
        "omnivoice", "omnivoice:ornamentare/voz-orna", "omnivoice-v2", "ornamentare/voz-orna", "v2")
    assert v.na_cena() == {"voz": "omnivoice:ornamentare/voz-orna", "motor": "omnivoice",
                           "voz_id": "omnivoice:ornamentare/voz-orna", "modelo": "omnivoice-v2",
                           "omni_id": "ornamentare/voz-orna", "versao": "v2"}


@pytest.mark.parametrize("voz", ["omnivoice:ornamentare/voz-orna", "jornalista-eleven", "thalita", "omnivoice:x"])
def test_voz_de_outra_marca_ou_desconhecida_e_invalida_com_a_lista(tmp_path, voz):
    cad = novo(tmp_path / "n", JORNALISTA)
    e = recusa("VOZ_INVALIDA", cad.resolver, voz, "cubo", lambda: BIBLIOTECA)
    assert isinstance(e, VozInvalida)
    assert e.vozes == ["elvis", JORNAL_OMNI]
    assert voz not in e.mensagem


def test_omnivoice_fora_do_ar_ainda_recusa_com_as_elevenlabs(tmp_path):
    def fora():
        raise ErroDeJob("OMNIVOICE_INDISPONIVEL", "fora")
    cad = novo(tmp_path / "n")
    recusa("OMNIVOICE_INDISPONIVEL", cad.resolver, JORNAL_OMNI, "cubo", fora)
    assert recusa("VOZ_INVALIDA", cad.resolver, "thalita", "cubo", fora).vozes == ["elvis"]


def test_biblioteca_sem_voz_id_fica_de_fora():
    assert da_biblioteca({"nome": "x", "cliente": "compartilhadas"}) is None


def test_cadastro_ilegivel_segue_so_com_a_elvis_e_nao_aceita_cadastro(tmp_path, caplog):
    """Arquivo ilegível não derruba a narração: a leitura segue só com a Elvis (log de erro). Cadastrar continua
    recusando, sem sobrescrever o arquivo (os cadastros que ele tinha não se perdem)."""
    cad = novo(tmp_path / "n")
    (tmp_path / "n" / "vozes.json").write_text("{quebrado")
    with caplog.at_level("ERROR"):
        assert [v.voz for v in cad.eleven()] == ["elvis"]
    assert "ilegível" in caplog.text
    assert cad.resolver("elvis", "cubo", lambda: []).voz_id == ELVIS["voice_id"]
    assert [v.voz for v in cad.disponiveis("prospecta", [])] == ["elvis"]
    recusa("NARRACAO_FALHOU", cad.achar, "NovaVoz123456789012", "Locutor Novo", "prospecta", "eleven_v3")
    recusa("NARRACAO_FALHOU", cad.gravar, "NovaVoz123456789012", "Locutor Novo", "prospecta", "eleven_v3", 1.0)
    assert (tmp_path / "n" / "vozes.json").read_text() == "{quebrado"


@pytest.mark.parametrize("cliente,ok", [("prospecta", True), ("cubo", True), ("vozes", False),
                                        ("Maiuscula", False), ("", False), (None, False)])
def test_cliente_valido(cliente, ok):
    assert cliente_valido(cliente) is ok


def test_slug():
    assert slug("Jornalista (ElevenLabs)") == "jornalista-elevenlabs"
    assert slug("  Voz Ágil ") == "voz-agil"
    assert slug("!!!") == ""


def test_dono_omnivoice_vem_do_grupo_e_nao_do_campo_cliente():
    sem = da_biblioteca({"nome": "x", "voz_id": "ornamentare/voz-orna", "ativa": "v1"})
    assert sem.dono == "ornamentare"
    diverge = da_biblioteca({"nome": "x", "cliente": "compartilhadas", "voz_id": "ornamentare/voz-orna", "ativa": "v1"})
    assert diverge.dono == "ornamentare"


@pytest.mark.parametrize("ativa", [None, "", "abc", 3])
def test_voz_sem_versao_ativa_valida_fica_de_fora(ativa):
    assert da_biblioteca({"nome": "x", "voz_id": "ornamentare/voz-orna", "ativa": ativa}) is None


def test_por_slug_inexistente_e_voz_invalida(tmp_path):
    e = recusa("VOZ_INVALIDA", novo(tmp_path / "n", JORNALISTA).por_slug, "thalita")
    assert e.vozes == ["elvis", "jornalista-eleven"]


@pytest.mark.parametrize("conteudo", [
    {"vozes": {}}, {"vozes": "elvis"}, [], {"outro": 1}, {"vozes": [1]},
    {"vozes": [{"slug": "x"}]},
    {"vozes": [{**JORNALISTA, "slug": "Maiuscula"}]},
    {"vozes": [{**JORNALISTA, "dono": "Dono Ruim"}]},
    {"vozes": [{**JORNALISTA, "voice_id": "curto"}]},
    {"vozes": [{**JORNALISTA, "motor": "omnivoice"}]},
    {"vozes": [JORNALISTA, JORNALISTA]},
])
def test_cadastro_com_esquema_errado_e_ilegivel(tmp_path, conteudo):
    cad = novo(tmp_path / "n")
    (tmp_path / "n" / "vozes.json").write_text(json.dumps(conteudo))
    assert [v.voz for v in cad.eleven()] == ["elvis"]
    recusa("NARRACAO_FALHOU", cad.achar, "NovaVoz123456789012", "Locutor Novo", "prospecta", "eleven_v3")


def test_lista_vazia_nao_some_com_a_elvis(tmp_path):
    cad = novo(tmp_path / "n")
    (tmp_path / "n" / "vozes.json").write_text(json.dumps({"vozes": []}))
    assert [v.voz for v in cad.eleven()] == ["elvis"]


def test_garantir_cria_pastas_intermediarias(tmp_path):
    CadastroVozes(tmp_path / "a" / "b", gravar_json=lambda c, d: c.write_text(json.dumps(d)),
                  gravar_bytes=lambda c, b: c.write_bytes(b), acrescentar=_acrescentar).garantir()
    assert (tmp_path / "a" / "b" / "amostras").is_dir()


@pytest.mark.parametrize("voz", [None, 3, ["elvis"]])
def test_voz_que_nao_e_texto_e_invalida(tmp_path, voz):
    assert recusa("VOZ_INVALIDA", novo(tmp_path / "n").resolver, voz, "cubo", lambda: BIBLIOTECA).vozes == [
        "elvis", JORNAL_OMNI]


def test_resolver_le_o_arquivo_uma_vez(tmp_path):
    cad = novo(tmp_path / "n", JORNALISTA)
    lidas = []
    original = cad._registros
    cad._registros = lambda: lidas.append(1) or original()
    recusa("VOZ_INVALIDA", cad.resolver, "thalita", "prospecta", lambda: BIBLIOTECA)
    assert len(lidas) == 1


def test_achar_confere_o_pedido(tmp_path):
    cad = novo(tmp_path / "n", JORNALISTA)
    assert cad.achar("NovaVoz123456789012", "Locutor Novo", "prospecta", "eleven_v3") is None
    assert cad.achar("JornalistaVoz1234567", "Jornalista Eleven", "prospecta", "eleven_v3") == JORNALISTA
    recusa("VOZ_JA_EXISTE", cad.achar, "OutraVoz12345678901", "Jornalista Eleven", "prospecta", "eleven_v3")
    recusa("VOZ_JA_EXISTE", cad.achar, "JornalistaVoz1234567", "Outro Nome", "prospecta", "eleven_v3")
    recusa("VOZ_JA_EXISTE", cad.achar, "zNEsdgTUa3ndwKry8Xcq", "Elvis", "prospecta", "eleven_v3")


@pytest.mark.parametrize("voice_id,nome,dono,modelo", [
    ("../voices", "Nome", "prospecta", "eleven_v3"), ("curto", "Nome", "prospecta", "eleven_v3"),
    ("NovaVoz123456789012", "", "prospecta", "eleven_v3"), ("NovaVoz123456789012", "!!!", "prospecta", "eleven_v3"),
    ("NovaVoz123456789012", "x" * 61, "prospecta", "eleven_v3"),
    ("NovaVoz123456789012", "Nome", "Prospecta", "eleven_v3"), ("NovaVoz123456789012", "Nome", "vozes", "eleven_v3"),
    ("NovaVoz123456789012", "Nome", "prospecta", "gpt-4"),
])
def test_achar_recusa_entrada_ruim(tmp_path, voice_id, nome, dono, modelo):
    recusa("ENTRADA_INVALIDA", novo(tmp_path / "n").achar, voice_id, nome, dono, modelo)


def test_gravar_e_amostra(tmp_path):
    cad = novo(tmp_path / "n")
    r = cad.gravar("NovaVoz123456789012", " Locutor Novo ", "compartilhadas", "eleven_v3", 1_800_000_000.0)
    assert r == {"slug": "locutor-novo", "nome": "Locutor Novo", "motor": "elevenlabs",
                 "voice_id": "NovaVoz123456789012", "modelo": "eleven_v3", "dono": "compartilhadas",
                 "criada_em": 1_800_000_000.0}
    assert [v.voz for v in cad.eleven()] == ["elvis", "locutor-novo"]
    assert not cad.tem_amostra("locutor-novo")
    cad.gravar_amostra("locutor-novo", b"ID3", {"voz": "locutor-novo", "creditos": 262})
    assert cad.tem_amostra("locutor-novo")
    assert cad.por_slug("locutor-novo").amostra_url == "narracao/amostras/locutor-novo.mp3"
    linhas = (tmp_path / "n" / "amostras" / "gastos.jsonl").read_text().splitlines()
    assert [json.loads(x)["creditos"] for x in linhas] == [262]


def test_gravar_duas_vezes_igual_grava_um_registro_so(tmp_path):
    cad = novo(tmp_path / "n")
    a = cad.gravar("NovaVoz123456789012", "Locutor Novo", "prospecta", "eleven_v3", 1.0)
    b = cad.gravar("NovaVoz123456789012", "Locutor Novo", "prospecta", "eleven_v3", 2.0)
    assert a == b
    assert [v.voz for v in cad.eleven()] == ["elvis", "locutor-novo"]


def test_gravar_recusa_conflito_mesmo_sem_achar(tmp_path):
    cad = novo(tmp_path / "n")
    cad.gravar("NovaVoz123456789012", "Locutor Novo", "prospecta", "eleven_v3", 1.0)
    recusa("VOZ_JA_EXISTE", cad.gravar, "OutraVoz12345678901", "Locutor Novo", "prospecta", "eleven_v3", 2.0)
    recusa("VOZ_JA_EXISTE", cad.gravar, "NovaVoz123456789012", "Outro", "prospecta", "eleven_v3", 2.0)
    recusa("ENTRADA_INVALIDA", cad.gravar, "curto", "Outro", "prospecta", "eleven_v3", 2.0)
    assert [v.voz for v in cad.eleven()] == ["elvis", "locutor-novo"]


def test_trava_e_reentrante_para_o_ciclo_da_tarefa_9(tmp_path):
    cad = novo(tmp_path / "n")
    with cad.trava:
        assert cad.achar("NovaVoz123456789012", "Locutor Novo", "prospecta", "eleven_v3") is None
        cad.gravar("NovaVoz123456789012", "Locutor Novo", "prospecta", "eleven_v3", 1.0)
    assert len(cad.eleven()) == 2


def test_achar_com_arquivo_ilegivel_propaga(tmp_path):
    cad = novo(tmp_path / "n")
    (tmp_path / "n" / "vozes.json").write_text("{nao e json")
    recusa("NARRACAO_FALHOU", cad.achar, "NovaVoz123456789012", "Locutor Novo", "prospecta", "eleven_v3")


@pytest.mark.parametrize("s", ["../x", "A", "", "a/b", "-a"])
def test_amostra_recusa_slug_invalido(tmp_path, s):
    cad = novo(tmp_path / "n")
    recusa("ENTRADA_INVALIDA", cad.tem_amostra, s)
    recusa("ENTRADA_INVALIDA", cad.gravar_amostra, s, b"ID3", {})


def test_mesmo_voice_id_com_outro_nome_diz_o_nome_que_ja_existe(tmp_path):
    """A mensagem diz como a voz já está cadastrada e que repetir com esse nome completa a amostra que faltar."""
    cad = novo(tmp_path / "n", JORNALISTA)
    e = recusa("VOZ_JA_EXISTE", cad.achar, "JornalistaVoz1234567", "Outro Nome", "prospecta", "eleven_v3")
    assert "`jornalista-eleven`" in e.mensagem and "Jornalista (ElevenLabs)" in e.mensagem
    assert "completa a amostra" in e.mensagem
    # de outro dono: nada da voz alheia (slug, nome, dono) volta na mensagem
    e = recusa("VOZ_JA_EXISTE", cad.achar, "JornalistaVoz1234567", "Outro Nome", "compartilhadas", "eleven_v3")
    assert e.mensagem == "Este voice_id já está cadastrado por outra marca."


def test_nome_repetido_nao_ecoa_o_nome(tmp_path):
    cad = novo(tmp_path / "n", JORNALISTA)
    e = recusa("VOZ_JA_EXISTE", cad.achar, "OutraVoz12345678901", "Jornalista Eleven", "prospecta", "eleven_v3")
    assert e.mensagem == "Já existe uma voz com esse nome; escolha outro nome."


def test_gasto_pago_da_amostra_que_nao_grava_fica_no_log(tmp_path, caplog):
    """Erro de disco na linha de gasto de uma amostra já paga: o historico_id e os créditos ficam no log."""
    def sem_disco(caminho, dados):
        raise OSError(28, "No space left on device")
    pasta = tmp_path / "n"
    pasta.mkdir()
    cad = CadastroVozes(pasta, gravar_json=lambda c, d: c.write_text(json.dumps(d)),
                        gravar_bytes=lambda c, b: c.write_bytes(b), acrescentar=sem_disco)
    cad.garantir()
    with caplog.at_level("ERROR"), pytest.raises(OSError):
        cad.gravar_amostra("elvis", b"ID3", {"voz": "elvis", "situacao": "pago", "creditos": 262,
                                             "historico_id": "hist123"})
    assert "hist123" in caplog.text and "262" in caplog.text
    assert not cad.tem_amostra("elvis")
