"""desenhista: OmniVoice BR-PT (vozes com sotaque brasileiro), atrás de uma API mínima. Só o motor-voz chama.

Substituiu o Qwen3-TTS VoiceDesign (04/12/2026): o Qwen soou estrangeiro em qualquer descrição; o fine-tune
brasileiro do OmniVoice (edwixx/omnivoice-brpt-v15) soou nativo nos testes de ouvido. Pesos CC-BY-NC: uso
interno do time, nada comercial.

    POST   /desenhar       {"descricao", "texto", "idioma", "semente"} -> audio/wav  (voz nova por descrição)
    GET    /vozes          vozes salvas (cada uma com o "cliente" dono; "compartilhadas" = de todos)
    POST   /vozes          multipart: nome, texto_referencia, descricao, idioma, cliente, audio (WAV) -> cria a voz
    DELETE /vozes/{nome}
    POST   /falar          {"voz", "texto", "idioma", "semente", "velocidade"} -> audio/wav
    POST   /descarregar    tira o modelo da GPU
    GET    /health

Voz salva = um áudio de referência + o texto exato dele (clonagem), em VOZES_DIR/<cliente>/<voz>/. O nome é único
entre todos os clientes (o falar acha a voz só pelo nome). Assim o timbre fica igual em qualquer texto;
gerar tudo por descrição mudaria a voz a cada fala. O modelo carrega no primeiro pedido e sai da GPU sozinho
depois de DESENHISTA_OCIOSO_S sem uso.
"""
from __future__ import annotations

import gc
import io
import json
import logging
import os
import re
import shutil
import threading
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

import soundfile as sf
import torch
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("desenhista")

MODELO = os.environ.get("DESENHISTA_MODELO", "edwixx/omnivoice-brpt-v15")
OCIOSO_S = float(os.environ.get("DESENHISTA_OCIOSO_S", "600"))
VOZES_DIR = Path(os.environ.get("DESENHISTA_VOZES", "/studio/vozes-omni"))
TAXA = 24000
COMPARTILHADAS = "compartilhadas"
CLIENTE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$")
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


def slug(nome: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-")[:80]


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
    velocidade: float | None = Field(default=None, ge=0.5, le=2.0)


_trava = threading.Lock()
_modelo = None
_prompts: dict[str, object] = {}  # voz -> VoiceClonePrompt (evita recodificar a referência a cada fala)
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
        if _modelo is not None and time.monotonic() - _ultimo_uso > OCIOSO_S and _trava.acquire(blocking=False):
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


def _ler_voz(pasta: Path) -> dict | None:
    try:
        return json.loads((pasta / "voz.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _pastas() -> list[Path]:
    """Pastas de voz: VOZES_DIR/<cliente>/<voz>/ (só as que têm voz.json)."""
    if not VOZES_DIR.is_dir():
        return []
    return [voz for grupo in sorted(VOZES_DIR.iterdir()) if grupo.is_dir() and CLIENTE.match(grupo.name)
            for voz in sorted(grupo.iterdir()) if voz.is_dir() and (voz / "voz.json").is_file()]


def _vozes() -> list[dict]:
    vozes = [{**v, "cliente": p.parent.name} for p in _pastas() if (v := _ler_voz(p))]
    return sorted(vozes, key=lambda v: (v["cliente"] != COMPARTILHADAS, v["cliente"], v["nome"].casefold()))


def _achar(nome: str) -> Path | None:
    alvo = slug(nome)
    return next((p for p in _pastas() if p.name == alvo), None)


def _chave(pasta: Path) -> str:
    return f"{pasta.parent.name}/{pasta.name}"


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
            "gpu": torch.cuda.is_available(), "vozes": len(_vozes())}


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
    return {"vozes": _vozes()}


@app.post("/vozes")
def criar(nome: str = Form(..., min_length=1, max_length=100),
          texto_referencia: str = Form(..., min_length=1, max_length=1000),
          descricao: str = Form("", max_length=500),
          idioma: str = Form("pt"),
          cliente: str = Form(COMPARTILHADAS),
          audio: UploadFile = File(...)) -> dict:
    _idioma(idioma)
    if not CLIENTE.match(cliente):
        raise HTTPException(422, f"cliente inválido: {cliente!r} (minúsculas, números e hífen)")
    if not slug(nome):
        raise HTTPException(422, "nome sem letras ou números")
    if _achar(nome) is not None:
        raise HTTPException(409, f"já existe a voz {nome!r}")
    pasta = VOZES_DIR / cliente / slug(nome)
    dados = audio.file.read()
    try:
        info = sf.info(io.BytesIO(dados))
    except Exception as erro:  # noqa: BLE001 - qualquer falha de leitura = áudio inválido
        raise HTTPException(422, f"áudio de referência ilegível (mande WAV): {erro}") from erro
    if not 2.0 <= info.duration <= 30.0:
        raise HTTPException(422, f"referência com {info.duration:.1f}s (use de 3 a 15 s)")
    pasta.mkdir(parents=True)  # cria também VOZES_DIR/<cliente>/
    try:
        (pasta / "referencia.wav").write_bytes(dados)
        voz = {"nome": nome.strip(), "idioma": idioma, "texto_referencia": texto_referencia.strip(),
               "descricao": descricao.strip(), "duracao_referencia_s": round(info.duration, 2),
               "modelo": MODELO, "criada_em": datetime.now(UTC).isoformat(timespec="seconds")}
        (pasta / "voz.json").write_text(json.dumps(voz, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        shutil.rmtree(pasta, ignore_errors=True)
        raise
    return {**voz, "cliente": cliente}


@app.delete("/vozes/{nome}")
def apagar(nome: str) -> dict:
    pasta = _achar(nome)
    if pasta is None:
        raise HTTPException(404, f"voz {nome!r} não existe")
    with _trava:
        shutil.rmtree(pasta)
        _prompts.pop(_chave(pasta), None)
    return {"apagada": nome}


@app.post("/falar")
def falar(pedido: PedidoFala) -> Response:
    global _ultimo_uso
    idioma = _idioma(pedido.idioma)
    pasta = _achar(pedido.voz)
    if pasta is None:
        raise HTTPException(404, f"voz {pedido.voz!r} não existe")
    voz = _ler_voz(pasta)
    with _trava:
        modelo = _carregar()
        prompt = _prompts.get(_chave(pasta))
        if prompt is None:
            prompt = modelo.create_voice_clone_prompt(ref_audio=str(pasta / "referencia.wav"),
                                                      ref_text=voz["texto_referencia"])
            _prompts[_chave(pasta)] = prompt
        _semear(pedido.semente)
        audio = modelo.generate(text=pedido.texto, language=idioma, voice_clone_prompt=prompt,
                                speed=pedido.velocidade)[0]
        _ultimo_uso = time.monotonic()
    return _wav(audio)


@app.post("/descarregar")
def descarregar() -> dict:
    with _trava:
        return {"descarregado": _descarregar()}
