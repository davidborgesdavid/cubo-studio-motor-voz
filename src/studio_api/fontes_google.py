"""Fontes do Google Fonts para a marca (cadastro pelo MCP, 10/12). Só fontes livres: a licença é conferida no
repositório google/fonts (ofl/<pasta>/METADATA.pb = OFL; apache/<pasta>/METADATA.pb = Apache-2.0; o resto, ex. ufl/,
é recusado). Cada face (peso × estilo que os motores usam) é pedida à parte no css2 (peso que a família não tem = HTTP
400 = pulado) e só o .woff2 do bloco "/* latin */" vale, de um host da lista fechada. O download do .woff2 é um envio
`trazer` comum (o app chama), com as proteções de rede do trazer e o videos-receber do motor."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from urllib.parse import quote, urlsplit

from .erros import ApiErro

HOSTS = frozenset({"fonts.googleapis.com", "fonts.gstatic.com", "raw.githubusercontent.com"})
FAMILIA = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ]{0,59}$")
# os pesos/estilos que o CSS dos motores usa (PESOS_CSS, título contraste, subtítulo editorial)
FACES = ((400, "normal"), (500, "normal"), (600, "normal"), (700, "normal"), (800, "normal"), (500, "italic"))
LIMITE_CSS = 64 * 1024
LIMITE_METADATA = 64 * 1024
LIMITE_WOFF2 = 2 * 1024 * 1024  # cada .woff2 latino tem dezenas de KB; 2 MB é folga larga
# o css2 só responde woff2 para navegador moderno
UA_WOFF2 = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0 Safari/537.36")
BLOCO_LATIN = re.compile(r"/\*\s*latin\s*\*/\s*@font-face\s*\{([^}]*)\}", re.IGNORECASE)
URL = re.compile(r"url\((https://[^)\s'\"]+\.woff2)\)")

BaixarTexto = Callable[..., bytes]


def slug(familia: str) -> str:
    """O mesmo slug do motor (pipeline/lib/marca.js): minúsculas, sem acento, não alfanumérico vira hífen."""
    s = unicodedata.normalize("NFD", familia.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def conferir_familia(familia: str) -> str:
    if not isinstance(familia, str) or not FAMILIA.fullmatch(familia.strip()):
        raise ApiErro(400, "ENTRADA_INVALIDA", "família: letras, números e espaço (ex.: \"Source Sans 3\")")
    return familia.strip()


def licenca(baixar_texto: BaixarTexto, familia: str) -> str:
    pasta = re.sub(r"[^a-z0-9]", "", familia.lower())
    for dir_, nome in (("ofl", "OFL"), ("apache", "Apache-2.0")):
        url = f"https://raw.githubusercontent.com/google/fonts/main/{dir_}/{pasta}/METADATA.pb"
        try:
            meta = baixar_texto(url, LIMITE_METADATA).decode("utf-8", "replace")
        except ApiErro as erro:
            if erro.codigo == "DOWNLOAD_FALHOU":
                continue
            raise
        if f'name: "{familia}"' in meta:
            return nome
    raise ApiErro(400, "FONTE_NAO_LIVRE", f"\"{familia}\" não está no Google Fonts com licença OFL ou Apache — "
                                          "confira o nome exato ou use a fonte própria do cliente (enviar_arquivo tipo marca)")


def url_css(familia: str, peso: int, estilo: str) -> str:
    return (f"https://fonts.googleapis.com/css2?family={quote(familia).replace('%20', '+')}"
            f":ital,wght@{1 if estilo == 'italic' else 0},{peso}&display=swap")


def woff2_latino(css: str) -> str | None:
    m = BLOCO_LATIN.search(css)
    u = URL.search(m.group(1)) if m else None
    return u.group(1) if u and urlsplit(u.group(1)).hostname in HOSTS else None


def faces(baixar_texto: BaixarTexto, familia: str) -> list[dict]:
    """[{peso, estilo, url (do .woff2), arquivo (<slug>-latin-<peso>-<estilo>.woff2)}] — só as que existem."""
    achadas = []
    for peso, estilo in FACES:
        try:
            css = baixar_texto(url_css(familia, peso, estilo), LIMITE_CSS, ua=UA_WOFF2).decode("utf-8", "replace")
        except ApiErro as erro:
            if erro.codigo == "DOWNLOAD_FALHOU":  # peso/estilo que a família não tem
                continue
            raise
        u = woff2_latino(css)
        if u:
            achadas.append({"peso": peso, "estilo": estilo, "url": u,
                            "arquivo": f"{slug(familia)}-latin-{peso}-{estilo}.woff2"})
    return achadas
