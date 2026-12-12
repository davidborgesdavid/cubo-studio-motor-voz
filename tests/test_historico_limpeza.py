"""Limpeza de 30 dias: estrela protege, job aberto nunca sai, vídeo vencido gera videos-apagar só da versão (origem
expiracao), a pasta só sai depois que o apagar terminou e a primeira limpeza dá a carência da implantação."""
import json
import logging
import shutil
from datetime import timedelta

import pytest

from falsos import definir_status
from historico_falsos import AGORA, inicio_antigo, jid, job_falso
from studio_api import historico as H
from studio_api.erros import ApiErro
from studio_api.jobs import Jobs

VELHO = AGORA - timedelta(days=31)
PAR = {"cliente": "orna", "projeto": "p1"}
VERSAO = {"cliente": "orna", "projeto": "p1", "tipo": "previa", "arquivo": "previa-3.mp4"}


class Apagador:
    """Faz o papel de criar_apagar_versao: grava um videos-apagar aberto e devolve o status."""

    def __init__(self, root, erro=None):
        self.root, self.erro, self.pedidos = root, erro, []

    def __call__(self, versao, origem):
        if self.erro:
            raise self.erro
        self.pedidos.append((versao, origem))
        novo = jid(0x900 + len(self.pedidos))
        job_falso(self.root, novo, "videos-apagar", status="aceito", origem=origem, escopo_origem=origem,
                  cliente=origem, parametros={**PAR, "modo": "versao", "tipo": versao["tipo"],
                                              "versao": versao["arquivo"]})
        return {"id": novo}


@pytest.fixture
def relogio():
    return [AGORA]


@pytest.fixture
def hist(root, relogio):
    inicio_antigo(root)  # a limpeza já roda há um ano: sem a carência da implantação
    return H.Historico(Jobs(root), root, relogio=lambda: relogio[0])


def previa_no_projeto(root, nome="previa-3.mp4"):
    arq = root / "clientes" / "orna" / "projetos" / "p1" / ".tmp" / nome
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_bytes(b"mp4")
    return arq


def video_velho(root, n, quando=VELHO, versao=".tmp/previa-3.mp4"):
    return job_falso(root, jid(n, quando), "videos-previa", criado_em=quando, marca="orna", parametros=PAR,
                     resultado={"qc": {"previa": versao}}, saidas={"arquivos/previa-3.mp4": b"mp4"})


def test_primeira_limpeza_grava_o_inicio_e_da_carencia(root, relogio):
    """Job de 60 dias atrás não sai na primeira passada; vence 30 dias depois do início, e a tela mostra isso."""
    h = H.Historico(Jobs(root), root, relogio=lambda: relogio[0])
    velho = AGORA - timedelta(days=60)
    pasta = job_falso(root, jid(1, velho), "falar", criado_em=velho)
    assert h.limpar(Apagador(root)) == {"removido": 0, "esperando": 0, "adiado": 0}
    assert pasta.exists()
    gravado = json.loads((root / "trabalho" / H.ARQUIVO_INICIO).read_text(encoding="utf-8"))
    assert H.instante(gravado["inicio"]) == AGORA
    assert h.itens()[0]["expira_em"] == AGORA + timedelta(days=30)
    relogio[0] = AGORA + timedelta(days=29, hours=23)
    assert h.limpar(Apagador(root))["removido"] == 0 and pasta.exists()
    relogio[0] = AGORA + timedelta(days=30, minutes=1)
    outro = H.Historico(Jobs(root), root, relogio=lambda: relogio[0])  # depois de reiniciar: o início fica
    assert outro.limpar(Apagador(root))["removido"] == 1 and not pasta.exists()
    assert H.instante(json.loads((root / "trabalho" / H.ARQUIVO_INICIO).read_text(encoding="utf-8"))["inicio"]) == AGORA


