"""Laboratório de vozes (/painel/vozes/lab): do formulário da tela aos jobs do motor-voz, o estado dos jobs para o
JS e a página. Cada ação vira um job com origem "painel" (o motor-voz não sabe que é o laboratório).

Os valores aceitos seguem o motor-voz (src/motor/voz.py da branch versoes-voz); o motor valida de novo.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .base import COMPARTILHADAS, _e, _json
from .estilo import cabecalho

MAX_ROTEIRO = 50_000
CORPO_LAB_MAX = 12 * MAX_ROTEIRO + 16 * 1024  # 50.000 caracteres de 4 bytes, cada byte como %XX, e os outros campos
MAX_TEXTO_EXEMPLO = 300          # teto do texto_referencia do desenhar-voz
MAX_VARIACOES = 4
MAX_SEMENTE = 2**31 - 1 - MAX_VARIACOES  # a última variação ainda cabe no inteiro do motor
MAX_NOTA = 300
CLIENTE = re.compile(r"[a-z0-9][a-z0-9_-]{0,49}")
VERSAO = re.compile(r"v[1-9][0-9]{0,5}")
GENEROS = ("feminina", "masculino")
IDADES = ("criança", "adolescente", "jovem", "adulto", "idoso")
TONS = ("muito grave", "grave", "médio", "agudo", "muito agudo")
IDIOMAS = ("pt", "en", "es", "fr", "de", "it")  # estão nas duas listas do motor (falar e desenhar)
MODELOS_VOICEBOX = ("qwen", "chatterbox", "qwen_custom_voice", "chatterbox_turbo", "luxtts", "tada", "kokoro")
TAMANHOS = ("1.7B", "0.6B", "1B", "3B")
PASTA_AMOSTRAS = "painel-lab"   # trabalho/painel-lab/: áudios enviados para clonar (apagados depois de 24 h)
EXTENSOES_AMOSTRA = ("wav", "mp3", "m4a", "ogg", "flac", "aac", "webm", "opus")
AMOSTRA = re.compile(rf"trabalho/{PASTA_AMOSTRAS}/[0-9]{{8}}_[0-9]{{6}}_[0-9a-f]{{8}}\.(?:{'|'.join(EXTENSOES_AMOSTRA)})")
PREVIA = re.compile(r"trabalho/(j_[0-9]{8}_[0-9]{6}_[0-9a-f]{4})/saida/fala\.(?:wav|mp3)")
ACOES_GERENCIAR = ("listar_versoes", "ativar", "renomear", "apagar_versao")


class PedidoInvalido(ValueError):
    """Campo do formulário fora do esperado; a rota devolve 400 com esta mensagem."""


@dataclass(frozen=True)
class Pedido:
    capacidade: str
    parametros: dict[str, Any]
    entradas: tuple[str, ...] = ()


def _com(parametros: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """Junta só os valores presentes (None fica de fora: o motor usa o padrão dele)."""
    return {**parametros, **{k: v for k, v in extra.items() if v is not None}}


def _texto(campos: dict[str, str], nome: str, maximo: int, obrigatorio: bool = False) -> str | None:
    valor = (campos.get(nome) or "").strip()
    if not valor:
        if obrigatorio:
            raise PedidoInvalido(f"preencha: {nome}")
        return None
    if len(valor) > maximo:
        raise PedidoInvalido(f"{nome} passa de {maximo:,} caracteres".replace(",", "."))
    return valor


def _inteiro(campos: dict[str, str], nome: str, minimo: int, maximo: int, padrao: int | None = None) -> int | None:
    bruto = (campos.get(nome) or "").strip()
    if not bruto:
        return padrao
    if not bruto.isdigit():
        raise PedidoInvalido(f"{nome} precisa ser um número inteiro")
    numero = int(bruto)
    if not minimo <= numero <= maximo:
        raise PedidoInvalido(f"{nome} fora de {minimo}–{maximo}")
    return numero


def _escolha(campos: dict[str, str], nome: str, opcoes: tuple[str, ...], padrao: str | None = None) -> str | None:
    valor = (campos.get(nome) or "").strip()
    if not valor:
        return padrao
    if valor not in opcoes:
        raise PedidoInvalido(f"{nome} inválido: {valor}")
    return valor


def _velocidade(campos: dict[str, str]) -> float | None:
    bruto = (campos.get("velocidade") or "").strip().replace(",", ".")
    if not bruto:
        return None
    try:
        valor = float(bruto)
    except ValueError:
        raise PedidoInvalido("velocidade precisa ser um número (ex.: 1,1)") from None
    if not (math.isfinite(valor) and 0.5 <= valor <= 2.0):
        raise PedidoInvalido("velocidade fora de 0,5–2,0")
    return valor


def _versao(campos: dict[str, str], nome: str = "versao") -> str | None:
    valor = (campos.get(nome) or "").strip()
    if not valor:
        return None
    if not VERSAO.fullmatch(valor):
        raise PedidoInvalido("versão no formato v1, v2…")
    return valor


def _cliente(campos: dict[str, str], nome: str = "cliente") -> str | None:
    """'' ou 'compartilhadas' = sem dono (vozes compartilhadas); senão a pasta do cliente."""
    valor = (campos.get(nome) or "").strip()
    if valor in ("", COMPARTILHADAS):
        return None
    if not CLIENTE.fullmatch(valor):
        raise PedidoInvalido("cliente inválido")
    return valor


def descricao_do_desenho(campos: dict[str, str]) -> str:
    """Atributos do OmniVoice na ordem que o motor espera: gênero, idade, tom, [sussurro], [sotaque brasileiro]."""
    genero, idade, tom = (_escolha(campos, "genero", GENEROS), _escolha(campos, "idade", IDADES),
                          _escolha(campos, "tom", TONS))
    if not (genero and idade and tom):
        raise PedidoInvalido("escolha gênero, idade e tom")
    partes = [genero, idade, tom]
    if campos.get("sussurro") == "1":
        partes.append("sussurro")
    if campos.get("sotaque", "1") == "1":
        partes.append("sotaque brasileiro")
    return ", ".join(partes)


# [ \t] e não \s no começo da linha: \s casaria a quebra de linha e juntaria parágrafos
_MD = [(re.compile(r"^[ \t]{0,3}#{1,6}[ \t]*", re.MULTILINE), ""),         # títulos
       (re.compile(r"^[ \t]*(?:-{3,}|\*{3,})[ \t]*$", re.MULTILINE), ""),  # linha horizontal (antes das listas)
       (re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+", re.MULTILINE), ""),  # itens de lista
       (re.compile(r"^[ \t]*>[ \t]?", re.MULTILINE), ""),                  # citação
       (re.compile(r"!\[([^\]]*)\]\([^)]*\)"), r"\1"),             # imagem -> texto alternativo
       (re.compile(r"\[([^\]]+)\]\([^)]*\)"), r"\1"),              # link -> texto
       (re.compile(r"(\*\*|__|\*|_|`)(.+?)\1"), r"\2")]            # ênfase e código


def texto_do_roteiro(texto: str, markdown: bool = False) -> str:
    """O roteiro como vai para o falar: sem \\r, sem as marcas do Markdown (se for .md), até 50.000 caracteres."""
    texto = texto.replace("\r\n", "\n").replace("\r", "\n").strip()
    if markdown:
        for padrao, troca in _MD:
            texto = padrao.sub(troca, texto)
        texto = re.sub(r"\n{3,}", "\n\n", texto).strip()
    if not texto:
        raise PedidoInvalido("o roteiro está vazio")
    if len(texto) > MAX_ROTEIRO:
        raise PedidoInvalido(f"o roteiro tem {len(texto):,} caracteres; o limite é 50.000".replace(",", "."))
    return texto


def _fala(campos: dict[str, str], texto: str) -> dict[str, Any]:
    """Parâmetros comuns do falar (exemplo e roteiro). Modelo, tamanho e instrução só valem nas vozes do Voicebox:
    a tela só os manda para elas, e o motor ignora o modelo nas OmniVoice. Dono cliente: a fala usa o dicionário
    de pronúncia dele (pronuncia_cliente, como o falar do MCP); compartilhadas, nenhum."""
    dono = _cliente(campos)
    return _com({"voz": _texto(campos, "voz", 100, obrigatorio=True), "texto": texto,
                 "formato": _escolha(campos, "formato", ("mp3", "wav"), "mp3"),
                 "idioma": _escolha(campos, "idioma", IDIOMAS, "pt"),
                 "normalizar": campos.get("normalizar", "1") == "1"},
                versao=_versao(campos), velocidade=_velocidade(campos), cliente=dono, pronuncia_cliente=dono,
                modelo=_escolha(campos, "modelo", MODELOS_VOICEBOX),
                tamanho_modelo=_escolha(campos, "tamanho_modelo", TAMANHOS),
                instrucao=_texto(campos, "instrucao", 500))


def montar_pedidos(campos: dict[str, str]) -> list[Pedido]:
    """Os jobs de uma ação da tela. Erro de preenchimento: PedidoInvalido (nada é criado)."""
    acao = campos.get("acao", "")
    if acao == "listar":
        return [Pedido("listar-vozes", _com({}, cliente=_cliente(campos)))]
    if acao == "desenhar":
        return [Pedido("desenhar-voz", _com(
            {"descricao": descricao_do_desenho(campos),
             "semente": _inteiro(campos, "semente", 0, MAX_SEMENTE, 0),
             "variacoes": _inteiro(campos, "variacoes", 1, MAX_VARIACOES, 1),
             "idioma": _escolha(campos, "idioma", IDIOMAS, "pt"), "formato": "mp3"},
            texto_referencia=_texto(campos, "texto", MAX_TEXTO_EXEMPLO)))]
    if acao == "falar":
        base = _fala(campos, _texto(campos, "texto", MAX_TEXTO_EXEMPLO, obrigatorio=True) or "")
        semente = _inteiro(campos, "semente", 0, MAX_SEMENTE, 0) or 0
        n = _inteiro(campos, "variacoes", 1, MAX_VARIACOES, 1) or 1
        return [Pedido("falar", {**base, "semente": semente + i}) for i in range(n)]
    if acao == "roteiro":
        texto = texto_do_roteiro(campos.get("texto") or "", markdown=campos.get("md") == "1")
        return [Pedido("falar", _com(_fala(campos, texto), semente=_inteiro(campos, "semente", 0, MAX_SEMENTE)))]
    if acao == "salvar":
        return [_salvar(campos)]
    if acao == "gerenciar":
        return [_gerenciar(campos)]
    raise PedidoInvalido("ação desconhecida")


def _salvar(campos: dict[str, str]) -> Pedido:
    """A favorita vira voz nova (nome + dono) ou nova versão (versao_de, do dono escolhido na tela)."""
    modo = _escolha(campos, "modo", ("versao", "nova"))
    origem = _escolha(campos, "origem", ("desenho", "previa", "amostra"))
    if modo is None or origem is None:
        raise PedidoInvalido("escolha: nova versão ou voz nova")
    if modo == "versao":
        alvo: dict[str, Any] = {"versao_de": _texto(campos, "versao_de", 100, obrigatorio=True),
                                "ativar": campos.get("ativar", "1") == "1"}
        dono = _cliente(campos)
    else:
        alvo = {"nome": _texto(campos, "nome", 100, obrigatorio=True)}
        dono = _cliente(campos, "dono_novo")
    nota = _texto(campos, "nota", MAX_NOTA)
    comum = _com(alvo, nota=nota, velocidade=_velocidade(campos), cliente=dono)
    if origem == "desenho":
        return Pedido("desenhar-voz", _com(
            {**comum, "descricao": descricao_do_desenho(campos),
             "semente": _inteiro(campos, "semente", 0, MAX_SEMENTE, 0),
             "idioma": _escolha(campos, "idioma", IDIOMAS, "pt"), "formato": "mp3"},
            texto_referencia=_texto(campos, "texto", MAX_TEXTO_EXEMPLO)))
    if campos.get("consentimento") != "1":
        raise PedidoInvalido("clonar exige a caixa de consentimento: a voz é sua ou você tem autorização expressa "
                             "do dono")
    if dono is None:
        raise PedidoInvalido("voz clonada precisa de um cliente dono (não pode ficar em compartilhadas)")
    amostra = (campos.get("amostra") or "").strip()
    if not (AMOSTRA if origem == "amostra" else PREVIA).fullmatch(amostra):
        raise PedidoInvalido("áudio de origem inválido; gere ou envie de novo")
    if origem == "previa" and nota is None:
        derivada = _texto(campos, "derivada_de", 100)
        if derivada:
            comum["nota"] = f"derivada de {derivada}"
    return Pedido("clonar-voz", _com({**comum, "consentimento": True, "modelo_padrao": "omnivoice",
                                      "idioma": _escolha(campos, "idioma", IDIOMAS, "pt")},
                                     transcricao=_texto(campos, "transcricao", 1000)), (amostra,))


def _gerenciar(campos: dict[str, str]) -> Pedido:
    """Versões de uma voz OmniVoice. Apagar exige o nome da voz digitado igual (não há lixeira)."""
    operacao = _escolha(campos, "operacao", ACOES_GERENCIAR)
    if operacao is None:
        raise PedidoInvalido("operação desconhecida")
    voz = _texto(campos, "voz", 100, obrigatorio=True) or ""
    parametros = _com({"acao": operacao, "voz": voz}, cliente=_cliente(campos))
    if operacao in ("ativar", "apagar_versao"):
        versao = _versao(campos)
        if versao is None:
            raise PedidoInvalido("escolha a versão")
        parametros["versao"] = versao
    if operacao == "renomear":
        parametros["novo_nome"] = _texto(campos, "novo_nome", 100, obrigatorio=True)
    if operacao == "apagar_versao" and (campos.get("confirmacao") or "") != voz:
        raise PedidoInvalido(f"para apagar, digite o nome da voz exatamente: {voz}")
    return Pedido("gerenciar-voz", parametros)


# --- estado dos jobs, entradas e amostras ---

CAPACIDADES_LAB = frozenset({"listar-vozes", "desenhar-voz", "clonar-voz", "falar", "gerenciar-voz"})
SAIDAS_JSON = ("vozes.json", "desenho.json", "fala.json", "voz.json", "gerenciar.json")
AUDIO_SAIDA = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.(?:mp3|wav)")
MAX_AMOSTRA_BYTES = 15 * 1024 * 1024
VIDA_AMOSTRA_S = 24 * 3600


def job_do_lab(pasta_job: Path) -> dict[str, Any] | None:
    """O job.json, se o job for do laboratório (origem painel, capacidade de voz); senão None."""
    dados = _json(pasta_job / "job.json")
    if dados.get("origem") != "painel" or dados.get("capacidade") not in CAPACIDADES_LAB:
        return None
    return dados


def estado_lab(job_id: str, status: dict[str, Any], pasta_job: Path) -> dict[str, Any]:
    """O que a tela precisa: estado, etapa, progresso, previsão; no fim, o JSON de resultado e os áudios."""
    estado = status.get("status")
    saida: dict[str, Any] = {"id": job_id, "estado": estado, "etapa": status.get("etapa") or "",
                             "progresso": status.get("progresso"), "previsao_inicio": status.get("previsao_inicio")}
    if estado == "erro":
        erro = status.get("erro") if isinstance(status.get("erro"), dict) else {}
        saida["codigo"] = erro.get("codigo")
        saida["mensagem"] = str(erro.get("mensagem") or erro.get("codigo") or "erro desconhecido")[-600:]
    if estado == "concluido":
        pasta = pasta_job / "saida"
        saida["resultado"] = next((_json(pasta / n) for n in SAIDAS_JSON if (pasta / n).is_file()), None)
        saida["audios"] = [{"arquivo": a.name, "url": f"/painel/vozes/lab/saida/{job_id}/{a.name}"}
                           for a in sorted(pasta.iterdir()) if a.is_file() and AUDIO_SAIDA.fullmatch(a.name)
                           ] if pasta.is_dir() else []
    return saida


def entrada_do_lab(raiz: Path, entrada: str) -> bool:
    """A entrada do clonar-voz do laboratório: uma amostra enviada pela tela ou a fala de um job do painel."""
    if AMOSTRA.fullmatch(entrada):
        return (raiz / entrada).is_file()
    achado = PREVIA.fullmatch(entrada)
    if achado:
        dados = job_do_lab(raiz / "trabalho" / achado.group(1))
        return dados is not None and dados.get("capacidade") == "falar" and (raiz / entrada).is_file()
    return False


def extensao_da_amostra(nome: str) -> str | None:
    ext = nome.rsplit(".", 1)[-1].lower() if "." in nome else ""
    return ext if ext in EXTENSOES_AMOSTRA else None


def limpar_amostras(pasta: Path, agora: float) -> None:
    """Apaga as amostras com mais de 24 h (o clonar-voz já usou ou foi abandonado)."""
    for arquivo in pasta.iterdir() if pasta.is_dir() else []:
        try:
            if arquivo.is_file() and agora - arquivo.stat().st_mtime > VIDA_AMOSTRA_S:
                arquivo.unlink(missing_ok=True)
        except OSError:
            continue


# --- página ---

IDIOMAS_ROTULO = (("pt", "português"), ("en", "inglês"), ("es", "espanhol"), ("fr", "francês"),
                  ("de", "alemão"), ("it", "italiano"))
TEXTO_PADRAO = "Oi! Esta é a minha voz. Ela foi feita no laboratório do estúdio."


def _opcoes(pares: list[tuple[str, str]] | tuple[tuple[str, str], ...], escolhido: str | None = None) -> str:
    return "".join(f'<option value="{_e(v)}"{" selected" if v == escolhido else ""}>{_e(r)}</option>'
                   for v, r in pares)


def _campo(id_: str, rotulo: str, controle: str) -> str:
    return f'<div class="lab-campo"><label for="{id_}">{rotulo}</label>{controle}</div>'


def corpo_lab(clientes: list[tuple[str, str]], token: str) -> str:
    """A página do laboratório. clientes: [(pasta, nome)] em ordem de nome; token: CSRF do painel.
    Os rótulos e os ids casam (for=id) para leitor de tela; o JS (JS_LAB) faz o resto."""
    donos = [(COMPARTILHADAS, "compartilhadas"), *clientes]
    sel = lambda id_, pares, escolhido=None: f'<select id="{id_}">{_opcoes(pares, escolhido)}</select>'
    pares = lambda xs: [(x, x) for x in xs]
    topo = cabecalho("Laboratório de vozes", "Monte, ouça, salve e teste vozes. Pesos OmniVoice: uso interno do time.",
                     migalhas=(("Vozes", "/painel/vozes"),))
    return f"""{topo}
