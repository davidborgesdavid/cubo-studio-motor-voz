"""motor-voz: adaptador entre o contrato dos motores do cubo-studio e a API HTTP do Voicebox.

O motor não carrega modelo nenhum: quem roda Qwen3-TTS / Chatterbox na GPU é o serviço `voicebox`, e quem roda o
OmniVoice BR-PT (vozes com sotaque brasileiro: desenhar-voz, vozes salvas nele, clonar-voz com
modelo_padrao "omnivoice") é o serviço `desenhista`.
`carregar()` só confere se o Voicebox responde; `descarregar()` pede ao Voicebox para tirar da memória
todos os modelos carregados (`POST /models/{nome}/unload`), devolvendo a VRAM à produção.

VRAM residente: o /health informa quanto o voicebox e o desenhista seguram agora. Antes de cada job o motor libera o
que o job não vai usar (o outro serviço; Whisper x modelos de fala no Voicebox), então tudo o que eles seguram ou é
reaproveitado ou é devolvido: a central desconta essa soma do `vram_mb` da capacidade.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .base import ErroDeJob, Job, JobCancelado, Motor, Progresso
from .contrato import Capacidade
from .desenhista import ClienteDesenhistaBase, DesenhistaIndisponivel, ErroDesenhista
from .emenda import emendar
from .falado import normalizar as normalizar_texto
from .pronuncia import Pronuncias, proibidas_no_texto, termos_globais
from .tags import (AVISO_SIMBOLOS, MAX_TRECHOS, PAUSA_MAXIMA, SONS_LIBERADOS, Pausa, analisar, catalogo,
                   limpar_simbolos, trocar_marcas)
from .voicebox import ClienteVoiceboxBase, ErroVoicebox, ModeloBaixando, VoiceboxIndisponivel

log = logging.getLogger(__name__)

# Listas da API do Voicebox v0.5.0 (backend/models.py: GenerationRequest e VoiceProfileCreate).
IDIOMAS = ["pt", "en", "es", "fr", "de", "it", "ru", "ja", "ko", "zh", "he", "ar", "da", "el", "fi", "hi", "ms",
           "nl", "no", "pl", "sv", "sw", "tr"]
MODELOS = ["qwen", "chatterbox", "qwen_custom_voice", "chatterbox_turbo", "luxtts", "tada", "kokoro"]
TAMANHOS = ["1.7B", "0.6B", "1B", "3B"]
EXTENSOES_AUDIO = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac", ".webm", ".opus"}
MAX_CARACTERES = 50000  # limite de GenerationRequest.text
# ffmpeg/ffprobe travados não podem segurar o job (e a fila) para sempre. 50 000 caracteres dão ~1 h de fala: o
# MP3 disso leva dezenas de segundos com a CPU limitada do adaptador (0,5); 5 min sobra. ffprobe só lê o cabeçalho.
FFMPEG_TIMEOUT_S = 300.0
FFPROBE_TIMEOUT_S = 30.0

# VRAM estimada no Voicebox (não é deste processo). Qwen3-TTS 1.7B ~3,5 GB (docs do Voicebox);
# Chatterbox Multilingual sem número oficial, estimado em ~4 GB; margem para ativações.
VRAM_FALAR_MB = 5000
# clonar-voz roda o Whisper do Voicebox para transcrever a amostra quando `transcricao` não vem.
VRAM_CLONAR_MB = 3000
# Whisper do Voicebox para a transcrição da amostra. O padrão dele (base) erra muito em PT-BR, e o clone usa a
# transcrição como referência: texto errado = voz pior. turbo (large-v3-turbo) é o melhor custo/qualidade.
WHISPER_PADRAO = "turbo"
WHISPERS = ["base", "small", "medium", "large", "turbo"]
# Vozes prontas do Qwen CustomVoice (nativas de zh/en/ja/ko) em PT-BR: o que soou natural nos testes de ouvido.
# Instrução curta e direta em inglês venceu a em português, a em chinês e a longa por atributos (mais lenta, mais
# erros). A semente fixa repete o resultado aprovado.
INSTRUCAO_PTBR = ("Speak Brazilian Portuguese with a native São Paulo accent. Fast, energetic, upbeat pace like a "
                  "Brazilian Instagram reel ad. Short pauses, no sing-song intonation, no foreign accent.")
SEMENTE_PTBR = 7
# desenhar-voz roda o OmniVoice BR-PT (0.6B, fp16) no serviço desenhista: ~2,7 GB medidos em 04/12/2026.
VRAM_DESENHAR_MB = 4000
OMNIVOICE = "omnivoice"  # motor das vozes salvas no desenhista
TIMEOUT_MINIMO_DESENHISTA_S = 60.0  # fala com prazo: nenhum pedido ao desenhista com menos que isto
MODELOS_CLONE = [*MODELOS, OMNIVOICE]
# Sonda de VRAM do /health: curta (a central espera o /health por 2 s) e guardada uns segundos (a fila consulta a
# cada 5 s e o /health do Voicebox varre o cache do Hugging Face).
SONDA_VRAM_TIMEOUT_S = 0.7
SONDA_VRAM_CACHE_S = 15.0
IDIOMAS_DESENHO = ["pt", "en", "es", "fr", "de", "it", "ru", "ja", "ko", "zh"]
MAX_VARIACOES = 4
# Referência falada pela voz desenhada (~10 s): vira a amostra do perfil clonado. Frases variadas (pergunta,
# afirmação, pausa) dão ao clone mais da entonação da voz do que uma frase só.
TEXTO_REFERENCIA = {
    "pt": "Oi, tudo bem? Hoje eu vou te mostrar uma novidade que vai facilitar muito o seu dia. É simples, "
          "rápido e funciona de verdade. Fica comigo até o final, que eu te explico tudo.",
    "en": "Hi, how are you? Today I'm going to show you something that will make your day a lot easier. It's "
          "simple, fast, and it actually works. Stay with me until the end and I'll explain everything.",
}


def _esquema(propriedades: dict[str, Any], obrigatorios: list[str] | None = None) -> dict[str, Any]:
    esquema: dict[str, Any] = {"type": "object", "properties": propriedades, "additionalProperties": False}
    if obrigatorios:
        esquema["required"] = obrigatorios
    return esquema


# Vozes OmniVoice têm dono: a pasta do cliente (id do cliente.json, ex.: "ornamentare") ou "compartilhadas" (de
# todos). As do Voicebox contam como compartilhadas. Voz com dono só aparece e só fala para quem manda `cliente`
# igual ao dono; sem `cliente`, só as compartilhadas existem.
COMPARTILHADAS = "compartilhadas"
CLIENTE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,49}")  # sempre com fullmatch: "x" + quebra de linha não passa

# Versões das vozes OmniVoice (desenhista/vozes.py): v1, v2... com uma ativa (a que fala por padrão).
VERSAO_RE = re.compile(r"v[1-9][0-9]{0,5}")
PREFIXO_DESENHADA = "Voz desenhada ("  # descrição das vozes desenhadas antigas (sem `origem`)
MAX_NOTA = 300
MAX_AMOSTRA_OMNI_S = 15.0  # o OmniVoice usa até 15 s de referência; acima disso o motor corta
_VERSAO = {"type": "string", "pattern": "^v[1-9][0-9]{0,5}$"}
_PARAMETROS_VERSAO = {
    "versao_de": {"type": "string", "minLength": 1, "maxLength": 100,
                  "description": "nome de uma voz OmniVoice existente: salva como a próxima versão dela (vN+1), "
                                 "com o mesmo dono, em vez de criar voz nova. Não combina com nome"},
    "ativar": {"type": "boolean", "default": True, "description": "com versao_de: a versão nova vira a ativa"},
    "nota": {"type": "string", "maxLength": MAX_NOTA, "description": "anotação livre guardada na versão"},
    "velocidade": {"type": "number", "minimum": 0.5, "maximum": 2.0,
                   "description": "velocidade padrão da voz/versão salva (sem ela: ritmo natural)"},
}

PARAMETROS_FALAR = _esquema({
    "voz": {"type": "string", "description": "nome ou id do perfil de voz no Voicebox"},
    "texto": {"type": "string",
              "description": "texto a falar; sem ele, usa a entrada .txt. Tags: [pausa] (0,4 s), [pausa longa] (1 s), "
                             "{termo|pronúncia} (pronúncia só ali) e, só nas vozes OmniVoice, os sons não verbais "
                             "[risada], [suspiro], [ôh!], [ãh?], [hmm], sempre no meio da frase. Tag que não vale "
                             "sai do texto e vira aviso no fala.json. Pausas seguidas somam (até 3 s); no máximo "
                             "30 trechos (pedaços entre pausas) por fala"},
    "modelo": {"type": "string", "enum": MODELOS,
               "description": "motor TTS do Voicebox; padrão: o do perfil. Vozes OmniVoice ignoram"},
    "tamanho_modelo": {"type": "string", "enum": TAMANHOS, "description": "só para qwen/tada (padrão 1.7B)"},
    "idioma": {"type": "string", "enum": IDIOMAS, "default": "pt"},
    "formato": {"type": "string", "enum": ["wav", "mp3"], "default": "wav"},
    "semente": {"type": "integer", "minimum": 0},
    "instrucao": {"type": "string", "maxLength": 500, "description": "instrução de estilo (motores que aceitam)"},
    "velocidade": {"type": "number", "minimum": 0.5, "maximum": 2.0,
                   "description": ">1 mais rápido, <1 mais devagar (padrão: natural). OmniVoice gera na velocidade; "
                                  "nas outras vozes o áudio é ajustado depois, sem mudar o tom"},
    "cliente": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,49}$",
                "description": "aceita as vozes deste cliente e as compartilhadas; sem ele, só as compartilhadas. "
                               "Também escolhe o dicionário de pronúncia, se pronuncia_cliente não vier"},
    "pronuncia_cliente": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,49}$",
                          "description": "dono do dicionário de pronúncia (a marca do texto), quando difere do "
                                         "dono das vozes em `cliente`"},
    "normalizar": {"type": "boolean", "default": True,
                   "description": "em pt, escreve o texto como se fala antes de gerar (R$ 1.500 -> mil e quinhentos "
                                  "reais, SP -> São Paulo, lead -> lide, CNPJ -> cê ene pê jota), com o dicionário "
                                  "global e o do cliente. O fala.json traz texto, texto_falado, substituicoes e avisos"},
    "versao": {**_VERSAO, "description": "só vozes OmniVoice: a versão a usar (ex.: v2; padrão: a ativa). "
                                         "O fala.json traz a versão usada"},
}, ["voz"])

PARAMETROS_CLONAR = _esquema({
    "nome": {"type": "string", "minLength": 1, "maxLength": 100,
             "description": "nome da voz nova (obrigatório, a menos que venha versao_de)"},
    "consentimento": {"type": "boolean", "const": True,
                      "description": "a voz é sua ou você tem autorização expressa do dono"},
    "transcricao": {"type": "string", "maxLength": 1000,
                    "description": "o que é dito na amostra; sem ela, o Whisper do Voicebox transcreve"},
    "idioma": {"type": "string", "enum": IDIOMAS, "default": "pt"},
    "whisper": {"type": "string", "enum": WHISPERS, "default": WHISPER_PADRAO,
                "description": "Whisper usado para transcrever a amostra quando transcricao não vem"},
    "modelo_padrao": {"type": "string", "enum": MODELOS_CLONE,
                      "description": "motor da voz; omnivoice = sotaque brasileiro (amostra de 3 a 15 s, "
                                     "salva no desenhista). Os outros criam um perfil no Voicebox"},
    "descricao": {"type": "string", "maxLength": 300},
    "adicionar": {"type": "boolean", "default": False,
                  "description": "se o perfil já existe, acrescenta a amostra em vez de recusar"},
    "cliente": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,49}$",
                "description": "obrigatório com omnivoice: cliente dono da voz (não pode ser compartilhadas: voz de "
                               "pessoa real). Recusado nos motores do Voicebox, que não guardam dono"},
    **{k: {**v, "description": v["description"] + " (só omnivoice)"} for k, v in _PARAMETROS_VERSAO.items()},
}, ["consentimento"])

PARAMETROS_DESENHAR = _esquema({
    "descricao": {"type": "string", "minLength": 1, "maxLength": 300,
                  "description": "atributos separados por vírgula, um de cada: gênero (feminina/masculino), "
                                 "idade (criança, adolescente, jovem, adulto, idoso), tom (muito grave, grave, "
                                 "médio, agudo, muito agudo), opcional sussurro e 'sotaque brasileiro' "
                                 "(ex.: 'feminina, jovem, agudo'). Texto livre não funciona"},
    "nome": {"type": "string", "minLength": 1, "maxLength": 100,
             "description": "sem nome: só prévias para ouvir; com nome: salva a voz (use em falar)"},
    "semente": {"type": "integer", "minimum": 0, "default": 0,
                "description": "a mesma descrição + semente repete a voz; para criar, use a semente da prévia"},
    "variacoes": {"type": "integer", "minimum": 1, "maximum": MAX_VARIACOES, "default": 1,
                  "description": "prévias com sementes seguidas (só sem nome)"},
    "texto_referencia": {"type": "string", "minLength": 1, "maxLength": 300,
                         "description": "o que a voz fala na prévia e na amostra do perfil (padrão: frase "
                                        "neutra de ~10 s)"},
    "idioma": {"type": "string", "enum": IDIOMAS_DESENHO, "default": "pt"},
    "formato": {"type": "string", "enum": ["wav", "mp3"], "default": "mp3"},
    "cliente": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,49}$",
                "description": "com nome: cliente dono da voz (padrão: compartilhadas); com versao_de: tem de ser "
                               "o dono da voz (sem cliente = voz compartilhada)"},
    **_PARAMETROS_VERSAO,
}, ["descricao"])

PARAMETROS_LISTAR = _esquema({
    "cliente": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,49}$",
                "description": "as vozes deste cliente e as compartilhadas; sem ele, só as compartilhadas"},
})

ACOES_PRONUNCIA = ["listar", "adicionar", "remover", "testar", "proibir"]
MAX_TEXTO_TESTE = 5000
PARAMETROS_PRONUNCIA = _esquema({
    "acao": {"type": "string", "enum": ACOES_PRONUNCIA,
             "description": "listar (dicionário global e o do cliente), adicionar (termo + falar_como), remover "
                            "(termo, também de proibidas), testar (texto -> como a voz vai falar, sem gerar áudio), "
                            "proibir (termo que nunca pode ir falado, ex.: grafia errada da marca)"},
    "cliente": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,49}$",
                "description": "dono do dicionário (obrigatório em adicionar/remover/proibir); em listar/testar, "
                               "sem ele vale só o global"},
    "termo": {"type": "string", "minLength": 1, "maxLength": 60, "description": "como está escrito (ex.: lead)"},
    "falar_como": {"type": "string", "minLength": 1, "maxLength": 120,
                   "description": "como a voz deve dizer, escrito do jeito que se lê em português (ex.: lide)"},
    "texto": {"type": "string", "minLength": 1, "maxLength": MAX_TEXTO_TESTE, "description": "só em testar"},
}, ["acao"])

ACOES_GERENCIAR = ["listar_versoes", "ativar", "renomear", "apagar_versao"]
PARAMETROS_GERENCIAR = _esquema({
    "acao": {"type": "string", "enum": ACOES_GERENCIAR,
             "description": "listar_versoes (histórico com metadados), ativar (versao vira a padrão), renomear "
                            "(novo_nome, único entre todas as vozes), apagar_versao (nem a ativa nem a única)"},
    "voz": {"type": "string", "minLength": 1, "maxLength": 100, "description": "nome da voz OmniVoice"},
    "versao": {**_VERSAO, "description": "em ativar e apagar_versao (ex.: v2)"},
    "novo_nome": {"type": "string", "minLength": 1, "maxLength": 100, "description": "só em renomear"},
    "cliente": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,49}$",
                "description": "dono da voz; sem ele, só as compartilhadas. Mudar (ativar, renomear, apagar) só "
                               "o dono: voz compartilhada só sem cliente"},
}, ["acao", "voz"])
VOZ_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,49}/[a-z0-9]+(?:-[a-z0-9]+)*")  # sempre com fullmatch
PARAMETROS_AMOSTRA = _esquema({
    "voz_id": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,49}/[a-z0-9]+(?:-[a-z0-9]+)*$",
               "description": "grupo/slug da voz OmniVoice (o voz_id do desenhista)"},
    "versao": {**_VERSAO, "description": "a versão (padrão: a ativa)"},
    "refazer": {"type": "boolean", "default": False, "description": "gera de novo mesmo se a amostra já existe"},
}, ["voz_id"])


class MotorVoz(Motor):
    nome = "motor-voz"
    versao = "0.1.0"
    capacidades = [
        Capacidade(nome="falar", pesada=True, vram_mb=VRAM_FALAR_MB, parametros=PARAMETROS_FALAR),
        Capacidade(nome="clonar-voz", pesada=True, vram_mb=VRAM_CLONAR_MB, parametros=PARAMETROS_CLONAR),
        Capacidade(nome="listar-vozes", pesada=False, vram_mb=0, parametros=PARAMETROS_LISTAR),
        Capacidade(nome="desenhar-voz", pesada=True, vram_mb=VRAM_DESENHAR_MB, parametros=PARAMETROS_DESENHAR),
        Capacidade(nome="pronuncia", pesada=False, vram_mb=0, parametros=PARAMETROS_PRONUNCIA),
        Capacidade(nome="gerenciar-voz", pesada=False, vram_mb=0, parametros=PARAMETROS_GERENCIAR),
        Capacidade(nome="amostra-voz", pesada=True, vram_mb=VRAM_DESENHAR_MB, parametros=PARAMETROS_AMOSTRA),
    ]

    def __init__(self, cliente: ClienteVoiceboxBase, timeout_s: float = 1800.0, intervalo_s: float = 1.0,
                 dormir: Callable[[float], None] = time.sleep, relogio: Callable[[], float] = time.monotonic,
                 desenhista: ClienteDesenhistaBase | None = None, pronuncia_dir: Path | None = None,
                 sons_liberados: frozenset[str] = SONS_LIBERADOS):
        self.cliente = cliente
        self.desenhista = desenhista
        # dicionários de pronúncia por cliente (<pasta>/<cliente>.json); sem pasta, só o global do repo
        self.pronuncias = Pronuncias(pronuncia_dir)
        # sons não verbais ligados (tags.SONS_LIBERADOS; os testes passam outra lista)
        self.sons_liberados = frozenset(sons_liberados)
        self.timeout_s = timeout_s
        self.intervalo_s = intervalo_s
        self._dormir = dormir
        self._relogio = relogio
        self._residente_cache: tuple[float, dict[str, int]] | None = None

    # ---- ciclo de vida -------------------------------------------------------------------------------------

    def carregar(self) -> None:
        self._chamar(self.cliente.saude)

    def precisa_modelo(self, capacidade: str) -> bool:
        """pronuncia só mexe nos dicionários e gerenciar-voz só nas pastas do desenhista: rodam com o Voicebox
        fora do ar."""
        return capacidade not in ("pronuncia", "gerenciar-voz")

    def descarregar(self) -> None:
        descarregar_modelos(self.cliente)
        if self.desenhista is not None:
            try:
                self.desenhista.descarregar()
            except Exception:  # noqa: BLE001 - melhor esforço (o desenhista também descarrega sozinho)
                log.exception("falha ao descarregar o desenhista")

    # ---- VRAM residente -------------------------------------------------------------------------------------

    def vram_servicos_mb(self) -> dict[str, int]:
        """VRAM (MB) que o voicebox e o desenhista seguram agora. Serviço que não responde conta 0."""
        agora = self._relogio()
        if self._residente_cache is not None and agora - self._residente_cache[0] < SONDA_VRAM_CACHE_S:
            return dict(self._residente_cache[1])
        servicos = {"voicebox": _mb(_sondar(self.cliente.saude, "vram_used_mb"))}
        if self.desenhista is not None:
            servicos["desenhista"] = _mb(_sondar(self.desenhista.saude, "vram_mb"))
        self._residente_cache = (agora, servicos)
        return dict(servicos)

    def vram_residente_mb(self) -> dict[str, int]:
        total = sum(self.vram_servicos_mb().values())
        return {c.nome: total for c in self.capacidades if c.vram_mb > 0}

    def _liberar_voicebox(self) -> None:
        """Antes de usar o desenhista: tira da GPU tudo o que o Voicebox carregou."""
        descarregar_modelos(self.cliente)

    def _liberar_desenhista(self) -> None:
        if self.desenhista is not None:
            try:
                self.desenhista.descarregar()
            except Exception:  # noqa: BLE001 - melhor esforço (o desenhista também descarrega sozinho)
                log.exception("falha ao descarregar o desenhista")

    def _liberar_para_fala(self) -> None:
        """Antes de gerar fala no Voicebox: sai o desenhista e o Whisper; os modelos de fala ficam."""
        self._liberar_desenhista()
        descarregar_modelos(self.cliente, manter=lambda nome: not _whisper(nome))

    def _liberar_para_whisper(self) -> None:
        """Antes de transcrever no Voicebox: sai o desenhista e os modelos de fala; o Whisper fica."""
        self._liberar_desenhista()
        descarregar_modelos(self.cliente, manter=_whisper)

    def processar(self, job: Job, progresso: Progresso, *, voz_id: str | None = None,
                  limite_s: float | None = None) -> list[Path]:
        """`voz_id` e `limite_s` só valem em `falar` e só vêm de dentro do motor (a narração), nunca da central:
        `voz_id` ("grupo/slug") fala exatamente essa voz OmniVoice (nunca o Voicebox, nunca outra de mesmo nome);
        `limite_s` é o prazo da fala inteira, levado como timeout a cada pedido ao desenhista."""
        job.saida.mkdir(parents=True, exist_ok=True)
        if job.capacidade == "falar":
            return self._falar(job, progresso, voz_id=voz_id, limite_s=limite_s)
        if job.capacidade == "clonar-voz":
            return self._clonar(job, progresso)
        if job.capacidade == "listar-vozes":
            return self._listar(job, progresso)
        if job.capacidade == "desenhar-voz":
            return self._desenhar(job, progresso)
        if job.capacidade == "pronuncia":
            return self._pronuncia(job, progresso)
        if job.capacidade == "gerenciar-voz":
            return self._gerenciar(job, progresso)
        if job.capacidade == "amostra-voz":
            return self._amostra(job, progresso)
        raise ErroDeJob("ENTRADA_INVALIDA", f"capacidade desconhecida: {job.capacidade}")

    # ---- capacidades ---------------------------------------------------------------------------------------

    def _pronuncia(self, job: Job, progresso: Progresso) -> list[Path]:
        """Dicionário de pronúncia: listar, adicionar, remover, proibir, testar (sem GPU, sem áudio)."""
        p = job.parametros
        acao = _enum_param(p, "acao", ACOES_PRONUNCIA, None)
        if acao is None:
            raise ErroDeJob("ENTRADA_INVALIDA", f"parâmetro obrigatório: acao ({', '.join(ACOES_PRONUNCIA)})")
        cliente = _cliente_param(p)
        if acao in ("adicionar", "remover", "proibir") and cliente is None:
            raise ErroDeJob("ENTRADA_INVALIDA", f"{acao} precisa de cliente (o dicionário é por cliente)")
        resultado: dict[str, Any] = {"acao": acao, "cliente": cliente}
        if acao == "listar":
            resultado["global"] = termos_globais()
            resultado["dicionario"] = (self.pronuncias.ler(cliente) if cliente and self.pronuncias.pasta
                                       else {"termos": {}, "proibidas": []})
        elif acao == "adicionar":
            dados = self.pronuncias.adicionar(cliente, p.get("termo"), p.get("falar_como"))
            resultado.update(termo=p["termo"].strip(), falar_como=p["falar_como"].strip(), dicionario=dados)
        elif acao == "proibir":
            dados = self.pronuncias.proibir(cliente, p.get("termo"))
            resultado.update(termo=p["termo"].strip(), dicionario=dados)
        elif acao == "remover":
            dados, removido = self.pronuncias.remover(cliente, p.get("termo"))
            resultado.update(termo=p["termo"].strip(), removido=removido, dicionario=dados)
        else:
            texto = p.get("texto")
            if not isinstance(texto, str) or not texto.strip() or len(texto) > MAX_TEXTO_TESTE:
                raise ErroDeJob("ENTRADA_INVALIDA", f"testar precisa de texto (1 a {MAX_TEXTO_TESTE} caracteres)")
            dicionario, proibidas, avisos = self.pronuncias.dicionario_com_avisos(cliente)
            falado = normalizar_texto(texto.strip(), dicionario)
            resultado.update(texto_falado=falado.texto, substituicoes=falado.substituicoes,
                             proibidas_encontradas=proibidas_no_texto(falado.texto, proibidas),
                             avisos=avisos + falado.avisos)
        destino = job.saida / "pronuncia.json"
        destino.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
        progresso(1.0, acao)
        return [destino]

    def _gerenciar(self, job: Job, progresso: Progresso) -> list[Path]:
        """Versões de uma voz OmniVoice: listar, ativar, renomear, apagar versão (sem GPU, sem Voicebox)."""
        if self.desenhista is None:
            raise ErroDeJob("FALHA_FERRAMENTA", "desenhista (OmniVoice) não configurado (DESENHISTA_URL)")
        p = job.parametros
        acao = _enum_param(p, "acao", ACOES_GERENCIAR, None)
        if acao is None:
            raise ErroDeJob("ENTRADA_INVALIDA", f"parâmetro obrigatório: acao ({', '.join(ACOES_GERENCIAR)})")
        nome = _texto_param(p, "voz", obrigatorio=True)
        cliente = _cliente_param(p)
        voz = self._omni_existente(nome, cliente)
        if acao == "listar_versoes":
            info = self._chamar(self.desenhista.versoes, voz["voz_id"], cliente)
        else:
            _conferir_dona(voz, cliente)
            if acao == "renomear":
                novo = _texto_param(p, "novo_nome", obrigatorio=True)
                if len(novo) > 100:
                    raise ErroDeJob("ENTRADA_INVALIDA", "novo_nome com mais de 100 caracteres")
                self._conferir_nome_livre(novo, voz)
                info = self._chamar(self.desenhista.renomear_voz, voz["voz_id"], novo, cliente,
                                    _nome_novo=True)
            else:
                versao = _versao_param(p, obrigatorio=True)
                atual = self._chamar(self.desenhista.versoes, voz["voz_id"], cliente)
                todas = [v.get("versao") for v in atual.get("versoes", [])]
                if versao not in todas:
                    raise ErroDeJob("VERSAO_NAO_ENCONTRADA",
                                    f"a voz '{voz['nome']}' não tem a versão {versao} (tem: {', '.join(todas)})")
                if acao == "ativar":
                    info = self._chamar(self.desenhista.ativar_versao, voz["voz_id"], versao, cliente)
                else:
                    if len(todas) == 1:
                        raise ErroDeJob("ENTRADA_INVALIDA", f"{versao} é a única versão da voz '{voz['nome']}' "
                                                            "(apagar a voz inteira não é por aqui)")
                    if versao == atual.get("ativa"):
                        raise ErroDeJob("ENTRADA_INVALIDA",
                                        f"{versao} é a versão ativa; ative outra antes de apagar")
                    info = self._chamar(self.desenhista.apagar_versao, voz["voz_id"], versao, cliente)
        destino = job.saida / "gerenciar.json"
        destino.write_text(json.dumps({"acao": acao, **info}, ensure_ascii=False, indent=2), encoding="utf-8")
        progresso(1.0, acao)
        return [destino]

    def _amostra(self, job: Job, progresso: Progresso) -> list[Path]:
        """Amostra global da biblioteca: a frase padrão na voz, uma vez por versão, guardada pelo desenhista em
        vozes-omni/amostras/<grupo>/<slug>/<versao>.wav (não expira; a central não conta na cota)."""
        if self.desenhista is None:
            raise ErroDeJob("FALHA_FERRAMENTA", "desenhista (OmniVoice) não configurado (DESENHISTA_URL)")
        p = job.parametros
        voz_id = p.get("voz_id")
        if not isinstance(voz_id, str) or VOZ_ID_RE.fullmatch(voz_id) is None:
            raise ErroDeJob("ENTRADA_INVALIDA", "voz_id no formato grupo/slug (ex.: compartilhadas/helena)")
        versao = _versao_param(p)
        refazer = _bool_param(p, "refazer", False)
        self._liberar_voicebox()
        progresso(0.1, "gerando a amostra (OmniVoice)")
        resultado = self._chamar(self.desenhista.gerar_amostra, voz_id, versao, refazer)
        destino = job.saida / "amostra.json"
        destino.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
        progresso(1.0, "amostra pronta" if resultado.get("gerada") else "amostra já existia")
        return [destino]

    def _omni_existente(self, nome: str, cliente: str | None) -> dict[str, Any]:
        """A voz OmniVoice que `cliente` pode usar; senão VOZ_NAO_ENCONTRADA (de outro dono = inexistente)."""
        voz = self._achar_omni(nome, cliente)
        if voz is None:
            raise ErroDeJob("VOZ_NAO_ENCONTRADA",
                            f"voz OmniVoice '{nome}' não existe (veja listar-vozes; vozes do Voicebox não têm versões)")
        if not voz.get("voz_id"):
            raise ErroDeJob("FALHA_FERRAMENTA", "desenhista sem voz_id na lista de vozes (versão antiga?)")
        return voz

    def _conferir_nome_livre(self, novo: str, voz: dict[str, Any]) -> None:
        """O nome é único entre todas as vozes (OmniVoice de qualquer dono e perfis do Voicebox). Voicebox fora do
        ar não impede: renomear é leve e o desenhista confere as OmniVoice de novo."""
        outra = self._achar_omni(novo, todas=True)
        if outra is not None and outra.get("voz_id") != voz.get("voz_id"):
            raise ErroDeJob("VOZ_JA_EXISTE", f"já existe a voz '{novo}'; escolha outro nome")
        try:
            perfil = self._achar_perfil(novo)
        except ErroDeJob as erro:
            if erro.codigo != "VOICEBOX_INDISPONIVEL":
                raise
            log.warning("Voicebox fora do ar: renomeando sem conferir os perfis dele (%s)", erro.mensagem)
            return
        if perfil is not None:
            raise ErroDeJob("VOZ_JA_EXISTE", f"já existe a voz '{novo}' no Voicebox; escolha outro nome")

    def _listar(self, job: Job, progresso: Progresso) -> list[Path]:
        cliente = _cliente_param(job.parametros)
        perfis = self._chamar(self.cliente.listar_perfis)
        vozes = [{
            "id": p.get("id"),
            "nome": p.get("name"),
            "idioma": p.get("language"),
            "tipo": p.get("voice_type", "cloned"),
            "modelo_padrao": p.get("default_engine") or p.get("preset_engine"),
            "amostras": p.get("sample_count", 0),
            "descricao": p.get("description"),
            "cliente": COMPARTILHADAS,
        } for p in perfis]
        resultado: dict[str, Any] = {"vozes": vozes, "tags": catalogo(self.sons_liberados)}
        if self.desenhista is not None:
            try:
                omni = self._chamar(self.desenhista.listar_vozes)
            except ErroDeJob as erro:  # o Voicebox respondeu: lista o que tem e avisa
                resultado["aviso"] = f"vozes OmniVoice indisponíveis: {erro.mensagem}"
            else:
                vozes.extend({
                    "id": v["nome"],
                    "nome": v["nome"],
                    "idioma": v.get("idioma"),
                    "tipo": "omnivoice",
                    "modelo_padrao": OMNIVOICE,
                    "amostras": 1,
                    "descricao": v.get("descricao"),
                    "cliente": v.get("cliente", COMPARTILHADAS),
                    **({"velocidade": vel} if (vel := _velocidade_padrao(v)) is not None else {}),
                    "origem": _origem(v),
                    "ativa": v.get("ativa"),  # None = desenhista não disse (ou voz sem versão válida)
                    "versoes": v.get("versoes") if isinstance(v.get("versoes"), int) else 1,
                    **({"amostra": v["amostra"]} if isinstance(v.get("amostra"), str) else {}),
                } for v in omni if _permitida(v, cliente))
        destino = job.saida / "vozes.json"
        destino.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
        progresso(1.0, f"{len(vozes)} vozes")
        return [destino]

    def _achar_omni(self, voz: str, cliente: str | None = None, todas: bool = False) -> dict[str, Any] | None:
        """Voz OmniVoice pelo nome, só entre as que `cliente` pode usar (as dele e as compartilhadas).

        `todas=True` procura em todos os donos: só para conferir se o nome já existe (o nome é único no desenhista).
        """
        if self.desenhista is None:
            return None
        alvo = voz.strip().casefold()
        achadas = [v for v in self._chamar(self.desenhista.listar_vozes)
                   if str(v.get("nome", "")).strip().casefold() == alvo and (todas or _permitida(v, cliente))]
        # o mesmo nome em dois donos (não devia): a do cliente vence a compartilhada
        achadas.sort(key=lambda v: v.get("cliente", COMPARTILHADAS) != cliente)
        return achadas[0] if achadas else None

    def _achar_omni_por_id(self, voz_id: str, cliente: str | None) -> dict[str, Any] | None:
        """A voz OmniVoice exata (grupo/slug), se `cliente` pode usá-la. O dono é o grupo do id (a pasta da voz no
        desenhista), como na narração (`narracao_vozes.permitida`): o estimar e a fala nunca divergem, mesmo que o
        campo `cliente` da biblioteca diga outra coisa."""
        if self.desenhista is None:
            return None
        grupo = voz_id.split("/")[0]
        if grupo != COMPARTILHADAS and (cliente is None or grupo != cliente):
            return None
        return next((v for v in self._chamar(self.desenhista.listar_vozes) if v.get("voz_id") == voz_id), None)

    def _velocidade_da_versao(self, voz: dict[str, Any], versao: str, cliente: str | None) -> float | None:
        """A velocidade padrão de uma versão que não é a ativa (a lista só traz a da ativa)."""
        assert self.desenhista is not None
        info = self._chamar(self.desenhista.versoes, voz.get("voz_id"), cliente)
        meta = next((v for v in info.get("versoes", []) if v.get("versao") == versao), None)
        if meta is None:
            raise ErroDeJob("VERSAO_NAO_ENCONTRADA", f"a voz '{voz['nome']}' não tem a versão {versao}")
        return _velocidade_padrao(meta)

    def _falar_omni(self, job: Job, progresso: Progresso, voz: dict[str, Any], pedacos: list[str | float],
                    idioma: str, formato: str, semente: int | None, velocidade: float | None,
                    cliente: str | None, campos: dict[str, Any], versao: str | None = None,
                    prazo: float | None = None) -> list[Path]:
        """`prazo` (no relógio do motor): cada pedido ao desenhista leva o tempo que resta como timeout (no mínimo
        TIMEOUT_MINIMO_DESENHISTA_S) e, vencido o prazo, nenhum trecho novo é pedido."""
        assert self.desenhista is not None
        semente = 0 if semente is None else semente
        self._liberar_voicebox()
        wav = job.saida / "fala.wav"
        falas = [p for p in pedacos if isinstance(p, str)]
        partes: list[Path | float] = []
        try:
            for pedaco in pedacos:
                if not isinstance(pedaco, str):
                    partes.append(pedaco)
                    continue
                n = sum(1 for p in partes if isinstance(p, Path))
                progresso(0.1 + 0.8 * n / len(falas), "gerando fala (OmniVoice)"
                          + (f", trecho {n + 1} de {len(falas)}" if len(falas) > 1 else ""))
                destino = wav if len(pedacos) == 1 else job.saida / f"fala.parte-{n + 1}.wav"
                # identidade exata (grupo/slug) + cliente: o desenhista resolve essa pasta e confere o dono de novo. A
                # versão vai explícita (a ativa da lista), para o fala.json registrar a que falou mesmo se trocarem a
                # ativa. Todos os trechos com a mesma semente: a voz não muda no meio
                extra: dict[str, Any] = {}
                if prazo is not None:
                    restante = prazo - self._relogio()
                    if restante <= 0:
                        raise ErroDeJob("FALHA_FERRAMENTA", "o prazo da fala acabou antes do fim dos trechos")
                    extra["timeout_s"] = max(TIMEOUT_MINIMO_DESENHISTA_S, restante)
                self._chamar(self.desenhista.falar, voz["nome"], pedaco, idioma, semente, velocidade, destino,
                             voz.get("voz_id"), cliente, versao=versao, **extra)
                partes.append(destino)
            if len(pedacos) > 1:
                progresso(0.92, "emendando os trechos")
                emendar(partes, wav, converter=_converter_wav)
        finally:
            for parte in partes:
                if isinstance(parte, Path) and parte != wav:
                    parte.unlink(missing_ok=True)
        audio = wav
        if formato == "mp3":
            audio = job.saida / "fala.mp3"
            _converter_mp3(wav, audio)
            wav.unlink(missing_ok=True)
        meta = job.saida / "fala.json"
        meta.write_text(json.dumps({
            "voz": {"id": voz["nome"], "nome": voz["nome"]},
            "versao": versao,
            "modelo": OMNIVOICE,
            "idioma": idioma,
            "duracao_s": _duracao(audio),
            "semente": semente,
            "velocidade": velocidade,
            "caracteres": sum(len(f) for f in falas),
            "arquivo": audio.name,
            **campos,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        progresso(1.0, "concluído")
        return [audio, meta]

    def _falar(self, job: Job, progresso: Progresso, *, voz_id: str | None = None,
               limite_s: float | None = None) -> list[Path]:
        prazo = None if limite_s is None else self._relogio() + limite_s
        p = job.parametros
        voz = _texto_param(p, "voz", obrigatorio=True)
        texto = self._texto_para_falar(job)
        idioma = _enum_param(p, "idioma", IDIOMAS, "pt")
        modelo = _enum_param(p, "modelo", MODELOS, None)
        tamanho = _enum_param(p, "tamanho_modelo", TAMANHOS, None)
        formato = _enum_param(p, "formato", ["wav", "mp3"], "wav")
        semente = p.get("semente")
        if semente is not None and (not isinstance(semente, int) or isinstance(semente, bool) or semente < 0):
            raise ErroDeJob("ENTRADA_INVALIDA", "semente precisa ser inteiro >= 0")
        instrucao = p.get("instrucao")
        if instrucao is not None and (not isinstance(instrucao, str) or len(instrucao) > 500):
            raise ErroDeJob("ENTRADA_INVALIDA", "instrucao precisa ser texto de até 500 caracteres")
        cliente = _cliente_param(p)
        velocidade = p.get("velocidade")
        if velocidade is not None and (isinstance(velocidade, bool) or not isinstance(velocidade, int | float)
                                       or not 0.5 <= velocidade <= 2.0):
            raise ErroDeJob("ENTRADA_INVALIDA", "velocidade precisa ser número entre 0.5 e 2.0")
        normalizar = p.get("normalizar", True)
        if not isinstance(normalizar, bool):
            raise ErroDeJob("ENTRADA_INVALIDA", "normalizar precisa ser true ou false")
        # o dicionário é o da marca (pronuncia_cliente); sem ela, o do dono das vozes
        dono_dicionario = _cliente_param(p, "pronuncia_cliente") or cliente

        # Vozes OmniVoice (sotaque brasileiro) têm prioridade pelo nome, a menos que peçam um motor do Voicebox. A voz
        # vem antes do texto: as tags de som só valem no OmniVoice.
        versao = _versao_param(p)
        omni: dict[str, Any] | None = None
        if voz_id is not None:
            # a voz exata (a narração): sumiu ou é de outro dono = inexistente, sem cair no Voicebox
            omni = self._achar_omni_por_id(voz_id, cliente)
            if omni is None:
                raise ErroDeJob("VOZ_NAO_ENCONTRADA", f"voz OmniVoice '{voz_id}' não existe")
        elif modelo is None:
            # voz de outro dono = voz inexistente (mesma mensagem: não confirma que ela existe)
            omni = self._achar_omni(voz, cliente)
        if omni is not None:
            pedacos, campos = self._roteiro_falado(texto, idioma, dono_dicionario, normalizar, omnivoice=True)
            ativa = omni.get("ativa")
            padrao = _velocidade_padrao(omni)
            if versao is not None and versao != (ativa or "v1"):
                padrao = self._velocidade_da_versao(omni, versao, cliente)
            # sem velocidade no pedido: a padrão da versão (voz.json "velocidade", ex.: 0.9 = mais cadenciada)
            if velocidade is None:
                velocidade = padrao
            return self._falar_omni(job, progresso, omni, pedacos, idioma, formato, semente,
                                    None if velocidade is None else float(velocidade), cliente, campos,
                                    versao or ativa, prazo=prazo)

        if versao is not None:
            raise ErroDeJob("ENTRADA_INVALIDA", "versao só vale para vozes OmniVoice (as do Voicebox não têm versões)")
        perfil = self._achar_perfil(voz)
        if perfil is None:
            raise ErroDeJob("VOZ_NAO_ENCONTRADA", f"voz '{voz}' não existe (veja listar-vozes)")
        pedacos, campos = self._roteiro_falado(texto, idioma, dono_dicionario, normalizar, omnivoice=False)
        if _usa_receita_ptbr(perfil, modelo, idioma):
            # Receita aprovada de ouvido (04/12/2026) para as vozes prontas do Qwen em PT-BR (Cubo Ryan/Sohee).
            # Quem manda instrucao/semente próprias continua no controle.
            instrucao = instrucao or INSTRUCAO_PTBR
            semente = SEMENTE_PTBR if semente is None else semente

        # engine nulo explícito: o Voicebox usa o motor padrão do perfil (omitido, ele assumiria "qwen").
        pedido: dict[str, Any] = {"profile_id": perfil["id"], "language": idioma, "engine": modelo}
        if tamanho:
            pedido["model_size"] = tamanho
        if semente is not None:
            pedido["seed"] = semente
        if instrucao:
            pedido["instruct"] = instrucao

        self._liberar_para_fala()
        falas = [p for p in pedacos if isinstance(p, str)]
        # o Voicebox não tem velocidade: o atempo ajusta cada trecho ANTES da emenda, senão a [pausa] encolheria junto
        vel = None if velocidade is None or abs(float(velocidade) - 1.0) < 1e-3 else float(velocidade)
        wav = job.saida / "fala.wav"
        partes: list[Path | float] = []
        finais: list[dict[str, Any]] = []
        try:
            for pedaco in pedacos:
                if not isinstance(pedaco, str):
                    partes.append(pedaco)
                    continue
                n = len(finais)
                progresso(0.05, "enviando ao Voicebox" + (f" (trecho {n + 1} de {len(falas)})" if len(falas) > 1 else ""))
                geracao = self._chamar(self.cliente.gerar, {**pedido, "text": pedaco})
                final = self._esperar_geracao(geracao["id"], progresso)
                progresso(0.9, "baixando áudio")
                destino = wav if len(pedacos) == 1 else job.saida / f"fala.parte-{n + 1}.wav"
                self._chamar(self.cliente.baixar_audio, final["id"], destino)
                finais.append(final)
                partes.append(destino)
                if vel is not None:
                    progresso(0.9, "ajustando a velocidade")
                    _atempo(destino, vel)
            if len(pedacos) > 1:
                progresso(0.92, "emendando os trechos")
                emendar(partes, wav, converter=_converter_wav)
        finally:
            for parte in partes:
                if isinstance(parte, Path) and parte != wav:
                    parte.unlink(missing_ok=True)
        audio = wav
        if formato == "mp3":
            audio = job.saida / "fala.mp3"
            _converter_mp3(wav, audio)
            wav.unlink(missing_ok=True)

        final = finais[-1]
        meta = job.saida / "fala.json"
        meta.write_text(json.dumps({
            "voz": {"id": perfil["id"], "nome": perfil.get("name")},
            "geracao_id": final["id"],
            **({"geracoes": [f["id"] for f in finais]} if len(finais) > 1 else {}),
            "modelo": final.get("engine"),
            "tamanho_modelo": final.get("model_size"),
            "idioma": idioma,
            # com atempo ou emenda, a duração do Voicebox não é a do arquivo final: mede o arquivo (wav ou mp3)
            "duracao_s": _duracao(audio) if (vel is not None or len(pedacos) > 1) else final.get("duration"),
            "semente": final.get("seed"),
            "velocidade": vel,
            "caracteres": sum(len(f) for f in falas),
            "arquivo": audio.name,
            **campos,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        progresso(1.0, "concluído")
        return [audio, meta]

    def _clonar(self, job: Job, progresso: Progresso) -> list[Path]:
        p = job.parametros
        # Consentimento primeiro: sem ele nada é enviado ao Voicebox.
        if p.get("consentimento") is not True:
            raise ErroDeJob("ENTRADA_INVALIDA",
                            "clonar-voz exige consentimento: true (clone só a sua voz ou com autorização do dono)")
        versao_de = _texto_param(p, "versao_de")
        nome = _texto_param(p, "nome", obrigatorio=not versao_de)
        if versao_de and nome:
            raise ErroDeJob("ENTRADA_INVALIDA", "use nome (voz nova) ou versao_de (nova versão), não os dois")
        if len(nome) > 100:
            raise ErroDeJob("ENTRADA_INVALIDA", "nome com mais de 100 caracteres")
        idioma = _enum_param(p, "idioma", IDIOMAS, "pt")
        modelo_padrao = _enum_param(p, "modelo_padrao", MODELOS_CLONE, None)
        if versao_de:
            if modelo_padrao not in (None, OMNIVOICE):
                raise ErroDeJob("ENTRADA_INVALIDA", "versões só existem nas vozes OmniVoice (modelo_padrao: omnivoice)")
            modelo_padrao = OMNIVOICE
        ativar = _bool_param(p, "ativar", True)
        nota = _nota_param(p)
        velocidade = _velocidade_param(p)
        if modelo_padrao != OMNIVOICE and (nota or velocidade is not None or "ativar" in p):
            raise ErroDeJob("ENTRADA_INVALIDA", "nota, velocidade e ativar só valem com modelo_padrao omnivoice")
        whisper = _enum_param(p, "whisper", WHISPERS, WHISPER_PADRAO)
        transcricao = p.get("transcricao")
        if transcricao is not None and (not isinstance(transcricao, str) or not transcricao.strip()
                                        or len(transcricao) > 1000):
            raise ErroDeJob("ENTRADA_INVALIDA", "transcricao precisa ser texto de 1 a 1000 caracteres")
        descricao = p.get("descricao")
        if descricao is not None and (not isinstance(descricao, str) or len(descricao) > 300):
            raise ErroDeJob("ENTRADA_INVALIDA", "descricao precisa ser texto de até 300 caracteres")
        adicionar = p.get("adicionar", False) is True
        omni = modelo_padrao == OMNIVOICE
        dono = _cliente_param(p)
        if omni and dono in (None, COMPARTILHADAS):
            # voz de pessoa real em compartilhadas = qualquer cliente poderia usar
            raise ErroDeJob("ENTRADA_INVALIDA", "voz de pessoa real precisa de um cliente dono (parâmetro cliente, "
                                                "diferente de compartilhadas)")
        if not omni and dono is not None:
            raise ErroDeJob("ENTRADA_INVALIDA", "Voicebox não guarda dono; use o motor OmniVoice "
                                                "(modelo_padrao: omnivoice)")

        audios = [e for e in job.entradas if e.suffix.lower() in EXTENSOES_AUDIO]
        if len(job.entradas) != 1 or len(audios) != 1:
            raise ErroDeJob("ENTRADA_INVALIDA",
                            f"informe exatamente uma amostra de áudio ({', '.join(sorted(EXTENSOES_AUDIO))})")
        amostra = audios[0]
        if not amostra.is_file():
            raise ErroDeJob("ENTRADA_INVALIDA", f"amostra não existe: {amostra.name}")

        if omni:
            if self.desenhista is None:
                raise ErroDeJob("FALHA_FERRAMENTA", "desenhista (OmniVoice) não configurado (DESENHISTA_URL)")
            if adicionar:
                raise ErroDeJob("ENTRADA_INVALIDA", "vozes omnivoice têm uma amostra só (adicionar não vale; "
                                                    "para trocar a amostra, use versao_de)")
            if versao_de:
                alvo = self._omni_existente(versao_de, dono)
                _conferir_dona(alvo, dono)
                nome = alvo["nome"]
            elif self._achar_omni(nome, todas=True) is not None or self._achar_perfil(nome) is not None:
                raise ErroDeJob("VOZ_JA_EXISTE", f"já existe a voz '{nome}'; escolha outro nome")
            existente = None
        else:
            existente = self._achar_perfil(nome)
            if existente is not None and not adicionar:
                raise ErroDeJob("VOZ_JA_EXISTE",
                                f"já existe a voz '{nome}'; use adicionar: true para mais uma amostra")

        nome_amostra = amostra.name
        aviso = None
        wav = job.saida / "referencia.wav"
        try:
            if omni:  # converte (e corta) antes de transcrever: a transcrição tem de ser a do trecho salvo
                _converter_wav(amostra, wav)
                duracao = _duracao(wav)
                if duracao is not None and duracao > MAX_AMOSTRA_OMNI_S:
                    _cortar_wav(wav, MAX_AMOSTRA_OMNI_S)
                    aviso = (f"amostra com {duracao:.1f} s cortada nos primeiros {MAX_AMOSTRA_OMNI_S:.0f} s (o "
                             "OmniVoice usa até 15 s); a transcrição foi refeita sobre o trecho cortado")
                    transcricao = None
                amostra = wav

            if transcricao is None:
                progresso(0.1, "transcrevendo a amostra")
                transcricao = self._transcrever(amostra, idioma, whisper, progresso)
                if not transcricao.strip():
                    raise ErroDeJob("ENTRADA_INVALIDA", "a amostra não tem fala reconhecível")
                transcricao = transcricao.strip()[:1000]

            agora = datetime.now(UTC).isoformat(timespec="seconds")
            if omni:
                progresso(0.6, "salvando a voz no OmniVoice")
                texto_desc = f"Consentimento declarado via cubo-studio em {agora}."
                if descricao:
                    texto_desc = f"{descricao} | {texto_desc}"
                meta = {"origem": "clonada", "nota": _nota_com_corte(nota, aviso is not None),
                        "velocidade": velocidade}
                extra: dict[str, Any] = {"metadados": meta}
                if versao_de:
                    extra.update(versao_de=alvo["voz_id"], ativar=ativar)
                criada = self._chamar(self.desenhista.criar_voz, nome, wav, transcricao, texto_desc[:500], idioma,
                                      dono, _nome_novo=not versao_de, **extra)
                destino = job.saida / "voz.json"
                destino.write_text(json.dumps({
                    "id": criada["nome"],
                    "nome": criada["nome"],
                    "idioma": idioma,
                    "modelo_padrao": OMNIVOICE,
                    "cliente": dono,
                    "versao": criada.get("versao"),
                    "ativa": criada.get("ativa"),
                    "perfil_criado": not versao_de,
                    "amostra": {"arquivo": nome_amostra, "transcricao": transcricao},
                    "consentimento": {"declarado": True, "em": agora},
                    **({"aviso": aviso} if aviso else {}),
                }, ensure_ascii=False, indent=2), encoding="utf-8")
                progresso(1.0, "voz pronta")
                return [destino]
        finally:
            if omni:  # nenhum WAV fica para trás, nem se a transcrição, o corte ou o desenhista falharem
                wav.unlink(missing_ok=True)
        criado = False
        if existente is None:
            progresso(0.5, "criando perfil")
            texto_desc = f"Consentimento declarado via cubo-studio em {agora}."
            if descricao:
                texto_desc = f"{descricao} | {texto_desc}"
            dados: dict[str, Any] = {"name": nome, "language": idioma, "voice_type": "cloned",
                                     "description": texto_desc[:500]}
            if modelo_padrao:
                dados["default_engine"] = modelo_padrao
            perfil = self._chamar(self.cliente.criar_perfil, dados)
            criado = True
        else:
            perfil = existente

        progresso(0.7, "enviando amostra")
        try:
            amostra_resp = self._chamar(self.cliente.adicionar_amostra, perfil["id"], amostra, transcricao)
        except ErroDeJob:
            if criado:  # não deixa perfil vazio para trás
                try:
                    self.cliente.apagar_perfil(perfil["id"])
                except Exception:  # noqa: BLE001 - melhor esforço
                    log.exception("falha ao apagar o perfil %s após erro na amostra", perfil["id"])
            raise

        destino = job.saida / "voz.json"
        destino.write_text(json.dumps({
            "id": perfil["id"],
            "nome": perfil.get("name", nome),
            "idioma": perfil.get("language", idioma),
            "modelo_padrao": perfil.get("default_engine"),
            "perfil_criado": criado,
            "amostra": {"id": amostra_resp.get("id"), "arquivo": amostra.name, "transcricao": transcricao},
            "consentimento": {"declarado": True, "em": agora},
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        progresso(1.0, "voz pronta")
        return [destino]

    def _desenhar(self, job: Job, progresso: Progresso) -> list[Path]:
        """Voz a partir de uma descrição (OmniVoice BR-PT, no desenhista).

        A prévia aprovada (descrição + semente) vira a referência de uma voz salva no desenhista, que fala por
        clonagem dessa referência. Assim a voz fica a mesma em qualquer texto; gerar tudo por descrição mudaria o
        timbre a cada fala.
        """
        if self.desenhista is None:
            raise ErroDeJob("FALHA_FERRAMENTA", "desenhista não configurado (DESENHISTA_URL)")
        p = job.parametros
        descricao = _texto_param(p, "descricao", obrigatorio=True)
        if len(descricao) > 300:
            raise ErroDeJob("ENTRADA_INVALIDA", "descricao com mais de 300 caracteres")
        nome = _texto_param(p, "nome")
        if len(nome) > 100:
            raise ErroDeJob("ENTRADA_INVALIDA", "nome com mais de 100 caracteres")
        idioma = _enum_param(p, "idioma", IDIOMAS_DESENHO, "pt")
        formato = _enum_param(p, "formato", ["wav", "mp3"], "mp3")
        semente = _inteiro_param(p, "semente", 0, 0, 2**31 - 1)
        variacoes = _inteiro_param(p, "variacoes", 1, 1, MAX_VARIACOES)
        if nome and variacoes > 1:
            raise ErroDeJob("ENTRADA_INVALIDA",
                            "para criar a voz, mande só a semente escolhida (variacoes: 1); "
                            "sem nome, ouça as prévias primeiro")
        texto = _texto_param(p, "texto_referencia") or TEXTO_REFERENCIA.get(idioma) or TEXTO_REFERENCIA["en"]
        if len(texto) > 300:
            raise ErroDeJob("ENTRADA_INVALIDA", "texto_referencia com mais de 300 caracteres")
        versao_de = _texto_param(p, "versao_de")
        ativar = _bool_param(p, "ativar", True)
        nota = _nota_param(p)
        velocidade = _velocidade_param(p)
        cliente = _cliente_param(p)
        alvo = None
        if versao_de:
            if nome:
                raise ErroDeJob("ENTRADA_INVALIDA", "use nome (voz nova) ou versao_de (nova versão), não os dois")
            if variacoes > 1:
                raise ErroDeJob("ENTRADA_INVALIDA", "para salvar a versão, mande só a semente escolhida (variacoes: 1)")
            alvo = self._omni_existente(versao_de, cliente)
            _conferir_dona(alvo, cliente)
        if nome and (self._achar_omni(nome, todas=True) is not None or self._achar_perfil(nome) is not None):
            raise ErroDeJob("VOZ_JA_EXISTE", f"já existe a voz '{nome}'; escolha outro nome")

        previas: list[dict[str, Any]] = []
        wavs: list[Path] = []
        self._liberar_voicebox()
        for i in range(variacoes):
            s = semente + i
            progresso(0.1 + 0.6 * i / variacoes, f"desenhando a voz (semente {s})")
            wav = job.saida / f"previa-s{s}.wav"
            self._chamar(self.desenhista.desenhar, descricao, texto, idioma, s, wav)
            wavs.append(wav)
            previas.append({"semente": s, "wav": wav})

        voz = None
        if nome or alvo is not None:
            progresso(0.8, "salvando a versão" if alvo is not None else "salvando a voz")
            agora = datetime.now(UTC).isoformat(timespec="seconds")
            # o prefixo "Voz desenhada (" continua: o painel antigo reconhece as desenhadas por ele
            desc = f"Voz desenhada (OmniVoice, semente {semente}, {agora}): {descricao}"[:500]
            meta = {"origem": "desenhada", "atributos": descricao, "semente": semente, "nota": nota,
                    "velocidade": velocidade}
            if alvo is not None:
                dono = alvo.get("cliente", COMPARTILHADAS)
                criada = self._chamar(self.desenhista.criar_voz, alvo["nome"], wavs[0], texto, desc, idioma, dono,
                                      versao_de=alvo["voz_id"], ativar=ativar, metadados=meta)
            else:
                dono = cliente or COMPARTILHADAS
                criada = self._chamar(self.desenhista.criar_voz, nome, wavs[0], texto, desc, idioma, dono,
                                      metadados=meta, _nome_novo=True)
            voz = {"id": criada["nome"], "nome": criada["nome"], "modelo_padrao": OMNIVOICE, "cliente": dono,
                   "versao": criada.get("versao"), "ativa": criada.get("ativa")}

        saidas: list[Path] = []
        for previa in previas:
            audio = previa.pop("wav")
            if formato == "mp3":
                mp3 = audio.with_suffix(".mp3")
                _converter_mp3(audio, mp3)
                audio.unlink(missing_ok=True)
                audio = mp3
            previa["arquivo"] = audio.name
            saidas.append(audio)

        meta = job.saida / "desenho.json"
        meta.write_text(json.dumps({
            "descricao": descricao,
            "idioma": idioma,
            "texto_referencia": texto,
            "previas": previas,
            "voz": voz,
            "proximo_passo": (f"use falar com voz '{voz['nome']}'" if voz else
                              "ouça as prévias; para criar, repita com nome e a semente escolhida"),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        progresso(1.0, "voz pronta" if voz else f"{len(previas)} prévia(s)")
        return [*saidas, meta]

    # ---- apoio ---------------------------------------------------------------------------------------------

    def _texto_para_falar(self, job: Job) -> str:
        texto = job.parametros.get("texto")
        if texto is not None and not isinstance(texto, str):
            raise ErroDeJob("ENTRADA_INVALIDA", "texto precisa ser string")
        if not texto:
            txts = [e for e in job.entradas if e.suffix.lower() == ".txt"]
            if not txts:
                raise ErroDeJob("ENTRADA_INVALIDA", "informe o parâmetro texto ou uma entrada .txt")
            if not txts[0].is_file():
                raise ErroDeJob("ENTRADA_INVALIDA", f"entrada não existe: {txts[0].name}")
            try:
                texto = txts[0].read_text(encoding="utf-8")
            except UnicodeDecodeError as erro:
                raise ErroDeJob("ENTRADA_INVALIDA", f"{txts[0].name} não está em UTF-8") from erro
        texto = texto.strip()
        if not texto:
            raise ErroDeJob("ENTRADA_INVALIDA", "texto vazio")
        if len(texto) > MAX_CARACTERES:
            raise ErroDeJob("ENTRADA_INVALIDA", f"texto com {len(texto)} caracteres (máximo {MAX_CARACTERES})")
        return texto

    def _roteiro_falado(self, texto: str, idioma: str | None, cliente: str | None, normalizar: bool, *,
                        omnivoice: bool) -> tuple[list[str | float], dict[str, Any]]:
        """Texto com tags -> pedaços (o texto falado de cada trecho ou os segundos de silêncio) e os campos do
        fala.json. Cada trecho é normalizado sozinho (pt: dicionário do cliente); as marcas de som e de pronúncia
        atravessam a normalização e só depois viram o texto final. As palavras proibidas do cliente são conferidas
        no texto falado inteiro, normalizado ou não."""
        roteiro = analisar(texto, omnivoice=omnivoice, sons_liberados=self.sons_liberados)
        # dicionário do cliente corrompido não derruba a fala: vale o global e o aviso vai para o fala.json
        dicionario, proibidas, avisos = self.pronuncias.dicionario_com_avisos(cliente)
        avisos = [*avisos, *roteiro.avisos]
        normalizou = normalizar and idioma == "pt"
        substituicoes: list[dict[str, str]] = list(roteiro.pronuncias)
        pedacos: list[str | float] = []
        # só som não é fala: "[pausa] [risada]" não tem nada para falar (o som precisa de texto em volta)
        sem_sons = {k: v for k, v in roteiro.marcas.items() if not k.startswith("som")}
        tem_palavras = False
        for pedaco in roteiro.pedacos:
            if isinstance(pedaco, Pausa):
                pedacos.append(pedaco.segundos)
                continue
            falado = pedaco.texto
            if normalizou:
                resultado = normalizar_texto(falado, dicionario)
                falado = resultado.texto
                substituicoes += [s for s in resultado.substituicoes if s not in substituicoes]
                avisos += [a for a in resultado.avisos if a not in avisos]
            # limpeza final, em qualquer idioma e normalizando ou não: colchete, chave e barra que sobraram (ou que o
            # dicionário trouxe) saem ANTES de as marcas virarem os tokens do OmniVoice
            falado, sujo = limpar_simbolos(falado)
            if sujo and AVISO_SIMBOLOS not in avisos:
                avisos.append(AVISO_SIMBOLOS)
            sem_som = trocar_marcas(falado, sem_sons)
            if re.search(r"\w", sem_som) is None:
                continue  # só som (ou nada) depois da normalização: o modelo não recebe o token sozinho
            tem_palavras = True
            pedacos.append(trocar_marcas(falado, roteiro.marcas))
        pedacos = _juntar_pausas(pedacos)
        falas = [p for p in pedacos if isinstance(p, str)]
        if not falas or not tem_palavras:
            raise ErroDeJob("ENTRADA_INVALIDA", "texto sem nada para falar depois da normalização e das tags "
                                                "(só emojis, símbolos ou tags?)")
        if len(falas) > MAX_TRECHOS:
            raise ErroDeJob("ENTRADA_INVALIDA",
                            f"roteiro com {len(falas)} trechos (máximo {MAX_TRECHOS}): cada [pausa] abre um trecho "
                            "novo; use menos pausas ou divida o roteiro em mais de uma fala")
        texto_falado = "\n".join(falas)
        if len(texto_falado) > MAX_CARACTERES:
            raise ErroDeJob("ENTRADA_INVALIDA",
                            f"texto falado com {len(texto_falado)} caracteres (máximo {MAX_CARACTERES})")
        if achadas := proibidas_no_texto(texto_falado, proibidas):
            raise ErroDeJob("ENTRADA_INVALIDA",
                            f"o texto falado tem palavra proibida para o cliente {cliente}: {', '.join(achadas)}. "
                            "Corrija o texto ou cadastre a pronúncia certa (capacidade pronuncia, acao adicionar)")
        campos: dict[str, Any] = {"normalizado": normalizou, "texto": texto, "texto_falado": texto_falado,
                                  "substituicoes": substituicoes, "avisos": avisos}
        if roteiro.tem_tags():
            campos["tags"] = roteiro.resumo()
        return pedacos, campos

    def _achar_perfil(self, voz: str) -> dict[str, Any] | None:
        perfis = self._chamar(self.cliente.listar_perfis)
        for perfil in perfis:
            if perfil.get("id") == voz:
                return perfil
        alvo = voz.strip().casefold()
        for perfil in perfis:
            if str(perfil.get("name", "")).strip().casefold() == alvo:
                return perfil
        return None

    def _transcrever(self, amostra: Path, idioma: str, whisper: str | None, progresso: Progresso) -> str:
        limite = self._relogio() + self.timeout_s
        reparado = False
        self._liberar_para_whisper()
        while True:
            try:
                return self._chamar(self.cliente.transcrever, amostra, idioma, whisper)
            except ModeloBaixando as baixando:
                # O 202 dispara no Voicebox um download + carga em segundo plano. Chamar /transcribe de novo
                # antes dela acabar abre uma segunda carga em paralelo, e as duas juntas deixam pesos no
                # device "meta" (o Whisper quebrado fica na memória até ser descarregado). Por isso: esperar.
                self._esperar_download(baixando.modelo, limite, progresso)
            except ErroDeJob as erro:
                if reparado or erro.codigo != "FALHA_FERRAMENTA" or "device meta" not in erro.mensagem:
                    raise
                # Whisper carregado pela metade (ver acima): descarrega e tenta uma vez mais.
                reparado = True
                log.warning("Whisper do Voicebox com pesos no device meta; descarregados: %s",
                            descarregar_modelos(self.cliente))
                progresso(0.1, "recarregando o Whisper do Voicebox")

    def _esperar_download(self, modelo: str | None, limite: float, progresso: Progresso) -> None:
        """Espera o Voicebox concluir a tarefa de download (ela só sai da lista depois de carregar o modelo)."""
        while True:
            if self._relogio() >= limite:
                raise ErroDeJob("TEMPO_ESGOTADO", "o Whisper do Voicebox não terminou de baixar")
            progresso(0.1, "Voicebox baixando o Whisper")
            self._dormir(max(self.intervalo_s, 5.0))
            tarefas = self._chamar(self.cliente.tarefas_ativas).get("downloads") or []
            if modelo:
                minhas = [t for t in tarefas if t.get("model_name") == modelo]
            else:
                minhas = [t for t in tarefas if str(t.get("model_name", "")).startswith("whisper")]
            falhas = [t for t in minhas if t.get("status") == "error"]
            if falhas:
                raise ErroDeJob("FALHA_FERRAMENTA",
                                f"Voicebox não conseguiu baixar o {falhas[0].get('model_name')}: "
                                f"{falhas[0].get('error') or 'erro sem detalhe'}")
            if not minhas:
                return

    def _esperar_geracao(self, geracao_id: str, progresso: Progresso) -> dict[str, Any]:
        limite = self._relogio() + self.timeout_s
        try:
            while True:
                atual = self._chamar(self.cliente.geracao, geracao_id)
                estado = atual.get("status") or "completed"
                if estado == "completed":
                    return atual
                if estado in ("failed", "cancelled"):
                    raise ErroDeJob("FALHA_FERRAMENTA", f"Voicebox: geração {estado}: {atual.get('error') or ''}")
                if self._relogio() >= limite:
                    self._cancelar(geracao_id)
                    raise ErroDeJob("TEMPO_ESGOTADO", f"geração passou de {self.timeout_s:.0f}s")
                etapa = "Voicebox carregando/baixando o modelo" if estado == "loading_model" else "gerando fala"
                progresso(0.1 if estado == "loading_model" else 0.5, etapa)
                self._dormir(self.intervalo_s)
        except JobCancelado:
            self._cancelar(geracao_id)
            raise

    def _cancelar(self, geracao_id: str) -> None:
        try:
            self.cliente.cancelar(geracao_id)
        except Exception:  # noqa: BLE001 - melhor esforço
            log.exception("falha ao cancelar a geração %s no Voicebox", geracao_id)

    @staticmethod
    def _chamar(funcao: Callable[..., Any], *args: Any, _nome_novo: bool = False, **kwargs: Any) -> Any:
        """Chama o Voicebox e traduz os erros para códigos do cubo-studio. `_nome_novo`: a chamada cria ou renomeia
        uma voz, então o 409 do desenhista é nome já usado (VOZ_JA_EXISTE)."""
        try:
            return funcao(*args, **kwargs)
        except VoiceboxIndisponivel as erro:
            raise ErroDeJob("VOICEBOX_INDISPONIVEL", f"Voicebox fora do ar: {erro}") from erro
        except DesenhistaIndisponivel as erro:
            raise ErroDeJob("FALHA_FERRAMENTA", f"desenhista fora do ar: {erro}") from erro
        except ErroDesenhista as erro:
            if erro.status == 409 and _nome_novo:
                # nome já usado (corrida com outro pedido que criou/renomeou para o mesmo nome)
                raise ErroDeJob("VOZ_JA_EXISTE", f"desenhista recusou: {erro.detalhe}") from erro
            if erro.status in (409, 422):  # 409: versão ativa/única, voz.json ilegível (corrida com outro pedido)
                raise ErroDeJob("ENTRADA_INVALIDA", f"desenhista recusou: {erro.detalhe}") from erro
            if erro.status == 404:
                raise ErroDeJob("NAO_ENCONTRADO", f"desenhista: {erro.detalhe}") from erro
            raise ErroDeJob("FALHA_FERRAMENTA", f"desenhista HTTP {erro.status}: {erro.detalhe}") from erro
        except ErroVoicebox as erro:
            if erro.status in (400, 413, 422):
                raise ErroDeJob("ENTRADA_INVALIDA", f"Voicebox recusou: {erro.detalhe}") from erro
            if erro.status == 404:
                raise ErroDeJob("NAO_ENCONTRADO", f"Voicebox: {erro.detalhe}") from erro
            raise ErroDeJob("FALHA_FERRAMENTA", f"Voicebox HTTP {erro.status}: {erro.detalhe}") from erro


def _juntar_pausas(pedacos: list[str | float]) -> list[str | float]:
    """Silêncios seguidos (um trecho sumiu na normalização) viram um só, até PAUSA_MAXIMA."""
    juntos: list[str | float] = []
    for pedaco in pedacos:
        if not isinstance(pedaco, str) and juntos and not isinstance(juntos[-1], str):
            juntos[-1] = min(PAUSA_MAXIMA, round(juntos[-1] + pedaco, 3))
        else:
            juntos.append(pedaco)
    return juntos


def _whisper(nome: str) -> bool:
    return nome.startswith("whisper")


def _sondar(saude: Callable[[float], dict[str, Any]], chave: str) -> Any:
    try:
        dados = saude(SONDA_VRAM_TIMEOUT_S)
    except Exception as erro:  # noqa: BLE001 - serviço fora do ar conta 0 (a central fica mais cautelosa)
        log.warning("sonda de VRAM sem resposta: %s", erro)
        return None
    return dados.get(chave) if isinstance(dados, dict) else None


def _mb(valor: Any) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int | float) or not math.isfinite(valor) or valor < 0:
        return 0
    return int(valor)


def descarregar_modelos(cliente: ClienteVoiceboxBase, manter: Callable[[str], bool] | None = None) -> list[str]:
    """Pede ao Voicebox para descarregar todo modelo carregado (menos os que `manter` aceitar). Devolve os nomes
    descarregados."""
    feitos = []
    try:
        modelos = cliente.modelos()
    except Exception:  # noqa: BLE001
        log.exception("falha ao consultar os modelos do Voicebox")
        return feitos
    for modelo in modelos:
        if modelo.get("loaded") and not (manter and manter(str(modelo.get("model_name", "")))):
            try:
                cliente.descarregar_modelo(modelo["model_name"])
                feitos.append(modelo["model_name"])
            except Exception:  # noqa: BLE001
                log.exception("falha ao descarregar %s no Voicebox", modelo.get("model_name"))
    return feitos


def _cliente_param(p: dict[str, Any], campo: str = "cliente") -> str | None:
    cliente = p.get(campo)
    if cliente is None:
        return None
    if not isinstance(cliente, str) or not CLIENTE_RE.fullmatch(cliente):
        raise ErroDeJob("ENTRADA_INVALIDA", f"{campo} precisa ser o id da pasta do cliente (minúsculas, números e hífen)")
    return cliente


def _velocidade_padrao(voz: dict[str, Any]) -> float | None:
    """A velocidade padrão do voz.json, se válida: número finito entre 0.5 e 2.0 (nem bool nem texto).

    Inválida: registra no log e ignora (a voz fala no ritmo natural).
    """
    valor = voz.get("velocidade")
    if valor is None:
        return None
    if (isinstance(valor, bool) or not isinstance(valor, int | float) or not math.isfinite(valor)
            or not 0.5 <= valor <= 2.0):
        log.warning("velocidade inválida no voz.json da voz %r: %r (ignorada)", voz.get("nome"), valor)
        return None
    return float(valor)


def _origem(voz: dict[str, Any]) -> str:
    """desenhada ou clonada: o campo do desenhista; nas vozes antigas, pelo prefixo da descrição."""
    if voz.get("origem") in ("desenhada", "clonada"):
        return voz["origem"]
    return "desenhada" if str(voz.get("descricao") or "").startswith(PREFIXO_DESENHADA) else "clonada"


def _conferir_dona(voz: dict[str, Any], cliente: str | None) -> None:
    """Mudar uma voz (versão nova, ativar, renomear, apagar versão) só o dono. Voz compartilhada: só sem cliente
    (quem só pode usá-la não muda a voz de todos). Vozes de outro dono nem chegam aqui (são inexistentes)."""
    if voz.get("cliente", COMPARTILHADAS) != (cliente or COMPARTILHADAS):
        raise ErroDeJob("ENTRADA_INVALIDA", f"a voz '{voz.get('nome')}' é compartilhada: para mudá-la, "
                                            "mande sem cliente")


def _versao_param(p: dict[str, Any], obrigatorio: bool = False) -> str | None:
    versao = p.get("versao")
    if versao is None:
        if obrigatorio:
            raise ErroDeJob("ENTRADA_INVALIDA", "parâmetro obrigatório: versao (ex.: v2)")
        return None
    if not isinstance(versao, str) or not VERSAO_RE.fullmatch(versao):
        raise ErroDeJob("ENTRADA_INVALIDA", f"versao inválida: {versao!r} (ex.: v2)")
    return versao


def _bool_param(p: dict[str, Any], nome: str, padrao: bool) -> bool:
    valor = p.get(nome, padrao)
    if not isinstance(valor, bool):
        raise ErroDeJob("ENTRADA_INVALIDA", f"{nome} precisa ser true ou false")
    return valor


def _velocidade_param(p: dict[str, Any]) -> float | None:
    velocidade = p.get("velocidade")
    if velocidade is None:
        return None
    if (isinstance(velocidade, bool) or not isinstance(velocidade, int | float) or not math.isfinite(velocidade)
            or not 0.5 <= velocidade <= 2.0):
        raise ErroDeJob("ENTRADA_INVALIDA", "velocidade precisa ser número entre 0.5 e 2.0")
    return float(velocidade)


def _nota_param(p: dict[str, Any]) -> str | None:
    nota = _texto_param(p, "nota")
    if len(nota) > MAX_NOTA:
        raise ErroDeJob("ENTRADA_INVALIDA", f"nota com mais de {MAX_NOTA} caracteres")
    return nota or None


def _permitida(voz: dict[str, Any], cliente: str | None) -> bool:
    """A voz OmniVoice é compartilhada ou do próprio cliente. Sem cliente, só as compartilhadas."""
    dono = voz.get("cliente", COMPARTILHADAS)
    return dono == COMPARTILHADAS or (cliente is not None and dono == cliente)


def _texto_param(p: dict[str, Any], nome: str, obrigatorio: bool = False) -> str:
    valor = p.get(nome)
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        if obrigatorio:
            raise ErroDeJob("ENTRADA_INVALIDA", f"parâmetro obrigatório: {nome}")
        return ""
    if not isinstance(valor, str):
        raise ErroDeJob("ENTRADA_INVALIDA", f"{nome} precisa ser texto")
    return valor.strip()


def _usa_receita_ptbr(perfil: dict[str, Any], modelo: str | None, idioma: str | None) -> bool:
    """Voz pronta do Qwen CustomVoice falando português (o motor escolhido é o do perfil ou o próprio CustomVoice)."""
    return (idioma == "pt" and perfil.get("voice_type") == "preset"
            and perfil.get("preset_engine") == "qwen_custom_voice" and modelo in (None, "qwen_custom_voice"))


def _inteiro_param(p: dict[str, Any], nome: str, padrao: int, minimo: int, maximo: int) -> int:
    valor = p.get(nome, padrao)
    if not isinstance(valor, int) or isinstance(valor, bool) or not minimo <= valor <= maximo:
        raise ErroDeJob("ENTRADA_INVALIDA", f"{nome} precisa ser inteiro entre {minimo} e {maximo}")
    return valor


def _enum_param(p: dict[str, Any], nome: str, opcoes: list[str], padrao: str | None) -> str | None:
    valor = p.get(nome, padrao)
    if valor is None:
        return None
    if valor not in opcoes:
        raise ErroDeJob("ENTRADA_INVALIDA", f"{nome} inválido: {valor!r} (opções: {', '.join(opcoes)})")
    return valor


def _ffmpeg(cmd: list[str], oque: str) -> subprocess.CompletedProcess[str]:
    """Roda o ffmpeg com tempo limite: travado (arquivo estranho, disco lento) vira erro claro, não um job eterno."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=FFMPEG_TIMEOUT_S)
    except subprocess.TimeoutExpired as erro:
        raise ErroDeJob("FALHA_FERRAMENTA",
                        f"ffmpeg passou do tempo limite ({FFMPEG_TIMEOUT_S:.0f} s) ao {oque}") from erro


