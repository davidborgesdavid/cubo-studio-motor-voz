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
from functools import lru_cache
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


@lru_cache(maxsize=4096)  # puro; texto longo repete muito número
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
    """'1.500' -> 1500. Mais de 15 algarismos: devolve 10**15 sem int() (o int() quebra acima de 4300 algarismos);
    quem lê o número usa _numero, que lê algarismo por algarismo."""
    limpo = inteiro.replace(".", "")
    return int(limpo) if len(limpo) <= 15 else 10 ** 15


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
    if len(limpo) > 15 or len(limpo) > 1 and limpo.startswith("0"):  # > 15: sem int() (limite de 4300 algarismos)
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
    "horas", "nuvem", "árvore", "árvores", "fonte", "fontes", "onda", "ondas", "edição", "edições", "série", "séries",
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
_LISTA_DE_UFS = re.compile(rf"(?<![\w])(?:{'|'.join(UFS)})\s*(?:,|\s(?i:e))\s*$")
# lista que começa com lugar ("em SE e AL", "para SP, RJ e TO"): vale também para as UFs que são palavra
_LISTA_DE_UFS_COM_LUGAR = re.compile(
    rf"(?:^|[\s(])(?i:em|no|na|nos|nas|para|pra|até)\s+(?:(?:{'|'.join(UFS)})\s*(?:,|\s(?i:e))\s*)+$")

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
    "L": ("litro", "litros"), "GB": ("giga", "gigas"), "MB": ("mega", "megas"), "TB": ("terabyte", "terabytes"),
    "Mb": ("megabit", "megabits"), "Gb": ("gigabit", "gigabits"),
    "Mbps": ("megabit por segundo", "megabits por segundo"), "Gbps": ("gigabit por segundo", "gigabits por segundo"),
    "mAh": ("miliampère-hora", "miliampères-hora"), "kWh": ("quilowatt-hora", "quilowatts-hora"),
    "kW": ("quilowatt", "quilowatts"),
    "°C": ("grau Celsius", "graus Celsius"), "ºC": ("grau Celsius", "graus Celsius"),
    "°F": ("grau Fahrenheit", "graus Fahrenheit"), "°": ("grau", "graus"),
    "min": ("minuto", "minutos"), "seg": ("segundo", "segundos"), "ha": ("hectare", "hectares"),
}

# peso e medida comuns em que ",5" se fala "e meio" ("1,5 kg" -> "um quilo e meio"); todas masculinas
_UNIDADES_E_MEIO = {"kg", "g", "mg", "km", "m", "cm", "mm", "L", "ml", "mL"}

# escala depois do número: "10 mil", "10k", "14,5 mi", "5M", "1MM" (sensível a maiúsculas: "mm" é milímetro)
_ESCALA_SUFIXO = {
    "mil": ("mil", "mil", 1000), "k": ("mil", "mil", 1000), "K": ("mil", "mil", 1000),
    "mi": ("milhão", "milhões", 10 ** 6), "M": ("milhão", "milhões", 10 ** 6),
    "MM": ("milhão", "milhões", 10 ** 6),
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
         "org": "órgui", "co": "cô", "me": "mi", "gov": "góvi", "edu": "édu", "tv": "tê vê", "xyz": "xis ípsilon zê",
         "ly": "lí", "ee": "é é", "gg": "gê gê"}

_FRACOES = {(1, 2): "meio", (1, 3): "um terço", (2, 3): "dois terços", (1, 4): "um quarto", (3, 4): "três quartos"}

HASHTAG = "réxitégui"
SUBLINHADO = "ânderláine"

# ---- padrões ---------------------------------------------------------------------------------------------------

# até 15 algarismos (acima disso é código, lido algarismo por algarismo pela regra da sobra)
_NUM = r"(?:\d{1,3}(?:\.\d{3})+|\d{1,15})(?!\d)"
# sinal negativo colado, no começo da palavra: "-R$ 2.000", "-5°C"; com espaço ("1000 - 3º andar", "3 - 0") separa
_MENOS = r"(?:(?<![^\s(\[])([-−]))?"
_ANTES = r"(?<![\w.,/])"  # o número começa aqui (não é pedaço de outro número ou palavra)
_DEPOIS = r"(?![\w]|[.,]\d)"

_SUFIXOS = "|".join(sorted(_ESCALA_SUFIXO, key=len, reverse=True))
_UNIDADES_RE = "|".join(re.escape(u) for u in sorted(_UNIDADES_MEDIDA, key=len, reverse=True))
_SIMBOLO_MOEDA = r"(R\$|US\$|U\$|€|£)"
# "R$ 8 a 12 mil", "R$ 1,5 a 2 milhões", "entre R$ 50 e 80 mil": escala (e moeda) no fim valem para os dois
_NOME_DA_MOEDA = r"(?:\s+(?:de\s+)?(?:reais|real|dólares|dólar|euros|euro|libras|libra)(?![\w]))?"
_FAIXA_DE_MOEDA = re.compile(
    rf"(?<![\w]){_SIMBOLO_MOEDA}\s?({_NUM})(?:,(\d+))?(\s?[-–]\s?|\s(?:a|até|e)\s)(?:{_SIMBOLO_MOEDA}\s?)?"
    rf"({_NUM})(?:,(\d+))?\s?({_SUFIXOS})(?![\w]){_NOME_DA_MOEDA}")
_MOEDA = re.compile(rf"{_MENOS}{_SIMBOLO_MOEDA}\s?(-\s?)?({_NUM})(?:,(\d+)|\.(\d{{2}})(?!\d))?"
                    rf"(?:\s?({_SUFIXOS})(?![\w])|(?![\w])){_NOME_DA_MOEDA}")  # "R$ 1XY" não vira "um realXY"
_INTERVALO = re.compile(rf"(?<![\w.,\-/])(\d{{1,4}})\s?[-–]\s?(\d{{1,4}})"
                        rf"(?:\s?({_UNIDADES_RE})(?![\w²³])|(?![\w]|[.,]\d|[-–/]\d))")
_DIMENSOES = re.compile(rf"{_ANTES}({_NUM})(?:,(\d+))?\s?[xX]\s?({_NUM})(?:,(\d+))?"
                        rf"(?:\s?({_UNIDADES_RE})(?![\w²³])|(?![\w]))")
_ESCALA = re.compile(rf"{_ANTES}({_NUM})(?:,(\d+))?\s?({_SUFIXOS})(?![\w])"
                     rf"(?:\s?({_UNIDADES_RE})(?![\w²³]))?(?:\s+(de)(?=\s))?")
# "zero km", "0km": carro novo
_ZERO_KM = re.compile(r"(?<![\w.,])(?:[Zz]ero|ZERO|0)\s?(?:km|KM|Km)(?![\w²/])")
# algarismo por algarismo: senha, ramal, código, protocolo ("Senha: 1234"); disque/ligue com 4 a 8 ("Disque 1234").
# Número de serviço com até 3 algarismos é cardinal, como se fala: "Disque 100" -> "disque cem", "Ligue 190"
_CODIGO = re.compile(r"(?<![\w])((?i:senha|ramal|c[óo]digo|c[óo]d\.|protocolo|pin|token)[ \t]*(?:n[º°]\.?[ \t]*)?"
                     r":?[ \t]*)(\d{1,20})(?![\w]|[.,]\d)")
_DISQUE = re.compile(r"(?<![\w])((?i:disque|ligue|ligar\s+para|ligue\s+para|disk)[ \t]*:?[ \t]*)(\d{4,8})"
                     r"(?![\w]|[.,\-]\d|[ \t]\d)")  # "Ligue 0800 777 1234" fica para a regra do 0800
# hora com "h" é duração ("1h30 de aula" -> "uma hora e trinta"); depois destas palavras é horário ("às 19h30")
_ANTES_DE_HORARIO = {"às", "as", "das", "da", "à", "até", "pelas", "após", "entre", "partir", "antes", "depois",
                     "desde", "e"}
