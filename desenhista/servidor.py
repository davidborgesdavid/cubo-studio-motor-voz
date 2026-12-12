"""desenhista: OmniVoice BR-PT (vozes com sotaque brasileiro), atrás de uma API mínima. Só o motor-voz chama.

Substituiu o Qwen3-TTS VoiceDesign (04/12/2026): o Qwen soou estrangeiro em qualquer descrição; o fine-tune
brasileiro do OmniVoice (edwixx/omnivoice-brpt-v15) soou nativo nos testes de ouvido. Pesos CC-BY-NC: uso
interno do time, nada comercial.

    POST   /desenhar       {"descricao", "texto", "idioma", "semente"} -> audio/wav  (voz nova por descrição)
    GET    /vozes          vozes salvas (cada uma com o "cliente" dono e o "voz_id" = "grupo/slug")
    POST   /vozes          multipart: nome, texto_referencia, descricao, idioma, cliente, audio (WAV), e opcionais
                           origem, atributos, semente, nota, velocidade -> cria a voz; com versao_de="grupo/slug"
                           (+ ativar) cria a próxima versão dessa voz (só o dono: cliente igual ao grupo)
    DELETE /vozes/{nome}
    GET    /vozes/{grupo}/{slug}/versoes?cliente=           histórico (quem pode usar a voz)
    POST   /vozes/{grupo}/{slug}/ativar      {"versao", "cliente"?}       (só o dono)
    POST   /vozes/{grupo}/{slug}/renomear    {"novo_nome", "cliente"?}    (só o dono; nome único)
    DELETE /vozes/{grupo}/{slug}/versoes/{versao}?cliente=  (só o dono; nem a ativa nem a única)
    POST   /falar          {"voz", "voz_id"?, "cliente"?, "versao"?, "texto", "idioma", "semente", "velocidade"?}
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
# Frase padrão da biblioteca de vozes (a mesma do scripts/amostras-vozes.sh): escrita para ser falada (1ª frase com
# ponto, frases curtas, vírgula = pausa, sem aspas). Semente 0: a amostra é repetível.
FRASE_AMOSTRA = ("Olá. Essa é a minha voz, criada pelo Cubo Studio. Uma ferramenta de criação de conteúdo, capaz de "
                 "produzir vozes. Isso aqui é um teste. E aí, o que achou? Clique no link, e confira as nossas "
                 "novidades e promoções. Comenta, eu quero, que eu te mando o link agora!")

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
    versao: str | None = Field(default=None, max_length=10)  # sem ela: a ativa


class PedidoAtivar(BaseModel):
    versao: str = Field(min_length=2, max_length=10)
    cliente: str | None = Field(default=None, max_length=50)


class PedidoRenomear(BaseModel):
    novo_nome: str = Field(min_length=1, max_length=100)
    cliente: str | None = Field(default=None, max_length=50)


class PedidoAmostra(BaseModel):
    voz_id: str = Field(min_length=3, max_length=140)  # "grupo/slug"
    versao: str | None = Field(default=None, max_length=10)  # sem ela: a ativa
    refazer: bool = False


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
    """Tira do cache a voz inteira (a raiz e as pastas das versões, que ficam dentro dela)."""
    raiz = str(pasta)
    for chave in [c for c in _prompts if c[0] == raiz or c[0].startswith(raiz + os.sep)]:
        del _prompts[chave]


def _cliente(cliente: str | None) -> str | None:
    if cliente is not None and not V.cliente_valido(cliente):
        raise HTTPException(422, f"cliente inválido: {cliente!r} (minúsculas, números e hífen)")
    return cliente


def _da_dona(grupo: str, voz: str, cliente: str | None) -> Path:
    # voz de outro dono = voz inexistente (mesma resposta)
    pasta = V.da_dona(VOZES_DIR, f"{grupo}/{voz}", _cliente(cliente))
    if pasta is None:
        raise HTTPException(404, f"voz {grupo}/{voz} não existe")
    return pasta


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
          audio: UploadFile = File(...),
          origem: str = Form(""),
          atributos: str = Form("", max_length=300),
          semente: int | None = Form(None),
          nota: str = Form("", max_length=V.MAX_NOTA),
          velocidade: float | None = Form(None),
          versao_de: str | None = Form(None, max_length=140),
          ativar: bool = Form(True)) -> dict:
    _idioma(idioma)
    if not V.cliente_valido(cliente):
        raise HTTPException(422, f"cliente inválido: {cliente!r} (minúsculas, números e hífen)")
    try:
        estruturados = V.metadados(origem=origem, atributos=atributos, semente=semente, nota=nota,
                                   velocidade=velocidade)
    except ValueError as erro:
        raise HTTPException(422, str(erro)) from erro
    pasta_voz = None
    if versao_de:
        # nova versão: a voz tem de ser deste cliente (compartilhadas = sem dono, cliente "compartilhadas")
        pasta_voz = V.da_dona(VOZES_DIR, versao_de, None if cliente == COMPARTILHADAS else cliente)
        if pasta_voz is None:
            raise HTTPException(404, f"voz {versao_de!r} não existe")
    else:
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
        raise HTTPException(422, f"referência com {info.duration:.1f} s (aceita de 2 a 30 s; o ideal é de 3 a 15 s)")

    def campos() -> dict:
        return V.estruturar({"idioma": idioma, "texto_referencia": texto_referencia.strip(),
                             "descricao": descricao.strip(), "duracao_referencia_s": round(info.duration, 2),
                             "modelo": MODELO, "criada_em": datetime.now(UTC).isoformat(timespec="seconds"),
                             **estruturados})

    if pasta_voz is not None:
        def escrever_versao(pasta: Path) -> dict:
            (pasta / "referencia.wav").write_bytes(dados)
            return campos()

        migrada_antes = V.migrada(pasta_voz)
        try:
            meta = V.nova_versao(pasta_voz, escrever_versao, ativar=ativar)
        except (ValueError, OSError) as erro:
            # corrida: a voz foi apagada ou renomeada depois do da_dona (ou o voz.json da raiz ficou ilegível)
            if not (pasta_voz / "voz.json").is_file():
                raise HTTPException(404, f"voz {versao_de!r} não existe mais") from erro
            if isinstance(erro, ValueError):
                raise HTTPException(409, str(erro)) from erro
            raise
        if not migrada_antes:
            # a raiz deixou de ser lida como v1 (agora é versoes/v1): só a chave dela sai do cache
            with _trava:
                for chave in [c for c in _prompts if c[0] == str(pasta_voz)]:
                    del _prompts[chave]
        info_voz = V.info_versoes(pasta_voz, versao_de.split("/")[0])
        return {**meta, "nome": info_voz["nome"], "cliente": info_voz["cliente"], "voz_id": info_voz["voz_id"],
                "ativa": info_voz["ativa"]}

    def escrever(pasta: Path) -> dict:
        # voz nova fica no layout plano (lida como v1): o código antigo continua lendo, se voltar
        (pasta / "referencia.wav").write_bytes(dados)
        voz = {"nome": nome.strip(), **campos()}
        V.gravar_json(pasta / "voz.json", voz)
        return voz

    try:
        voz = V.criar(VOZES_DIR, cliente, nome, escrever)
    except FileExistsError as erro:
        raise HTTPException(409, f"já existe a voz {nome!r}") from erro
    return {**voz, "cliente": cliente, "voz_id": f"{cliente}/{V.slug(nome)}", "versao": "v1", "ativa": "v1"}


@app.get("/vozes/{grupo}/{voz}/versoes")
def versoes(grupo: str, voz: str, cliente: str | None = None) -> dict:
    pasta = V.resolver(VOZES_DIR, voz_id=f"{grupo}/{voz}", cliente=_cliente(cliente))
    if pasta is None:
        raise HTTPException(404, f"voz {grupo}/{voz} não existe")
    return V.info_versoes(pasta, grupo)


@app.post("/vozes/{grupo}/{voz}/ativar")
def ativar_versao(grupo: str, voz: str, pedido: PedidoAtivar) -> dict:
    pasta = _da_dona(grupo, voz, pedido.cliente)
    try:
        V.ativar(pasta, pedido.versao)
    except KeyError as erro:
        raise HTTPException(404, f"a voz {grupo}/{voz} não tem a versão {pedido.versao!r}") from erro
    return V.info_versoes(pasta, grupo)


@app.post("/vozes/{grupo}/{voz}/renomear")
def renomear(grupo: str, voz: str, pedido: PedidoRenomear) -> dict:
    pasta = _da_dona(grupo, voz, pedido.cliente)
    try:
        with _trava:  # o cache de prompt guarda o caminho antigo
            nova = V.renomear(VOZES_DIR, pasta, pedido.novo_nome)
            _esquecer_prompts(pasta)
    except ValueError as erro:
        raise HTTPException(422, str(erro)) from erro
    except FileExistsError as erro:
        raise HTTPException(409, f"já existe a voz {pedido.novo_nome!r}") from erro
    return V.info_versoes(nova, grupo)


@app.delete("/vozes/{grupo}/{voz}/versoes/{versao}")
def apagar_versao(grupo: str, voz: str, versao: str, cliente: str | None = None) -> dict:
    pasta = _da_dona(grupo, voz, cliente)
    try:
        with _trava:
            V.apagar_versao(pasta, versao)
            _esquecer_prompts(pasta / V.VERSOES / versao)
    except KeyError as erro:
        raise HTTPException(404, f"a voz {grupo}/{voz} não tem a versão {versao!r}") from erro
    except ValueError as erro:
        raise HTTPException(409, str(erro)) from erro
    return V.info_versoes(pasta, grupo)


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
        V.apagar_amostras(VOZES_DIR, pasta.parent.name, pasta.name)
    return {"apagada": nome}


@app.post("/falar")
def falar(pedido: PedidoFala) -> Response:
    global _ultimo_uso
    idioma = _idioma(pedido.idioma)
    if pedido.cliente is not None and not V.cliente_valido(pedido.cliente):
        raise HTTPException(422, f"cliente inválido: {pedido.cliente!r} (minúsculas, números e hífen)")
    with _trava:  # resolve dentro da trava: renomear e apagar (que também a pegam) não correm no meio
        # voz de outro dono = voz inexistente (mesma resposta: não confirma que ela existe)
        pasta = V.resolver(VOZES_DIR, nome=pedido.voz, voz_id=pedido.voz_id, cliente=pedido.cliente)
        if pasta is None or V.ler_voz(pasta) is None:
            raise HTTPException(404, f"voz {pedido.voz!r} não existe")
        achada = V.referencia(pasta, pedido.versao)  # sem versao: a ativa
        if achada is None:
            raise HTTPException(404, f"a voz {pedido.voz!r} não tem a versão {pedido.versao!r}")
        pasta_ref, voz = achada
        velocidade = V.velocidade_efetiva(pedido.velocidade, voz)
        modelo = _carregar()
        try:
            chave = V.chave_prompt(pasta_ref)
        except FileNotFoundError as erro:  # a referência sumiu (pasta mexida fora do servidor)
            raise HTTPException(404, f"voz {pedido.voz!r} não existe mais") from erro
        prompt = _prompts.get(chave)
        if prompt is None:
            for velha in [c for c in _prompts if c[0] == str(pasta_ref)]:  # referência trocada: não vale mais
                del _prompts[velha]
            prompt = modelo.create_voice_clone_prompt(ref_audio=str(pasta_ref / "referencia.wav"),
                                                      ref_text=voz["texto_referencia"])
            _prompts[chave] = prompt
        _semear(pedido.semente)
        audio = modelo.generate(text=pedido.texto, language=idioma, voice_clone_prompt=prompt,
                                speed=velocidade)[0]
        _ultimo_uso = time.monotonic()
    return _wav(audio)


@app.post("/amostras")
def amostra(pedido: PedidoAmostra) -> dict:
    """A frase padrão na voz (versão pedida ou a ativa), guardada em VOZES_DIR/amostras/<grupo>/<slug>/<versao>.wav.
    Já existindo (e sem refazer), devolve o caminho sem gerar. Global: a dona da voz é o grupo do voz_id."""
    grupo = pedido.voz_id.split("/")[0]
    pasta = V.resolver(VOZES_DIR, voz_id=pedido.voz_id, cliente=grupo)
    voz = V.ler_voz(pasta) if pasta is not None else None
    if pasta is None or voz is None:
        raise HTTPException(404, f"voz {pedido.voz_id!r} não existe")
    versao = pedido.versao or V.ativa(pasta, voz)
    destino = V.caminho_amostra(VOZES_DIR, pedido.voz_id, versao) if versao else None
    if destino is None or V.pasta_versao(pasta, versao) is None:
        raise HTTPException(404, f"a voz {pedido.voz_id!r} não tem a versão {versao!r}")
    resposta = {"voz_id": pedido.voz_id, "versao": versao, "arquivo": destino.relative_to(VOZES_DIR).as_posix()}
    if destino.is_file() and not pedido.refazer:
        return {**resposta, "gerada": False}
    nome = voz.get("nome") if isinstance(voz.get("nome"), str) else pasta.name
    audio = falar(PedidoFala(voz=nome[:100], voz_id=pedido.voz_id, cliente=grupo, versao=versao,
                             texto=FRASE_AMOSTRA, idioma="pt", semente=0))
    V.gravar_amostra(destino, audio.body)
    return {**resposta, "gerada": True}


@app.post("/descarregar")
def descarregar() -> dict:
    with _trava:
        return {"descarregado": _descarregar()}
