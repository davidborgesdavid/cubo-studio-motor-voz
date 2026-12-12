"""CSS e JS do quadro de revisão (só nesta página)."""
from __future__ import annotations

CSS_QUADRO = """
main:has(.quadro) { max-width:1600px; }
.quadro { display:grid; grid-auto-flow:column; grid-auto-columns:minmax(250px,1fr); gap:12px; overflow-x:auto;
  padding-bottom:8px; align-items:start; }
.coluna { background:var(--painel); border:1px solid var(--borda); border-radius:12px; padding:10px; min-width:0; }
.coluna h2 { font-size:16px; margin:0 0 8px; padding:0 0 6px; }
.n { display:inline-block; min-width:24px; padding:0 7px; border-radius:99px; background:var(--fundo); color:var(--suave);
  font-size:12px; font-weight:400; text-align:center; font-variant-numeric:tabular-nums; }
.cartoes { list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:8px; }
.cartoes .cartao { padding:10px 12px; }
.cartoes h3 { font-size:15px; margin:0 0 2px; overflow-wrap:anywhere; }
.cartoes h3 a { color:var(--texto); display:block; }
.arq { display:block; color:var(--suave); font-weight:400; font-size:13px; }
.selo-status { display:inline-block; margin-top:6px; font-size:12px; padding:1px 8px; border-radius:99px;
  border:1px solid var(--borda); color:var(--suave); }
.selo-qc { display:inline-block; margin:6px 0 0 6px; font-size:12px; padding:1px 8px; border-radius:99px;
  border:1px solid var(--borda); color:var(--suave); }
.selo-qc.reprovada { border-color:var(--erro-borda); background:var(--erro-fundo); color:var(--erro); font-weight:700; }
.selo-qc.forcada { border-color:var(--aviso-borda); background:var(--aviso-fundo); color:var(--aviso); font-weight:600; }
.selo-status.erro { border-color:var(--erro-borda); background:var(--erro-fundo); color:var(--erro); font-weight:600; }
.erro { color:var(--erro); font-size:13px; margin:4px 0 0; overflow-wrap:anywhere; }
.motivo { font-size:13px; margin:6px 0 0; overflow-wrap:anywhere; }
.acoes { gap:6px; margin-top:8px; }
.reprovar button, .mais { background:var(--cartao); color:var(--texto); border:1px solid var(--borda-forte);
  border-radius:10px; padding:0 14px; font:inherit; font-size:14px; }
.mais { width:100%; margin-top:8px; border-color:var(--borda); }
.antigas { margin-top:6px; font-size:13px; } .antigas summary { min-height:44px; display:flex; align-items:center; cursor:pointer; }
.antigas a { display:inline-flex; align-items:center; min-height:44px; }
.cartoes .vazio { color:var(--suave); font-size:14px; padding:6px 2px; }
.abas-quadro { display:none; }
.fundo-lateral { position:fixed; inset:0; background:var(--veu); z-index:29; }
.fundo-lateral[hidden], .lateral[hidden] { display:none; }
.lateral { position:fixed; top:0; right:0; bottom:0; width:min(480px,100%); z-index:30; overflow-y:auto;
  background:var(--cartao); border-left:1px solid var(--borda); padding:16px; }
.lateral-topo { display:flex; align-items:center; justify-content:space-between; gap:8px; }
.lateral-topo h2 { margin:0; border:0; font-size:18px; }
.lateral video { max-height:60vh; margin-top:10px; }
.reprovar { display:flex; flex-direction:column; gap:6px; margin-top:12px; }
.reprovar textarea { background:var(--campo); color:var(--texto); border:1px solid var(--borda); border-radius:10px;
  padding:10px; font:inherit; }
.historico { padding-left:20px; font-size:14px; } .historico li { margin:4px 0; }
textarea:focus-visible, .cartoes a:focus-visible { outline:2px solid var(--acento); outline-offset:2px; }
@media (max-width:767px) {
  .abas-quadro { display:flex; gap:4px; overflow-x:auto; margin:0 0 10px; }
  .abas-quadro button { flex:none; background:var(--cartao); color:var(--suave); border:1px solid var(--borda);
    border-radius:99px; padding:0 12px; font:inherit; font-size:14px; }
  .abas-quadro button[aria-selected="true"] { color:var(--texto); border-color:var(--acento); font-weight:600; }
  .quadro { display:block; }
  .quadro .coluna { margin-bottom:12px; }
  .com-abas .coluna:not(.ativa) { display:none; }
}
"""