def test_vencido_sai_estrela_fica_aberto_nunca(root, hist, caplog):
    sai = job_falso(root, jid(1, VELHO), "falar", criado_em=VELHO)
    erro = job_falso(root, jid(2, VELHO), "falar", criado_em=VELHO, status="erro")
    guardado = job_falso(root, jid(3, VELHO), "falar", criado_em=VELHO)
    H.marcar(guardado, guardado=True)
    rodando = job_falso(root, jid(4, VELHO), "falar", criado_em=VELHO, status="rodando")
    na_fila = job_falso(root, jid(5, VELHO), "falar", criado_em=VELHO, status="na_fila")
    outro = job_falso(root, jid(6, VELHO), "transcrever", criado_em=VELHO)
    amostra = job_falso(root, jid(8, VELHO), "amostra-voz", criado_em=VELHO)
    novo = job_falso(root, jid(7, AGORA - timedelta(days=29)), "falar", criado_em=AGORA - timedelta(days=29))
    caplog.set_level(logging.INFO, logger="studio_api.historico")
    conta = hist.limpar(Apagador(root))
    assert conta == {"removido": 2, "esperando": 0, "adiado": 0}
    assert not sai.exists() and not erro.exists()
    assert all(p.exists() for p in (guardado, rodando, na_fila, outro, amostra, novo))
    assert sum("apagado" in r.getMessage() for r in caplog.records) == 2


def test_video_vencido_gera_apagar_so_da_versao_e_a_pasta_sai_depois(root, hist):
    arq = previa_no_projeto(root)
    pasta = video_velho(root, 1)
    apagador = Apagador(root)
    assert hist.limpar(apagador) == {"removido": 0, "esperando": 1, "adiado": 0}
    assert apagador.pedidos == [(VERSAO, "expiracao")]
    assert pasta.exists() and arq.exists()
    exp = H.ler(pasta)["expirando"]
    assert exp["job"] == jid(0x901) and exp["em"] == AGORA.isoformat()
    assert hist.limpar(apagador)["esperando"] == 1 and len(apagador.pedidos) == 1  # apagar ainda aberto
    definir_status(root, jid(0x901), "concluido")
    assert hist.limpar(apagador)["removido"] == 1
    assert not pasta.exists()


def test_guardar_durante_a_expiracao_e_recusado(root, hist):
    previa_no_projeto(root)
    video_velho(root, 1)
    hist.limpar(Apagador(root))
    with pytest.raises(ApiErro) as e:
        hist.aplicar(jid(1, VELHO), {"guardado": True})
    assert e.value.status == 409 and e.value.codigo == "EXPIRANDO"


def test_aplicar_normaliza_o_titulo_e_tira_a_estrela(root, hist):
    pasta = job_falso(root, jid(1), "falar")
    item = hist.aplicar(jid(1), {"guardado": True, "titulo": "  Abertura \n  da Orna " + "x" * 200})
    assert item["guardado"] and item["expira_em"] is None and len(item["titulo"]) == H.TITULO_MAX
    assert hist.aplicar(jid(1), {"guardado": False, "titulo": ""})["guardado"] is False
    assert H.ler(pasta) == {}
    job_falso(root, jid(2), "transcrever")
    with pytest.raises(ApiErro) as e:
        hist.aplicar(jid(2), {"guardado": True})
    assert e.value.status == 404


@pytest.mark.parametrize("protecao", ["no_prazo", "guardado"])
def test_versao_protegida_por_outro_job(root, hist, protecao):
    arq = previa_no_projeto(root)
    velho = video_velho(root, 1)
    quando = AGORA - timedelta(days=5) if protecao == "no_prazo" else VELHO
    outro = video_velho(root, 2, quando=quando)
    if protecao == "guardado":
        H.marcar(outro, guardado=True)
    apagador = Apagador(root)
    assert hist.limpar(apagador)["removido"] == 1
    assert apagador.pedidos == [] and arq.exists() and not velho.exists() and outro.exists()


class ApagadorDaCentral(Apagador):
    """Como o criar_apagar_versao de verdade: com videos-* aberto no projeto, 409 PROJETO_OCUPADO."""

    def __call__(self, versao, origem):
        if Jobs(self.root).abertos_do_projeto(versao["cliente"], versao["projeto"]):
            raise ApiErro(409, "PROJETO_OCUPADO", "há job deste projeto na fila ou rodando")
        return super().__call__(versao, origem)


