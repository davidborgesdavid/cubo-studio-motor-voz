"""Tela Criar voz (estúdio, C.1–C.3 e C.5): as peças do servidor. O resto (paleta de tags, pílulas, seleção de
vozes, linhas com onda, pronúncia) é voz.js e tags.js."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import historico
from ..voz_estudio import (AGUARDANDO_APROVACAO, ESTILOS, ESTILOS_LIGADOS, MAX_CARACTERES, MAX_VOZES, VELOCIDADE_MAX,
                           VELOCIDADE_MIN)
from .base import _e, _json
from .cliente_ativo import ClienteAtivo
from .laboratorio import AUDIO_SAIDA
from .vozes import descritores, picos

BARRAS_FALA = 120


def fala_do_estudio(pasta_job: Path) -> bool:
    """Só falas criadas pelo painel (Criar voz ou laboratório) aparecem e tocam por aqui."""
    dados = _json(pasta_job / "job.json")
    return dados.get("origem") == "painel" and dados.get("capacidade") == "falar"


def estado_da_fala(job_id: str, status: dict[str, Any], pasta_job: Path) -> dict[str, Any]:
    estado = status.get("status")
    saida: dict[str, Any] = {"id": job_id, "estado": estado, "etapa": status.get("etapa") or "",
                             "posicao": status.get("posicao")}
    if estado in ("erro", "cancelado"):
        erro = status.get("erro") if isinstance(status.get("erro"), dict) else {}
        saida["mensagem"] = str(erro.get("mensagem") or erro.get("codigo") or estado)[-400:]
    if estado == "concluido":
        meta = _json(pasta_job / "saida" / "fala.json")
        arquivo = meta.get("arquivo")
        audio = pasta_job / "saida" / arquivo if isinstance(arquivo, str) and AUDIO_SAIDA.fullmatch(arquivo) else None
        if audio is None or not audio.is_file():
            saida.update(estado="erro", mensagem="a fala terminou sem áudio")
        else:
            url = f"/painel/voz/saida/{job_id}/{arquivo}"
            saida.update(url=url, baixar=url + "?baixar=1", picos=picos(audio, BARRAS_FALA),
                         duracao_s=meta.get("duracao_s"), semente=meta.get("semente"),
                         texto_falado=meta.get("texto_falado"),
                         avisos=[str(a) for a in meta.get("avisos") or []][:10])
    marcas = historico.ler(pasta_job) or {}
    saida["preferida"] = bool(marcas.get("preferida"))
    saida["guardado"] = bool(marcas.get("guardado"))
    return saida


def catalogo_para_tela(dados: dict[str, Any]) -> dict[str, Any]:
    """vozes.json do motor -> o que a tela precisa (nome, motor, descrição curta, amostra global para ouvir)."""
    vozes = []
    for v in dados.get("vozes") or []:
        if not isinstance(v, dict) or not isinstance(v.get("nome"), str):
            continue
        omni = v.get("tipo") == "omnivoice"
        item: dict[str, Any] = {"nome": v["nome"], "motor": "omnivoice" if omni else "voicebox",
                                "sub": descritores(v) if omni else str(v.get("descricao") or "")[:80]}
        amostra = v.get("amostra")
        if omni and isinstance(amostra, str) and amostra.startswith("amostras/") and ".." not in amostra.split("/"):
            item["tocar"] = "/painel/amostra/" + amostra.removeprefix("amostras/")
        vozes.append(item)
    vozes.sort(key=lambda x: (x["motor"] != "omnivoice", x["nome"].casefold()))
    tags = dados.get("tags")
    return {"vozes": vozes, "tags": tags if isinstance(tags, dict) else None}


def _opcoes_estilo() -> str:
    """Todos os estilos visíveis; só os de ESTILOS_LIGADOS escolhíveis (os outros esperam a aprovação de ouvido)."""
    return "".join(
        f'<option value="{_e(e)}">{_e(e.capitalize())}</option>' if e in ESTILOS_LIGADOS else
        f'<option value="{_e(e)}" disabled title="{AGUARDANDO_APROVACAO}">{_e(e.capitalize())} '
        f'({AGUARDANDO_APROVACAO})</option>' for e in ESTILOS)


def corpo_criar_voz(cliente: ClienteAtivo, voz_inicial: str, csrf_token: str) -> str:
    sem_cliente = "" if cliente.id else (
        '<p class="aviso" id="voz-sem-cliente">Escolha um cliente no seletor para gerar: a pronúncia e as vozes '
        'são dele. <button type="button" class="botao-sec" id="voz-escolher">Escolher cliente</button></p>')
    return f"""<section id="estudio-voz" data-csrf="{_e(csrf_token)}" data-cliente="{_e(cliente.id or '')}"
 data-nome-cliente="{_e(cliente.nome)}" data-max-vozes="{MAX_VOZES}" data-max-caracteres="{MAX_CARACTERES}"
 data-voz-inicial="{_e(voz_inicial)}">
