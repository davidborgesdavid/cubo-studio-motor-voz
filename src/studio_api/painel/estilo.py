"""Estilo do painel: CSS, JS e o molde da página."""
from __future__ import annotations

from fastapi.responses import HTMLResponse

from .base import _e
from .tema import CSS, JS_ANCORAS, SIMBOLO  # noqa: F401  (tokens, barra do app, componentes)


# Um som por vez: ao tocar um áudio/vídeo, os outros pausam; o cartão que toca fica destacado.
JS = """<script>
document.addEventListener('play', function (e) {
  if (e.target.closest('.lado-a-lado')) return;
  document.querySelectorAll('audio, video').forEach(function (m) { if (m !== e.target) m.pause(); });
  document.querySelectorAll('.tocando').forEach(function (c) { c.classList.remove('tocando'); });
  var c = e.target.closest('.cartao'); if (c) c.classList.add('tocando');
}, true);
['pause', 'ended'].forEach(function (ev) {
  document.addEventListener(ev, function (e) { var c = e.target.closest('.cartao'); if (c) c.classList.remove('tocando'); }, true);
});
// Revisão: com 2 marcados, aparece "comparar lado a lado" (marcar um 3º desmarca o mais antigo).
(function () {
  var barra = document.querySelector('.barra-comparar'); if (!barra) return;
  var marcados = [];
  function atualizar() {
    barra.hidden = marcados.length !== 2;
    if (marcados.length === 2) barra.querySelector('a').href =
      '/painel/comparar?a=' + encodeURIComponent(marcados[0]) + '&b=' + encodeURIComponent(marcados[1]);
  }
  document.addEventListener('change', function (e) {
    if (!e.target.matches('.comparar input')) return;
    var v = e.target.value;
    marcados = marcados.filter(function (x) { return x !== v; });
    if (e.target.checked) marcados.push(v);
    if (marcados.length > 2) {
      var fora = marcados.shift();
      document.querySelectorAll('.comparar input').forEach(function (i) { if (i.value === fora) i.checked = false; });
    }
    atualizar();
  });
  // Voltar pelo histórico restaura as caixas marcadas: refaz a lista a partir delas.
  window.addEventListener('pageshow', function () {
    marcados = Array.from(document.querySelectorAll('.comparar input:checked')).map(function (i) { return i.value; });
    atualizar();
  });
})();
// Comparar: um play, uma barra; B segue A; som só de um. O fim só vem quando os dois terminam.
(function () {
  var A = document.getElementById('video-a'), B = document.getElementById('video-b'); if (!A || !B) return;
  var tocar = document.getElementById('tocar'), tempo = document.getElementById('tempo'), rel = document.getElementById('relogio');
  var tocando = false, arrastando = false, fim = false;
  var dur = function () { return Math.max(A.duration || 0, B.duration || 0); };
  var fmt = function (s) { s = Math.floor(s || 0); return Math.floor(s / 60) + ':' + ('0' + s % 60).slice(-2); };
  function parar() {
    tocando = false; A.pause(); B.pause(); B.playbackRate = 1; tocar.textContent = 'tocar';
  }
  function terminou(v) { return v.ended || !v.duration; }
  function retomar(v) {
    if (tocando && v.paused && !v.ended) { var p = v.play(); if (p && p.catch) p.catch(parar); }
  }
  tocar.addEventListener('click', function () {
    if (tocando) { parar(); return; }
    if (fim || A.ended || B.ended) { A.currentTime = 0; B.currentTime = 0; fim = false; }
    tocando = true; tocar.textContent = 'pausar';
    Promise.all([A.play(), B.play()]).catch(parar);
  });
  [A, B].forEach(function (v) {
    var outro = v === A ? B : A;
    v.addEventListener('error', parar);
    v.addEventListener('waiting', function () { if (tocando) outro.pause(); });
    v.addEventListener('playing', function () { retomar(outro); });
    v.addEventListener('ended', function () {
      if (terminou(A) && terminou(B)) { fim = true; parar(); }
    });
  });
  ['pointerdown', 'input'].forEach(function (ev) { tempo.addEventListener(ev, function () { arrastando = true; }); });
  ['change', 'pointerup', 'pointercancel'].forEach(function (ev) { tempo.addEventListener(ev, function () { arrastando = false; }); });
  tempo.addEventListener('input', function () {
    var t = tempo.value / 1000 * dur(); A.currentTime = t; B.currentTime = t; fim = false;
  });
  // Quem conduz a barra e o relógio é o vídeo que ainda está tocando: A, até terminar; depois B, se B continua.
  function condutor() {
    var aFim = terminou(A), bFim = terminou(B);
    if (aFim && !bFim) return B;
    if (aFim && bFim) return (B.duration || 0) > (A.duration || 0) ? B : A;
    return A;
  }
  A.addEventListener('timeupdate', function () {
    if (tocando && !A.ended && !B.ended && A.currentTime <= (B.duration || 0)) {
      var d = B.currentTime - A.currentTime, ad = Math.abs(d);
      if (ad > 1) { B.currentTime = A.currentTime; B.playbackRate = 1; }
      else if (ad >= 0.15) B.playbackRate = d < 0 ? 1.05 : 0.95;
      else if (ad < 0.05) B.playbackRate = 1;
    }
  });
  [A, B].forEach(function (v) {
    v.addEventListener('timeupdate', function () {
      if (v !== condutor()) return;
      if (!arrastando && dur()) tempo.value = Math.round(v.currentTime / dur() * 1000);
      rel.textContent = fmt(v.currentTime) + ' / ' + fmt(dur());
    });
  });
  document.querySelectorAll('[data-ouvir]').forEach(function (b) {
    b.addEventListener('click', function () {
      var ouvirA = b.dataset.ouvir === 'a'; A.muted = !ouvirA; B.muted = ouvirA;
      document.querySelectorAll('[data-ouvir]').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
    });
  });
})();
</script>"""