<noscript><p>O laboratório precisa de JavaScript ligado.</p></noscript>
<div id="lab" data-csrf="{_e(token)}">
<p id="lab-status" class="lab-status" role="status" aria-live="polite"></p>

<section aria-labelledby="t-partida"><h2 id="t-partida">1. Ponto de partida</h2>
{_campo("lab-dono", "Dono das vozes", sel("lab-dono", donos))}
<div role="tablist" aria-label="Ponto de partida" class="lab-abas">
<button type="button" role="tab" id="aba-desenhar" aria-controls="painel-desenhar" aria-selected="true">Desenhar do zero</button>
<button type="button" role="tab" id="aba-existente" aria-controls="painel-existente" aria-selected="false" tabindex="-1">Partir de uma voz</button>
<button type="button" role="tab" id="aba-clonar" aria-controls="painel-clonar" aria-selected="false" tabindex="-1">Clonar de um áudio</button>
</div>
<div role="tabpanel" id="painel-desenhar" aria-labelledby="aba-desenhar"><div class="lab-grade">
{_campo("lab-genero", "Gênero", sel("lab-genero", pares(GENEROS)))}
{_campo("lab-idade", "Idade", sel("lab-idade", pares(IDADES), "adulto"))}
{_campo("lab-tom", "Tom", sel("lab-tom", pares(TONS), "médio"))}
</div>
<label class="lab-check" for="lab-sussurro"><input type="checkbox" id="lab-sussurro"> sussurro</label>
<label class="lab-check" for="lab-sotaque"><input type="checkbox" id="lab-sotaque" checked> sotaque brasileiro</label>
</div>
<div role="tabpanel" id="painel-existente" aria-labelledby="aba-existente" hidden><div class="lab-grade">
{_campo("lab-voz", "Voz (desenhada, clone ou Voicebox)", '<select id="lab-voz"><option value="">carregando…</option></select>')}
{_campo("lab-versao", "Versão", '<select id="lab-versao"><option value="">a ativa</option></select>')}
</div></div>
<div role="tabpanel" id="painel-clonar" aria-labelledby="aba-clonar" hidden>
{_campo("lab-amostra", "Áudio de 3 a 15 s, fala limpa (até 15 MB)", '<input type="file" id="lab-amostra" accept="audio/*,.wav,.mp3,.m4a,.ogg,.flac,.aac,.webm,.opus">')}
{_campo("lab-transcricao", "Transcrição do áudio (opcional)", '<textarea id="lab-transcricao" maxlength="1000" rows="2"></textarea>')}
<p class="sub">O botão "Salvar" (seção 4) cria a voz ou a versão a partir deste áudio. Voz clonada precisa de um cliente dono.</p>
</div>
</section>

