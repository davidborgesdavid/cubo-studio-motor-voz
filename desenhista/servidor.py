"""desenhista: OmniVoice BR-PT (vozes com sotaque brasileiro), atrás de uma API mínima. Só o motor-voz chama.

Substituiu o Qwen3-TTS VoiceDesign (04/12/2026): o Qwen soou estrangeiro em qualquer descrição; o fine-tune
brasileiro do OmniVoice (edwixx/omnivoice-brpt-v15) soou nativo nos testes de ouvido. Pesos CC-BY-NC: uso
interno do time, nada comercial.

    POST   /desenhar       {"descricao", "texto", "idioma", "semente"} -> audio/wav  (voz nova por descrição)
    GET    /vozes          vozes salvas (cada uma com o "cliente" dono e o "voz_id" = "grupo/slug")
    POST   /vozes          multipart: nome, texto_referencia, descricao, idioma, cliente, audio (WAV) -> cria a voz
    DELETE /vozes/{nome}
    POST   /falar          {"voz", "voz_id"?, "cliente"?, "texto", "idioma", "semente", "velocidade"?} -> audio/wav
    POST   /descarregar    tira o modelo da GPU
    GET    /health

Voz salva = um áudio de referência + o texto exato dele (clonagem), em VOZES_DIR/<cliente>/<voz>/ (pastas e regra
de acesso em vozes.py). O nome é único entre todos os clientes. O /falar usa a voz do `voz_id` se vier, senão
procura o nome; nos dois casos só entre as do `cliente` e as compartilhadas (sem `cliente`, só as compartilhadas).
Assim o timbre fica igual em qualquer texto; gerar tudo por descrição mudaria a voz a cada fala. O modelo carrega
no primeiro pedido e sai da GPU sozinho depois de VOZ_DESCARREGAR_APOS_S sem uso (padrão 600; 0 desliga). O /health
informa em `vram_mb` a VRAM que o processo segura agora: a central desconta isso do que o job precisa.
"""
from __future__ import annotations

import gc
import io
import json
import logging
import os
import shutil
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import soundfile as sf
import torch
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

import ocioso as O
import vozes as V

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("desenhista")

MODELO = os.environ.get("DESENHISTA_MODELO", "edwixx/omnivoice-brpt-v15")
OCIOSO_S = O.descarregar_apos_s(os.environ)
VOZES_DIR = Path(os.environ.get("DESENHISTA_VOZES", "/studio/vozes-omni"))
TAXA = 24000
COMPARTILHADAS = V.COMPARTILHADAS
IDIOMAS = {"pt", "en", "es", "fr", "de", "it", "ru", "ja", "ko", "zh"}

# Atributos que o OmniVoice entende (omnivoice/utils/voice_design.py): lista fechada, separada por vírgula, no
# máximo um por grupo. Aceita também os nomes em português abaixo.
GRUPOS = [
    ("gênero", ["male", "female"]),
    ("idade", ["child", "teenager", "young adult", "middle-aged", "elderly"]),
    ("tom", ["very low pitch", "low pitch", "moderate pitch", "high pitch", "very high pitch"]),
    ("estilo", ["whisper"]),
    ("sotaque", ["portuguese accent", "american accent", "british accent"]),
]
PORTUGUES = {
    "masculino": "male", "masculina": "male", "homem": "male",
    "feminino": "female", "feminina": "female", "mulher": "female",
    "criança": "child", "crianca": "child", "adolescente": "teenager",
    "jovem": "young adult", "adulto": "middle-aged", "adulta": "middle-aged",
    "meia-idade": "middle-aged", "meia idade": "middle-aged", "idoso": "elderly", "idosa": "elderly",
    "muito grave": "very low pitch", "grave": "low pitch", "médio": "moderate pitch", "media": "moderate pitch",
    "médio tom": "moderate pitch", "média": "moderate pitch", "medio": "moderate pitch",
    "agudo": "high pitch", "aguda": "high pitch", "muito agudo": "very high pitch", "muito aguda": "very high pitch",
    "sussurro": "whisper", "sussurrando": "whisper",
    "sotaque brasileiro": "portuguese accent", "sotaque português": "portuguese accent",
}


def normalizar_descricao(descricao: str) -> str:
    """'feminina, jovem, aguda' -> 'female, young adult, high pitch'. Erro (ValueError) se sobrar algo desconhecido."""
    escolhidos: dict[str, str] = {}
    for parte in descricao.split(","):
        termo = " ".join(parte.strip().lower().split())
        if not termo:
            continue
        termo = PORTUGUES.get(termo, termo)
        grupo = next((g for g, opcoes in GRUPOS if termo in opcoes), None)
        if grupo is None:
            raise ValueError(f"atributo desconhecido: {parte.strip()!r}")
        if grupo in escolhidos and escolhidos[grupo] != termo:
            raise ValueError(f"dois valores de {grupo}: {escolhidos[grupo]!r} e {termo!r}")
        escolhidos[grupo] = termo
    if not escolhidos:
        raise ValueError("descrição vazia")
    return ", ".join(escolhidos[g] for g, _ in GRUPOS if g in escolhidos)


