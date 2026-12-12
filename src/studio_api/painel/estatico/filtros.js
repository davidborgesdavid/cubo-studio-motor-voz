// Filtros que trocam a URL e recarregam só um pedaço da página (o resto, inclusive o player, continua).
// Marcação: <div data-filtros="ALVO"> com links e/ou um <form method="get">; ALVO é o id do elemento a trocar
// (a tabela). A página nova vem inteira do servidor; daqui saem só o alvo e o próprio bloco de filtros.
// Sem JS (ou se o pedido falhar), é navegação comum.
(function () {
  'use strict';
  if (!document.querySelector('[data-filtros]') || !window.fetch || !window.DOMParser) return;

  function mesmaOrigem(url) {
    try { return new URL(url, location.href).origin === location.origin; } catch (e) { return false; }
  }

  function trocar(url, empurrar) {
    var raiz = document.documentElement;
    raiz.setAttribute('aria-busy', 'true');
    return fetch(url, {credentials: 'same-origin', headers: {'X-Painel': 'filtros'}})
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.text(); })
      .then(function (html) {
        var novo = new DOMParser().parseFromString(html, 'text/html');
        Array.prototype.forEach.call(document.querySelectorAll('[data-filtros]'), function (bloco) {
          var alvo = bloco.getAttribute('data-filtros');
          var velho = document.getElementById(alvo), veio = novo.getElementById(alvo);
          if (velho && veio) velho.replaceWith(document.importNode(veio, true));
          var outro = Array.prototype.find.call(novo.querySelectorAll('[data-filtros]'), function (b) {
            return b.getAttribute('data-filtros') === alvo;
          });
          if (outro) bloco.replaceWith(document.importNode(outro, true));
        });
        if (empurrar) history.pushState({filtros: true}, '', url);
      })
      .catch(function () { location.href = url; })
      .then(function () { raiz.removeAttribute('aria-busy'); });
  }

  function urlDoFormulario(f) {
    var url = new URL(f.getAttribute('action') || location.href, location.href);
    url.search = new URLSearchParams(new FormData(f)).toString();
    return url.toString();
  }

  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('[data-filtros] a[href]');
    if (!a || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    if (!mesmaOrigem(a.href)) return;
    e.preventDefault();
    trocar(a.href, true);
  });
  document.addEventListener('change', function (e) {
    var f = e.target.closest && e.target.closest('[data-filtros] form');
    if (!f || (f.getAttribute('method') || 'get').toLowerCase() !== 'get') return;
    trocar(urlDoFormulario(f), true);
  });
  document.addEventListener('submit', function (e) {
    var f = e.target.closest && e.target.closest('[data-filtros] form');
    if (!f || (f.getAttribute('method') || 'get').toLowerCase() !== 'get') return;
    e.preventDefault();
    trocar(urlDoFormulario(f), true);
  });
  // voltar/avançar do navegador refaz o pedaço daquela URL
  history.replaceState({filtros: true}, '', location.href);
  window.addEventListener('popstate', function (e) {
    if (e.state && e.state.filtros) trocar(location.href, false);
  });
})();
