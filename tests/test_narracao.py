"""Orçamento, geração e reaproveitamento da narração. Nada aqui fala com a ElevenLabs."""
import errno
import json
import os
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
ESPERA = 120  # folga para máquina carregada: o teste segue assim que acontece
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
        self.historico = None   # [(hora, id, Fala)]: procura de verdade, com janela e ids usados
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

    def procurar(self, texto, voz_id, modelo, desde, usados, ate=None):
        self.procuras.append((texto, desde, set(usados), ate))
        if isinstance(self.achado, Exception):
            raise self.achado
        if self.historico is not None:
            for quando, hid, f in self.historico:
                if desde <= quando < ate and hid not in usados:
                    return Fala(f.audio, f.alinhamento, f.custo, hid)
            return None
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
    return orc, nar.gerar(projeto, orc, ESPERA)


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

    r = nar.gerar("p1", est["orcamento"], ESPERA)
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
    nar.gerar("p1", est["orcamento"], ESPERA)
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
    r = nar.gerar("p2", est["orcamento"], ESPERA)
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
    nar.gerar("p1", est["orcamento"], ESPERA)
    assert eleven.faladas == [ROTEIRO, ROTEIRO]


def test_textos_iguais_no_mesmo_roteiro_sao_um_pedido(nar, eleven):
    fazer(nar)
    cenas = [TODAS[0], Cena(id="x", texto="Vem já."), TODAS[2], Cena(id="y", texto="Vem já.")]
    est = nar.estimar("p1", cenas)
    assert est["creditos_max"] == len("Vem já.") and est["pedidos"] == 1
    nar.gerar("p1", est["orcamento"], ESPERA)
    assert eleven.faladas[1:] == ["Vem já."]
    vozes = mp3_de(nar, est["orcamento"])
    assert vozes["x"] == vozes["y"]


# --- nunca cobrar duas vezes -----------------------------------------------------------------------------------

def test_repetir_o_orcamento_nao_cobra(nar, eleven, pasta, relogio):
    orc, r1 = fazer(nar)
    r2 = nar.gerar("p1", orc, ESPERA)
    r3 = Narracao(eleven, pasta, relogio).gerar("p1", orc, ESPERA)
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
        t.join(ESPERA)
    return saidas


def test_dois_ao_mesmo_tempo(nar, eleven):
    eleven.demora = 0.3
    orc = nar.estimar("p1", TODAS)["orcamento"]
    a, b = em_paralelo(*[lambda: nar.gerar("p1", orc, ESPERA)] * 2)
    assert a == b and a["situacao"] == "pronto" and eleven.faladas == [ROTEIRO]

    novas = [Cena(id="n1", texto="Outra fala."), Cena(id="n2", texto="Mais uma.")]
    o1, o2 = (nar.estimar(p, novas)["orcamento"] for p in ("p1", "p2"))
    a, b = em_paralelo(lambda: nar.gerar("p1", o1, ESPERA), lambda: nar.gerar("p2", o2, ESPERA))
    assert a["situacao"] == b["situacao"] == "pronto" and sorted([a["gasto"], b["gasto"]]) == [0, 21]
    assert len(eleven.faladas) == 2


def test_dois_orcamentos_iguais_com_inteira_ou_refazer_sem_voz_guardada(nar, eleven):
    o1 = nar.estimar("p1", TODAS, inteira=True)["orcamento"]
    o2 = nar.estimar("p2", TODAS, refazer=["c3"])["orcamento"]
    em_paralelo(lambda: nar.gerar("p1", o1, ESPERA), lambda: nar.gerar("p2", o2, ESPERA))
    assert eleven.faladas == [ROTEIRO]


def test_parte_da_tomada_apareceu_gera_so_o_resto(nar, eleven):
    grande = nar.estimar("p1", TODAS)["orcamento"]
    fazer(nar, [TODAS[1]], projeto="p2")
    r = nar.gerar("p1", grande, ESPERA)
    assert eleven.faladas == [C2, C1, C3] and r["gasto"] == len(C1) + len(C3)


def test_tomada_dividida_tambem_confere_os_pendentes(nar, eleven):
    grande = nar.estimar("p1", TODAS)["orcamento"]
    fazer(nar, [TODAS[1]], projeto="p2")
    eleven.roteiro = [INCERTA]
    perdido = nar.estimar("p2", [TODAS[0]])["orcamento"]
    recusa("VOZ_INCERTA", nar.gerar, "p2", perdido, ESPERA)
    recusa("VOZ_INCERTA", nar.gerar, "p1", grande, ESPERA)
    assert eleven.faladas == [C2, C1]


@pytest.mark.parametrize("perda", ["resposta", "tempos", "corte"])
def test_segundo_da_fila_nao_paga_o_que_o_primeiro_deixou_pendente(nar, eleven, perda, monkeypatch, relogio):
    """Dois orçamentos de mesmo texto já estimados; o primeiro gastou (ou talvez) e não terminou."""
    o1, o2 = (nar.estimar(p, TODAS)["orcamento"] for p in ("p1", "p2"))
    if perda == "resposta":
        eleven.roteiro = [INCERTA]
        recusa("VOZ_INCERTA", nar.gerar, "p1", o1, ESPERA)
        recusa("VOZ_INCERTA", nar.gerar, "p2", o2, ESPERA)
        assert len(eleven.faladas) == 1
        relogio.t += 10  # quem estimou depois viu a situação e pode decidir gastar
        assert fazer(nar, projeto="p2")[1]["situacao"] == "pronto"
        assert len(eleven.faladas) == 2
    elif perda == "tempos":
        monkeypatch.setattr(eleven, "fala", lambda t, c, h: Fala(eleven.mp3s(0), alinhar("so isto"), c, h))
        recusa("TEMPOS_INESPERADOS", nar.gerar, "p1", o1, ESPERA)
        recusa("TEMPOS_INESPERADOS", nar.gerar, "p2", o2, ESPERA)
        assert len(eleven.faladas) == 1
    else:
        real = modulo.cortar_mp3
        monkeypatch.setattr(modulo, "cortar_mp3", lambda *a: (_ for _ in ()).throw(ErroDeJob("FFMPEG_FALHOU", "x")))
        recusa("FFMPEG_FALHOU", nar.gerar, "p1", o1, ESPERA)
        recusa("FFMPEG_FALHOU", nar.gerar, "p2", o2, ESPERA)
        monkeypatch.setattr(modulo, "cortar_mp3", real)
        assert nar.gerar("p2", o2, ESPERA)["gasto"] == 0
        assert nar.gerar("p1", o1, ESPERA)["gasto"] == len(ROTEIRO)
        assert len(eleven.faladas) == 1


def test_gerando_e_depois_pronto(nar, eleven):
    livre = threading.Event()
    eleven.ao_falar = lambda: livre.wait(ESPERA)
    orc = nar.estimar("p1", TODAS)["orcamento"]
    assert nar.gerando is False
    assert nar.gerar("p1", orc) == {"orcamento": orc, "situacao": "gerando"}
    assert nar.gerando is True
    assert nar.gerar("p1", orc, 0.05) == {"orcamento": orc, "situacao": "gerando"}
    recusa("ORCAMENTO_INVALIDO", nar.pacote, "p1", orc)
    livre.set()
    assert nar.gerar("p1", orc, ESPERA)["situacao"] == "pronto"
    assert nar.gerando is False and len(eleven.faladas) == 1


def test_falha_sem_ninguem_esperando_e_contada_antes_de_tentar_de_novo(nar, eleven):
    eleven.roteiro = [SEM_SALDO]
    orc = nar.estimar("p1", TODAS)["orcamento"]
    nar.gerar("p1", orc)
    fim = time.time() + ESPERA
    while nar.gerando and time.time() < fim:
        time.sleep(0.01)
    recusa("SALDO_INSUFICIENTE", nar.gerar, "p1", orc, ESPERA)
    assert len(eleven.faladas) == 1
    assert nar.gerar("p1", orc, ESPERA)["situacao"] == "pronto"


