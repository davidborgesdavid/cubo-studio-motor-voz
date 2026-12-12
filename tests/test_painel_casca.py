"""casca.pagina(): menu em dois níveis, topo, seletor, cota, avisos, player, barra do celular e paleta."""
import re

import pytest

from studio_api.painel.casca import EM_BREVE, ESTATICOS, pagina
from studio_api.painel.cliente_ativo import ClienteAtivo

ORNA = ClienteAtivo("orna", "Orna", "var(--cli-1)")
TODOS = ClienteAtivo(None, "Todos os clientes", "var(--suave)")
CLIENTES = [("ita", "Itália no Box"), ("orna", "Orna")]
ORDEM = ["voz", "video", "historico", "revisao", "marca", "vozes", "efeitos", "receitas", "motores", "laboratorio",
         "uso", "clientes"]


def html(**kw):
    base = {"titulo": "Criar voz", "corpo": "<p>oi</p>", "ativo": "voz", "cliente": ORNA, "clientes": CLIENTES}
    return pagina(**{**base, **kw})


def trilho(h):
    return h[h.index('id="casca-trilho"'):h.index("</aside>")]


def test_topo_cliente_e_tela():
    h = html()
    assert "<h1>Criar voz</h1>" in h and h.count("<h1") == 1
    assert 'Orna</span><span aria-hidden="true">/</span><h1>' in h
    assert "<title>Criar voz · Cubo Studio</title>" in h


def test_tela_global_diz_estudio():
    h = html(titulo="Vozes", ativo="vozes", global_=True)
    assert 'Estúdio</span><span aria-hidden="true">/</span><h1>Vozes</h1>' in h


def test_menu_em_tres_grupos_na_ordem():
    t = trilho(html())
    for nivel in ("Do cliente", "Bibliotecas", "Operação"):
        assert f'<nav class="casca-nivel" aria-label="{nivel}">' in t
    assert re.findall(r'data-menu="([a-z]+)"', t) == ORDEM
    assert "todos os clientes</span>" in t   # Bibliotecas valem para todos


def test_item_atual():
    assert 'href="/painel/vozes" data-menu="vozes" aria-current="page"' in html(ativo="vozes", global_=True)
    corpo = html().split("<body>", 1)[1]   # o CSS do tema (menu antigo) também cita aria-current
    assert corpo.count('aria-current="page"') == 2   # no trilho e na barra do celular


def test_em_breve_sem_link():
    t = trilho(html())
    assert EM_BREVE == {"video", "efeitos", "receitas"}
    for item in EM_BREVE:
        assert f'<span class="casca-item casca-em-breve" aria-disabled="true" data-menu="{item}">' in t
    assert t.count("em breve</span>") == 3


def test_marca_e_receitas_aponta_para_o_cliente():
    assert 'href="/painel/c/orna" data-menu="marca"' in html()
    assert 'href="/painel/clientes" data-menu="marca"' in html(cliente=TODOS)


def test_aviso_ao_lado_do_item():
    t = trilho(html(avisos_menu={"historico": "4 expiram", "video": "ignorado"}))
    assert re.search(r'data-menu="historico">.*?Histórico<span class="casca-cont casca-alerta">4 expiram</span></a>', t)
    assert "ignorado" not in t   # item em breve não leva aviso


def test_cota_do_dia():
    h = html(cota=(38, 100))
    assert "Gerações hoje · <b>38 de 100</b>" in h and "casca-cota casca-alerta" not in h
    assert 'aria-valuenow="38"' in h and "width:38%" in h
    assert "casca-cota casca-alerta" in html(cota=(80, 100))
    assert "Gerações hoje" not in html(cota=(10, 100), cliente=TODOS)   # cota é de um cliente
    assert "Gerações hoje" not in html()