_UNIDADE = re.compile(rf"{_MENOS}{_ANTES}({_NUM})(?:,(\d+))?\s?({_UNIDADES_RE})(?![\w²³])")
_DATA = re.compile(r"(?<![\w.,/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\w/])")
_DATA_COM_PONTOS = re.compile(r"(?<![\w.,/])(\d{1,2})\.(\d{1,2})\.(\d{4})(?![\w]|\.\d)")
_VERSAO = re.compile(r"(?<![\w.,/])\d{1,4}(?:\.\d{1,4}){2,}(?![\w]|\.\d)")  # "3.1.4" (milhar fica: "1.200.300")
_MILHAR = re.compile(r"\d{1,3}(?:\.\d{3})+")
_LISTA_COM_BARRA = re.compile(r"(?<![\w.,/])\d{1,4}(?:/\d{1,4}){2,}(?![\w/])")  # "30/60/90" (não é data)
_FRACAO = re.compile(r"(?<![\w.,/])(\d{1,9})/(\d{1,9})(?![\w/])")
# "9h-18h", "8h30-18h", "9-18h": intervalo de horas (H maiúsculo vale: "20H" em texto gritado)
_INTERVALO_DE_HORAS = re.compile(r"(?<![\w.,:])(\d{1,2})(?:[hH](\d{2})?|:(\d{2}))?\s?[-–]\s?"
                                 r"(\d{1,2})(?:[hH](\d{2})?|:(\d{2}))(?![\w:])")
_HORA_MINUTO = re.compile(r"(?<![\w.,:])(\d{1,2})([hH]|:)(\d{2})(?:\s?min)?(?![\w:])")
_HORAS = re.compile(r"(?<![\w.,])(\d{1,4})\s?(?i:h|hrs?)(?![\w])")
# "0h" é meia-noite; "às 0h" -> "à meia-noite", "das 0h" -> "da meia-noite"
_MEIA_NOITE = re.compile(r"(?<![\w])(?:((?i:às|as|das|da|à))[ \t]+)?(?<![\w.,])0{1,2}[ \t]?[hH](?![\w])")
# data sem ano só com contexto ("dia 13/06", "até 10/12", "13/06 às 19h", "abre 15/03."); senão é fração
_ANTES_DE_DATA = {"dia", "dias", "até", "em", "de", "desde", "no", "na", "partir", "data", "hoje", "amanhã", "ontem",
                  "segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo", "entre", "após", "antes",
                  "depois", "válido", "válida", "vence", "prazo"}
_DEPOIS_DE_DATA = re.compile(r"[ \t]*(?:[.,;:!?)\n–—-]|$|(?i:às|as|a|até|e)(?![\w]))")
# mês de 1 algarismo ("5/3") parece fração: só vira data com contexto forte ("dia 5/3", "até 10/5", "a partir de
# 5/3", "5/3 às 19h", "de 1/4 a 30/4"); fração comum ("1/3", "3/4") depois de "até"/"desde" continua fração
_ANTES_DE_DATA_FORTE = {"dia", "data", "válido", "válida", "vence", "prazo"}
_ANTES_DE_DATA_FRACA = {"até", "desde"}
_A_PARTIR_DE = re.compile(r"(?i:a\s+partir\s+de)[ \t]*$")
_DEPOIS_DE_DATA_FORTE = re.compile(r"[ \t]*,?[ \t]*(?i:às|as)[ \t]+\d")
_DATA_DO_PAR_ANTES = re.compile(r"(?<![\w.,/])(\d{1,2})/(\d{1,2})[ \t]+(?:a|até|e)[ \t]+$")
_DATA_DO_PAR_DEPOIS = re.compile(r"[ \t]+(?:a|até|e)[ \t]+(\d{1,2})/(\d{1,2})(?![\w/])")
_PARTITIVO = {"do", "da", "dos", "das"}
_ANTES_DE_NOTA = {"nota", "placar", "avaliação", "score", "pontuação", "avaliado", "avaliada"}
# vizinhos na mesma linha (só espaço, vírgula ou aspas no meio), com 2 letras ou mais
_PALAVRA_ANTES = re.compile(r"([^\W\d_]{2,})[ \t,\"'“”]*$")
_PALAVRA_DEPOIS = re.compile(r"[ \t,\"'“”]*([^\W\d_]{2,})")
# romanos: ordinal só depois de nome de pessoa ou título ("Dom Pedro II", "Henrique VIII"), até X
_NOMES_FEMININOS_COM_ROMANO = {"rainha", "imperatriz", "princesa", "duquesa", "condessa", "dona", "elizabeth",
                               "isabel", "elisabete", "maria", "catarina", "ana", "vitória", "carlota", "leopoldina"}
_NOMES_COM_ROMANO = _NOMES_FEMININOS_COM_ROMANO | {
    "rei", "papa", "imperador", "príncipe", "czar", "kaiser", "duque", "conde", "dom", "faraó", "pedro", "luís", "luiz",
    "henrique", "joão", "bento", "carlos", "jorge", "eduardo", "felipe", "filipe", "fernando", "afonso", "manuel",
    "paulo", "pio", "leão", "gregório", "clemente", "inocêncio", "ricardo", "guilherme", "frederico", "alexandre",
    "napoleão", "constantino", "sancho", "jaime", "francisco", "gustavo", "ramsés", "leopoldo", "william", "george",
    "edward", "charles", "henry", "louis", "john", "elizabeth", "nicolau", "ivan", "sebastião", "miguel", "josé"}
_ROMANO_DE_PESSOA = re.compile(r"(?<![\w])([^\W\d_]+)\s+([IVXL]+)(?![\w])")
# depois de substantivo comum, cardinal ("Fase II", "Capítulo IV", "Praça XV", "Nível I, II e III")
_LOGRADOUROS = {"praça", "rua", "avenida", "travessa", "largo", "alameda", "vila", "parque", "jardim", "conjunto"}
_SUBSTANTIVOS_COM_ROMANO = _LOGRADOUROS | {
    "fase", "fases", "etapa", "etapas", "nível", "níveis", "capítulo", "capítulos", "parte", "partes", "volume",
    "volumes", "temporada", "temporadas", "rodada", "rodadas", "livro", "ato", "cena", "título", "artigo", "seção",
    "anexo", "tomo", "módulo", "módulos", "unidade", "lote", "bloco", "turma", "edição", "copa", "torneio", "encontro",
    "congresso", "fórum", "festival", "semana", "jornada", "simpósio", "inciso", "estágio"}
_ROM = r"[IVXL]+"
_ROMANO_DE_SUBSTANTIVO = re.compile(
    rf"(?<![\w])([^\W\d_]+)\s+({_ROM}(?:\s*,\s*{_ROM})*(?:\s+(?i:e)\s+{_ROM})?)(?![\w])")
_DIGITO_ANTES = re.compile(r"\d\s?$")
_DE_MES = re.compile(rf"[ \t]*de\s+(?:{'|'.join(_MESES)})(?![\w])", re.IGNORECASE)
_FIM_DE_UF = re.compile(r"[ \t]*(?:[.,;!?]|$|e\s)", re.MULTILINE)
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U0001F1E6-\U0001F1FF"
                    "︎️‍⃣\U000E0020-\U000E007F⌀-⏿™®©]")
_SETAS = re.compile(r"[ \t]*(?:->|=>|[←-⇿])[ \t]*")
_PROTEGIDO = re.compile("(.)")
_URL = re.compile(
    r"(?<![\w@.])(?:(?:https?://)(?:www\.)?[\w-]+(?:\.[\w-]+)+|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*"
    r"\.(?:com|br|digital|net|org|io|ai|app|dev|co|me|gov|edu|info|site|online|store|shop|tv|xyz|link|bio|blog|ly|ee|gg)"
    r"(?:\.[a-z]{2})?)(?:/[^\s,;!?()\"']*)?(?<![.,:;])(?![\w@])", re.IGNORECASE)
