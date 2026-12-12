"""Apagar pela tela do cliente: os botões de cada cartão, o <dialog> de confirmação, a página de confirmação sem JS
e o acompanhamento do job videos-apagar (motor de vídeos: `pp apagar <cliente> <projeto> --modo=bruto|tudo`).

A central monta clientes/ só para leitura: quem apaga é o motor. Aqui só se confere (nome, projeto que existe, nome
digitado no "apagar projeto", nenhum outro job de vídeo do projeto na fila ou rodando) e se cria o job.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .base import _e, _json
from .cliente import Projeto, texto_bytes

CAPACIDADE = "videos-apagar"
MODOS = ("bruto", "tudo")
RESERVADOS = frozenset({"materiais", "marca", "receitas", "template"})  # o motor também recusa
FINAIS = frozenset({"concluido", "erro"})
APAGANDO = "apagando…"


def explicacao(p: Projeto, modo: str) -> str:
    if modo == "tudo":
        return (f"Sai a pasta inteira de {p.nome} ({texto_bytes(p.medida.total)}), com as entregas e prévias, "
                f"e {p.enviados} (se nenhum outro projeto usa).")
    texto = (f"Sai o material de trabalho de {p.nome} ({texto_bytes(p.medida.bruto)}): public/, gerado/, qc/, "
             f".tmp/ (prévias e renders), assets/… e {p.enviados} (se nenhum outro projeto usa). "
             "Ficam entregas/ e os textos pequenos (video.json, roteiro…).")
    if not any(v.tipo == "entrega" for v in p.videos):
        texto += " Atenção: este projeto não tem nenhuma entrega; sobra só a receita do vídeo."
    return texto


def _form(cliente: str, p: Projeto, modo: str, csrf: str) -> str:
    rotulo = "apagar projeto" if modo == "tudo" else "apagar material bruto"
    return (f'<form class="apagar" method="post" action="/painel/c/{cliente}/apagar" '
            f'data-explica="{_e(explicacao(p, modo))}">'
            f'<input type="hidden" name="csrf" value="{_e(csrf)}">'
            f'<input type="hidden" name="projeto" value="{_e(p.nome)}">'
            f'<input type="hidden" name="modo" value="{modo}">'
            f'<button type="submit" class="{"perigo" if modo == "tudo" else "perigo-leve"}">{rotulo}</button></form>')


def area_apagar(cliente: str, p: Projeto, csrf: str, job_aberto: str | None) -> str:
    """Fim do cartão: o estado (role=status, que o JS atualiza) e os dois botões — escondidos enquanto apaga."""
    if job_aberto:
        return (f'<p class="estado-apagar" role="status" aria-live="polite" data-job="{_e(job_aberto)}">'
                f'{APAGANDO}</p>')
    return ('<p class="estado-apagar" role="status" aria-live="polite"></p>'
            f'<div class="botoes-apagar">{_form(cliente, p, "bruto", csrf)}{_form(cliente, p, "tudo", csrf)}</div>')


def pagina_confirmacao(cliente: str, p: Projeto, modo: str, csrf: str) -> str:
    """Sem JS: a confirmação vira uma página; no "apagar projeto", com o campo para digitar o nome."""
    titulo = f"Apagar o projeto {p.nome}?" if modo == "tudo" else f"Apagar o material bruto de {p.nome}?"
    campo = ""
    if modo == "tudo":
        campo = (f'<p><label for="confirmacao">Para confirmar, digite o nome do projeto: <b>{_e(p.nome)}</b></label>'
                 '<input id="confirmacao" name="confirmacao" required autocomplete="off" autocapitalize="off" '
                 'spellcheck="false" class="campo-nome"></p>')
    return (f'<h1>{_e(titulo)}</h1><p>{_e(explicacao(p, modo))}</p><p class="sub">Sem lixeira: o que sair não volta.</p>'
            f'<form method="post" action="/painel/c/{cliente}/apagar">'
            f'<input type="hidden" name="csrf" value="{_e(csrf)}"><input type="hidden" name="projeto" value="{_e(p.nome)}">'
            f'<input type="hidden" name="modo" value="{modo}"><input type="hidden" name="confirmado" value="1">'
            f'{campo}<div class="acoes"><button type="submit" class="perigo">Sim, apagar</button>'
            f'<a class="botao-sec" href="/painel/c/{cliente}#projeto-{_e(p.nome)}">Cancelar</a></div></form>')


DIALOGO = """<dialog id="apagar-dialogo" aria-labelledby="apagar-titulo" aria-describedby="apagar-texto">
<h2 id="apagar-titulo">Apagar?</h2><p id="apagar-texto"></p><p class="sub">Sem lixeira: o que sair não volta.</p>
<div id="apagar-campo" hidden><label for="apagar-nome">Para confirmar, digite o nome do projeto: <b id="apagar-rotulo"></b></label>
<input id="apagar-nome" class="campo-nome" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
<div class="acoes"><button type="button" id="apagar-sim" class="perigo">Apagar</button>
<button type="button" id="apagar-nao">Cancelar</button></div></dialog>"""


# ---- jobs ------------------------------------------------------------------------------------------------------

def _parametros(pasta_job: Path) -> dict[str, Any]:
    par = _json(pasta_job / "job.json").get("parametros")
    return par if isinstance(par, dict) else {}


def apagares_abertos(jobs: Any, cliente: str) -> dict[str, str]:
    """projeto → id do job videos-apagar que ainda não terminou (o cartão mostra "apagando…")."""
    saida: dict[str, str] = {}
    for st in jobs.nao_finalizados():
        if st.get("capacidade") != CAPACIDADE:
            continue
        par = _parametros(jobs.pasta(st["id"]))
        if par.get("cliente") == cliente and isinstance(par.get("projeto"), str):
            saida[par["projeto"]] = st["id"]
    return saida


def job_de_apagar(pasta_job: Path, cliente: str) -> str | None:
    """O projeto, se o job for um videos-apagar deste cliente; senão None."""
    dados = _json(pasta_job / "job.json")
    par = dados.get("parametros") if isinstance(dados.get("parametros"), dict) else {}
    if dados.get("capacidade") != CAPACIDADE or par.get("cliente") != cliente or not isinstance(par.get("projeto"), str):
        return None
    return par["projeto"]


def _resultado(pasta_job: Path) -> dict[str, Any]:
    """A última linha JSON que o pp apagar imprimiu (resultado.json → texto)."""
    texto = _json(pasta_job / "saida" / "resultado.json").get("texto")
    for linha in reversed(str(texto or "").splitlines()):
        linha = linha.strip()
        if linha.startswith("{"):
            try:
                dado = json.loads(linha)
            except ValueError:
                return {}
            return dado if isinstance(dado, dict) else {}
    return {}


def _parcial(texto: str) -> dict[str, Any]:
    """A última linha JSON com "parcial": true na mensagem de erro (o fim do log que o motor anexa)."""
    for linha in reversed(texto.splitlines()):
        linha = linha.strip()
        if linha.startswith("{"):
            try:
                dado = json.loads(linha)
            except ValueError:
                continue
            return dado if isinstance(dado, dict) and dado.get("parcial") is True else {}
    return {}


def estado_do_job(status: dict[str, Any], pasta_job: Path) -> dict[str, str]:
    """{"estado": "apagando" | "concluido" | "erro", "mensagem": ...} para a tela."""
    estado = status.get("status")
    if estado not in FINAIS:
        return {"estado": "apagando", "mensagem": APAGANDO}
    if estado == "erro":
        erro = status.get("erro") if isinstance(status.get("erro"), dict) else {}
        motivo = str(erro.get("mensagem") or erro.get("codigo") or "erro desconhecido")
        parcial = _parcial(motivo)  # o pp apagar imprime o que já saiu antes de falhar
        if parcial:
            liberados = parcial.get("liberados") if isinstance(parcial.get("liberados"), str) else None
            if liberados is None and isinstance(parcial.get("bytes"), int):
                liberados = texto_bytes(parcial["bytes"])
            causa = str(parcial.get("erro") or motivo.splitlines()[-1])[:300]
            return {"estado": "erro", "mensagem": f"apagou {liberados or '0 B'} antes de falhar: {causa}"}
        return {"estado": "erro", "mensagem": f"não deu para apagar: {motivo[-600:]}"}
    r = _resultado(pasta_job)
    liberados = r.get("liberados") if isinstance(r.get("liberados"), str) else None
    if liberados is None and isinstance(r.get("bytes"), int):
        liberados = texto_bytes(r["bytes"])
    mensagem = f"liberados {liberados}" if liberados else "apagado"
    if isinstance(r.get("aviso"), str) and r["aviso"]:
        mensagem += f" · atenção: {r['aviso']}"
    return {"estado": "concluido", "mensagem": mensagem}


CSS_APAGAR = """
.botoes-apagar { display:flex; flex-wrap:wrap; gap:8px; }
.botoes-apagar form { margin:0; }
.perigo, .perigo-leve { display:inline-flex; align-items:center; background:transparent; color:var(--perigo);
  border:1px solid var(--perigo-borda); border-radius:10px; padding:0 14px; font:inherit; font-size:14px; font-weight:500; }
