"""Laboratório de vozes: a página (seções, acessibilidade, celular, CSP, sem bibliotecas de fora)."""
import re

from test_painel import OK, painel  # noqa: F401


def _html(painel):  # noqa: F811
    r = painel.get("/painel/vozes/lab", auth=OK)
    assert r.status_code == 200
    return r


def test_pagina_atras_da_senha_e_no_menu(painel):  # noqa: F811
    assert painel.get("/painel/vozes/lab").status_code == 401
    html = _html(painel).text
    assert 'href="/painel/vozes/lab" data-menu="laboratorio" aria-current="page"' in html
    assert 'Estúdio</span><span aria-hidden="true">/</span><h1>Laboratório de vozes</h1>' in html


def test_seis_secoes_e_tres_abas(painel):  # noqa: F811
    html = _html(painel).text
    corpo = html[html.index("<main>"):html.index("</main>")]   # o JS também cita '[role="tab"]'
    for titulo in ("1. Ponto de partida", "2. Controles de fala", "3. Gerar", "4. Salvar a favorita",
                   "5. Histórico da voz", "6. Testar roteiro"):
        assert titulo in corpo, titulo
    assert corpo.count('role="tab"') == 3 and 'role="tablist"' in corpo and corpo.count('role="tabpanel"') == 3
    assert "Desenhar do zero" in html and "Partir de uma voz" in html and "Clonar de um áudio" in html


def test_controles_e_limites(painel):  # noqa: F811
    html = _html(painel).text
    assert 'id="lab-velocidade"' in html and 'min="0.5"' in html and 'max="2"' in html
    assert 'id="lab-sortear"' in html and 'id="lab-normalizar"' in html and 'id="lab-voicebox"' in html
    assert 'maxlength="50000"' in html and 'accept=".txt,.md' in html and 'maxlength="300"' in html
    assert "temperatura" not in html.casefold()
    assert re.search(r'<select id="lab-variacoes">(?:<option[^>]*>[1-4]</option>){4}</select>', html)
    assert "localStorage" in html and "lab.texto" in html
    assert 'id="lab-texto-aviso"' in html and "length <= 200" in html and "15 s" in html
    assert "r.aviso" in html                                   # o aviso do corte (voz.json) aparece ao salvar
    assert "motor ocupado, tentando de novo" in html and "tentar_em_s" in html and "120000" in html
    assert "donoDa(nome)" in html and "dono()" not in html.split("function abrirHistorico")[1].split("function quando")[0]


def test_consentimento_e_apagar_com_nome(painel):  # noqa: F811
    html = _html(painel).text
    assert 'id="lab-consentimento"' in html and "autorização expressa" in html
    assert '<dialog id="lab-apagar"' in html and 'id="lab-apagar-nome"' in html and "Não há lixeira" in html
    assert "confirm(" not in html


def test_acessivel_e_no_celular(painel):  # noqa: F811
    html = _html(painel).text
    assert 'role="status"' in html and 'aria-live="polite"' in html
    for campo in re.findall(r'<(?:input|select|textarea)[^>]*\bid="(lab-[a-z-]+)"', html):
        assert f'for="{campo}"' in html or campo in ("lab-sortear",), f"campo sem rótulo: {campo}"
    assert "@media (max-width:600px)" in html and "min-height:44px" in html
    assert "ArrowRight" in html and "aria-selected" in html


def test_sem_bibliotecas_de_fora_e_com_csp(painel):  # noqa: F811
    r = _html(painel)
    srcs = re.findall(r'<script[^>]+src="([^"]+)"', r.text)   # só os scripts da casca, do próprio painel
    assert srcs and all(s.startswith("/painel/estatico/") for s in srcs)
    assert not re.search(r'(?:src|href)="https?://', r.text)
    assert "fetch('http" not in r.text and "url(http" not in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert "<noscript>" in r.text and "uso interno" in r.text


def test_ativa_nula_aparece_como_traco(painel):  # noqa: F811
    """O motor (desenhista antigo ou voz sem versão válida) pode mandar "ativa": null no listar-vozes e no
    gerenciar.json: a tela mostra "—" (nunca "null"/"undefined") e não quebra."""
    html = _html(painel).text
    assert "function ativaDe(a) { return a || '—'; }" in html
    assert "ativaDe(v.ativa)" in html and "ativaDe(h.ativa)" in html
    assert not re.search(r"\+ h\.ativa\b", html) and "(v.ativa || 'v1')" not in html


def test_variacoes_que_nasceram_antes_do_erro_sao_acompanhadas(painel):  # noqa: F811
    """409 no meio das variações: o erro leva os ids que já nasceram e a tela acompanha cada um (não ficam órfãos)."""
    html = _html(painel).text
    assert "erro.jobs = j.jobs || []" in html
    assert "mostrarFalas(err.jobs" in html and "function mostrarFalas(ids" in html


def test_historico_escapa_a_versao_no_endereco(painel):  # noqa: F811
    html = _html(painel).text
    assert "'/versao/' + encodeURIComponent(v.versao) + '.wav'" in html
