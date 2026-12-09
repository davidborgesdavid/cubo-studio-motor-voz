"""Texto escrito -> texto falado em pt-BR, antes de ir para a voz (OmniVoice ou Voicebox).

Puro e determinístico: a mesma entrada (texto + dicionário) dá sempre a mesma saída, sem rede nem disco. O texto
original fica intacto para a legenda; só o falado vai para o modelo.

Ordem (cada etapa protege o que já resolveu, e a de cima vence a de baixo):
  1. limpeza: emojis, markdown, marcadores de lista;
  2. e-mails e URLs (lidos como um todo: "prospecta ponto digital");
  3. @perfil e #hashtag viram palavras ("arroba cubo suite", "réxitégui rius");
  4. dicionário (cliente > global): siglas, anglicismos, abreviações;
  5. números: telefone/documento, data, hora, moeda, intervalo, porcentagem, ordinal, unidade, "3x", cardinal;
  6. UFs (em contexto de lugar), siglas desconhecidas (soletra ou lê como palavra), algarismos romanos;
  7. símbolos, travessões e pontuação final de cada linha (pausa).
"""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from .pronuncia import Dicionario

# ---- números por extenso --------------------------------------------------------------------------------------

_UNIDADES = ["zero", "um", "dois", "três", "quatro", "cinco", "seis", "sete", "oito", "nove", "dez", "onze", "doze",
             "treze", "catorze", "quinze", "dezesseis", "dezessete", "dezoito", "dezenove"]
_DEZENAS = ["", "", "vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa"]
_CENTENAS = ["", "cento", "duzentos", "trezentos", "quatrocentos", "quinhentos", "seiscentos", "setecentos",
             "oitocentos", "novecentos"]
_ESCALAS = [(10 ** 12, "trilhão", "trilhões"), (10 ** 9, "bilhão", "bilhões"), (10 ** 6, "milhão", "milhões")]
_DIGITOS = ["zero", "um", "dois", "três", "quatro", "cinco", "seis", "sete", "oito", "nove"]
_MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro"]

_ORD_U = ["", "primeiro", "segundo", "terceiro", "quarto", "quinto", "sexto", "sétimo", "oitavo", "nono"]
_ORD_D = ["", "décimo", "vigésimo", "trigésimo", "quadragésimo", "quinquagésimo", "sexagésimo", "septuagésimo",
          "octogésimo", "nonagésimo"]
_ORD_C = ["", "centésimo", "ducentésimo", "trecentésimo", "quadringentésimo", "quingentésimo", "sexcentésimo",
          "septingentésimo", "octingentésimo", "nongentésimo"]


def _feminino(texto: str) -> str:
    """um -> uma, dois -> duas, duzentos -> duzentas (cento e as escalas não mudam)."""
    palavras = []
    for p in texto.split(" "):
        if p == "um":
            p = "uma"
        elif p == "dois":
            p = "duas"
        elif p.endswith("entos") and p != "cento":
            p = p[:-5] + "entas"
        palavras.append(p)
    return " ".join(palavras)


def _ate_mil(n: int) -> str:
    """1..999 por extenso."""
    if n == 100:
        return "cem"
    c, r = divmod(n, 100)
    partes = []
    if c:
        partes.append(_CENTENAS[c])
    if r:
        if r < 20:
            partes.append(_UNIDADES[r])
        else:
            d, u = divmod(r, 10)
            partes.append(_DEZENAS[d] + (f" e {_UNIDADES[u]}" if u else ""))
    return " e ".join(partes)


def digitos(texto: str, meia: bool = False) -> str:
    """Algarismo por algarismo ("007" -> "zero zero sete"); meia=True lê o 6 como "meia" (telefone)."""
    nomes = ["meia" if (meia and d == "6") else _DIGITOS[int(d)] for d in texto if d.isdigit()]
    return " ".join(nomes)


def cardinal(n: int, feminino: bool = False) -> str:
    """Número inteiro por extenso, no uso brasileiro ("mil e quinhentos", "um milhão e duzentos mil")."""
    if n < 0:
        return "menos " + cardinal(-n, feminino)
    if n == 0:
        return "zero"
    if n >= 10 ** 15:
        return digitos(str(n))
    grupos: list[tuple[int, str]] = []
    resto = n
    for escala, singular, plural in _ESCALAS:
        g, resto = divmod(resto, escala)
        if g:
            grupos.append((g, f"{_ate_mil(g)} {singular if g == 1 else plural}"))
    milhar, unidade = divmod(resto, 1000)
    if milhar:
        texto = "mil" if milhar == 1 else f"{_ate_mil(milhar)} mil"
        grupos.append((milhar * 1000, _feminino(texto) if feminino else texto))
    if unidade:
        texto = _ate_mil(unidade)
        grupos.append((unidade, _feminino(texto) if feminino else texto))
    if len(grupos) == 1:
        return grupos[0][1]
    ultimo = grupos[-1][0]
    while ultimo >= 1000 and ultimo % 1000 == 0:
        ultimo //= 1000
    ligacao = " e " if (ultimo < 100 or ultimo % 100 == 0) else " "
    return " ".join(t for _, t in grupos[:-1]) + ligacao + grupos[-1][1]


def ordinal(n: int, feminino: bool = False) -> str:
    """1..1000 por extenso ordinal ("vigésimo primeiro"); acima disso, o cardinal."""
    if n <= 0 or n > 1000:
        return cardinal(n, feminino)
    if n == 1000:
        palavras = ["milésimo"]
    else:
        c, r = divmod(n, 100)
        d, u = divmod(r, 10)
        palavras = [p for p in (_ORD_C[c], _ORD_D[d], _ORD_U[u]) if p]
    if feminino:
        palavras = [p[:-1] + "a" for p in palavras]
    return " ".join(palavras)


def _valor(inteiro: str) -> int:
    return int(inteiro.replace(".", ""))


def _decimal(inteiro: str, fracao: str | None, feminino: bool = False, separador: str = "vírgula") -> str:
    """'2', '5' -> 'dois vírgula cinco'; casas com zero à esquerda são lidas ('1,05' -> 'um vírgula zero cinco')."""
    base = _numero(inteiro, feminino and not fracao)
    if not fracao:
        return base
    if len(fracao) > 3:
        resto = digitos(fracao)
    else:
        zeros = len(fracao) - len(fracao.lstrip("0"))
        partes = ["zero"] * zeros
        if fracao.lstrip("0"):
            partes.append(cardinal(int(fracao)))
        resto = " ".join(partes)
    return f"{base} {separador} {resto}"


