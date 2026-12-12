"""Tela do cliente /painel/c/<cliente>: "Produzido recentemente" no topo, tamanhos com cache e o que já existia embaixo."""
import json
import os
import re
import sys

import pytest

from test_painel import CSP, OK, painel  # noqa: F401  (fixture do painel)

KB = 1024


def escreve(caminho, conteudo):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(conteudo if isinstance(conteudo, bytes) else conteudo.encode())


@pytest.fixture
def cliente_cheio(root, painel):
    """orna/p1 da fixture (entrega 2000, prévia 1000) + p2 com prévia mais nova + vsl-animada (HyperFrames, sem
    video.json) + p3 sem vídeo nenhum."""
    proj = root / "clientes" / "orna" / "projetos"
    escreve(proj / "p2" / "video.json", json.dumps({"fonte": "brutos/p2.MOV"}))
    escreve(proj / "p2" / ".tmp" / "previa-3.mp4", b"x" * (2 * KB))
    escreve(proj / "p2" / "public" / "cam.mp4", b"x" * (5 * KB))
    os.utime(proj / "p2" / ".tmp" / "previa-3.mp4", (5_000, 5_000))
    escreve(proj / "vsl-animada" / "package.json", "{}")
    escreve(proj / "vsl-animada" / "entregas" / "vsl-v2.mp4", b"x" * KB)
    os.utime(proj / "vsl-animada" / "entregas" / "vsl-v2.mp4", (3_000, 3_000))
    escreve(proj / "p3" / "video.json", "{}")
    return painel


def secao(html, titulo):
    m = re.search(rf'<section[^>]*aria-labelledby="{titulo}".*?</section>', html, re.S)
    assert m, titulo
    return m.group(0)


def test_produzido_recentemente_no_topo_e_ordenado_pelo_video_mais_novo(cliente_cheio):
    html = cliente_cheio.get("/painel/c/orna", auth=OK).text
    topo = secao(html, "produzido")
    assert '<h2 id="produzido">Projetos</h2>' in topo and "mais novo" in topo
    # projetos primeiro; o que muda pouco (receitas, marca, vozes) embaixo, recolhido
    assert html.index('id="produzido"') < html.index('<details class="secao" id="receitas"') \
        < html.index('<details class="secao" id="marca"') < html.index('<details class="secao" id="vozes"')
    sub = re.search(r'<nav class="subnav".*?</nav>', html, re.S).group(0)   # atalhos para as seções, com contagem
    assert re.findall(r'href="#([a-z]+)"', sub) == ["produzido", "receitas", "marca", "vozes"]
    assert 'Projetos <span class="n">4</span>' in sub
    nomes = re.findall(r'<h3 class="projeto-nome">([^<]+)</h3>', topo)
    assert nomes == ["p2", "vsl-animada", "p1", "p3"]   # prévia 5000, entrega 3000, entrega 2000, sem vídeo


def test_cartao_com_ultimo_video_sob_demanda_e_versoes_antigas_recolhidas(cliente_cheio):
    topo = secao(cliente_cheio.get("/painel/c/orna", auth=OK).text, "produzido")
    p1 = re.search(r'<article[^>]*data-projeto="p1".*?</article>', topo, re.S).group(0)
    video = re.findall(r"<video\b[^>]*>", p1)
    assert len(video) == 1 and 'preload="none"' in video[0] and "entregas/v1.mp4" in video[0]
    assert "aria-label=" in video[0]
    antigas = re.search(r"<details class=\"versoes\">.*?</details>", p1, re.S).group(0)
    assert "1 outra versão" in antigas and "previa-1.mp4" in antigas and "<video" not in antigas
    assert "há " in p1
    p3 = re.search(r'<article[^>]*data-projeto="p3".*?</article>', topo, re.S).group(0)
    assert "<video" not in p3 and "Sem vídeo ainda" in p3


def test_tamanhos_em_texto_total_e_bruto(cliente_cheio):
    topo = secao(cliente_cheio.get("/painel/c/orna", auth=OK).text, "produzido")
    p2 = re.search(r'<article[^>]*data-projeto="p2".*?</article>', topo, re.S).group(0)
    from studio_api.painel.cliente import texto_bytes
    tam_vj = len(json.dumps({"fonte": "brutos/p2.MOV"}))
    assert f"{texto_bytes(7 * KB + tam_vj)} no total" in p2
    assert "7 KB de material bruto" in p2
    assert "arquivo enviado em brutos/" in p2    # o bruto externo não é medido pela central


def test_emenda_de_varios_brutos_avisa_os_arquivos_da_lista_no_cartao_e_no_apagar(cliente_cheio, root):
    proj = root / "clientes" / "orna" / "projetos"
    escreve(proj / "p4" / "video.json", json.dumps({"fonte": "clientes/orna/projetos/p4/fonte-emendada.mov",
                                                   "fontes": ["orna-a.mov", "orna-b.mov", "orna-c.mov"]}))
    escreve(proj / "p4" / "fonte-emendada.mov", b"x" * KB)
    topo = secao(cliente_cheio.get("/painel/c/orna", auth=OK).text, "produzido")
    p4 = re.search(r'<article[^>]*data-projeto="p4".*?</article>', topo, re.S).group(0)
    assert "os 3 arquivos enviados em brutos/ (emendados neste vídeo)" in p4
    from studio_api.painel.apagar import explicacao
    from studio_api.painel.cliente import Medida, Projeto
    p = Projeto(nome="p4", medida=Medida(0, 0), bruto_externo=True, brutos_externos=3)
    for modo in ("bruto", "tudo"):
        assert "os 3 arquivos enviados em brutos/" in explicacao(p, modo), modo
    assert "o arquivo enviado em brutos/" in explicacao(Projeto(nome="p", medida=Medida(0, 0), bruto_externo=True), "tudo")