def test_dois_vencidos_da_mesma_versao_nao_se_protegem(root, hist):
    """Nenhum dos dois protege a versão do outro: o primeiro pede o apagar; o segundo esbarra no apagar aberto (409)
    e fica adiado; depois que o apagar termina, ele sai (a versão já sumiu)."""
    arq = previa_no_projeto(root)
    um, dois = video_velho(root, 1), video_velho(root, 2)
    apagador = ApagadorDaCentral(root)
    assert hist.limpar(apagador) == {"removido": 0, "esperando": 1, "adiado": 1}
    assert apagador.pedidos == [(VERSAO, "expiracao")]
    assert H.ler(um)["expirando"]["job"] == jid(0x901) and "expirando" not in H.ler(dois)
    arq.unlink()  # o motor apagou a versão
    definir_status(root, jid(0x901), "concluido")
    assert hist.limpar(apagador) == {"removido": 2, "esperando": 0, "adiado": 0}
    assert not um.exists() and not dois.exists() and len(apagador.pedidos) == 1


def test_versao_de_job_rodando_nao_fica_no_cache(root, hist):
    """C1: o resultado.json de um job rodando ainda não diz a versão; ao terminar, ela tem de aparecer."""
    pasta = job_falso(root, jid(2), "videos-previa", parametros=PAR, status="rodando")
    status = {"id": jid(2), "capacidade": "videos-previa", "status": "rodando"}
    assert hist.versao(status) is None
    (pasta / "saida" / "resultado.json").write_text(json.dumps({"qc": {"previa": ".tmp/previa-3.mp4"}}))
    assert hist.versao({**status, "status": "concluido"}) == VERSAO


def test_job_de_video_aberto_no_projeto_protege_a_versao(root, hist, relogio):
    """C1: o motor reaproveita a prévia (previaReaproveitavel). Um videos-* rodando no projeto protege a versão do
    vencido (que fica adiado, mesmo sem 409 do criar_apagar); ao terminar com a mesma prévia, o passe seguinte tira
    o vencido sem apagar a versão."""
    arq = previa_no_projeto(root)
    velho = video_velho(root, 1)
    novo = job_falso(root, jid(2), "videos-previa", parametros=PAR, status="rodando")
    apagador = Apagador(root)
    assert hist._protegida(VERSAO, jid(1, VELHO), {jid(1, VELHO)})
    assert hist.limpar(apagador) == {"removido": 0, "esperando": 0, "adiado": 1}
    assert apagador.pedidos == [] and arq.exists() and velho.exists() and "expirando" not in H.ler(velho)
    (novo / "saida" / "resultado.json").write_text(json.dumps({"qc": {"previa": ".tmp/previa-3.mp4"}}))
    definir_status(root, jid(2), "concluido")
    relogio[0] += timedelta(hours=2)
    assert hist.limpar(apagador) == {"removido": 1, "esperando": 0, "adiado": 0}
    assert apagador.pedidos == [] and arq.exists() and novo.exists() and not velho.exists()


def test_job_rodando_que_termina_entre_dois_passes(root, hist, relogio):
    """C1, o caso do revisor: o 1º passe adia (projeto ocupado) com o novo rodando; o novo termina com a mesma
    prévia; no 2º passe a versão continua protegida (nada de None guardado no cache)."""
    arq = previa_no_projeto(root)
    velho = video_velho(root, 1)
    novo = job_falso(root, jid(2), "videos-previa", parametros=PAR, status="rodando")
    apagador = ApagadorDaCentral(root)
    conta = hist.limpar(apagador)
    assert apagador.pedidos == [] and arq.exists() and conta["esperando"] == 0
    (novo / "saida" / "resultado.json").write_text(json.dumps({"qc": {"previa": ".tmp/previa-3.mp4"}}))
    definir_status(root, jid(2), "concluido")
    relogio[0] += timedelta(hours=2)
    hist.limpar(apagador)
    assert apagador.pedidos == [] and arq.exists() and novo.exists() and not velho.exists()