_EMAIL = re.compile(r"(?<![\w.@])[\w.+-]+@[\w-]+(?:\.[\w-]+)+(?<!\.)")
_ARROBA = re.compile(r"(?<![\w@])@([A-Za-z0-9_](?:[A-Za-z0-9_.]*[A-Za-z0-9_])?)")
_HASHTAG = re.compile(r"(?<![\w&#])#([^\W_][\w]*)")
_LINHA_LISTA = re.compile(r"^[ \t]*[-•*▪►‣◦–—][ \t]+", re.MULTILINE)
# "Brasil x Argentina": x minúsculo, com espaço, entre duas palavras de maiúscula inicial e mais de uma letra
_VERSUS = re.compile(r"(?<![\w])([A-ZÀ-Ý][^\W\d_]+) x ([A-ZÀ-Ý][^\W\d_]+)(?![\w])")
_ANTES_DE_X = {"raio", "raios", "geração", "modelo", "plano", "tipo", "fator", "versão", "série", "classe", "projeto",
               "efeito", "linha", "item", "ponto"}
_PROXIMA = re.compile(r"[ \t]*(?:(.)|([^\W\d_]+))")
_LINHA_NUMERADA = re.compile(r"^[ \t]*(\d{1,2})[.)][ \t]+(?:([A-ZÀ-Ý])(?=[a-zà-ÿ]))?", re.MULTILINE)
_INVISIVEIS = re.compile("[­​‌⁠﻿]")
# "5° andar" é ordinal; "30°", "30° de temperatura" são graus
_SUBSTANTIVOS_ORDINAIS = {
    "andar", "andares", "lugar", "ano", "dia", "edição", "colocado", "colocada", "colocação", "série", "período",
    "semestre", "trimestre", "bimestre", "mês", "ciclo", "turno", "aniversário", "mandato", "distrito", "ofício",
    "cartório", "piso", "pavimento", "etapa", "fase", "rodada", "capítulo", "volume", "lote", "passo", "encontro",
    "congresso", "seminário", "festival", "evento", "prêmio", "posição", "vez", "geração", "unidade", "loja",
    "franquia", "região", "classe", "nível", "módulo", "bloco", "setor", "temporada", "semana", "aula", "grupo",
    "time", "batalhão", "vara", "tabelionato", "juizado", "sargento", "tenente", "secretário", "vice", "item",
}
_DIAS_DA_SEMANA = {"seg": "segunda", "ter": "terça", "qua": "quarta", "qui": "quinta", "sex": "sexta",
                   "sáb": "sábado", "sab": "sábado", "dom": "domingo"}
_DIA = r"(seg|ter|qua|qui|sex|s[áa]b|dom)"
_DIAS = re.compile(rf"(?<![\w]){_DIA}\.?(?:\s*[-–]\s*|\s+(a|à|até)\s+){_DIA}\.?(?![\w])", re.IGNORECASE)
# dia abreviado solto: só com maiúscula, e com ponto ("Sáb. aberto") ou em lista ("Seg, Qua e Sex", "Ter. e Qui.");
# "ter" (verbo) e "dom" (palavra) em minúsculas ficam
_DIA_MAIUSCULO = r"(?:Seg|Ter|Qua|Qui|Sex|S[áa]b|Dom|SEG|TER|QUA|QUI|SEX|S[ÁA]B|DOM)"
_LISTA_DE_DIAS = re.compile(
    rf"(?<![\w]){_DIA_MAIUSCULO}\.?(?:[ \t]*,[ \t]*{_DIA_MAIUSCULO}\.?)*[ \t]+(?i:e)[ \t]+{_DIA_MAIUSCULO}\.?(?![\w])")
# em minúsculas, só lista de 2 ou mais, todos com ponto ("seg., qua. e sex."): "ter." solto continua verbo
_DIA_MINUSCULO = r"(?:seg|ter|qua|qui|sex|s[áa]b|dom)\."
_LISTA_DE_DIAS_COM_PONTO = re.compile(
    rf"(?<![\w]){_DIA_MINUSCULO}(?:[ \t]*,[ \t]*{_DIA_MINUSCULO})*(?:[ \t]*,[ \t]*|[ \t]+e[ \t]+){_DIA_MINUSCULO}(?![\w])")
_DIA_COM_PONTO = re.compile(rf"(?<![\w]){_DIA_MAIUSCULO}\.(?![\w])")
_MAIUSCULA_DEPOIS = re.compile(r"[ \t]+[A-ZÀ-Ý]")
_PREPOSICOES = {"em", "por", "com", "para", "pra", "a", "até", "sem", "após", "desde", "durante", "cerca", "há",
                "de", "do", "da", "dos", "das", "no", "na", "nos", "nas", "ao", "aos", "pelo", "pela", "entre"}


@dataclass
class Falado:
    texto: str
    substituicoes: list[dict[str, str]] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)  # sobras tiradas do texto falado (para revisar o roteiro)