def _numero(inteiro: str, feminino: bool = False) -> str:
    """Inteiro escrito ('1.500', '007', '2026') por extenso; zero à esquerda é lido algarismo por algarismo."""
    limpo = inteiro.replace(".", "")
    if len(limpo) > 1 and limpo.startswith("0"):
        return digitos(limpo)
    return cardinal(int(limpo), feminino)


# ---- gênero da palavra seguinte (para "uma", "duas", "duzentas") ------------------------------------------------

_MASCULINOS_EM_A = {
    "dia", "dias", "mapa", "mapas", "problema", "problemas", "sistema", "sistemas", "programa", "programas", "tema",
    "temas", "clima", "planeta", "planetas", "idioma", "idiomas", "cinema", "cinemas", "esquema", "esquemas",
    "telefonema", "poema", "poemas", "drama", "dramas", "diploma", "diplomas", "pijama", "sofá", "sofás", "cometa",
    "fantasma", "dilema", "dilemas", "lema", "trauma", "carisma", "enigma", "paradigma", "prisma", "aroma", "aromas",
    "teorema", "emblema", "sintoma", "sintomas", "cronograma", "organograma", "fluxograma", "diagrama", "diagramas",
    "telegrama", "grama", "gramas", "quilograma", "quilogramas", "miligrama", "miligramas", "guarda", "guia", "guias",
    "atleta", "atletas", "colega", "colegas", "pirata", "piratas", "papa", "profeta", "estratagema", "panorama",
}
_FEMININOS = {
    "vez", "vezes", "mulher", "mulheres", "cor", "cores", "flor", "flores", "dor", "dores", "mão", "mãos", "lei", "leis",
    "noite", "noites", "tarde", "tardes", "parte", "partes", "fase", "fases", "base", "bases", "frase", "frases",
    "rede", "redes", "sede", "sedes", "classe", "classes", "chave", "chaves", "gente", "ordem", "ordens", "hora",
    "horas", "nuvem", "árvore", "árvores", "fonte", "fontes", "onda", "ondas", "edição", "edições",
}
_FEMININOS_SUFIXOS = ("ção", "ções", "são", "sões", "dade", "dades", "gem", "gens", "tude", "tudes", "agem")


def _eh_feminina(palavra: str | None) -> bool:
    if not palavra:
        return False
    p = palavra.casefold()
    if p in _FEMININOS:
        return True
    if p in _MASCULINOS_EM_A:
        return False
    if p.endswith(_FEMININOS_SUFIXOS):
        return True
    return p.endswith(("a", "as")) and len(p) > 2


_PALAVRAS_DE_LIGACAO = {"de", "do", "da", "dos", "das", "e", "em", "no", "na", "nos", "nas", "a", "o", "os", "as", "ao",
                        "à", "para", "pra", "por", "com", "sem", "que", "ou", "já", "foi", "é", "são", "só", "até"}

_DETERMINANTES_MASCULINOS = {"o", "os", "um", "uns", "do", "dos", "no", "nos", "ao", "aos", "pelo", "pelos", "num",
                             "seu", "seus", "meu", "meus", "nosso", "nossos", "esse", "esses", "este", "estes",
                             "aquele", "desse", "deste", "nesse", "neste", "cada", "outro", "novo", "melhor", "grande",
                             "primeiro", "último", "próximo", "mesmo", "todo", "qualquer", "nenhum", "algum", "bom"}
_DETERMINANTES = _DETERMINANTES_MASCULINOS | {
    "a", "as", "uma", "umas", "da", "das", "na", "nas", "à", "às", "pela", "pelas", "numa", "sua", "suas", "minha",
    "minhas", "nossa", "nossas", "essa", "essas", "esta", "estas", "aquela", "dessa", "desta", "nessa", "nesta", "outra",
    "nova", "toda", "alguma", "nenhuma", "boa"}
# siglas do dicionário que, em maiúsculas num texto gritado, também são palavras ("VAMOS IR", "VOCÊ IA", "PARA TI")
_SIGLAS_QUE_SAO_PALAVRAS = {"ia", "ir", "ti", "ai", "roi", "ui", "eu", "oi", "ou", "em", "se", "te", "me", "ao", "os",
                            "as", "um", "uma", "era", "ser", "vai", "via", "ali", "boa", "bom", "rir", "ler", "ver",
                            "ter", "dar", "uso", "usa", "amo", "ama"}

# ---- tabelas fixas ---------------------------------------------------------------------------------------------

UFS = {
    "AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas", "BA": "Bahia", "CE": "Ceará",
    "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão", "MT": "Mato Grosso",
    "MS": "Mato Grosso do Sul", "MG": "Minas Gerais", "PA": "Pará", "PB": "Paraíba", "PR": "Paraná",
    "PE": "Pernambuco", "PI": "Piauí", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte",
    "RS": "Rio Grande do Sul", "RO": "Rondônia", "RR": "Roraima", "SC": "Santa Catarina", "SP": "São Paulo",
    "SE": "Sergipe", "TO": "Tocantins",
}
# UFs que também são palavras ("se", "to", "pa", "ma", "es", "am", "pi", "al"): só com contexto de lugar
_UFS_AMBIGUAS = {"SE", "TO", "PA", "MA", "ES", "AM", "PI", "AL"}
# sem contexto de lugar só estas viram estado; as outras também são sigla comum (GO, PR, AC, AP, PE, CE...)
_UFS_SEM_CONTEXTO = {"SP", "RJ", "MG", "RS", "SC", "DF", "BA"}
# "AP 32", "SP-330": antes de número não é estado
_UF_ANTES_DE_NUMERO = re.compile(rf"(?<![\w])({'|'.join(UFS)})\s*-?\s*(?=\d)")
# continuação de lista de UFs: "SP, RJ e PR"
_LISTA_DE_UFS = re.compile(rf"(?<![\w])(?:{'|'.join(UFS)})\s*(?:,|\se)\s*$")