def test_seletor_com_csrf_grava_pelo_formulario():
    h = html(csrf="a" * 64)
    assert '<form method="post" action="/painel/cliente-ativo" id="casca-form-cliente">' in h
    assert f'<input type="hidden" name="csrf" value="{"a" * 64}">' in h
    assert 'name="cliente" value="todos"' in h and 'name="cliente" value="ita"' in h
    assert 'name="cliente" value="orna" aria-current="true"' in h
    assert "<b>Orna</b>" in h and "cliente ativo · trocar" in h


def test_seletor_sem_csrf_troca_por_link():
    h = html()
    assert "casca-form-cliente" not in h and 'href="?cliente=ita"' in h and 'href="?cliente=todos"' in h


def test_todos_os_clientes_no_seletor():
    h = html(cliente=TODOS)
    assert "<b>Todos os clientes</b>" in h and "visão do time · trocar" in h


def test_escapa_nomes():
    h = html(cliente=ClienteAtivo("x", "<b>mal</b>", "var(--cli-0)"), clientes=[("x", "<b>mal</b>")],
             titulo="<i>t</i>")
    assert "<b>mal</b>" not in h.replace("<b>&lt;b&gt;mal&lt;/b&gt;</b>", "") and "<i>t</i>" not in h


def test_ativo_e_script_validados():
    with pytest.raises(ValueError):
        html(ativo="nada")
    with pytest.raises(ValueError):
        html(scripts=("tema.py",))
    with pytest.raises(ValueError):
        html(scripts=("casca.css",))   # CSS não é script


def test_scripts_e_css_do_estatico():
    h = html(scripts=("filtros.js", "player.js"))
    srcs = re.findall(r'<script src="([^"]+)" defer></script>', h)
    assert [s.split("?")[0] for s in srcs] == ["/painel/estatico/casca.js", "/painel/estatico/player.js",
                                               "/painel/estatico/filtros.js"]
    assert all(re.search(r"\?v=[0-9a-f]{10}$", s) for s in srcs)
    assert re.search(r'<link rel="stylesheet" href="/painel/estatico/casca\.css\?v=[0-9a-f]{10}">', h)
    assert set(ESTATICOS) >= {"casca.css", "casca.js", "player.js", "filtros.js"}


def test_css_js_e_cabeca_da_tela():
    h = html(css=".x{}", js="<script>var tela=1</script>", cabeca='<meta http-equiv="refresh" content="15">')
    assert ".x{}" in h and h.rindex("<script>") == h.index("<script>var tela=1")   # o JS da tela é o último inline
    assert '<meta http-equiv="refresh" content="15">' in h


def test_player_barra_do_celular_e_paleta():
    h = html()
    assert '<div class="casca-player" id="casca-player" role="region" aria-label="Player" hidden>' in h
    assert '<audio id="casca-audio" preload="none" aria-label="Áudio do player"></audio>' in h
    cel = h[h.index('class="casca-barra-cel"'):]
    cel = cel[:cel.index("</nav>")]
    assert re.findall(r"</svg>([^<]+)</", cel) == ["Voz", "Histórico", "Efeitos", "Fila", "Mais"]
    assert '<span aria-disabled="true" title="em breve">' in cel   # Efeitos ainda não existe
    assert 'id="casca-paleta" hidden' in h and 'role="dialog"' in h and 'id="casca-pq"' in h


def test_conteudo_no_main_e_pular():
    h = html(corpo="<p>meu corpo</p>")
    assert '<main><span id="conteudo" tabindex="-1"></span><p>meu corpo</p></main>' in h
    assert 'href="#conteudo"' in h


def test_icones_uma_vez_e_nada_de_fora():
    h = html()
    assert h.count('id="ci-voz"') == 1 and h.count('id="ci-play"') == 1
    assert "http://" not in h and "https://" not in h


def test_cabecalho_vira_linha_de_contexto():
    from studio_api.painel.estilo import cabecalho
    assert cabecalho("Vozes", "Catálogo", extra="<a>x</a>") == (
        '<div class="cabecalho"><div><p class="sub">Catálogo</p></div><div class="atalhos"><a>x</a></div></div>')
    assert cabecalho("Só título", migalhas=(("Clientes", "/painel/clientes"),)) == ""