MAX_SUBSTITUICOES = 40
MAX_TOKEN = 200  # pedaço sem espaço maior que isso não é e-mail nem URL
JANELA = 200  # quanto do texto antes de uma posição as funções de contexto olham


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
        if len(self.trocas) >= MAX_SUBSTITUICOES:
            return  # a lista que sai é curta: não gasta tempo restaurando o resto
        original = self.restaurar(original).strip()
        falado = self.restaurar(falado).strip()
        if original and original.casefold() != falado.casefold() and (original, falado) not in self.trocas:
            self.trocas.append((original, falado))

    def proxima_palavra(self, texto: str, pos: int) -> str | None:
        m = _PROXIMA.match(texto, pos)  # sem fatiar o texto (seria quadrático em texto longo)
        if not m:
            return None
        if m.group(1):
            palavras = self.restaurar(self.protegidos[ord(m.group(1)) - 0xE100]).split()
            return palavras[0] if palavras else None
        return m.group(2)

    @staticmethod
    def palavra_anterior(texto: str, pos: int) -> str | None:
        m = re.search(r"([^\W\d_]+)\s*$", texto[max(0, pos - JANELA):pos])  # janela: sem custo quadrático
        return m.group(1) if m else None

    @staticmethod
    def inicio_de_frase(texto: str, pos: int) -> bool:
        antes = texto[max(0, pos - JANELA):pos].rstrip(" \t\"'“”‘’(«")
        if not antes and pos > JANELA:  # só espaço e aspas na janela: olha o texto todo (raro)
            antes = texto[:pos].rstrip(" \t\"'“”‘’(«")
        return not antes or antes[-1] in ".!?\n…"

    def trocar(self, padrao: re.Pattern[str], texto: str, funcao: Callable[[re.Match[str], str], str | None],
               proteger: bool = False, por_token: bool = False) -> str:
        """Aplica `funcao` (match, texto inteiro) -> falado ou None (deixa como está), anotando a troca.

        por_token=True: o padrão roda dentro de cada pedaço sem espaço de até MAX_TOKEN caracteres (e-mail e URL não
        têm espaço; o regex deles é quadrático num pedaço enorme como "-1-1-1..."). Aí `funcao` recebe o pedaço."""
        def substituir(m: re.Match[str], base: int = 0, contexto: str = texto) -> str:
            falado = funcao(m, contexto)
            if falado is None:
                return m.group(0)
            self.anotar(m.group(0), falado)
            if falado[:1].islower() and self.inicio_de_frase(texto, base + m.start()):
                falado = falado[0].upper() + falado[1:]
            return self.proteger(falado) if proteger else falado
        if not por_token:
            return padrao.sub(substituir, texto)

        def no_token(tok: re.Match[str]) -> str:
            pedaco = tok.group(0)
            if len(pedaco) > MAX_TOKEN:
                return pedaco
            return padrao.sub(lambda m: substituir(m, tok.start(), pedaco), pedaco)
        return re.sub(r"\S+", no_token, texto)

    # -- pipeline --

    def normalizar(self, texto: str) -> Falado:
        texto = unicodedata.normalize("NFC", texto)
        texto = re.sub("[-]", "", texto)
        texto = _INVISIVEIS.sub("", texto)  # hífen suave, espaço de largura zero, BOM
        texto = texto.replace("\r\n", "\n").replace("\r", "\n")
        texto = self.limpar(texto)
        self.gritando = _gritando(texto, self.dicionario)
        texto = self.trocar(_EMAIL, texto, lambda m, _t: self.email(m.group(0)), proteger=True, por_token=True)
        texto = self.trocar(_URL, texto, lambda m, _t: self.url(m.group(0)), proteger=True, por_token=True)
        texto = self.trocar(_ARROBA, texto, lambda m, _t: "arroba " + _quebrar(m.group(1), SUBLINHADO))
        texto = self.trocar(_HASHTAG, texto, self.hashtag)
        texto = self.trocar(_DIAS, texto, lambda m, _t: f"{_dia(m.group(1))} {m.group(2) or 'a'} {_dia(m.group(3))}",
                            proteger=True)
        texto = self.trocar(_LISTA_DE_DIAS, texto, self.dias_abreviados, proteger=True)
        texto = self.trocar(_LISTA_DE_DIAS_COM_PONTO, texto, self.dias_abreviados, proteger=True)
        texto = self.trocar(_DIA_COM_PONTO, texto, self.dias_abreviados, proteger=True)
        if self.dicionario is not None:
            texto = self.aplicar_dicionario(texto)
        texto = self.trocar(_UF_ANTES_DE_NUMERO, texto, self.sigla_seguida_de_numero, proteger=True)
        texto = self.numeros(texto)
        texto = self.siglas_e_lugares(texto)
        texto = self.simbolos(texto)
        texto = self.restaurar(texto)
        texto, avisos = _sem_residuos(texto)
        texto = _pontuar(texto)
        substituicoes = [{"termo": termo, "falado": falado} for termo, falado in self.trocas]
        return Falado(texto=texto, substituicoes=substituicoes, avisos=avisos)

    def limpar(self, texto: str) -> str:
        # espaço repetido e linha em branco repetida não mudam a fala; colapsar primeiro deixa as regras lineares
        texto = re.sub(r"[ \t]{2,}", " ", texto)
        texto = re.sub(r"[ \t]\n", "\n", texto)
        texto = re.sub(r"\n{3,}", "\n\n", texto)
        texto = _SETAS.sub(", ", texto)
        texto = _EMOJI.sub(" ", texto)
        texto = re.sub(r"\*\*|__|`+|~~", "", texto)
        texto = re.sub(r"(?<![\w*])[*_]([^*_\n]+)[*_](?![\w*])", r"\1", texto)
        texto = re.sub(r"^[ \t]*#{1,6}[ \t]+", "", texto, flags=re.MULTILINE)
        texto = _LINHA_LISTA.sub("", texto)
        # "1. Escolha" -> "Um, escolha" (depois da vírgula a frase continua)
        texto = _LINHA_NUMERADA.sub(lambda m: cardinal(int(m.group(1))).capitalize() + ", "
                                    + (m.group(2) or "").lower(), texto)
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
        """'#marketingdigital' -> 'réxitégui márquetin digital' (termo do dicionário no começo ou no fim, com 5
        letras ou mais dos dois lados); '#MarketingDigital' -> cada palavra passa pelo dicionário."""
        corpo = m.group(1)
        if corpo.isdigit():
            return "número " + _numero(corpo)
        palavras = _quebrar(corpo, " ").split()
        if len(palavras) == 1 and re.fullmatch(r"[a-zà-ÿ]+", corpo):
            palavras = self.separar_hashtag(corpo)
        return f"{HASHTAG} {' '.join(self.termo_da_hashtag(p) for p in palavras)}"

    def termo_da_hashtag(self, palavra: str) -> str:
        if self.dicionario is None or not palavra.isalpha():
            return palavra
        return self.dicionario.procurar(palavra.lower()) or palavra  # em minúsculas: sigla ("IA") não casa

    def separar_hashtag(self, corpo: str) -> list[str]:
        if self.dicionario is None:
            return [corpo]
        for corte in range(len(corpo) - 5, 4, -1):  # o termo mais longo primeiro
            inicio, fim = corpo[:corte], corpo[corte:]
            if self.dicionario.procurar(inicio) is not None or self.dicionario.procurar(fim) is not None:
                return [inicio, fim]
        return [corpo]

    @staticmethod
    def dias_abreviados(m: re.Match[str], texto: str) -> str:
        """'Ter. e Qui.' -> 'terça e quinta'; o ponto final some, a não ser que a frase seguinte comece ali."""
        partes = re.split(r"(\s*,\s*|\s+(?i:e)\s+)", m.group(0))
        falado = "".join((", " if "," in p else " e ") if i % 2 else _dia(p.rstrip("."))
                         for i, p in enumerate(partes))
        if m.group(0).endswith(".") and _MAIUSCULA_DEPOIS.match(texto, m.end()):
            falado += "."
        return falado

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
        if original in _UNIDADES_MEDIDA and _DIGITO_ANTES.search(texto, max(0, m.start() - 2), m.start()):
            return False
        # texto gritado: "VAMOS IR", "VOCÊ IA" são verbos; sigla só com determinante antes ("O IR", "A IA"). Vale
        # também em trecho curto gritado no meio de texto normal ("VOU IR LÁ AMANHÃ.", "AI MEU DEUS.")
        if original.isupper() and chave in _SIGLAS_QUE_SAO_PALAVRAS                 and (self.gritando or self.caixa_alta_em_volta(texto, m.start(), m.end())):
            return anterior in _DETERMINANTES
        if chave == "case":  # "nosso case" (anglicismo) x "case com ela" (verbo casar)
            return anterior in _DETERMINANTES_MASCULINOS
        if chave == "ex.":  # "por ex.", "ex.: a loja", "(ex." x "meu ex. Ele mudou"
            return anterior == "por" or texto[m.end():m.end() + 1] == ":" or texto[m.start() - 1:m.start()] == "("
        if chave in ("al.", "rod."):  # "Al. Santos", "Rod. Anhanguera" x "Maceió, AL." e "o Rod. Ele saiu"
            prox = self.proxima_palavra(texto, m.end()) or ""
            return original[1:2].islower() and anterior not in _DETERMINANTES and prox[:1].isupper()
        return True

    def caixa_alta_em_volta(self, texto: str, inicio: int, fim: int) -> bool:
        """Os vizinhos (palavras de 2 letras ou mais, na mesma linha) estão em maiúsculas e não são siglas
        conhecidas: "VOU [IR] LÁ" sim; "Use [IA] no", "[ROI] e CAC", "O [ROI] é" não."""
        vizinhos = []
        antes = _PALAVRA_ANTES.search(texto, max(0, inicio - JANELA), inicio)
        if antes:
            vizinhos.append(antes.group(1))
        depois = _PALAVRA_DEPOIS.match(texto, fim)
        if depois:
            vizinhos.append(depois.group(1))
        if not vizinhos or any(not v.isupper() for v in vizinhos):
            return False
        return any(re.search(r"[AEIOUÁÉÍÓÚÂÊÔÃÕÀ]", v) and not (self.dicionario and self.dicionario.sigla_conhecida(v))
                   for v in vizinhos)

    # -- números --

    def numeros(self, texto: str) -> str:
        t = texto
        t = self.trocar(_CODIGO, t, lambda m, _t: m.group(1) + digitos(m.group(2)))
        t = self.trocar(_DISQUE, t, self.disque)
        t = self.trocar(re.compile(r"(?<![\w.,/])\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}(?!\d)"), t,
                        lambda m, _t: _grupos_de_digitos(m.group(0)))
        t = self.trocar(re.compile(r"(?<![\w.,/])\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)"), t,
                        lambda m, _t: _grupos_de_digitos(m.group(0)))
        t = self.trocar(re.compile(r"(?<![\w.,/-])\d{5}-\d{3}(?![\d-])"), t,
                        lambda m, _t: _grupos_de_digitos(m.group(0)))
        # 0800/0300/0500 em três grupos ("0800 777 1234", "0800-123-4567"): algarismo por algarismo, grupo a grupo
        t = self.trocar(re.compile(r"(?<![\w.,/-])(0[358]00)[-\s.]?(\d{3,4})[-\s.]?(\d{4})(?![\d-])"), t,
                        lambda m, _t: ", ".join(digitos(g, meia=True) for g in m.groups()))
        t = self.trocar(re.compile(
            r"(?<![\w.,/])(?:\+\s?(\d{2})\s?)?(?:\((\d{2})\)\s?|(\d{2})\s)(\d{4,5})[-\s]?(\d{4})(?![\d-])"), t,
            self.telefone)
        t = self.trocar(re.compile(r"(?<![\w.,/-])()()()(9\d{4})-(\d{4})(?![\d-])"), t, self.telefone)
        # "3.000+ unidades" -> "+3.000 unidades" -> "mais de três mil unidades"
        t = re.sub(rf"{_ANTES}({_NUM}(?:,\d+)?)\+(?![\w+])", r"+\1", t)
        # só colado: "+500 clientes"; com espaço é soma ("Kit + 2 brindes", "1 + 1"), lida no fim como "mais"
        t = self.trocar(re.compile(r"(?<![\w])(?<!\d\s)\+(?=\d)"), t, lambda m, _t: "mais de ")
        t = self.trocar(_DATA, t, self.data)
        t = self.trocar(_DATA_COM_PONTOS, t, self.data)
        t = self.trocar(_VERSAO, t, self.versao)
        t = self.trocar(_LISTA_COM_BARRA, t, self.lista_com_barra)
        t = self.trocar(_FRACAO, t, self.fracao)
        t = self.trocar(_INTERVALO_DE_HORAS, t, self.intervalo_de_horas)
        t = self.trocar(_HORA_MINUTO, t, self.hora_minuto)
        t = self.trocar(_MEIA_NOITE, t, lambda m, _t: {None: "", "das": "da ", "da": "da ", "as": "a "}.get(
            (m.group(1) or "").casefold() or None, "à ") + "meia-noite")
        t = self.trocar(_HORAS, t, self.horas)
        t = self.trocar(_ZERO_KM, t, lambda m, _t: "zero quilômetro")
        # "km 23" (marco da rodovia)
        t = self.trocar(re.compile(r"(?<![\w])(?<!\d\s)km\.?\s?(\d{1,4})(?![\w]|[.,]\d)"), t,
                        lambda m, _t: f"quilômetro {_numero(m.group(1))}")
        t = self.trocar(_FAIXA_DE_MOEDA, t, self.faixa_de_moeda)
        t = self.trocar(_MOEDA, t, self.moeda)
        t = self.trocar(_INTERVALO, t, self.intervalo)
        t = self.trocar(re.compile(r"(?<![\w.,/-])(\d{4})-(\d{4})(?![\d-])"), t,
                        lambda m, _t: f"{digitos(m.group(1), meia=True)}, {digitos(m.group(2), meia=True)}")
        t = self.trocar(re.compile(rf"{_ANTES}(-)?({_NUM})(?:,(\d+))?\s?%"), t,
                        lambda m, _t: ("menos " if m.group(1) else "") + _decimal(m.group(2), m.group(3))
                        + " por cento")
        t = self.trocar(re.compile(rf"{_MENOS}(?<![\w.,])(\d{{1,4}})\.?\s?([ºª]|°(?!\s?[CF]))"), t, self.ordinal)
        # "10 x 15 cm", "1920x1080"
        t = self.trocar(_DIMENSOES, t, self.dimensoes)
        t = self.trocar(re.compile(rf"{_ANTES}({_NUM})(?:,(\d+))?\s?[xX](?![\w])"), t, self.vezes)
        t = self.trocar(_ESCALA, t, self.escala)
        t = self.trocar(_UNIDADE, t, self.unidade)
        t = self.trocar(re.compile(r"(?<![\w.,])(\d{1,15})([A-Z]{1,3})(?![\w])"), t,
                        lambda m, _t: f"{_numero(m.group(1))} {soletrar(m.group(2))}")
        t = self.trocar(re.compile(r"(?<![\w.,])([A-Z]{1,3})(\d{1,15})(?![\w])"), t,
                        lambda m, _t: f"{soletrar(m.group(1))} {_numero(m.group(2))}")
        t = self.trocar(re.compile(r"(?<![\w.,])(\d{1,15})\.(\d{1,2})(?![\d]|\.\d)"), t,
                        lambda m, _t: _decimal(m.group(1), m.group(2), separador="ponto"))
        t = self.trocar(re.compile(r"(?:^|(?<=[\s(\[]))-(?=\d)", re.MULTILINE), t, lambda m, _t: "menos ")
        t = re.sub(r"(?<=[^\W\d_])-(?=\d)", " ", t)  # "COVID-19" -> "COVID 19"
        t = self.trocar(re.compile(rf"{_ANTES}({_NUM})(?:,(\d+))?{_DEPOIS}"), t, self.cardinal_solto)
        # sobra (algarismo grudado em letra minúscula, ex.: "covid19"; código com mais de 15 algarismos): lê assim mesmo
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
        if not (1 <= d <= 31 and 1 <= mm <= 12):
            return None
        if ano is None and len(mes) < 2 and not self.data_curta(m, texto):
            return None
        if ano is None:  # sem ano: só com contexto de data ("9/10 clientes", "nota 10/10" são frações)
            anterior = (self.palavra_anterior(texto, m.start()) or "").casefold()
            if anterior in _ANTES_DE_NOTA:
                return None
            if anterior not in _ANTES_DE_DATA and not _DEPOIS_DE_DATA.match(texto, m.end()):
                return None
        falado = f"{'primeiro' if d == 1 else cardinal(d)} de {_MESES[mm - 1]}"
        if ano:
            a = int(ano)
            if len(ano) == 2:
                a += 2000 if a < 70 else 1900
            falado += f" de {cardinal(a)}"
        return falado

    def data_curta(self, m: re.Match[str], texto: str) -> bool:
        """'5/3' é data só com contexto forte; 'Comprou 1/4 da pizza', 'até 1/3 do consumo' são frações."""
        d, mm = int(m.group(1)), int(m.group(2))
        prox = (self.proxima_palavra(texto, m.end()) or "").casefold()
        if prox in _PARTITIVO:
            return False
        if _DEPOIS_DE_DATA_FORTE.match(texto, m.end()):
            return True
        # par "de 1/4 a 30/4": vale se algum dos dois não parece fração própria (dia >= mês)
        par = _DATA_DO_PAR_DEPOIS.match(texto, m.end())
        if par and (self.proxima_palavra(texto, par.end()) or "").casefold() in _PARTITIVO:
            return False
        par = par or _DATA_DO_PAR_ANTES.search(texto, max(0, m.start() - 20), m.start())
        if par and 1 <= int(par.group(1)) <= 31 and 1 <= int(par.group(2)) <= 12 \
                and (d >= mm or int(par.group(1)) >= int(par.group(2))):
            return True
        anterior = (self.palavra_anterior(texto, m.start()) or "").casefold()
        if anterior in _ANTES_DE_DATA_FORTE or _A_PARTIR_DE.search(texto, max(0, m.start() - 20), m.start()):
            return True
        return anterior in _ANTES_DE_DATA_FRACA and (d, mm) not in _FRACOES

    def fracao(self, m: re.Match[str], texto: str) -> str:
        """'nota 10/10' -> 'dez de dez'; '9/10 clientes' -> 'nove em cada dez clientes'; '1/3' -> 'um terço';
        '24/7' -> 'vinte e quatro por sete'."""
        a, b = int(m.group(1)), int(m.group(2))
        if (self.palavra_anterior(texto, m.start()) or "").casefold() in _ANTES_DE_NOTA:
            return f"{_numero(m.group(1))} de {_numero(m.group(2))}"
        prox = self.proxima_palavra(texto, m.end())
        if 0 < a < b and prox and prox[0].isalpha() and prox.casefold() not in _PALAVRAS_DE_LIGACAO:
            fem = _eh_feminina(prox)
            return f"{_numero(m.group(1), fem)} em cada {_numero(m.group(2), fem)}"
        return _FRACOES.get((a, b)) or f"{_numero(m.group(1))} por {_numero(m.group(2))}"

    def versao(self, m: re.Match[str], _texto: str) -> str | None:
        """'3.1.4' -> 'três ponto um ponto quatro'; milhar ('1.200.300') fica para o cardinal."""
        if _MILHAR.fullmatch(m.group(0)):
            return None
        return " ponto ".join(_numero(p) for p in m.group(0).split("."))

    def lista_com_barra(self, m: re.Match[str], texto: str) -> str:
        """'30/60/90 dias' -> 'trinta, sessenta e noventa dias'."""
        fem = _eh_feminina(self.proxima_palavra(texto, m.end()))
        partes = [_numero(p, fem) for p in m.group(0).split("/")]
        return ", ".join(partes[:-1]) + " e " + partes[-1]

    def intervalo_de_horas(self, m: re.Match[str], texto: str) -> str | None:
        """'9h-18h' -> 'das nove às dezoito horas'; depois de 'das'/'de', sem repetir; 'entre' -> 'e'."""
        h1, m1a, m1b, h2, m2a, m2b = m.groups()
        ha, hb = int(h1), int(h2)
        mia, mib = int(m1a or m1b or 0), int(m2a or m2b or 0)
        if ha > 24 or hb > 24 or mia > 59 or mib > 59:
            return None

        def fala(h: int, mi: int) -> str:
            base = cardinal(h, feminino=True)
            return f"{base} e {cardinal(mi)}" if mi else base

        fim = fala(hb, mib) + ("" if mib else (" hora" if hb == 1 else " horas"))
        anterior = (self.palavra_anterior(texto, m.start()) or "").casefold()
        if anterior == "entre":
            return f"{fala(ha, mia)} e {fim}"
        meio = f"{fala(ha, mia)} {'à' if hb == 1 else 'às'} {fim}"
        if anterior in ("das", "da", "de", "desde"):
            return meio
        return f"{'da' if ha == 1 else 'das'} {meio}"

    def hora_minuto(self, m: re.Match[str], texto: str) -> str | None:
        """'às 19h30' -> 'dezenove e trinta' (horário); '1h30 de aula' -> 'uma hora e trinta' (duração)."""
        h, separador, mi = int(m.group(1)), m.group(2), int(m.group(3))
        if h > 24 or mi > 59:
            return None
        horas = f"{cardinal(h, feminino=True)} {'hora' if h in (0, 1) else 'horas'}"
        if mi == 0:
            return horas
        anterior = (self.palavra_anterior(texto, m.start()) or "").casefold()
        if separador != ":" and anterior not in _ANTES_DE_HORARIO:
            return f"{horas} e {cardinal(mi)}"
        return f"{cardinal(h, feminino=True)} e {cardinal(mi)}"

    def horas(self, m: re.Match[str], _texto: str) -> str:
        n = int(m.group(1))
        return f"{_numero(m.group(1), feminino=True)} {'hora' if n in (0, 1) else 'horas'}"

    def disque(self, m: re.Match[str], texto: str) -> str | None:
        """'Disque 1234' -> 'um dois três quatro'; 'Ligue 1000 vezes' fica para o cardinal (contagem)."""
        prox = self.proxima_palavra(texto, m.end())
        if prox and prox[:1].isalpha() and prox.islower() and prox.endswith("s"):
            return None
        return m.group(1) + digitos(m.group(2))

    def moeda(self, m: re.Match[str], texto: str) -> str:
        menos1, simbolo, menos2, inteiro, fracao_virgula, fracao_ponto, sufixo = m.groups()
        fracao = fracao_virgula or fracao_ponto  # "R$ 1.50": ponto com dois algarismos é decimal
        singular, plural, fem = _MOEDAS[simbolo]
        menos = "menos " if (menos1 or menos2) else ""
        if sufixo:
            falado = _com_escala(inteiro, fracao, sufixo, fem)
            return f"{menos}{_com_de(falado)} {plural}"
        reais = _valor(inteiro)
        if reais >= 10 ** 15:
            return f"{menos}{_numero(inteiro)} {plural}"
        if fracao and len(fracao) > 2:
            return f"{menos}{_decimal(inteiro, fracao)} {plural}"
        centavos = int(fracao.ljust(2, "0")) if fracao else 0
        partes = []
        if reais or not centavos:
            partes.append(f"{_com_de(cardinal(reais, fem))} {singular if reais == 1 else plural}")
        if centavos:
            partes.append(f"{cardinal(centavos)} {'centavo' if centavos == 1 else 'centavos'}")
        return menos + " e ".join(partes)

    def faixa_de_moeda(self, m: re.Match[str], texto: str) -> str | None:
        """'R$ 8 a 12 mil' -> 'oito a doze mil reais'; 'R$ 1,5 a 2 milhões' -> 'um milhão e meio a dois milhões de
        reais'; 'R$ 500 a 2 mil' -> 'quinhentos a dois mil reais'. Sem escala no fim fica para a regra de moeda."""
        simbolo, n1, f1, conector, simbolo2, n2, f2, sufixo = m.groups()
        if simbolo2 and simbolo2 != simbolo or _valor(n1) >= 10 ** 15 or _valor(n2) >= 10 ** 15:
            return None
        conector = conector.strip()
        anterior = (self.palavra_anterior(texto, m.start()) or "").casefold()
        if conector == "e" and anterior != "entre":
            return None  # "R$ 50 e 2 mil pontos" são duas coisas
        _singular, plural, fem = _MOEDAS[simbolo]
        fator = _ESCALA_SUFIXO[sufixo][2]
        fem_mil = fem and fator == 1000  # "duas a três mil libras", mas "dois a três milhões de libras"
        va, vb = Decimal(f"{_valor(n1)}.{f1 or 0}"), Decimal(f"{_valor(n2)}.{f2 or 0}")
        if va < vb:  # a escala vale para os dois: "8 a 12 mil"
            a = _com_escala(n1, f1, sufixo, fem_mil) if f1 else _numero(n1, fem_mil)
        elif not f1 and va < vb * fator:  # "500 a 2 mil": o primeiro já está por inteiro
            a = _numero(n1, fem)
        else:
            return None
        b = _com_de(_com_escala(n2, f2, sufixo, fem_mil))
        if conector in ("-", "–"):
            conector = "a"
            if anterior not in _PREPOSICOES:
                a = "de " + a
        return f"{a} {conector} {b} {plural}"

    def intervalo(self, m: re.Match[str], texto: str) -> str | None:
        a, b, unidade = m.groups()
        va, vb = int(a), int(b)
        if va >= vb:
            return None
        if len(a) == 4 and len(b) == 4 and not (1900 <= va <= 2100 and 1900 <= vb <= 2100):
            return None
        fem = _eh_feminina(self.proxima_palavra(texto, m.end()))
        anterior = (self.palavra_anterior(texto, m.start()) or "").casefold()
        fa, fb = _numero(a, fem), _numero(b, fem)
        sufixo = f" {_UNIDADES_MEDIDA[unidade][1]}" if unidade else ""  # "10-15 cm" -> "... centímetros"
        if anterior == "entre":
            return f"{fa} e {fb}{sufixo}"
        if anterior in _PREPOSICOES:  # "em 12-18 meses" -> "em doze a dezoito meses" (sem "em de")
            return f"{fa} a {fb}{sufixo}"
        return f"de {fa} a {fb}{sufixo}"

    def ordinal(self, m: re.Match[str], texto: str) -> str | None:
        """º/ª são ordinais; ° é ordinal antes de substantivo ("5° andar") e grau no resto ("30°", "-5°")."""
        negativo, n, marca = m.group(1), int(m.group(2)), m.group(3)
        if marca != "°":
            return ("menos " if negativo else "") + ordinal(n, feminino=marca == "ª")
        prox = self.proxima_palavra(texto, m.end())
        if not negativo and prox and prox.casefold() in _SUBSTANTIVOS_ORDINAIS:
            return ordinal(n, feminino=_eh_feminina(prox))
        if not negativo and n == 1 and prox and prox.casefold() == "de" \
                and _DE_MES.match(texto, m.end()):
            return "primeiro"  # "1° de maio"
        return f"{'menos ' if negativo else ''}{cardinal(n)} {'grau' if n == 1 else 'graus'}"

    def dimensoes(self, m: re.Match[str], _texto: str) -> str:
        a, fa, b, fb, unidade = m.groups()
        falado = f"{_decimal(a, fa)} por {_decimal(b, fb)}"
        if unidade:
            singular, plural = _UNIDADES_MEDIDA[unidade]
            falado += f" {singular if not fb and _valor(b) == 1 else plural}"
        return falado

    def vezes(self, m: re.Match[str], _texto: str) -> str:
        inteiro, fracao = m.group(1), m.group(2)
        if not fracao and _valor(inteiro) == 1:
            return "uma vez"
        return f"{_decimal(inteiro, fracao, feminino=True)} vezes"

    def escala(self, m: re.Match[str], texto: str) -> str:
        """'10 mi seguidores' -> 'dez milhões de seguidores'; '1,2 mi de seguidores' -> 'um milhão e duzentos mil
        seguidores' (o "de" escrito só fica quando o número fecha em milhão ou "e meio"); '50 mil m²' -> 'cinquenta
        mil metros quadrados'."""
        inteiro, fracao, sufixo, unidade, de = m.groups()
        if unidade:
            return f"{_com_de(_com_escala(inteiro, fracao, sufixo))} {_UNIDADES_MEDIDA[unidade][1]}" \
                + (" de" if de else "")
        prox = self.proxima_palavra(texto, m.end())  # depois do "de", se houver
        falado = _com_escala(inteiro, fracao, sufixo, _eh_feminina(prox))
        if _redondo(falado) and (de or prox and prox.casefold() not in _PALAVRAS_DE_LIGACAO):
            falado += " de"
        return falado

    def unidade(self, m: re.Match[str], _texto: str) -> str:
        negativo, inteiro, fracao, unidade = m.groups()
        singular, plural = _UNIDADES_MEDIDA[unidade]
        if unidade == "m" and not negativo and fracao and len(fracao) == 2 and _valor(inteiro) < 10:
            metros = _valor(inteiro)  # "1,65 m" -> "um metro e sessenta e cinco"
            return f"{cardinal(metros)} {singular if metros == 1 else plural} e {cardinal(int(fracao))}"
        if fracao == "5" and not negativo and unidade in _UNIDADES_E_MEIO:
            base = _valor(inteiro)  # "1,5 kg" -> "um quilo e meio"; "0,5 kg" -> "meio quilo"
            if base == 0:
                return f"meio {singular}"
            if base < 10 ** 15:
                return f"{cardinal(base)} {singular if base == 1 else plural} e meio"
        um = not fracao and _valor(inteiro) == 1
        return f"{'menos ' if negativo else ''}{_decimal(inteiro, fracao)} {singular if um else plural}"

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
        # "Rua XV de Novembro", "VII de Setembro": romano + de + mês é a data, cardinal
        t = self.trocar(re.compile(rf"(?<![\w])([IVXL]{{2,6}})(?=\s+de\s+(?i:{'|'.join(_MESES)})(?![\w]))"), t,
                        lambda m, _t: cardinal(n).capitalize() if (n := _romano(m.group(1))) else None)
        t = self.trocar(_ROMANO_DE_PESSOA, t, self.romano_de_pessoa)
        t = self.trocar(_ROMANO_DE_SUBSTANTIVO, t, self.romano_de_substantivo)
        t = self.trocar(re.compile(r"(?<![\w])([A-ZÀ-Ý]{2,})(s?)(?![\w])"), t, self.sigla)
        if self.gritando:  # "PARA O SUCESSO", "É A HORA": letra solta é palavra (a maiúscula da frase volta no fim)
            t = re.sub(r"(?<![\w])([AEOÀÁÉÓ])(?![\w])", lambda m: m.group(1).lower(), t)
        return t

    @staticmethod
    def romano_de_pessoa(m: re.Match[str], _texto: str) -> str | None:
        """'Dom Pedro II' -> 'segundo', 'Elizabeth II' -> 'segunda' (até X); 'Luís XIV' -> 'catorze'."""
        nome, romano = m.group(1), m.group(2)
        chave = nome.casefold()
        n = _romano(romano)
        if chave not in _NOMES_COM_ROMANO or not n:
            return None
        if n > 10:
            return f"{nome} {cardinal(n)}"
        return f"{nome} {ordinal(n, feminino=chave in _NOMES_FEMININOS_COM_ROMANO)}"

    @staticmethod
    def romano_de_substantivo(m: re.Match[str], _texto: str) -> str | None:
        """'Fase II' -> 'Fase dois', 'Nível I, II e III' -> 'um, dois e três'; logradouro com maiúscula ('Praça
        Quinze')."""
        nome, lista = m.group(1), m.group(2)
        chave = nome.casefold()
        if chave not in _SUBSTANTIVOS_COM_ROMANO:
            return None
        partes = re.split(r"(\s*,\s*|\s+(?i:e)\s+)", lista)
        saida = []
        for i, p in enumerate(partes):
            if i % 2:
                saida.append(", " if "," in p else " e ")
                continue
            n = _romano(p)
            if not n:
                return None
            falado = cardinal(n)
            saida.append(falado.capitalize() if chave in _LOGRADOUROS else falado)
        return f"{nome} {''.join(saida)}"

    def uf(self, m: re.Match[str], texto: str) -> str | None:
        """UF vira o estado só com contexto de lugar ("em SP", "Goiânia, GO", "SC e PR"); sem contexto, só as que
        não são palavra nem sigla comum (SP, RJ, MG...). "Pokémon GO", "assessoria de PR", "com AC" ficam siglas."""
        uf = m.group(1)
        antes = texto[max(0, m.start() - JANELA):m.start()]  # janela: sem custo quadrático
        contexto = (re.search(r"(?:^|[\s(])(?:em|no|na|nos|nas|para|pra|pro|até|ao|à)\s+(?:(?:o|a)\s+)?$", antes,
                              re.IGNORECASE) is not None
                    or re.search(r"[A-ZÀ-Ý][^\W\d_]*,\s*$", antes) is not None
                    or _LISTA_DE_UFS.search(antes) is not None)
        if uf in _UFS_AMBIGUAS:
            ok = contexto and re.search(r"[A-ZÀ-Ý][a-zà-ÿ]+,\s*$", antes) is not None \
                or (contexto and _FIM_DE_UF.match(texto, m.end()) is not None) \
                or (not self.gritando and _LISTA_DE_UFS_COM_LUGAR.search(antes) is not None)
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
        if not plural and token not in ("VI", "XI") and re.fullmatch(r"[IVX]+", token) and _romano(token):
            return None  # romano fora de contexto ("Rocky II"): não vira "ii"; na dúvida, fica
        inicio = self.inicio_de_frase(texto, m.start())
        if plural:  # "KPIs", "CEOs": a sigla no plural
            achado = self.dicionario.procurar(token) if self.dicionario is not None else None
            if achado is not None:
                return achado + "s"
            if not token.isascii() or not _soletrar_sigla(token):
                return None
            return soletrar(token) + "s"
        if len(token) == 2 and token.isascii() and re.search(r"[AEIOU]", token) and not self.gritando \
                and token.casefold() not in _SIGLAS_QUE_SAO_PALAVRAS \
                and not self.caixa_alta_em_volta(texto, m.start(), m.end()):
            # "O PE na estrada", "CE é o Ceará": com determinante antes ou "é" depois é sigla, soletrada
            anterior = (self.palavra_anterior(texto, m.start()) or "").casefold()
            prox = (self.proxima_palavra(texto, m.end()) or "").casefold()
            if anterior in _DETERMINANTES or prox == "é":
                return soletrar(token)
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
        t = re.sub(r"[ \t]*&[ \t]*", " e ", t)
        t = re.sub(r"[ \t]*\+[ \t]*", " mais ", t)
        t = re.sub(r"[ \t]*=[ \t]*", " igual a ", t)
        t = re.sub(r"[ \t]*%", " por cento", t)
        t = re.sub(r"~[ \t]*", "cerca de ", t)
        t = re.sub(r"[ \t]+[—–-][ \t]+|[ \t]*—[ \t]*", ", ", t)
        t = re.sub(r"[ \t]*\|[ \t]*", ", ", t)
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
    """Sigla em maiúsculas desconhecida: soletra se não tem vogal ou se não dá para ler como palavra, em qualquer
    tamanho ("BNDES" soletra; "SEBRAE", "ANVISA" leem). Com 5 letras ou mais, aceita uma consoante qualquer no fim
    ("FIESP", "UNICEF" leem como palavra)."""
    s = sigla.lower()
    if not re.search(r"[aeiouy]", s):
        return True
    if _PRONUNCIAVEL.fullmatch(s):
        return False
    return not (len(s) >= 5 and _PRONUNCIAVEL.fullmatch(s[:-1]) and s[-1] not in "aeiouy")