<section aria-labelledby="t-controles"><h2 id="t-controles">2. Controles de fala</h2>
{_campo("lab-texto", "Texto de exemplo (fica salvo neste navegador)", f'<textarea id="lab-texto" maxlength="{MAX_TEXTO_EXEMPLO}" rows="3" aria-describedby="lab-texto-aviso">{_e(TEXTO_PADRAO)}</textarea>')}
<p id="lab-texto-aviso" class="sub" hidden>Texto com mais de ~200 caracteres costuma passar de 15 s. Para salvar uma fala como voz, o motor usa só os primeiros 15 s e refaz a transcrição.</p>
<div class="lab-grade">
{_campo("lab-velocidade", 'Velocidade <output id="lab-velocidade-valor" for="lab-velocidade">1,00</output>', '<input type="range" id="lab-velocidade" min="0.5" max="2" step="0.05" value="1">')}
{_campo("lab-semente", "Semente", f'<div class="lab-linha"><input type="number" id="lab-semente" min="0" max="{MAX_SEMENTE}" value="0" inputmode="numeric"><button type="button" id="lab-sortear" class="lab-botao-sec">sortear</button></div>')}
{_campo("lab-idioma", "Idioma", sel("lab-idioma", IDIOMAS_ROTULO, "pt"))}
</div>
<fieldset id="lab-voicebox" hidden><legend>Vozes Voicebox/Qwen</legend><div class="lab-grade">
{_campo("lab-modelo", "Modelo", f'<select id="lab-modelo"><option value="">o da voz</option>{_opcoes(pares(MODELOS_VOICEBOX))}</select>')}
{_campo("lab-tamanho", "Tamanho", f'<select id="lab-tamanho"><option value="">padrão</option>{_opcoes(pares(TAMANHOS))}</select>')}
{_campo("lab-instrucao", "Instrução de estilo", '<input id="lab-instrucao" maxlength="500">')}
</div></fieldset>
<label class="lab-check" for="lab-normalizar"><input type="checkbox" id="lab-normalizar" checked> Pronúncia pt-BR (mostra o texto falado e as trocas)</label>
</section>