def _duracao(audio: Path) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return None
    try:
        proc = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                               str(audio)], capture_output=True, text=True, timeout=FFPROBE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        log.warning("ffprobe passou de %s s medindo %s (duração fica sem valor)", FFPROBE_TIMEOUT_S, audio.name)
        return None
    try:
        return round(float(proc.stdout.strip()), 2)
    except ValueError:
        return None


def _converter_wav(origem: Path, destino: Path) -> None:
    """Qualquer áudio -> WAV mono 24 kHz (a taxa do OmniVoice), para a referência das vozes salvas."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise ErroDeJob("FALHA_FERRAMENTA", "ffmpeg não encontrado para converter a amostra")
    proc = _ffmpeg([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(origem), "-ac", "1", "-ar", "24000",
                    "-c:a", "pcm_s16le", str(destino)], "converter a amostra")
    if proc.returncode != 0:
        raise ErroDeJob("ENTRADA_INVALIDA", f"amostra ilegível: {proc.stderr.strip()[-500:]}")


def _cortar_wav(wav: Path, segundos: float) -> None:
    """Fica só com os primeiros `segundos` do WAV (fade de 50 ms no fim, para não estalar), no lugar."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise ErroDeJob("FALHA_FERRAMENTA", "ffmpeg não encontrado para cortar a amostra")
    temporario = wav.with_name(f"{wav.stem}.corte.wav")
    try:
        proc = _ffmpeg([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(wav), "-t", f"{segundos:g}",
                        "-af", f"afade=t=out:st={segundos - 0.05:g}:d=0.05", "-c:a", "pcm_s16le", str(temporario)],
                       "cortar a amostra")
        if proc.returncode != 0:
            raise ErroDeJob("FALHA_FERRAMENTA", f"não deu para cortar a amostra: {proc.stderr.strip()[-500:]}")
        os.replace(temporario, wav)
    finally:  # ffmpeg travado (tempo limite) ou com erro: o temporário não fica para trás
        temporario.unlink(missing_ok=True)


