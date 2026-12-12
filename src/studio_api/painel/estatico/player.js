// Player fixo do estúdio: toca qualquer áudio do painel e continua tocando enquanto se mexe na mesma página.
// window.studioPlayer.tocar({url, titulo, sub}); qualquer elemento com data-tocar-url (e data-tocar-titulo,
// data-tocar-sub) toca ao clicar. Só endereços do próprio painel (/painel/...). A onda sai do próprio áudio
// (Web Audio), até 30 MB; sem ela, barras baixas.
(function () {
  'use strict';
  var caixa = document.getElementById('casca-player');
  if (!caixa) return;
  var som = document.getElementById('casca-audio'), botao = document.getElementById('casca-pl-botao');
  var titulo = document.getElementById('casca-pl-titulo'), sub = document.getElementById('casca-pl-sub');
  var tempo = document.getElementById('casca-pl-t'), total = document.getElementById('casca-pl-d');
  var onda = document.getElementById('casca-pl-onda'), fechar = document.getElementById('casca-pl-fechar');
  var picos = null, pedidoOnda = 0;
  var MAX_ONDA = 30 * 1024 * 1024, BARRAS = 200;

  function fmt(s) {
    s = Math.max(0, Math.floor(isFinite(s) ? s : 0));
    return Math.floor(s / 60) + ':' + ('0' + s % 60).slice(-2);
  }
  function cor(nome) { return getComputedStyle(document.documentElement).getPropertyValue(nome).trim(); }

  function desenhar() {
    var r = onda.getBoundingClientRect();
    var prog = som.duration ? som.currentTime / som.duration : 0;
    onda.setAttribute('aria-valuenow', String(Math.round(prog * 100)));
    onda.setAttribute('aria-valuetext', fmt(som.currentTime) + ' de ' + fmt(som.duration));
    tempo.textContent = fmt(som.currentTime);
    total.textContent = fmt(som.duration);
    if (!r.width) return;   // celular: a faixa da onda fica escondida
    var dpr = window.devicePixelRatio || 1, w = Math.round(r.width * dpr), h = Math.round(r.height * dpr);
    if (onda.width !== w || onda.height !== h) { onda.width = w; onda.height = h; }
    var x = onda.getContext('2d');
    x.clearRect(0, 0, w, h);
    var passo = 4 * dpr, n = Math.max(1, Math.floor(w / passo)), fora = cor('--onda'), dentro = cor('--acento');
    for (var i = 0; i < n; i++) {
      var a = picos ? picos[Math.floor(i / n * picos.length)] : 0.08;
      var alto = Math.max(2 * dpr, a * h * 0.92);
      x.fillStyle = i / n < prog ? dentro : fora;
      x.fillRect(i * passo, (h - alto) / 2, 2 * dpr, alto);
    }
  }

  function carregarOnda(url) {
    var n = ++pedidoOnda;
    picos = null;
    desenhar();
    var Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx || !window.fetch) return;
    fetch(url, {credentials: 'same-origin'}).then(function (r) {
      var tam = Number(r.headers.get('content-length')) || 0;
      if (!r.ok || tam > MAX_ONDA) throw new Error('sem onda');
      return r.arrayBuffer();
    }).then(function (buf) {
      var ctx = new Ctx();
      return new Promise(function (ok, erro) { ctx.decodeAudioData(buf, ok, erro); })
        .then(function (audio) { if (ctx.close) ctx.close(); return audio; });
    }).then(function (audio) {
      if (n !== pedidoOnda) return;
      var dados = audio.getChannelData(0), bloco = Math.max(1, Math.floor(dados.length / BARRAS)), p = [], maior = 0;
      for (var i = 0; i < BARRAS; i++) {
        var m = 0, fim = Math.min(dados.length, (i + 1) * bloco);
        for (var j = i * bloco; j < fim; j += 16) { var v = Math.abs(dados[j]); if (v > m) m = v; }
        p.push(m);
        if (m > maior) maior = m;
      }
      picos = p.map(function (v) { return maior ? Math.max(0.06, v / maior) : 0.06; });
      desenhar();
    }).catch(function () { /* sem onda: barras baixas */ });
  }

  function icone(nome) {
    botao.querySelector('use').setAttribute('href', '#ci-' + nome);
    botao.setAttribute('aria-label', nome === 'pause' ? 'Pausar' : 'Tocar');
  }

  function tocar(o) {
    if (!o || typeof o.url !== 'string' || !/^\/painel\//.test(o.url)) return;
    if (som.getAttribute('src') !== o.url) {
      som.src = o.url;
      carregarOnda(o.url);
    }
    titulo.textContent = o.titulo || 'Áudio';
    sub.textContent = o.sub || '';
    caixa.hidden = false;
    document.body.classList.add('casca-com-player');
    var p = som.play();
    if (p && p.catch) p.catch(function () { icone('play'); });
  }

  botao.addEventListener('click', function () {
    if (som.paused) { var p = som.play(); if (p && p.catch) p.catch(function () { icone('play'); }); }
    else som.pause();
  });
  som.addEventListener('play', function () { icone('pause'); });
  som.addEventListener('pause', function () { icone('play'); });
  som.addEventListener('ended', function () { icone('play'); desenhar(); });
  som.addEventListener('timeupdate', desenhar);
  som.addEventListener('loadedmetadata', desenhar);
  som.addEventListener('error', function () { sub.textContent = 'não carregou: toque de novo'; icone('play'); });
  fechar.addEventListener('click', function () {
    som.pause();
    caixa.hidden = true;
    document.body.classList.remove('casca-com-player');
  });

  function irPara(frac) {
    if (som.duration) som.currentTime = Math.min(som.duration, Math.max(0, frac * som.duration));
  }
  onda.addEventListener('click', function (e) {
    var r = onda.getBoundingClientRect();
    if (r.width) irPara((e.clientX - r.left) / r.width);
  });
  onda.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      if (som.duration) {
        som.currentTime = Math.min(som.duration, Math.max(0, som.currentTime + (e.key === 'ArrowRight' ? 5 : -5)));
      }
    } else if (e.key === 'Home') { e.preventDefault(); irPara(0); }
    else if (e.key === 'End') { e.preventDefault(); irPara(0.999); }
  });

  document.addEventListener('click', function (e) {
    var el = e.target.closest && e.target.closest('[data-tocar-url]');
    if (!el) return;
    e.preventDefault();
    tocar({url: el.getAttribute('data-tocar-url'),
           titulo: el.getAttribute('data-tocar-titulo') || el.textContent.trim(),
           sub: el.getAttribute('data-tocar-sub') || ''});
  });

  var rz;
  window.addEventListener('resize', function () { clearTimeout(rz); rz = setTimeout(desenhar, 150); });
  window.studioPlayer = {tocar: tocar, parar: function () { som.pause(); },
                         tocando: function () { return !som.paused && !som.ended; }};
})();
