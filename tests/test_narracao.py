"""Orçamento, geração e reaproveitamento da narração. Nada aqui fala com a ElevenLabs."""
import json
import subprocess
import threading
import time

import pytest

from motor import narracao as modulo
from motor.base import ErroDeJob
from motor.eleven import ErroEleven, Fala, Saldo
from motor.narracao import Narracao
from motor.narracao_texto import Cena

C1, C2, C3 = "Oi gente.", "[animado] Tudo bem?", "Vem pro Cubo!"
TODAS = [Cena(id="c1", texto=C1), Cena(id="c2", texto=C2), Cena(id="c3", texto=C3)]
ROTEIRO = f"{C1} {C2} {C3}"
INCERTA = ErroEleven("VOZ_INCERTA", "caiu", "talvez")
SEM_SALDO = ErroEleven("SALDO_INSUFICIENTE", "sem créditos", "nao")


class Queda(BaseException):
    """O processo morreu neste ponto: nenhum tratamento de erro pode gravar mais nada."""


class Relogio:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture(scope="session")
def mp3s(tmp_path_factory):
    """MP3s de 6 s, um tom por chamada (para as gravações saírem diferentes)."""
    pasta = tmp_path_factory.mktemp("mp3")
    feitos = {}

    def fazer(n):
        if n not in feitos:
            alvo = pasta / f"{n}.mp3"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={300 + 50 * n}:duration=6",
                            "-c:a", "libmp3lame", "-b:a", "128k", str(alvo)], check=True)
            feitos[n] = alvo.read_bytes()
        return feitos[n]
    return fazer


def alinhar(texto):
    n = len(texto)
    passo = 5.5 / n
    return {"characters": list(texto),
            "character_start_times_seconds": [round(i * passo, 4) for i in range(n)],
            "character_end_times_seconds": [round((i + 1) * passo, 4) for i in range(n)]}


class ElevenFalso:
    def __init__(self, mp3s):
        self.mp3s = mp3s
        self.faladas, self.procuras = [], []
        self.roteiro = []       # o que cada falar faz: None = fala; exceção = lança
        self.achado = None      # o que procurar devolve
        self.restante = 10_000
        self.erro_saldo = None
        self.custo = "teto"
        self.demora = 0.0
        self.leituras_saldo = 0
        self.ao_falar = None

    def fala(self, texto, custo=None, historico_id=None):
        return Fala(self.mp3s(len(self.faladas)), alinhar(texto), custo, historico_id)

    def falar(self, texto, voz_id, modelo):
        assert (voz_id, modelo) == ("zNEsdgTUa3ndwKry8Xcq", "eleven_v3")
        self.faladas.append(texto)
        if self.ao_falar:
            self.ao_falar()
        time.sleep(self.demora)
        acao = self.roteiro.pop(0) if self.roteiro else None
        if acao is not None:
            raise acao
        custo = len(texto) if self.custo == "teto" else self.custo
        self.restante -= custo or 0
        return self.fala(texto, custo, f"h{len(self.faladas)}")

    def saldo(self):
        self.leituras_saldo += 1
        if self.erro_saldo:
            raise self.erro_saldo
        return Saldo(self.restante, 100_000, "2027-01-01T00:00:00-03:00")

    def procurar(self, texto, voz_id, modelo, desde, usados):
        self.procuras.append((texto, desde, set(usados)))
        return self.achado


@pytest.fixture(autouse=True)
def sem_espera(monkeypatch):
    monkeypatch.setattr(modulo, "ESPERA_HISTORICO_S", 0)


@pytest.fixture
def eleven(mp3s):
    return ElevenFalso(mp3s)


@pytest.fixture
def relogio():
    return Relogio()


@pytest.fixture
def pasta(tmp_path):
    return tmp_path / "narracao"


@pytest.fixture
def nar(eleven, pasta, relogio):
    return Narracao(eleven, pasta, relogio)


def fazer(nar, cenas=TODAS, projeto="p1", **kw):
    orc = nar.estimar(projeto, cenas, **kw)["orcamento"]
    return orc, nar.gerar(projeto, orc, 30)