SUFIXO_CORTE = "amostra cortada em 15 s"


def _nota_com_corte(nota: str | None, cortada: bool) -> str | None:
    """A nota da versão, com o registro do corte no fim, sem passar de MAX_NOTA (corta a nota do usuário)."""
    if not cortada:
        return nota
    if not nota:
        return SUFIXO_CORTE
    return f"{nota[:MAX_NOTA - len(SUFIXO_CORTE) - 2]}; {SUFIXO_CORTE}"


def _converter_mp3(origem: Path, destino: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise ErroDeJob("FALHA_FERRAMENTA", "ffmpeg não encontrado para gerar MP3")
    proc = _ffmpeg([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(origem), "-codec:a", "libmp3lame",
                    "-q:a", "2", str(destino)], "gerar o MP3")
    if proc.returncode != 0:
        raise ErroDeJob("FALHA_FERRAMENTA", f"ffmpeg falhou: {proc.stderr.strip()[-500:]}")


def _atempo(wav: Path, velocidade: float) -> None:
    """Acelera ou desacelera a fala sem mudar o tom (atempo aceita 0.5–2.0 num filtro só). Troca o arquivo no lugar."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise ErroDeJob("FALHA_FERRAMENTA", "ffmpeg não encontrado para ajustar a velocidade")
    tmp = wav.with_name(wav.stem + ".vel.wav")
    try:
        proc = _ffmpeg([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(wav), "-filter:a",
                        f"atempo={velocidade:.4f}", "-c:a", "pcm_s16le", str(tmp)], "ajustar a velocidade")
        if proc.returncode != 0:
            raise ErroDeJob("FALHA_FERRAMENTA", f"ffmpeg falhou: {proc.stderr.strip()[-500:]}")
        tmp.replace(wav)
    finally:
        tmp.unlink(missing_ok=True)  # depois do replace o tmp já não existe: não faz nada