# --- quedas ----------------------------------------------------------------------------------------------------

def cair(nar, orc, monkeypatch, alvo, nome, **kw):
    with monkeypatch.context() as m:
        morrer_em(m, alvo, nome, **kw)
        with pytest.raises((Queda, ErroDeJob)):
            nar.gerar("p1", orc, ESPERA)


def test_caiu_depois_de_enviar(nar, eleven, pasta, relogio, monkeypatch):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    cair(nar, orc, monkeypatch, eleven, "falar", depois=True)
    assert no_disco(pasta, orc)["pedidos"][0]["estado"] == "enviado" and len(eleven.faladas) == 1

    nova = Narracao(eleven, pasta, relogio)
    assert nova.conta("p1")["gasto_incerto"] == len(ROTEIRO)  # sem ninguém repetir o gerar
    recusa("VOZ_INCERTA", nova.gerar, "p1", orc, ESPERA)
    assert len(eleven.procuras) == 3 and eleven.procuras[0][0] == ROTEIRO
    recusa("VOZ_INCERTA", nova.gerar, "p1", orc, ESPERA)
    assert no_disco(pasta, orc)["estado"] == "incerto"
    avisos = nova.estimar("p1", TODAS)["avisos"]
    assert any(str(len(ROTEIRO)) in a and "podem ter sido cobrados" in a for a in avisos)

    eleven.achado = eleven.fala(ROTEIRO, 33, "h-achada")
    r = nova.gerar("p1", orc, ESPERA)
    assert r["situacao"] == "pronto" and r["gasto"] == r["gasto_no_projeto"] == 33
    assert nova.conta("p1")["gasto_incerto"] == 0 and nova.estimar("p1", TODAS)["avisos"] == []
    assert len(eleven.faladas) == 1


def test_resposta_perdida_e_achada_na_hora(nar, eleven):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    eleven.achado = eleven.fala(ROTEIRO, 33, "h9")
    eleven.roteiro = [INCERTA]
    assert nar.gerar("p1", orc, ESPERA)["gasto"] == 33
    assert len(eleven.faladas) == 1


def test_procurar_recebe_os_ids_ja_usados(nar, eleven, relogio):
    fazer(nar)
    relogio.t += 1000
    orc = nar.estimar("p1", TODAS, refazer=["c3"])["orcamento"]
    eleven.roteiro = [INCERTA]
    recusa("VOZ_INCERTA", nar.gerar, "p1", orc, ESPERA)
    _, desde, usados, ate = eleven.procuras[0]
    assert usados == {"h1"}
    assert desde == relogio.t - 120 and ate == relogio.t + 180 + 120  # folga do relógio e tempo do pedido