.perigo-leve:hover { background:var(--perigo-fundo); }
.perigo { background:var(--perigo-fundo); font-weight:600; }
.estado-apagar { margin:8px 0 0; font-size:14px; min-height:1em; }
.estado-apagar:empty { display:none; }
.estado-apagar.erro { color:var(--erro); overflow-wrap:anywhere; }
.estado-apagar.concluido { color:var(--acento); }
.projeto.apagado video, .projeto.apagado .versoes { display:none; }
.aviso-apagar { margin:16px 0 0; border:1px solid var(--borda-forte); background:var(--elevado); border-radius:var(--raio); padding:12px 16px; }
.aviso-apagar.erro { border-color:var(--erro-borda); background:var(--erro-fundo); color:var(--erro); }
.acoes .perigo { background:var(--perigo-fundo); color:var(--perigo); border-color:var(--perigo-borda); }
.campo-nome { display:block; width:100%; min-height:44px; margin-top:6px; padding:0 12px; font:inherit;
  background:var(--campo); color:var(--texto); border:1px solid var(--borda-forte); border-radius:10px; }
"""

# Com JS: o submit abre o <dialog> (nunca confirm()); "Apagar" manda por fetch (X-Painel: fetch) e o cartão mostra
# "apagando…" até o job terminar (pergunta a cada 2 s). Sem <dialog>/fetch, o formulário segue para a página de
# confirmação do servidor.
JS_APAGAR = """<script>
(function () {
  var dlg = document.getElementById('apagar-dialogo');
  if (!dlg || !dlg.showModal || !window.fetch) return;
  var titulo = document.getElementById('apagar-titulo'), texto = document.getElementById('apagar-texto');
  var campo = document.getElementById('apagar-campo'), nome = document.getElementById('apagar-nome');
  var rotulo = document.getElementById('apagar-rotulo'), sim = document.getElementById('apagar-sim');
  var nao = document.getElementById('apagar-nao'), pendente = null, origem = null;
  function tudo() { return pendente && pendente.elements.modo.value === 'tudo'; }
  function confere() { sim.disabled = tudo() && nome.value !== pendente.elements.projeto.value; }
  document.addEventListener('submit', function (e) {
    var f = e.target; if (!f.matches || !f.matches('form.apagar')) return;
    e.preventDefault();
    pendente = f; origem = f.querySelector('button');
    var p = f.elements.projeto.value;
    titulo.textContent = tudo() ? 'Apagar o projeto ' + p + '?' : 'Apagar o material bruto de ' + p + '?';
    texto.textContent = f.dataset.explica || '';
    campo.hidden = !tudo(); nome.value = ''; rotulo.textContent = p; confere();
    dlg.showModal();
    (tudo() ? nome : nao).focus();
  });
  nome.addEventListener('input', confere);
  nome.addEventListener('keydown', function (e) { if (e.key === 'Enter' && !sim.disabled) { e.preventDefault(); sim.click(); } });
  nao.addEventListener('click', function () { dlg.close(); });
  dlg.addEventListener('close', function () { if (origem && document.contains(origem)) origem.focus(); });
  sim.addEventListener('click', function () {
    if (!pendente || sim.disabled) return;
    var f = pendente, cartao = f.closest('.projeto'), estado = cartao.querySelector('.estado-apagar');
    var botoes = cartao.querySelector('.botoes-apagar');
    var dados = new URLSearchParams(new FormData(f));
    dados.set('confirmado', '1');
    if (tudo()) dados.set('confirmacao', nome.value);
    var modo = f.elements.modo.value, url = f.action;
    pendente = null; origem = estado; estado.tabIndex = -1; dlg.close();
    botoes.hidden = true; estado.className = 'estado-apagar'; estado.textContent = 'apagando…';
    fetch(url, { method: 'POST', body: dados, credentials: 'same-origin', headers: { 'X-Painel': 'fetch' } })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (!j.ok) { mostrar(estado, 'erro', j.mensagem || 'não deu para apagar'); botoes.hidden = false; return; }
        estado.dataset.modo = modo; acompanhar(estado, url + '/' + j.job);
      })
      .catch(function () { mostrar(estado, 'erro', 'não deu para falar com o servidor; recarregue a página'); botoes.hidden = false; });
  });
  function mostrar(el, classe, msg) { el.className = 'estado-apagar ' + classe; el.textContent = msg; }
  function acompanhar(el, url) {
    fetch(url, { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (j) {
      if (j.estado === 'apagando') { setTimeout(function () { acompanhar(el, url); }, 2000); return; }
      mostrar(el, j.estado, j.mensagem);
      if (j.estado === 'concluido' && el.dataset.modo === 'tudo') el.closest('.projeto').classList.add('apagado');
    }).catch(function () { setTimeout(function () { acompanhar(el, url); }, 5000); });
  }
  document.querySelectorAll('.estado-apagar[data-job]').forEach(function (el) {
    var base = location.pathname.replace(/\\/$/, '') + '/apagar/';
    acompanhar(el, base + el.dataset.job);
  });
})();
</script>"""
