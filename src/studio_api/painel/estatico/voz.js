// Estúdio de voz no painel: Biblioteca (botão das amostras) e Criar voz (Task P7). Sem dependências (CSP 'self').
(function () {
  'use strict';

  function postar(url, campos, csrf) {
    var corpo = new URLSearchParams();
    corpo.set('csrf', csrf);
    Object.keys(campos).forEach(function (k) { corpo.set(k, campos[k]); });
    return fetch(url, {method: 'POST', body: corpo, credentials: 'same-origin',
                       headers: {'x-painel': 'fetch'}}).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { j._status = r.status; return j; });
    });
  }
  window.studioVoz = {postar: postar};

  // ---- Biblioteca: "Gerar amostras que faltam (N)"
  var botao = document.getElementById('bib-amostras');
  if (botao) {
    botao.addEventListener('click', function () {
      var aviso = document.getElementById('bib-aviso');
      botao.disabled = true;
      postar('/painel/vozes/amostras', {}, botao.getAttribute('data-csrf')).then(function (r) {
        aviso.textContent = r._status === 200
          ? (r.criados ? r.criados + ' amostra(s) na fila. Elas aparecem aqui quando ficarem prontas.'
                       : 'Nenhuma amostra nova: as que faltam já estão na fila.')
          : (r.erro || 'Não deu para pedir as amostras.');
        if (r._status !== 200) botao.disabled = false;
      }, function () { aviso.textContent = 'Sem conexão com o painel.'; botao.disabled = false; });
    });
  }

  // ---- Biblioteca com "Todos os clientes": "Usar com um cliente" abre o seletor (delegado: o filtros.js troca a tabela)
  document.addEventListener('click', function (e) {
    var alvo = e.target && e.target.closest ? e.target.closest('[data-escolher-cliente]') : null;
    if (alvo && window.studioCasca && window.studioCasca.abrirSeletor) window.studioCasca.abrirSeletor();
  });

  // ---- Criar voz
  var raiz = document.getElementById('estudio-voz');
  if (!raiz) return;
  var $ = function (id) { return document.getElementById(id); };
  var csrf = raiz.getAttribute('data-csrf'), cliente = raiz.getAttribute('data-cliente');
  var MAX_VOZES = +raiz.getAttribute('data-max-vozes'), MAX_CAR = +raiz.getAttribute('data-max-caracteres');
  var catalogo = {vozes: [], tags: null}, escolhidas = [], motorFiltro = '', fora = false;
  var linhas = {}, ordem = [], ultimaSemente = null, sondando = null, ultimoPedido = null, comparacao = null;
  // sondagem: uma requisição por vez (emVoo); resposta de uma rodada velha (antes de um Gerar novo) é ignorada
  var rodada = 0, emVoo = false, deNovo = null, aoConfirmar = null;
  var texto = $('voz-texto');

  function aviso(msg) { $('voz-aviso').textContent = msg || ''; $('voz-aviso').hidden = !msg; }
  function motorDe(nome) {
    var v = catalogo.vozes.filter(function (x) { return x.nome === nome; })[0];
    return v ? v.motor : 'voicebox';
  }
  function contexto(vozes) {
    var motores = (vozes || escolhidas).map(motorDe);
    return {liberados: ((catalogo.tags || {}).sons || []).filter(function (s) { return s.liberado; })
                         .map(function (s) { return s.nome || s.tag; }),
            algumVoicebox: motores.indexOf('voicebox') >= 0,
            soVoicebox: motores.length > 0 && motores.every(function (m) { return m === 'voicebox'; })};
  }

  var editor = window.StudioTags.montar({texto: texto, espelho: $('voz-espelho'), paleta: $('voz-paleta'),
                                         menu: $('voz-menu'), catalogo: function () { return catalogo.tags; },
                                         contexto: contexto, aoMudar: atualizarEstado});

  function atualizarEstado() {
    var n = texto.value.length, probs = window.StudioTags.problemas(texto.value, contexto());
    $('voz-conta').textContent = n + ' / ' + MAX_CAR;
    $('voz-problemas').textContent = probs.length ? probs.length + ' tag(s) com aviso' : '';
    $('voz-sel').textContent = escolhidas.length ? escolhidas.join(', ') : 'Nenhuma voz escolhida';
    var soOmni = escolhidas.length && escolhidas.every(function (v) { return motorDe(v) === 'omnivoice'; });
    $('voz-estilo').disabled = !!soOmni;
    $('voz-estilo-nota').hidden = !escolhidas.some(function (v) { return motorDe(v) === 'omnivoice'; });
    $('voz-gerar').disabled = fora || !cliente || !escolhidas.length || !texto.value.trim() || n > MAX_CAR;
  }

  // ---- lista de vozes (até MAX_VOZES)
  function desenharLista() {
    var busca = $('voz-busca').value.trim().toLowerCase(), ul = $('voz-lista');
    ul.textContent = '';
    catalogo.vozes.filter(function (v) {
      return (!motorFiltro || v.motor === motorFiltro) && (!busca || v.nome.toLowerCase().indexOf(busca) >= 0);
    }).forEach(function (v, i) {
      var li = document.createElement('li'), cb = document.createElement('input'), rot = document.createElement('label');
      cb.type = 'checkbox';
      cb.id = 'voz-op-' + i;   // pelo índice: nomes como "Ana" e "Aná" dariam o mesmo id normalizado
      cb.checked = escolhidas.indexOf(v.nome) >= 0;
      cb.disabled = !cb.checked && escolhidas.length >= MAX_VOZES;
      cb.addEventListener('change', function () {
        if (cb.checked && escolhidas.length < MAX_VOZES) escolhidas.push(v.nome);
        else escolhidas = escolhidas.filter(function (x) { return x !== v.nome; });
        desenharLista();
        editor.atualizar();
      });
      rot.htmlFor = cb.id;
      rot.textContent = v.nome;
      var sub = document.createElement('span');
      sub.className = 'sub';
      sub.textContent = (v.motor === 'omnivoice' ? 'OmniVoice' : 'Voicebox') + (v.sub ? ' · ' + v.sub : '');
      rot.appendChild(sub);
      li.appendChild(cb);
      li.appendChild(rot);
      if (v.tocar) {
        var ouvir = document.createElement('button');
        ouvir.type = 'button';
        ouvir.className = 'botao-sec';
        ouvir.textContent = '▶';
        ouvir.setAttribute('aria-label', 'Ouvir ' + v.nome);
        ouvir.setAttribute('data-tocar-url', v.tocar);
        ouvir.setAttribute('data-tocar-titulo', v.nome);
        li.appendChild(ouvir);
      }
      ul.appendChild(li);
    });
    if (!ul.children.length) ul.innerHTML = '<li class="sub">Nenhuma voz.</li>';
  }
  $('voz-busca').addEventListener('input', desenharLista);
  Array.prototype.forEach.call(document.querySelectorAll('.voz-filtros [data-motor]'), function (b) {
    b.addEventListener('click', function () {
      motorFiltro = b.getAttribute('data-motor');
      Array.prototype.forEach.call(document.querySelectorAll('.voz-filtros [data-motor]'), function (x) {
        x.classList.toggle('ativo', x === b);
      });
      desenharLista();
    });
  });

  function carregarCatalogo() {
    fetch('/painel/voz/catalogo?cliente=' + encodeURIComponent(cliente), {credentials: 'same-origin'})
      .then(function (r) { return r.json(); })
      .then(function (c) {
        catalogo = c;
        fora = !!c.fora;
        aviso(c.aviso);
        var inicial = raiz.getAttribute('data-voz-inicial');
        if (inicial && catalogo.vozes.some(function (v) { return v.nome === inicial; }) &&
            escolhidas.indexOf(inicial) < 0) escolhidas.push(inicial);
        desenharLista();
        editor.atualizar();
      }, function () { fora = true; aviso('Sem conexão com o painel.'); atualizarEstado(); });
  }

  // ---- gerar
  function pedir(novaSemente) {
    var campos = {texto: texto.value, vozes: escolhidas.join('\n'), cliente: cliente,
                  velocidade: $('voz-vel').value, estilo: $('voz-estilo').disabled ? 'natural' : $('voz-estilo').value};
    if (novaSemente) campos.nova_semente = '1';
    else if (ultimaSemente !== null && ultimoPedido && ultimoPedido.texto === campos.texto) campos.semente = ultimaSemente;
    ultimoPedido = campos;
    $('voz-gerar').disabled = true;
    postar('/painel/voz/gerar', campos, csrf).then(function (r) {
      if (r._status !== 200) { aviso(r.erro || 'Não deu para gerar.'); atualizarEstado(); return; }
      aviso('');
      ultimaSemente = r.semente;
      comparacao = r.comparacao || null;
      rodada++;
      clearTimeout(sondando);
      linhas = {};
      ordem = [];
      $('voz-linhas').textContent = '';
      r.falas.forEach(function (f) { criarLinha(f); });
      $('voz-comp-tit').hidden = false;
      $('voz-de-novo').hidden = false;
      sondar();
      atualizarEstado();
    }, function () { aviso('Sem conexão com o painel.'); atualizarEstado(); });
  }

  // tags com problema: a mesma confirmação para Gerar, Gerar de novo e Tentar de novo
  function comConfirmacao(textoAlvo, vozes, acao) {
    var probs = window.StudioTags.problemas(textoAlvo, contexto(vozes));
    if (!probs.length) { acao(); return; }
    var lista = $('voz-confirma-lista');
    lista.textContent = '';
    probs.forEach(function (p) { var li = document.createElement('li'); li.textContent = p; lista.appendChild(li); });
    aoConfirmar = acao;
    $('voz-confirma').hidden = false;
    $('voz-confirma-sim').focus();
  }
  $('voz-gerar').addEventListener('click', function () {
    comConfirmacao(texto.value, escolhidas, function () { pedir(false); });
  });
  $('voz-confirma-sim').addEventListener('click', function () {
    var acao = aoConfirmar;
    aoConfirmar = null;
    $('voz-confirma').hidden = true;
    if (acao) acao();
  });
  $('voz-confirma-nao').addEventListener('click', function () {
    aoConfirmar = null;
    $('voz-confirma').hidden = true;
    texto.focus();
  });
  $('voz-de-novo').addEventListener('click', function () {
    comConfirmacao(texto.value, escolhidas, function () { pedir(true); });
  });
  $('voz-vel').addEventListener('input', function () {
    $('voz-vel-valor').textContent = (+$('voz-vel').value).toFixed(2).replace('.', ',');
  });
  if ($('voz-escolher')) {
    $('voz-escolher').addEventListener('click', function () {
      if (window.studioCasca && window.studioCasca.abrirSeletor) window.studioCasca.abrirSeletor();
    });
  }

  // ---- linhas da comparação: na fila → gerando → pronta (ou falhou), lendo o estado a cada 2 s
  function criarLinha(f) {
    var li = document.createElement('li');
    li.innerHTML = '<div><b></b><div class="sub estado"></div></div><canvas width="600" height="44" hidden></canvas>' +
                   '<div class="acoes"></div>';
    li.querySelector('b').textContent = f.voz;
    $('voz-linhas').appendChild(li);
    var linha = {voz: f.voz, id: f.job_id || null, el: li, final: !f.job_id};
    if (f.erro) falhou(linha, f.erro.mensagem);
    else li.querySelector('.estado').textContent = 'na fila';
    if (linha.id) { linhas[linha.id] = linha; ordem.push(linha.id); }
  }

  function falhou(linha, mensagem) {
    linha.final = true;
    linha.el.classList.add('falhou');
    linha.el.querySelector('.estado').textContent = mensagem || 'falhou';
    var acoes = linha.el.querySelector('.acoes');
    acoes.textContent = '';
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'botao-sec';
    b.textContent = 'Tentar de novo';
    b.addEventListener('click', function () {
      if (!ultimoPedido) return;
      comConfirmacao(ultimoPedido.texto, [linha.voz], function () { refazer(linha); });
    });
    acoes.appendChild(b);
  }

  // "Tentar de novo": um job novo só desta voz, no mesmo <li>, com o pedido e a semente da comparação; as outras
  // linhas ficam como estão
  function refazer(linha) {
    var campos = {};
    Object.keys(ultimoPedido).forEach(function (k) { if (k !== 'nova_semente') campos[k] = ultimoPedido[k]; });
    campos.vozes = linha.voz;
    if (ultimaSemente !== null) campos.semente = ultimaSemente;
    if (comparacao) campos.comparacao = comparacao;
    var minha = rodada;
    linha.el.querySelector('.acoes').textContent = '';
    linha.el.querySelector('.estado').textContent = 'pedindo de novo…';
    postar('/painel/voz/gerar', campos, csrf).then(function (r) {
      if (minha !== rodada) return;   // veio um Gerar novo: esta linha nem existe mais
      var f = r._status === 200 && r.falas ? r.falas[0] : null;
      if (!f) { falhou(linha, r.erro || 'Não deu para gerar.'); return; }
      if (f.erro) { falhou(linha, f.erro.mensagem); return; }
      if (linha.id) {
        delete linhas[linha.id];
        var i = ordem.indexOf(linha.id);
        if (i >= 0) ordem.splice(i, 1, f.job_id); else ordem.push(f.job_id);
      } else ordem.push(f.job_id);
      linha.id = f.job_id;
      linha.final = false;
      linha.preferida = false;
      linha.el.classList.remove('falhou');
      linha.el.querySelector('canvas').hidden = true;
      linha.el.querySelector('.estado').textContent = 'na fila';
      linhas[f.job_id] = linha;
      sondar();
    }, function () { if (minha === rodada) falhou(linha, 'Sem conexão com o painel.'); });
  }

  function onda(canvas, picos) {
    var ctx = canvas.getContext('2d'), w = canvas.width, h = canvas.height, n = picos.length || 1, larg = w / n;
    var cor = getComputedStyle(canvas).color || '#888';
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = cor;
    picos.forEach(function (p, i) { var a = Math.max(2, p * h); ctx.fillRect(i * larg, (h - a) / 2, Math.max(1, larg - 1), a); });
  }

  function botao(rotulo, titulo, pressionado, aoClicar) {
    var b = document.createElement('button');
    b.type = 'button';
    b.textContent = rotulo;
    b.title = titulo;
    b.setAttribute('aria-label', titulo);
    if (pressionado !== null) b.setAttribute('aria-pressed', pressionado ? 'true' : 'false');
    b.addEventListener('click', aoClicar);
    return b;
  }

  // ✓ e ★ pela rota de marcação do histórico (plano B). A ✓ é uma por comparação: marcar uma tira das irmãs.
  function acaoHistorico(id, acao) {
    return postar('/painel/historico/' + encodeURIComponent(id), {acao: acao}, csrf);
  }

  function marcar(id, campo, valor) {
    var acao = campo === 'preferida' ? (valor ? 'preferida' : 'tirar-preferida') : (valor ? 'estrela' : 'tirar-estrela');
    acaoHistorico(id, acao).then(function (r) {
      if (r._status !== 200) { aviso(r.erro || 'Não deu para marcar.'); return; }
      if (campo !== 'preferida' || !valor) { sondar(true); return; }
      var irmas = ordem.filter(function (outro) { return outro !== id && linhas[outro].preferida; });
      Promise.all(irmas.map(function (outro) { return acaoHistorico(outro, 'tirar-preferida'); }))
        .then(function () { sondar(true); }, function () { sondar(true); });
    }, function () { aviso('Sem conexão com o painel.'); });
  }

  function pronta(linha, f) {
    linha.final = true;
    linha.preferida = !!f.preferida;
    linha.el.classList.remove('falhou');
    var dur = f.duracao_s ? ' · ' + (+f.duracao_s).toFixed(1).replace('.', ',') + ' s' : '';
    linha.el.querySelector('.estado').textContent = 'pronta' + dur + (f.avisos && f.avisos.length ? ' · ' + f.avisos.join(' · ') : '');
    var canvas = linha.el.querySelector('canvas');
    canvas.hidden = false;
    canvas.setAttribute('data-tocar-url', f.url);
    canvas.setAttribute('data-tocar-titulo', linha.voz);
    canvas.setAttribute('data-tocar-sub', 'semente ' + f.semente);
    canvas.setAttribute('role', 'button');
    canvas.setAttribute('aria-label', 'Ouvir ' + linha.voz);
    onda(canvas, f.picos || []);
    var acoes = linha.el.querySelector('.acoes');
    acoes.textContent = '';
    acoes.appendChild(botao('▶', 'Ouvir ' + linha.voz, null, function () {
      window.studioPlayer.tocar({url: f.url, titulo: linha.voz, sub: 'semente ' + f.semente});
    }));
    acoes.appendChild(botao('✓', 'Preferida', f.preferida, function () { marcar(linha.id, 'preferida', !f.preferida); }));
    acoes.appendChild(botao('★', 'Guardar (não expira)', f.guardado, function () { marcar(linha.id, 'guardado', !f.guardado); }));
    var baixar = document.createElement('a');
    baixar.href = f.baixar;
    baixar.className = 'botao-sec';
    baixar.textContent = 'Baixar';
    acoes.appendChild(baixar);
  }

  function algumaAberta() { return ordem.some(function (id) { return !linhas[id].final; }); }

  function sondar(agora) {
    clearTimeout(sondando);
    sondando = null;
    if (emVoo) { deNovo = agora ? 'agora' : (deNovo || 'sim'); return; }   // nunca duas cadeias ao mesmo tempo
    var abertas = ordem.filter(function (id) { return !linhas[id].final || agora; });
    if (!abertas.length) return;
    var minha = rodada, continuar = true;
    emVoo = true;
    function depois() {
      emVoo = false;
      var pedido = deNovo;
      deNovo = null;
      if (pedido) sondar(pedido === 'agora');
      else if (continuar && algumaAberta()) sondando = setTimeout(sondar, 2000);
    }
    fetch('/painel/voz/estado?jobs=' + abertas.join(','), {credentials: 'same-origin'})
      .then(function (resp) {
        if (resp.status !== 200) {   // a página não serve mais estes jobs: as linhas abertas falham e a sondagem para
          continuar = false;
          if (minha === rodada) {
            ordem.forEach(function (id) {
              if (!linhas[id].final) falhou(linhas[id], 'não deu para ler o estado (' + resp.status + ')');
            });
          }
          return null;
        }
        return resp.json();
      })
      .then(function (r) {
        if (!r || minha !== rodada) return;   // rodada velha: um Gerar novo já trocou as linhas
        (r.falas || []).forEach(function (f) {
          var linha = linhas[f.id];
          if (!linha) return;
          if (f.estado === 'concluido') pronta(linha, f);
          else if (f.estado === 'erro' || f.estado === 'cancelado') falhou(linha, f.mensagem);
          else linha.el.querySelector('.estado').textContent =
            f.estado === 'na_fila' ? 'na fila' + (f.posicao ? ' (' + f.posicao + 'º)' : '') : 'gerando' + (f.etapa ? ' · ' + f.etapa : '');
        });
      })
      .then(depois, depois);   // erro de rede: tenta de novo em 2 s
  }

  // ---- pronúncia do cliente
  function carregarPronuncia() {
    fetch('/painel/voz/pronuncia?cliente=' + encodeURIComponent(cliente), {credentials: 'same-origin'})
      .then(function (r) { return r.json(); })
      .then(function (r) {
        var caixa = $('voz-pron');
        caixa.textContent = '';
        $('voz-pron-n').textContent = r.aviso ? r.aviso : '(' + r.regras.length + ')';
        r.regras.forEach(function (regra) {
          var chip = document.createElement('span'), x = document.createElement('button');
          chip.className = 'chip';
          chip.textContent = regra.termo + ' → ' + regra.falado;
          x.type = 'button';
          x.textContent = '×';
          x.setAttribute('aria-label', 'Remover a pronúncia de ' + regra.termo);
          x.addEventListener('click', function () {
            postar('/painel/voz/pronuncia', {cliente: cliente, acao: 'remover', termo: regra.termo}, csrf)
              .then(carregarPronuncia);
          });
          chip.appendChild(x);
          caixa.appendChild(chip);
        });
      });
  }
  $('voz-pron-add').addEventListener('click', function () {
    var form = $('voz-pron-form'), sel = texto.value.slice(texto.selectionStart, texto.selectionEnd).trim();
    form.hidden = false;
    form.termo.value = sel.slice(0, 80);
    (sel ? form.falar_como : form.termo).focus();
  });
  $('voz-pron-form').addEventListener('submit', function (e) {
    e.preventDefault();
    var form = e.target;
    postar('/painel/voz/pronuncia', {cliente: cliente, acao: 'adicionar', termo: form.termo.value,
                                     falar_como: form.falar_como.value}, csrf)
      .then(function (r) {
        if (r._status !== 200) { aviso(r.erro || 'Não deu para salvar a pronúncia.'); return; }
        form.reset();
        form.hidden = true;
        carregarPronuncia();
      });
  });

  if (!cliente) $('voz-pron-add').disabled = true;
  carregarCatalogo();
  if (cliente) carregarPronuncia();
  atualizarEstado();
})();
