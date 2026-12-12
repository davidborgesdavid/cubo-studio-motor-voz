"""Envios em partes (trabalho/envios/<id>/): nome, tipo pelo conteúdo, partes, juntar, conferir, limpar."""
import asyncio
import hashlib
from datetime import UTC, datetime, timedelta

import pytest

from studio_api import envios as E
from studio_api.erros import ApiErro

AGORA = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
MOV = b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 16  # 28 bytes = 3 partes de 10


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def test_slug():
    assert E.slug("Reel Abril — Versão 2.MOV") == "reel-abril-versao-2"
    assert E.slug("logo") == "logo"
    with pytest.raises(ApiErro) as e:
        E.slug("!!!.mov")
    assert e.value.codigo == "ENTRADA_INVALIDA"


@pytest.mark.parametrize("cabeca,ext", [
    (b"\x00\x00\x00\x14ftypqt  \x00\x00", "mov"),
    (b"\x00\x00\x00\x18ftypisom\x00\x00", "mp4"),
    (b"\x00\x00\x00\x18ftypM4A \x00\x00", "m4a"),
    (b"RIFF\x24\x00\x00\x00WAVEfmt ", "wav"),
    (b"RIFF\x24\x00\x00\x00WEBPVP8 ", "webp"),
    (b"ID3\x04\x00", "mp3"),
    (b"\xff\xfb\x90\x00", "mp3"),
    (b"\x89PNG\r\n\x1a\n\x00", "png"),
    (b"\xff\xd8\xff\xe0\x00", "jpg"),
    (b"wOF2\x00\x01", "woff2"),
    (b"OTTO\x00\x0a", "otf"),
    (b"\x00\x01\x00\x00\x00\x0a", "ttf"),
    (b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg">', "svg"),
    (b"<html><body>oi</body></html>", None),
    (b"MZ\x90\x00", None),
    (b"", None),
])
def test_tipo_pelo_conteudo(cabeca, ext):
    assert E.tipo_pelo_conteudo(cabeca) == ext


def test_svg_com_script_recusado(tmp_path):
    ok = tmp_path / "ok.svg"
    ok.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1"/></svg>')
    E.conferir_svg(ok)
    for ruim in (b"<svg><script>alert(1)</script></svg>", b'<svg onload="x()"></svg>',
                 b'<svg><a href="javascript:x"/></svg>'):
        f = tmp_path / "ruim.svg"
        f.write_bytes(ruim)
        with pytest.raises(ApiErro) as e:
            E.conferir_svg(f)
        assert e.value.codigo == "TIPO_INVALIDO"


class Relogio:
    def __init__(self, agora):
        self.agora = agora

    def __call__(self):
        return self.agora


@pytest.fixture
def loja(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "PARTE_BYTES", 10)
    monkeypatch.setattr(E, "disco", lambda pasta: (1000, 500))  # (total, usado)
    (tmp_path / "trabalho").mkdir()
    relogio = Relogio(AGORA)
    return E.Envios(tmp_path, relogio), relogio


def criar(loja, conteudo=MOV, **extra):
    args = {"quem": "hermes-david", "cliente": "acme", "nome": "Reel Abril.MOV", "tipo": "bruto",
            "tamanho": len(conteudo), "sha256": sha(conteudo), **extra}
    return loja.criar(**args)


def test_criar_grava_o_registro_e_a_vista_nao_tem_quem(loja):
    l, _ = loja
    env = criar(l)
    assert E.ID_ENVIO.fullmatch(env["id"])
    assert (env["partes"], env["parte_bytes"], env["slug"], env["estado"]) == (3, 10, "reel-abril", "aberto")
    assert env["expira_em"] == (AGORA + timedelta(hours=1)).isoformat()
    v = l.vista(env)
    assert "quem" not in v and v["recebidas"] == 0 and v["partes"] == 3


@pytest.mark.parametrize("extra,status,codigo", [
    ({"tipo": "video"}, 400, "ENTRADA_INVALIDA"),
    ({"tipo": "marca", "tamanho": 50 * 1024**2 + 1}, 413, "GRANDE_DEMAIS"),
    ({"tamanho": 4 * 1024**3 + 1}, 413, "GRANDE_DEMAIS"),
    ({"sha256": "xyz"}, 400, "ENTRADA_INVALIDA"),
    ({"tamanho": 0}, 400, "ENTRADA_INVALIDA"),
    ({"nome": "!!!.mov"}, 400, "ENTRADA_INVALIDA"),
])
def test_criar_recusas(loja, extra, status, codigo):
    l, _ = loja
    with pytest.raises(ApiErro) as e:
        criar(l, **extra)
    assert (e.value.status, e.value.codigo) == (status, codigo)


def test_disco_cheio_recusa(loja, monkeypatch):
    l, _ = loja
    monkeypatch.setattr(E, "disco", lambda pasta: (1000, 860))
    with pytest.raises(ApiErro) as e:
        criar(l)
    assert (e.value.status, e.value.codigo) == (507, "DISCO_CHEIO")


def test_dois_abertos_por_token(loja):
    l, relogio = loja
    criar(l)
    criar(l)
    with pytest.raises(ApiErro) as e:
        criar(l)
    assert (e.value.status, e.value.codigo) == (429, "ENVIOS_ABERTOS")
    criar(l, quem="outro-token")  # outro token tem a cota dele
    relogio.agora += timedelta(minutes=61)  # os abertos expiraram: não contam mais
    criar(l)


def test_ler_de_outro_token_e_nao_encontrado(loja):
    l, _ = loja
    env = criar(l)
    assert l.ler(env["id"], "hermes-david")["id"] == env["id"]
    for quem, envio_id in (("outro", env["id"]), ("hermes-david", "x" * 32), ("hermes-david", "../../etc")):
        with pytest.raises(ApiErro) as e:
            l.ler(envio_id, quem)
        assert e.value.codigo == "NAO_ENCONTRADO"


def pedacos(*blocos):
    async def gerar():
        for b in blocos:
            yield b
    return gerar()


def parte(l, env, n, dados):
    return asyncio.run(l.gravar_parte(env["id"], n, pedacos(dados)))


def enviar_tudo(l, conteudo=MOV, **extra):
    env = criar(l, conteudo, **extra)
    for n in reversed(range(env["partes"])):  # fora de ordem
        parte(l, env, n, conteudo[n * 10:(n + 1) * 10])
    return env


def test_partes_fora_de_ordem_e_repetidas(loja):
    l, relogio = loja
    env = criar(l)
    assert parte(l, env, 2, MOV[20:])["recebidas"] == 1
    relogio.agora += timedelta(minutes=50)
    parte(l, env, 0, MOV[:10])
    parte(l, env, 0, MOV[:10])  # reenvio: substitui, não duplica
    r = parte(l, env, 1, MOV[10:20])
    assert (r["recebidas"], r["partes"], r["bytes"]) == (3, 3, 10)
    relogio.agora += timedelta(minutes=50)  # 100 min do início, 50 da última parte: ainda vale
    parte(l, env, 1, MOV[10:20])


@pytest.mark.parametrize("n,dados,status,codigo", [
    (0, b"x" * 11, 413, "PARTE_GRANDE"),
    (0, b"x" * 9, 400, "PARTE_INCOMPLETA"),
    (2, b"x" * 7, 400, "PARTE_INCOMPLETA"),  # a última parte tem 8 bytes
    (3, b"x", 400, "PARTE_INVALIDA"),
    (-1, b"x", 400, "PARTE_INVALIDA"),
])
def test_parte_com_tamanho_ou_numero_errado(loja, n, dados, status, codigo):
    l, _ = loja
    env = criar(l)
    with pytest.raises(ApiErro) as e:
        parte(l, env, n, dados)
    assert (e.value.status, e.value.codigo) == (status, codigo)
    assert [p.name for p in (l.pasta(env["id"]) / "partes").iterdir()] == [], "nada pela metade"


def test_parte_depois_de_expirar(loja):
    l, relogio = loja
    env = criar(l)
    relogio.agora += timedelta(minutes=61)
    with pytest.raises(ApiErro) as e:
        parte(l, env, 0, MOV[:10])
    assert (e.value.status, e.value.codigo) == (410, "EXPIRADO")


def test_concluir_com_parte_faltando(loja):
    l, _ = loja
    env = criar(l)
    parte(l, env, 0, MOV[:10])
    with pytest.raises(ApiErro) as e:
        l.iniciar_conclusao(env["id"])
    assert e.value.codigo == "PARTES_FALTANDO" and e.value.detalhes["faltando"] == [1, 2]


def test_concluir_juntar_e_conferir(loja):
    l, _ = loja
    env = enviar_tudo(l)
    envio, comecou = l.iniciar_conclusao(env["id"])
    assert comecou and envio["estado"] == "juntando"
    assert l.iniciar_conclusao(env["id"]) == (l.bruto(env["id"]), False)  # repetir não junta de novo
    juntado = l.juntar(env["id"])
    assert (juntado["ext"], juntado["sha256"], juntado["tamanho"]) == ("mov", sha(MOV), len(MOV))
    assert (l.pasta(env["id"]) / "arquivo").read_bytes() == MOV
    assert not (l.pasta(env["id"]) / "partes").exists()


@pytest.mark.parametrize("conteudo,extra,codigo", [
    (MOV, {"sha256": "0" * 64}, "SHA256_DIFERENTE"),
    (b"texto qualquer, nada de video..", {}, "TIPO_INVALIDO"),
    (MOV, {"tipo": "marca"}, "TIPO_INVALIDO"),
    (b"<svg><script>x</script></svg>....", {"tipo": "marca"}, "TIPO_INVALIDO"),
])
def test_juntar_recusa(loja, conteudo, extra, codigo):
    l, _ = loja
    env = enviar_tudo(l, conteudo, **extra)
    l.iniciar_conclusao(env["id"])
    with pytest.raises(ApiErro) as e:
        l.juntar(env["id"])
    assert e.value.codigo == codigo


def recebendo(l):
    env = enviar_tudo(l)
    l.iniciar_conclusao(env["id"])
    l.juntar(env["id"])
    return l.marcar(env["id"], estado="recebendo", job_id="j_20261207_150000_abcd")


def test_atualizar_pelo_job(loja):
    l, _ = loja
    env = recebendo(l)
    rodando = l.atualizar(env, lambda jid: {"status": "rodando"}, lambda jid: {})
    assert rodando["estado"] == "recebendo"
    res = {"nome_final": "acme-reel-abril.mov", "destino": "brutos/acme-reel-abril.mov", "reaproveitado": False}
    v = l.atualizar(env, lambda jid: {"status": "concluido"}, lambda jid: res)
    assert (v["estado"], v["nome_final"], v["destino"], v["reaproveitado"]) == ("concluido", "acme-reel-abril.mov",
                                                                               "brutos/acme-reel-abril.mov", False)
    assert not (l.pasta(env["id"]) / "arquivo").exists(), "o arquivo sai da central depois de recebido"
    env2 = recebendo(l)
    v = l.atualizar(env2, lambda jid: {"status": "erro", "erro": {"codigo": "NOME_EM_USO", "mensagem": "x"}}, lambda jid: {})
    assert v["estado"] == "erro" and v["erro"]["codigo"] == "NOME_EM_USO"


def test_limpar(loja):
    l, relogio = loja
    aberto = criar(l)
    em_curso = recebendo(l)
    relogio.agora += timedelta(hours=2, minutes=1)
    # o aberto expirou em 1 h: vira erro EXPIRADO (sem as partes) e sai 2 h depois de expirar
    assert l.limpar() == [] and l.bruto(aberto["id"])["erro"]["codigo"] == "EXPIRADO"
    relogio.agora += timedelta(minutes=60)
    assert l.limpar() == [aberto["id"]]
    assert l.pasta(em_curso["id"]).exists()
    relogio.agora += timedelta(hours=21)
    assert l.limpar() == [em_curso["id"]]


def test_limpar_conta_o_aberto_desde_a_ultima_parte(loja):
    l, relogio = loja
    env = criar(l)
    relogio.agora += timedelta(minutes=59)
    parte(l, env, 0, MOV[:10])  # renova: envio lento, mas vivo
    relogio.agora += timedelta(minutes=59)  # 1 h 58 da criação, 59 min da última parte: ainda aberto
    assert l.limpar() == [] and l.bruto(env["id"])["estado"] == "aberto"
    relogio.agora += timedelta(minutes=2)  # 1 h 01 sem parte nova: expirou (partes apagadas)
    assert l.limpar() == [] and l.bruto(env["id"])["estado"] == "erro"
    relogio.agora += timedelta(hours=2)  # 2 h depois de expirar: o registro sai
    assert l.limpar() == [env["id"]]


def test_disco_conta_a_reserva_dos_envios_ativos(loja):
    l, _ = loja  # disco: 1000 bytes, 500 usados; limite 85% = 850
    criar(l, MOV, quem="a")  # reserva 2 × 28 = 56 → 556
    grande = b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 128  # 140 bytes → reserva 280
    criar(l, grande, quem="b")  # 836: ainda cabe
    with pytest.raises(ApiErro) as e:
        criar(l, grande, quem="c")  # 1116: não cabe
    assert (e.value.status, e.value.codigo) == (507, "DISCO_CHEIO")


def test_disco_conferido_de_novo_na_parte_e_antes_de_juntar(loja, monkeypatch):
    l, _ = loja
    env = criar(l)
    parte(l, env, 0, MOV[:10])
    monkeypatch.setattr(E, "disco", lambda pasta: (1000, 900))  # a produção encheu o disco no meio do envio
    with pytest.raises(ApiErro) as e:
        parte(l, env, 1, MOV[10:20])
    assert e.value.codigo == "DISCO_CHEIO"
    monkeypatch.setattr(E, "disco", lambda pasta: (1000, 500))
    parte(l, env, 1, MOV[10:20])
    parte(l, env, 2, MOV[20:])
    l.iniciar_conclusao(env["id"])
    monkeypatch.setattr(E, "disco", lambda pasta: (1000, 900))
    with pytest.raises(ApiErro) as e:
        l.juntar(env["id"])
    assert e.value.codigo == "DISCO_CHEIO"


def test_envio_expirado_perde_as_partes_e_libera_a_reserva(loja):
    l, relogio = loja
    env = criar(l)
    parte(l, env, 0, MOV[:10])
    relogio.agora += timedelta(minutes=61)
    l.limpar()
    assert not (l.pasta(env["id"]) / "partes").exists()
    v = l.vista(l.bruto(env["id"]))
    assert v["estado"] == "erro" and v["erro"]["codigo"] == "EXPIRADO"
    assert l.reservado() == 0


def test_link_que_abre_pagina_html_vira_tipo_invalido_com_dica(loja):
    l, _ = loja
    pagina = b"\n<!DOCTYPE html><html><body>Google Drive</body></html>"
    env = enviar_tudo(l, pagina)
    l.iniciar_conclusao(env["id"])
    with pytest.raises(ApiErro) as e:
        l.juntar(env["id"])
    assert e.value.codigo == "TIPO_INVALIDO"
    assert "o link abriu uma página, não o arquivo; use o link direto ou envie pelo enviar_arquivo" in e.value.mensagem


def test_parte_que_chega_depois_do_concluir_nao_troca_o_arquivo(loja):
    l, _ = loja
    env = enviar_tudo(l, MOV)
    original = (l.pasta(env["id"]) / "partes" / "1").read_bytes()

    async def gotas():
        yield b"y" * 5
        l.iniciar_conclusao(env["id"])  # o concluir entra no meio da reenviada
        yield b"y" * 5
    with pytest.raises(ApiErro) as e:
        asyncio.run(l.gravar_parte(env["id"], 1, gotas()))
    assert (e.value.status, e.value.codigo) == (409, "ENVIO_FECHADO")
    assert (l.pasta(env["id"]) / "partes" / "1").read_bytes() == original
    assert l.bruto(env["id"])["estado"] == "juntando"


def test_parte_com_a_pasta_partes_sumida_e_409(loja):
    import shutil
    l, _ = loja
    env = criar(l)
    shutil.rmtree(l.pasta(env["id"]) / "partes")
    with pytest.raises(ApiErro) as e:
        parte(l, env, 0, MOV[:10])
    assert e.value.status == 409


def test_so_uma_consulta_toma_o_envio_para_receber(loja):
    l, _ = loja
    env = enviar_tudo(l, MOV)
    l.iniciar_conclusao(env["id"])
    l.marcar(env["id"], estado="juntado")  # o motor estava ocupado: a próxima consulta tenta de novo
    assert l.tomar_para_receber(env["id"])["estado"] == "recebendo"
    assert l.tomar_para_receber(env["id"]) is None  # a segunda consulta, no meio, não cria outro job


def test_limpar_avanca_os_recebendo(loja):
    l, _ = loja
    env = recebendo(l)
    (l.pasta(env["id"]) / "arquivo").write_bytes(MOV)
    status = {"status": "concluido"}
    l.limpar(ler_status=lambda jid: status, ler_resultado=lambda jid: {"nome_final": "acme-reel.mov"})
    assert l.bruto(env["id"])["estado"] == "concluido" and not (l.pasta(env["id"]) / "arquivo").exists()


def test_limpar_segue_se_um_recebendo_falhar(loja):
    l, _ = loja
    a = recebendo(l)
    b = l.marcar(recebendo(l)["id"], job_id="j_20261207_150000_bbbb")

    def ler(jid):
        if jid == l.bruto(a["id"])["job_id"]:
            raise ApiErro(404, "NAO_ENCONTRADO", "sumiu")
        return {"status": "concluido"}
    l.limpar(ler_status=ler, ler_resultado=lambda jid: {})
    assert l.bruto(a["id"])["estado"] == "recebendo" and l.bruto(b["id"])["estado"] == "concluido"


def test_concluido_e_erro_saem_2h_depois_do_fim_nao_da_criacao(loja):
    l, relogio = loja
    env = recebendo(l)
    falho = l.marcar(recebendo(l)["id"], job_id="j_20261207_150000_bbbb")
    relogio.agora += timedelta(hours=3)  # o receber demorou (fila cheia)
    l.atualizar(l.bruto(env["id"]), lambda jid: {"status": "concluido"}, lambda jid: {"nome_final": "acme-reel.mov"})
    l.marcar(falho["id"], estado="erro", erro={"codigo": "X", "mensagem": "y"})
    assert l.limpar() == []  # 3 h desde a criação, mas acabou agora
    relogio.agora += timedelta(hours=2, minutes=1)
    assert sorted(l.limpar()) == sorted([env["id"], falho["id"]])


@pytest.mark.parametrize("ruim", [
    b'<svg><a href="&#106;avascript:x()"/></svg>',  # referência numérica (javascript: escondido)
    b'<!DOCTYPE svg [<!ENTITY e "x">]><svg>&e;</svg>',  # entidade declarada
    b'<svg><text>&nbsp;</text></svg>',  # entidade que não é das 5 do XML
    b'<svg><image href="https://rastreio.exemplo/p.png"/></svg>',  # href externo
    b'<svg><use xlink:href="outro.svg#a"/></svg>',
    b'<svg><use href=x.svg/></svg>',  # sem aspas
    b'<svg><image href="data:image/svg+xml;base64,PHN2Zz4="/></svg>',
    b'<svg><style>@import url(data:text/css,x)</style></svg>',
    b'<svg><a href="#a"><set attributeName="href" to="https://x"/></a></svg>',
    b'<svg><animate attributeName="xlink:href" values="https://x"/></svg>',
    '<?xml version="1.0" encoding="UTF-16"?><svg/>'.encode("utf-16"),  # não é UTF-8
    b'<?xml version="1.0" encoding="ISO-8859-1"?><svg><text>\xe9</text></svg>',
])
def test_svg_perigoso_recusado(tmp_path, ruim):
    f = tmp_path / "ruim.svg"
    f.write_bytes(ruim)
    with pytest.raises(ApiErro) as e:
        E.conferir_svg(f)
    assert e.value.codigo == "TIPO_INVALIDO"


def test_svg_com_referencia_interna_e_entidades_do_xml_passa(tmp_path):
    f = tmp_path / "ok.svg"
    f.write_bytes('﻿<?xml version="1.0" encoding="utf-8"?><svg xmlns:xlink="http://www.w3.org/1999/xlink">'
                  '<defs><g id="a"/></defs><use xlink:href="#a"/><use href = \'#a\'/><text>A &amp; B — ç</text>'
                  '<animate attributeName="opacity" values="0;1"/></svg>'.encode("utf-8"))
    E.conferir_svg(f)


def test_parte_escreve_no_disco_fora_do_laco_de_eventos(loja, monkeypatch):
    l, _ = loja
    env = criar(l)
    chamadas = []

    async def no_pool(fn, *args, **kw):
        chamadas.append(getattr(fn, "__name__", repr(fn)))
        return fn(*args, **kw)
    monkeypatch.setattr(E, "run_in_threadpool", no_pool)
    parte(l, env, 0, MOV[:10])
    assert "write" in chamadas and len(chamadas) >= 3  # abrir, escrever e trocar a parte de lugar


@pytest.mark.parametrize("conteudo", [MOV, b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 4_000_000],
                         ids=["28-bytes", "3,9-MB"])
def test_disco_dos_envios_cheio_recusa_qualquer_tamanho(loja, monkeypatch, conteudo):
    """A trava confere só o disco onde os envios gravam (/data no host), seja qual for o tamanho."""
    l, _ = loja
    vistos = []
    monkeypatch.setattr(E, "disco", lambda pasta: vistos.append(pasta) or (10**12, 86 * 10**10))  # 86%
    with pytest.raises(ApiErro) as e:
        criar(l, conteudo)
    assert (e.value.status, e.value.codigo) == (507, "DISCO_CHEIO") and "85%" in e.value.mensagem
    assert vistos == [l.base], "só o disco dos envios (o / do sistema, com as imagens Docker, não conta)"


def test_disco_mede_como_o_df_sem_os_blocos_reservados_do_root(monkeypatch):
    """ext4 guarda ~5% para o root: o df mostra usado / (usado + livre), não usado / total."""
    from collections import namedtuple
    Uso = namedtuple("Uso", "total used free")
    monkeypatch.setattr(E.shutil, "disk_usage", lambda pasta: Uso(1000, 820, 130))  # 50 reservados
    assert E.disco(".") == (950, 820)  # 86% no df (acima do limite); 82% contando os reservados


def test_lote_confere_abertos_e_cria_todos_sob_a_mesma_trava(loja):
    """Fontes do Google: até 6 envios trazer de uma vez, sem esbarrar no limite de 2 abertos, mas só com nenhum
    aberto do mesmo quem (conferido e criado sem outro pedido no meio)."""
    l, _ = loja
    itens = [(f"lexend-latin-{p}-normal.woff2", f"https://fonts.gstatic.com/{p}.woff2") for p in range(6)]
    lote = l.criar_lote("hermes-david", "acme", "marca", itens)
    assert [e["nome"] for e in lote] == [n for n, _ in itens] and {e["estado"] for e in lote} == {"baixando"}
    assert [e["url"] for e in lote] == [u for _, u in itens] and l.abertos("hermes-david") == 6
    with pytest.raises(ApiErro) as e:
        l.criar_lote("hermes-david", "acme", "marca", itens[:1])
    assert (e.value.status, e.value.codigo) == (409, "ENVIOS_ABERTOS")
    assert l.abertos("hermes-david") == 6  # nada criado no lote recusado
    l.criar_lote("outro-token", "acme", "marca", itens[:1])
    with pytest.raises(ApiErro) as e:  # o limite dos envios comuns continua
        criar(l)
    assert e.value.codigo == "ENVIOS_ABERTOS"


def test_lote_confere_disco_e_nomes_antes_de_criar(loja, monkeypatch):
    l, _ = loja
    with pytest.raises(ApiErro):
        l.criar_lote("hermes-david", "acme", "marca", [("a.woff2", "https://x/a.woff2"), ("!!!", "https://x/b")])
    assert l.abertos("hermes-david") == 0
    monkeypatch.setattr(E, "disco", lambda pasta: (1000, 860))
    with pytest.raises(ApiErro) as e:
        l.criar_lote("hermes-david", "acme", "marca", [("a.woff2", "https://x/a.woff2")])
    assert e.value.codigo == "DISCO_CHEIO" and l.abertos("hermes-david") == 0