LETRAS = {
    "a": "á", "b": "bê", "c": "cê", "d": "dê", "e": "é", "f": "éfe", "g": "gê", "h": "agá", "i": "í", "j": "jota",
    "k": "cá", "l": "éle", "m": "ême", "n": "ene", "o": "ó", "p": "pê", "q": "quê", "r": "érre", "s": "ésse",
    "t": "tê", "u": "u", "v": "vê", "w": "dáblio", "x": "xis", "y": "ípsilon", "z": "zê",
}

# unidade -> (singular, plural); sensível a maiúsculas ("g" = grama, "G" fica para "5G")
_UNIDADES_MEDIDA = {
    "km/h": ("quilômetro por hora", "quilômetros por hora"),
    "km²": ("quilômetro quadrado", "quilômetros quadrados"), "km2": ("quilômetro quadrado", "quilômetros quadrados"),
    "m²": ("metro quadrado", "metros quadrados"), "m2": ("metro quadrado", "metros quadrados"),
    "m³": ("metro cúbico", "metros cúbicos"), "m3": ("metro cúbico", "metros cúbicos"),
    "km": ("quilômetro", "quilômetros"), "cm": ("centímetro", "centímetros"), "mm": ("milímetro", "milímetros"),
    "m": ("metro", "metros"), "kg": ("quilo", "quilos"), "mg": ("miligrama", "miligramas"),
    "g": ("grama", "gramas"), "ml": ("mililitro", "mililitros"), "mL": ("mililitro", "mililitros"),
    "L": ("litro", "litros"), "GB": ("giga", "gigas"), "MB": ("mega", "megas"), "TB": ("tera", "teras"),
    "°C": ("grau Celsius", "graus Celsius"), "ºC": ("grau Celsius", "graus Celsius"),
    "°F": ("grau Fahrenheit", "graus Fahrenheit"), "°": ("grau", "graus"),
    "min": ("minuto", "minutos"), "seg": ("segundo", "segundos"), "ha": ("hectare", "hectares"),
}

# escala depois do número: "10 mil", "10k", "14,5 mi", "5M"
_ESCALA_SUFIXO = {
    "mil": ("mil", "mil", 1000), "k": ("mil", "mil", 1000), "K": ("mil", "mil", 1000),
    "mi": ("milhão", "milhões", 10 ** 6), "M": ("milhão", "milhões", 10 ** 6),
    "milhão": ("milhão", "milhões", 10 ** 6), "milhões": ("milhão", "milhões", 10 ** 6),
    "milhao": ("milhão", "milhões", 10 ** 6), "milhoes": ("milhão", "milhões", 10 ** 6),
    "bi": ("bilhão", "bilhões", 10 ** 9), "bilhão": ("bilhão", "bilhões", 10 ** 9),
    "bilhões": ("bilhão", "bilhões", 10 ** 9), "tri": ("trilhão", "trilhões", 10 ** 12),
    "trilhão": ("trilhão", "trilhões", 10 ** 12), "trilhões": ("trilhão", "trilhões", 10 ** 12),
}

# moeda -> (singular, plural, feminino)
_MOEDAS = {"R$": ("real", "reais", False), "US$": ("dólar", "dólares", False), "U$": ("dólar", "dólares", False),
           "€": ("euro", "euros", False), "£": ("libra", "libras", True)}

_TLDS = {"br": "bê érre", "com": "com", "io": "í ó", "ai": "á í", "app": "épi", "dev": "dévi", "net": "néti",
         "org": "órgui", "co": "cô", "me": "mi", "gov": "góvi", "edu": "édu", "tv": "tê vê", "xyz": "xis ípsilon zê"}

_FRACOES = {(1, 2): "meio", (1, 3): "um terço", (2, 3): "dois terços", (1, 4): "um quarto", (3, 4): "três quartos"}

HASHTAG = "réxitégui"
SUBLINHADO = "ânderláine"

# ---- padrões ---------------------------------------------------------------------------------------------------

_NUM = r"\d{1,3}(?:\.\d{3})+|\d+"
_ANTES = r"(?<![\w.,/])"  # o número começa aqui (não é pedaço de outro número ou palavra)
_DEPOIS = r"(?![\w]|[.,]\d)"

_EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U0001F1E6-\U0001F1FF"
                    "︎️‍⃣\U000E0020-\U000E007F⌀-⏿™®©]")
_SETAS = re.compile(r"\s*(?:->|=>|[←-⇿])\s*")
_PROTEGIDO = re.compile("(.)")
_URL = re.compile(
    r"(?<![\w@.])(?:(?:https?://)(?:www\.)?[\w-]+(?:\.[\w-]+)+|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*"
    r"\.(?:com|br|digital|net|org|io|ai|app|dev|co|me|gov|edu|info|site|online|store|shop|tv|xyz|link|bio|blog)"
    r"(?:\.[a-z]{2})?)(?:/[^\s,;!?()\"']*)?(?<![.,:;])(?![\w@])", re.IGNORECASE)
_EMAIL = re.compile(r"(?<![\w.@])[\w.+-]+@[\w-]+(?:\.[\w-]+)+(?<!\.)")
_ARROBA = re.compile(r"(?<![\w@])@([A-Za-z0-9_](?:[A-Za-z0-9_.]*[A-Za-z0-9_])?)")
_HASHTAG = re.compile(r"(?<![\w&#])#([^\W_][\w]*)")
_LINHA_LISTA = re.compile(r"^[ \t]*[-•*▪►‣◦–—][ \t]+", re.MULTILINE)
# "Brasil x Argentina": x minúsculo, com espaço, entre duas palavras de maiúscula inicial e mais de uma letra
_VERSUS = re.compile(r"(?<![\w])([A-ZÀ-Ý][^\W\d_]+) x ([A-ZÀ-Ý][^\W\d_]+)(?![\w])")
_ANTES_DE_X = {"raio", "raios", "geração", "modelo", "plano", "tipo", "fator", "versão", "série", "classe", "projeto",
               "efeito", "linha", "item", "ponto"}
_LINHA_NUMERADA = re.compile(r"^[ \t]*(\d{1,2})[.)][ \t]+", re.MULTILINE)


@dataclass
class Falado:
    texto: str
    substituicoes: list[dict[str, str]] = field(default_factory=list)