def test_estrela_no_meio_do_passe_vence_a_limpeza(root, hist):
    """I1: a estrela marcada enquanto o passe roda (aqui, dentro do criar_apagar do 1º job) é relida antes de tirar o
    2º; e quem tenta pôr estrela no 1º, já saindo, leva 409 (o expirando provisório foi gravado antes)."""
    previa_no_projeto(root)
    video_velho(root, 1)
    fala = job_falso(root, jid(2, VELHO), "falar", criado_em=VELHO)
    recusas = []

    class Estrela(Apagador):
        def __call__(self, versao, origem):
            hist.aplicar(jid(2, VELHO), {"guardado": True})
            try:
                hist.aplicar(jid(1, VELHO), {"guardado": True})
            except ApiErro as e:
                recusas.append(e.status)
            return super().__call__(versao, origem)

    conta = hist.limpar(Estrela(root))
    assert recusas == [409]
    assert conta["esperando"] == 1 and conta["removido"] == 0
    assert fala.exists() and H.ler(fala) == {"guardado": True}
    marcas = H.ler(root / "trabalho" / jid(1, VELHO))
    assert marcas["expirando"]["job"] == jid(0x901) and "guardado" not in marcas


def test_erro_no_criar_apagar_tira_o_expirando_provisorio(root, hist):
    previa_no_projeto(root)
    pasta = video_velho(root, 1)
    vistos = []

    class Olha(Apagador):
        def __call__(self, versao, origem):
            vistos.append(H.ler(pasta).get("expirando"))
            raise ApiErro(409, "PROJETO_OCUPADO", "ocupado")

    assert hist.limpar(Olha(root))["adiado"] == 1
    assert vistos and vistos[0]["job"] is None  # provisório gravado antes de pedir o apagar
    assert "expirando" not in H.ler(pasta)
    hist.aplicar(jid(1, VELHO), {"guardado": True})  # depois do erro, a estrela volta a valer


def test_historico_ilegivel_nunca_apaga(root, hist, caplog):
    """M2: historico.json ilegível pode ter a estrela: a limpeza pula o job e avisa."""
    pasta = job_falso(root, jid(1, VELHO), "falar", criado_em=VELHO)
    (pasta / H.ARQUIVO).write_text("{quebrado", encoding="utf-8")
    caplog.set_level(logging.WARNING, logger="studio_api.historico")
    assert hist.limpar(Apagador(root))["removido"] == 0
    assert pasta.exists() and any("ilegível" in r.getMessage() for r in caplog.records)
    assert H.ler(pasta) == {}  # para a tela, continua vazio


def test_apagar_que_sumiu_com_a_versao_ainda_no_projeto_nao_remove(root, hist):
    """M4: o videos-apagar sumiu (limpo à mão) mas a versão continua no projeto: pede de novo em vez de largar o
    arquivo para trás."""
    arq = previa_no_projeto(root)
    pasta = video_velho(root, 1)
    apagador = Apagador(root)
    hist.limpar(apagador)
    shutil.rmtree(root / "trabalho" / jid(0x901))
    assert hist.limpar(apagador) == {"removido": 0, "esperando": 0, "adiado": 1}
    assert pasta.exists() and arq.exists() and "expirando" not in H.ler(pasta)
    assert hist.limpar(apagador)["esperando"] == 1 and len(apagador.pedidos) == 2
    shutil.rmtree(root / "trabalho" / jid(0x902))
    arq.unlink()  # agora sim, a versão saiu: a pasta do job pode ir
    assert hist.limpar(apagador)["removido"] == 1 and not pasta.exists()


def test_marcar_direto_atualiza_o_historico_em_memoria(root, hist):
    """I3a: as marcas ficam em memória; marcar (do módulo ou do Historico) atualiza a cópia de quem já leu."""
    pasta = job_falso(root, jid(1), "falar")
    assert hist.itens()[0]["guardado"] is False
    H.marcar(pasta, guardado=True)
    assert hist.itens()[0]["guardado"] is True
    hist.marcar(jid(1), titulo="Abertura")
    assert hist.itens()[0]["titulo"] == "Abertura" and H.ler(pasta) == {"guardado": True, "titulo": "Abertura"}


def test_versao_que_ja_sumiu_so_remove_a_pasta(root, hist):
    pasta = video_velho(root, 1)
    apagador = Apagador(root)
    assert hist.limpar(apagador)["removido"] == 1
    assert apagador.pedidos == [] and not pasta.exists()


