// Fila e motores: a cada data-atualiza-s segundos pede a própria página e troca só as seções (section.motores-secao,
// casadas pelo aria-labelledby). Sem recarregar a página: o player continua tocando. Pausa enquanto o player toca,
// com a paleta ou o seletor de cliente abertos e com a aba escondida; a seção onde está o foco não é trocada
// (nada de roubar o foco). A rolagem horizontal das tabelas é mantida.
(function () {
  'use strict';
  var raiz = document.querySelector('[data-atualiza-s]');
  if (!raiz || !window.fetch || !window.DOMParser) return;
  var passo = Math.max(5, Number(raiz.getAttribute('data-atualiza-s')) || 15) * 1000;
  var buscando = false;

  function pausado() {
    if (document.hidden) return true;
    if (window.studioPlayer && window.studioPlayer.tocando()) return true;
    var paleta = document.querySelector('#casca-paleta');
    if (paleta && !paleta.hidden) return true;
    return !!document.querySelector('.casca-seletor[open]');
  }

  function trocar(doc) {
    var novas = {};
    Array.prototype.forEach.call(doc.querySelectorAll('section.motores-secao'), function (s) {
      novas[s.getAttribute('aria-labelledby')] = s;
    });
    Array.prototype.forEach.call(raiz.querySelectorAll('section.motores-secao'), function (velha) {
      var nova = novas[velha.getAttribute('aria-labelledby')];
      if (!nova || velha.contains(document.activeElement)) return;
      var rolagem = velha.querySelector('.tabela-rolar');
      var x = rolagem ? rolagem.scrollLeft : 0;
      var adotada = document.importNode(nova, true);
      velha.replaceWith(adotada);
      var rolar = adotada.querySelector('.tabela-rolar');
      if (rolar && x) rolar.scrollLeft = x;
    });
  }

  function atualizar() {
    if (buscando || pausado()) { setTimeout(atualizar, passo); return; }
    buscando = true;
    fetch(location.href, {credentials: 'same-origin', headers: {'Accept': 'text/html'}})
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.text(); })
      .then(function (html) {
        if (!pausado()) trocar(new DOMParser().parseFromString(html, 'text/html'));
      })
      .catch(function () { /* sem rede ou senha expirada: tenta de novo no próximo passo */ })
      .then(function () { buscando = false; setTimeout(atualizar, passo); });
  }

  setTimeout(atualizar, passo);
})();