def ajuda_descricao() -> str:
    grupos = "; ".join(f"{g}: {', '.join(o)}" for g, o in GRUPOS)
    return (f"descrição = atributos separados por vírgula, um por grupo ({grupos}). Em português: masculino/"
            "feminina, criança, adolescente, jovem, adulto, idoso, muito grave, grave, médio, agudo, muito agudo, "
            "sussurro, sotaque brasileiro")


class PedidoDesenho(BaseModel):
    descricao: str = Field(min_length=1, max_length=300)
    texto: str = Field(min_length=1, max_length=2000)
    idioma: str = "pt"
    semente: int = Field(default=0, ge=0, le=2**31 - 1)


class PedidoFala(BaseModel):
    voz: str = Field(min_length=1, max_length=100)
    texto: str = Field(min_length=1, max_length=50000)
    idioma: str = "pt"
    semente: int = Field(default=0, ge=0, le=2**31 - 1)
    velocidade: float | None = Field(default=None, ge=0.5, le=2.0)  # sem ela: a padrão do voz.json
    voz_id: str | None = Field(default=None, max_length=140)  # "grupo/slug", resolvido pelo motor
    cliente: str | None = Field(default=None, max_length=50)  # sem ele: só vozes compartilhadas


_trava = threading.Lock()
_modelo = None
# (pasta, mtime_ns, tamanho da referência) -> VoiceClonePrompt (evita recodificar a referência a cada fala)
_prompts: dict[tuple[str, int, int], object] = {}
_ultimo_uso = time.monotonic()


def _carregar():
    global _modelo
    if _modelo is None:
        from omnivoice import OmniVoice

        log.info("carregando %s", MODELO)
        _modelo = OmniVoice.from_pretrained(MODELO, device_map="cuda:0", dtype=torch.float16)
    return _modelo


def _descarregar() -> bool:
    global _modelo
    if _modelo is None:
        return False
    _modelo = None
    _prompts.clear()
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    log.info("modelo descarregado")
    return True


def _vigia() -> None:
    while True:
        time.sleep(30)
        if (O.deve_descarregar(_modelo is not None, _ultimo_uso, time.monotonic(), OCIOSO_S)
                and _trava.acquire(blocking=False)):
            try:
                _descarregar()
            finally:
                _trava.release()


def _semear(semente: int) -> None:
    torch.manual_seed(semente)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(semente)


def _wav(audio) -> Response:
    buffer = io.BytesIO()
    sf.write(buffer, audio, TAXA, format="WAV", subtype="PCM_16")
    return Response(buffer.getvalue(), media_type="audio/wav")


def _idioma(idioma: str) -> str:
    if idioma not in IDIOMAS:
        raise HTTPException(422, f"idioma {idioma!r} não suportado (opções: {', '.join(sorted(IDIOMAS))})")
    return idioma


def _esquecer_prompts(pasta: Path) -> None:
    for chave in [c for c in _prompts if c[0] == str(pasta)]:
        del _prompts[chave]


app = FastAPI(title="desenhista")


@app.exception_handler(Exception)
async def _erro_inesperado(_pedido: Request, erro: Exception) -> JSONResponse:
    # O motor mostra o `detail` no erro do job: sem isto, só chega "Internal Server Error" (e o david não lê os
    # logs dos containers). Rede interna do compose: só o motor vê esta resposta.
    log.exception("erro inesperado")
    return JSONResponse(status_code=500, content={"detail": f"{type(erro).__name__}: {erro}"[:500]})


if OCIOSO_S > 0:
    threading.Thread(target=_vigia, daemon=True, name="vigia-ocioso").start()


@app.get("/health")
def saude() -> dict:
    return {"status": "ok", "modelo": MODELO, "carregado": _modelo is not None,
            "gpu": torch.cuda.is_available(), "vram_mb": O.vram_mb(torch), "vozes": len(V.listar(VOZES_DIR))}


@app.post("/desenhar")
def desenhar(pedido: PedidoDesenho) -> Response:
    global _ultimo_uso
    idioma = _idioma(pedido.idioma)
    try:
        instrucao = normalizar_descricao(pedido.descricao)
    except ValueError as erro:
        raise HTTPException(422, f"{erro}. {ajuda_descricao()}") from erro
    with _trava:
        modelo = _carregar()
        _semear(pedido.semente)
        audio = modelo.generate(text=pedido.texto, language=idioma, instruct=instrucao)[0]
        _ultimo_uso = time.monotonic()
    return _wav(audio)