def _dia(abreviado: str) -> str:
    """'seg' -> 'segunda', 'SÁB' -> 'sábado'."""
    return _DIAS_DA_SEMANA[abreviado.casefold()]


def _nome_proprio(palavra: str | None) -> bool:
    """'Campinas', 'Expo': maiúscula inicial e alguma minúscula depois (não 'AC', não 'assessoria')."""
    return bool(palavra) and palavra[0].isupper() and any(c.islower() for c in palavra[1:])


def _gritando(texto: str, dicionario: Dicionario | None = None) -> bool:
    """O texto está quase todo em maiúsculas (aí maiúscula não indica sigla)."""
    # palavras de 2 letras e siglas conhecidas não contam: "De SP, RJ e MG", "ROI e CAC importam" não são gritados
    palavras = [p for p in re.findall(r"[^\W\d_]{3,}", texto)
                if dicionario is None or not dicionario.sigla_conhecida(p)]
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


def _redondo(falado: str) -> bool:
    """Termina em milhão/bilhão ou em "e meio": pede "de" antes do substantivo ("um milhão e meio de reais")."""
    return re.search(r"(?:lh(?:ão|ões)|meio)$", falado) is not None


def _com_de(falado: str) -> str:
    """'um milhão' + reais -> 'um milhão de' (redondo em milhão/bilhão leva 'de')."""
    return falado + " de" if _redondo(falado) else falado