<section aria-labelledby="t-gerar"><h2 id="t-gerar">3. Gerar</h2>
<div class="lab-linha"><label for="lab-variacoes">Variações</label><select id="lab-variacoes">{"".join(f'<option{" selected" if n == 2 else ""}>{n}</option>' for n in range(1, MAX_VARIACOES + 1))}</select>
<button type="button" id="lab-gerar" class="lab-botao">Gerar</button></div>
<p id="lab-gerar-dica" class="sub" hidden>Na aba "Clonar de um áudio", use o botão "Salvar" da seção 4.</p>
<div id="lab-variacoes-grade" class="lab-variacoes" aria-live="polite"></div>
</section>

<section aria-labelledby="t-salvar"><h2 id="t-salvar">4. Salvar a favorita</h2>
<p id="lab-favorita" class="sub">Nenhuma favorita escolhida.</p>
<fieldset><legend>Salvar como</legend>
<label class="lab-check" for="lab-modo-v"><input type="radio" name="lab-modo" id="lab-modo-v" value="versao" checked> nova versão de uma voz</label>
<label class="lab-check" for="lab-modo-n"><input type="radio" name="lab-modo" id="lab-modo-n" value="nova"> voz nova</label>
</fieldset>
<div id="lab-modo-versao" class="lab-grade">
{_campo("lab-alvo", "Voz que ganha a versão", '<select id="lab-alvo"></select>')}
<label class="lab-check" for="lab-ativar"><input type="checkbox" id="lab-ativar" checked> tornar ativa</label>
</div>
<div id="lab-modo-nova" class="lab-grade" hidden>
{_campo("lab-nome", "Nome da voz nova", '<input id="lab-nome" maxlength="100">')}
{_campo("lab-dono-novo", "Dono", sel("lab-dono-novo", donos))}
</div>
{_campo("lab-nota", "Nota (opcional)", f'<input id="lab-nota" maxlength="{MAX_NOTA}">')}
<label class="lab-check" for="lab-consentimento"><input type="checkbox" id="lab-consentimento"> A voz é minha ou tenho autorização expressa do dono (obrigatório para clonar, inclusive a partir de uma fala gerada)</label>
<button type="button" id="lab-salvar" class="lab-botao">Salvar</button>
</section>

