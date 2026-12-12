"""Escrita protegida do painel (quadro e apagar): origem do clique, formulário pequeno e token CSRF."""
from __future__ import annotations

import hashlib
import hmac
import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

from fastapi import Request

CORPO_MAX = 8 * 1024  # formulários do painel: poucos campos curtos


class LimiteTentativas:
    """Senha errada no painel/Studio: `maximo` erros em `janela_s` do mesmo IP bloqueiam esse IP por `bloqueio_s`.

    Em memória (um reinício zera) e seguro entre threads (as rotas síncronas rodam no threadpool). No máximo
    `max_ips` IPs em cada tabela; o despejo é O(1) amortizado: `_falhas` fica em ordem do último erro (o mais antigo
    na frente) e `_bloqueado_ate`, em ordem de vencimento (o bloqueio tem duração fixa: quem bloqueou antes libera
    antes), então esquecer quem venceu e despejar o mais antigo só olham a frente."""

    def __init__(self, maximo: int = 10, janela_s: float = 600, bloqueio_s: float = 900,
                 relogio: Callable[[], float] = time.monotonic, max_ips: int = 10_000):
        self.maximo, self.janela_s, self.bloqueio_s, self.max_ips = maximo, janela_s, bloqueio_s, max_ips
        self._relogio = relogio
        self._trava = threading.Lock()
        self._falhas: OrderedDict[str, deque[float]] = OrderedDict()
        self._bloqueado_ate: OrderedDict[str, float] = OrderedDict()

    def bloqueado(self, ip: str) -> int:
        """Segundos que faltam para o IP poder tentar de novo (0 = livre)."""
        with self._trava:
            ate = self._bloqueado_ate.get(ip)
            if ate is None:
                return 0
            falta = ate - self._relogio()
            if falta <= 0:
                del self._bloqueado_ate[ip]
                return 0
            return math.ceil(falta)

    def falhou(self, ip: str) -> None:
        with self._trava:
            agora = self._relogio()
            self._esquecer(agora)  # só a frente das tabelas: quem saiu da janela / quem já liberou
            if ip not in self._falhas:
                while len(self._falhas) >= self.max_ips:  # cheio (todos na janela): sai quem errou há mais tempo
                    self._falhas.popitem(last=False)
            falhas = self._falhas.setdefault(ip, deque())
            self._falhas.move_to_end(ip)  # errou agora: vai para o fim da ordem
            falhas.append(agora)
            while falhas and agora - falhas[0] > self.janela_s:
                falhas.popleft()
            if len(falhas) >= self.maximo:
                del self._falhas[ip]
                self._bloqueado_ate.pop(ip, None)
                while len(self._bloqueado_ate) >= self.max_ips:  # cheio: sai o que libera primeiro (a frente)
                    self._bloqueado_ate.popitem(last=False)
                self._bloqueado_ate[ip] = agora + self.bloqueio_s  # vence por último: fim da ordem

    def acertou(self, ip: str) -> None:
        with self._trava:
            self._falhas.pop(ip, None)

    def _esquecer(self, agora: float) -> None:
        """Tira da frente quem já saiu da janela e os bloqueios vencidos (as duas tabelas estão em ordem)."""
        while self._falhas:
            ip, falhas = next(iter(self._falhas.items()))
            if falhas and agora - falhas[-1] <= self.janela_s:
                break
            del self._falhas[ip]
        while self._bloqueado_ate:
            ip, ate = next(iter(self._bloqueado_ate.items()))
            if ate > agora:
                break
            del self._bloqueado_ate[ip]


def ip_do_pedido(request: Request) -> str:
    """Quem chega pelo túnel: o IP que a Cloudflare informa; por dentro, o IP do par.

    Confiança no `cf-connecting-ip`: só é verdade quando o pedido veio pelo túnel (o cloudflared o põe e a
    Cloudflare descarta o que o cliente mandou). A central não tem porta pública: só chegam o cloudflared e quem já
    está na rede interna (Tailscale / rede do compose). Quem está por dentro pode forjar o cabeçalho e trocar de
    "IP" a cada tentativa, escapando do limite de senha — aceito: é gente da rede confiável. Conferir o par (só
    confiar no cabeçalho vindo do cloudflared) não é simples aqui: o IP do contêiner do cloudflared muda a cada
    subida na rede do compose e o uvicorn não o conhece. Se a central ganhar porta pública, isso precisa mudar."""
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "") or "?"


def mesma_origem(request: Request) -> bool:
    """Sec-Fetch-Site e Origin, quando o navegador manda, têm de dizer que o clique veio do próprio painel."""
    site = request.headers.get("sec-fetch-site")
    if site is not None and site != "same-origin":
        return False
    origem = request.headers.get("origin")
    if origem is not None:
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        if origem == "null" or urlsplit(origem).netloc.lower() != host.split(",")[0].strip().lower():
            return False
    return True


class FormularioRecusado(Exception):
    def __init__(self, status: int, mensagem: str):
        super().__init__(mensagem)
        self.status = status
        self.mensagem = mensagem


async def ler_formulario(request: Request, token_csrf: str, maximo: int = CORPO_MAX) -> dict[str, str]:
    """Confere origem, tipo, tamanho e CSRF; devolve os campos (o primeiro valor de cada). Recusa = FormularioRecusado."""
    if not mesma_origem(request):
        raise FormularioRecusado(403, "pedido de outra origem")
    if not request.headers.get("content-type", "").startswith("application/x-www-form-urlencoded"):
        raise FormularioRecusado(415, "formulário inválido")
    corpo = b""
    async for pedaco in request.stream():
        corpo += pedaco
        if len(corpo) > maximo:
            raise FormularioRecusado(413, "formulário grande demais")
    campos = {k: v[0] for k, v in parse_qs(corpo.decode("utf-8", "replace"), keep_blank_values=True).items()}
    if not hmac.compare_digest(campos.get("csrf", "").encode(), token_csrf.encode()):
        raise FormularioRecusado(403, "a página expirou; recarregue e tente de novo")
    return campos


def conferir_binario(request: Request, token_csrf: str, maximo: int) -> None:
    """Envio de arquivo pela tela (corpo binário, não formulário): mesma origem, X-Painel: fetch, CSRF no
    cabeçalho X-CSRF e tamanho declarado dentro do limite (o corpo é conferido de novo ao gravar)."""
    if not mesma_origem(request):
        raise FormularioRecusado(403, "pedido de outra origem")
    if request.headers.get("x-painel") != "fetch":
        raise FormularioRecusado(400, "envio só pela tela do laboratório")
    if not hmac.compare_digest(request.headers.get("x-csrf", "").encode(), token_csrf.encode()):
        raise FormularioRecusado(403, "a página expirou; recarregue e tente de novo")
    declarado = request.headers.get("content-length", "")
    if declarado.isdigit() and int(declarado) > maximo:
        raise FormularioRecusado(413, "arquivo grande demais")


def gerar_csrf(chave: bytes, senha_sha256: str | None) -> str:
    """Token contra clique forjado, amarrado à senha do painel (outra senha = outro token)."""
    return hmac.new(chave, b"painel-csrf:" + (senha_sha256 or "").lower().encode(), hashlib.sha256).hexdigest()