def _com_escala(inteiro: str, fracao: str | None, sufixo: str, feminino: bool = False) -> str:
    """Número com escala ("mil", "mi", "bi"), igual na moeda e fora dela: '1,5' mi -> 'um milhão e meio';
    '1,2' mi -> 'um milhão e duzentos mil'; '1,2' bi -> 'um bilhão e duzentos milhões'; '2,5' mil -> 'dois mil e
    quinhentos'. Valor que não fecha em inteiro cai na leitura com vírgula."""
    singular, plural, fator = _ESCALA_SUFIXO[sufixo]
    base = _valor(inteiro)
    if base >= 10 ** 15:
        return f"{_numero(inteiro)} {plural}"
    if fracao and fator >= 10 ** 6 and Decimal("0." + fracao) == Decimal("0.5"):
        return f"meio {singular}" if base == 0 else f"{cardinal(base)} {singular if base == 1 else plural} e meio"
    valor = Decimal(f"{base}.{fracao or '0'}") * fator
    if valor == valor.to_integral_value() and valor < 10 ** 15:
        return cardinal(int(valor), feminino)
    return f"{_decimal(inteiro, fracao)} {singular if base == 1 and not fracao else plural}"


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
    """No início da frase, maiúscula; no meio, só nome com inicial maiúscula e o resto minúsculo ("Google", "SaaS",
    "Sr."). Sigla ("ONGs"), "Wi-Fi" e o resto ficam em minúsculas no meio da frase (a voz não lê caixa; a saída fica limpa)."""
    if not falado:
        return falado
    if original[:1].isupper() and (inicio or original[1:2].islower() and "-" not in original):
        return falado[0].upper() + falado[1:]
    return falado


