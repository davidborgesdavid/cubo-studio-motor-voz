"""Envio de arquivos grandes em partes (MCP → central) e a reserva por URL. Pasta: trabalho/envios/<id>/.

envio.json (estado: aberto → juntando → juntado → recebendo → concluido | erro; pela URL: baixando → …), partes/<n>
(cada uma com exatamente PARTE_BYTES, a última menor) e arquivo (as partes juntas). O envio_id (192 bits, aleatório) é
a credencial das partes; o resultado só sai para o token que criou (`quem`). Quem põe o arquivo no lugar é o motor
(videos-receber): a central nunca escreve em clientes/ nem em brutos/.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import secrets
import shutil
import threading
import unicodedata
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from starlette.concurrency import run_in_threadpool

from .arquivos import escrever_json, ler_json
from .erros import ApiErro

log = logging.getLogger("studio_api.envios")
ID_ENVIO = re.compile(r"^[A-Za-z0-9_-]{32}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
TIPOS = ("bruto", "material", "marca")
ESCRITA_BYTES = 1024 * 1024  # a parte chega em gotas de ~64 KB: junta 1 MB por escrita
PARTE_BYTES = 50 * 1024 * 1024  # abaixo dos 100 MB por pedido do túnel Cloudflare
LIMITE = {"bruto": 4 * 1024**3, "material": 4 * 1024**3, "marca": 50 * 1024**2}
VALIDADE = timedelta(hours=1)    # sem parte nova por 1 h = expirado (renova a cada parte)
ABANDONO = timedelta(hours=2)    # aberto/erro/concluído com mais de 2 h: apagado
ESQUECIDO = timedelta(hours=24)  # qualquer estado: apagado
DISCO_MAX = 0.85
ABERTOS_MAX = 2
ABERTOS = frozenset({"aberto", "baixando", "juntando", "juntado", "recebendo"})
# extensões aceitas por tipo (a final sai do CONTEÚDO, nunca do nome)
EXTENSOES = {"bruto": {"mp4", "mov", "m4a", "wav"},
             "material": {"mp4", "mov", "mp3", "m4a", "wav", "png", "jpg", "webp"},
             "marca": {"png", "svg", "otf", "ttf", "woff2"}}
CAMPOS_PUBLICOS = ("id", "cliente", "nome", "tipo", "estado", "tamanho", "partes", "parte_bytes", "expira_em",
                   "job_id", "nome_final", "destino", "reaproveitado", "erro", "aviso")


def disco(pasta: Path) -> tuple[int, int]:
    """(total, usado) em bytes do disco da pasta, como o df conta: total = usado + livre (sem os blocos que o ext4
    reserva para o root, que ninguém do estúdio pode usar)."""
    uso = shutil.disk_usage(pasta)
    return uso.used + uso.free, uso.used


def slug(nome: str) -> str:
    """Nome do arquivo → base segura (minúsculas, números e hífen), sem a extensão."""
    base = nome.rsplit(".", 1)[0] if "." in nome else nome
    s = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:80].strip("-")
    if not s:
        raise ApiErro(400, "ENTRADA_INVALIDA", f"nome sem letras ou números: {nome!r}")
    return s


def tipo_pelo_conteudo(cabeca: bytes) -> str | None:
    """Extensão pela assinatura dos primeiros bytes (4 KB bastam). None = nada que o estúdio aceite."""
    if len(cabeca) >= 12 and cabeca[4:8] == b"ftyp":
        marca = cabeca[8:12]
        if marca == b"qt  ":
            return "mov"
        if marca in (b"M4A ", b"M4B "):
            return "m4a"
        return "mp4"
    if cabeca[:4] == b"RIFF" and cabeca[8:12] == b"WAVE":
        return "wav"
    if cabeca[:4] == b"RIFF" and cabeca[8:12] == b"WEBP":
        return "webp"
    if cabeca[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if cabeca[:3] == b"\xff\xd8\xff":
        return "jpg"
    if cabeca[:3] == b"ID3" or (len(cabeca) > 1 and cabeca[0] == 0xFF and cabeca[1] & 0xE0 == 0xE0):
        return "mp3"
    if cabeca[:4] == b"wOF2":
        return "woff2"
    if cabeca[:4] == b"OTTO":
        return "otf"
    if cabeca[:4] in (b"\x00\x01\x00\x00", b"true"):
        return "ttf"
    texto = cabeca.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if (texto.startswith(b"<?xml") or texto.startswith(b"<svg")) and b"<svg" in texto:
        return "svg"
    return None


def parece_html(cabeca: bytes) -> bool:
    texto = cabeca.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return texto.startswith((b"<!doctype html", b"<html", b"<head", b"<body"))


SVG_ENCODING = re.compile(r"""<\?xml[^>]*\bencoding\s*=\s*["'](?!utf-8["'])""", re.IGNORECASE)
SVG_PROIBIDO = [
    (re.compile(r"<script|<foreignobject|\bon[a-z]+\s*=|javascript:", re.IGNORECASE),
     "script, evento (on…=) ou javascript:"),
    (re.compile(r"&#|<!entity|<!doctype", re.IGNORECASE), "referência numérica (&#) ou entidade declarada"),
    (re.compile(r"&(?!(?:amp|lt|gt|quot|apos);)", re.IGNORECASE), "entidade fora das 5 do XML"),
    (re.compile(r"""\bhref\s*=(?!\s*["']#)""", re.IGNORECASE), "href que não aponta para dentro do SVG (#…)"),
    (re.compile(r"data:", re.IGNORECASE), "data:"),
    (re.compile(r"<(?:set|animate[a-z]*)\b[^>]*(?:\bon[a-z]+|href)", re.IGNORECASE),
     "animação que troca href ou evento"),
]


def conferir_svg(arquivo: Path) -> None:
    """Marca em SVG entra no vídeo e no painel: só desenho, sem nada que rode, busque fora ou se esconda."""
    try:
        texto = arquivo.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ApiErro(400, "TIPO_INVALIDO", "SVG precisa estar em UTF-8") from None
    if SVG_ENCODING.search(texto):
        raise ApiErro(400, "TIPO_INVALIDO", "SVG precisa estar em UTF-8")
    for padrao, motivo in SVG_PROIBIDO:
        if padrao.search(texto):
            raise ApiErro(400, "TIPO_INVALIDO", f"SVG com {motivo} não entra na marca")


class Envios:
    def __init__(self, raiz: Path, relogio: Callable[[], datetime]):
        self.base = raiz / "trabalho" / "envios"
        self.relogio = relogio
        self._trava = threading.Lock()  # contar abertos + criar (e iniciar a conclusão) sem outro pedido no meio

    @staticmethod
    def _nao_encontrado() -> ApiErro:
        return ApiErro(404, "NAO_ENCONTRADO", "envio não encontrado")

    def pasta(self, envio_id: str) -> Path:
        if not isinstance(envio_id, str) or not ID_ENVIO.fullmatch(envio_id):
            raise self._nao_encontrado()
        return self.base / envio_id

    def bruto(self, envio_id: str) -> dict[str, Any]:
        """O registro inteiro (sem conferir o dono): só para a própria central."""
        try:
            return ler_json(self.pasta(envio_id) / "envio.json")
        except FileNotFoundError:
            raise self._nao_encontrado() from None

    def marcar(self, envio_id: str, **campos: Any) -> dict[str, Any]:
        envio = self.bruto(envio_id)
        if campos.get("estado") in ("concluido", "erro") and "fim_em" not in campos:
            campos["fim_em"] = self.relogio().isoformat()  # a limpeza conta as 2 h desde o fim, não da criação
        envio.update(campos)
        escrever_json(self.pasta(envio_id) / "envio.json", envio)
        return envio

    def todos(self) -> list[dict[str, Any]]:
        if not self.base.is_dir():
            return []
        saida = []
        for pasta in sorted(self.base.iterdir()):
            if ID_ENVIO.fullmatch(pasta.name) and (pasta / "envio.json").is_file():
                try:
                    saida.append(ler_json(pasta / "envio.json"))
                except (OSError, ValueError):
                    continue
        return saida

    def _expirado(self, envio: dict[str, Any]) -> bool:
        return datetime.fromisoformat(envio["expira_em"]) < self.relogio()

    def abertos(self, quem: str) -> int:
        return sum(1 for e in self.todos() if e.get("quem") == quem and e.get("estado") in ABERTOS
                   and not (e.get("estado") == "aberto" and self._expirado(e)))

    def criar(self, quem: str, cliente: str, nome: str, tipo: str, tamanho: int | None = None,
              sha256: str | None = None, *, origem: str = "envio", url: str | None = None) -> dict[str, Any]:
        if tipo not in TIPOS:
            raise ApiErro(400, "ENTRADA_INVALIDA", f"tipo inválido: {tipo!r} (use {', '.join(TIPOS)})")
        if origem == "envio":
            if not isinstance(tamanho, int) or tamanho <= 0:
                raise ApiErro(400, "ENTRADA_INVALIDA", "tamanho em bytes (> 0)")
            if tamanho > LIMITE[tipo]:
                raise ApiErro(413, "GRANDE_DEMAIS", f"{tipo} vai até {LIMITE[tipo]} bytes",
                              {"limite_bytes": LIMITE[tipo]})
            if not isinstance(sha256, str) or not SHA256.fullmatch(sha256):
                raise ApiErro(400, "ENTRADA_INVALIDA", "sha256 = 64 caracteres hexadecimais minúsculos")
        base_nome = slug(nome)
        self.base.mkdir(parents=True, exist_ok=True)
        with self._trava:
            self._exigir_espaco(self.reservado() + 2 * (tamanho or 0))
            if self.abertos(quem) >= ABERTOS_MAX:
                raise ApiErro(429, "ENVIOS_ABERTOS",
                              f"já há {ABERTOS_MAX} envios abertos para {quem}; conclua um ou espere expirar (1 h)")
            return self._novo(quem, cliente, nome, base_nome, tipo, tamanho, sha256, origem, url)

    def criar_lote(self, quem: str, cliente: str, tipo: str, itens: list[tuple[str, str]]) -> list[dict[str, Any]]:
        """Lote de envios trazer (fontes do Google: até 6 .woff2 de uma vez), fora do limite de ABERTOS_MAX, mas só
        com NENHUM envio aberto do `quem`: a conferência e a criação de todos acontecem sob a mesma trava (dois
        pedidos juntos não passam os dois)."""
        if tipo not in TIPOS:
            raise ApiErro(400, "ENTRADA_INVALIDA", f"tipo inválido: {tipo!r} (use {', '.join(TIPOS)})")
        nomes = [(nome, slug(nome), url) for nome, url in itens]
        self.base.mkdir(parents=True, exist_ok=True)
        with self._trava:
            self._exigir_espaco(self.reservado())
            if self.abertos(quem):
                raise ApiErro(409, "ENVIOS_ABERTOS",
                              f"há envio aberto para {quem} (arquivo ainda chegando ou fontes de um pedido anterior "
                              "sendo recebidas); espere concluir e peça as fontes de novo")
            return [self._novo(quem, cliente, nome, base_nome, tipo, None, None, "url", url)
                    for nome, base_nome, url in nomes]

    def _novo(self, quem: str, cliente: str, nome: str, base_nome: str, tipo: str, tamanho: int | None,
              sha256: str | None, origem: str, url: str | None) -> dict[str, Any]:
        """Grava o envio.json (quem chama segura a trava)."""
        envio_id = secrets.token_urlsafe(24)
        pasta = self.base / envio_id
        (pasta / "partes").mkdir(parents=True)
        agora = self.relogio()
        envio = {"id": envio_id, "quem": quem, "cliente": cliente, "nome": nome, "slug": base_nome, "tipo": tipo,
                 "tamanho": tamanho, "sha256": sha256, "parte_bytes": PARTE_BYTES,
                 "partes": math.ceil(tamanho / PARTE_BYTES) if tamanho else None,
                 "origem": origem, "url": url, "estado": "aberto" if origem == "envio" else "baixando",
                 "criado_em": agora.isoformat(), "expira_em": (agora + VALIDADE).isoformat(),
                 "ext": None, "job_id": None, "erro": None, "aviso": None,
                 "nome_final": None, "destino": None, "reaproveitado": None}
        escrever_json(pasta / "envio.json", envio)
        return envio

    def _em_disco(self, envio_id: str) -> int:
        """Bytes que o envio já ocupa (partes e arquivo juntado)."""
        pasta = self.pasta(envio_id)
        arquivos = [*((pasta / "partes").iterdir() if (pasta / "partes").is_dir() else []), pasta / "arquivo"]
        total = 0
        for a in arquivos:
            try:
                total += a.stat().st_size
            except OSError:
                pass
        return total

    def _ativo(self, envio: dict[str, Any]) -> bool:
        return envio.get("estado") in ABERTOS and not (envio.get("estado") == "aberto" and self._expirado(envio))

    def reservado(self, excluir: str | None = None) -> int:
        """Espaço que os envios ativos ainda podem ocupar: tamanho × 2 (partes + arquivo juntado)."""
        return sum(2 * (e.get("tamanho") or 0) for e in self.todos() if self._ativo(e) and e.get("id") != excluir)

    def _exigir_espaco(self, reserva: int) -> None:
        """Qualquer envio, de qualquer tamanho: recusa com o disco dos envios acima do limite, contando a reserva.
        Só o disco onde os envios gravam (/data no host); o "/" do sistema é outro disco e não entra na conta."""
        total, usado = disco(self.base)
        if total <= 0 or (usado + reserva) / total > DISCO_MAX:
            raise ApiErro(507, "DISCO_CHEIO", f"disco do estúdio acima de {int(DISCO_MAX * 100)}% (contando os envios "
                                              "em curso); tente mais tarde")

    def exigir_disco(self, envio_id: str, a_mais: int = 0) -> None:
        """Confere o disco no meio do envio: uso real + reserva dos outros + o que este ainda vai ocupar."""
        envio = self.bruto(envio_id)
        propria = max(0, 2 * (envio.get("tamanho") or 0) - self._em_disco(envio_id))
        self._exigir_espaco(self.reservado(excluir=envio_id) + propria + a_mais)

    def ler(self, envio_id: str, quem: str) -> dict[str, Any]:
        envio = self.bruto(envio_id)
        if envio.get("quem") != quem:  # envio de outro token = não existe
            raise self._nao_encontrado()
        return envio

    def _recebidas(self, envio_id: str) -> int:
        partes = self.pasta(envio_id) / "partes"
        return sum(1 for p in partes.iterdir() if p.name.isdigit()) if partes.is_dir() else 0

    def vista(self, envio: dict[str, Any]) -> dict[str, Any]:
        v = {k: envio.get(k) for k in CAMPOS_PUBLICOS}
        if envio.get("estado") == "aberto":
            v["recebidas"] = self._recebidas(envio["id"])
        return v

    def _exigir_aberto(self, envio: dict[str, Any]) -> None:
        if envio["estado"] != "aberto":
            raise ApiErro(409, "ENVIO_FECHADO", f"o envio já está {envio['estado']}")
        if self._expirado(envio):
            raise ApiErro(410, "EXPIRADO", "o envio expirou (1 h sem parte nova); peça outro com enviar_arquivo")

    def _preparar_parte(self, envio_id: str, n: int) -> tuple[dict[str, Any], int]:
        envio = self.bruto(envio_id)
        self._exigir_aberto(envio)
        self.exigir_disco(envio_id)
        if not 0 <= n < envio["partes"]:
            raise ApiErro(400, "PARTE_INVALIDA", f"parte {n} fora de 0..{envio['partes'] - 1}")
        return envio, min(envio["parte_bytes"], envio["tamanho"] - n * envio["parte_bytes"])

    @staticmethod
    def _abrir_parte(temporario: Path) -> BinaryIO:
        try:
            return temporario.open("xb")
        except FileNotFoundError:  # a pasta das partes sumiu (expirou ou foi limpo)
            raise ApiErro(409, "ENVIO_FECHADO", "o envio não aceita mais partes; peça outro com enviar_arquivo") from None

    def _trocar_parte(self, envio_id: str, temporario: Path, final: Path) -> None:
        with self._trava:  # o concluir pode ter entrado durante a escrita: só troca a parte se ainda estiver aberto
            self._exigir_aberto(self.bruto(envio_id))
            os.replace(temporario, final)
            self.marcar(envio_id, expira_em=(self.relogio() + VALIDADE).isoformat())

    async def gravar_parte(self, envio_id: str, n: int, pedacos: AsyncIterator[bytes]) -> dict[str, Any]:
        """Parte n com exatamente o tamanho esperado; reenviar substitui (idempotente). Renova a validade.
        Todo acesso ao disco vai para o threadpool: o laço de eventos segue atendendo os outros pedidos."""
        envio, esperado = await run_in_threadpool(self._preparar_parte, envio_id, n)
        partes = self.pasta(envio_id) / "partes"
        temporario = partes / f".{n}.{secrets.token_hex(4)}.tmp"
        total = 0
        try:
            saida = await run_in_threadpool(self._abrir_parte, temporario)
            try:
                buffer = bytearray()
                async for pedaco in pedacos:
                    total += len(pedaco)
                    if total > esperado:
                        raise ApiErro(413, "PARTE_GRANDE", f"a parte {n} tem {esperado} bytes; chegou mais")
                    buffer += pedaco
                    if len(buffer) >= ESCRITA_BYTES:
                        await run_in_threadpool(saida.write, bytes(buffer))
                        buffer.clear()
                if buffer:
                    await run_in_threadpool(saida.write, bytes(buffer))
            finally:
                await run_in_threadpool(saida.close)
            if total != esperado:
                raise ApiErro(400, "PARTE_INCOMPLETA", f"a parte {n} chegou com {total} bytes; esperado {esperado}")
            await run_in_threadpool(self._trocar_parte, envio_id, temporario, partes / str(n))
        finally:
            await run_in_threadpool(temporario.unlink, missing_ok=True)
        recebidas = await run_in_threadpool(self._recebidas, envio_id)
        return {"envio_id": envio_id, "parte": n, "bytes": total, "recebidas": recebidas, "partes": envio["partes"]}

    def iniciar_conclusao(self, envio_id: str) -> tuple[dict[str, Any], bool]:
        """(envio, começou_agora). Repetir o concluir devolve o estado atual, sem juntar de novo."""
        with self._trava:
            envio = self.bruto(envio_id)
            if envio["estado"] != "aberto":
                return envio, False
            self._exigir_aberto(envio)
            partes = self.pasta(envio_id) / "partes"
            faltando = [n for n in range(envio["partes"]) if not (partes / str(n)).is_file()]
            if faltando:
                raise ApiErro(400, "PARTES_FALTANDO", f"faltam {len(faltando)} parte(s); envie e conclua de novo",
                              {"faltando": faltando[:50]})
            return self.marcar(envio_id, estado="juntando"), True

    def juntar(self, envio_id: str) -> dict[str, Any]:
        """Partes → arquivo (calculando o sha256 no caminho); depois confere. Roda em segundo plano."""
        self.exigir_disco(envio_id)
        envio = self.bruto(envio_id)
        pasta = self.pasta(envio_id)
        h = hashlib.sha256()
        total = 0
        with (pasta / "arquivo").open("wb") as saida:
            for n in range(envio["partes"]):
                with (pasta / "partes" / str(n)).open("rb") as f:
                    while bloco := f.read(8 << 20):
                        h.update(bloco)
                        total += len(bloco)
                        saida.write(bloco)
        shutil.rmtree(pasta / "partes", ignore_errors=True)
        return self.conferir(envio_id, total, h.hexdigest())

    def conferir(self, envio_id: str, total: int, sha: str) -> dict[str, Any]:
        """Tamanho e sha256 (os informados, se houver) e o tipo pelo conteúdo; grava ext, tamanho e sha256."""
        envio = self.bruto(envio_id)
        arquivo = self.pasta(envio_id) / "arquivo"
        if total > LIMITE[envio["tipo"]]:
            raise ApiErro(413, "GRANDE_DEMAIS", f"{envio['tipo']} vai até {LIMITE[envio['tipo']]} bytes")
        if envio["tamanho"] is not None and total != envio["tamanho"]:
            raise ApiErro(400, "TAMANHO_DIFERENTE", f"chegaram {total} bytes; informado {envio['tamanho']}")
        if envio["sha256"] is not None and sha != envio["sha256"]:
            raise ApiErro(400, "SHA256_DIFERENTE", "o sha256 do arquivo juntado não bate com o informado; envie de novo")
        with arquivo.open("rb") as f:
            cabeca = f.read(4096)
        ext = tipo_pelo_conteudo(cabeca)
        aceitas = EXTENSOES[envio["tipo"]]
        if ext is None and parece_html(cabeca):
            raise ApiErro(400, "TIPO_INVALIDO", "o link abriu uma página, não o arquivo; use o link direto ou envie "
                                                "pelo enviar_arquivo")
        if ext is None or ext not in aceitas:
            raise ApiErro(400, "TIPO_INVALIDO",
                          f"o conteúdo não é um {envio['tipo']} aceito ({', '.join(sorted(aceitas))})")
        if ext == "svg":
            conferir_svg(arquivo)
        return self.marcar(envio_id, tamanho=total, sha256=sha, ext=ext)

    def tomar_para_receber(self, envio_id: str) -> dict[str, Any] | None:
        """Passa o envio a "recebendo" (sem job ainda) sob a trava: só quem tomou cria o videos-receber. None = outro
        pedido já tomou (ou o envio não está pronto para receber)."""
        with self._trava:
            envio = self.bruto(envio_id)
            if envio.get("estado") not in ("baixando", "juntando", "juntado"):
                return None
            return self.marcar(envio_id, estado="recebendo", job_id=None)

    def atualizar(self, envio: dict[str, Any], ler_status: Callable[[str], dict[str, Any]],
                  ler_resultado: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
        """Envio "recebendo": olha o job videos-receber; concluído → nome final (e o arquivo sai da central)."""
        if envio.get("estado") != "recebendo" or not envio.get("job_id"):
            return envio
        status = ler_status(envio["job_id"])
        if status.get("status") == "erro":
            erro = status.get("erro") or {}
            return self.marcar(envio["id"], estado="erro", erro={"codigo": erro.get("codigo", "FALHA_RECEBER"),
                                                                  "mensagem": erro.get("mensagem", "")})
        if status.get("status") != "concluido":
            return envio
        dados = ler_resultado(envio["job_id"])
        (self.pasta(envio["id"]) / "arquivo").unlink(missing_ok=True)
        return self.marcar(envio["id"], estado="concluido", nome_final=dados.get("nome_final"),
                           destino=dados.get("destino"), reaproveitado=bool(dados.get("reaproveitado")))

    def limpar(self, ler_status: Callable[[str], dict[str, Any]] | None = None,
               ler_resultado: Callable[[str], dict[str, Any]] | None = None) -> list[str]:
        """Avança os "recebendo" (com os leitores do job: o arquivo sai da central mesmo sem ninguém consultar) e apaga
        parado há mais de 2 h (aberto, erro, concluído) e qualquer um com mais de 24 h."""
        agora = self.relogio()
        removidos = []
        for envio in self.todos():
            if ler_status is not None and ler_resultado is not None and envio.get("estado") == "recebendo":
                try:
                    envio = self.atualizar(envio, ler_status, ler_resultado)
                except Exception:  # um job ilegível não trava a limpeza dos outros
                    log.warning("não consegui avançar o envio %s", envio.get("id"), exc_info=True)
            if envio.get("estado") == "aberto" and self._expirado(envio):  # expirou: as partes saem já
                shutil.rmtree(self.base / envio["id"] / "partes", ignore_errors=True)
                envio = self.marcar(envio["id"], estado="erro", fim_em=envio["expira_em"],
                                    erro={"codigo": "EXPIRADO", "mensagem": "1 h sem parte nova; peça outro envio"})
            try:
                idade = agora - datetime.fromisoformat(envio["criado_em"])
            except (KeyError, TypeError, ValueError):
                idade = ESQUECIDO + timedelta(seconds=1)
            parado_ha = idade
            if envio.get("fim_em"):  # terminou (expirou, deu erro ou concluiu): conta desde o fim
                try:
                    parado_ha = agora - datetime.fromisoformat(envio["fim_em"])
                except (TypeError, ValueError):
                    pass
            parado = envio.get("estado") in ("aberto", "erro", "concluido") and parado_ha > ABANDONO
            if parado or idade > ESQUECIDO:
                shutil.rmtree(self.base / envio["id"], ignore_errors=True)
                removidos.append(envio["id"])
        return removidos