MAX_SUBSTITUICOES = 40


class _Normalizador:
    def __init__(self, dicionario: Dicionario | None):
        self.dicionario = dicionario
        self.protegidos: list[str] = []
        self.trocas: list[tuple[str, str]] = []
        self.gritando = False

    # -- utilidades --

    def proteger(self, falado: str) -> str:
        self.protegidos.append(falado)
        return f"{chr(0xE100 + len(self.protegidos) - 1)}"

    def restaurar(self, texto: str) -> str:
        anterior = None
        while anterior != texto:  # protegido dentro de protegido
            anterior = texto
            texto = _PROTEGIDO.sub(lambda m: self.protegidos[ord(m.group(1)) - 0xE100], texto)
        return texto

    def anotar(self, original: str, falado: str) -> None:
        original = self.restaurar(original).strip()
        falado = self.restaurar(falado).strip()
        if original and original.casefold() != falado.casefold():
            self.trocas.append((original, falado))

    def proxima_palavra(self, texto: str, pos: int) -> str | None:
        m = re.match(r"\s*(?:(.)|([^\W\d_]+))", texto[pos:])
        if not m:
            return None
        if m.group(1):
            palavras = self.restaurar(self.protegidos[ord(m.group(1)) - 0xE100]).split()
            return palavras[0] if palavras else None
        return m.group(2)

    @staticmethod
    def palavra_anterior(texto: str, pos: int) -> str | None:
        m = re.search(r"([^\W\d_]+)\s*$", texto[:pos])
        return m.group(1) if m else None

    @staticmethod
    def inicio_de_frase(texto: str, pos: int) -> bool:
        antes = texto[:pos].rstrip(" \t\"'“”‘’(«")
        return not antes or antes[-1] in ".!?\n…"

    def trocar(self, padrao: re.Pattern[str], texto: str, funcao: Callable[[re.Match[str], str], str | None],
               proteger: bool = False) -> str:
        """Aplica `funcao` (match, texto inteiro) -> falado ou None (deixa como está), anotando a troca."""
        def substituir(m: re.Match[str]) -> str:
            falado = funcao(m, texto)
            if falado is None:
                return m.group(0)
            self.anotar(m.group(0), falado)
            if falado[:1].islower() and self.inicio_de_frase(texto, m.start()):
                falado = falado[0].upper() + falado[1:]
            return self.proteger(falado) if proteger else falado
        return padrao.sub(substituir, texto)

    # -- pipeline --

    def normalizar(self, texto: str) -> Falado:
        texto = unicodedata.normalize("NFC", texto)
        texto = re.sub("[-]", "", texto)
        texto = texto.replace("\r\n", "\n").replace("\r", "\n")
        texto = self.limpar(texto)
        self.gritando = _gritando(texto)
        texto = self.trocar(_EMAIL, texto, lambda m, _t: self.email(m.group(0)), proteger=True)
        texto = self.trocar(_URL, texto, lambda m, _t: self.url(m.group(0)), proteger=True)
        texto = self.trocar(_ARROBA, texto, lambda m, _t: "arroba " + _quebrar(m.group(1), SUBLINHADO))
        texto = self.trocar(_HASHTAG, texto, self.hashtag)
        if self.dicionario is not None:
            texto = self.aplicar_dicionario(texto)
        texto = self.trocar(_UF_ANTES_DE_NUMERO, texto, self.sigla_seguida_de_numero, proteger=True)
        texto = self.numeros(texto)
        texto = self.siglas_e_lugares(texto)
        texto = self.simbolos(texto)
        texto = self.restaurar(texto)
        texto = _pontuar(texto)
        vistos: set[tuple[str, str]] = set()
        substituicoes = []
        for termo, falado in self.trocas:
            if (termo, falado) in vistos:
                continue
            vistos.add((termo, falado))
            substituicoes.append({"termo": termo, "falado": falado})
            if len(substituicoes) >= MAX_SUBSTITUICOES:
                break
        return Falado(texto=texto, substituicoes=substituicoes)

    def limpar(self, texto: str) -> str:
        texto = _SETAS.sub(", ", texto)
        texto = _EMOJI.sub(" ", texto)
        texto = re.sub(r"\*\*|__|`+|~~", "", texto)
        texto = re.sub(r"(?<![\w*])[*_]([^*_\n]+)[*_](?![\w*])", r"\1", texto)
        texto = re.sub(r"^[ \t]*#{1,6}[ \t]+", "", texto, flags=re.MULTILINE)
        texto = _LINHA_LISTA.sub("", texto)
        texto = _LINHA_NUMERADA.sub(lambda m: cardinal(int(m.group(1))).capitalize() + ", ", texto)
        return re.sub(r"[ \t]{2,}", " ", texto)

    def email(self, email: str) -> str:
        usuario, dominio = email.split("@", 1)
        return f"{self.pedacos(usuario)} arroba {self.pedacos(dominio, dominio=True)}"

    def url(self, url: str) -> str:
        url = re.sub(r"^https?://", "", url, flags=re.IGNORECASE)
        url = re.sub(r"^www\.", "", url, flags=re.IGNORECASE).rstrip("/")
        dominio, _, caminho = url.partition("/")
        falado = self.pedacos(dominio, dominio=True)
        if caminho:
            falado += " barra " + " barra ".join(self.pedacos(p) for p in caminho.split("/") if p)
        return falado

    def pedacos(self, texto: str, dominio: bool = False) -> str:
        """Pedaço de URL/e-mail: '.' = ponto, '-' = hífen, '_' = sublinhado; letras e números lidos um a um."""
        partes = re.split(r"([._\-?=&#+])", texto.lower())
        separadores = {".": "ponto", "_": SUBLINHADO, "-": "hífen", "?": "", "=": "igual", "&": "e", "#": "",
                       "+": "mais"}
        ultimo_dominio = len(partes) - 1
        saida = []
        for i, p in enumerate(partes):
            if not p:
                continue
            if p in separadores:
                if separadores[p]:
                    saida.append(separadores[p])
            elif p.isdigit():
                saida.append(_numero(p))
            elif dominio and i > 0 and p in _TLDS and (i == ultimo_dominio or i == ultimo_dominio - 2):
                saida.append(_TLDS[p])
            else:
                saida.append(self.palavra_solta(p))
        return " ".join(saida)

    def palavra_solta(self, palavra: str) -> str:
        """Uma palavra sem contexto (pedaço de URL): dicionário, senão como está; sem vogal, soletrada."""
        if self.dicionario is not None:
            achado = self.dicionario.procurar(palavra)
            if achado is not None:
                return achado
        if re.fullmatch(r"[a-z]+", palavra) and not re.search(r"[aeiouy]", palavra):
            return soletrar(palavra)
        partes = re.split(r"(\d+)", palavra)
        return " ".join(_numero(p) if p.isdigit() else p for p in partes if p)

    def hashtag(self, m: re.Match[str], _texto: str) -> str:
        corpo = m.group(1)
        if corpo.isdigit():
            return "número " + _numero(corpo)
        return f"{HASHTAG} {_quebrar(corpo, ' ')}"

    def aplicar_dicionario(self, texto: str) -> str:
        assert self.dicionario is not None
        padrao = self.dicionario.padrao
        if padrao is None:
            return texto

        def funcao(m: re.Match[str], t: str) -> str | None:
            original = m.group(0)
            falado = self.dicionario.procurar(original)  # type: ignore[union-attr]
            if falado is None or not self.contexto_do_termo(original, m, t):
                return None
            return _capitalizar_como(original, falado, self.inicio_de_frase(t, m.start()))
        return self.trocar(padrao, texto, funcao, proteger=True)

    def contexto_do_termo(self, original: str, m: re.Match[str], texto: str) -> bool:
        """O termo do dicionário vale aqui? Na dúvida, não troca (estragar palavra normal é pior)."""
        chave = original.casefold()
        anterior = (self.palavra_anterior(texto, m.start()) or "").casefold()
        # "5 TB", "10 min": número + unidade fica para as regras de número
        if original in _UNIDADES_MEDIDA and re.search(r"\d\s?$", texto[:m.start()]):
            return False
        # texto gritado: "VAMOS IR", "VOCÊ IA" são verbos; sigla só com determinante antes ("O IR", "A IA")
        if self.gritando and original.isupper() and chave in _SIGLAS_QUE_SAO_PALAVRAS:
            return anterior in _DETERMINANTES
        if chave == "case":  # "nosso case" (anglicismo) x "case com ela" (verbo casar)
            return anterior in _DETERMINANTES_MASCULINOS
        if chave == "ex.":  # "por ex.", "ex.: a loja", "(ex." x "meu ex. Ele mudou"
            return anterior == "por" or texto[m.end():m.end() + 1] == ":" or texto[:m.start()].endswith("(")
        return True

    # -- números --

    def numeros(self, texto: str) -> str:
        t = texto
        t = self.trocar(re.compile(r"(?<![\w.,/])\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}(?!\d)"), t,
                        lambda m, _t: _grupos_de_digitos(m.group(0)))
        t = self.trocar(re.compile(r"(?<![\w.,/])\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)"), t,
                        lambda m, _t: _grupos_de_digitos(m.group(0)))
        t = self.trocar(re.compile(r"(?<![\w.,/-])\d{5}-\d{3}(?![\d-])"), t,
                        lambda m, _t: _grupos_de_digitos(m.group(0)))
        t = self.trocar(re.compile(
            r"(?<![\w.,/])(?:\+\s?(\d{2})\s?)?(?:\((\d{2})\)\s?|(\d{2})\s)(\d{4,5})[-\s]?(\d{4})(?![\d-])"), t,
            self.telefone)
        t = self.trocar(re.compile(r"(?<![\w.,/-])()()()(9\d{4})-(\d{4})(?![\d-])"), t, self.telefone)
        t = self.trocar(re.compile(r"(?<![\w])\+\s?(?=\d)"), t, lambda m, _t: "mais de ")
        t = self.trocar(re.compile(r"(?<![\w.,/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\w/])"), t, self.data)
        t = self.trocar(re.compile(r"(?<![\w.,/])(\d{1,2})\.(\d{1,2})\.(\d{4})(?![\w.])"), t, self.data)
        t = self.trocar(re.compile(r"(?<![\w.,/])(\d+)/(\d+)(?![\w/])"), t, self.fracao)
        t = self.trocar(re.compile(r"(?<![\w.,:])(\d{1,2})(?:h|:)(\d{2})(?:\s?min)?(?![\w:])"), t, self.hora_minuto)
        t = self.trocar(re.compile(r"(?<![\w.,])(\d+)\s?(?:h|hrs?)(?![\w])"), t, self.horas)
        t = self.trocar(re.compile(
            rf"(R\$|US\$|U\$|€|£)\s?(-\s?)?({_NUM})(?:,(\d+))?(?:\s?({'|'.join(_ESCALA_SUFIXO)})(?![\w]))?"), t,
            self.moeda)
        t = self.trocar(re.compile(rf"(?<![\w.,\-/])(\d{{1,4}})\s?[-–]\s?(\d{{1,4}})(?![\w]|[.,]\d|[-–/]\d)"), t,
                        self.intervalo)
        t = self.trocar(re.compile(r"(?<![\w.,/-])(\d{4})-(\d{4})(?![\d-])"), t,
                        lambda m, _t: f"{digitos(m.group(1), meia=True)}, {digitos(m.group(2), meia=True)}")
        t = self.trocar(re.compile(rf"{_ANTES}(-\s?)?({_NUM})(?:,(\d+))?\s?%"), t,
                        lambda m, _t: ("menos " if m.group(1) else "") + _decimal(m.group(2), m.group(3))
                        + " por cento")
        t = self.trocar(re.compile(r"(?<![\w.,])(\d{1,4})\.?\s?([ºª]|°(?!\s?[CF]))"), t, self.ordinal)
        t = self.trocar(re.compile(rf"{_ANTES}({_NUM})(?:,(\d+))?\s?[xX]\s?({_NUM})(?![\w])"), t,
                        lambda m, _t: f"{_decimal(m.group(1), m.group(2))} por {_numero(m.group(3))}")
        t = self.trocar(re.compile(rf"{_ANTES}({_NUM})(?:,(\d+))?\s?[xX](?![\w])"), t, self.vezes)
        sufixos = "|".join(sorted(_ESCALA_SUFIXO, key=len, reverse=True))
        t = self.trocar(re.compile(rf"{_ANTES}({_NUM})(?:,(\d+))?\s?({sufixos})(?![\w])"), t, self.escala)
        unidades = "|".join(re.escape(u) for u in sorted(_UNIDADES_MEDIDA, key=len, reverse=True))
        t = self.trocar(re.compile(rf"{_ANTES}({_NUM})(?:,(\d+))?\s?({unidades})(?![\w²³])"), t, self.unidade)
        t = self.trocar(re.compile(r"(?<![\w.,])(\d+)([A-Z]{1,3})(?![\w])"), t,
                        lambda m, _t: f"{_numero(m.group(1))} {soletrar(m.group(2))}")
        t = self.trocar(re.compile(r"(?<![\w.,])([A-Z]{1,3})(\d+)(?![\w])"), t,
                        lambda m, _t: f"{soletrar(m.group(1))} {_numero(m.group(2))}")
        t = self.trocar(re.compile(r"(?<![\w.,])(\d+)\.(\d{1,2})(?![\d]|\.\d)"), t,
                        lambda m, _t: _decimal(m.group(1), m.group(2), separador="ponto"))
        t = self.trocar(re.compile(r"(?:^|(?<=[\s(\[]))-\s?(?=\d)", re.MULTILINE), t, lambda m, _t: "menos ")
        t = re.sub(r"(?<=[^\W\d_])-(?=\d)", " ", t)  # "COVID-19" -> "COVID 19"
        t = self.trocar(re.compile(rf"{_ANTES}({_NUM})(?:,(\d+))?{_DEPOIS}"), t, self.cardinal_solto)
        # sobra (algarismo grudado em letra minúscula, ex.: "covid19"): lê assim mesmo
        t = self.trocar(re.compile(r"\d+"), t, lambda m, _t: f" {_numero(m.group(0))} ")
        return t

    def telefone(self, m: re.Match[str], _texto: str) -> str:
        pais, ddd1, ddd2, a, b = m.groups()
        partes = []
        if pais:
            partes.append("mais " + digitos(pais, meia=True))
        ddd = ddd1 or ddd2
        if ddd:
            partes.append(_numero(ddd))
        partes.extend([digitos(a, meia=True), digitos(b, meia=True)])
        return ", ".join(partes)

    def data(self, m: re.Match[str], texto: str) -> str | None:
        dia, mes, ano = m.group(1), m.group(2), m.group(3)
        d, mm = int(dia), int(mes)
        if not (1 <= d <= 31 and 1 <= mm <= 12) or (ano is None and len(mes) < 2):
            return None
        if ano is None and (self.palavra_anterior(texto, m.start()) or "").casefold() in ("nota", "placar"):
            return None  # "nota 10/10" não é data
        falado = f"{'primeiro' if d == 1 else cardinal(d)} de {_MESES[mm - 1]}"
        if ano:
            a = int(ano)
            if len(ano) == 2:
                a += 2000 if a < 70 else 1900
            falado += f" de {cardinal(a)}"
        return falado

    def fracao(self, m: re.Match[str], _texto: str) -> str:
        a, b = int(m.group(1)), int(m.group(2))
        return _FRACOES.get((a, b)) or f"{_numero(m.group(1))} por {_numero(m.group(2))}"

    def hora_minuto(self, m: re.Match[str], _texto: str) -> str | None:
        h, mi = int(m.group(1)), int(m.group(2))
        if h > 24 or mi > 59:
            return None
        if mi == 0:
            return f"{cardinal(h, feminino=True)} {'hora' if h == 1 else 'horas'}"
        return f"{cardinal(h, feminino=True)} e {cardinal(mi)}"

    def horas(self, m: re.Match[str], _texto: str) -> str:
        n = int(m.group(1))
        return f"{_numero(m.group(1), feminino=True)} {'hora' if n == 1 else 'horas'}"

    def moeda(self, m: re.Match[str], texto: str) -> str:
        simbolo, negativo, inteiro, fracao, sufixo = m.groups()
        singular, plural, fem = _MOEDAS[simbolo]
        menos = "menos " if negativo else ""
        if sufixo:
            esc_sing, esc_plural, fator = _ESCALA_SUFIXO[sufixo]
            if fator == 1000:
                valor = _valor_decimal(inteiro, fracao) * 1000
                if valor == int(valor):
                    return f"{menos}{_com_de(cardinal(int(valor), fem))} {plural}"
                return f"{menos}{_decimal(inteiro, fracao)} mil {plural}"
            esc = esc_sing if _valor(inteiro) == 1 else esc_plural
            return f"{menos}{_decimal(inteiro, fracao)} {esc} de {plural}"
        reais = _valor(inteiro)
        if fracao and len(fracao) > 2:
            return f"{menos}{_decimal(inteiro, fracao)} {plural}"
        centavos = int(fracao.ljust(2, "0")) if fracao else 0
        partes = []
        if reais or not centavos:
            partes.append(f"{_com_de(cardinal(reais, fem))} {singular if reais == 1 else plural}")
        if centavos:
            partes.append(f"{cardinal(centavos)} {'centavo' if centavos == 1 else 'centavos'}")
        return menos + " e ".join(partes)

    def intervalo(self, m: re.Match[str], texto: str) -> str | None:
        a, b = m.group(1), m.group(2)
        va, vb = int(a), int(b)
        if va >= vb:
            return None
        if len(a) == 4 and len(b) == 4 and not (1900 <= va <= 2100 and 1900 <= vb <= 2100):
            return None
        fem = _eh_feminina(self.proxima_palavra(texto, m.end()))
        anterior = (self.palavra_anterior(texto, m.start()) or "").casefold()
        fa, fb = _numero(a, fem), _numero(b, fem)
        if anterior == "entre":
            return f"{fa} e {fb}"
        if anterior in ("de", "dos", "das"):
            return f"{fa} a {fb}"
        return f"de {fa} a {fb}"

    def ordinal(self, m: re.Match[str], _texto: str) -> str | None:
        n, marca = int(m.group(1)), m.group(2)
        if marca == "°" and n > 3:
            return f"{cardinal(n)} graus"
        return ordinal(n, feminino=marca == "ª")

    def vezes(self, m: re.Match[str], _texto: str) -> str:
        inteiro, fracao = m.group(1), m.group(2)
        if not fracao and _valor(inteiro) == 1:
            return "uma vez"
        return f"{_decimal(inteiro, fracao, feminino=True)} vezes"

    def escala(self, m: re.Match[str], texto: str) -> str:
        inteiro, fracao, sufixo = m.groups()
        singular, plural, fator = _ESCALA_SUFIXO[sufixo]
        prox = self.proxima_palavra(texto, m.end())
        if fator == 1000:
            valor = _valor_decimal(inteiro, fracao) * 1000
            if valor == int(valor):
                return cardinal(int(valor), _eh_feminina(prox))
            return f"{_decimal(inteiro, fracao)} mil"
        falado = f"{_decimal(inteiro, fracao)} {singular if _valor(inteiro) == 1 and not fracao else plural}"
        if prox and prox.casefold() not in _PALAVRAS_DE_LIGACAO:
            falado += " de"
        return falado

    def unidade(self, m: re.Match[str], _texto: str) -> str:
        inteiro, fracao, unidade = m.groups()
        singular, plural = _UNIDADES_MEDIDA[unidade]
        um = not fracao and _valor(inteiro) == 1
        return f"{_decimal(inteiro, fracao)} {singular if um else plural}"

    def cardinal_solto(self, m: re.Match[str], texto: str) -> str:
        inteiro, fracao = m.group(1), m.group(2)
        prox = self.proxima_palavra(texto, m.end())
        falado = _decimal(inteiro, fracao, feminino=_eh_feminina(prox))
        if not fracao and re.search(r"lh(?:ão|ões)$", falado) and prox \
                and prox.casefold() not in _PALAVRAS_DE_LIGACAO:
            falado += " de"
        return falado

    # -- siglas, UFs e romanos --

    def siglas_e_lugares(self, texto: str) -> str:
        ufs = "|".join(UFS)
        t = self.trocar(re.compile(rf"(?<=[^\W\d_])\s*[/–-]\s*({ufs})(?![\w])"), texto,
                        lambda m, t_: ", " + UFS[m.group(1)] if _nome_proprio(self.palavra_anterior(t_, m.start()))
                        else None)
        t = self.trocar(re.compile(rf"(?<![\w])({ufs})(?![\w])"), t, self.uf)
        t = self.trocar(re.compile(r"(?<![\w])(séculos?)\s+([IVXLC]+)(?![\w])", re.IGNORECASE), t,
                        lambda m, _t: f"{m.group(1)} {cardinal(n)}" if (n := _romano(m.group(2))) else None)
        t = self.trocar(re.compile(r"(?<![\w])([A-ZÀ-Ý][a-zà-ÿ]+ )([IVX]{2,4})(?![\w])"), t,
                        lambda m, _t: m.group(1) + ordinal(n)
                        if (n := _romano(m.group(2))) and m.group(2) != "VI" else None)
        t = self.trocar(re.compile(r"(?<![\w])([A-ZÀ-Ý]{2,})(s?)(?![\w])"), t, self.sigla)
        return t

    def uf(self, m: re.Match[str], texto: str) -> str | None:
        """UF vira o estado só com contexto de lugar ("em SP", "Goiânia, GO", "SC e PR"); sem contexto, só as que
        não são palavra nem sigla comum (SP, RJ, MG...). "Pokémon GO", "assessoria de PR", "com AC" ficam siglas."""
        uf = m.group(1)
        antes = texto[:m.start()]
        contexto = (re.search(r"(?:^|[\s(])(?:em|no|na|nos|nas|para|pra|pro|até|ao|à)\s+(?:(?:o|a)\s+)?$", antes,
                              re.IGNORECASE) is not None
                    or re.search(r"[A-ZÀ-Ý][^\W\d_]*,\s*$", antes) is not None
                    or _LISTA_DE_UFS.search(antes) is not None)
        if uf in _UFS_AMBIGUAS:
            ok = contexto and re.search(r"[A-ZÀ-Ý][a-zà-ÿ]+,\s*$", antes) is not None \
                or (contexto and re.match(r"\s*(?:[.,;!?]|$|e\s)", texto[m.end():]) is not None)
        else:
            ok = contexto or (uf in _UFS_SEM_CONTEXTO and not self.gritando)
        return UFS[uf] if ok else None

    def sigla_seguida_de_numero(self, m: re.Match[str], texto: str) -> str:
        """'AP 32', 'SP-330': sigla antes de número não é estado (apartamento, rodovia); lê como sigla."""
        return self.sigla_lida(m.group(1), self.inicio_de_frase(texto, m.start())) + " "

    def sigla_lida(self, token: str, inicio: bool) -> str:
        if not token.isascii() or self.gritando and re.search(r"[AEIOUY]", token) \
                or not _soletrar_sigla(token):
            falado = token.lower()
            return falado.capitalize() if inicio else falado
        return soletrar(token)

    def sigla(self, m: re.Match[str], texto: str) -> str | None:
        token, plural = m.group(1), m.group(2)
        inicio = self.inicio_de_frase(texto, m.start())
        if plural:  # "KPIs", "CEOs": a sigla no plural
            achado = self.dicionario.procurar(token) if self.dicionario is not None else None
            if achado is not None:
                return achado + "s"
            if not token.isascii() or not _soletrar_sigla(token):
                return None
            return soletrar(token) + "s"
        return self.sigla_lida(token, inicio)

    # -- símbolos e pausas --

    @staticmethod
    def versus(m: re.Match[str], _texto: str) -> str | None:
        """'Brasil x Argentina': x minúsculo entre dois nomes com maiúscula; 'raio X', 'Geração X' ficam."""
        if m.group(1).casefold() in _ANTES_DE_X:
            return None
        return f"{m.group(1)} versus {m.group(2)}"

    def simbolos(self, texto: str) -> str:
        t = texto
        t = re.sub(r"\betc\.(?=\s*$|\s+[A-ZÀ-Ý])", "et cétera.", t)
        t = self.trocar(re.compile(r"\betc\b\.?"), t, lambda m, _t: "et cétera")
        t = self.trocar(_VERSUS, t, self.versus)
        t = self.trocar(re.compile(r"(?<![\w])(R\$|US\$|U\$)(?![\w])"), t,
                        lambda m, _t: "reais" if m.group(1) == "R$" else "dólares")
        t = self.trocar(re.compile(r"/(?=\s?(?:mês|mes|dia|ano|semana|hora|h|min|pessoa|unidade|cabeça)\b)"), t,
                        lambda m, _t: " por ")
        t = re.sub(r"\be/ou\b", "e ou", t)
        t = re.sub(r"(?<=\w)/(?=\w)", " ou ", t)
        t = re.sub(r"\s*&\s*", " e ", t)
        t = re.sub(r"\s*\+\s*", " mais ", t)
        t = re.sub(r"\s*=\s*", " igual a ", t)
        t = re.sub(r"\s*%", " por cento", t)
        t = re.sub(r"~\s*", "cerca de ", t)
        t = re.sub(r"\s+[—–-]\s+|\s*—\s*", ", ", t)
        t = re.sub(r"\s*\|\s*", ", ", t)
        t = re.sub(r"(?<![\w])@(?![\w])", "arroba", t)
        t = re.sub(r"[*_#^\\<>{}\[\]]", " ", t)
        return t


