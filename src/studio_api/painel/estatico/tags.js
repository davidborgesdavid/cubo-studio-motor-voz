// Tags do roteiro na tela Criar voz: paleta acima do texto (clicar insere no cursor; arrastar solta no ponto exato),
// menu ao digitar "[" e pílulas coloridas numa camada espelhada atrás do <textarea>. A parte pura (analisar,
// problemas, espelhoHTML, opcoes) também roda no node, nos testes. Quem trata as tags de verdade é o motor de voz.
(function (raiz) {
  'use strict';
  var PAUSAS = ['pausa', 'pausa longa'];
  // como se escreve no roteiro -> nome do som (o mesmo mapa do motor/tags.py; [surpresa] e [pergunta] são sinônimos)
  var SONS = {'risada': 'risada', 'suspiro': 'suspiro', 'ôh!': 'surpresa', 'surpresa': 'surpresa',
              'ãh?': 'pergunta', 'pergunta': 'pergunta', 'hmm': 'desagrado'};
  var EMOCOES = ['animado', 'calmo'];
  var PADRAO = {pausas: [{tag: 'pausa', segundos: 0.4}, {tag: 'pausa longa', segundos: 1}],
                pronuncia: '{termo|pronúncia}', sons: [], emocoes: []};

  function nomeDe(bruto) { return bruto.split(/\s+/).filter(Boolean).join(' ').toLowerCase(); }

  function analisar(texto) {
    var re = /\[(\/?)([^\[\]\n]{0,80})\]|\{([^{}|\n]{1,80})\|([^{}|\n]{1,120})\}/g, m, achados = [];
    while ((m = re.exec(texto)) !== null) {
      var tipo, nome = m[3] !== undefined ? '' : nomeDe(m[2]);
      if (m[3] !== undefined) tipo = 'pronuncia';
      else if (!m[1] && PAUSAS.indexOf(nome) >= 0) tipo = 'pausa';
      else if (!m[1] && Object.prototype.hasOwnProperty.call(SONS, nome)) tipo = 'som';
      else if (EMOCOES.indexOf(nome) >= 0) tipo = 'emocao';
      else tipo = 'desconhecida';
      achados.push({inicio: m.index, fim: m.index + m[0].length, texto: m[0], tipo: tipo, nome: nome,
                    som: tipo === 'som' ? SONS[nome] : ''});
    }
    return achados;
  }

  // ctx: {liberados: ["risada", "surpresa", ...] (nomes dos sons), algumVoicebox: bool}
  function problema(tag, ctx) {
    if (tag.tipo === 'desconhecida') return 'tag desconhecida ' + tag.texto + ': sai do texto';
    if (tag.tipo === 'emocao') {
      return tag.texto.charAt(1) === '/' ? '' : tag.texto + ' ainda não está disponível: o trecho sai com a voz normal';
    }
    if (tag.tipo === 'som') {
      if ((ctx.liberados || []).indexOf(tag.som) < 0) return tag.texto + ' ainda não foi liberado: sai do texto';
      if (ctx.algumVoicebox) return tag.texto + ' só funciona nas vozes OmniVoice: sai do texto nas outras';
    }
    return '';
  }

  function problemas(texto, ctx) {
    var vistos = {}, saida = [];
    analisar(texto).forEach(function (t) {
      var p = problema(t, ctx);
      if (p && !vistos[p]) { vistos[p] = 1; saida.push(p); }
    });
    return saida;
  }

  function escapar(s) {
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function espelhoHTML(texto, ctx) {
    var html = '', pos = 0;
    analisar(texto).forEach(function (t) {
      html += escapar(texto.slice(pos, t.inicio));
      html += '<mark class="tag tag-' + t.tipo + (problema(t, ctx) ? ' tag-ruim' : '') + '">' + escapar(t.texto) + '</mark>';
      pos = t.fim;
    });
    return html + escapar(texto.slice(pos)) + '\n ';   // a linha extra acompanha a altura do textarea
  }

  // catalogo: o "tags" do listar-vozes do motor. Sons só os liberados (o resto nem aparece); emoções desligadas.
  function opcoes(catalogo, ctx) {
    var c = catalogo || PADRAO, saida = [];
    (c.pausas || PADRAO.pausas).forEach(function (p) {
      saida.push({inserir: '[' + p.tag + ']', rotulo: p.tag + ' (' + String(p.segundos).replace('.', ',') + ' s)',
                  tipo: 'pausa', desligado: false});
    });
    saida.push({inserir: c.pronuncia || PADRAO.pronuncia, rotulo: 'pronúncia só aqui', tipo: 'pronuncia',
                desligado: false});
    (c.sons || []).forEach(function (s) {
      if (!s.liberado) return;
      saida.push({inserir: '[' + s.tag + ']', rotulo: s.nome || s.tag, tipo: 'som', desligado: !!ctx.soVoicebox,
                  dica: ctx.soVoicebox ? 'só nas vozes OmniVoice' : 'som no meio da frase'});
    });
    (c.emocoes || []).forEach(function (e) {
      saida.push({inserir: '[' + e.tag + ']', rotulo: e.tag, tipo: 'emocao', desligado: !e.disponivel,
                  dica: 'ainda não disponível'});
    });
    return saida;
  }

  // o filtro do menu do "[" (o que vem depois do "[" até o cursor): com "]", a tag já fechou
  function menuFecha(filtro) { return String(filtro).indexOf(']') >= 0; }

  // [início, fim] para o setSelectionRange: nunca negativo e nunca com o início depois do fim
  function faixa(a, b) { a = Math.max(0, a); b = Math.max(0, b); return a <= b ? [a, b] : [b, a]; }

  // ---- parte da tela (só no navegador)
  // o: {texto, espelho, paleta, menu, catalogo: fn, contexto: fn, aoMudar: fn}
  function montar(o) {
    var texto = o.texto, menu = o.menu, abertoEm = -1, escolhido = 0, visiveis = [];

    function ctx() { return o.contexto(); }

    function atualizar() {
      o.espelho.innerHTML = espelhoHTML(texto.value, ctx());
      o.espelho.scrollTop = texto.scrollTop;
      if (o.aoMudar) o.aoMudar();
    }

    function inserir(tag) {
      var ini = texto.selectionStart, fim = texto.selectionEnd, v = texto.value, sel = v.slice(ini, fim);
      var novo, cursorIni, cursorFim;
      if (tag.charAt(0) === '{') {
        novo = sel ? '{' + sel + '|}' : tag;
        cursorIni = sel ? ini + novo.length - 1 : ini + 1;
        cursorFim = sel ? cursorIni : ini + 1 + 'termo'.length;
      } else {
        var antes = ini > 0 && !/\s/.test(v.charAt(ini - 1)) ? ' ' : '';
        var depois = fim < v.length && !/\s/.test(v.charAt(fim)) ? ' ' : '';
        novo = antes + tag + depois;
        cursorIni = cursorFim = ini + novo.length;
      }
      texto.setRangeText(novo, ini, fim, 'end');
      var f = faixa(cursorIni, cursorFim);
      texto.setSelectionRange(f[0], f[1]);
      texto.focus();
      atualizar();
    }

    function desenharPaleta() {
      o.paleta.textContent = '';
      opcoes(o.catalogo(), ctx()).forEach(function (op) {
        var b = document.createElement('button');
        b.type = 'button';
        b.className = 'tag-' + op.tipo;
        b.textContent = op.inserir;
        b.title = op.dica || op.rotulo;
        if (op.desligado) { b.setAttribute('aria-disabled', 'true'); b.draggable = false; }
        else {
          b.draggable = true;
          b.addEventListener('click', function () { inserir(op.inserir); });
          b.addEventListener('dragstart', function (e) {
            e.dataTransfer.setData('text/plain', ' ' + op.inserir + ' ');   // o textarea solta no ponto exato
            e.dataTransfer.effectAllowed = 'copy';
          });
        }
        o.paleta.appendChild(b);
      });
    }

    function fecharMenu() { menu.hidden = true; abertoEm = -1; texto.removeAttribute('aria-activedescendant'); }

    function desenharMenu() {
      var filtro = texto.value.slice(abertoEm + 1, texto.selectionStart).toLowerCase();
      visiveis = opcoes(o.catalogo(), ctx()).filter(function (op) {
        return op.inserir.charAt(0) === '[' && op.inserir.slice(1).indexOf(filtro) === 0;
      });
      if (!visiveis.length || menuFecha(filtro) || /\s{2}/.test(filtro)) { fecharMenu(); return; }
      escolhido = Math.min(escolhido, visiveis.length - 1);
      menu.textContent = '';
      visiveis.forEach(function (op, i) {
        var li = document.createElement('li');
        li.id = 'voz-menu-' + i;
        li.setAttribute('role', 'option');
        li.setAttribute('aria-selected', i === escolhido ? 'true' : 'false');
        if (op.desligado) li.setAttribute('aria-disabled', 'true');
        li.textContent = op.inserir + (op.dica ? ' · ' + op.dica : '');
        li.addEventListener('mousedown', function (e) { e.preventDefault(); escolher(i); });
        menu.appendChild(li);
      });
      texto.setAttribute('aria-activedescendant', 'voz-menu-' + escolhido);
      menu.hidden = false;
    }

    function escolher(i) {
      var op = visiveis[i];
      if (!op || op.desligado) return;
      if (texto.selectionStart <= abertoEm) { fecharMenu(); return; }   // o cursor voltou para antes do "["
      var f = faixa(abertoEm, texto.selectionStart);
      texto.setSelectionRange(f[0], f[1]);
      fecharMenu();
      inserir(op.inserir);
    }

    texto.addEventListener('input', function (e) {
      var pos = texto.selectionStart;
      if (e.data === '[' && texto.value.charAt(pos - 1) === '[') { abertoEm = pos - 1; escolhido = 0; }
      if (abertoEm >= 0) {
        if (pos <= abertoEm || texto.value.charAt(abertoEm) !== '[') fecharMenu(); else desenharMenu();
      }
      atualizar();
    });
    texto.addEventListener('keydown', function (e) {
      if (menu.hidden) return;
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { fecharMenu(); return; }   // o cursor sai do filtro
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        escolhido = (escolhido + (e.key === 'ArrowDown' ? 1 : visiveis.length - 1)) % visiveis.length;
        desenharMenu();
      } else if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault();
        escolher(escolhido);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        fecharMenu();
      }
    });
    texto.addEventListener('blur', function () { setTimeout(fecharMenu, 150); });
    texto.addEventListener('click', function () { if (!menu.hidden) fecharMenu(); });   // clicar move o cursor
    texto.addEventListener('scroll', function () { o.espelho.scrollTop = texto.scrollTop; });
    texto.addEventListener('drop', function () { setTimeout(atualizar, 0); });

    desenharPaleta();
    atualizar();
    return {inserir: inserir, atualizar: function () { desenharPaleta(); atualizar(); }};
  }

  var api = {analisar: analisar, problemas: problemas, espelhoHTML: espelhoHTML, opcoes: opcoes, menuFecha: menuFecha,
             faixa: faixa, montar: montar};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else raiz.StudioTags = api;
})(typeof window !== 'undefined' ? window : this);