PONTOS = [  # (onde morre, enésima chamada, depois de rodar?, a voz já estava a salvo?)
    ("_receber", 1, False, False),
    ("_adotar_bruto", 1, False, True),
    ("_registrar", 1, False, True),
    ("_registrar", 1, True, True),
    ("_cortar", 1, False, True),
    ("_guardar_voz", 1, False, True),
    ("_guardar_voz", 2, False, True),
    ("_guardar_voz", 3, True, True),
    ("_encerrar_pendentes", 1, False, True),
    ("_encerrar_pendentes", 1, True, True),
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
        r = nova.gerar("p1", orc, ESPERA)
        assert r["situacao"] == "pronto" and r["gasto"] == r["gasto_no_projeto"] == len(ROTEIRO)
        assert eleven.procuras == []
        assert len(nova.pacote("p1", orc)) == 3
    else:
        recusa("VOZ_INCERTA", nova.gerar, "p1", orc, ESPERA)
    assert len(eleven.faladas) == 1


@pytest.mark.parametrize("vez", range(1, 19))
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
            nar.gerar("p1", orc, ESPERA)
        except (Queda, ErroDeJob):
            pass
    enviados = len(eleven.faladas)
    eleven.achado = eleven.fala(ROTEIRO, len(ROTEIRO), "h1")
    nova = Narracao(eleven, pasta, relogio)
    r = nova.gerar("p1", orc, ESPERA)
    assert r["situacao"] == "pronto" and r["gasto"] == r["gasto_no_projeto"] == len(ROTEIRO)
    assert len(eleven.faladas) == 1 and enviados <= 1


@pytest.mark.parametrize("vez", range(1, 21))
def test_queda_em_cada_gravacao_com_pendente_de_outro(nar, eleven, pasta, relogio, monkeypatch, vez):
    """O novo paga com aviso e encerra o incerto do outro projeto: em qualquer queda, um envio a mais e só."""
    eleven.roteiro = [INCERTA]
    velho = nar.estimar("p2", TODAS)["orcamento"]
    recusa("VOZ_INCERTA", nar.gerar, "p2", velho, ESPERA)
    relogio.t += 1000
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
            nar.gerar("p1", orc, ESPERA)
        except (Queda, ErroDeJob):
            pass
    eleven.historico = [(relogio.t, "h2", eleven.fala(ROTEIRO, len(ROTEIRO)))]
    nova = Narracao(eleven, pasta, relogio)
    r = nova.gerar("p1", orc, ESPERA)
    assert r["situacao"] == "pronto" and r["gasto"] == r["gasto_no_projeto"] == len(ROTEIRO)
    assert len(eleven.faladas) == 2
    assert nova.conta("p2")["gasto_incerto"] == len(ROTEIRO)
    assert nova.gerar("p2", velho, ESPERA)["gasto"] == 0 and len(eleven.faladas) == 2


def test_enviado_esta_no_disco_antes_de_enviar(nar, eleven, pasta):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    visto = []
    eleven.ao_falar = lambda: visto.append(no_disco(pasta, orc)["pedidos"][0]["estado"])
    nar.gerar("p1", orc, ESPERA)
    assert visto == ["enviado"]


def test_disco_falhou_ao_marcar_enviado_nao_envia(nar, eleven, monkeypatch):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    with monkeypatch.context() as m:
        m.setattr(modulo, "_gravar_bytes", lambda *a: (_ for _ in ()).throw(OSError("disco cheio")))
        recusa("NARRACAO_FALHOU", nar.gerar, "p1", orc, ESPERA)
    assert eleven.faladas == []
    assert nar.gerar("p1", orc, ESPERA)["situacao"] == "pronto"


def test_bruto_e_gasto_gravados_antes_do_corte(nar, pasta, monkeypatch):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    visto = {}
    real = modulo.cortar_mp3

    def cortar(*a):
        visto["bruto"] = sorted(p.name for p in (pasta / "bruto").iterdir())
        visto["gasto"] = (pasta / "gastos" / "p1.jsonl").read_text().count("\n")
        real(*a)
    monkeypatch.setattr(modulo, "cortar_mp3", cortar)
    nar.gerar("p1", orc, ESPERA)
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
    recusa("SALDO_INSUFICIENTE", nar.gerar, "p1", est["orcamento"], ESPERA)
    disco = no_disco(pasta, est["orcamento"])
    assert disco["estado"] == "falhou" and [p["estado"] for p in disco["pedidos"]] == ["pago", "a_enviar", "a_enviar"]
    assert nar.estimar("p1", cenas)["creditos_max"] == len(C2) + len(C3)
    r = nar.gerar("p1", est["orcamento"], ESPERA)
    assert eleven.faladas[1:] == [C1, C2, C2, C3] and r["gasto"] == len(C1 + C2 + C3)


def test_incerto_no_meio_para_tudo(nar, eleven):
    fazer(nar, [Cena(id="c0", texto="Base aqui.")])
    orc = nar.estimar("p1", [Cena(id="c0", texto="Base aqui."), *TODAS])["orcamento"]
    eleven.roteiro = [None, INCERTA]
    for _ in range(2):
        recusa("VOZ_INCERTA", nar.gerar, "p1", orc, ESPERA)
    assert eleven.faladas[1:] == [C1, C2]


def test_incerto_fica_pronto_se_a_voz_foi_refeita_em_outro_orcamento(nar, eleven, relogio):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    eleven.roteiro = [INCERTA]
    recusa("VOZ_INCERTA", nar.gerar, "p1", orc, ESPERA)
    relogio.t += 10
    fazer(nar, projeto="p2")
    # A voz existe, mas a cobrança do primeiro nunca foi confirmada: fica na conta, sem aviso nas estimativas.
    assert nar.conta("p1") | {"saldo": None} == {"gasto_no_projeto": 0, "gasto_incerto": len(ROTEIRO), "saldo": None}
    assert nar.estimar("p1", TODAS)["avisos"] == []
    r = nar.gerar("p1", orc, ESPERA)
    assert r["situacao"] == "pronto" and r["gasto"] == 0 and len(eleven.faladas) == 2
    assert nar.conta("p1")["gasto_incerto"] == len(ROTEIRO)


def test_erro_inesperado_no_envio_e_talvez(nar, eleven):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    eleven.roteiro = [RuntimeError("segredo no texto")]
    e = recusa("VOZ_INCERTA", nar.gerar, "p1", orc, ESPERA)
    assert "segredo" not in e.mensagem
    recusa("VOZ_INCERTA", nar.gerar, "p1", orc, ESPERA)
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
    recusa("FFMPEG_FALHOU", nar.gerar, "p1", orc, ESPERA)
    r = nar.gerar("p1", orc, ESPERA)
    assert r["situacao"] == "pronto" and r["gasto_no_projeto"] == len(ROTEIRO) and len(eleven.faladas) == 1


@pytest.mark.parametrize("alinhamento", [alinhar("so isto")])
def test_tempos_inesperados_guarda_o_audio(nar, eleven, pasta, monkeypatch, alinhamento):
    monkeypatch.setattr(eleven, "fala", lambda t, c, h: Fala(eleven.mp3s(0), alinhamento, c, h))
    orc = nar.estimar("p1", TODAS)["orcamento"]
    for _ in range(2):
        recusa("TEMPOS_INESPERADOS", nar.gerar, "p1", orc, ESPERA)
    assert len(eleven.faladas) == 1 and nar.conta("p1")["gasto_no_projeto"] == len(ROTEIRO)
    assert (pasta / "bruto" / f"{orc}-1.mp3").read_bytes() == eleven.mp3s(0)


# --- saldo, custo e recusas ------------------------------------------------------------------------------------

def test_saldo(nar, eleven, relogio):
    eleven.restante = len(ROTEIRO) - 1
    est = nar.estimar("p1", TODAS)
    assert est["avisos"]
    recusa("SALDO_INSUFICIENTE", nar.gerar, "p1", est["orcamento"], ESPERA)
    relogio.t += 61
    for erro in (ErroEleven("SALDO_INDISPONIVEL", "x", "nao"), INCERTA):
        eleven.erro_saldo = erro
        est = nar.estimar("p1", TODAS)
        assert est["saldo"] is None and est["saldo_depois_min"] is None and len(est["avisos"]) == 1
        recusa("SALDO_INDISPONIVEL", nar.gerar, "p1", est["orcamento"], ESPERA)
    assert eleven.faladas == []
    eleven.erro_saldo, eleven.restante = None, len(ROTEIRO)
    assert nar.gerar("p1", est["orcamento"], ESPERA)["situacao"] == "pronto"


def test_saldo_guardado_por_60_s_e_relido_depois_do_gasto(nar, eleven, relogio):
    nar.estimar("p1", TODAS)
    orc = nar.estimar("p1", TODAS)["orcamento"]
    assert eleven.leituras_saldo == 1
    nar.gerar("p1", orc, ESPERA)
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
    recusa("ORCAMENTO_INVALIDO", nar.gerar, "p2", aberto, ESPERA)
    recusa("ORCAMENTO_INVALIDO", nar.pacote, "p2", pronto)
    for ruim in ("o_" + "0" * 24, "../gastos/p1", "", None):
        recusa("ORCAMENTO_INVALIDO", nar.gerar, "p1", ruim, ESPERA)
        recusa("ORCAMENTO_INVALIDO", nar.pacote, "p1", ruim)
    relogio.t += 24 * 3600 + 1
    recusa("ORCAMENTO_INVALIDO", nar.gerar, "p1", aberto, ESPERA)
    assert nar.gerar("p1", pronto, ESPERA)["gasto"] == r["gasto"] and len(nar.pacote("p1", pronto)) == 3
    assert len(eleven.faladas) == 1


def test_voz_guardada_que_sumiu_nao_gasta_fora_do_estimado(nar, eleven, pasta):
    fazer(nar)
    orc = nar.estimar("p1", TODAS)["orcamento"]
    for f in (pasta / "vozes").glob("*/*.mp3"):
        f.unlink()
    recusa("ORCAMENTO_INVALIDO", nar.gerar, "p1", orc, ESPERA)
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


# --- correção 1: sem pagar o mesmo texto sem aviso, e arquivo ruim não trava ------------------------------------

def em_voo(nar, eleven, projeto="p1", **kw):
    """Começa a gerar e devolve (orçamento, soltar), com o pedido parado dentro da ElevenLabs."""
    foi, livre = threading.Event(), threading.Event()

    def ao():
        eleven.ao_falar = None
        foi.set()
        livre.wait(ESPERA)
    eleven.ao_falar = ao
    orc = nar.estimar(projeto, TODAS, **kw)["orcamento"]
    nar.gerar(projeto, orc)
    assert foi.wait(ESPERA)
    return orc, livre.set


def fala_torta(eleven, quando=1, audio=None, alinhamento=None):
    """A n-ésima resposta vem com áudio ou tempos ruins; as outras, boas."""
    boa = eleven.fala

    def fala(t, c=None, h=None):
        if len(eleven.faladas) != quando:
            return boa(t, c, h)
        return Fala(audio or eleven.mp3s(0), alinhamento or alinhar(t), c, h)
    eleven.fala = fala


@pytest.mark.parametrize("perda,codigo", [("resposta", "VOZ_INCERTA"), ("tempos", "TEMPOS_INESPERADOS")])
@pytest.mark.parametrize("segundo", ["p1", "p2"])
def test_estimado_durante_o_voo_nao_paga_sem_aviso(nar, eleven, relogio, perda, codigo, segundo):
    if perda == "resposta":
        eleven.roteiro = [INCERTA]
    else:
        fala_torta(eleven, alinhamento=alinhar("so isto"))
    o1, soltar = em_voo(nar, eleven)
    relogio.t += 20
    est = nar.estimar(segundo, TODAS)
    assert any("em andamento" in a for a in est["avisos"])
    nar.gerar(segundo, est["orcamento"])
    relogio.t += 5
    soltar()
    recusa(codigo, nar.gerar, "p1", o1, ESPERA)
    recusa(codigo, nar.gerar, segundo, est["orcamento"], ESPERA)
    assert len(eleven.faladas) == 1
    relogio.t += 5
    novo = nar.estimar(segundo, TODAS)
    assert novo["avisos"] and not any("p1" in a or C1 in a for a in novo["avisos"])
    assert nar.gerar(segundo, novo["orcamento"], ESPERA)["situacao"] == "pronto" and len(eleven.faladas) == 2


def test_refazer_durante_o_voo_de_outro_refazer_perdido(nar, eleven, relogio):
    fazer(nar)
    eleven.roteiro = [INCERTA]
    o1, soltar = em_voo(nar, eleven, refazer=["c3"])
    relogio.t += 20
    o2 = nar.estimar("p1", TODAS, refazer=["c3"])["orcamento"]
    soltar()
    recusa("VOZ_INCERTA", nar.gerar, "p1", o1, ESPERA)
    recusa("VOZ_INCERTA", nar.gerar, "p1", o2, ESPERA)
    assert eleven.faladas == [ROTEIRO, C3]


def test_incerto_de_outro_projeto_avisa(nar, eleven, relogio):
    eleven.roteiro = [INCERTA]
    recusa("VOZ_INCERTA", nar.gerar, "p1", nar.estimar("p1", TODAS)["orcamento"], ESPERA)
    relogio.t += 100
    avisos = nar.estimar("p2", TODAS)["avisos"]
    assert any("pode ter sido cobrado" in a for a in avisos)
    assert not any("p1" in a or C1 in a for a in avisos)
    assert nar.estimar("p3", [Cena(id="z", texto="Nada a ver.")])["avisos"] == []


def test_disco_cheio_depois_da_resposta(nar, eleven, pasta, relogio, monkeypatch):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    antes = nar.estimar("p2", TODAS)["orcamento"]

    def cheio(*a):
        raise OSError(errno.ENOSPC, "cheio")
    with monkeypatch.context() as m:
        def ao():
            m.setattr(modulo, "_gravar_bytes", cheio)
            m.setattr(modulo, "_acrescentar", cheio)
        eleven.ao_falar = ao
        for _ in range(2):
            recusa("NARRACAO_FALHOU", nar.gerar, "p1", orc, ESPERA)
    eleven.ao_falar = None
    assert no_disco(pasta, orc)["pedidos"][0]["estado"] == "enviado"
    relogio.t += 5
    assert nar.conta("p1")["gasto_incerto"] == len(ROTEIRO)  # sem reiniciar
    recusa("VOZ_INCERTA", nar.gerar, "p2", antes, ESPERA)
    est = nar.estimar("p1", TODAS)
    assert any("pode ter sido cobrado" in a for a in est["avisos"])
    assert len(eleven.faladas) == 1
    assert nar.gerar("p1", est["orcamento"], ESPERA)["situacao"] == "pronto" and len(eleven.faladas) == 2


def test_orcamento_corrompido_nao_derruba_os_outros(nar, pasta, eleven, caplog):
    outro = nar.estimar("p9", [Cena(id="z", texto="Nada a ver.")])["orcamento"]
    ruim = pasta / "orcamentos" / ("o_" + "0" * 24 + ".json")
    ruim.write_text('{"id": "o_", "texto": "segredo do roteiro')
    # Não se sabe de que texto ele era: quem estimou antes não foi avisado.
    recusa("VOZ_INCERTA", nar.gerar, "p9", outro, ESPERA)
    assert eleven.faladas == [] and fazer(nar, [Cena(id="z", texto="Nada a ver.")], "p9")[1]["situacao"] == "pronto"
    assert not ruim.exists() and ruim.with_suffix(".json.ruim").exists()
    avisos = nar.estimar("p8", [Cena(id="y", texto="Outro texto.")])["avisos"]
    assert any("ilegível" in a and "cobrança em aberto" in a for a in avisos)
    assert "segredo" not in caplog.text and "o_" + "0" * 24 in caplog.text
    recusa("ORCAMENTO_INVALIDO", nar.gerar, "p9", ruim.stem, ESPERA)


def test_orcamento_com_forma_errada_tambem_e_isolado(nar, pasta):
    for i, texto in enumerate(("[]", "{}", '{"id": "x", "pedidos": 3}', "\x00\x00")):
        (pasta / "orcamentos" / f"o_{i:024x}.json").write_text(texto)
    assert nar.estimar("p1", TODAS)["creditos_max"] == len(ROTEIRO)
    assert len(list((pasta / "orcamentos").glob("*.ruim"))) == 4


def test_o_proprio_orcamento_corrompido(nar, pasta):
    orc, _ = fazer(nar)
    (pasta / "orcamentos" / f"{orc}.json").write_text('{"id": "segredo')
    for f in (lambda: nar.gerar("p1", orc, ESPERA), lambda: nar.pacote("p1", orc)):
        e = recusa("ORCAMENTO_INVALIDO", f)
        assert e.__context__ is None or "segredo" not in repr(getattr(e.__context__, "doc", ""))


def test_corrompido_com_o_mesmo_texto_pede_estimativa_nova(nar, eleven, pasta):
    """O arquivo estragou, mas ainda traz a chave do texto: quem estimou antes não foi avisado."""
    antes = nar.estimar("p2", TODAS)["orcamento"]
    eleven.roteiro = [INCERTA]
    orc = nar.estimar("p1", TODAS)["orcamento"]
    recusa("VOZ_INCERTA", nar.gerar, "p1", orc, ESPERA)
    f = pasta / "orcamentos" / f"{orc}.json"
    f.write_text(f.read_text()[:-40])
    recusa("VOZ_INCERTA", nar.gerar, "p2", antes, ESPERA)
    assert len(eleven.faladas) == 1
    assert fazer(nar, projeto="p2")[1]["situacao"] == "pronto"


def test_indice_de_voz_corrompido_se_refaz_sem_gastar(nar, eleven, pasta):
    orc, _ = fazer(nar)
    vozes = mp3_de(nar, orc)
    for f in (pasta / "vozes").glob("*/indice.json"):
        f.write_text("{")
    est = nar.estimar("p1", TODAS)
    assert est["creditos_max"] == 0 and any("índice" in a for a in est["avisos"])
    nar.gerar("p1", est["orcamento"], ESPERA)
    assert mp3_de(nar, est["orcamento"]) == vozes == mp3_de(nar, orc) and len(eleven.faladas) == 1


def test_indice_corrompido_sem_como_refazer_avisa(nar, pasta):
    orc, _ = fazer(nar)
    for f in (pasta / "vozes").glob("*/*.json"):
        f.write_text("[1]")
    for _ in range(2):
        est = nar.estimar("p1", TODAS)
        assert est["creditos_max"] == len(ROTEIRO) and any("voz guardada" in a for a in est["avisos"])
    recusa("ORCAMENTO_INVALIDO", nar.pacote, "p1", orc)
    recusa("ORCAMENTO_INVALIDO", nar.gerar, "p1", orc, ESPERA)


@pytest.mark.parametrize("inteira", [False, True])
@pytest.mark.parametrize("estrago", ["audio", "sem_mp3", "sem_json", "json_ruim"])
def test_bruto_perdido_nao_trava_o_texto(nar, eleven, pasta, relogio, monkeypatch, estrago, inteira):
    antes = nar.estimar("p2", TODAS)["orcamento"]
    if estrago == "audio":
        fala_torta(eleven, audio=b"lixo" * 100)
        o1 = nar.estimar("p1", TODAS)["orcamento"]
        recusa("TEMPOS_INESPERADOS", nar.gerar, "p1", o1, ESPERA)
    else:
        fala_torta(eleven, alinhamento=alinhar("so isto"))
        o1 = nar.estimar("p1", TODAS)["orcamento"]
        recusa("TEMPOS_INESPERADOS", nar.gerar, "p1", o1, ESPERA)
        mp3, dados = (pasta / "bruto" / f"{o1}-1.{x}" for x in ("mp3", "json"))
        {"sem_mp3": mp3.unlink, "sem_json": dados.unlink,
         "json_ruim": lambda: dados.write_text('{"alinh')}[estrago]()
    e = recusa("TEMPOS_INESPERADOS", nar.gerar, "p1", o1, ESPERA)
    assert "Estime de novo" in e.mensagem and no_disco(pasta, o1)["pedidos"][0]["estado"] == "perdido"
    recusa("TEMPOS_INESPERADOS", nar.gerar, "p2", antes, ESPERA)
    assert len(eleven.faladas) == 1
    relogio.t += 100
    est = nar.estimar("p2", TODAS, inteira=inteira)
    assert any("já paga" in a for a in est["avisos"])
    assert nar.gerar("p2", est["orcamento"], ESPERA)["gasto"] == len(ROTEIRO) and len(eleven.faladas) == 2
    assert nar.conta("p1")["gasto_no_projeto"] == len(ROTEIRO)  # o que foi pago continua na conta


def test_ffmpeg_quebrado_continua_bloqueando(nar, eleven, relogio, monkeypatch, pasta):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    with monkeypatch.context() as m:
        m.setenv("PATH", "/nao-existe")
        recusa("FFMPEG_FALHOU", nar.gerar, "p1", orc, ESPERA)
        relogio.t += 100
        novo = nar.estimar("p1", TODAS)["orcamento"]
        recusa("FFMPEG_FALHOU", nar.gerar, "p1", novo, ESPERA)
    assert no_disco(pasta, orc)["pedidos"][0]["estado"] == "recebido" and len(eleven.faladas) == 1
    assert nar.gerar("p1", novo, ESPERA)["gasto"] == 0 and len(eleven.faladas) == 1


def test_refazer_aproveita_o_refazer_ja_pago(nar, eleven, relogio, monkeypatch):
    base, _ = fazer(nar)
    with monkeypatch.context() as m:
        m.setattr(modulo, "por_pausas", lambda *a: (_ for _ in ()).throw(ErroDeJob("FFMPEG_FALHOU", "x")))
        orc = nar.estimar("p1", TODAS, refazer=["c3"])["orcamento"]
        recusa("FFMPEG_FALHOU", nar.gerar, "p1", orc, ESPERA)
    relogio.t += 100
    est = nar.estimar("p1", TODAS, refazer=["c3"])
    assert any("aproveitá-la" in a for a in est["avisos"])
    r = nar.gerar("p1", est["orcamento"], ESPERA)
    assert r["gasto"] == 0 and eleven.faladas == [ROTEIRO, C3]
    assert mp3_de(nar, est["orcamento"])["c3"] != mp3_de(nar, base)["c3"]
    # refazer mais uma vez, agora sem nada pendente, gasta como sempre
    assert fazer(nar, refazer=["c3"])[1]["gasto"] == len(C3)


def test_queda_logo_depois_de_aproveitar_um_refazer(nar, eleven, pasta, relogio, monkeypatch):
    fazer(nar)
    with monkeypatch.context() as m:
        m.setattr(modulo, "por_pausas", lambda *a: (_ for _ in ()).throw(ErroDeJob("FFMPEG_FALHOU", "x")))
        recusa("FFMPEG_FALHOU", nar.gerar, "p1", nar.estimar("p1", TODAS, refazer=["c3"])["orcamento"], ESPERA)
    orc = nar.estimar("p1", TODAS, refazer=["c3"])["orcamento"]
    cair(nar, orc, monkeypatch, nar, "_cortar", depois=True)
    assert Narracao(eleven, pasta, relogio).gerar("p1", orc, ESPERA)["gasto"] == 0
    assert eleven.faladas == [ROTEIRO, C3]


def test_historico_nao_pega_gravacao_posterior(nar, eleven, relogio):
    fazer(nar)
    relogio.t += 1000
    a = nar.estimar("p1", TODAS, refazer=["c3"])["orcamento"]
    eleven.roteiro = [INCERTA]
    recusa("VOZ_INCERTA", nar.gerar, "p1", a, ESPERA)
    eleven.historico = [(relogio.t + 1000, "depois", eleven.fala(C3, 13))]
    relogio.t += 2000
    recusa("VOZ_INCERTA", nar.gerar, "p1", a, ESPERA)


def test_historico_descarta_audio_que_ja_esta_no_disco(nar, eleven, relogio):
    """Sem id na resposta normal, a gravação anterior de mesmo texto cai na folga do relógio: o áudio a denuncia."""
    fazer(nar)
    refeita = nar.estimar("p1", TODAS, refazer=["c3"])["orcamento"]
    nar.gerar("p1", refeita, ESPERA)
    anterior = Fala(eleven.mp3s(2), alinhar(C3), 13, None)
    relogio.t += 30
    orc = nar.estimar("p1", TODAS, refazer=["c3"])["orcamento"]
    eleven.roteiro = [INCERTA]
    eleven.historico = [(relogio.t - 30, "velha", anterior)]
    recusa("VOZ_INCERTA", nar.gerar, "p1", orc, ESPERA)
    eleven.historico.append((relogio.t + 1, "certa", Fala(eleven.mp3s(9), alinhar(C3), 11, None)))
    assert nar.gerar("p1", orc, ESPERA)["gasto"] == 11


def test_mensagem_de_incerto_so_promete_o_que_cumpre(nar, eleven):
    fazer(nar, [Cena(id="c0", texto="Base aqui.")])
    orc = nar.estimar("p1", [Cena(id="c0", texto="Base aqui."), TODAS[0], TODAS[2]])["orcamento"]
    eleven.roteiro = [INCERTA, INCERTA]
    e = recusa("VOZ_INCERTA", nar.gerar, "p1", orc, ESPERA)
    assert "não gasta" not in e.mensagem and "dentro do teto" in e.mensagem
    outro = nar.estimar("p1", [TODAS[1]])["orcamento"]
    assert "não gasta" in recusa("VOZ_INCERTA", nar.gerar, "p1", outro, ESPERA).mensagem


def test_le_os_orcamentos_uma_vez_por_chamada(nar, monkeypatch):
    fazer(nar, [Cena(id="c0", texto="Base aqui.")])
    for i in range(5):
        nar.estimar("p1", [Cena(id="x", texto=f"Texto {i}.")])
    lidos, real = [], modulo._ler
    monkeypatch.setattr(modulo, "_ler", lambda p: lidos.append(p.name) or real(p))
    nar.estimar("p1", [Cena(id="c0", texto="Base aqui."), *TODAS])
    de_orcamento = [n for n in lidos if n.startswith("o_")]
    assert len(de_orcamento) == len(set(de_orcamento)) == 6


def test_limpeza_de_vencidos_e_temporarios(nar, eleven, pasta, relogio):
    pronto, _ = fazer(nar)
    velho = nar.estimar("p1", [Cena(id="a", texto="Velho.")])["orcamento"]
    relogio.t += 26 * 3600
    novo = nar.estimar("p1", [Cena(id="a", texto="Novo.")])["orcamento"]
    assert {f.stem for f in (pasta / "orcamentos").glob("o_*.json")} == {pronto, novo}
    recusa("ORCAMENTO_INVALIDO", nar.gerar, "p1", velho, ESPERA)
    sobras = [pasta / "orcamentos" / ".x.json.ab.tmp", next((pasta / "vozes").iterdir()) / ".v.mp3.ab.tmp"]
    nova = pasta / "orcamentos" / ".y.json.ab.tmp"
    for f in (*sobras, nova):
        f.write_text("x")
    for f in sobras:
        os.utime(f, (time.time() - 700,) * 2)
    Narracao(eleven, pasta, relogio)
    assert not any(f.exists() for f in sobras) and nova.exists()  # recente: alguém pode estar gravando


def test_falhou_sem_nada_pago_tambem_vence(nar, eleven, relogio):
    fazer(nar, [Cena(id="c0", texto="Base aqui.")])
    cenas = [Cena(id="c0", texto="Base aqui."), *TODAS]
    nada, parte = (nar.estimar("p1", cenas)["orcamento"] for _ in range(2))
    eleven.roteiro = [SEM_SALDO, None, SEM_SALDO]
    recusa("SALDO_INSUFICIENTE", nar.gerar, "p1", nada, ESPERA)
    recusa("SALDO_INSUFICIENTE", nar.gerar, "p1", parte, ESPERA)
    relogio.t += 24 * 3600 + 1
    recusa("ORCAMENTO_INVALIDO", nar.gerar, "p1", nada, ESPERA)
    assert nar.gerar("p1", parte, ESPERA)["situacao"] == "pronto"


def test_thread_que_nao_comeca_nao_prende(nar, monkeypatch):
    orc = nar.estimar("p1", TODAS)["orcamento"]
    with monkeypatch.context() as m:
        m.setattr(modulo.threading.Thread, "start", lambda self: (_ for _ in ()).throw(RuntimeError("sem thread")))
        recusa("NARRACAO_FALHOU", nar.gerar, "p1", orc, ESPERA)
    assert nar.gerando is False
    assert nar.gerar("p1", orc, ESPERA)["situacao"] == "pronto"


def test_chave_recusada_na_busca_aparece_no_aviso(nar, eleven, pasta):
    eleven.roteiro = [INCERTA]
    eleven.achado = ErroEleven("CHAVE_RECUSADA", "x", "nao")
    orc = nar.estimar("p1", TODAS)["orcamento"]
    e = recusa("VOZ_INCERTA", nar.gerar, "p1", orc, ESPERA)
    assert "CHAVE_RECUSADA" in e.mensagem and no_disco(pasta, orc)["estado"] == "incerto"
    assert any("CHAVE_RECUSADA" in a for a in nar.estimar("p1", TODAS)["avisos"])


def test_fsync_do_arquivo_vem_antes_do_rename(tmp_path, monkeypatch):
    ordem, fsync, replace = [], os.fsync, os.replace

    def f(fd):
        ordem.append("pasta" if os.path.isdir(f"/dev/fd/{fd}") or os.fstat(fd).st_mode & 0o170000 == 0o040000
                     else f"arquivo:{os.fstat(fd).st_size}")
        fsync(fd)
    monkeypatch.setattr(modulo.os, "fsync", f)
    monkeypatch.setattr(modulo.os, "replace", lambda a, b: ordem.append("rename") or replace(a, b))
    modulo._gravar_bytes(tmp_path / "x", b"12345")
    assert ordem == ["arquivo:5", "rename", "pasta"]


# --- parar -------------------------------------------------------------------------------------------------------

def esperar(condicao, s=ESPERA):
    fim = time.time() + s
    while not condicao() and time.time() < fim:
        time.sleep(0.005)
    assert condicao()


def test_parar_no_meio_nao_envia_mais_nada_e_continua_depois(nar, eleven, pasta, relogio):
    fazer(nar, [Cena(id="c0", texto="Base aqui.")])
    eleven.faladas.clear()
    cenas = [Cena(id="c0", texto="Base aqui."), *TODAS]
    orc, fila = nar.estimar("p1", cenas)["orcamento"], nar.estimar("p2", [Cena(id="z", texto="Na fila.")])["orcamento"]
    foi, livre = threading.Event(), threading.Event()
    eleven.ao_falar = lambda: (foi.set(), livre.wait(3 * ESPERA))
    esperas = []
    ts = [threading.Thread(target=lambda p=p, o=o: esperas.append(nar.gerar(p, o, 3 * ESPERA)))  # bem mais que o join: só o parar() solta a tempo
          for p, o in (("p1", orc), ("p2", fila))]
    ts[0].start()
    assert foi.wait(ESPERA)
    ts[1].start()
    time.sleep(0.05)
    nar.parar()
    nar.parar()
    for t in ts:
        t.join(ESPERA)
    assert not any(t.is_alive() for t in ts) and not livre.is_set()  # soltos com a voz ainda no ar
    assert [e["situacao"] for e in esperas] == ["gerando", "gerando"] and nar.gerando is True
    livre.set()
    esperar(lambda: not nar.gerando)
    assert eleven.faladas == [C1]
    assert [p["estado"] for p in no_disco(pasta, orc)["pedidos"]] == ["pago", "a_enviar", "a_enviar"]
    assert nar.conta("p1")["gasto_no_projeto"] == len("Base aqui.") + len(C1)
    assert nar.gerar("p1", orc, ESPERA) == {"orcamento": orc, "situacao": "gerando"}
    assert nar.gerar("p2", fila, ESPERA)["situacao"] == "gerando"
    assert eleven.faladas == [C1] and nar.gerando is False

    eleven.ao_falar = None
    nova = Narracao(eleven, pasta, relogio)
    r = nova.gerar("p1", orc, ESPERA)
    assert r["situacao"] == "pronto" and r["gasto"] == len(C1 + C2 + C3) and eleven.faladas == [C1, C2, C3]
    assert nova.gerar("p2", fila, ESPERA)["situacao"] == "pronto"


def test_parar_com_o_ultimo_pedido_no_ar_termina_pronto(nar, eleven, pasta):
    orc, soltar = em_voo(nar, eleven)
    nar.parar()
    soltar()
    esperar(lambda: not nar.gerando)
    assert no_disco(pasta, orc)["estado"] == "pronto" and nar.gerar("p1", orc)["situacao"] == "pronto"


def test_parar_entre_marcar_e_enviar_nao_deixa_janela(nar, eleven, pasta):
    """parar() só volta com a porta fechada: quem já passou por ela é o pedido no ar; ninguém passa depois."""
    orc = nar.estimar("p1", TODAS)["orcamento"]
    nar.parar()
    assert nar.gerar("p1", orc, 5)["situacao"] == "gerando"
    assert eleven.faladas == [] and no_disco(pasta, orc)["estado"] == "aberto"


def test_parar_durante_a_busca_no_historico(nar, eleven, pasta, monkeypatch):
    monkeypatch.setattr(modulo, "ESPERA_HISTORICO_S", 60)
    eleven.roteiro = [INCERTA]
    orc = nar.estimar("p1", TODAS)["orcamento"]
    nar.gerar("p1", orc)
    esperar(lambda: eleven.procuras)
    nar.parar()
    esperar(lambda: not nar.gerando)
    assert no_disco(pasta, orc)["pedidos"][0]["estado"] == "incerto" and len(eleven.faladas) == 1


def test_parar_desligada(pasta):
    Narracao(None, pasta).parar()


# --- correção 2: erro passageiro não descarta voz paga, e a conta guarda o que é incerto -------------------------

def sem_corte(m):
    """O ffmpeg inteiro quebrado, do jeito que o módulo o enxerga."""
    for nome in ("cortar_mp3", "por_pausas"):
        m.setattr(modulo, nome, lambda *a: (_ for _ in ()).throw(ErroDeJob("FFMPEG_FALHOU", "x")))


def pago_sem_corte(nar, monkeypatch, projeto="p1"):
    with monkeypatch.context() as m:
        sem_corte(m)
        orc = nar.estimar(projeto, TODAS)["orcamento"]
        recusa("FFMPEG_FALHOU", nar.gerar, projeto, orc, ESPERA)
    return orc


@pytest.mark.parametrize("onde", ["orcamentos", "bruto", "vozes", "gastos", "lista"])
def test_erro_de_leitura_passageiro_nao_marca_nada_nem_paga(nar, eleven, pasta, monkeypatch, onde):
    fazer(nar, [Cena(id="c0", texto="Base aqui.")])
    orc = pago_sem_corte(nar, monkeypatch)
    novo = nar.estimar("p1", TODAS)["orcamento"]
    vozes_de_antes, enviados = set((pasta / "vozes").rglob("*")), len(eleven.faladas)
    real_ler, real_listar = modulo.Path.read_bytes, os.listdir

    def ler(self):
        if onde in self.parts:
            raise OSError(errno.EMFILE, "muitos arquivos")
        return real_ler(self)

    def listar(p="."):
        if pasta in (modulo.Path(p), *modulo.Path(p).parents):
            raise OSError(errno.EMFILE, "muitos arquivos")
        return real_listar(p)
    base = [Cena(id="c0", texto="Base aqui."), TODAS[0]]
    with monkeypatch.context() as m:
        if onde == "lista":
            m.setattr(modulo.os, "listdir", listar)
        else:
            m.setattr(modulo.Path, "read_bytes", ler)
        chamadas = [lambda: nar.gerar("p1", novo, ESPERA), lambda: nar.estimar("p1", base), lambda: nar.conta("p1")]
        if onde in ("bruto", "vozes"):
            chamadas = chamadas[:1] if onde == "bruto" else chamadas[:2]
        for f in chamadas:
            recusa("NARRACAO_FALHOU", f)
    assert not list(pasta.rglob("*.ruim")) and len(eleven.faladas) == enviados
    assert set((pasta / "vozes").rglob("*")) >= vozes_de_antes
    # com a conta ilegível o corte, que é de graça, já tinha terminado
    assert no_disco(pasta, orc)["pedidos"][0]["estado"] == ("pago" if onde == "gastos" else "recebido")
    r = nar.gerar("p1", novo, ESPERA)
    assert r["situacao"] == "pronto" and r["gasto"] == 0 and len(eleven.faladas) == enviados
    assert nar.gerar("p1", orc, ESPERA)["gasto"] == len(ROTEIRO)


def test_json_do_bruto_sem_permissao_por_um_instante(nar, eleven, pasta, monkeypatch):
    orc = pago_sem_corte(nar, monkeypatch)
    dados = pasta / "bruto" / f"{orc}-1.json"
    dados.chmod(0)
    recusa("NARRACAO_FALHOU", nar.gerar, "p1", orc, ESPERA)
    dados.chmod(0o644)
    assert nar.gerar("p1", orc, ESPERA)["gasto"] == len(ROTEIRO) and len(eleven.faladas) == 1


def test_subida_com_um_orcamento_sem_leitura_nao_desliga_a_narracao(nar, eleven, pasta, relogio):
    orc, _ = fazer(nar)
    f = pasta / "orcamentos" / f"{orc}.json"
    f.chmod(0)
    nova = Narracao(eleven, pasta, relogio)
    f.chmod(0o644)
    assert nova.gerar("p1", orc, ESPERA)["situacao"] == "pronto" and not list(pasta.rglob("*.ruim"))


@pytest.mark.parametrize("saida", [-9, 255, 243, 244])
def test_ffmpeg_morto_no_meio_nao_e_audio_perdido(nar, eleven, pasta, monkeypatch, saida):
    """Morto por sinal (-9; o ffmpeg trata o SIGTERM e sai com 255), sem permissão ou sem memória."""
    orc = pago_sem_corte(nar, monkeypatch)
    real = subprocess.run

    def run(a, **k):
        if a[0] == "ffmpeg" and any("/bruto/" in str(x) for x in a):
            # Morto depois de já ter reclamado de um trecho: a frase está lá e mesmo assim não prova nada.
            dito = "Invalid data found" if saida in (-9, 255) else "Cannot allocate memory"
            return subprocess.CompletedProcess(a, saida, "", dito if k.get("text") else dito.encode())
        return real(a, **k)
    with monkeypatch.context() as m:
        m.setattr(subprocess, "run", run)
        recusa("FFMPEG_FALHOU", nar.gerar, "p1", orc, ESPERA)
    assert no_disco(pasta, orc)["pedidos"][0]["estado"] == "recebido"
    assert nar.gerar("p1", orc, ESPERA)["situacao"] == "pronto" and len(eleven.faladas) == 1


@pytest.mark.parametrize("quem", ["o_proprio", "outro"])
def test_perdido_nao_e_definitivo(nar, eleven, pasta, monkeypatch, quem):
    orc = pago_sem_corte(nar, monkeypatch)
    mp3 = pasta / "bruto" / f"{orc}-1.mp3"
    bom = mp3.read_bytes()
    mp3.write_bytes(b"lixo" * 100)
    recusa("TEMPOS_INESPERADOS", nar.gerar, "p1", orc, ESPERA)
    assert no_disco(pasta, orc)["pedidos"][0]["estado"] == "perdido"
    est = nar.estimar("p1", TODAS)
    assert any("mais uma vez" in a and "paga de novo" in a for a in est["avisos"])
    mp3.write_bytes(bom)
    r = nar.gerar("p1", orc if quem == "o_proprio" else est["orcamento"], ESPERA)
    assert r["situacao"] == "pronto" and len(eleven.faladas) == 1


def test_audio_que_decodifica_mas_nao_corta_nunca_paga_outro(nar, eleven, pasta, relogio, monkeypatch):
    real = modulo.cortar_mp3

    def cortar(origem, *a):
        if "bruto" in origem.parts:
            raise ErroDeJob("FFMPEG_FALHOU", "x")
        real(origem, *a)
    with monkeypatch.context() as m:
        m.setattr(modulo, "cortar_mp3", cortar)
        for i in range(3):
            relogio.t += 100
            orc = nar.estimar("p1", TODAS, inteira=i == 2)["orcamento"]
            recusa("FFMPEG_FALHOU", nar.gerar, "p1", orc, ESPERA)
    assert len(eleven.faladas) == 1
    assert nar.gerar("p1", orc, ESPERA)["gasto"] == 0 and len(eleven.faladas) == 1


def test_conta_guarda_o_incerto_ate_o_historico_confirmar(nar, eleven, relogio):
    eleven.roteiro = [INCERTA]
    velho = nar.estimar("p1", TODAS)["orcamento"]
    recusa("VOZ_INCERTA", nar.gerar, "p1", velho, ESPERA)
    quando = relogio.t
    relogio.t += 1000
    novo, _ = fazer(nar)
    vozes = mp3_de(nar, novo)
    c = nar.conta("p1")
    assert (c["gasto_no_projeto"], c["gasto_incerto"]) == (len(ROTEIRO), len(ROTEIRO))
    assert nar.estimar("p1", TODAS, refazer=["c3"])["avisos"] == []
    eleven.historico = [(quando + 1, "achada", Fala(eleven.mp3s(8), alinhar(ROTEIRO), 33, None))]
    r = nar.gerar("p1", velho, ESPERA)
    assert r["situacao"] == "pronto" and r["gasto"] == 33 and len(eleven.faladas) == 2
    c = nar.conta("p1")
    assert (c["gasto_no_projeto"], c["gasto_incerto"]) == (len(ROTEIRO) + 33, 0)
    assert mp3_de(nar, velho) == vozes == mp3_de(nar, fazer(nar)[0])  # confirmar o valor não troca a voz em uso


def test_aviso_de_voz_sem_corte_diz_que_pode_pagar_de_novo(nar, monkeypatch):
    pago_sem_corte(nar, monkeypatch)
    avisos = nar.estimar("p1", TODAS)["avisos"]
    assert any("aproveitá-la" in a and "se não der para aproveitar, paga de novo" in a for a in avisos)


def test_aviso_de_pedido_igual_diz_em_andamento(nar, eleven):
    """O MCP da central procura as palavras "em andamento" neste aviso para mandar esperar em vez de gerar. Mudar a
    frase aqui quebra o MCP sem nenhum erro."""
    orc, soltar = em_voo(nar, eleven)
    avisos = nar.estimar("p2", TODAS)["avisos"]
    soltar()
    nar.gerar("p1", orc, ESPERA)
    assert any("em andamento" in a for a in avisos)


@pytest.mark.parametrize("estrago", ["cortado_antes_das_chaves", "zeros", "cortado_entre_cenas"])
def test_ruim_sem_a_chave_do_texto_recusa_quem_estimou_antes(nar, eleven, pasta, estrago):
    antes = nar.estimar("p2", TODAS)["orcamento"]
    eleven.roteiro = [INCERTA]
    orc = nar.estimar("p1", TODAS)["orcamento"]
    recusa("VOZ_INCERTA", nar.gerar, "p1", orc, ESPERA)
    f = pasta / "orcamentos" / f"{orc}.json"
    cru = f.read_bytes()
    f.write_bytes({"cortado_antes_das_chaves": cru[:60], "zeros": b"\0" * len(cru),
                   "cortado_entre_cenas": cru[:cru.index(b'"chave"') + 10]}[estrago])
    recusa("VOZ_INCERTA", nar.gerar, "p2", antes, ESPERA)
    assert len(eleven.faladas) == 1
    est = nar.estimar("p2", TODAS)
    assert any("ilegível" in a for a in est["avisos"])
    assert nar.gerar("p2", est["orcamento"], ESPERA)["situacao"] == "pronto"


def test_ruim_de_outro_texto_nao_avisa_nem_recusa(nar, pasta, eleven):
    outro = nar.estimar("p1", TODAS)["orcamento"]
    antes = nar.estimar("p2", [Cena(id="z", texto="Nada a ver.")])["orcamento"]
    f = pasta / "orcamentos" / f"{outro}.json"
    f.write_bytes(f.read_bytes()[:-5])  # ilegível, mas com todas as chaves à vista
    assert nar.gerar("p2", antes, ESPERA)["situacao"] == "pronto"
    assert nar.estimar("p3", [Cena(id="y", texto="Outra coisa.")])["avisos"] == []
    assert any("ilegível" in a for a in nar.estimar("p3", TODAS)["avisos"])
    assert nar.estimar("p3", [Cena(id="y", texto="Outra coisa.")])["avisos"] == []


# --- ajustes finais: tempos colados e arquivo alheio não prendem voz já paga -------------------------------------

def tempos_colados(texto, cena):
    """Alinhamento em que todos os tempos de `cena` são o mesmo instante, colado nas vizinhas: o trecho tem 0 s."""
    al = alinhar(texto)
    i = texto.index(cena)
    j = i + len(cena)
    ini, fim = al["character_start_times_seconds"], al["character_end_times_seconds"]
    t = fim[i - 2]  # fim da última letra da cena anterior; i - 1 e j são os espaços que juntam as cenas
    for k in range(i - 1, j + 1):
        ini[k] = fim[k] = t
    ini[j + 1] = t
    return al


def test_tempos_colados_avisam_e_deixam_a_estimativa_nova_pagar(nar, eleven, pasta, relogio, monkeypatch):
    antes = nar.estimar("p2", TODAS)["orcamento"]
    fala_torta(eleven, alinhamento=tempos_colados(ROTEIRO, C2))
    cortes, real = [], modulo.cortar_mp3
    monkeypatch.setattr(modulo, "cortar_mp3", lambda o, d, a, b: cortes.append(b - a) or real(o, d, a, b))
    orc = nar.estimar("p1", TODAS)["orcamento"]
    for _ in range(2):
        e = recusa("TEMPOS_INESPERADOS", nar.gerar, "p1", orc, ESPERA)
        assert '"c2"' in e.mensagem
    assert cortes == []  # recusado antes de chamar o ffmpeg, sem cortar nem as cenas boas
    assert no_disco(pasta, orc)["pedidos"][0]["estado"] == "recebido"
    recusa("TEMPOS_INESPERADOS", nar.gerar, "p2", antes, ESPERA)  # estimado antes: não foi avisado
    assert len(eleven.faladas) == 1
    relogio.t += 10
    est = nar.estimar("p1", TODAS)
    assert any("se não der para aproveitar, paga de novo" in a for a in est["avisos"])
    assert nar.gerar("p1", est["orcamento"], ESPERA)["gasto"] == len(ROTEIRO) and len(eleven.faladas) == 2
    assert nar.gerar("p1", orc, ESPERA)["situacao"] == "pronto" and len(eleven.faladas) == 2


def test_pronto_entrega_mesmo_com_orcamento_alheio_sem_leitura(nar, eleven, pasta, caplog):
    orc, r = fazer(nar)
    novo = nar.estimar("p1", [Cena(id="n", texto="Fala nova.")])["orcamento"]
    alheio = nar.estimar("p2", [Cena(id="z", texto="Nada a ver.")])["orcamento"]
    f = pasta / "orcamentos" / f"{alheio}.json"
    f.chmod(0)
    try:
        assert nar.gerar("p1", orc, ESPERA) == r
        assert len(nar.pacote("p1", orc)) == 3
        # O total desta resposta é só o que já está registrado: o log diz que faltou conferir um orçamento.
        assert "sem conferir" in caplog.text
        for g in (lambda: nar.conta("p1"), lambda: nar.estimar("p1", TODAS), lambda: nar.gerar("p1", novo, ESPERA)):
            e = recusa("NARRACAO_FALHOU", g)
            assert e.mensagem.endswith("Repetir não gasta de novo o que já foi pago. Se continuar, avise quem cuida "
                                       "do servidor.")
        assert len(eleven.faladas) == 1
    finally:
        f.chmod(0o644)
    assert nar.gerar("p1", novo, ESPERA)["situacao"] == "pronto"


def test_falha_ao_listar_ou_conferir_vai_para_o_log(tmp_path, monkeypatch, caplog):
    def negado(*a, **k):
        raise PermissionError("x")
    with monkeypatch.context() as m:
        m.setattr(modulo.os, "listdir", negado)
        recusa("NARRACAO_FALHOU", modulo._listar, tmp_path / "orcamentos", "*")
    with monkeypatch.context() as m:
        m.setattr(modulo.os, "stat", negado)
        recusa("NARRACAO_FALHOU", modulo._existe, tmp_path / "bruto" / "o_1-1.mp3")
    listar, conferir = [r.getMessage() for r in caplog.records]
    assert "orcamentos" in listar and "PermissionError" in listar
    assert "o_1-1.mp3" in conferir and "PermissionError" in conferir


# --- revisão final ------------------------------------------------------------------------------------------------

def test_pronto_informa_o_gasto_sem_confirmacao(nar, eleven, relogio, pasta):
    """A fica incerto, B gera a mesma fala, A é repetido: pronto com gasto 0, mas até N podem ter sido cobrados."""
    eleven.roteiro = [INCERTA]
    a = nar.estimar("p1", TODAS)["orcamento"]
    recusa("VOZ_INCERTA", nar.gerar, "p1", a, ESPERA)
    relogio.t += 10
    _, rb = fazer(nar, projeto="p2")
    assert rb["gasto_incerto"] == 0  # é o do projeto, não o do estúdio
    r = nar.gerar("p1", a, ESPERA)
    assert (r["situacao"], r["gasto"], r["gasto_no_projeto"]) == ("pronto", 0, 0)
    assert r["gasto_incerto"] == nar.conta("p1")["gasto_incerto"] == len(ROTEIRO)
    alheio = nar.estimar("p3", [Cena(id="z", texto="Nada a ver.")])["orcamento"]
    f = pasta / "orcamentos" / f"{alheio}.json"
    f.chmod(0)
    try:
        assert nar.gerar("p1", a, ESPERA) == r  # o que está registrado
    finally:
        f.chmod(0o644)


def test_pronto_conta_o_incerto_de_outro_orcamento_do_projeto(nar, eleven):
    """O incerto ainda em aberto também entra, não só o que já foi resolvido com a voz de outro orçamento."""
    eleven.roteiro = [INCERTA]
    a = nar.estimar("p1", TODAS)["orcamento"]
    recusa("VOZ_INCERTA", nar.gerar, "p1", a, ESPERA)
    _, r = fazer(nar, [Cena(id="z", texto="Nada a ver.")])
    assert r["situacao"] == "pronto" and r["gasto"] > 0
    assert r["gasto_incerto"] == nar.conta("p1")["gasto_incerto"] == len(ROTEIRO)


def test_gerando_nao_traz_conta(nar, eleven):
    orc, soltar = em_voo(nar, eleven)
    assert nar.gerar("p1", orc) == {"orcamento": orc, "situacao": "gerando"}
    soltar()
    assert nar.gerar("p1", orc, ESPERA)["gasto_incerto"] == 0


def test_palavra_longa_demais_nao_e_paga(nar, eleven, pasta):
    e = recusa("ENTRADA_INVALIDA", nar.estimar, "p1", [TODAS[0], Cena(id="longa", texto="Oi " + "a" * 201)])
    assert '"longa"' in e.mensagem and "aaa" not in e.mensagem
    assert eleven.faladas == [] and not list((pasta / "orcamentos").iterdir())
    assert nar.estimar("p1", [Cena(id="longa", texto="Oi " + "a" * 200)])["pedidos"] == 1