# ---- funções auxiliares ----------------------------------------------------------------------------------------

def soletrar(sigla: str) -> str:
    """'CNPJ' -> 'cê ene pê jota' (nomes das letras em pt-BR)."""
    return " ".join(LETRAS.get(c, c) for c in sigla.lower() if c.isalnum())


_PRONUNCIAVEL = re.compile(
    r"(?:(?:[pbtdcgfv][rl]|ch|lh|nh|qu|gu|[bcdfghjklmnpqrstvwxz])?[aeiouy]+(?:[rslmnzx](?![aeiouy]))?)+")


def _soletrar_sigla(sigla: str) -> bool:
    """Sigla em maiúsculas desconhecida: soletra se não tem vogal ou se (até 4 letras) não dá para ler como palavra."""
    s = sigla.lower()
    if not re.search(r"[aeiouy]", s):
        return True
    return len(s) <= 4 and not _PRONUNCIAVEL.fullmatch(s)


def _nome_proprio(palavra: str | None) -> bool:
    """'Campinas', 'Expo': maiúscula inicial e alguma minúscula depois (não 'AC', não 'assessoria')."""
    return bool(palavra) and palavra[0].isupper() and any(c.islower() for c in palavra[1:])


def _gritando(texto: str) -> bool:
    """O texto está quase todo em maiúsculas (aí maiúscula não indica sigla)."""
    # palavras de 2 letras não contam: "De SP, RJ e MG" não é texto gritado
    palavras = re.findall(r"[^\W\d_]{3,}", texto)
    if len(palavras) < 3:
        return False
    maiusculas = sum(1 for p in palavras if p.isupper())
    return maiusculas / len(palavras) > 0.6