_PALAVRAS_DE_NUMERO = sorted({p for p in _UNIDADES + _DEZENAS + _CENTENAS if p}
                              | {"cem", "mil", "milhão", "milhões", "bilhão", "bilhões", "trilhão", "trilhões"},
                              key=len, reverse=True)  # sem "meia"/"meio": "meio-dia", "meia-noite" ficam
_NUMERO_POR_EXTENSO = "|".join(_PALAVRAS_DE_NUMERO)
_RESIDUOS = [
    # caractere invisível ou marcador interno que sobrou
    (re.compile("[\u00ad\u200b-\u200d\u2060\ufeff\ue000-\uf8ff]"), "", "caractere invisível"),
    (re.compile(r"[ \t]*\+[ \t]*"), " ", "+"),
    # hífen grudado num número por extenso ("um-um", "zero-cento", "lote-cinco")
    (re.compile(rf"(?<=[^\W\d_])-(?=(?:{_NUMERO_POR_EXTENSO})(?![\w]))"), " ", "-"),
    # hífen solto no começo ou no fim da palavra ("pré- e pós-venda", "-algo")
    (re.compile(r"(?<=[^\W\d_])-(?![\w])|(?<![\w-])-(?=[^\W\d_])"), " ", "-"),
]


def _sem_residuos(texto: str) -> tuple[str, list[str]]:
    """Última varredura: o que não devia chegar à voz (hífen solto ou grudado em número, "+", invisíveis) sai do
    texto falado e vira aviso, em vez de a voz ler "hífen" ou engasgar."""
    contagem: dict[str, int] = {}

    def tirar(troca: str, nome: str) -> Callable[[re.Match[str]], str]:
        def funcao(_m: re.Match[str]) -> str:
            contagem[nome] = contagem.get(nome, 0) + 1
            return troca
        return funcao

    # "um-um-um": hífen depois de número por extenso (o regex do outro lado não pega a sequência toda)
    texto = re.sub(rf"(?<![^\W\d_])((?:{_NUMERO_POR_EXTENSO}))-(?=[^\W\d_])",
                   lambda m: tirar(m.group(1) + " ", "-")(m), texto)
    for padrao, troca, nome in _RESIDUOS:
        texto = padrao.sub(tirar(troca, nome), texto)
    avisos = [f'sobra "{nome}" tirada do texto falado ({n}x); confira o roteiro' for nome, n in contagem.items()]
    return texto, avisos


