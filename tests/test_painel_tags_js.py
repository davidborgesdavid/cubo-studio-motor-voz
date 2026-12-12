"""tags.js: a parte pura (analisar, problemas, espelhoHTML, opcoes) roda no node; a tela usa a mesma."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

TAGS = Path(__file__).resolve().parents[1] / "src" / "studio_api" / "painel" / "estatico" / "tags.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="sem node no PATH")


def rodar(expressao: str):
    codigo = f"const T = require({json.dumps(str(TAGS))}); process.stdout.write(JSON.stringify({expressao}));"
    return json.loads(subprocess.run(["node", "-e", codigo], capture_output=True, text=True, check=True,
                                     encoding="utf-8").stdout)


def test_analisar_reconhece_os_tipos():
    r = rodar('T.analisar("Oi [pausa] eu [risada] {SGT|ésse} [animado]x[/animado] [xyz] [Pausa  Longa]")')
    assert [(t["texto"], t["tipo"]) for t in r] == [
        ("[pausa]", "pausa"), ("[risada]", "som"), ("{SGT|ésse}", "pronuncia"), ("[animado]", "emocao"),
        ("[/animado]", "emocao"), ("[xyz]", "desconhecida"), ("[Pausa  Longa]", "pausa")]
    sons = rodar('T.analisar("a [ôh!] b [ãh?] c [hmm] d [surpresa] e [pergunta] f [surprise-wa]")')
    assert [(t["texto"], t["tipo"], t["som"]) for t in sons] == [
        ("[ôh!]", "som", "surpresa"), ("[ãh?]", "som", "pergunta"), ("[hmm]", "som", "desagrado"),
        ("[surpresa]", "som", "surpresa"), ("[pergunta]", "som", "pergunta"), ("[surprise-wa]", "desconhecida", "")]


def test_problemas_conforme_as_vozes_e_os_liberados():
    texto = json.dumps("A [risada] b [suspiro] c [calmo]x[/calmo] [oi]")
    so_omni = rodar(f'T.problemas({texto}, {{liberados: ["risada"], algumVoicebox: false}})')
    assert rodar('T.problemas("a [ôh!] b", {liberados: ["surpresa"], algumVoicebox: false})') == []
    assert so_omni == ["[suspiro] ainda não foi liberado: sai do texto",
                       "[calmo] ainda não está disponível: o trecho sai com a voz normal",
                       "tag desconhecida [oi]: sai do texto"]
    misto = rodar(f'T.problemas({texto}, {{liberados: ["risada", "suspiro"], algumVoicebox: true}})')
    assert "[risada] só funciona nas vozes OmniVoice: sai do texto nas outras" in misto


def test_espelho_escapa_e_marca():
    html = rodar('T.espelhoHTML("<b> [pausa] [xyz]", {liberados: [], algumVoicebox: false})')
    assert html.startswith("&lt;b&gt; ")
    assert '<mark class="tag tag-pausa">[pausa]</mark>' in html
    assert '<mark class="tag tag-desconhecida tag-ruim">[xyz]</mark>' in html


def test_opcoes_da_paleta():
    catalogo = json.dumps({"pausas": [{"tag": "pausa", "segundos": 0.4}, {"tag": "pausa longa", "segundos": 1}],
                           "pronuncia": "{termo|pronúncia}",
                           "sons": [{"tag": "risada", "nome": "risada", "liberado": True},
                                    {"tag": "ôh!", "nome": "surpresa", "liberado": False}],
                           "emocoes": [{"tag": "animado", "disponivel": False}]})
    omni = rodar(f"T.opcoes({catalogo}, {{soVoicebox: false}})")
    assert [(o["inserir"], o["desligado"]) for o in omni] == [
        ("[pausa]", False), ("[pausa longa]", False), ("{termo|pronúncia}", False), ("[risada]", False),
        ("[animado]", True)]
    voicebox = rodar(f"T.opcoes({catalogo}, {{soVoicebox: true}})")
    assert [o["desligado"] for o in voicebox if o["tipo"] == "som"] == [True]
    assert rodar("T.opcoes(null, {soVoicebox: false})")[0]["inserir"] == "[pausa]"   # sem motor: o básico


def test_menu_fecha_com_colchete_no_filtro():
    assert rodar('["pau", "", "pausa l"].map(T.menuFecha)') == [False, False, False]
    assert rodar('["pausa]", "]", "a] b"].map(T.menuFecha)') == [True, True, True]


def test_faixa_sempre_com_inicio_antes_do_fim():
    assert rodar("T.faixa(3, 7)") == [3, 7]
    assert rodar("T.faixa(7, 3)") == [3, 7]
    assert rodar("T.faixa(-1, 2)") == [0, 2]


def test_menu_fecha_no_clique_nas_setas_laterais_e_ao_perder_o_foco():
    js = TAGS.read_text(encoding="utf-8")
    assert "'ArrowLeft'" in js and "'ArrowRight'" in js
    assert re.search(r"texto\.addEventListener\('click'", js) and re.search(r"addEventListener\('blur'", js)
    assert "setSelectionRange(abertoEm" not in js            # sempre pela faixa protegida