def recusa(codigo, f, *a, **kw):
    with pytest.raises(ErroDeJob) as e:
        f(*a, **kw)
    assert e.value.codigo == codigo
    return e.value


def mp3_de(nar, orc, projeto="p1"):
    return {c["id"]: c["mp3"] for c in nar.pacote(projeto, orc)}


def no_disco(pasta, orc):
    return json.loads((pasta / "orcamentos" / f"{orc}.json").read_text())


def morrer_em(monkeypatch, alvo, nome, vez=1, depois=False):
    """Troca alvo.nome por uma versão que "mata o processo" na n-ésima chamada (antes ou depois de rodar)."""
    real, conta = getattr(alvo, nome), {"n": 0}

    def falso(*a, **kw):
        conta["n"] += 1
        if conta["n"] == vez:
            if depois:
                real(*a, **kw)
            # Morto: nada mais chega ao disco.
            monkeypatch.setattr(modulo, "_gravar_bytes", lambda *a: (_ for _ in ()).throw(Queda()))
            monkeypatch.setattr(modulo, "_acrescentar", lambda *a: (_ for _ in ()).throw(Queda()))
            raise Queda()
        return real(*a, **kw)
    monkeypatch.setattr(alvo, nome, falso)


# --- o caminho feliz -------------------------------------------------------------------------------------------

def test_primeira_vez_e_um_pedido_so(nar, eleven):
    est = nar.estimar("p1", TODAS)
    assert est["creditos_max"] == len(ROTEIRO) and est["pedidos"] == 1
    assert [(c["id"], c["caracteres"], c["situacao"]) for c in est["cenas"]] == [
        ("c1", len(C1), "gerar"), ("c2", len(C2), "gerar"), ("c3", len(C3), "gerar")]
    assert est["saldo"]["restante"] == 10_000 and est["saldo_depois_min"] == 10_000 - len(ROTEIRO)
    assert est["gasto_no_projeto"] == 0 and est["avisos"] == [] and eleven.faladas == []

    r = nar.gerar("p1", est["orcamento"], 30)
    assert eleven.faladas == [ROTEIRO]
    assert r["situacao"] == "pronto" and r["gasto"] == r["gasto_no_projeto"] == len(ROTEIRO)
    assert r["gasto_estimado"] is False and r["saldo"]["restante"] == 10_000 - len(ROTEIRO)
    assert [c["id"] for c in r["cenas"]] == ["c1", "c2", "c3"] and all(c["dur"] > 0 for c in r["cenas"])

    pac = nar.pacote("p1", est["orcamento"])
    assert [p["texto"] for p in pac[1]["palavras"]] == ["Tudo", "bem?"]
    import hashlib
    for c in pac:
        assert set(c) == {"id", "dur", "texto", "palavras", "arquivo", "mp3"}
        assert c["arquivo"] == f"{c['id']}-{hashlib.sha256(c['mp3']).hexdigest()[:8]}.mp3"
        assert c["palavras"][-1]["fim"] <= c["dur"] + 0.1
    assert nar.conta("p1") == {"gasto_no_projeto": len(ROTEIRO), "gasto_incerto": 0, "saldo": r["saldo"]}


def test_mudou_uma_cena_gera_so_ela(nar, eleven):
    orc, _ = fazer(nar)
    antes = mp3_de(nar, orc)
    novas = [TODAS[0], Cena(id="c2", texto="Tudo certo?"), TODAS[2]]
    est = nar.estimar("p1", novas)
    assert [c["situacao"] for c in est["cenas"]] == ["guardada", "gerar", "guardada"]
    assert est["creditos_max"] == len("Tudo certo?") and est["pedidos"] == 1
    nar.gerar("p1", est["orcamento"], 30)
    depois = mp3_de(nar, est["orcamento"])
    assert eleven.faladas[1:] == ["Tudo certo?"]
    assert depois["c1"] == antes["c1"] and depois["c3"] == antes["c3"] and depois["c2"] != antes["c2"]
    # pausa na ponta: cena do meio ganha 0,18 s antes da primeira palavra e 0,18 s no fim
    c2 = nar.pacote("p1", est["orcamento"])[1]
    assert c2["palavras"][0]["inicio"] == 0.18 and c2["dur"] == pytest.approx(6 + 0.36, abs=0.08)