# Catálogo de vozes (/painel/vozes): abas, busca, filtros, onda e o tocador fixo.
CSS_VOZES = r"""
.abas { display:flex; flex-wrap:wrap; gap:4px; padding:4px; margin:16px 0 14px; max-width:100%; width:fit-content;
  background:var(--cartao); border:1px solid var(--borda); border-radius:12px; }
.abas button { display:inline-flex; align-items:center; gap:8px; padding:0 14px; border:0; border-radius:8px;
  background:none; color:var(--suave); font:inherit; font-size:15px; }
.abas button[aria-pressed="true"] { background:var(--realce); color:var(--texto); font-weight:600; }
.abas .n { min-width:24px; padding:0 7px; border-radius:99px; background:var(--fundo); color:var(--suave);
  font-size:12px; font-weight:400; text-align:center; font-variant-numeric:tabular-nums; }
.busca { display:flex; flex-direction:column; gap:4px; max-width:360px; }
.busca label { font-size:14px; color:var(--suave); }
.busca input { min-height:44px; padding:0 12px; border:1px solid var(--borda); border-radius:10px;
  background:var(--cartao); color:var(--texto); font:inherit; font-size:16px; }
.filtros { gap:10px 18px; margin:14px 0 10px; }
.filtros .grupo { display:flex; flex-wrap:wrap; align-items:center; gap:6px; }
.filtros .rotulo { font-size:13px; color:var(--suave); margin-right:2px; }
.filtros button { padding:0 14px; }
.filtros button[aria-pressed="true"] { border-color:var(--acento); color:var(--acento); font-weight:600; }
#contagem { margin:0 0 12px; font-variant-numeric:tabular-nums; }
.vozes { display:grid; grid-template-columns:repeat(auto-fill,minmax(min(320px,100%),1fr)); gap:14px; }
.voz { display:flex; flex-direction:column; gap:12px; min-width:0; padding:16px; border-radius:14px; }
.voz[hidden] { display:none; }
.voz.atual { border-color:var(--acento); box-shadow:0 0 0 1px var(--acento); }
.topo { display:flex; align-items:flex-start; gap:12px; }
.ini { flex:none; display:grid; place-items:center; width:44px; height:44px; border-radius:50%;
  background:var(--realce); border:1px solid var(--borda-forte); color:var(--acento); font-size:15px; font-weight:600; }
.info { flex:1; min-width:0; }
.voz h3 { margin:0; font-size:19px; line-height:1.25; overflow-wrap:anywhere; }
.desc { margin:2px 0 0; font-size:14px; color:var(--suave); }
.info .selo { margin:6px 6px 0 0; }
.estado { flex:none; font-size:12px; font-weight:600; letter-spacing:.06em; text-transform:uppercase; color:var(--acento); }
.tocar { display:flex; align-items:center; gap:12px; }
.ico { width:22px; height:22px; fill:none; stroke:currentColor; stroke-width:2; stroke-linecap:round; stroke-linejoin:round; }
.play { flex:none; display:grid; place-items:center; width:48px; height:48px; padding:0; border:0; border-radius:50%;
  background:var(--primaria); color:var(--sobre-primaria); }
.play:active, #t-play:active { transform:scale(.94); }
.onda { position:relative; flex:1; min-width:0; height:48px; border-radius:6px; cursor:pointer; touch-action:manipulation; }
.onda svg { position:absolute; left:0; top:4px; width:100%; height:40px; stroke:var(--onda); stroke-width:1.2; }
.onda .prog { position:absolute; inset:0; clip-path:inset(0 100% 0 0); pointer-events:none; }
.onda .prog svg { stroke:var(--acento); }
.rodape { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px; }
.tempo { font-size:13px; color:var(--suave); font-variant-numeric:tabular-nums; }
.fonte { display:inline-flex; padding:2px; border:1px solid var(--borda); border-radius:99px; }
.fonte button { padding:0 12px; border:0; border-radius:99px; background:none; color:var(--suave); font:inherit; font-size:13px; }
.fonte button[aria-pressed="true"] { background:var(--realce); color:var(--texto); font-weight:600; }
.vazio-filtros { padding:48px 16px; text-align:center; color:var(--suave); }
.vazio-filtros button { padding:0 18px; border:1px solid var(--acento); border-radius:99px; background:none;
  color:var(--acento); font:inherit; }
.tocador { position:fixed; left:0; right:0; bottom:0; z-index:20; padding:10px 16px calc(10px + env(safe-area-inset-bottom));
  background:var(--cartao); border-top:1px solid var(--borda); }
.tocador[hidden] { display:none; }
.tocador-in { display:grid; grid-template-columns:minmax(0,1fr) auto minmax(0,2fr); align-items:center; gap:6px 16px;
  max-width:1100px; margin:0 auto; }
.quem { margin:0; min-width:0; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; }
.botoes { display:flex; align-items:center; gap:6px; }
.botoes button { display:grid; place-items:center; width:44px; height:44px; padding:0; border:1px solid var(--borda);
  border-radius:50%; background:var(--fundo); color:var(--texto); }
.botoes #t-play { width:48px; height:48px; border:0; background:var(--primaria); color:var(--sobre-primaria); }
.barra { display:flex; align-items:center; gap:10px; min-width:0; }
.barra input { flex:1; min-width:0; min-height:44px; margin:0; accent-color:var(--acento); }
.com-tocador main { padding-bottom:128px; }
.tocador .aviso { grid-column:1 / -1; margin:0; } .tocador .aviso:empty { display:none; }
@media (max-width:640px) {
  .tocador-in { grid-template-columns:minmax(0,1fr) auto; }
  .barra { grid-column:1 / -1; }
  .com-tocador main { padding-bottom:176px; }
}
@media (prefers-reduced-motion: reduce) { .play:active, #t-play:active { transform:none; } }
"""