<section aria-labelledby="t-historico"><h2 id="t-historico">5. Histórico da voz</h2>
<p id="lab-historico-vazio" class="sub">Escolha uma voz OmniVoice em "Partir de uma voz" para ver as versões. Vozes do Voicebox não têm versões.</p>
<div id="lab-historico" hidden><h3 id="lab-historico-nome"></h3><ol id="lab-historico-lista" class="lab-historico"></ol>
<form id="lab-renomear" class="lab-linha"><label for="lab-novo-nome">Renomear a voz</label><input id="lab-novo-nome" maxlength="100" required><button class="lab-botao-sec">renomear</button></form>
</div>
<dialog id="lab-apagar" aria-labelledby="lab-apagar-titulo"><form method="dialog">
<h3 id="lab-apagar-titulo">Apagar versão</h3>
<p>Não há lixeira: a versão <b id="lab-apagar-versao"></b> some para sempre.</p>
<label for="lab-apagar-nome">Digite o nome da voz para confirmar: <b id="lab-apagar-voz"></b></label>
<input id="lab-apagar-nome" autocomplete="off">
<div class="lab-linha"><button value="cancelar" class="lab-botao-sec">cancelar</button><button value="apagar" class="lab-perigo">apagar versão</button></div>
</form></dialog>
</section>

