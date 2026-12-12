"""Laboratório do motor de voz: testa no OmniVoice BR-PT (CPU) jeitos de variar energia/estilo dentro de um roteiro.

Roda num container à parte (docker-compose.laboratorio.yml), sem GPU, com as vozes e os pesos só leitura. Grava em
/lab/voz-<AAAA-MM-DDTHHMMZ>/: um WAV por caso, indice.json, ouvir.html (players lado a lado), rodada.log e resumo.txt.

Casos (por voz):
  01 base               texto inteiro, sem nada
  02 tag-pt             "[animado] … [calmo] …" no texto (esperado: lido ou ignorado)
  03 tag-en             "[excited] … [calm] …" no texto
  04 instruct           instruct="excited" junto com a clonagem (esperado: ValueError, lista fechada)
  05 trechos-velocidade trecho animado 1,12× e calmo 0,92×, emendados com silêncio
  06 ref-animada        gera uma referência animada COM a própria voz e usa ela no trecho animado
  07 pausa-pontuacao    "..." no texto, postprocess_output=False
  08 pausa-emenda       mesmo texto em dois pedaços + 0,8 s de silêncio
  10+ tags não verbais  (só na 1ª voz) no meio da frase, mais "[risada]" em português
Variáveis: LAB_VOZES (nomes separados por vírgula; padrão: 1 feminina + 1 masculina compartilhadas), LAB_SEMENTE.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

sys.path.insert(0, "/desenhista")
import vozes as V  # noqa: E402

MODELO = os.environ.get("DESENHISTA_MODELO", "edwixx/omnivoice-brpt-v15")
VOZES_DIR = Path(os.environ.get("DESENHISTA_VOZES", "/studio/vozes-omni"))
SEMENTE = int(os.environ.get("LAB_SEMENTE", "42"))
TAXA = 24000
SAIDA = Path("/lab") / f"voz-{datetime.now(UTC):%Y-%m-%dT%H%MZ}"

ANIMADO = "Últimas vagas com desconto! Chama a gente no WhatsApp agora mesmo!"
CALMO = "Se preferir, a gente te explica com calma como funciona, sem pressa nenhuma."
REF_ANIMADA = "Nossa, que notícia incrível! Eu não acredito, isso é maravilhoso demais, vamos comemorar!"
PAUSA_A, PAUSA_B = "Chama a gente no WhatsApp.", "Ou, se preferir, agende uma conversa."
TAGS = [
    ("laughter", "Olha, eu achei que ia ser caro [laughter] mas não é não, viu?"),
    ("sigh", "Eu sei que a rotina é corrida [sigh] e por isso a gente resolve pra você."),
    ("surprise-oh", "Você ainda não conhece o plano novo? [surprise-oh] Então presta atenção."),
    ("question-ah", "E aí, vai deixar pra depois [question-ah] ou vai garantir a sua vaga?"),
    ("dissatisfaction-hnn", "Pagar caro por pouco resultado [dissatisfaction-hnn] não dá mais, né?"),
    ("risada-pt", "Olha, eu achei que ia ser caro [risada] mas não é não, viu?"),
]

SAIDA.mkdir(parents=True, exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                    handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(SAIDA / "rodada.log")])
log = logging.getLogger("lab-voz")
indice: list[dict] = []
resumo: list[str] = []


def semear() -> None:
    torch.manual_seed(SEMENTE)
    np.random.seed(SEMENTE)


def silencio(s: float) -> np.ndarray:
    return np.zeros(int(TAXA * s), dtype=np.float32)


def mono(audio) -> np.ndarray:
    a = audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio)
    return a.astype(np.float32).reshape(-1)


def gravar(nome: str, audio: np.ndarray) -> str:
    arq = f"{nome}.wav"
    sf.write(SAIDA / arq, audio, TAXA, subtype="PCM_16")
    return arq


def caso(voz: str, codigo: str, descricao: str, texto: str, fn) -> None:
    nome = f"{voz}-{codigo}"
    t0 = time.monotonic()
    try:
        audio = fn()
        arq = gravar(nome, audio)
        seg = round(time.monotonic() - t0, 1)
        dur = round(len(audio) / TAXA, 2)
        indice.append({"voz": voz, "caso": codigo, "descricao": descricao, "texto": texto, "arquivo": arq,
                       "duracao_s": dur, "gerou_em_s": seg})
        resumo.append(f"{nome} ok {dur}s de áudio em {seg}s")
        log.info("ok %s (%.1fs de áudio em %.1fs)", nome, dur, seg)
    except Exception as erro:  # o caso que falha é resultado também (ex.: instruct fora da lista)
        msg = f"{type(erro).__name__}: {erro}"[:400]
        indice.append({"voz": voz, "caso": codigo, "descricao": descricao, "texto": texto, "erro": msg})
        resumo.append(f"{nome} FALHOU {msg}")
        log.error("FALHOU %s: %s\n%s", nome, msg, traceback.format_exc(limit=3))


def escolher_vozes() -> list[dict]:
    todas = V.listar(VOZES_DIR)
    log.info("vozes no disco: %s", ", ".join(f"{v['voz_id']} ({v.get('descricao', '')[:40]})" for v in todas))
    pedidas = [n.strip() for n in os.environ.get("LAB_VOZES", "").split(",") if n.strip()]
    if pedidas:
        return [v for v in todas if v["nome"] in pedidas or v["voz_id"] in pedidas]
    comp = [v for v in todas if v["cliente"] == V.COMPARTILHADAS]
    fem = next((v for v in comp if "female" in str(v.get("descricao", "")).lower()
                or "feminin" in str(v.get("descricao", "")).lower()), None)
    mas = next((v for v in comp if v is not fem and ("male" in str(v.get("descricao", "")).lower().replace("female", "")
                                                    or "masculin" in str(v.get("descricao", "")).lower())), None)
    return [v for v in (fem, mas) if v] or comp[:2]


def main() -> None:
    log.info("torch %s, threads %d, saída %s", torch.__version__, torch.get_num_threads(), SAIDA)
    from omnivoice import OmniVoice

    t0 = time.monotonic()
    modelo = OmniVoice.from_pretrained(MODELO, device_map="cpu", dtype=torch.float32)
    log.info("modelo carregado em %.0fs", time.monotonic() - t0)
    escolhidas = escolher_vozes()
    if not escolhidas:
        raise SystemExit("nenhuma voz encontrada")
    for i, v in enumerate(escolhidas):
        pasta = V.resolver(VOZES_DIR, voz_id=v["voz_id"], cliente=v["cliente"])
        pasta_ref, meta = V.referencia(pasta)
        nome = V.slug(v["nome"])
        log.info("== voz %s (%s), referência %s", v["nome"], v["voz_id"], pasta_ref)
        prompt = modelo.create_voice_clone_prompt(ref_audio=str(pasta_ref / "referencia.wav"),
                                                  ref_text=meta["texto_referencia"])

        def gerar(texto: str, p=prompt, **extra) -> np.ndarray:
            semear()
            return mono(modelo.generate(text=texto, language="pt", voice_clone_prompt=p, **extra)[0])

        inteiro = f"{ANIMADO} {CALMO}"
        caso(nome, "01-base", "texto inteiro, sem marcação", inteiro, lambda: gerar(inteiro))
        t = f"[animado] {ANIMADO} [calmo] {CALMO}"
        caso(nome, "02-tag-pt", "tags de emoção em português no texto", t, lambda t=t: gerar(t))
        t = f"[excited] {ANIMADO} [calm] {CALMO}"
        caso(nome, "03-tag-en", "tags de emoção em inglês no texto (estilo ElevenLabs)", t, lambda t=t: gerar(t))
        caso(nome, "04-instruct", "instruct='excited' junto com a clonagem", inteiro,
             lambda: gerar(inteiro, instruct="excited"))
        caso(nome, "05-trechos-velocidade", "trecho animado 1,12× + calmo 0,92×, emendados", inteiro,
             lambda: np.concatenate([gerar(ANIMADO, speed=1.12), silencio(0.3), gerar(CALMO, speed=0.92)]))

        ref_audio = gerar(REF_ANIMADA)
        arq_ref = gravar(f"{nome}-06a-referencia-animada", ref_audio)
        indice.append({"voz": nome, "caso": "06a-referencia-animada", "descricao": "referência animada gerada com a própria voz",
                       "texto": REF_ANIMADA, "arquivo": arq_ref, "duracao_s": round(len(ref_audio) / TAXA, 2)})
        prompt_animado = modelo.create_voice_clone_prompt(ref_audio=str(SAIDA / arq_ref), ref_text=REF_ANIMADA)
        caso(nome, "06-ref-animada", "trecho animado com a referência animada + calmo com a original", inteiro,
             lambda: np.concatenate([gerar(ANIMADO, p=prompt_animado), silencio(0.3), gerar(CALMO)]))

        t = f"{PAUSA_A} ... {PAUSA_B}"
        caso(nome, "07-pausa-pontuacao", "reticências no texto, sem cortar silêncios", t,
             lambda t=t: gerar(t, postprocess_output=False))
        caso(nome, "08-pausa-emenda", "dois pedaços + 0,8 s de silêncio", t,
             lambda: np.concatenate([gerar(PAUSA_A), silencio(0.8), gerar(PAUSA_B)]))
        if i == 0:
            for k, (tag, frase) in enumerate(TAGS):
                caso(nome, f"{10 + k}-tag-{tag}", f"tag não verbal [{tag}] no meio da frase", frase,
                     lambda f=frase: gerar(f))
            semear()
            caso(nome, "16-sem-clone-laughter", "[laughter] sem clonagem (voice design 'female')", TAGS[0][1],
                 lambda: mono(modelo.generate(text=TAGS[0][1], language="pt", instruct="female")[0]))
        (SAIDA / "indice.json").write_text(json.dumps(indice, ensure_ascii=False, indent=2), encoding="utf-8")


ANIMADO_NEUTRO = "Últimas vagas com desconto. Chama a gente no WhatsApp agora mesmo."
GRUPOS_CEGOS = [  # (grupo, frase, variantes [(rótulo verdadeiro, prefixo)])
    ("animado", ANIMADO_NEUTRO, [("sem tag", ""), ("[excited]", "[excited] "), ("[happy]", "[happy] ")]),
    ("calmo", CALMO, [("sem tag", ""), ("[calm]", "[calm] ")]),
]


def main_tags_inicio() -> None:
    """Rodada 2: tag de emoção só no começo do trecho, 3 sementes, rótulos embaralhados (teste às cegas)."""
    import random

    from omnivoice import OmniVoice

    global SEMENTE
    modelo = OmniVoice.from_pretrained(MODELO, device_map="cpu", dtype=torch.float32)
    v = escolher_vozes()[0]
    pasta_ref, meta = V.referencia(V.resolver(VOZES_DIR, voz_id=v["voz_id"], cliente=v["cliente"]))
    prompt = modelo.create_voice_clone_prompt(ref_audio=str(pasta_ref / "referencia.wav"), ref_text=meta["texto_referencia"])
    nome = V.slug(v["nome"])
    sorteio = random.Random(7)
    for grupo, frase, variantes in GRUPOS_CEGOS:
        for semente in (1, 2, 3):
            SEMENTE = semente
            letras = list("ABC"[: len(variantes)])
            sorteio.shuffle(letras)
            for (rotulo, prefixo), letra in zip(variantes, letras):
                texto = prefixo + frase
                caso(nome, f"{grupo}-s{semente}-{letra}", rotulo, texto,
                     lambda t=texto: (semear(), mono(modelo.generate(text=t, language="pt", voice_clone_prompt=prompt)[0]))[1])
        (SAIDA / "indice.json").write_text(json.dumps(indice, ensure_ascii=False, indent=2), encoding="utf-8")


def pagina() -> None:
    linhas = []
    for item in indice:
        tocar = (f'<audio controls preload="none" src="{item["arquivo"]}"></audio>' if item.get("arquivo")
                 else f'<span class="erro">{item["erro"]}</span>')
        linhas.append(f'<tr><td>{item["voz"]}</td><td><b>{item["caso"]}</b><br><small>{item["descricao"]}</small></td>'
                      f'<td><small>{item["texto"]}</small></td><td>{tocar}</td></tr>')
    (SAIDA / "ouvir.html").write_text(
        "<!doctype html><meta charset='utf-8'><title>Laboratório de voz</title><style>body{font:14px system-ui;"
        "margin:24px}td{border-bottom:1px solid #ddd;padding:8px;vertical-align:top}.erro{color:#b42318}</style>"
        "<h1>Laboratório de voz</h1><table>" + "".join(linhas) + "</table>", encoding="utf-8")


if __name__ == "__main__":
    inicio = time.monotonic()
    try:
        main_tags_inicio() if os.environ.get("LAB_MODO") == "tags-inicio" else main()
        status = "ok"
    except Exception:
        log.error("rodada interrompida:\n%s", traceback.format_exc())
        status = "FALHOU"
    pagina()
    (SAIDA / "indice.json").write_text(json.dumps(indice, ensure_ascii=False, indent=2), encoding="utf-8")
    (SAIDA / "resumo.txt").write_text(f"rodada {status} em {time.monotonic() - inicio:.0f}s\n" + "\n".join(resumo) + "\n",
                                      encoding="utf-8")
    log.info("fim: %s", status)
