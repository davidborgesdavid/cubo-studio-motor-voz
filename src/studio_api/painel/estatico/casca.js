// Casca do estúdio: gaveta do menu no celular, seletor de cliente (<details>) e a paleta de busca (Ctrl+K ou /).
// A busca pergunta a /painel/busca?q= e mostra até 14 itens agrupados. Cada item: {grupo, titulo, sub, url} e,
// opcionais, "cliente" (trocar o cliente ativo pelo formulário do seletor) e "tocar" (áudio para o player).
(function () {
  'use strict';
  var $ = function (s) { return document.querySelector(s); };

  // ---- gaveta (abaixo de 760 px o trilho vira gaveta, aberta pelo ícone do topo ou pelo "Mais")
  var trilho = $('#casca-trilho'), veuMenu = $('#casca-veu-menu');
  var abridores = [$('#casca-abre-menu'), $('#casca-mais')].filter(Boolean), quemAbriu = null;
  var celular = window.matchMedia('(max-width:760px)');
  function gavetaAberta() { return !!trilho && trilho.classList.contains('aberto'); }
  // semFoco: fechar sem mexer no foco (a tela passou de 760 px e o trilho voltou a ser coluna)
  function menu(aberto, semFoco) {
    if (!trilho) return;
    trilho.classList.toggle('aberto', aberto);
    if (veuMenu) veuMenu.hidden = !aberto;
    abridores.forEach(function (b) { b.setAttribute('aria-expanded', String(aberto)); });
    if (aberto) {
      quemAbriu = document.activeElement;
      var primeiro = trilho.querySelector('a, summary, button');
      if (primeiro) primeiro.focus();
    } else if (!semFoco && quemAbriu && quemAbriu.focus) {
      quemAbriu.focus();
    }
  }
  abridores.forEach(function (b) {
    b.addEventListener('click', function () { menu(!gavetaAberta()); });
  });
  if (veuMenu) veuMenu.addEventListener('click', function () { menu(false); });
  function telaMudou(e) { if (!e.matches && gavetaAberta()) menu(false, true); }
  if (celular.addEventListener) celular.addEventListener('change', telaMudou);
  else if (celular.addListener) celular.addListener(telaMudou);   // Safari antigo

  // com a gaveta aberta, o Tab gira só dentro do trilho (do último volta ao primeiro e vice-versa)
  function prenderTab(e) {
    var focaveis = Array.prototype.filter.call(
      trilho.querySelectorAll('a[href], button:not([disabled]), summary, input:not([disabled]), [tabindex]:not([tabindex="-1"])'),
      function (el) { return el.offsetParent !== null || el === document.activeElement; });
    if (!focaveis.length) { e.preventDefault(); return; }
    var primeiro = focaveis[0], ultimo = focaveis[focaveis.length - 1], atual = document.activeElement;
    if (!trilho.contains(atual)) { e.preventDefault(); primeiro.focus(); }
    else if (e.shiftKey && atual === primeiro) { e.preventDefault(); ultimo.focus(); }
    else if (!e.shiftKey && atual === ultimo) { e.preventDefault(); primeiro.focus(); }
  }

  // ---- seletor de cliente: <details> funciona sem JS; aqui só fecha ao clicar fora
  var seletor = $('.casca-seletor');
  document.addEventListener('click', function (e) {
    if (seletor && seletor.open && !seletor.contains(e.target)) seletor.open = false;
  });
  function abrirSeletor() {
    if (!seletor) return;
    if (celular.matches) menu(true);
    seletor.open = true;
    seletor.querySelector('summary').focus();
  }

  // ---- paleta
  var paleta = $('#casca-paleta'), entrada = $('#casca-pq'), res = $('#casca-pres');
  var itens = [], sel = 0, pedido = 0, espera = null, antes = null;

  function desenhar() {
    res.textContent = '';
    if (!itens.length) {
      var nada = document.createElement('p');
      nada.className = 'casca-nada';
      nada.textContent = 'Nada encontrado. Tente o nome de uma tela, de um cliente ou de uma voz.';
      res.appendChild(nada);
      entrada.removeAttribute('aria-activedescendant');
      return;
    }
    var grupo = '';
    itens.forEach(function (it, k) {
      if (it.grupo !== grupo) {
        grupo = it.grupo;
        var g = document.createElement('div');
        g.className = 'casca-grp';
        g.setAttribute('role', 'presentation');
        g.textContent = grupo;
        res.appendChild(g);
      }
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'casca-op';
      b.id = 'casca-op-' + k;
      b.setAttribute('role', 'option');
      b.setAttribute('aria-selected', String(k === sel));
      b.setAttribute('data-k', String(k));
      var t = document.createElement('span');
      t.textContent = it.titulo;
      b.appendChild(t);
      if (it.sub) {
        var s = document.createElement('span');
        s.className = 'casca-sub';
        s.textContent = it.sub;
        b.appendChild(s);
      }
      res.appendChild(b);
    });
    entrada.setAttribute('aria-activedescendant', 'casca-op-' + sel);
  }

  function buscar() {
    var n = ++pedido;
    fetch('/painel/busca?q=' + encodeURIComponent(entrada.value.trim()),
          {credentials: 'same-origin', headers: {'Accept': 'application/json'}})
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(function (d) {
        if (n !== pedido) return;
        itens = (d.itens || []).slice(0, 14);
        sel = 0;
        desenhar();
      })
      .catch(function () {
        if (n !== pedido) return;
        itens = [];
        res.textContent = 'A busca não respondeu; tente de novo.';
      });
  }

  function abrir() {
    if (!paleta) return;
    antes = document.activeElement;
    paleta.hidden = false;
    entrada.value = '';
    buscar();
    entrada.focus();
  }
  function fechar() {
    paleta.hidden = true;
    if (antes && antes.focus) antes.focus();
  }

  function escolher(k) {
    var it = itens[k];
    if (!it) return;
    fechar();
    if (it.cliente) {
      var f = $('#casca-form-cliente');
      if (f) {
        // um campo oculto só, reaproveitado (voltar pelo histórico e escolher de novo não acumula campos)
        var campo = f.querySelector('input[name=cliente][type=hidden]');
        if (!campo) {
          campo = document.createElement('input');
          campo.type = 'hidden';
          campo.name = 'cliente';
          f.appendChild(campo);
        }
        campo.value = it.cliente;
        f.submit();
        return;
      }
    }
    if (it.tocar && window.studioPlayer) {
      window.studioPlayer.tocar({url: it.tocar, titulo: it.titulo, sub: it.sub || ''});
      return;
    }
    if (it.url) location.href = it.url;
  }

  if (paleta) {
    entrada.addEventListener('input', function () { clearTimeout(espera); espera = setTimeout(buscar, 120); });
    entrada.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        if (!itens.length) return;
        sel = (sel + (e.key === 'ArrowDown' ? 1 : itens.length - 1)) % itens.length;
        desenhar();
        var o = document.getElementById('casca-op-' + sel);
        if (o) o.scrollIntoView({block: 'nearest'});
      } else if (e.key === 'Enter') {
        e.preventDefault();
        escolher(sel);
      }
    });
    res.addEventListener('click', function (e) {
      var b = e.target.closest('.casca-op');
      if (b) escolher(Number(b.getAttribute('data-k')));
    });
    paleta.addEventListener('click', function (e) { if (e.target === paleta) fechar(); });
  }

  document.addEventListener('click', function (e) {
    if (e.target.closest && e.target.closest('[data-abre-paleta]')) abrir();
  });

  document.addEventListener('keydown', function (e) {
    var alvo = e.target;
    var digitando = alvo && (alvo.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(alvo.tagName));
    var aberta = paleta && !paleta.hidden;
    if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) {
      e.preventDefault();
      if (aberta) fechar(); else abrir();
    } else if (e.key === '/' && !digitando && !aberta) {
      e.preventDefault();
      abrir();
    } else if (e.key === 'Escape') {
      if (aberta) fechar();
      else if (seletor && seletor.open) { seletor.open = false; seletor.querySelector('summary').focus(); }
      else if (trilho && trilho.classList.contains('aberto')) menu(false);
    } else if (e.key === 'Tab' && aberta) {
      e.preventDefault();   // o foco fica na entrada enquanto a paleta está aberta (setas escolhem)
      entrada.focus();
    } else if (e.key === 'Tab' && gavetaAberta()) {
      prenderTab(e);
    }
  });

  // para as telas: "Gerar" em Todos os clientes abre o seletor (parte C)
  window.studioCasca = {abrirSeletor: abrirSeletor, abrirPaleta: abrir};
})();