<p class="aviso" id="voz-aviso" role="alert" hidden></p>{sem_cliente}
<div class="voz-grade">
<div class="voz-principal">
<label for="voz-texto" class="voz-rotulo">Roteiro</label>
<div class="voz-paleta" id="voz-paleta" role="toolbar" aria-label="Tags do roteiro: clique para inserir no cursor ou arraste até o ponto do texto"></div>
<div class="voz-editor"><div class="voz-espelho" id="voz-espelho" aria-hidden="true"></div>
<textarea id="voz-texto" maxlength="{MAX_CARACTERES}" rows="9" spellcheck="true"
 placeholder="Escreva como se fala. Digite [ para ver as tags."></textarea>
<ul class="voz-menu" id="voz-menu" role="listbox" aria-label="Tags" hidden></ul></div>
<div class="voz-linha-info"><span id="voz-conta" aria-live="polite">0 / {MAX_CARACTERES}</span>
<span id="voz-problemas" class="voz-problemas" aria-live="polite"></span></div>
<div class="voz-ajustes">
<label>Velocidade <input type="range" id="voz-vel" min="{VELOCIDADE_MIN}" max="{VELOCIDADE_MAX}" step="0.05" value="1"
 aria-describedby="voz-vel-valor"> <output id="voz-vel-valor">1,00</output></label>
<label>Estilo <select id="voz-estilo">{_opcoes_estilo()}</select></label>
<span class="sub" id="voz-estilo-nota" hidden>Estilo só nas vozes do Voicebox; nas OmniVoice fica desligado.</span>
</div>
<div class="voz-acoes"><span id="voz-sel" class="voz-sel" aria-live="polite">Nenhuma voz escolhida</span>
<button type="button" id="voz-gerar" disabled>Gerar</button></div>
<div class="voz-confirma" id="voz-confirma" role="alertdialog" aria-labelledby="voz-confirma-tit" hidden>
<p id="voz-confirma-tit"><b>Algumas tags não vão funcionar:</b></p><ul id="voz-confirma-lista"></ul>
<button type="button" id="voz-confirma-sim">Gerar assim mesmo</button>
<button type="button" class="botao-sec" id="voz-confirma-nao">Voltar ao texto</button></div>
<h2 id="voz-comp-tit" hidden>Comparar</h2>
<button type="button" class="botao-sec" id="voz-de-novo" hidden>Gerar de novo (outra semente)</button>
<ol class="voz-linhas" id="voz-linhas" aria-labelledby="voz-comp-tit"></ol>
</div>
<aside class="voz-lateral">
<h2>Vozes <span class="sub">(até {MAX_VOZES})</span></h2>
<input type="search" id="voz-busca" placeholder="Buscar voz" aria-label="Buscar voz">
<div class="voz-filtros" role="group" aria-label="Motor"><button type="button" class="chip ativo" data-motor="">Todas</button>
<button type="button" class="chip" data-motor="omnivoice">OmniVoice</button>
<button type="button" class="chip" data-motor="voicebox">Voicebox</button></div>
<ul class="voz-lista" id="voz-lista" aria-label="Vozes"><li class="sub">Carregando as vozes…</li></ul>
<h2>Pronúncia <span class="sub" id="voz-pron-n"></span></h2>
<div class="voz-pron" id="voz-pron"></div>
<button type="button" class="botao-sec" id="voz-pron-add">Adicionar pela seleção do texto</button>
<form id="voz-pron-form" hidden><label>Termo <input name="termo" maxlength="80" required></label>
<label>Falar como <input name="falar_como" maxlength="120" required></label>
<button type="submit">Salvar</button></form>
</aside></div></section>"""


CSS_VOZ = """
.voz-grade { display:grid; grid-template-columns:minmax(0,1fr) 300px; gap:24px; }
@media (max-width: 900px) { .voz-grade { grid-template-columns:1fr; } }
.voz-rotulo { font-weight:600; display:block; margin-bottom:6px; }
.voz-paleta { display:flex; flex-wrap:wrap; gap:6px; margin-bottom:8px; }
.voz-paleta button { min-height:32px; padding:2px 10px; border-radius:16px; cursor:grab; }
.voz-paleta button[aria-disabled="true"] { opacity:.45; cursor:not-allowed; }
.voz-editor { position:relative; }
.voz-espelho, #voz-texto { font:16px/1.6 var(--fonte); padding:12px; margin:0; border:1px solid transparent;
  white-space:pre-wrap; overflow-wrap:break-word; box-sizing:border-box; width:100%; letter-spacing:normal; }
