"""Prova das tags (revisão da parte C, 12/12/2026): ~32 entradas malucas pelo MotorVoz.processar, nos 3 modos
(pt normalizado, normalizar:false, idioma en) e nas 2 vozes (OmniVoice e Voicebox). Nenhum texto enviado ao modelo
tem [ ] { } | nem 【】, exceto os tokens OmniVoice dos sons liberados que o motor pôs de propósito (um por som no
fala.json), e só em voz OmniVoice. Nenhuma marca interna (xq…xq) vaza."""
import json

import pytest

from motor import voz as modulo_voz
from motor.base import ErroDeJob, Job
from motor.tags import SONS, SONS_LIBERADOS
from motor.voz import MotorVoz

CASOS = [
    "Olá {a|[laughter]} mundo",
    "Olá {a|[sigh]} mundo",
    "Olá [a[pausa]b] mundo",
    "Olá [sem fechar mundo",
    "Olá {a|b sem fechar",
    "Olá [pausa][pausa] mundo",
    "Olá[pausa]mundo",
    "Olá [PAUSA] mundo [Risada] fim",
    "Olá [Pausa Longa] mundo",
    "Eu ri [ ôh! ] muito",
    "Eu ri [ôh !] muito",
    "[animado]Olá mundo",
    "Olá {SGT|} mundo",
    "Olá {|ésse} mundo",
    "Olá { |ésse} mundo",
    "Olá {a|b|c} mundo",
    "Olá {a|[pausa]} mundo",
    "Olá {[pausa]|x} mundo",
    "Olá [" + "x" * 90 + "] mundo",
    "Olá ] solto [ mundo",
    "Olá [laughter] mundo",
    "Olá xqsomrisadaxq mundo",
    "Olá xqproaxq mundo",
    "Olá {a|b}{c|d} mundo",
    "Olá [risada] mundo [/risada]",
    "Olá\n[pausa\n] mundo",
    "Olá [ãh?]mundo",
    "Olá {R$|reais} 10",
    "Ah [hmm] bem",
    "Olá {a\n|b} mundo",
    "Olá 【pausa】 mundo",
    "Olá ［pausa］ mundo",
    "Oi [pausa] [risada] [pausa] tchau",
    "Olá [risada] xqsomrisadaxq mundo",
]
MODOS = {"pt": {}, "sem-normalizar": {"normalizar": False}, "en": {"idioma": "en"}}
VOZES = {"omnivoice": "Cubo Doce 1", "voicebox": "David"}
TOKENS = [SONS[nome][1] for nome in SONS_LIBERADOS]
PROIBIDOS = "[]{}|【】［］"


@pytest.fixture(autouse=True)
def _sem_ffprobe(monkeypatch):
    """A duração do arquivo final não importa aqui: sem subprocesso, os 200 casos rodam em segundos."""
    monkeypatch.setattr(modulo_voz, "_duracao", lambda audio: 1.0)


@pytest.mark.parametrize("texto", CASOS)
@pytest.mark.parametrize("modo", MODOS)
@pytest.mark.parametrize("tipo", VOZES)
def test_nada_cru_chega_ao_modelo(texto, modo, tipo, cliente_falso, desenhista_falso, tmp_path):
    motor = MotorVoz(cliente_falso, timeout_s=30, intervalo_s=0.01, desenhista=desenhista_falso,
                     pronuncia_dir=tmp_path / "pronuncia")
    pasta = tmp_path / "trabalho" / "j"
    (pasta / "saida").mkdir(parents=True)
    job = Job(id="j", capacidade="falar", entradas=[],
              parametros={"voz": VOZES[tipo], "texto": texto, **MODOS[modo]}, pasta=pasta)
    try:
        motor.processar(job, lambda *a: None)
    except ErroDeJob as erro:  # recusar é aceitável; deixar passar cru, não
        assert erro.codigo == "ENTRADA_INVALIDA", erro
        return
    if tipo == "omnivoice":
        enviados = [f["texto"] for f in desenhista_falso.falas]
        assert cliente_falso.pedidos == []
    else:
        enviados = [p["text"] for p in cliente_falso.pedidos]
        assert desenhista_falso.falas == []
    assert enviados
    sons = json.loads((job.saida / "fala.json").read_text(encoding="utf-8")).get("tags", {}).get("sons", [])
    tokens = 0
    for enviado in enviados:
        limpo = enviado
        if tipo == "omnivoice":
            for token in TOKENS:
                tokens += limpo.count(token)
                limpo = limpo.replace(token, " ")
        assert not any(c in limpo for c in PROIBIDOS), f"cru: {enviado!r}"
        assert "xq" not in limpo.casefold(), f"marca vazou: {enviado!r}"
        assert limpo.strip(), f"trecho sem palavras: {enviado!r}"
    assert tokens == len(sons), f"token que o motor não pôs: {enviados!r} (sons {sons})"