def test_pausas_das_pontas_da_primeira_e_da_ultima(nar):
    fazer(nar)
    orc, _ = fazer(nar, refazer=["c1", "c3"])
    pac = nar.pacote("p1", orc)
    assert pac[0]["palavras"][0]["inicio"] == 0 and pac[0]["dur"] == pytest.approx(6.18, abs=0.08)
    assert pac[2]["palavras"][0]["inicio"] == 0.18 and pac[2]["dur"] == pytest.approx(6.23, abs=0.08)


def test_voz_igual_nao_gasta(nar, eleven):
    fazer(nar)
    eleven.erro_saldo = ErroEleven("SALDO_INDISPONIVEL", "x", "nao")  # teto 0 gera mesmo sem saldo
    nar._saldo_em = None
    est = nar.estimar("p2", TODAS)
    assert est["creditos_max"] == 0 and est["pedidos"] == 0
    r = nar.gerar("p2", est["orcamento"], 30)
    assert r["situacao"] == "pronto" and r["gasto"] == 0 and r["gasto_no_projeto"] == 0 and r["saldo"] is None
    assert len(eleven.faladas) == 1


def test_refazer_gasta_e_troca_a_atual(nar, eleven):
    orc1, _ = fazer(nar)
    orc2, r = fazer(nar, refazer=["c3"])
    assert eleven.faladas[1:] == [C3] and r["gasto"] == len(C3)
    orc3, r3 = fazer(nar)
    assert r3["gasto"] == 0 and mp3_de(nar, orc3) == mp3_de(nar, orc2)
    assert mp3_de(nar, orc3)["c3"] != mp3_de(nar, orc1)["c3"]


def test_refazer_em_outro_projeto_nao_troca_a_voz_deste(nar):
    orc, _ = fazer(nar)
    fazer(nar, projeto="p2", refazer=["c3"])
    de_novo, _ = fazer(nar)
    assert mp3_de(nar, de_novo) == mp3_de(nar, orc)


def test_inteira_gera_tudo_num_pedido(nar, eleven):
    fazer(nar)
    est = nar.estimar("p1", TODAS, inteira=True)
    assert est["creditos_max"] == len(ROTEIRO) and est["pedidos"] == 1
    nar.gerar("p1", est["orcamento"], 30)
    assert eleven.faladas == [ROTEIRO, ROTEIRO]


def test_textos_iguais_no_mesmo_roteiro_sao_um_pedido(nar, eleven):
    fazer(nar)
    cenas = [TODAS[0], Cena(id="x", texto="Vem já."), TODAS[2], Cena(id="y", texto="Vem já.")]
    est = nar.estimar("p1", cenas)
    assert est["creditos_max"] == len("Vem já.") and est["pedidos"] == 1
    nar.gerar("p1", est["orcamento"], 30)
    assert eleven.faladas[1:] == ["Vem já."]
    vozes = mp3_de(nar, est["orcamento"])
    assert vozes["x"] == vozes["y"]


# --- nunca cobrar duas vezes -----------------------------------------------------------------------------------

def test_repetir_o_orcamento_nao_cobra(nar, eleven, pasta, relogio):
    orc, r1 = fazer(nar)
    r2 = nar.gerar("p1", orc, 30)
    r3 = Narracao(eleven, pasta, relogio).gerar("p1", orc, 30)
    assert r1 == r2 == r3 and len(eleven.faladas) == 1