<section aria-labelledby="t-roteiro"><h2 id="t-roteiro">6. Testar roteiro</h2>
{_campo("lab-roteiro", "Roteiro (até 50.000 caracteres)", f'<textarea id="lab-roteiro" maxlength="{MAX_ROTEIRO}" rows="8"></textarea>')}
<p class="sub"><span id="lab-roteiro-conta">0</span> / 50.000 caracteres</p>
{_campo("lab-roteiro-arquivo", "Ou suba um .txt ou .md", '<input type="file" id="lab-roteiro-arquivo" accept=".txt,.md,text/plain,text/markdown">')}
<label class="lab-check" for="lab-roteiro-md"><input type="checkbox" id="lab-roteiro-md"> o texto é Markdown (tira títulos, listas e ênfases antes de narrar)</label>
<div class="lab-grade">
{_campo("lab-roteiro-voz", "Voz", '<select id="lab-roteiro-voz"></select>')}
{_campo("lab-roteiro-versao", "Versão (opcional, ex.: v2)", '<input id="lab-roteiro-versao" pattern="v[1-9][0-9]{0,5}">')}
{_campo("lab-roteiro-formato", "Formato", sel("lab-roteiro-formato", pares(("mp3", "wav"))))}
</div>
<button type="button" id="lab-narrar" class="lab-botao">Narrar o roteiro</button>
<div id="lab-roteiro-resultado" aria-live="polite"></div>
</section>
</div>"""