def test_erro_ao_criar_o_apagar_adia(root, hist):
    previa_no_projeto(root)
    pasta = video_velho(root, 1)
    apagador = Apagador(root, erro=ApiErro(409, "PROJETO_OCUPADO", "há job deste projeto"))
    assert hist.limpar(apagador) == {"removido": 0, "esperando": 0, "adiado": 1}
    assert pasta.exists() and "expirando" not in H.ler(pasta)


def test_apagar_com_erro_tenta_de_novo_no_passe_seguinte(root, hist):
    previa_no_projeto(root)
    pasta = video_velho(root, 1)
    apagador = Apagador(root)
    hist.limpar(apagador)
    definir_status(root, jid(0x901), "erro")
    assert hist.limpar(apagador)["adiado"] == 1 and "expirando" not in H.ler(pasta)
    hist.limpar(apagador)
    assert len(apagador.pedidos) == 2


def test_apagar_da_expiracao_com_mais_de_30_dias_sai(root, hist):
    velho = job_falso(root, jid(1, VELHO), "videos-apagar", criado_em=VELHO, origem="expiracao")
    do_painel = job_falso(root, jid(2, VELHO), "videos-apagar", criado_em=VELHO, origem="painel")
    assert hist.limpar(Apagador(root))["removido"] == 1
    assert not velho.exists() and do_painel.exists()


def test_talvez_limpar_no_maximo_uma_vez_por_hora(root, hist, relogio):
    assert hist.talvez_limpar(Apagador(root)) is not None
    relogio[0] = AGORA + timedelta(minutes=59)
    assert hist.talvez_limpar(Apagador(root)) is None
    relogio[0] = AGORA + timedelta(minutes=61)
    assert hist.talvez_limpar(Apagador(root)) is not None


def test_apagar_pelo_painel(root, hist):
    previa_no_projeto(root)
    dois_dias = AGORA - timedelta(days=2)
    video = video_velho(root, 1, quando=dois_dias)
    apagador = Apagador(root)
    assert hist.apagar(jid(1, dois_dias), apagador) == "esperando"
    assert apagador.pedidos == [(VERSAO, "painel")] and video.exists()
    fala = job_falso(root, jid(2), "falar")
    assert hist.apagar(jid(2), apagador) == "removido" and not fala.exists()
    job_falso(root, jid(3), "falar", status="rodando")
    with pytest.raises(ApiErro) as e:
        hist.apagar(jid(3), apagador)
    assert e.value.status == 409
    job_falso(root, jid(4), "transcrever")
    with pytest.raises(ApiErro) as e:
        hist.apagar(jid(4), apagador)
    assert e.value.status == 404


def test_expirando_provisorio_recente_espera_e_o_antigo_vence(root, hist, relogio):
    """Outro passe (ou o Apagar do painel) está criando o apagar agora: não pede outro. Provisório de mais de 10 min
    é sobra de queda no meio: o passe segue e pede o apagar."""
    previa_no_projeto(root)
    pasta = video_velho(root, 1)
    H.marcar(pasta, expirando={"job": None, "em": (AGORA - timedelta(minutes=2)).isoformat()})
    apagador = Apagador(root)
    assert hist.limpar(apagador) == {"removido": 0, "esperando": 1, "adiado": 0} and apagador.pedidos == []
    relogio[0] = AGORA + timedelta(minutes=9)
    assert hist.limpar(apagador)["esperando"] == 1 and len(apagador.pedidos) == 1
    assert H.ler(pasta)["expirando"]["job"] == jid(0x901)


def test_primeiro_passe_da_subida_sempre_aparece_no_log(root, hist, relogio, caplog):
    """Mesmo sem nada vencido, o 1º passe de cada subida deixa uma linha (dá para conferir no log do Coolify)."""
    caplog.set_level(logging.INFO, logger="studio_api.historico")
    assert hist.talvez_limpar(Apagador(root)) == {"removido": 0, "esperando": 0, "adiado": 0}
    assert sum("primeiro passe" in r.getMessage() for r in caplog.records) == 1
    relogio[0] = AGORA + timedelta(hours=2)
    hist.talvez_limpar(Apagador(root))
    assert sum("primeiro passe" in r.getMessage() for r in caplog.records) == 1
