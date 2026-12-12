"""Reserva do envio: baixar um arquivo de um link https público (Drive, WeTransfer…) sem abrir porta para SSRF.

Só https na 443, sem usuário/senha na URL. Antes de cada salto, todo IP do DNS precisa ser público; redirecionamentos
são seguidos à mão (até 5) e conferidos do mesmo jeito; e o IP de verdade da conexão é conferido antes de ler o corpo
(fecha o DNS rebinding). Limite de bytes e de tempo; em qualquer falha o arquivo parcial é apagado.
"""
from __future__ import annotations

import hashlib
import ipaddress
import socket
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from .erros import ApiErro

MAX_REDIRECIONAMENTOS = 5
# NAT64 (o IPv4 vai dentro do IPv6: 64:ff9b::10.0.0.5 chega na rede interna) — o is_global do Python deixa passar
PROIBIDAS = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def _proibida(mensagem: str) -> ApiErro:
    return ApiErro(400, "URL_PROIBIDA", mensagem)


def ip_publico(ip: str) -> bool:
    try:
        endereco = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if any(endereco in rede for rede in PROIBIDAS if rede.version == endereco.version):
        return False
    return endereco.is_global and not endereco.is_multicast


def conferir_host(host: str, resolver: Callable = socket.getaddrinfo) -> None:
    try:
        infos = resolver(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        raise _proibida(f"não consegui resolver {host}") from None
    ips = {info[4][0] for info in infos}
    if not ips or not all(ip_publico(ip) for ip in ips):
        raise _proibida(f"{host} aponta para endereço interno")


def endereco_do_par(resposta: httpx.Response) -> str | None:
    rede = resposta.extensions.get("network_stream")
    if rede is None:
        return None
    par = rede.get_extra_info("server_addr")
    return par[0] if par else None


def _conferir_url(url: str, resolver: Callable) -> httpx.URL:
    try:
        u = httpx.URL(url)
    except (httpx.InvalidURL, TypeError):
        raise _proibida("URL inválida") from None
    if u.scheme != "https" or not u.host or u.port not in (None, 443) or u.userinfo:
        raise _proibida("só https na porta 443, sem usuário/senha na URL")
    conferir_host(u.host, resolver)
    return u


def baixar(url: str, destino: Path, limite_bytes: int, cliente: httpx.Client, *,
           resolver: Callable = socket.getaddrinfo, exigir_par: bool = True, max_s: float = 1800.0,
           relogio: Callable[[], float] = time.monotonic, conferir: Callable[[int], None] | None = None,
           conferir_a_cada: int = 64 * 1024 * 1024) -> tuple[int, str]:
    """Baixa para `destino`; devolve (bytes, sha256). `conferir(total)` (ex.: o disco) roda a cada `conferir_a_cada` bytes."""
    inicio = relogio()  # o prazo conta desde o 1º salto

    def no_prazo() -> None:
        if relogio() - inicio > max_s:
            raise ApiErro(408, "DOWNLOAD_LENTO", f"o download passou de {int(max_s)} s")
    try:
        for _ in range(MAX_REDIRECIONAMENTOS + 1):
            no_prazo()
            u = _conferir_url(url, resolver)
            # identity: o limite conta os bytes que chegam (sem bomba de descompressão)
            with cliente.stream("GET", u, follow_redirects=False, headers={"Accept-Encoding": "identity"}) as r:
                par = endereco_do_par(r)
                if (par is None and exigir_par) or (par is not None and not ip_publico(par)):
                    raise _proibida("a conexão foi para um endereço interno")
                if r.is_redirect:
                    url = str(u.join(r.headers.get("location", "")))
                    continue
                if r.status_code != 200:
                    raise ApiErro(400, "DOWNLOAD_FALHOU", f"o link respondeu HTTP {r.status_code}")
                declarado = r.headers.get("content-length", "")
                if declarado.isdigit() and int(declarado) > limite_bytes:
                    raise ApiErro(413, "GRANDE_DEMAIS", f"o arquivo passa de {limite_bytes} bytes")
                h = hashlib.sha256()
                total = 0
                proxima = conferir_a_cada
                with destino.open("wb") as saida:
                    # sem chunk_size: cada leitura volta assim que chega (1 MB juntaria gotas sem conferir o prazo);
                    # cada leitura espera no máximo o timeout de leitura do cliente
                    for pedaco in r.iter_bytes():
                        no_prazo()
                        total += len(pedaco)
                        if total > limite_bytes:
                            raise ApiErro(413, "GRANDE_DEMAIS", f"o arquivo passa de {limite_bytes} bytes")
                        if conferir is not None and total >= proxima:
                            conferir(total)
                            proxima = total + conferir_a_cada
                        h.update(pedaco)
                        saida.write(pedaco)
                return total, h.hexdigest()
        raise _proibida(f"mais de {MAX_REDIRECIONAMENTOS} redirecionamentos")
    except httpx.HTTPError as erro:
        destino.unlink(missing_ok=True)
        raise ApiErro(400, "DOWNLOAD_FALHOU", f"falha ao baixar ({type(erro).__name__})") from None
    except BaseException:
        destino.unlink(missing_ok=True)
        raise