JS_QUADRO = r"""<script>
// Quadro: "ver mais", painel lateral (Esc fecha e devolve o foco), mover sem recarregar, refresh de Fila/Produzindo
// a cada 20 s só com a aba visível, colunas em abas no celular.
(function () {
  var quadro = document.getElementById('quadro');
  var lateral = document.getElementById('lateral'), fundo = document.getElementById('fundo-lateral');
  var aviso = document.getElementById('aviso');
  var origem = null, chaveAberta = null, hrefAberto = null;

  function avisar(texto) {
    if (!aviso) return;
    aviso.textContent = '';
    setTimeout(function () { aviso.textContent = texto; }, 60);
  }
  function urlColuna(nome, depois) {
    var p = new URLSearchParams({ coluna: nome });
    if (depois) p.set('depois', depois);
    if (quadro && quadro.dataset.cliente) p.set('cliente', quadro.dataset.cliente);
    return '/painel/quadro/coluna?' + p.toString();
  }
  function botaoMais(sec, nome, r) {
    var mais = sec.querySelector('.mais'), d = r.headers.get('X-Depois');
    if (!d) { if (mais) mais.remove(); return; }
    if (!mais) {
      mais = document.createElement('button'); mais.type = 'button'; mais.className = 'mais';
      mais.dataset.coluna = nome; sec.appendChild(mais);
    }
    mais.dataset.depois = decodeURIComponent(d);
    mais.textContent = 'ver mais (' + r.headers.get('X-Restantes') + ')';
  }
  // primeira página da coluna de novo (depois de mover, e no refresh de Fila/Produzindo)
  function recarregar(nome) {
    var sec = document.getElementById('col-' + nome);
    if (!sec) return Promise.resolve();
    return fetch(urlColuna(nome), { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) return;
      return r.text().then(function (html) {
        sec.querySelector('ol').innerHTML = html;
        delete sec.dataset.expandida;
        var total = r.headers.get('X-Total');
        sec.querySelectorAll('h2 .n').forEach(function (n) { n.textContent = total; });
        var aba = document.getElementById('aba-' + nome);
        if (aba) aba.querySelector('.n').textContent = total;
        botaoMais(sec, nome, r);
      });
    }).catch(function () {});
  }

  // ---- painel lateral
  function focaveis() {
    return Array.prototype.filter.call(lateral.querySelectorAll('a[href], button, textarea, video[controls], [tabindex="-1"]'),
      function (el) { return !el.disabled && el.offsetParent !== null; });
  }
  function abrir(href, de, focarMotivo) {
    if (!lateral) { location.href = href; return; }
    origem = de || origem; hrefAberto = href;
    var u = new URL(href, location.href); u.hash = ''; u.searchParams.set('parcial', '1');
    chaveAberta = u.searchParams.get('chave');
    fetch(u.toString(), { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) throw new Error('falhou');
      return r.text();
    }).then(function (html) {
      lateral.querySelector('.lateral-in').innerHTML = html;
      lateral.hidden = false; fundo.hidden = false; document.body.style.overflow = 'hidden';
      var titulo = lateral.querySelector('h2'); if (titulo) titulo.tabIndex = -1;
      var alvo = (focarMotivo && document.getElementById('motivo')) || titulo;
      if (alvo) alvo.focus();
    }).catch(function () { location.href = href; });
  }
  function fechar() {
    if (!lateral || lateral.hidden) return;
    lateral.querySelectorAll('video').forEach(function (v) { v.pause(); v.removeAttribute('src'); v.load(); });
    lateral.querySelector('.lateral-in').innerHTML = '';
    lateral.hidden = true; fundo.hidden = true; document.body.style.overflow = '';
    var volta = origem && document.contains(origem) ? origem : null;
    if (!volta && chaveAberta && quadro) {
      var cartao = quadro.querySelector('[data-chave="' + CSS.escape(chaveAberta) + '"] a.abrir');
      volta = cartao || quadro.querySelector('h2');
      if (volta && volta.tagName === 'H2') volta.tabIndex = -1;
    }
    if (volta) volta.focus();
    origem = null; chaveAberta = null; hrefAberto = null;
  }
  if (fundo) fundo.addEventListener('click', fechar);
  document.addEventListener('keydown', function (e) {
    if (!lateral || lateral.hidden) return;
    if (document.querySelector('dialog[open]')) return;  // o diálogo de confirmação cuida do próprio Esc
    if (e.key === 'Escape') { e.preventDefault(); fechar(); return; }
    if (e.key === 'Tab') {  // o foco fica dentro do painel enquanto ele está aberto
      var f = focaveis(); if (!f.length) return;
      var primeiro = f[0], ultimo = f[f.length - 1];
      if (e.shiftKey && document.activeElement === primeiro) { e.preventDefault(); ultimo.focus(); }
      else if (!e.shiftKey && document.activeElement === ultimo) { e.preventDefault(); primeiro.focus(); }
    }
  });

  document.addEventListener('click', function (e) {
    var mais = e.target.closest('.mais');
    if (mais) {
      var sec = mais.closest('.coluna'), nome = mais.dataset.coluna;
      mais.disabled = true;
      fetch(urlColuna(nome, mais.dataset.depois), { credentials: 'same-origin' }).then(function (r) {
        return r.text().then(function (html) {
          if (!r.ok) { avisar('A coluna mudou; recarregue a página.'); mais.disabled = false; return; }
          var lista = sec.querySelector('ol'), antes = lista.children.length;
          lista.insertAdjacentHTML('beforeend', html);
          sec.dataset.expandida = '1';
          botaoMais(sec, nome, r); mais.disabled = false;
          var novo = lista.children[antes] && lista.children[antes].querySelector('a.abrir, h3');
          if (novo) { if (novo.tagName === 'H3') novo.tabIndex = -1; novo.focus(); }
        });
      }).catch(function () { mais.disabled = false; avisar('Não carregou; tente de novo.'); });
      return;
    }
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
    var a = e.target.closest('[data-abrir]');
    if (a && lateral) { e.preventDefault(); abrir(a.getAttribute('href'), a, /#reprovar$/.test(a.getAttribute('href'))); return; }
    var x = e.target.closest('[data-fechar]');
    if (x && lateral && !lateral.hidden) { e.preventDefault(); fechar(); }
  });

  // ---- mover (botões do cartão e do painel lateral)
  // Aprovar pede confirmação num diálogo do próprio painel (nunca a caixa nativa de confirmação do navegador).
  var dialogo = document.getElementById('confirmar'), pendente = null;
  function perguntar(form, botao) {
    if (!dialogo || !dialogo.showModal) { enviar(form, botao, true); return; }
    pendente = { form: form, botao: botao };
    document.getElementById('confirmar-texto').textContent = botao.dataset.confirmar;
    dialogo.showModal();
    document.getElementById('confirmar-nao').focus();
  }
  if (dialogo) {
    document.getElementById('confirmar-sim').addEventListener('click', function () {
      var p = pendente; pendente = null; dialogo.close();
      if (p) enviar(p.form, p.botao, true);
    });
    document.getElementById('confirmar-nao').addEventListener('click', function () { dialogo.close(); });
    dialogo.addEventListener('close', function () {  // Esc, cancelar ou confirmar: o foco volta ao botão
      if (pendente && document.contains(pendente.botao)) pendente.botao.focus();
      pendente = null;
    });
  }
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!quadro || !form.matches || !form.matches('form.acoes, form.reprovar')) return;  // sem quadro: envio normal (303)
    e.preventDefault();
    if (e.submitter && e.submitter.dataset.confirmar) { perguntar(form, e.submitter); return; }
    enviar(form, e.submitter, false);
  });
  function enviar(form, submitter, confirmado) {
    var dados = new URLSearchParams();
    Array.prototype.forEach.call(form.elements, function (el) {
      if (el.name && el.type !== 'submit') dados.set(el.name, el.value);
    });
    if (submitter && submitter.name) dados.set(submitter.name, submitter.value);
    if (confirmado) dados.set('confirmado', '1');
    var botoes = form.querySelectorAll('button'); botoes.forEach(function (b) { b.disabled = true; });
    fetch(form.action, { method: 'POST', body: dados, credentials: 'same-origin', headers: { 'X-Quadro': 'fetch' } })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (res) {
        botoes.forEach(function (b) { b.disabled = false; });
        var msg = form.parentNode.querySelector('.msg-quadro');
        if (!res.ok) {
          if (!msg) { msg = document.createElement('p'); msg.className = 'erro msg-quadro'; form.after(msg); }
          msg.textContent = res.j.mensagem || 'não deu para mover';
          avisar(msg.textContent);
          return;
        }
        if (msg) msg.remove();
        avisar(res.j.mensagem);
        var noLateral = lateral && lateral.contains(form);
        Promise.all([recarregar(res.j.de), recarregar(res.j.para)]).then(function () {
          if (noLateral && hrefAberto) { abrir(hrefAberto, null, false); return; }
          var cartao = quadro && quadro.querySelector('[data-chave="' + CSS.escape(res.j.chave) + '"] a.abrir');
          var alvo = cartao || document.getElementById('tit-' + res.j.de);
          if (alvo) { if (alvo.tagName === 'H2') alvo.tabIndex = -1; alvo.focus(); }
        });
      })
      .catch(function () { botoes.forEach(function (b) { b.disabled = false; }); avisar('Não deu para mover; tente de novo.'); });
  }

  if (!quadro) return;

  // ---- Fila e Produzindo se atualizam sozinhas (pausa com a aba oculta; não mexe em coluna expandida ou com foco)
  function auto() {
    if (document.hidden) return;
    ['fila', 'produzindo'].forEach(function (nome) {
      var sec = document.getElementById('col-' + nome);
      if (!sec || sec.dataset.expandida || sec.contains(document.activeElement)) return;
      recarregar(nome);
    });
  }
  setInterval(auto, 20000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) auto(); });

  // ---- celular: colunas viram abas
  var mq = window.matchMedia('(max-width: 767px)');
  var abas = document.querySelector('.abas-quadro');
  var secoes = Array.prototype.slice.call(quadro.querySelectorAll('.coluna'));
  function selecionar(nome, focar) {
    secoes.forEach(function (s) { s.classList.toggle('ativa', s.dataset.coluna === nome); });
    abas.querySelectorAll('[role="tab"]').forEach(function (b) {
      var sim = b.id === 'aba-' + nome;
      b.setAttribute('aria-selected', String(sim)); b.tabIndex = sim ? 0 : -1;
      if (sim && focar) b.focus();
    });
  }
  function modo() {
    var celular = mq.matches;
    quadro.classList.toggle('com-abas', celular);
    secoes.forEach(function (s) {
      var nome = s.dataset.coluna;
      if (celular) { s.setAttribute('role', 'tabpanel'); s.setAttribute('aria-labelledby', 'aba-' + nome); }
      else { s.removeAttribute('role'); s.setAttribute('aria-labelledby', 'tit-' + nome); }
    });
  }
  if (abas) {
    var inicial = secoes.filter(function (s) { return s.querySelector('.cartao'); })[0] || secoes[0];
    selecionar(inicial.dataset.coluna, false);
    abas.addEventListener('click', function (e) {
      var b = e.target.closest('[role="tab"]'); if (b) selecionar(b.id.slice(4), false);
    });
    abas.addEventListener('keydown', function (e) {
      var lista = Array.prototype.slice.call(abas.querySelectorAll('[role="tab"]'));
      var i = lista.indexOf(document.activeElement); if (i < 0) return;
      var j = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? lista.length - 1 : null;
      if (j === null) return;
      e.preventDefault(); j = (j + lista.length) % lista.length;
      selecionar(lista[j].id.slice(4), true);
    });
    modo();
    if (mq.addEventListener) mq.addEventListener('change', modo); else if (mq.addListener) mq.addListener(modo);
  }
})();
</script>"""
