"""Fila e motores (/painel/motores): rodando, fila e terminados nas últimas 24 h, só leitura."""
import json
import re

from test_painel import OK, painel  # noqa: F401

# o relógio dos testes é QUINTA_10H (12/11/2026 10:00 em São Paulo = 13:00 UTC)


def job(root, jid, capacidade, status, cliente="orna", projeto="p1", escopo="mcp", etapa="", progresso=0.0,
        criado="2026-11-12T11:00:00+00:00", atualizado="2026-11-12T12:00:00+00:00", motor="motor-videos"):
    p = root / "trabalho" / jid
    p.mkdir(parents=True)
    (p / "job.json").write_text(json.dumps({"id": jid, "capacidade": capacidade, "escopo_origem": escopo,
                                            "parametros": {"cliente": cliente, "projeto": projeto}}))
    (p / "status.json").write_text(json.dumps({"id": jid, "capacidade": capacidade, "motor": motor, "status": status,
                                               "etapa": etapa, "progresso": progresso, "erro": None,
                                               "escopo_origem": escopo, "criado_em": criado,
                                               "atualizado_em": atualizado}))


def secao(html, nome):
    m = re.search(rf'<section class="motores-secao" aria-labelledby="m-{nome}">.*?</section>', html, re.S)
    assert m, nome
    return m.group(0)


def test_tela_global_que_se_atualiza(painel):  # noqa: F811
    r = painel.get("/painel/motores", auth=OK)
    assert r.status_code == 200 and "<h1>Fila e motores</h1>" in r.text
    assert 'Estúdio</span><span aria-hidden="true">/</span>' in r.text
    assert 'data-menu="motores" aria-current="page"' in r.text
    assert 'http-equiv="refresh"' not in r.text                    # recarregar a página parava o player
    assert re.search(r'<div class="motores" data-atualiza-s="15">', r.text)
    assert re.search(r'<script src="/painel/estatico/motores\.js\?v=[0-9a-f]+" defer></script>', r.text)
    assert painel.get("/painel/motores").status_code == 401


def test_vazia(painel):  # noqa: F811
    html = painel.get("/painel/motores", auth=OK).text
    assert "Nada rodando agora." in secao(html, "rodando")
    assert "A fila está vazia." in secao(html, "fila")
    assert "Nada terminou nas últimas 24 h." in secao(html, "terminados")


def test_rodando(painel, root):  # noqa: F811
    job(root, "j_20261112_120000_0001", "videos-previa", "rodando", projeto="live-5", etapa="transcrição",
        progresso=0.62)
    s = secao(painel.get("/painel/motores", auth=OK).text, "rodando")
    assert "<h3>Vídeos</h3>" in s and "videos-previa · <b>live-5</b> · Orna" in s
    assert 'aria-valuenow="62"' in s and "transcrição · 62% · MCP (Claude)" in s and ">rodando<" in s


def test_fila_na_ordem_com_quem_pediu(painel, root):  # noqa: F811
    job(root, "j_20261112_120500_0002", "videos-entregar", "na_fila", projeto="reel-3", escopo="painel",
        etapa="aguardando o motor terminar o job atual")
    job(root, "j_20261112_121000_0003", "falar", "na_fila", cliente="sumido", projeto="", motor="motor-voz")
    s = secao(painel.get("/painel/motores", auth=OK).text, "fila")
    linhas = re.findall(r"<tr><td class=\"num\">(\d+)</td><td>(.*?)</td><td>(.*?)</td><td>(.*?)</td><td>(.*?)</td>", s)
    assert linhas == [("1", "videos-entregar · <b>reel-3</b>", "Orna", "Vídeos", "Painel"),
                      ("2", "falar", "sumido", "Voz", "MCP (Claude)")]
    assert "aguardando o motor terminar o job atual" in s and "há 2 h" in s
    assert '<span class="n">2</span>' in s


def test_terminados_so_das_ultimas_24_h(painel, root):  # noqa: F811
    job(root, "j_20261112_110000_0004", "videos-previa", "concluido", projeto="novo",
        atualizado="2026-11-12T12:30:00+00:00")
    job(root, "j_20261112_110500_0005", "videos-previa", "erro", projeto="quebrou", escopo="total",
        atualizado="2026-11-12T12:40:00+00:00")
    job(root, "j_20261110_110000_0006", "videos-previa", "concluido", projeto="velho",
        atualizado="2026-11-10T11:00:00+00:00")
    s = secao(painel.get("/painel/motores", auth=OK).text, "terminados")
    assert s.index("quebrou") < s.index("novo") and "velho" not in s
    assert '<span class="selo selo-erro">erro</span>' in s and '<span class="selo selo-concluido">concluído</span>' in s
    assert "Central" in s


def test_escapa_o_que_vem_dos_jobs(painel, root):  # noqa: F811
    job(root, "j_20261112_120000_0007", "videos-previa", "na_fila", projeto="<script>x</script>")
    html = painel.get("/painel/motores", auth=OK).text
    assert "<script>x</script>" not in html and "&lt;script&gt;x&lt;/script&gt;" in html


def test_tabelas_rolam_dentro_do_conteiner(painel, root):  # noqa: F811
    job(root, "j_20261112_120500_0008", "videos-previa", "na_fila")
    assert '<div class="tabela-rolar"><table>' in secao(painel.get("/painel/motores", auth=OK).text, "fila")