def em_paralelo(*funcoes):
    saidas = [None] * len(funcoes)

    def rodar(i, f):
        try:
            saidas[i] = f()
        except ErroDeJob as e:
            saidas[i] = e
    ts = [threading.Thread(target=rodar, args=(i, f)) for i, f in enumerate(funcoes)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    return saidas


def test_dois_ao_mesmo_tempo(nar, eleven):
    eleven.demora = 0.3
    orc = nar.estimar("p1", TODAS)["orcamento"]
    a, b = em_paralelo(*[lambda: nar.gerar("p1", orc, 30)] * 2)
    assert a == b and a["situacao"] == "pronto" and eleven.faladas == [ROTEIRO]

    novas = [Cena(id="n1", texto="Outra fala."), Cena(id="n2", texto="Mais uma.")]
    o1, o2 = (nar.estimar(p, novas)["orcamento"] for p in ("p1", "p2"))
    a, b = em_paralelo(lambda: nar.gerar("p1", o1, 30), lambda: nar.gerar("p2", o2, 30))
    assert a["situacao"] == b["situacao"] == "pronto" and sorted([a["gasto"], b["gasto"]]) == [0, 21]
    assert len(eleven.faladas) == 2


def test_dois_orcamentos_iguais_com_inteira_ou_refazer_sem_voz_guardada(nar, eleven):
    o1 = nar.estimar("p1", TODAS, inteira=True)["orcamento"]
    o2 = nar.estimar("p2", TODAS, refazer=["c3"])["orcamento"]
    em_paralelo(lambda: nar.gerar("p1", o1, 30), lambda: nar.gerar("p2", o2, 30))
    assert eleven.faladas == [ROTEIRO]


def test_parte_da_tomada_apareceu_gera_so_o_resto(nar, eleven):
    grande = nar.estimar("p1", TODAS)["orcamento"]
    fazer(nar, [TODAS[1]], projeto="p2")
    r = nar.gerar("p1", grande, 30)
    assert eleven.faladas == [C2, C1, C3] and r["gasto"] == len(C1) + len(C3)


def test_tomada_dividida_tambem_confere_os_pendentes(nar, eleven):
    grande = nar.estimar("p1", TODAS)["orcamento"]
    fazer(nar, [TODAS[1]], projeto="p2")
    eleven.roteiro = [INCERTA]
    perdido = nar.estimar("p2", [TODAS[0]])["orcamento"]
    recusa("VOZ_INCERTA", nar.gerar, "p2", perdido, 30)
    recusa("VOZ_INCERTA", nar.gerar, "p1", grande, 30)
    assert eleven.faladas == [C2, C1]


@pytest.mark.parametrize("perda", ["resposta", "tempos", "corte"])
def test_segundo_da_fila_nao_paga_o_que_o_primeiro_deixou_pendente(nar, eleven, perda, monkeypatch, relogio):
    """Dois orçamentos de mesmo texto já estimados; o primeiro gastou (ou talvez) e não terminou."""
    o1, o2 = (nar.estimar(p, TODAS)["orcamento"] for p in ("p1", "p2"))
    if perda == "resposta":
        eleven.roteiro = [INCERTA]
        recusa("VOZ_INCERTA", nar.gerar, "p1", o1, 30)
        recusa("VOZ_INCERTA", nar.gerar, "p2", o2, 30)
        assert len(eleven.faladas) == 1
        relogio.t += 10  # quem estimou depois viu a situação e pode decidir gastar
        assert fazer(nar, projeto="p2")[1]["situacao"] == "pronto"
        assert len(eleven.faladas) == 2
    elif perda == "tempos":
        monkeypatch.setattr(eleven, "fala", lambda t, c, h: Fala(eleven.mp3s(0), alinhar("so isto"), c, h))
        recusa("TEMPOS_INESPERADOS", nar.gerar, "p1", o1, 30)
        recusa("TEMPOS_INESPERADOS", nar.gerar, "p2", o2, 30)
        assert len(eleven.faladas) == 1
    else:
        real = modulo.cortar_mp3
        monkeypatch.setattr(modulo, "cortar_mp3", lambda *a: (_ for _ in ()).throw(ErroDeJob("FFMPEG_FALHOU", "x")))
        recusa("FFMPEG_FALHOU", nar.gerar, "p1", o1, 30)
        recusa("FFMPEG_FALHOU", nar.gerar, "p2", o2, 30)
        monkeypatch.setattr(modulo, "cortar_mp3", real)
        assert nar.gerar("p2", o2, 30)["gasto"] == 0
        assert nar.gerar("p1", o1, 30)["gasto"] == len(ROTEIRO)
        assert len(eleven.faladas) == 1


def test_gerando_e_depois_pronto(nar, eleven):
    livre = threading.Event()
    eleven.ao_falar = lambda: livre.wait(20)
    orc = nar.estimar("p1", TODAS)["orcamento"]
    assert nar.gerando is False
    assert nar.gerar("p1", orc) == {"orcamento": orc, "situacao": "gerando"}
    assert nar.gerando is True
    assert nar.gerar("p1", orc, 0.05) == {"orcamento": orc, "situacao": "gerando"}
    recusa("ORCAMENTO_INVALIDO", nar.pacote, "p1", orc)
    livre.set()
    assert nar.gerar("p1", orc, 30)["situacao"] == "pronto"
    assert nar.gerando is False and len(eleven.faladas) == 1


def test_falha_sem_ninguem_esperando_e_contada_antes_de_tentar_de_novo(nar, eleven):
    eleven.roteiro = [SEM_SALDO]
    orc = nar.estimar("p1", TODAS)["orcamento"]
    nar.gerar("p1", orc)
    fim = time.time() + 20
    while nar.gerando and time.time() < fim:
        time.sleep(0.01)
    recusa("SALDO_INSUFICIENTE", nar.gerar, "p1", orc, 30)
    assert len(eleven.faladas) == 1
    assert nar.gerar("p1", orc, 30)["situacao"] == "pronto"


# --- quedas ----------------------------------------------------------------------------------------------------

def cair(nar, orc, monkeypatch, alvo, nome, **kw):
    with monkeypatch.context() as m:
        morrer_em(m, alvo, nome, **kw)
        with pytest.raises((Queda, ErroDeJob)):
            nar.gerar("p1", orc, 30)


def test_caiu_depois_de_enviar(nar, eleven, pasta, relogio, monkeypatch):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    cair(nar, orc, monkeypatch, eleven, "falar", depois=True)
    assert no_disco(pasta, orc)["pedidos"][0]["estado"] == "enviado" and len(eleven.faladas) == 1

    nova = Narracao(eleven, pasta, relogio)
    assert nova.conta("p1")["gasto_incerto"] == len(ROTEIRO)  # sem ninguém repetir o gerar
    recusa("VOZ_INCERTA", nova.gerar, "p1", orc, 30)
    assert len(eleven.procuras) == 3 and eleven.procuras[0][0] == ROTEIRO
    recusa("VOZ_INCERTA", nova.gerar, "p1", orc, 30)
    assert no_disco(pasta, orc)["estado"] == "incerto"
    avisos = nova.estimar("p1", TODAS)["avisos"]
    assert any(str(len(ROTEIRO)) in a and "podem ter sido cobrados" in a for a in avisos)

    eleven.achado = eleven.fala(ROTEIRO, 33, "h-achada")
    r = nova.gerar("p1", orc, 30)
    assert r["situacao"] == "pronto" and r["gasto"] == r["gasto_no_projeto"] == 33
    assert nova.conta("p1")["gasto_incerto"] == 0 and nova.estimar("p1", TODAS)["avisos"] == []
    assert len(eleven.faladas) == 1


def test_resposta_perdida_e_achada_na_hora(nar, eleven):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    eleven.achado = eleven.fala(ROTEIRO, 33, "h9")
    eleven.roteiro = [INCERTA]
    assert nar.gerar("p1", orc, 30)["gasto"] == 33
    assert len(eleven.faladas) == 1


def test_procurar_recebe_os_ids_ja_usados(nar, eleven, relogio):
    fazer(nar)
    relogio.t += 1000
    orc = nar.estimar("p1", TODAS, refazer=["c3"])["orcamento"]
    eleven.roteiro = [INCERTA]
    recusa("VOZ_INCERTA", nar.gerar, "p1", orc, 30)
    _, desde, usados = eleven.procuras[0]
    assert usados == {"h1"} and relogio.t - 10 <= desde <= relogio.t


PONTOS = [  # (onde morre, enésima chamada, depois de rodar?, a voz já estava a salvo?)
    ("_receber", 1, False, False),
    ("_adotar_bruto", 1, False, True),
    ("_registrar", 1, False, True),
    ("_registrar", 1, True, True),
    ("_cortar", 1, False, True),
    ("_guardar_voz", 1, False, True),
    ("_guardar_voz", 2, False, True),
    ("_guardar_voz", 3, True, True),
    ("_concluir", 1, False, True),
]


@pytest.mark.parametrize("nome,vez,depois,salva", PONTOS)
def test_queda_no_meio_de_cada_passo(nar, eleven, pasta, relogio, monkeypatch, nome, vez, depois, salva):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    cair(nar, orc, monkeypatch, nar, nome, vez=vez, depois=depois)
    monkeypatch.undo()
    monkeypatch.setattr(modulo, "ESPERA_HISTORICO_S", 0)
    nova = Narracao(eleven, pasta, relogio)
    if salva:
        assert nova.conta("p1")["gasto_no_projeto"] == len(ROTEIRO)  # o gasto não some nem sem repetir
        r = nova.gerar("p1", orc, 30)
        assert r["situacao"] == "pronto" and r["gasto"] == r["gasto_no_projeto"] == len(ROTEIRO)
        assert eleven.procuras == []
        assert len(nova.pacote("p1", orc)) == 3
    else:
        recusa("VOZ_INCERTA", nova.gerar, "p1", orc, 30)
    assert len(eleven.faladas) == 1


@pytest.mark.parametrize("vez", range(1, 13))
def test_queda_em_cada_gravacao(nar, eleven, pasta, relogio, monkeypatch, vez):
    """Morre em cada escrita durável da geração: nunca há um segundo envio, e o gasto conta uma vez só."""
    orc = nar.estimar("p1", TODAS)["orcamento"]
    real, conta = modulo._gravar_bytes, {"n": 0}

    def gravar(*a):
        conta["n"] += 1
        if conta["n"] >= vez:
            raise Queda()
        real(*a)
    with monkeypatch.context() as m:
        m.setattr(modulo, "_gravar_bytes", gravar)
        try:
            nar.gerar("p1", orc, 30)
        except (Queda, ErroDeJob):
            pass
    enviados = len(eleven.faladas)
    eleven.achado = eleven.fala(ROTEIRO, len(ROTEIRO), "h1")
    nova = Narracao(eleven, pasta, relogio)
    r = nova.gerar("p1", orc, 30)
    assert r["situacao"] == "pronto" and r["gasto"] == r["gasto_no_projeto"] == len(ROTEIRO)
    assert len(eleven.faladas) == 1 and enviados <= 1


def test_enviado_esta_no_disco_antes_de_enviar(nar, eleven, pasta):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    visto = []
    eleven.ao_falar = lambda: visto.append(no_disco(pasta, orc)["pedidos"][0]["estado"])
    nar.gerar("p1", orc, 30)
    assert visto == ["enviado"]


def test_disco_falhou_ao_marcar_enviado_nao_envia(nar, eleven, monkeypatch):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    with monkeypatch.context() as m:
        m.setattr(modulo, "_gravar_bytes", lambda *a: (_ for _ in ()).throw(OSError("disco cheio")))
        recusa("NARRACAO_FALHOU", nar.gerar, "p1", orc, 30)
    assert eleven.faladas == []
    assert nar.gerar("p1", orc, 30)["situacao"] == "pronto"


def test_bruto_e_gasto_gravados_antes_do_corte(nar, pasta, monkeypatch):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    visto = {}
    real = modulo.cortar_mp3

    def cortar(*a):
        visto["bruto"] = sorted(p.name for p in (pasta / "bruto").iterdir())
        visto["gasto"] = (pasta / "gastos" / "p1.jsonl").read_text().count("\n")
        real(*a)
    monkeypatch.setattr(modulo, "cortar_mp3", cortar)
    nar.gerar("p1", orc, 30)
    assert visto == {"bruto": [f"{orc}-1.json", f"{orc}-1.mp3"], "gasto": 1}


def test_linha_de_gasto_pela_metade(nar, pasta):
    fazer(nar)
    with (pasta / "gastos" / "p1.jsonl").open("a") as f:
        f.write('{"orcamento": "o_x", "cred')
    _, r = fazer(nar, refazer=["c3"])
    assert r["gasto_no_projeto"] == len(ROTEIRO) + len(C3)


def test_falhou_no_meio(nar, eleven, pasta):
    fazer(nar, [Cena(id="c0", texto="Base aqui.")])
    cenas = [Cena(id="c0", texto="Base aqui."), *TODAS]
    est = nar.estimar("p1", cenas)
    assert est["pedidos"] == 3
    eleven.roteiro = [None, SEM_SALDO]
    recusa("SALDO_INSUFICIENTE", nar.gerar, "p1", est["orcamento"], 30)
    disco = no_disco(pasta, est["orcamento"])
    assert disco["estado"] == "falhou" and [p["estado"] for p in disco["pedidos"]] == ["pago", "a_enviar", "a_enviar"]
    assert nar.estimar("p1", cenas)["creditos_max"] == len(C2) + len(C3)
    r = nar.gerar("p1", est["orcamento"], 30)
    assert eleven.faladas[1:] == [C1, C2, C2, C3] and r["gasto"] == len(C1 + C2 + C3)


def test_incerto_no_meio_para_tudo(nar, eleven):
    fazer(nar, [Cena(id="c0", texto="Base aqui.")])
    orc = nar.estimar("p1", [Cena(id="c0", texto="Base aqui."), *TODAS])["orcamento"]
    eleven.roteiro = [None, INCERTA]
    for _ in range(2):
        recusa("VOZ_INCERTA", nar.gerar, "p1", orc, 30)
    assert eleven.faladas[1:] == [C1, C2]


def test_incerto_fica_pronto_se_a_voz_foi_refeita_em_outro_orcamento(nar, eleven, relogio):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    eleven.roteiro = [INCERTA]
    recusa("VOZ_INCERTA", nar.gerar, "p1", orc, 30)
    relogio.t += 10
    fazer(nar)
    r = nar.gerar("p1", orc, 30)
    assert r["situacao"] == "pronto" and r["gasto"] == 0 and len(eleven.faladas) == 2
    assert nar.conta("p1")["gasto_incerto"] == len(ROTEIRO)


def test_erro_inesperado_no_envio_e_talvez(nar, eleven):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    eleven.roteiro = [RuntimeError("segredo no texto")]
    e = recusa("VOZ_INCERTA", nar.gerar, "p1", orc, 30)
    assert "segredo" not in e.mensagem
    recusa("VOZ_INCERTA", nar.gerar, "p1", orc, 30)
    assert len(eleven.faladas) == 1


def test_corte_falhou_nao_paga_de_novo(nar, eleven, monkeypatch):
    real, vezes = modulo.cortar_mp3, []

    def cortar(*a):
        vezes.append(1)
        if len(vezes) == 2:
            raise ErroDeJob("FFMPEG_FALHOU", "x")
        real(*a)
    monkeypatch.setattr(modulo, "cortar_mp3", cortar)
    orc = nar.estimar("p1", TODAS)["orcamento"]
    recusa("FFMPEG_FALHOU", nar.gerar, "p1", orc, 30)
    r = nar.gerar("p1", orc, 30)
    assert r["situacao"] == "pronto" and r["gasto_no_projeto"] == len(ROTEIRO) and len(eleven.faladas) == 1


@pytest.mark.parametrize("alinhamento", [alinhar("so isto")])
def test_tempos_inesperados_guarda_o_audio(nar, eleven, pasta, monkeypatch, alinhamento):
    monkeypatch.setattr(eleven, "fala", lambda t, c, h: Fala(eleven.mp3s(0), alinhamento, c, h))
    orc = nar.estimar("p1", TODAS)["orcamento"]
    for _ in range(2):
        recusa("TEMPOS_INESPERADOS", nar.gerar, "p1", orc, 30)
    assert len(eleven.faladas) == 1 and nar.conta("p1")["gasto_no_projeto"] == len(ROTEIRO)
    assert (pasta / "bruto" / f"{orc}-1.mp3").read_bytes() == eleven.mp3s(0)


# --- saldo, custo e recusas ------------------------------------------------------------------------------------

def test_saldo(nar, eleven, relogio):
    eleven.restante = len(ROTEIRO) - 1
    est = nar.estimar("p1", TODAS)
    assert est["avisos"]
    recusa("SALDO_INSUFICIENTE", nar.gerar, "p1", est["orcamento"], 30)
    relogio.t += 61
    for erro in (ErroEleven("SALDO_INDISPONIVEL", "x", "nao"), INCERTA):
        eleven.erro_saldo = erro
        est = nar.estimar("p1", TODAS)
        assert est["saldo"] is None and est["saldo_depois_min"] is None and len(est["avisos"]) == 1
        recusa("SALDO_INDISPONIVEL", nar.gerar, "p1", est["orcamento"], 30)
    assert eleven.faladas == []
    eleven.erro_saldo, eleven.restante = None, len(ROTEIRO)
    assert nar.gerar("p1", est["orcamento"], 30)["situacao"] == "pronto"


def test_saldo_guardado_por_60_s_e_relido_depois_do_gasto(nar, eleven, relogio):
    nar.estimar("p1", TODAS)
    orc = nar.estimar("p1", TODAS)["orcamento"]
    assert eleven.leituras_saldo == 1
    nar.gerar("p1", orc, 30)
    assert eleven.leituras_saldo == 2
    relogio.t += 61
    nar.conta("p1")
    assert eleven.leituras_saldo == 3


def test_sem_custo_no_cabecalho(nar, eleven):
    eleven.custo = None
    _, r = fazer(nar)
    assert r["gasto"] == len(ROTEIRO) and r["gasto_estimado"] is True


def test_orcamento_de_outro_projeto_ou_vencido(nar, relogio, eleven):
    pronto, r = fazer(nar)
    aberto = nar.estimar("p1", TODAS, refazer=["c1"])["orcamento"]
    recusa("ORCAMENTO_INVALIDO", nar.gerar, "p2", aberto, 30)
    recusa("ORCAMENTO_INVALIDO", nar.pacote, "p2", pronto)
    for ruim in ("o_" + "0" * 24, "../gastos/p1", "", None):
        recusa("ORCAMENTO_INVALIDO", nar.gerar, "p1", ruim, 30)
        recusa("ORCAMENTO_INVALIDO", nar.pacote, "p1", ruim)
    relogio.t += 24 * 3600 + 1
    recusa("ORCAMENTO_INVALIDO", nar.gerar, "p1", aberto, 30)
    assert nar.gerar("p1", pronto, 30)["gasto"] == r["gasto"] and len(nar.pacote("p1", pronto)) == 3
    assert len(eleven.faladas) == 1


def test_voz_guardada_que_sumiu_nao_gasta_fora_do_estimado(nar, eleven, pasta):
    fazer(nar)
    orc = nar.estimar("p1", TODAS)["orcamento"]
    for f in (pasta / "vozes").glob("*/*.mp3"):
        f.unlink()
    recusa("ORCAMENTO_INVALIDO", nar.gerar, "p1", orc, 30)
    assert nar.estimar("p1", TODAS)["creditos_max"] == len(ROTEIRO) and len(eleven.faladas) == 1


def test_entrada_invalida(nar):
    recusa("ENTRADA_INVALIDA", nar.estimar, "../p1", TODAS)
    recusa("ENTRADA_INVALIDA", nar.conta, "../p1")
    recusa("ENTRADA_INVALIDA", nar.estimar, "p1", TODAS, voz="thalita")
    recusa("ENTRADA_INVALIDA", nar.estimar, "p1", TODAS, refazer=["c9"])
    recusa("ENTRADA_INVALIDA", nar.estimar, "p1", [])


def test_desligada(pasta):
    nar = Narracao(None, pasta)
    assert nar.ligada is False and nar.gerando is False and not pasta.exists()
    recusa("NARRACAO_DESLIGADA", nar.estimar, "p1", TODAS)
    recusa("NARRACAO_DESLIGADA", nar.gerar, "p1", "o_" + "0" * 24)