.voz-espelho { position:absolute; inset:0; color:transparent; overflow:hidden; pointer-events:none; }
#voz-texto { position:relative; background:transparent; border-color:var(--borda); min-height:220px; resize:vertical;
  color:var(--texto); caret-color:var(--texto); }
.voz-espelho mark { color:transparent; border-radius:10px; padding:0; box-shadow:0 0 0 2px var(--tag-cor) inset;
  background:color-mix(in srgb, var(--tag-cor) 22%, transparent); }
.tag-pausa { --tag-cor:#3b82f6; } .tag-som { --tag-cor:#a855f7; } .tag-pronuncia { --tag-cor:#16a34a; }
.tag-emocao { --tag-cor:#f59e0b; } .tag-desconhecida { --tag-cor:#dc2626; }
.voz-espelho mark.tag-ruim { text-decoration:underline wavy #dc2626; text-decoration-color:#dc2626; }
.voz-menu { position:absolute; z-index:5; list-style:none; margin:0; padding:4px; background:var(--cartao);
  border:1px solid var(--borda); border-radius:8px; min-width:200px; }
.voz-menu li { padding:6px 10px; border-radius:6px; cursor:pointer; }
.voz-menu li[aria-selected="true"] { background:var(--elevado); }
.voz-menu li[aria-disabled="true"] { opacity:.5; }
.voz-linha-info { display:flex; justify-content:space-between; gap:12px; font-size:13px; color:var(--suave); }
.voz-problemas { color:#b91c1c; }
.voz-ajustes, .voz-acoes { display:flex; flex-wrap:wrap; gap:12px 20px; align-items:center; margin:12px 0; }
.voz-acoes #voz-gerar { margin-left:auto; min-height:44px; }
.voz-linhas { list-style:none; padding:0; display:grid; gap:8px; }
.voz-linhas li { display:grid; grid-template-columns:150px minmax(0,1fr) auto; gap:12px; align-items:center;
  padding:10px 12px; border:1px solid var(--borda); border-radius:8px; }
.voz-linhas li.falhou { border-color:#dc2626; }
.voz-linhas canvas { width:100%; height:44px; cursor:pointer; }
.voz-linhas .acoes button { min-width:40px; min-height:40px; }
.voz-linhas button[aria-pressed="true"] { background:var(--primaria); color:var(--sobre-primaria); }
.voz-lista { list-style:none; padding:0; max-height:420px; overflow:auto; }
.voz-lista li { display:flex; gap:8px; align-items:center; padding:4px 0; }
.voz-lista label { flex:1; min-height:36px; display:flex; flex-direction:column; justify-content:center; }
.voz-pron { display:flex; flex-wrap:wrap; gap:6px; margin-bottom:8px; }
.voz-pron .chip button { margin-left:4px; border:0; background:none; cursor:pointer; }
.voz-confirma { border:1px solid #f59e0b; border-radius:8px; padding:12px; margin:8px 0; }
"""