def test_espaco_total_do_cliente_no_topo(cliente_cheio):
    html = cliente_cheio.get("/painel/c/orna", auth=OK).text
    m = re.search(r'<div class="espaco"><dt>Espaço do cliente</dt><dd>([^<]+)<', html)
    assert m and re.match(r"^[0-9]+(,[0-9])? (B|KB|MB|GB)$", m.group(1))
    assert html.index('class="espaco"') < html.index('id="produzido"')
    resumo = re.search(r'<dl class="resumo">.*?</dl>', html, re.S).group(0)   # o resumo junta o que importa do cliente
    for rotulo in ("Projetos", "Último vídeo", "Voz padrão", "Receita padrão"):
        assert f"<dt>{rotulo}</dt>" in resumo, rotulo
    assert "Doce" in resumo   # voz padrão do fixture
    # atalhos para a Revisão e o Quadro já filtrados por este cliente
    assert 'href="/painel/revisao?cliente=orna"' in html and 'href="/painel/quadro?cliente=orna"' in html


def test_o_que_ja_existia_continua_embaixo_e_sem_voz_de_pessoa_real(cliente_cheio):
    html = cliente_cheio.get("/painel/c/orna", auth=OK).text
    assert "Doce" in html and "luxo" in html and "#4C4034" in html
    assert "David" not in html and "Pessoa" not in html
    assert '<details class="secao"' in html


def test_nao_serve_docs_nem_lista_pasta_fora_de_projetos(cliente_cheio, root):
    escreve(root / "clientes" / "orna" / "docs" / "base-clientes" / "lista.mp4", b"pessoal")
    html = cliente_cheio.get("/painel/c/orna", auth=OK).text
    assert "base-clientes" not in html and "docs/" not in html
    assert cliente_cheio.get("/painel/arquivo/orna/docs/base-clientes/lista.mp4", auth=OK).status_code == 404


def test_cabecalhos_e_responsivo(cliente_cheio):
    r = cliente_cheio.get("/painel/c/orna", auth=OK)
    assert r.headers["cache-control"] == "private, no-store" and r.headers["content-security-policy"] == CSP
    assert "minmax(min(100%," in r.text           # cartões cabem em 375 px


# --- tamanhos e cache -----------------------------------------------------------------------------------------

def test_medir_projeto_segue_a_regra_do_bruto(tmp_path):
    from studio_api.painel.cliente import LIMITE_TEXTO, medir_projeto
    p = tmp_path / "p"
    escreve(p / "video.json", "x" * 10)
    escreve(p / "roteiro.md", "x" * 5)
    escreve(p / "transcript.json", b"x" * LIMITE_TEXTO)          # texto grande = bruto
    escreve(p / "camera.out", b"x" * 7)
    escreve(p / "entregas" / "v1.mp4", b"x" * 100)
    escreve(p / "entregas" / "antigas" / "v0.mp4", b"x" * 50)
    escreve(p / "public" / "a" / "b" / "cam.mp4", b"x" * 1000)
    m = medir_projeto(p)
    assert m.total == 10 + 5 + LIMITE_TEXTO + 7 + 100 + 50 + 1000
    assert m.bruto == LIMITE_TEXTO + 7 + 1000


def test_medir_nao_segue_link(tmp_path):
    from studio_api.painel.cliente import medir_projeto
    fora = tmp_path / "fora"
    escreve(fora / "grande.mp4", b"x" * 10_000)
    p = tmp_path / "p"
    escreve(p / "video.json", "{}")
    try:
        if sys.platform == "win32":
            import subprocess
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(p / "link"), str(fora)], capture_output=True)
            if r.returncode != 0:
                pytest.skip("sem junction")
        else:
            (p / "link").symlink_to(fora, target_is_directory=True)
    except OSError:
        pytest.skip("sem symlink")
    assert medir_projeto(p).total < 10_000


def test_cache_reaproveita_ate_o_ttl_ou_ate_a_pasta_mudar(tmp_path, monkeypatch):
    from studio_api.painel import cliente as mod
    p = tmp_path / "p"
    escreve(p / "public" / "cam.mp4", b"x" * 10)
    for d in (p / "public", p):   # mtimes fixos: no Windows a pasta recém-criada muda o mtime um instante depois
        os.utime(d, ns=(5_000, 5_000))
    chamadas = []
    real = mod.medir_projeto
    monkeypatch.setattr(mod, "medir_projeto", lambda pasta: chamadas.append(pasta) or real(pasta))
    agora = [100.0]
    cache = mod.CacheTamanhos(ttl=60, relogio=lambda: agora[0])
    assert cache.projeto(p).total == 10
    assert cache.projeto(p).total == 10 and len(chamadas) == 1          # em cache
    agora[0] += 61
    assert cache.projeto(p).total == 10 and len(chamadas) == 2          # passou o TTL
    escreve(p / "public" / "outro.mp4", b"x" * 5)                       # mudou uma subpasta direta
    os.utime(p / "public", ns=(1, 1))
    assert cache.projeto(p).total == 15 and len(chamadas) == 3
    cache.esquecer(p)
    cache.projeto(p)
    assert len(chamadas) == 4


def test_texto_bytes():
    from studio_api.painel.cliente import texto_bytes
    assert texto_bytes(0) == "0 B"
    assert texto_bytes(1536) == "1,5 KB"
    assert texto_bytes(int(1.2 * 1024 ** 3)) == "1,2 GB"
    assert texto_bytes(430 * 1024 ** 2) == "430 MB"