JS_VOZES = r"""<script>
// Catálogo de vozes: um único elemento de áudio na página; os cartões guardam só a URL.
(function () {
  var lista = document.getElementById('lista-vozes'); if (!lista) return;
  var som = document.getElementById('som'), tocador = document.getElementById('tocador');
  var busca = document.getElementById('busca'), contagem = document.getElementById('contagem');
  var vazio = document.getElementById('vazio'), abas = document.querySelector('.abas');
  var filtros = document.querySelector('.filtros');
  var tNome = document.getElementById('t-nome'), tEstado = document.getElementById('t-estado');
  var tPlay = document.getElementById('t-play'), tBarra = document.getElementById('t-barra');
  var tTempo = document.getElementById('t-tempo'), tAviso = document.getElementById('t-aviso');
  var reduzir = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var cartoes = Array.prototype.slice.call(lista.querySelectorAll('.voz'));
  var atual = null, pendente = null, arrastando = false, quadro = 0, colecao = '*', escolhas = {};

  function sem(s) { return (s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase(); }
  function fmt(s, cima) {
    s = cima ? Math.ceil(s || 0) : Math.floor(s || 0);
    return Math.floor(s / 60) + ':' + ('0' + s % 60).slice(-2);
  }
  cartoes.forEach(function (c) {
    c._nome = c.querySelector('h3').textContent;
    c._busca = sem(c._nome);
    c._botao = c.querySelector('.play');
    c._onda = c.querySelector('.onda');
    c._prog = c.querySelector('.prog');
    c._tempo = c.querySelector('.rodape .tempo');
    c._estado = c.querySelector('.estado');
    c._usos = c.querySelectorAll('.onda use');
    c._base = c._usos[0].getAttribute('href').slice(0, -1);
    c._pos = 0;
  });

  // ---- filtros: aba de coleção + busca + chips (um por grupo)
  function visiveis() { return cartoes.filter(function (c) { return !c.hidden; }); }
  function filtrar() {
    var q = sem(busca.value.trim()), n = 0;
    cartoes.forEach(function (c) {
      var ok = (colecao === '*' || c.dataset.col === colecao) && (!q || c._busca.indexOf(q) >= 0) &&
        Object.keys(escolhas).every(function (g) { return c.dataset[g] === escolhas[g]; });
      c.hidden = !ok; if (ok) n++;
    });
    contagem.textContent = n === 1 ? '1 voz' : n + ' vozes';
    vazio.hidden = n > 0;
    // o filtro escondeu o cartão que tinha o foco: o foco vai para a busca
    var foco = document.activeElement, dono = foco && foco.closest && foco.closest('.voz');
    if (dono && dono.hidden) busca.focus();
  }
  function marcarAba(b) {
    colecao = b.dataset.colecao;
    abas.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
  }
  abas.addEventListener('click', function (e) {
    var b = e.target.closest('button'); if (!b) return;
    marcarAba(b); filtrar();
  });
  filtros.addEventListener('click', function (e) {
    var b = e.target.closest('button'); if (!b) return;
    var g = b.dataset.grupo, ligar = b.getAttribute('aria-pressed') !== 'true';
    filtros.querySelectorAll('button[data-grupo="' + g + '"]').forEach(function (x) { x.setAttribute('aria-pressed', 'false'); });
    if (ligar) { b.setAttribute('aria-pressed', 'true'); escolhas[g] = b.dataset.valor; } else delete escolhas[g];
    filtrar();
  });
  busca.addEventListener('input', filtrar);
  document.getElementById('limpar').addEventListener('click', function () {
    busca.value = ''; escolhas = {};
    filtros.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-pressed', 'false'); });
    marcarAba(abas.querySelector('button'));
    filtrar(); busca.focus();
  });

  // ---- tocar
  function url(c) { return c.dataset[c.dataset.fonte]; }
  function duracao(c) {
    if (c === atual && isFinite(som.duration) && som.duration > 0) return som.duration;
    return parseFloat(c.dataset['d' + c.dataset.fonte]) || 0;
  }
  function pintar(c, frac) {
    var p = Math.max(0, Math.min(1, frac || 0)), d = duracao(c), pct = String(Math.round(p * 100));
    c._prog.style.clipPath = 'inset(0 ' + (100 - p * 100).toFixed(2) + '% 0 0)';
    var texto = fmt(p * d) + ' / ' + fmt(d, true);
    if (c._tempo.textContent !== texto) {
      c._tempo.textContent = texto;
      c._onda.setAttribute('aria-valuetext', fmt(p * d) + ' de ' + fmt(d, true));
    }
    if (c._onda.getAttribute('aria-valuenow') !== pct) c._onda.setAttribute('aria-valuenow', pct);
    if (c === atual) {
      if (!arrastando) tBarra.value = Math.round(p * 1000);
      if (tTempo.textContent !== texto) {
        tTempo.textContent = texto;
        tBarra.setAttribute('aria-valuetext', fmt(p * d) + ' de ' + fmt(d, true));
      }
    }
  }
  function marcar(c, tocando) {
    if (!c) return;
    var ic = tocando ? '#i-pause' : '#i-play';
    c._botao.setAttribute('aria-label', (tocando ? 'Pausar ' : 'Tocar ') + c._nome);
    c._botao.querySelector('use').setAttribute('href', ic);
    c.classList.toggle('atual', c === atual);
    c._estado.textContent = c === atual ? (tocando ? 'tocando' : 'pausado') : '';
    if (c === atual) {
      tPlay.setAttribute('aria-label', tocando ? 'Pausar' : 'Tocar');
      tPlay.querySelector('use').setAttribute('href', ic);
      tEstado.textContent = tocando ? 'tocando' : 'pausado';
    }
  }
  function laco() {
    quadro = 0;
    if (!atual || som.paused) return;
    if (som.duration) pintar(atual, som.currentTime / som.duration);
    quadro = requestAnimationFrame(laco);
  }
  function buscar(frac) {
    if (som.readyState >= 1 && isFinite(som.duration) && som.duration > 0) som.currentTime = frac * som.duration;
    else pendente = frac;
    pintar(atual, frac);
  }
  // o tocador fixo não pode cobrir o cartão com foco: a rolagem deixa a altura dele livre embaixo
  function folga() {
    if (!tocador.hidden) document.documentElement.style.scrollPaddingBottom = (tocador.offsetHeight + 16) + 'px';
  }
  window.addEventListener('resize', folga);
  function falhou(c) {
    if (atual !== c) return;
    marcar(c, false); c._estado.textContent = 'não carregou';
    tAviso.textContent = 'não carregou — toque de novo';
  }
  function tocar(c, desde) {
    tAviso.textContent = '';
    if (c !== atual) {
      var antes = atual;
      atual = c;
      if (antes) { antes._pos = 0; marcar(antes, false); pintar(antes, 0); }
      pendente = desde != null ? desde : (c._pos || null);
      som.src = url(c);
      tNome.textContent = c._nome;
      if (tocador.hidden) { tocador.hidden = false; document.body.classList.add('com-tocador'); folga(); }
      pintar(c, pendente || 0);
    } else if (som.error) {
      // a carga anterior falhou: o elemento fica preso no erro até carregar de novo
      pendente = desde != null ? desde : pendente;
      som.src = url(c); som.load();
    } else if (desde != null) {
      buscar(desde);
    }
    marcar(c, true);  // resposta imediata, antes do áudio chegar
    var p = som.play();
    if (p && p.catch) p.catch(function (err) {
      if (err && err.name === 'AbortError') return;
      falhou(c);
    });
  }
  function alternar(c) {
    c = c || atual || visiveis()[0]; if (!c) return;
    if (c === atual && !som.paused) som.pause(); else tocar(c);
  }
  function vizinho(passo) {
    var v = visiveis(); if (!v.length) return;
    var i = v.indexOf(atual);
    var c = i < 0 ? v[passo > 0 ? 0 : v.length - 1] : v[(i + passo + v.length) % v.length];
    tocar(c);
    c.scrollIntoView({ block: 'center', behavior: reduzir ? 'auto' : 'smooth' });
  }
  function trocarFonte(c, f) {
    if (c.dataset.fonte === f || !c.dataset[f]) return;
    c.dataset.fonte = f;
    c.querySelectorAll('[data-fonte]').forEach(function (b) {
      if (b.tagName === 'BUTTON') b.setAttribute('aria-pressed', String(b.dataset.fonte === f));
    });
    c._usos.forEach(function (u) { u.setAttribute('href', c._base + f); });
    c._pos = 0;
    if (c === atual) {
      var tocava = !som.paused;
      pendente = null; som.src = url(c);
      if (tocava) tocar(c); else marcar(c, false);
    }
    pintar(c, 0);
  }

  som.addEventListener('loadedmetadata', function () {
    var d = isFinite(som.duration) && som.duration > 0 ? som.duration : 0;
    if (!d) return;  // duração desconhecida: a posição pendente espera
    if (pendente != null) som.currentTime = pendente * d;
    pendente = null;
    if (atual) pintar(atual, som.currentTime / d);
  });
  som.addEventListener('play', function () {
    marcar(atual, true);
    if (!reduzir && !quadro) quadro = requestAnimationFrame(laco);
  });
  som.addEventListener('pause', function () { marcar(atual, false); });
  som.addEventListener('timeupdate', function () {
    if (atual && som.duration && (reduzir || som.paused)) pintar(atual, som.currentTime / som.duration);
  });
  som.addEventListener('ended', function () { if (atual) { marcar(atual, false); pintar(atual, 1); } });
  som.addEventListener('error', function () {
    if (!atual || !som.getAttribute('src')) return;
    falhou(atual);
  });

  // ---- cartões: play, seletor de arquivo, onda (clique e teclado)
  lista.addEventListener('click', function (e) {
    var c = e.target.closest('.voz'); if (!c) return;
    if (e.target.closest('.play')) { alternar(c); return; }
    var f = e.target.closest('button[data-fonte]'); if (f) { trocarFonte(c, f.dataset.fonte); return; }
    var o = e.target.closest('.onda');
    if (o) {
      var r = o.getBoundingClientRect(), frac = Math.max(0, Math.min(1, (e.clientX - r.left) / (r.width || 1)));
      if (c === atual) { buscar(frac); if (som.paused) tocar(c); } else tocar(c, frac);
    }
  });
  lista.addEventListener('keydown', function (e) {
    var o = e.target.closest && e.target.closest('.onda'); if (!o) return;
    var c = o.closest('.voz'), d = duracao(c) || 10;
    var agora = c !== atual ? c._pos : pendente != null ? pendente :  // antes do metadata vale a posição pendente
      isFinite(som.duration) && som.duration > 0 ? som.currentTime / som.duration : c._pos;
    var passo = Math.min(1, 1 / d), novo;
    switch (e.key) {
      case 'ArrowLeft': case 'ArrowDown': novo = agora - passo; break;
      case 'ArrowRight': case 'ArrowUp': novo = agora + passo; break;
      case 'PageDown': novo = agora - 0.1; break;
      case 'PageUp': novo = agora + 0.1; break;
      case 'Home': novo = 0; break;
      case 'End': novo = 1; break;
      case ' ': case 'Enter': e.preventDefault(); e.stopPropagation(); alternar(c); return;
      default: return;
    }
    e.preventDefault(); e.stopPropagation();
    novo = Math.max(0, Math.min(1, novo));
    if (c === atual) buscar(novo); else { c._pos = novo; pintar(c, novo); }
  });

  // ---- tocador fixo
  tPlay.addEventListener('click', function () { alternar(atual); });
  document.getElementById('t-ant').addEventListener('click', function () { vizinho(-1); });
  document.getElementById('t-prox').addEventListener('click', function () { vizinho(1); });
  tBarra.addEventListener('pointerdown', function () { arrastando = true; });
  tBarra.addEventListener('input', function () { arrastando = true; if (atual) buscar(tBarra.value / 1000); });
  ['change', 'pointerup', 'pointercancel', 'blur'].forEach(function (ev) {
    tBarra.addEventListener(ev, function () { arrastando = false; });
  });

  // ---- teclado: espaço toca/pausa, setas trocam de voz (nunca dentro de campos)
  document.addEventListener('keydown', function (e) {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
    var t = e.target, tag = t && t.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable)) return;
    if (e.key === ' ' || e.key === 'Spacebar') {
      if (tag === 'BUTTON' || tag === 'A' || tag === 'SUMMARY') return;  // o espaço já aciona o botão
      e.preventDefault(); alternar();
    } else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      if (!e.repeat) vizinho(e.key === 'ArrowRight' ? 1 : -1);  // segurar a seta não dispara uma voz por repetição
    }
  });
})();
</script>"""


