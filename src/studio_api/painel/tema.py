"""Tema do painel: tokens (Cubo Suite, claro e escuro), a barra do app e os componentes que todas as telas usam.

Cores só por variável (nada de hex solto nos CSS das páginas). Claro segue a marca (#2253F5 sobre #F4F6FA); escuro usa
a faixa escura da marca (#0B1220 / #131C31, borda #243049) e o azul claro #8FA8FF para texto de destaque, que no fundo
escuro passa de 4,5:1. O tema acompanha o sistema (prefers-color-scheme). Fonte: IBM Plex Sans se estiver instalada
no computador, senão a sans do sistema; nada de fonte de CDN (o painel funciona sem terceiros).
"""
from __future__ import annotations

CSS = """
/* ---- tokens: Cubo Suite ---- */
:root { color-scheme:light dark;
  --fundo:#F4F6FA; --painel:#EAEEF5; --cartao:#FFFFFF; --elevado:#EEF2FE; --campo:#FFFFFF;
  --borda:#DDE3EC; --borda-forte:#B8C3D3; --texto:#0B1220; --suave:#475569;
  --acento:#2253F5; --primaria:#2253F5; --primaria-hover:#1A45DB; --sobre-primaria:#FFFFFF; --marca:#2253F5;
  --perigo:#B42318; --perigo-fundo:#FEF3F2; --perigo-borda:#F3B4AE;
  --ok:#14532D; --ok-fundo:#DCFCE7; --ok-borda:#86D3A3;
  --aviso:#7A4B00; --aviso-fundo:#FEF3C7; --aviso-borda:#E8C46A;
  --erro:#8A1C14; --erro-fundo:#FEE4E2; --erro-borda:#EBA49F;
  --onda:#8291A8; --realce:#E3EAFE; --veu:rgba(11,18,32,.55);
  --sombra:0 1px 2px rgba(11,18,32,.06), 0 4px 14px rgba(11,18,32,.06);
  --fonte:"IBM Plex Sans",system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
  --mono:"IBM Plex Mono",ui-monospace,"Cascadia Mono","SFMono-Regular",Consolas,monospace;
  --raio:12px; --raio-p:8px; --altura-barra:56px; --largura:1180px; }
@media (prefers-color-scheme: dark) { :root {
  --fundo:#0B1220; --painel:#0F1729; --cartao:#131C31; --elevado:#1A2540; --campo:#0B1220;
  --borda:#243049; --borda-forte:#34446A; --texto:#E8EDF7; --suave:#A3AFC4;
  --acento:#8FA8FF; --primaria:#2253F5; --primaria-hover:#3A66FF; --sobre-primaria:#FFFFFF; --marca:#4C74FF;
  --perigo:#FFA59C; --perigo-fundo:#3A1411; --perigo-borda:#8A3A33;
  --ok:#86E0A8; --ok-fundo:#0F3321; --ok-borda:#2F7A4E;
  --aviso:#F5C969; --aviso-fundo:#3A2C0B; --aviso-borda:#7D6220;
  --erro:#FFA59C; --erro-fundo:#44140F; --erro-borda:#8A3A33;
  --onda:#5B6B88; --realce:#1E2A47; --veu:rgba(0,0,0,.6);
  --sombra:0 1px 2px rgba(0,0,0,.3), 0 6px 18px rgba(0,0,0,.25); } }
* { box-sizing:border-box; }
[hidden] { display:none !important; }
html { scroll-padding-top:calc(var(--altura-barra) + 16px); -webkit-text-size-adjust:100%; }
body { margin:0; background:var(--fundo); color:var(--texto); font:16px/1.5 var(--fonte); }
::selection { background:var(--primaria); color:var(--sobre-primaria); }
main { max-width:var(--largura); margin:0 auto; padding:20px 16px 72px; }
@media (min-width:768px) { main { padding:28px 24px 80px; } }
a { color:var(--acento); text-decoration:none; text-underline-offset:3px; }
a:hover { text-decoration:underline; }
h1 { font-size:26px; line-height:1.2; letter-spacing:-.02em; margin:0; text-wrap:balance; }
h2 { font-size:19px; line-height:1.3; letter-spacing:-.01em; margin:40px 0 14px; text-wrap:balance; }
h3 { line-height:1.3; }
@media (min-width:768px) { h1 { font-size:30px; } }
code, .mono { font-family:var(--mono); font-size:.92em; }
.sub { color:var(--suave); font-size:14px; }
.oculto { position:absolute; width:1px; height:1px; margin:-1px; padding:0; border:0; overflow:hidden; clip:rect(0 0 0 0);
  white-space:nowrap; }

/* ---- barra do app: marca + menu, fixa no topo ---- */
.pular { position:absolute; left:16px; top:-60px; z-index:50; padding:10px 16px; border-radius:var(--raio-p);
  background:var(--primaria); color:var(--sobre-primaria); font-weight:600; }
.pular:focus { top:8px; }
.barra-app { position:sticky; top:0; z-index:10; background:var(--cartao); border-bottom:1px solid var(--borda); }
.barra-app-in { display:flex; align-items:center; gap:8px 20px; max-width:var(--largura); height:var(--altura-barra);
  margin:0 auto; padding:0 12px 0 16px; }
@media (min-width:768px) { .barra-app-in { padding:0 24px; } }
.app-marca { display:flex; align-items:center; gap:10px; flex:none; min-height:44px; color:var(--texto); font-weight:600;
  letter-spacing:-.01em; }
.app-marca:hover { text-decoration:none; }
.app-marca svg { width:24px; height:27px; fill:var(--marca); }
.app-marca .nome-app { font-size:16px; white-space:nowrap; }
.app-marca .tag-app { font:500 11px/1 var(--mono); letter-spacing:.1em; text-transform:uppercase; color:var(--suave);
  border:1px solid var(--borda); border-radius:99px; padding:4px 7px; }
@media (max-width:719px) { .app-marca .tag-app { display:none; } }
@media (max-width:479px) { .app-marca .nome-app { display:none; } }
.menu { display:flex; align-self:stretch; gap:2px; min-width:0; overflow-x:auto; scrollbar-width:none; }
.menu::-webkit-scrollbar { display:none; }
.menu a { display:flex; align-items:center; gap:8px; flex:none; min-height:44px; padding:0 12px; color:var(--suave);
  font-size:15px; font-weight:500; }
.menu a:hover { color:var(--texto); text-decoration:none; }
.menu a[aria-current="page"] { color:var(--texto); font-weight:600; box-shadow:inset 0 -2px 0 var(--primaria); }
.menu svg { width:18px; height:18px; flex:none; }
@media (max-width:419px) { .menu svg { display:none; } .menu a { padding:0 10px; } }
.menu a:focus-visible { outline-offset:-4px; }

/* ---- cabeçalho de página, migalhas, resumo, subnavegação ---- */
.cabecalho { display:flex; flex-wrap:wrap; align-items:flex-end; justify-content:space-between; gap:12px 24px; margin:0 0 20px; }
.cabecalho .sub { margin:6px 0 0; }
.migalhas { display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin:0 0 8px; padding:0; list-style:none;
  font-size:14px; color:var(--suave); }
.migalhas li + li::before { content:"/"; margin-right:6px; color:var(--borda-forte); }
.migalhas a { display:inline-flex; align-items:center; min-height:32px; }
.atalhos { display:flex; flex-wrap:wrap; gap:8px; }
.resumo { display:flex; flex-wrap:wrap; gap:1px; margin:0; padding:0;
  background:var(--borda); border:1px solid var(--borda); border-radius:var(--raio); overflow:hidden; }
.resumo > div { flex:1 1 150px; background:var(--cartao); padding:12px 16px; min-width:0; }
#conteudo:focus, #conteudo:focus-visible { outline:none; }
.resumo dt { font:500 11px/1.4 var(--mono); letter-spacing:.1em; text-transform:uppercase; color:var(--suave); }
.resumo dd { margin:4px 0 0; font-size:17px; font-weight:600; font-variant-numeric:tabular-nums; overflow-wrap:anywhere; }
.resumo dd .sub { display:block; font-size:12px; font-weight:400; }
.subnav { display:flex; gap:6px; overflow-x:auto; margin:16px 0 0; padding:0 0 2px; scrollbar-width:thin; }
.subnav a { flex:none; display:inline-flex; align-items:center; gap:8px; min-height:40px; padding:0 14px;
  border:1px solid var(--borda); border-radius:99px; color:var(--texto); background:var(--cartao); font-size:14px; }
.subnav a:hover { border-color:var(--borda-forte); text-decoration:none; }

/* ---- grade e cartões ---- */
.grade { display:grid; grid-template-columns:repeat(auto-fill,minmax(min(100%,260px),1fr)); gap:16px; }
.cartao { background:var(--cartao); border:1px solid var(--borda); border-radius:var(--raio); padding:16px; min-width:0; }
.cartao h3 { margin:0 0 4px; font-size:16px; overflow-wrap:anywhere; }
a.cartao { display:block; color:var(--texto); transition:border-color .15s ease, box-shadow .15s ease; }
a.cartao:hover { text-decoration:none; border-color:var(--borda-forte); box-shadow:var(--sombra); }
.cartao-cliente { display:flex; flex-direction:column; gap:12px; }
.cartao-cliente .linha { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; }
.cartao-cliente .dados { display:flex; flex-direction:column; gap:2px; margin:0; font-size:14px; color:var(--suave); }
.cartao-cliente .ir { margin-top:auto; color:var(--acento); font-size:14px; font-weight:500; }

/* ---- etiquetas: o texto vai sempre junto da cor ---- */
.selo { display:inline-flex; align-items:center; font-size:12px; line-height:1.5; padding:1px 8px; border-radius:99px;
  border:1px solid var(--borda-forte); color:var(--suave); margin-left:6px; white-space:nowrap; font-weight:500;
  vertical-align:middle; }
.selo.selo-pendente{background:var(--aviso-fundo);color:var(--aviso);border-color:var(--aviso-borda);margin-left:0;font-weight:600}
.selo.selo-aprovado{background:var(--ok-fundo);color:var(--ok);border-color:var(--ok-borda);margin-left:0;font-weight:600}
.selo.selo-alterado{background:var(--erro-fundo);color:var(--erro);border-color:var(--erro-borda);margin-left:0;font-weight:600}
.selo.selo-entrega { background:var(--ok-fundo); color:var(--ok); border-color:var(--ok-borda); margin-left:0; }
.selo.selo-previa { background:var(--elevado); color:var(--acento); border-color:var(--borda-forte); margin-left:0; }
.chips { display:flex; flex-wrap:wrap; gap:6px; margin:8px 0; }
.chip { font-size:12px; padding:2px 8px; border-radius:99px; background:var(--elevado); color:var(--suave); }

/* ---- marca do cliente ---- */
.cores { display:flex; flex-wrap:wrap; gap:12px; }
.cor { width:112px; }
.cor div { height:56px; border-radius:var(--raio-p); border:1px solid var(--borda); }
.cor span { display:block; font-size:12px; color:var(--suave); margin-top:6px; }
.cor code { color:var(--texto); }
.logo-cliente { max-height:80px; max-width:100%; }

/* ---- mídia ---- */
audio { width:100%; margin-top:8px; }
video { display:block; width:100%; border-radius:var(--raio-p); background:#000; aspect-ratio:9/16; object-fit:contain; }
img.previa { display:block; width:100%; border-radius:var(--raio-p); border:1px solid var(--borda); }
.tocando { border-color:var(--primaria); box-shadow:0 0 0 1px var(--primaria); }

/* ---- estados vazios ---- */
.vazio { color:var(--suave); font-style:normal; }
div.vazio, p.vazio { padding:20px; border:1px dashed var(--borda-forte); border-radius:var(--raio); background:var(--cartao); margin:0; }
.grade > .vazio { grid-column:1 / -1; }

/* ---- filtros ---- */
.barra-filtros { display:flex; flex-direction:column; gap:12px; margin:0 0 20px; padding:14px 16px; background:var(--cartao);
  border:1px solid var(--borda); border-radius:var(--raio); }
.grupo-filtro { display:flex; flex-wrap:wrap; align-items:center; gap:6px 8px; margin:0; }
.grupo-filtro .rotulo { flex:none; width:100%; font:500 11px/1.4 var(--mono); letter-spacing:.1em; text-transform:uppercase;
  color:var(--suave); }
@media (min-width:768px) { .grupo-filtro .rotulo { width:72px; } }
.filtros { display:flex; flex-wrap:wrap; gap:8px; margin:12px 0 18px; }
.filtros button { background:var(--cartao); color:var(--texto); border:1px solid var(--borda); border-radius:99px;
  padding:10px 16px; font:inherit; font-size:14px; cursor:pointer; }
.filtros button.ativo { border-color:var(--primaria); color:var(--acento); }
.filtro { display:inline-flex; align-items:center; min-height:40px; padding:0 14px; border:1px solid var(--borda);
  border-radius:99px; color:var(--texto); background:var(--cartao); font-size:14px; }
.filtro:hover { border-color:var(--borda-forte); text-decoration:none; }
.filtro.ativo { border-color:var(--primaria); background:var(--elevado); color:var(--acento); font-weight:600; }
@media (pointer:coarse) { .filtro, .subnav a { min-height:44px; } }

/* ---- botões: uma família só ---- */
button, .botao, .botao-sec { min-height:44px; cursor:pointer; touch-action:manipulation; font:inherit; }
.botao { display:inline-flex; align-items:center; justify-content:center; gap:8px; padding:0 20px; background:var(--primaria);
  color:var(--sobre-primaria); border:1px solid var(--primaria); border-radius:10px; font-weight:600; }
.botao:hover { background:var(--primaria-hover); text-decoration:none; }
.botao-sec, .acoes button, .botoes-editor button, .controles button { display:inline-flex; align-items:center;
  justify-content:center; gap:8px; padding:0 16px; background:var(--cartao); color:var(--texto);
  border:1px solid var(--borda-forte); border-radius:10px; font-size:14px; font-weight:500; }
.botao-sec:hover, .acoes button:hover, .botoes-editor button:hover, .controles button:hover {
  background:var(--elevado); text-decoration:none; }
button:disabled { opacity:.5; cursor:not-allowed; }
a:focus-visible, button:focus-visible, input:focus-visible, select:focus-visible, textarea:focus-visible,
summary:focus-visible, [role="slider"]:focus-visible, [tabindex]:focus-visible { outline:2px solid var(--acento); outline-offset:2px; }
.acoes { display:flex; flex-wrap:wrap; gap:8px; margin-top:12px; }
.erro { color:var(--erro); }
p.erro[role="alert"] { padding:12px 16px; background:var(--erro-fundo); border:1px solid var(--erro-borda); border-radius:var(--raio); }

/* ---- diálogo: um visual para todos ---- */
dialog { background:var(--cartao); color:var(--texto); border:1px solid var(--borda); border-radius:var(--raio);
  width:min(460px, calc(100% - 32px)); padding:20px; box-shadow:var(--sombra); }
dialog::backdrop { background:var(--veu); }
dialog h2 { margin:0 0 8px; font-size:18px; }

/* ---- seções recolhíveis (tela do cliente) ---- */
.secao { margin-top:12px; background:var(--cartao); border:1px solid var(--borda); border-radius:var(--raio); }
.secao > summary { display:flex; align-items:center; gap:12px; min-height:56px; padding:0 16px; cursor:pointer; list-style:none; }
.secao > summary::-webkit-details-marker { display:none; }
.secao > summary::before { content:""; flex:none; width:8px; height:8px; margin-top:-3px; border-right:2px solid var(--suave);
  border-bottom:2px solid var(--suave); transform:rotate(-45deg); transition:transform .15s ease; }
.secao[open] > summary::before { transform:rotate(45deg); }
.secao > summary h2 { display:inline; margin:0; font-size:17px; }
.secao > summary .n { margin-left:auto; }
.secao > .corpo-secao { padding:0 16px 18px; border-top:1px solid var(--borda); }
.secao > .corpo-secao > :first-child { margin-top:16px; }
.n { display:inline-block; min-width:24px; padding:0 7px; border-radius:99px; background:var(--elevado); color:var(--suave);
  font-size:12px; font-weight:500; text-align:center; font-variant-numeric:tabular-nums; }

/* ---- revisão e comparar ---- */
.comparar { display:flex; align-items:center; gap:8px; min-height:44px; margin-top:4px; font-size:14px; cursor:pointer; }
.comparar input { width:18px; height:18px; accent-color:var(--primaria); }
.barra-comparar { position:sticky; bottom:16px; text-align:center; margin-top:16px; }
.barra-comparar .botao { box-shadow:var(--sombra); }
.cartao-versao .linha { display:flex; align-items:flex-start; justify-content:space-between; gap:8px; }
.cartao-versao .linha h3 { margin:0; }
.cartao-versao .meta { margin:6px 0 0; }
.cartao-versao video { margin-top:12px; max-height:70vh; }
.arq { margin-top:6px; overflow-wrap:anywhere; font-family:var(--mono); font-size:12px; color:var(--suave); }
.lado-a-lado { display:grid; grid-template-columns:1fr; gap:16px; }
@media (min-width:768px) { .lado-a-lado { grid-template-columns:1fr 1fr; } }
.lado { margin:0; padding:12px; background:var(--cartao); border:1px solid var(--borda); border-radius:var(--raio); min-width:0; }
.lado figcaption { margin-bottom:10px; font-size:14px; overflow-wrap:anywhere; }
.lado figcaption .arq, .lado figcaption .sub { display:block; }
.lado video { max-height:70vh; }
.controles { position:sticky; bottom:0; display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-top:16px;
  background:var(--fundo); padding:12px 0 calc(12px + env(safe-area-inset-bottom)); border-top:1px solid var(--borda); }
.controles input[type=range] { flex:1; min-width:160px; min-height:44px; accent-color:var(--primaria); }
.controles button[aria-pressed="true"] { border-color:var(--primaria); color:var(--acento); background:var(--elevado); }
.controles #tocar { background:var(--primaria); border-color:var(--primaria); color:var(--sobre-primaria); min-width:96px; }
#relogio { font-variant-numeric:tabular-nums; }

@media (prefers-reduced-motion: reduce) { * { transition:none !important; scroll-behavior:auto !important; } }
"""