def _quebrar(texto: str, sublinhado: str) -> str:
    """'CuboSuite' -> 'cubo suite'; 'joao_silva' -> 'joao <sublinhado> silva'; '.' -> ponto; números por extenso."""
    texto = re.sub(r"(?<=[a-zà-ÿ])(?=[A-ZÀ-Ý])", " ", texto)
    texto = re.sub(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])", " ", texto)
    texto = texto.replace("_", f" {sublinhado.strip()} " if sublinhado.strip() else " ").replace(".", " ponto ")
    palavras = [(_numero(p) if p.isdigit() else p.lower()) for p in texto.split()]
    return " ".join(palavras)


def _grupos_de_digitos(texto: str) -> str:
    return ", ".join(digitos(g) for g in re.split(r"[.\-/\s]", texto) if g)


def _valor_decimal(inteiro: str, fracao: str | None) -> float:
    return float(Decimal(f"{_valor(inteiro)}.{fracao or '0'}"))


def _com_de(falado: str) -> str:
    """'um milhão' + reais -> 'um milhão de' (redondo em milhão/bilhão leva 'de')."""
    return falado + " de" if re.search(r"lh(?:ão|ões)$", falado) else falado


def _romano(texto: str) -> int | None:
    valores = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
    total = 0
    for i, c in enumerate(texto):
        v = valores[c]
        if i + 1 < len(texto) and valores[texto[i + 1]] > v:
            total -= v
        else:
            total += v
    if total <= 0 or _para_romano(total) != texto:
        return None
    return total