_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">'
ICONES = {
    "revisao": _SVG + '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M10 9l5 3-5 3z"/></svg>',
    "quadro": _SVG + '<rect x="3" y="4" width="5" height="16" rx="1"/><rect x="10" y="4" width="5" height="10" rx="1"/><rect x="17" y="4" width="4" height="13" rx="1"/></svg>',
    "clientes": _SVG + '<circle cx="9" cy="8" r="3"/><path d="M3 19c0-3 3-5 6-5s6 2 6 5M16 5a3 3 0 010 6M21 19c0-2-1-4-3-4.5"/></svg>',
    "vozes": _SVG + '<path d="M12 3v18M8 7v10M4 10v4M16 7v10M20 10v4"/></svg>',
    "lab": _SVG + '<path d="M9 3h6M10 3v6L5 19a1 1 0 00.9 1.5h12.2A1 1 0 0019 19l-5-10V3M7.5 14h9"/></svg>',
}
# Quadro (kanban) e Revisão fora do menu por decisão do David em 07/12/2026: o que ele quer ver é a tela de cada
# cliente (/painel/c/<cliente>). As páginas seguem em /painel/quadro e /painel/revisao. Para voltar:
# ("/painel/revisao", "revisao", "Revisão") e ("/painel/quadro", "quadro", "Quadro") antes de Clientes.
MENU = (("/painel/clientes", "clientes", "Clientes"), ("/painel/vozes", "vozes", "Vozes"),
        ("/painel/vozes/lab", "lab", "Laboratório"))