@app.get("/vozes")
def listar() -> dict:
    return {"vozes": V.listar(VOZES_DIR)}


@app.post("/vozes")
def criar(nome: str = Form(..., min_length=1, max_length=100),
          texto_referencia: str = Form(..., min_length=1, max_length=1000),
          descricao: str = Form("", max_length=500),
          idioma: str = Form("pt"),
          cliente: str = Form(COMPARTILHADAS),
          audio: UploadFile = File(...)) -> dict:
    _idioma(idioma)
    if not V.cliente_valido(cliente):
        raise HTTPException(422, f"cliente inválido: {cliente!r} (minúsculas, números e hífen)")
    if not V.slug(nome):
        raise HTTPException(422, "nome sem letras ou números")
    if V.existe(VOZES_DIR, nome):  # checagem rápida; a definitiva é dentro de V.criar, sob trava
        raise HTTPException(409, f"já existe a voz {nome!r}")
    dados = audio.file.read()
    try:
        info = sf.info(io.BytesIO(dados))
    except Exception as erro:  # noqa: BLE001 - qualquer falha de leitura = áudio inválido
        raise HTTPException(422, f"áudio de referência ilegível (mande WAV): {erro}") from erro
    if not 2.0 <= info.duration <= 30.0:
        raise HTTPException(422, f"referência com {info.duration:.1f}s (use de 3 a 15 s)")

    def escrever(pasta: Path) -> dict:
        (pasta / "referencia.wav").write_bytes(dados)
        voz = {"nome": nome.strip(), "idioma": idioma, "texto_referencia": texto_referencia.strip(),
               "descricao": descricao.strip(), "duracao_referencia_s": round(info.duration, 2),
               "modelo": MODELO, "criada_em": datetime.now(UTC).isoformat(timespec="seconds")}
        (pasta / "voz.json").write_text(json.dumps(voz, ensure_ascii=False, indent=2), encoding="utf-8")
        return voz

    try:
        voz = V.criar(VOZES_DIR, cliente, nome, escrever)
    except FileExistsError as erro:
        raise HTTPException(409, f"já existe a voz {nome!r}") from erro
    return {**voz, "cliente": cliente, "voz_id": f"{cliente}/{V.slug(nome)}"}


@app.delete("/vozes/{nome}")
def apagar(nome: str) -> dict:
    achadas = V.achar_todas(VOZES_DIR, nome)
    if not achadas:
        raise HTTPException(404, f"voz {nome!r} não existe")
    if len(achadas) > 1:
        raise HTTPException(409, f"a voz {nome!r} aparece em mais de um grupo; apague a pasta certa à mão")
    pasta = achadas[0]
    with _trava:
        shutil.rmtree(pasta)
        _esquecer_prompts(pasta)
    return {"apagada": nome}


@app.post("/falar")
def falar(pedido: PedidoFala) -> Response:
    global _ultimo_uso
    idioma = _idioma(pedido.idioma)
    if pedido.cliente is not None and not V.cliente_valido(pedido.cliente):
        raise HTTPException(422, f"cliente inválido: {pedido.cliente!r} (minúsculas, números e hífen)")
    # voz de outro dono = voz inexistente (mesma resposta: não confirma que ela existe)
    pasta = V.resolver(VOZES_DIR, nome=pedido.voz, voz_id=pedido.voz_id, cliente=pedido.cliente)
    voz = V.ler_voz(pasta) if pasta is not None else None
    if voz is None:
        raise HTTPException(404, f"voz {pedido.voz!r} não existe")
    velocidade = V.velocidade_efetiva(pedido.velocidade, voz)
    with _trava:
        modelo = _carregar()
        chave = V.chave_prompt(pasta)
        prompt = _prompts.get(chave)
        if prompt is None:
            _esquecer_prompts(pasta)  # referência trocada: o prompt antigo não vale mais
            prompt = modelo.create_voice_clone_prompt(ref_audio=str(pasta / "referencia.wav"),
                                                      ref_text=voz["texto_referencia"])
            _prompts[chave] = prompt
        _semear(pedido.semente)
        audio = modelo.generate(text=pedido.texto, language=idioma, voice_clone_prompt=prompt,
                                speed=velocidade)[0]
        _ultimo_uso = time.monotonic()
    return _wav(audio)


@app.post("/descarregar")
def descarregar() -> dict:
    with _trava:
        return {"descarregado": _descarregar()}
