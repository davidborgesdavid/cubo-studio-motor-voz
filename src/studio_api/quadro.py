"""Quadro de revisão: em que pé está cada versão produzida (prévia ou entrega) e quem a moveu.

O status fica em trabalho/revisao/revisoes.json (a única pasta gravável e persistente da central; vídeos e pastas
dos clientes não mudam). Versão sem registro está em "produzido".
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .arquivos import escrever_json
from .erros import ApiErro

try:
    import fcntl  # Linux (servidor): flock
except ImportError:  # Windows (testes): O_EXCL
    fcntl = None  # type: ignore[assignment]

ROTULOS = {"fila": "Fila", "produzindo": "Produzindo", "produzido": "Produzido", "revisao": "Revisão interna",
           "cliente": "Com o cliente", "aprovado": "Aprovado", "reprovado": "Reprovado"}
STATUS_VERSAO = ("produzido", "revisao", "cliente", "aprovado", "reprovado")
TRANSICOES = {
    "produzido": ("revisao",),
    "revisao": ("cliente", "aprovado", "reprovado"),
    "cliente": ("aprovado", "reprovado"),
    "reprovado": ("revisao",),   # versão refeita volta para a revisão interna
    "aprovado": ("revisao",),   # desfazer uma aprovação dada por engano
}
MOTIVO_MAX = 500
HISTORICO_MAX = 50         # eventos guardados por versão
ORFA_APOS_S = 30 * 86400   # versão que sumiu há mais que isto sai do arquivo na próxima gravação
TRAVA_ESPERA_S = 5.0
TRAVA_VELHA_S = 30.0


class ArquivoIlegivel(Exception):
    """revisoes.json existe mas não é um JSON com o mapa 'revisoes'."""


@dataclass(frozen=True)
class Leitura:
    validas: dict[str, dict[str, Any]]
    ilegivel: bool


def _valido(chave: Any, registro: Any) -> bool:
    return isinstance(chave, str) and isinstance(registro, dict) and registro.get("status") in STATUS_VERSAO \
        and isinstance(registro.get("historico", []), list)


def _mesmo_arquivo(a: Any, b: Any) -> bool:
    try:
        return int(a["tamanho"]) == int(b["tamanho"]) and abs(float(a["mtime"]) - float(b["mtime"])) < 0.001
    except (KeyError, TypeError, ValueError):
        return True  # assinatura torta ou ausente: não dá para dizer que mudou


def efetivo(registro: dict[str, Any] | None, arquivo: dict[str, Any],
            quando: str | None = None) -> dict[str, Any] | None:
    """O registro como vale agora: se o mp4 mudou (mtime ou tamanho) desde o último movimento, a versão foi refeita
    com o mesmo nome e volta a Produzido, com o evento automático "arquivo refeito". Não altera `registro`."""
    if not registro or not isinstance(registro.get("arquivo"), dict) or _mesmo_arquivo(registro["arquivo"], arquivo):
        return registro
    auto = {"de": registro.get("status"), "para": "produzido", "quem": "sistema", "via": "auto",
            "quando": quando or datetime.now(UTC).isoformat(), "motivo": "arquivo refeito", "arquivo": dict(arquivo)}
    return {**registro, "status": "produzido", "historico": [*(registro.get("historico") or []), auto]}


def ultimo_motivo(registro: dict[str, Any] | None) -> str | None:
    """Motivo da última reprovação do registro (o que o Claude lê para refazer)."""
    for evento in reversed((registro or {}).get("historico") or []):
        if isinstance(evento, dict) and evento.get("para") == "reprovado" and evento.get("motivo"):
            return str(evento["motivo"])
    return None


class Revisoes:
    def __init__(self, trabalho: Path, clientes_dir: Path | None = None):
        self.clientes_dir = clientes_dir  # para notar versões que não existem mais (sem ele, nada é podado)
        self.pasta = trabalho / "revisao"
        self.arquivo = self.pasta / "revisoes.json"
        self._trava_local = threading.Lock()
        self._cache: tuple[tuple[int, int] | None, Leitura] | None = None

    # ---- leitura
    def _ler_bruto(self) -> dict[str, Any]:
        """Todos os registros, como estão no disco (inclusive os que a loja não entende).
        Arquivo ausente = {}; arquivo que existe e não lê = ArquivoIlegivel."""
        try:
            texto = self.arquivo.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            raise ArquivoIlegivel(str(e)) from None
        try:
            dados = json.loads(texto)
        except ValueError as e:
            raise ArquivoIlegivel(str(e)) from None
        revisoes = dados.get("revisoes") if isinstance(dados, dict) else None
        if not isinstance(revisoes, dict):
            raise ArquivoIlegivel("sem o mapa 'revisoes'")
        return revisoes

    def _assinatura(self) -> tuple[int, int] | None:
        try:
            st = self.arquivo.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def ler(self) -> Leitura:
        """Leitura tolerante para mostrar: só os registros bem formados e se o arquivo está ilegível.
        Fica em cache enquanto o arquivo não muda (mtime e tamanho); quem usa não altera o dicionário."""
        assinatura = self._assinatura()
        cache = self._cache
        if cache is not None and cache[0] == assinatura:
            return cache[1]
        try:
            bruto = self._ler_bruto()
            leitura = Leitura({c: r for c, r in bruto.items() if _valido(c, r)}, False)
        except ArquivoIlegivel:
            leitura = Leitura({}, True)
        self._cache = (assinatura, leitura)
        return leitura

    def todas(self) -> dict[str, dict[str, Any]]:
        """{chave: {status, historico}} só com registros bem formados (arquivo ilegível = nada registrado)."""
        return self.ler().validas

    def status(self, chave: str, todas: dict[str, dict[str, Any]] | None = None) -> str:
        r = (self.todas() if todas is None else todas).get(chave)
        return r["status"] if r else "produzido"

    def ultimo_motivo(self, chave: str, todas: dict[str, dict[str, Any]] | None = None) -> str | None:
        return ultimo_motivo((self.todas() if todas is None else todas).get(chave))

    # ---- escrita
    def mover(self, chave: str, para: str, quem: str, motivo: str | None = None, de: str | None = None,
              via: str = "painel", agora: datetime | None = None,
              arquivo: dict[str, Any] | None = None) -> dict[str, Any]:
        """`arquivo`: {"mtime", "tamanho"} do mp4 agora. Se mudou desde o último movimento, a versão foi refeita
        com o mesmo nome: volta a Produzido (evento automático "arquivo refeito") antes desta mudança."""
        motivo = (motivo or "").strip() or None
        if para == "reprovado" and (motivo is None or len(motivo) > MOTIVO_MAX):
            raise ApiErro(400, "ENTRADA_INVALIDA", f"reprovar exige um motivo de 1 a {MOTIVO_MAX} caracteres")
        if motivo is not None and len(motivo) > MOTIVO_MAX:
            raise ApiErro(400, "ENTRADA_INVALIDA", f"motivo com mais de {MOTIVO_MAX} caracteres")
        with self._travar():
            try:
                todas = self._ler_bruto()  # leitura estrita: o que não entendemos é regravado igual
            except ArquivoIlegivel as e:
                copia = self._guardar_copia()
                raise ApiErro(503, "REVISOES_ILEGIVEIS",
                              f"arquivo de revisões ilegível ({e}); nada foi gravado. Cópia em {copia}; "
                              "conserte ou apague trabalho/revisao/revisoes.json") from None
            if chave in todas and not _valido(chave, todas[chave]):
                raise ApiErro(503, "REVISOES_ILEGIVEIS",
                              "o registro desta versão no arquivo de revisões está ilegível; nada foi gravado")
            quando = (agora or datetime.now(UTC)).isoformat()
            base = todas.get(chave)
            if arquivo is not None:
                base = efetivo(base, arquivo, quando)
            atual = base["status"] if base else "produzido"
            if de is not None and de != atual:
                raise ApiErro(409, "VERSAO_MUDOU", f"a versão mudou: agora está em {ROTULOS[atual]}; recarregue",
                              {"status": atual})
            if para not in TRANSICOES.get(atual, ()):
                destino = ROTULOS.get(para, repr(para))
                pode = ", ".join(ROTULOS[p] for p in TRANSICOES.get(atual, ())) or "nenhum (status final)"
                raise ApiErro(409, "TRANSICAO_INVALIDA",
                              f"de {ROTULOS[atual]} a versão não pode ir para {destino}; pode ir para: {pode}",
                              {"status": atual})
            base = base or {"status": atual, "historico": []}
            evento = {"de": atual, "para": para, "quem": quem, "via": via, "quando": quando, "motivo": motivo}
            if arquivo is not None:
                evento["arquivo"] = dict(arquivo)
            registro = {"status": para, "historico": [*base.get("historico", []), evento]}
            if arquivo is not None or base.get("arquivo"):
                registro["arquivo"] = dict(arquivo) if arquivo is not None else base["arquivo"]
            todas[chave] = registro
            self._podar(todas, agora or datetime.now(UTC))
            self.pasta.mkdir(parents=True, exist_ok=True)
            escrever_json(self.arquivo, {"versao": 1, "revisoes": todas})
            self._cache = None  # a próxima leitura vê a mudança na hora
            return registro

    def _caminho(self, chave: str) -> Path | None:
        """Onde está o mp4 da chave (None se a chave não tem o formato cliente/projeto/tipo/arquivo)."""
        partes = chave.split("/")
        if self.clientes_dir is None or len(partes) != 4 or partes[2] not in ("entrega", "previa") or any(
                not p or p in (".", "..") or "\\" in p or "\0" in p for p in partes):
            return None
        cliente, projeto, tipo, arquivo = partes
        return self.clientes_dir / cliente / "projetos" / projeto / ("entregas" if tipo == "entrega" else ".tmp") / arquivo

    def _podar(self, todas: dict[str, Any], agora: datetime) -> None:
        """Histórico com no máximo HISTORICO_MAX eventos; versão sumida há mais de 30 dias sai do arquivo.
        Registros e chaves que a loja não entende ficam como estão."""
        for chave in list(todas):
            registro = todas[chave]
            if not _valido(chave, registro):
                continue
            if len(registro.get("historico") or []) > HISTORICO_MAX:
                registro["historico"] = registro["historico"][-HISTORICO_MAX:]
            caminho = self._caminho(chave)
            if caminho is None:
                continue
            try:
                existe = caminho.is_file()
            except OSError:
                existe = True  # na dúvida, não apaga
            if existe:
                registro.pop("sumiu_em", None)
                continue
            try:
                sumiu = datetime.fromisoformat(str(registro.get("sumiu_em")))
                sumiu = sumiu if sumiu.tzinfo else sumiu.replace(tzinfo=UTC)
            except ValueError:
                registro["sumiu_em"] = agora.isoformat()
                continue
            if (agora - sumiu).total_seconds() > ORFA_APOS_S:
                del todas[chave]

    def _guardar_copia(self) -> str:
        """Cópia do arquivo ilegível ao lado dele (uma por versão do arquivo: tentar de novo não duplica)."""
        try:
            st = self.arquivo.stat()
            destino = self.arquivo.with_name(f"{self.arquivo.name}.corrompido-{st.st_mtime_ns}-{st.st_size}")
            if not destino.exists():
                shutil.copy2(self.arquivo, destino)
            return destino.name
        except OSError:
            return "(não deu para copiar)"

    def _travar(self) -> "_Trava":
        return _Trava(self._trava_local, self.pasta / "revisoes.lock")


class _Trava:
    """Trava do mesmo processo (threading) + trava entre processos.

    Linux (servidor): fcntl.flock num arquivo de trava fixo, que nunca é apagado; o sistema solta a trava se o
    processo morrer. Windows (onde rodam os testes): arquivo criado com O_EXCL com um token único; trava velha
    (> TRAVA_VELHA_S) é descartada, e na saída o arquivo só é apagado se ainda for desta trava."""

    def __init__(self, local: threading.Lock, arquivo: Path):
        self.local = local
        self.arquivo = arquivo
        self._fd: int | None = None
        self._token = ""

    @staticmethod
    def _ocupado() -> ApiErro:
        return ApiErro(503, "OCUPADO", "outra mudança no quadro está sendo gravada; tente de novo")

    def __enter__(self) -> None:
        if not self.local.acquire(timeout=TRAVA_ESPERA_S):
            raise self._ocupado()
        try:
            self.arquivo.parent.mkdir(parents=True, exist_ok=True)
            if fcntl is not None:
                self._flock()
            else:
                self._excl()
        except BaseException:
            self.local.release()
            raise

    def _flock(self) -> None:
        fd = os.open(self.arquivo, os.O_CREAT | os.O_RDWR, 0o644)
        fim = time.monotonic() + TRAVA_ESPERA_S
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._fd = fd
                return
            except BlockingIOError:
                if time.monotonic() >= fim:
                    os.close(fd)
                    raise self._ocupado() from None
                time.sleep(0.02)
            except BaseException:
                os.close(fd)
                raise

    def _excl(self) -> None:
        self._token = f"{os.getpid()}-{uuid.uuid4().hex}"
        fim = time.monotonic() + TRAVA_ESPERA_S
        while True:
            try:
                fd = os.open(self.arquivo, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, self._token.encode())
                os.close(fd)
                return
            except FileExistsError:
                try:
                    if time.time() - self.arquivo.stat().st_mtime > TRAVA_VELHA_S:
                        self.arquivo.unlink(missing_ok=True)  # processo que morreu segurando a trava
                        continue
                except OSError:
                    continue
                if time.monotonic() >= fim:
                    raise self._ocupado() from None
                time.sleep(0.02)

    def __exit__(self, *_: object) -> None:
        try:
            if self._fd is not None:
                try:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
                finally:
                    os.close(self._fd)
                    self._fd = None
            elif self._token:
                try:
                    dona = self.arquivo.read_text(encoding="utf-8") == self._token
                except OSError:
                    dona = False
                if dona:  # outro processo pode ter descartado a nossa (velha) e criado a dele
                    self.arquivo.unlink(missing_ok=True)
        finally:
            self.local.release()


# ---- Fila e Produzindo: os jobs de vídeo da central -----------------------------------------------------------
PRODUZ_VIDEO = frozenset({"videos-previa", "videos-render", "videos-entregar"})  # jobs que geram uma versão
ERRO_VISIVEL_S = 24 * 3600
JOBS_VARRIDOS = 300
_NOME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")
_ID_JOB = re.compile(r"^j_\d{8}_\d{6}_[0-9a-f]{4}$")


PARAR_APOS_S = 48 * 3600  # job terminado mais velho que isto encerra a varredura


def _data_do_id(job_id: str) -> datetime | None:
    try:
        return datetime.strptime(job_id[2:17], "%Y%m%d_%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def _ler(arquivo: Path) -> dict[str, Any]:
    try:
        dado = json.loads(arquivo.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dado if isinstance(dado, dict) else {}


def _alvo(trabalho: Path, jid: str) -> tuple[str, str] | None:
    """(cliente, projeto) dos parâmetros do job, se forem nomes válidos."""
    par = _ler(trabalho / jid / "job.json").get("parametros")
    par = par if isinstance(par, dict) else {}
    cliente, projeto = par.get("cliente"), par.get("projeto")
    if isinstance(cliente, str) and _NOME.fullmatch(cliente) and isinstance(projeto, str) and _NOME.fullmatch(projeto):
        return cliente, projeto
    return None


def jobs_de_video(trabalho: Path, agora: datetime, limite: int = JOBS_VARRIDOS) -> list[dict[str, Any]]:
    """Jobs de vídeo que viram cartão: na fila → "fila"; rodando ou com erro recente → "produzindo".
    Jobs de voz e imagem, comandos que não geram vídeo e jobs concluídos ficam de fora. Mais novos primeiro."""
    try:
        nomes = sorted((p.name for p in trabalho.iterdir() if _ID_JOB.match(p.name)), reverse=True)[:limite]
    except OSError:
        return []
    saida = []
    resolvidos: set[tuple[str, str, str]] = set()  # (cliente, projeto, capacidade) concluídos mais novos
    for jid in nomes:
        st = _ler(trabalho / jid / "status.json")
        cap, estado = st.get("capacidade"), st.get("status")
        criado = _data_do_id(jid)
        if estado in ("concluido", "erro") and criado and (agora - criado).total_seconds() > PARAR_APOS_S:
            break  # ids em ordem de criação: daqui para trás só há jobs velhos já terminados
        if cap not in PRODUZ_VIDEO or not isinstance(estado, str):
            continue
        if estado == "concluido":  # refeito com sucesso: os erros anteriores do mesmo trabalho saem do quadro
            alvo = _alvo(trabalho, jid)
            if alvo:
                resolvidos.add((*alvo, cap))
            continue
        erro = None
        if estado == "erro":
            try:
                quando = datetime.fromisoformat(str(st.get("atualizado_em")))
                quando = quando if quando.tzinfo else quando.replace(tzinfo=UTC)
            except ValueError:
                continue
            if (agora - quando).total_seconds() > ERRO_VISIVEL_S:
                continue
            e = st.get("erro") if isinstance(st.get("erro"), dict) else {}
            erro = str(e.get("mensagem") or e.get("codigo") or "erro")[:300]
        alvo = _alvo(trabalho, jid)
        if alvo is None or (erro is not None and (*alvo, cap) in resolvidos):
            continue
        cliente, projeto = alvo
        prog = st.get("progresso")
        saida.append({"id": jid, "coluna": "fila" if estado == "na_fila" else "produzindo",
                      "comando": cap.removeprefix("videos-"), "cliente": cliente, "projeto": projeto,
                      "etapa": str(st.get("etapa") or "")[:200], "erro": erro,
                      "progresso": prog if isinstance(prog, (int, float)) and not isinstance(prog, bool) else None,
                      "criado_em": str(st.get("criado_em") or "")})
    return saida