def _para_romano(n: int) -> str:
    saida = ""
    for v, s in ((100, "C"), (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= v:
            saida += s
            n -= v
    return saida


def _capitalizar_como(original: str, falado: str, inicio: bool) -> str:
    """Primeira letra maiúscula como no original; sigla toda em maiúsculas só ganha maiúscula no início da frase."""
    if not falado:
        return falado
    primeira = original[:1]
    letras = [c for c in original if c.isalpha()]
    sigla = len(letras) > 1 and all(c.isupper() for c in letras)
    if primeira.isupper() and (not sigla or inicio):
        return falado[0].upper() + falado[1:]
    return falado


def _pontuar(texto: str) -> str:
    """Espaços e pontuação: cada linha termina com pontuação (pausa para a voz)."""
    linhas = []
    for linha in texto.split("\n"):
        linha = re.sub(r"[ \t]{2,}", " ", linha).strip()
        linha = re.sub(r"\s+([,.;:!?…])", r"\1", linha)
        linha = re.sub(r"([,;])(?:\s*[,;])+", r"\1", linha)
        linha = re.sub(r",\s*([.!?…])", r"\1", linha)
        linha = re.sub(r"^[,;]\s*", "", linha)
        linha = re.sub(r"\(\s*\)", "", linha).strip()
        if linha and linha[-1] not in ".!?…:;,\"'”)":
            linha += "."
        linha = re.sub(r"(^|[.!?…]\s+)([a-zà-ÿ])", lambda m: m.group(1) + m.group(2).upper(), linha)
        linhas.append(linha)
    texto = "\n".join(linhas)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


def normalizar(texto: str, dicionario: Dicionario | None = None) -> Falado:
    """Texto escrito -> texto falado + lista curta do que foi trocado (termo -> falado)."""
    return _Normalizador(dicionario).normalizar(texto)


__all__: list[Any] = ["Falado", "cardinal", "digitos", "normalizar", "ordinal", "soletrar", "UFS", "LETRAS"]