def pagina(titulo: str, corpo: str, atual: str = "", css: str = "", js: str = "", status_code: int = 200,
           cabeca: str = "") -> HTMLResponse:
    """atual: caminho do item do menu destacado ('/painel/clientes', '/painel/vozes').
    css/js: extras só desta página (o catálogo de vozes); cabeca: extra no <head> (meta refresh)."""
    itens = "".join(
        '<a href="%s"%s>%s%s</a>' % (href, ' aria-current="page"' if href == atual else "", ICONES[ic], rotulo)
        for href, ic, rotulo in MENU)
    barra = (f'<a class="pular" href="#conteudo">Pular para o conteúdo</a>'
             f'<header class="barra-app"><div class="barra-app-in">'
             f'<a class="app-marca" href="/painel/clientes" aria-label="Cubo Studio, painel interno: início">{SIMBOLO}'
             f'<span class="nome-app">Cubo Studio</span><span class="tag-app">painel</span></a>'
             f'<nav class="menu" aria-label="Painel">{itens}</nav></div></header>')
    return HTMLResponse(f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<meta name="color-scheme" content="light dark">
<title>{_e(titulo)}</title>{cabeca}<style>{CSS}{css}</style></head><body>{barra}
<main><span id="conteudo" tabindex="-1"></span>{corpo}</main>{JS}{JS_ANCORAS}{js}</body></html>""", status_code=status_code)


def cabecalho(titulo: str, sub: str = "", migalhas: tuple[tuple[str, str], ...] = (), extra: str = "",
              selo: str = "") -> str:
    """Linha de contexto de cada tela, logo abaixo do topo da casca: selo, uma linha de contexto e ações à direita.
    O título e o caminho (<cliente> / <tela>) ficam no topo da casca (casca.py); `titulo` e `migalhas` seguem na
    assinatura para não mexer em quem chama. `sub`, `extra` e `selo` são HTML pronto de quem chama."""
    linha = f'<p class="sub">{sub}</p>' if sub else ""
    if not (selo or linha or extra):
        return ""
    return (f'<div class="cabecalho"><div>{selo}{linha}</div>'
            + (f'<div class="atalhos">{extra}</div>' if extra else "") + '</div>')


CSS_LAB = """
.lab-status { min-height:1.5em; color:var(--acento); font-weight:500; position:sticky; top:var(--altura-barra); background:var(--fundo); padding:8px 0; z-index:2; margin:0; }
.lab-status:empty { padding:0; min-height:0; }
#lab > section { margin:16px 0 0; padding:4px 16px 18px; background:var(--cartao); border:1px solid var(--borda); border-radius:var(--raio); }
#lab > section > h2 { margin:14px 0 10px; font-size:17px; }
.lab-abas { display:flex; flex-wrap:wrap; gap:4px; width:fit-content; max-width:100%; margin:12px 0; padding:4px; background:var(--painel); border:1px solid var(--borda); border-radius:12px; }
.lab-abas [role=tab] { min-height:44px; padding:8px 14px; border-radius:8px; border:0; background:none; color:var(--suave); font:inherit; cursor:pointer; }
.lab-abas [aria-selected=true] { background:var(--cartao); color:var(--texto); font-weight:600; box-shadow:var(--sombra); }
.lab-grade { display:grid; grid-template-columns:repeat(auto-fill,minmax(200px,1fr)); gap:12px; margin:10px 0; }
.lab-campo { display:flex; flex-direction:column; gap:4px; }
#lab label { font-size:14px; color:var(--suave); }
#lab input:not([type=checkbox]):not([type=radio]):not([type=range]), #lab select, #lab textarea { width:100%; min-height:44px; padding:8px 10px; border-radius:8px; border:1px solid var(--borda-forte); background:var(--campo); color:var(--texto); font:inherit; }
#lab textarea { min-height:88px; resize:vertical; }
#lab input[type=range] { width:100%; min-height:44px; accent-color:var(--acento); }
.lab-linha { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
.lab-check { display:flex; gap:8px; align-items:center; min-height:44px; }
.lab-botao, .lab-botao-sec, .lab-perigo { min-height:44px; padding:8px 18px; border-radius:10px; font:inherit; font-size:15px; cursor:pointer; }
.lab-botao { background:var(--primaria); color:var(--sobre-primaria); border:1px solid var(--primaria); font-weight:600; }
.lab-botao:hover:not(:disabled) { background:var(--primaria-hover); }
.lab-botao-sec { background:var(--cartao); color:var(--texto); border:1px solid var(--borda-forte); }
.lab-botao-sec:hover:not(:disabled) { background:var(--elevado); }
.lab-perigo { background:var(--perigo-fundo); color:var(--perigo); border:1px solid var(--perigo-borda); }
.lab-botao:disabled, .lab-botao-sec:disabled, .lab-perigo:disabled { opacity:.45; cursor:not-allowed; }
#lab :focus-visible { outline:2px solid var(--acento); outline-offset:2px; }
.lab-variacoes { display:grid; grid-template-columns:repeat(auto-fill,minmax(220px,1fr)); gap:12px; }
.lab-variacao { background:var(--fundo); border:1px solid var(--borda); border-radius:10px; padding:12px; }
.lab-variacao[aria-current=true] { border-color:var(--primaria); box-shadow:0 0 0 1px var(--primaria); }
.lab-historico { list-style:none; padding:0; display:grid; gap:10px; }
.lab-historico li { background:var(--fundo); border:1px solid var(--borda); border-radius:10px; padding:12px; }
#lab fieldset { border:1px solid var(--borda); border-radius:10px; margin:10px 0; }
#lab dialog { background:var(--cartao); color:var(--texto); border:1px solid var(--borda); border-radius:12px; max-width:min(480px,calc(100vw - 32px)); }
#lab dialog::backdrop { background:var(--veu); }
#lab pre { white-space:pre-wrap; word-break:break-word; background:var(--painel); padding:10px; border-radius:8px; max-height:320px; overflow:auto; }
@media (max-width:600px) { .lab-grade, .lab-variacoes { grid-template-columns:1fr; } }
"""


JS_LAB = r"""<script>
(function () {
  var lab = document.getElementById('lab');
  if (!lab || !window.fetch || !window.URLSearchParams) return;
  var csrf = lab.getAttribute('data-csrf');
  var vozes = [], favorita = null, historico = null, apagando = null;
  function $(id) { return document.getElementById(id); }
  function el(tag, attrs, filhos) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { if (attrs[k] !== null && attrs[k] !== undefined) n.setAttribute(k, attrs[k]); });
    (filhos || []).forEach(function (f) { if (f !== null && f !== undefined) n.appendChild(typeof f === 'string' ? document.createTextNode(f) : f); });
    return n;
  }
  function junta() { var r = {}; Array.prototype.forEach.call(arguments, function (o) { Object.keys(o || {}).forEach(function (k) { r[k] = o[k]; }); }); return r; }
  function dizer(t) { $('lab-status').textContent = t; }
  function dono() { return $('lab-dono').value; }
  // "ativa": null vem do motor com desenhista antigo ou voz sem versão válida: mostra "—" (nunca "null")
  function ativaDe(a) { return a || '—'; }
  function respostaJson(r) { return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok || !j.ok) throw new Error(j.mensagem || ('erro ' + r.status)); return j; }); }
  function esperar(ms) { return new Promise(function (ok) { setTimeout(ok, ms); }); }
  // 409 OCUPADO (ou com detalhes.tentar_em_s): tenta de novo com espera crescente, por até ~2 min. Nunca repete se
  // algum job já nasceu (variações): repetir duplicaria; a mensagem diz quantos foram criados.
  function postar(campos, inicio, espera) {
    campos.csrf = csrf; inicio = inicio || Date.now(); espera = espera || 5000;
    return fetch('/painel/vozes/lab/acao', { method: 'POST', credentials: 'same-origin',
      headers: { 'X-Painel': 'fetch', 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams(campos).toString() }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        var det = j.detalhes || {}, criados = (j.jobs || []).length;
        var ocupado = r.status === 409 && (j.codigo === 'OCUPADO' || det.tentar_em_s);
        if (ocupado && !criados && Date.now() - inicio < 120000) {
          dizer('motor ocupado, tentando de novo…');
          return esperar(Math.max(espera, (det.tentar_em_s || 0) * 1000))
            .then(function () { return postar(campos, inicio, Math.min(espera * 2, 30000)); });
        }
        if (!r.ok || !j.ok) {
          var erro = new Error((j.mensagem || ('erro ' + r.status)) + (criados ? ' (' + criados + ' já criado(s))' : ''));
          erro.jobs = j.jobs || [];  // os que nasceram antes da falha: quem chamou acompanha
          throw erro;
        }
        return j;
      });
    });
  }
  function etapa(e) {
    var t = e.estado === 'na_fila' ? 'na fila' : (e.etapa || e.estado);
    if (e.estado === 'rodando' && typeof e.progresso === 'number') t += ' · ' + Math.round(e.progresso * 100) + '%';
    if (e.previsao_inicio) { var d = new Date(e.previsao_inicio); if (!isNaN(d)) t += ' · começa por volta de ' + d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' }); }
    return t;
  }
  function acompanhar(id, cada) {
    return new Promise(function (ok, falha) {
      (function perguntar() {
        fetch('/painel/vozes/lab/job/' + encodeURIComponent(id), { credentials: 'same-origin' })
          .then(function (r) { if (!r.ok) throw new Error('job ' + id + ' não encontrado'); return r.json(); })
          .then(function (e) {
            if (cada) cada(e);
            if (e.estado === 'concluido') return ok(e);
            if (e.estado === 'erro' || e.estado === 'cancelado') return falha(new Error(e.mensagem || e.estado));
            setTimeout(perguntar, 2000);
          }).catch(falha);
      })();
    });
  }
  function job(campos, cada) { return postar(campos).then(function (j) { return acompanhar(j.jobs[0], cada); }); }

  // 1. abas (setas, Home e End trocam; só a aba ativa entra no Tab)
  var abas = Array.prototype.slice.call(lab.querySelectorAll('[role="tab"]'));
  function abrir(aba) {
    abas.forEach(function (a) { var sim = a === aba; a.setAttribute('aria-selected', sim ? 'true' : 'false'); a.tabIndex = sim ? 0 : -1; $(a.getAttribute('aria-controls')).hidden = !sim; });
    $('lab-gerar').disabled = aba.id === 'aba-clonar';
    $('lab-gerar-dica').hidden = aba.id !== 'aba-clonar';
  }
  abas.forEach(function (a, i) {
    a.addEventListener('click', function () { abrir(a); });
    a.addEventListener('keydown', function (ev) {
      var alvo = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: abas.length - 1 }[ev.key];
      if (alvo === undefined) return;
      ev.preventDefault(); var b = abas[(alvo + abas.length) % abas.length]; abrir(b); b.focus();
    });
  });
  function abaAtual() { return abas.filter(function (a) { return a.getAttribute('aria-selected') === 'true'; })[0].id.replace('aba-', ''); }

  // 2. controles
  var texto = $('lab-texto'), vel = $('lab-velocidade');
  try { var salvo = localStorage.getItem('lab.texto'); if (salvo) texto.value = salvo; } catch (e) {}
  texto.addEventListener('change', function () { try { localStorage.setItem('lab.texto', texto.value); } catch (e) {} });
  function avisarTexto() { $('lab-texto-aviso').hidden = texto.value.length <= 200; }
  texto.addEventListener('input', avisarTexto); avisarTexto();
  vel.addEventListener('input', function () { vel.setAttribute('data-mexeu', '1'); $('lab-velocidade-valor').textContent = Number(vel.value).toFixed(2).replace('.', ','); });
  $('lab-sortear').addEventListener('click', function () { $('lab-semente').value = Math.floor(Math.random() * 1000000); });
  function comuns() {
    var c = { texto: texto.value, semente: $('lab-semente').value, idioma: $('lab-idioma').value, normalizar: $('lab-normalizar').checked ? '1' : '0', cliente: dono() };
    if (vel.getAttribute('data-mexeu')) c.velocidade = vel.value;
    return c;
  }
  function desenho() { return { genero: $('lab-genero').value, idade: $('lab-idade').value, tom: $('lab-tom').value, sussurro: $('lab-sussurro').checked ? '1' : '0', sotaque: $('lab-sotaque').checked ? '1' : '0' }; }
  function voicebox() { return { modelo: $('lab-modelo').value, tamanho_modelo: $('lab-tamanho').value, instrucao: $('lab-instrucao').value }; }

  // vozes do dono escolhido (listar-vozes): voz existente, alvo da versão e voz do roteiro
  function vozPorNome(nome) { return vozes.filter(function (v) { return v.nome === nome; })[0]; }
  function preencher(sel, lista, vazio) {
    sel.textContent = '';
    if (vazio) sel.appendChild(el('option', { value: '' }, [vazio]));
    lista.forEach(function (v) { sel.appendChild(el('option', { value: v.nome }, [v.nome + (v.tipo === 'omnivoice' ? ' · ' + (v.origem || 'omnivoice') + ' · ' + ativaDe(v.ativa) : ' · Voicebox')])); });
  }
  function carregarVozes() {
    dizer('carregando as vozes…');
    return job({ acao: 'listar', cliente: dono() }).then(function (e) {
      vozes = (e.resultado && e.resultado.vozes) || [];
      var meu = dono() || 'compartilhadas';
      preencher($('lab-voz'), vozes, 'escolha uma voz');
      preencher($('lab-roteiro-voz'), vozes, null);
      preencher($('lab-alvo'), vozes.filter(function (v) { return v.tipo === 'omnivoice' && (v.cliente || 'compartilhadas') === meu; }), null);
      dizer(vozes.length + ' vozes para ' + meu + (e.resultado && e.resultado.aviso ? ' · ' + e.resultado.aviso : ''));
    }).catch(function (err) { dizer('não deu para listar as vozes: ' + err.message); });
  }
  $('lab-dono').addEventListener('change', function () { limparHistorico(); carregarVozes(); });
  $('lab-voz').addEventListener('change', function () {
    var v = vozPorNome($('lab-voz').value);
    $('lab-voicebox').hidden = !v || v.tipo === 'omnivoice';
    if (v && v.tipo === 'omnivoice') abrirHistorico(v.nome); else limparHistorico();
  });

  // 3. gerar até 4 variações
  function cartao(titulo) {
    var c = el('article', { class: 'lab-variacao', 'aria-label': titulo }, [el('h3', {}, [titulo]), el('p', { class: 'sub' }, ['na fila…'])]);
    $('lab-variacoes-grade').appendChild(c); return c;
  }
  function falado(res) {
    if (!res || !res.texto_falado) return null;
    var trocas = (res.substituicoes || []).map(function (s) { return el('li', {}, [s.termo + ' → ' + s.falado]); });
    return el('details', {}, [el('summary', {}, ['texto falado']), el('pre', {}, [res.texto_falado]), trocas.length ? el('ul', {}, trocas) : null]);
  }
  function escolher(c, dados) {
    favorita = dados;
    Array.prototype.forEach.call($('lab-variacoes-grade').children, function (x) { x.removeAttribute('aria-current'); var b = x.querySelector('button'); if (b) b.setAttribute('aria-pressed', 'false'); });
    c.setAttribute('aria-current', 'true'); c.querySelector('button').setAttribute('aria-pressed', 'true');
    $('lab-favorita').textContent = 'Favorita: ' + dados.rotulo;
  }
  function preencherCartao(c, audio, semente, extra, dados) {
    var titulo = c.getAttribute('aria-label');
    c.textContent = '';
    c.appendChild(el('h3', {}, [titulo]));
    c.appendChild(el('audio', { controls: '', preload: 'none', src: audio.url, 'aria-label': 'Ouvir ' + titulo }));
    c.appendChild(el('p', { class: 'sub' }, ['semente ' + semente]));
    if (extra) c.appendChild(extra);
    var b = el('button', { type: 'button', class: 'lab-botao-sec', 'aria-pressed': 'false' }, ['esta é a favorita']);
    b.addEventListener('click', function () { escolher(c, dados); });
    c.appendChild(b);
  }
  $('lab-gerar').addEventListener('click', function () {
    var n = Number($('lab-variacoes').value);
    $('lab-variacoes-grade').textContent = ''; favorita = null; $('lab-favorita').textContent = 'Nenhuma favorita escolhida.';
    if (abaAtual() === 'desenhar') {
      var d = desenho(), campos = junta(comuns(), d, { acao: 'desenhar', variacoes: n }), espera = cartao('Desenho');
      postar(campos).then(function (j) { return acompanhar(j.jobs[0], function (e) { espera.lastChild.textContent = etapa(e); }); }).then(function (e) {
        $('lab-variacoes-grade').textContent = '';
        var previas = (e.resultado && e.resultado.previas) || [];
        previas.forEach(function (p, i) {
          var audio = e.audios.filter(function (a) { return a.arquivo === p.arquivo; })[0]; if (!audio) return;
          preencherCartao(cartao('Variação ' + (i + 1)), audio, p.semente, null,
            junta(d, { tipo: 'desenho', semente: p.semente, texto: campos.texto, rotulo: 'variação ' + (i + 1) + ' (semente ' + p.semente + ')' }));
        });
        dizer(previas.length + ' variação(ões) prontas');
      }).catch(function (err) { espera.lastChild.textContent = 'erro: ' + err.message; dizer('não deu para desenhar: ' + err.message); });
      return;
    }
    var v = vozPorNome($('lab-voz').value);
    if (!v) { dizer('escolha uma voz em "Partir de uma voz"'); return; }
    var base = junta(comuns(), v.tipo === 'omnivoice' ? {} : voicebox(), { acao: 'falar', voz: v.nome, versao: $('lab-versao').value, variacoes: n });
    function mostrarFalas(ids) {
      ids.forEach(function (id, i) {
        var semente = Number(base.semente || 0) + i, c = cartao('Variação ' + (i + 1));
        acompanhar(id, function (e) { c.lastChild.textContent = etapa(e); }).then(function (e) {
          var audio = e.audios[0]; if (!audio) throw new Error('sem áudio');
          preencherCartao(c, audio, semente, falado(e.resultado), { tipo: 'fala', voz: v.nome,
            amostra: 'trabalho/' + id + '/saida/' + audio.arquivo,
            transcricao: (e.resultado && (e.resultado.texto_falado || e.resultado.texto)) || base.texto,
            rotulo: 'variação ' + (i + 1) + ' (semente ' + semente + ')' });
        }).catch(function (err) { c.lastChild.textContent = 'erro: ' + err.message; });
      });
    }
    postar(base).then(function (j) {
      dizer(j.jobs.length + ' fala(s) pedidas');
      mostrarFalas(j.jobs);
    }).catch(function (err) {
      dizer('não deu para gerar: ' + err.message);
      if (err.jobs && err.jobs.length) mostrarFalas(err.jobs);  // as variações que nasceram seguem até o fim
    });
  });

  // 4. salvar a favorita
  function modo() { return lab.querySelector('input[name="lab-modo"]:checked').value; }
  Array.prototype.forEach.call(lab.querySelectorAll('input[name="lab-modo"]'), function (r) {
    r.addEventListener('change', function () { $('lab-modo-versao').hidden = modo() !== 'versao'; $('lab-modo-nova').hidden = modo() !== 'nova'; });
  });
  function salvar(extra) {
    var campos = junta({ acao: 'salvar', modo: modo(), nota: $('lab-nota').value, cliente: dono(), idioma: $('lab-idioma').value,
                         consentimento: $('lab-consentimento').checked ? '1' : '' }, extra);
    if (vel.getAttribute('data-mexeu')) campos.velocidade = vel.value;
    if (campos.modo === 'versao') {
      campos.versao_de = $('lab-alvo').value; campos.ativar = $('lab-ativar').checked ? '1' : '0';
      if (!campos.versao_de) return dizer('escolha a voz que ganha a versão (só as do dono escolhido)');
    } else {
      campos.nome = $('lab-nome').value.trim(); campos.dono_novo = $('lab-dono-novo').value;
      if (!campos.nome) return dizer('dê um nome à voz nova');
    }
    dizer('salvando…');
    job(campos, function (e) { dizer('salvando: ' + etapa(e)); }).then(function (e) {
      var r = e.resultado || {}, voz = r.voz || r;
      dizer('salvo: ' + (voz.nome || '') + (voz.versao ? ' ' + voz.versao : '') + (voz.ativa ? ' (ativa: ' + voz.ativa + ')' : '')
            + (r.aviso ? ' · atenção: ' + r.aviso : ''));
      return carregarVozes().then(function () { if (voz.nome && modo() === 'versao') abrirHistorico(voz.nome); });
    }).catch(function (err) { dizer('não deu para salvar: ' + err.message); });
  }
  function clonarDoArquivo() {
    var arq = $('lab-amostra').files[0];
    if (!arq) return dizer('escolha o áudio para clonar');
    if (!$('lab-consentimento').checked) return dizer('marque a caixa de consentimento para clonar');
    dizer('enviando o áudio…');
    fetch('/painel/vozes/lab/amostra?nome=' + encodeURIComponent(arq.name), { method: 'POST', credentials: 'same-origin',
      headers: { 'X-Painel': 'fetch', 'X-CSRF': csrf, 'Content-Type': 'application/octet-stream' }, body: arq })
      .then(respostaJson)
      .then(function (j) { salvar({ origem: 'amostra', amostra: j.entrada, transcricao: $('lab-transcricao').value }); })
      .catch(function (err) { dizer('não deu para enviar o áudio: ' + err.message); });
  }
  $('lab-salvar').addEventListener('click', function () {
    if (abaAtual() === 'clonar') return clonarDoArquivo();
    if (!favorita) return dizer('escolha a variação favorita primeiro');
    if (favorita.tipo === 'desenho') {
      return salvar({ origem: 'desenho', genero: favorita.genero, idade: favorita.idade, tom: favorita.tom,
                      sussurro: favorita.sussurro, sotaque: favorita.sotaque, semente: favorita.semente, texto: favorita.texto });
    }
    if (!$('lab-consentimento').checked) return dizer('salvar uma fala como voz é clonar: marque a caixa de consentimento');
    salvar({ origem: 'previa', amostra: favorita.amostra, transcricao: favorita.transcricao, derivada_de: favorita.voz });
  });

  // 5. histórico: ativar, renomear, apagar (com o nome digitado)
  function limparHistorico() {
    historico = null; $('lab-historico').hidden = true; $('lab-historico-vazio').hidden = false;
    var s = $('lab-versao'); s.textContent = ''; s.appendChild(el('option', { value: '' }, ['a ativa']));
  }
  // o dono vem da própria voz (a lista mistura as do cliente e as compartilhadas); compartilhadas = sem cliente
  function donoDoGrupo(g) { return g && g !== 'compartilhadas' ? g : ''; }
  function donoDa(nome) { var v = vozPorNome(nome); return donoDoGrupo(v && v.cliente); }
  function abrirHistorico(nome) {
    return job({ acao: 'gerenciar', operacao: 'listar_versoes', voz: nome, cliente: donoDa(nome) })
      .then(function (e) { historico = e.resultado; desenharHistorico(); })
      .catch(function (err) { dizer('não deu para ler o histórico: ' + err.message); });
  }
  function quando(iso) { var d = new Date(iso); return isNaN(d) ? '' : d.toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' }); }
  function desenharHistorico() {
    var h = historico, partes = String(h.voz_id || '').split('/'), lista = $('lab-historico-lista'), sel = $('lab-versao');
    $('lab-historico-vazio').hidden = true; $('lab-historico').hidden = false;
    $('lab-historico-nome').textContent = h.nome + ' · ativa: ' + ativaDe(h.ativa);
    lista.textContent = ''; sel.textContent = '';
    sel.appendChild(el('option', { value: '' }, ['a ativa (' + ativaDe(h.ativa) + ')']));
    (h.versoes || []).forEach(function (v) {
      sel.appendChild(el('option', { value: v.versao }, [v.versao]));
      var params = [v.origem, v.atributos, (v.semente !== null && v.semente !== undefined) ? 'semente ' + v.semente : null,
                    v.velocidade ? 'velocidade ' + String(v.velocidade).replace('.', ',') : null, v.nota].filter(Boolean).join(' · ');
      var ativar = el('button', { type: 'button', class: 'lab-botao-sec' }, ['ativar']);
      ativar.disabled = !!v.ativa;
      ativar.addEventListener('click', function () { gerenciar('ativar', { versao: v.versao }); });
      var apagar = el('button', { type: 'button', class: 'lab-perigo' }, ['apagar versão']);
      apagar.disabled = !!v.ativa || h.versoes.length < 2;
      apagar.addEventListener('click', function () { pedirApagar(v.versao); });
      lista.appendChild(el('li', {}, [
        el('strong', {}, [v.versao + (v.ativa ? ' · ativa' : '')]), ' ', el('span', { class: 'sub' }, [quando(v.criada_em)]),
        el('audio', { controls: '', preload: 'none', 'aria-label': 'Ouvir ' + h.nome + ' ' + v.versao,
          src: '/painel/voz/' + encodeURIComponent(partes[0]) + '/' + encodeURIComponent(partes[1]) + '/versao/' + encodeURIComponent(v.versao) + '.wav' }),
        el('p', { class: 'sub' }, [params || 'sem parâmetros guardados']),
        el('div', { class: 'lab-linha' }, [ativar, apagar])]));
    });
  }
  function gerenciar(operacao, extra) {
    dizer(operacao.replace('_', ' ') + '…');
    var grupo = donoDoGrupo(String(historico.voz_id || '').split('/')[0]);
    return job(junta({ acao: 'gerenciar', operacao: operacao, voz: historico.nome, cliente: grupo }, extra)).then(function (e) {
      historico = e.resultado; desenharHistorico(); dizer('pronto: ' + operacao.replace('_', ' '));
      carregarVozes();
    }).catch(function (err) { dizer('não deu: ' + err.message); });
  }
  $('lab-renomear').addEventListener('submit', function (ev) {
    ev.preventDefault(); var novo = $('lab-novo-nome').value.trim(); if (novo && historico) gerenciar('renomear', { novo_nome: novo });
  });
  var dlg = $('lab-apagar');
  function pedirApagar(versao) {
    apagando = versao; $('lab-apagar-versao').textContent = versao; $('lab-apagar-voz').textContent = historico.nome; $('lab-apagar-nome').value = '';
    if (dlg.showModal) dlg.showModal(); else dizer('este navegador não abre a confirmação; use outro para apagar');
  }
  dlg.addEventListener('close', function () {
    if (dlg.returnValue === 'apagar' && apagando) gerenciar('apagar_versao', { versao: apagando, confirmacao: $('lab-apagar-nome').value });
    apagando = null;
  });

  // 6. testar roteiro (.txt/.md lidos aqui; Markdown limpo no servidor)
  var roteiro = $('lab-roteiro');
  function contar() { $('lab-roteiro-conta').textContent = roteiro.value.length.toLocaleString('pt-BR'); }
  roteiro.addEventListener('input', contar);
  $('lab-roteiro-arquivo').addEventListener('change', function () {
    var arq = this.files[0]; if (!arq) return;
    if (!/\.(txt|md)$/i.test(arq.name)) { dizer('use um arquivo .txt ou .md'); return; }
    var leitor = new FileReader();
    leitor.onload = function () {
      var t = String(leitor.result || '');
      if (t.length > 50000) dizer('o arquivo tem ' + t.length.toLocaleString('pt-BR') + ' caracteres; ficaram os primeiros 50.000');
      roteiro.value = t.slice(0, 50000); $('lab-roteiro-md').checked = /\.md$/i.test(arq.name); contar();
    };
    leitor.readAsText(arq, 'utf-8');
  });
  $('lab-narrar').addEventListener('click', function () {
    var v = vozPorNome($('lab-roteiro-voz').value);
    if (!v) return dizer('escolha a voz do roteiro');
    if (!roteiro.value.trim()) return dizer('cole ou suba um roteiro');
    var campos = junta(comuns(), v.tipo === 'omnivoice' ? {} : voicebox(), { acao: 'roteiro', voz: v.nome,
      versao: $('lab-roteiro-versao').value.trim(), texto: roteiro.value, md: $('lab-roteiro-md').checked ? '1' : '',
      formato: $('lab-roteiro-formato').value });
    var saida = $('lab-roteiro-resultado'); saida.textContent = 'enviando…';
    job(campos, function (e) { saida.textContent = 'narrando: ' + etapa(e); }).then(function (e) {
      var a = e.audios[0]; if (!a) throw new Error('sem áudio');
      saida.textContent = '';
      saida.appendChild(el('audio', { controls: '', src: a.url, 'aria-label': 'Ouvir o roteiro narrado' }));
      saida.appendChild(el('p', {}, [el('a', { href: a.url + '?baixar=1', download: a.arquivo }, ['baixar ' + a.arquivo])]));
      var f = falado(e.resultado); if (f) { f.open = true; saida.appendChild(f); }
      dizer('roteiro narrado');
    }).catch(function (err) { saida.textContent = 'erro: ' + err.message; });
  });

  contar();
  carregarVozes();
})();
</script>"""