# Marca do Cubo Suite (o cubo do logo oficial, cubo-site-cliente-final/public/svg/logo-icon.svg, coordenadas
# arredondadas): o "Y" é um furo (evenodd), então funciona nos dois temas.
SIMBOLO = ('<svg viewBox="0 -1 174 198" aria-hidden="true" focusable="false"><path fill-rule="evenodd" d="'
           'M94.8 2.2C89.8 -0.7 83.7 -0.7 78.7 2.2L8.1 43C3.1 45.9 0 51.2 0 56.9L0 138.5C0 144.3 3.1 149.6 8.1 152.4'
           'L78.7 193.2C83.7 196.1 89.8 196.1 94.8 193.2L165.5 152.4C170.5 149.6 173.5 144.3 173.5 138.5L173.5 56.9'
           'C173.6 51.1 170.5 45.8 165.5 42.9Z'
           'M92 100.5L92 143.3C92 145.6 90.7 147.7 88.5 148.6C86.4 149.5 83.9 149 82.3 147.4'
           'C81.3 146.3 80.7 144.9 80.7 143.4L80.7 100.5L44.2 78.1C41.4 76.8 40.1 73.5 41.4 70.6C42.7 67.8 46 66.5 48.9 67.8'
           'L49.1 68L86.4 90.5L124.2 67.9L124.4 67.8C127.2 66.6 130.5 68 131.7 70.8C132 71.5 132.2 72.2 132.2 73'
           'C132.2 73.7 132 74.5 131.8 75.2C131.2 76.5 130.2 77.5 129 78.2Z"/></svg>')

# Abre a seção recolhida quando se chega nela por um link (#receitas, #marca…): a subnavegação da tela do cliente.
JS_ANCORAS = """<script>
(function () {
  function abrir() {
    var id = decodeURIComponent(location.hash.slice(1)); if (!id) return;
    var alvo = document.getElementById(id); if (!alvo) return;
    var d = alvo.closest('details'); if (d && !d.open) { d.open = true; alvo.scrollIntoView(); }
  }
  window.addEventListener('hashchange', abrir); abrir();
  // o mesmo link de novo (o hash não muda): abre também
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href^="#"]');
    if (a && a.getAttribute('href') === location.hash) setTimeout(abrir, 0);
  });
})();
</script>"""