_ABREVIACOES = {"ex", "nº", "n°", "n", "sr", "sra", "srta", "dr", "dra", "prof", "profa", "av", "tel", "obs", "pág",
                "p", "vol", "cap", "art", "aprox", "cia", "ltda", "km", "min", "seg", "máx", "mín", "dept", "depto"}
# a palavra antes do ponto começa numa fronteira: sem isso o regex recomeça em cada letra (quadrático em "aaaa...")
_COMECO_DE_FRASE = re.compile(r"(^|(?<![^\W\d_])([^\W\d_]*)([.!?…])\s+)([a-zà-ÿ])")


def _maiuscula_no_comeco(m: re.Match[str]) -> str:
    """Maiúscula no começo da frase, mas não depois do ponto de abreviação ("Meu ex. disse", "Nº. 45")."""
    if m.group(3) == "." and m.group(2).casefold() in _ABREVIACOES:
        return m.group(0)
    return m.group(1) + m.group(4).upper()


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
        linha = _COMECO_DE_FRASE.sub(_maiuscula_no_comeco, linha)
        linhas.append(linha)
    texto = "\n".join(linhas)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


def normalizar(texto: str, dicionario: Dicionario | None = None) -> Falado:
    """Texto escrito -> texto falado + lista curta do que foi trocado (termo -> falado)."""
    return _Normalizador(dicionario).normalizar(texto)


__all__: list[Any] = ["Falado", "cardinal", "digitos", "normalizar", "ordinal", "soletrar", "UFS", "LETRAS"]
