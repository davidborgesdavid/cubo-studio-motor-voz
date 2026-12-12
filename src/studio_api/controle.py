from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from typing import Any

import httpx

from .erros import ApiErro
from .janela import JanelaProducao
from .jobs import ESTADOS_FINAIS, NA_FILA, Jobs
from .registro import CapacidadeInfo, Registro

# verificar(): sem /health do motor em mãos (quem segura `lock` nunca faz rede): não julga a vivacidade agora
_NAO_CONSULTADO = object()
log = logging.getLogger("studio_api.fila")
STUDIO_ABERTO = "projeto aberto no Studio; feche o Studio e tente de novo"
# Job pesado com vram_mb >= isto é "de GPU grande": um de cada vez na máquina toda, mesmo em motores diferentes.
# O vram_livre_mb do /health não mostra o modelo que ainda está carregando: dois grandes juntos estouram os 12 GB.
VRAM_GRANDE_MB = 1024
GPU_DE_OUTRO_MOTOR = "aguardando a GPU liberar (outro motor usando)"
# o motor respondeu 409 OCUPADO (ex.: motor-voz com 1 vaga rodando um listar-vozes que não ocupa a vaga pesada)
MOTOR_OCUPADO = "aguardando o motor terminar o job atual"
TENTAR_EM_S = 15  # job leve recusado por motor ocupado: o cliente tenta de novo depois disso
# gravada no status.json enquanto o POST ao motor está em andamento (até 10 s): na janela entre criar a pasta e o
# motor responder, quem lista (GET /jobs, painel) vê que o motor ainda não aceitou. O motor troca a etapa ao rodar;
# a central não a limpa depois (gravar no status.json com o motor rodando apagaria o progresso dele). Os dois motores
# (voz e vídeos) gravam a etapa ao começar ("carregando modelo"/"processando"); mesmo assim a leitura (etapa_visivel)
# nunca mostra ENTREGANDO num job que já não está "aceito" (motor que começou sem gravar etapa, ou erro antes de rodar)
ENTREGANDO = "entregando ao motor"
ESPERA_PESADO = "aguardando o job pesado atual terminar"
ESPERA_JANELA = "aguardando o fim do horário da produção"
ESPERA_VRAM = "aguardando a GPU liberar (provavelmente em uso pela produção)"


def etapa_visivel(status: dict[str, Any]) -> str:
    """A etapa que GET /jobs e GET /jobs/{id} mostram: ENTREGANDO só enquanto o job está "aceito" (o despacho); rodando
    ou terminado sem o motor ter trocado a etapa, "" (campo derivado na leitura: o status.json do motor não muda)."""
    etapa = status.get("etapa") or ""
    return "" if etapa == ENTREGANDO and status.get("status") != "aceito" else etapa


def bloqueio_da_etapa(etapa: str | None) -> str | None:
    """O motivo da espera na fila, sem ids: motor_ocupado, gpu_ocupada_outro_motor, janela, vram (ou None)."""
    etapa = etapa or ""
    if etapa in (ESPERA_PESADO, MOTOR_OCUPADO):
        return "motor_ocupado"
    if etapa == GPU_DE_OUTRO_MOTOR:
        return "gpu_ocupada_outro_motor"
    if etapa.startswith(ESPERA_JANELA):
        return "janela"
    if etapa == ESPERA_VRAM:
        return "vram"
    return None


def _codigo_409(erro: httpx.HTTPError) -> str | None:
    if not isinstance(erro, httpx.HTTPStatusError) or erro.response.status_code != 409:
        return None
    try:
        corpo = erro.response.json()
    except ValueError:
        return None
    return corpo.get("codigo") if isinstance(corpo, dict) else None


def motor_ocupado(erro: httpx.HTTPError) -> bool:
    """O motor recusou porque está sem vaga agora (409 OCUPADO): passageiro, não é erro do job."""
    return _codigo_409(erro) == "OCUPADO"


def editor_aberto(erro: httpx.HTTPError) -> bool:
    """O motor recusou porque o projeto está aberto no Studio (409 EDITOR_ABERTO)."""
    return _codigo_409(erro) == "EDITOR_ABERTO"


class Controle:
    """Uma vaga de job pesado por motor, limite de jobs leves, checagem de VRAM e despacho para os motores.

    Os métodos de vaga usam-se dentro de `with controle.lock:` e NUNCA fazem rede: o /health de cada motor é
    buscado antes, sem `lock` (`buscar_saudes`), e passado em `saudes` (motor → /health ou None se não respondeu).
    """

    def __init__(self, jobs: Jobs, http: httpx.Client, registro: Registro, max_leves: int,
                 relogio: Callable[[], datetime], tolerancia_s: float = 60, teto_min_s: float = 10800):
        self.jobs = jobs
        self.http = http
        self.registro = registro
        self.max_leves = max_leves
        self.relogio = relogio
        self.tolerancia_s = tolerancia_s
        self.teto_min_s = teto_min_s  # teto de execução: max(3 × estimativa_s, teto_min_s)
        self._a_cancelar: list[tuple[str, str]] = []  # (motor, job) que passaram do teto: DELETE no motor, sem `lock`
        self._falhas: dict[str, datetime] = {}
        self.lock = threading.Lock()
        self._pesados: dict[str, str] = {}  # motor → job pesado rodando nele (uma vaga pesada por motor)
        self._leves: set[str] = set()
        self._despachando: set[str] = set()  # reservados pela fila, POST ao motor em andamento
        self._rodada = threading.Lock()  # uma rodada da fila por vez (sem segurar `lock` durante a rede)
        self._ultima_rodada = 0.0
        # motor → até quando não mandar job a ele: respondeu 409 OCUPADO (em memória; some ao reiniciar, sem problema).
        # A fila pula os jobs desse motor até lá e os de outros motores andam (sem isso, a cabeça da fila travava tudo).
        self._ocupado_ate: dict[str, datetime] = {}

    def recuperar(self, fila: bool = False) -> None:
        """Depois de reiniciar a central, reconstrói as vagas a partir das pastas de job não finalizadas.

        Com a fila ligada, um pesado ainda "aceito" que o motor (respondendo) não mostra em jobs_ativos nunca começou:
        volta para a fila em vez de virar MOTOR_PERDEU_JOB. Faz rede (/health): chamar sem `lock`, na subida."""
        pendentes = [s for s in self.jobs.nao_finalizados() if s.get("status") != NA_FILA]  # na fila: continua lá
        saudes = self.buscar_saudes(s["motor"] for s in pendentes)
        for status in pendentes:
            motor = status["motor"]  # nao_finalizados() só devolve status com motor
            info = self.registro.info(status.get("capacidade", ""), motor)
            # sem o manifest (motor fora do ar na subida): o que foi gravado ao criar; job antigo sem isso: pesado
            pesada = info.pesada if info is not None else status.get("pesada") is not False
            if not pesada:
                self._leves.add(status["id"])
                continue
            saude = saudes.get(motor)
            ativos = saude.get("jobs_ativos") if saude else None
            if fila and status.get("status") == "aceito" and isinstance(ativos, list) and status["id"] not in ativos:
                self.jobs.atualizar(status["id"], self.relogio(), status=NA_FILA,
                                    etapa="de volta à fila (a central reiniciou antes de o motor começar)")
                continue
            self._pesados[motor] = status["id"]

    def _saude(self, url: str) -> dict[str, Any] | None:
        """/health validado; qualquer resposta malformada conta como motor indisponível (None)."""
        try:
            resposta = self.http.get(f"{url}/health", timeout=2.0)
            if resposta.status_code != 200:
                return None
            dados = resposta.json()
        except (httpx.HTTPError, ValueError):
            return None
        if not isinstance(dados, dict):
            return None
        gpu = dados.get("gpu")
        if gpu is not None:
            livre = gpu.get("vram_livre_mb") if isinstance(gpu, dict) else None
            if isinstance(livre, bool) or not isinstance(livre, int):
                return None
        ativos = dados.get("jobs_ativos")
        if ativos is not None and not isinstance(ativos, list):
            return None
        return dados

    def buscar_saudes(self, motores: Iterable[str | None]) -> dict[str, dict[str, Any] | None]:
        """/health de cada motor (uma vez por URL). Faz rede: chamar SEM `lock`."""
        nomes = sorted({m for m in motores if m})
        if any(self.registro.url_do_motor(m) is None for m in nomes):
            self.registro.atualizar()
        por_url: dict[str, dict[str, Any] | None] = {}
        saudes: dict[str, dict[str, Any] | None] = {}
        for nome in nomes:
            url = self.registro.url_do_motor(nome)
            if url is not None and url not in por_url:
                por_url[url] = self._saude(url)
            saudes[nome] = por_url[url] if url is not None else None
        return saudes

    def motores_em_uso(self) -> set[str]:
        """Motores com job numa vaga (pesada ou leve). Segura `lock` só para copiar as vagas; sem rede."""
        with self.lock:
            motores, leves = set(self._pesados), set(self._leves)
        for job_id in leves:
            try:
                motores.add(self.jobs.ler(job_id).get("motor") or "")
            except Exception:
                continue
        return {m for m in motores if m}

    def saudes_em_uso(self) -> dict[str, dict[str, Any] | None]:
        """/health dos motores com job numa vaga. Faz rede: chamar SEM `lock`."""
        return self.buscar_saudes(self.motores_em_uso())

    def consultar(self, job_id: str) -> dict[str, Any]:
        """Status do job conferido com o motor: /health sem `lock`, decisão com `lock`. Chamar SEM `lock`."""
        status = self.jobs.ler(job_id)
        saudes: dict[str, dict[str, Any] | None] = {}
        if status.get("status") not in ESTADOS_FINAIS and status.get("status") != NA_FILA:
            saudes = self.buscar_saudes([status.get("motor")])
        try:
            with self.lock:
                return self.verificar(job_id, saudes)
        finally:
            self.cancelar_esgotados()

    def teto_s(self, status: dict[str, Any]) -> float:
        """Quanto o job pode rodar: 3 × a estimativa da capacidade, nunca menos que `teto_min_s` (sem estimativa: ele)."""
        estimativa = status.get("estimativa_s")
        estimativa = estimativa if isinstance(estimativa, (int, float)) and not isinstance(estimativa, bool) else 0
        return max(3 * estimativa, self.teto_min_s)

    def _passou_do_teto(self, status: dict[str, Any]) -> str | None:
        """Mensagem do TEMPO_ESGOTADO se o job está no motor há mais que o teto; senão None. Sem rede."""
        try:
            inicio = datetime.fromisoformat(status.get("despachado_em") or status["criado_em"])
        except (KeyError, TypeError, ValueError):
            return None
        teto = self.teto_s(status)
        if (self.relogio() - inicio).total_seconds() <= teto:
            return None
        # os motores não têm DELETE /jobs/{id} (ainda): a central pede, mas quem para é o motor, no próximo passo
        return (f"passou do teto de execução ({teto / 60:.0f} min: 3 × estimativa_s, mínimo STUDIO_TETO_MIN_S); "
                "a central liberou a vaga e o motor para no próximo passo; confira o log do job e peça de novo "
                "(com estimativa_s maior, se o job é longo mesmo)")

    def cancelar_esgotados(self) -> None:
        """DELETE no motor (melhor esforço) dos jobs que passaram do teto. Faz rede: chamar SEM `lock`."""
        with self.lock:
            pendentes, self._a_cancelar = self._a_cancelar, []
        for motor, job_id in pendentes:
            url = self.registro.url_do_motor(motor)
            if url is None:
                continue
            try:
                resposta = self.http.delete(f"{url}/jobs/{job_id}", timeout=5.0)
            except httpx.HTTPError as erro:
                log.warning("não consegui cancelar %s no %s: %s", job_id, motor, erro)
                continue
            if resposta.status_code in (404, 405):  # motor sem DELETE /jobs/{id}: esperado, para no próximo passo
                log.info("%s não cancela jobs (HTTP %s); %s para no próximo passo", motor, resposta.status_code, job_id)
            elif resposta.status_code >= 400:
                log.warning("não consegui cancelar %s no %s: HTTP %s", job_id, motor, resposta.status_code)

    def verificar(self, job_id: str, saudes: dict[str, Any] | None = None) -> dict[str, Any]:
        """Lê o status; se o job não terminou, confere (pelo /health já buscado em `saudes`) se o motor continua vivo
        e executando o job. Motor fora de `saudes`: não julga agora. Sem rede: pode ser chamado com `lock`."""
        status = self.jobs.ler(job_id)
        if status["status"] in ESTADOS_FINAIS:
            self._falhas.pop(job_id, None)
            return status
        if status["status"] == NA_FILA:
            # só a fila do mesmo motor: um falar atrás de dois videos-produzir não é o 3º da vez dele
            ids = [s["id"] for s in self.jobs.na_fila() if s.get("motor") == status.get("motor")]
            return {**status, "posicao": ids.index(job_id) + 1 if job_id in ids else None}
        if job_id in self._despachando:  # a fila está entregando ao motor agora; o /health ainda não o mostra
            return status
        esgotado = self._passou_do_teto(status)
        if esgotado:
            self._falhas.pop(job_id, None)
            self._a_cancelar.append((status["motor"], job_id))
            if self._pesados.get(status["motor"]) == job_id:  # libera a vaga já (não só na próxima checagem)
                del self._pesados[status["motor"]]
            self._leves.discard(job_id)
            return self.jobs.marcar_erro(job_id, "TEMPO_ESGOTADO", esgotado, self.relogio())
        saude = (saudes or {}).get(status.get("motor"), _NAO_CONSULTADO)
        if saude is _NAO_CONSULTADO:
            return status
        if saude is None:
            agora = self.relogio()
            desde = self._falhas.setdefault(job_id, agora)
            if (agora - desde).total_seconds() >= self.tolerancia_s:
                self._falhas.pop(job_id, None)
                return self.jobs.marcar_erro(job_id, "MOTOR_INDISPONIVEL", "o motor parou de responder durante o job",
                                             self.relogio())
            return status
        self._falhas.pop(job_id, None)
        ativos = saude.get("jobs_ativos")
        if ativos is None or job_id in ativos:
            return status
        status = self.jobs.ler(job_id)
        if status["status"] not in ESTADOS_FINAIS:
            status = self.jobs.marcar_erro(job_id, "MOTOR_PERDEU_JOB",
                                           "o motor não está mais executando este job (reinício?)",
                                           self.relogio())
        return status

    def _ativo(self, job_id: str, saudes: dict[str, Any] | None) -> bool:
        try:
            return self.verificar(job_id, saudes)["status"] not in ESTADOS_FINAIS
        except ApiErro as erro:
            if erro.status == 404:  # pasta do job apagada (limpeza de trabalho/): não segura mais a trava
                self._falhas.pop(job_id, None)
                return False
            raise

    def pesado_atual(self, motor: str, saudes: dict[str, Any] | None = None) -> dict[str, Any] | None:
        job_id = self._pesados.get(motor)
        if job_id and self._ativo(job_id, saudes):
            return self.jobs.ler(job_id)
        self._pesados.pop(motor, None)
        return None

    def pesados_atuais(self, saudes: dict[str, Any] | None = None) -> dict[str, str]:
        """motor → id do job pesado ativo nele (limpa as vagas de jobs que terminaram)."""
        return {m: s["id"] for m in list(self._pesados) if (s := self.pesado_atual(m, saudes))}

    def _gpu_grande(self, job_id: str) -> bool:
        """O job usa GPU grande (>= VRAM_GRANDE_MB)? Só lê o status (sem rede). Ilegível ou desconhecido: sim (conservador)."""
        try:
            status = self.jobs.ler(job_id)
        except Exception:
            return True
        info = self.registro.info(status.get("capacidade", ""), status.get("motor", ""))
        return info is None or info.vram_mb >= VRAM_GRANDE_MB

    def _gpu_grande_de_outro(self, motor: str) -> bool:
        """Algum outro motor tem na vaga um job de GPU grande (as vagas já devem estar limpas)."""
        return any(m != motor and self._gpu_grande(j) for m, j in self._pesados.items())

    def leves_ativos(self, saudes: dict[str, Any] | None = None) -> int:
        self._leves = {j for j in self._leves if self._ativo(j, saudes)}
        return len(self._leves)

    @staticmethod
    def _previsao_fim(status: dict[str, Any]) -> str | None:
        estimativa = status.get("estimativa_s", 0)
        if not estimativa:
            return None
        return (datetime.fromisoformat(status["criado_em"]) + timedelta(seconds=estimativa)).isoformat()

    def verificar_vaga(self, info: CapacidadeInfo, saudes: dict[str, Any] | None = None) -> None:
        if info.pesada:
            atual = self.pesado_atual(info.motor, saudes)
            if atual:
                raise ApiErro(409, "OCUPADO", "já existe um job pesado rodando neste motor", {
                    "job_atual": atual["id"],
                    "capacidade": atual["capacidade"],
                    "progresso": atual["progresso"],
                    "etapa": atual["etapa"],
                    "previsao_fim": self._previsao_fim(atual),
                })
            if info.vram_mb >= VRAM_GRANDE_MB:
                for motor in list(self._pesados):
                    if motor == info.motor or not self._gpu_grande(self._pesados[motor]):
                        continue
                    outro = self.pesado_atual(motor, saudes)  # limpa a vaga se o job já terminou
                    if outro:
                        # sem o id do outro job: ele pode ser de outro cliente
                        raise ApiErro(409, "OCUPADO", "a GPU está em uso por outro motor; tente depois", {
                            "previsao_fim": self._previsao_fim(outro),
                        })
        elif self.leves_ativos(saudes) >= self.max_leves:
            raise ApiErro(409, "OCUPADO", "limite de jobs leves simultâneos atingido", {"max_leves": self.max_leves})

    @staticmethod
    def _falta_vram(info: CapacidadeInfo, saude: dict[str, Any] | None, margem_mb: int) -> ApiErro | None:
        if saude is None:
            return ApiErro(502, "MOTOR_INDISPONIVEL", f"{info.motor} não respondeu")
        # Motor antigo (sem vram_residente_mb): modelo carregado = já ocupa a VRAM necessária. Motor novo: o
        # modelo_carregado pode seguir verdadeiro com os modelos já descarregados (o motor-voz o mantém 120 s);
        # aí vale só o desconto do residente, abaixo.
        if saude.get("modelo_carregado") and not isinstance(saude.get("vram_residente_mb"), dict):
            return None
        gpu = saude.get("gpu")
        if not gpu:
            return ApiErro(503, "VRAM_INSUFICIENTE", "GPU não detectada no motor", {"motor": info.motor})
        # VRAM que o próprio motor já ocupa com o modelo carregado (e reaproveita ou libera antes de carregar):
        # sem descontá-la, um modelo parado na GPU fazia a fila esperar por ele mesmo. Motor antigo não informa: 0.
        residente = Controle._residente(saude, info.nome)
        necessario = max(0, info.vram_mb - residente) + margem_mb
        if gpu["vram_livre_mb"] < necessario:
            detalhes = {"vram_livre_mb": gpu["vram_livre_mb"], "necessario_mb": necessario}
            if residente:
                detalhes["residente_mb"] = residente
            return ApiErro(503, "VRAM_INSUFICIENTE", "GPU ocupada (provavelmente pela produção); tente depois",
                           detalhes)
        return None

    @staticmethod
    def _residente(saude: dict[str, Any], capacidade: str) -> int:
        """`vram_residente_mb[capacidade]` do /health; ausente ou malformado vale 0 (o comportamento de antes)."""
        por_capacidade = saude.get("vram_residente_mb")
        valor = por_capacidade.get(capacidade) if isinstance(por_capacidade, dict) else None
        if isinstance(valor, bool) or not isinstance(valor, int) or valor < 0:
            return 0
        return valor

    def verificar_vram(self, info: CapacidadeInfo, margem_mb: int) -> None:
        erro = self._falta_vram(info, self._saude(info.url), margem_mb)
        if erro:
            raise erro

    def gpu_info(self) -> dict[str, Any] | None:
        for url in self.registro.urls():
            saude = self._saude(url)
            if saude and saude.get("gpu"):
                return saude["gpu"]
        return None

    def _motor_tem_o_job(self, url: str, job_id: str) -> bool:
        saude = self._saude(url)
        return bool(saude) and job_id in (saude.get("jobs_ativos") or [])

    def _enviar(self, job_id: str, info: CapacidadeInfo) -> tuple[str, str] | None:
        """POST ao motor (sem tocar em `lock`). None se aceitou; senão (código, mensagem) da recusa."""
        try:
            resposta = self.http.post(f"{info.url}/jobs", json={"job_id": job_id}, timeout=10.0)
            resposta.raise_for_status()
        except httpx.HTTPError as erro:
            # Timeout: o motor pode ter aceitado e só a resposta se perdeu; o /health diz.
            if isinstance(erro, httpx.TimeoutException) and self._motor_tem_o_job(info.url, job_id):
                return None
            if editor_aberto(erro):
                return "PROJETO_OCUPADO", STUDIO_ABERTO
            if motor_ocupado(erro):
                # o motor também responde OCUPADO quando já está executando ESTE job (POST repetido)
                if self._motor_tem_o_job(info.url, job_id):
                    return None
                return "MOTOR_OCUPADO", f"{info.motor} está ocupado com outro job"
            return "MOTOR_INDISPONIVEL", f"{info.motor} recusou o job: {erro}"
        return None

    def reservar(self, job_id: str, info: CapacidadeInfo) -> None:
        """Põe o job na vaga antes do POST ao motor (com `lock`): ninguém mais pega a vaga durante a rede."""
        if info.pesada:
            self._pesados[info.motor] = job_id
        else:
            self._leves.add(job_id)
        self._despachando.add(job_id)

    def _liberar(self, job_id: str, info: CapacidadeInfo) -> None:
        if self._pesados.get(info.motor) == job_id:
            del self._pesados[info.motor]
        self._leves.discard(job_id)

    def despachar(self, job_id: str, info: CapacidadeInfo) -> None:
        """POST ao motor de um job já reservado (`reservar`). Chamar SEM `lock`: a rede (até 10 s) fica fora dele.

        Motor sem vaga (409 OCUPADO): o job é apagado (nunca chegou a existir para quem pediu, que recebe 409 com
        `tentar_em_s`) em vez de virar um erro que polui a lista de jobs."""
        recusa: tuple[str, str] | None = ("MOTOR_INDISPONIVEL", "erro interno ao entregar o job ao motor")
        try:
            recusa = self._enviar(job_id, info)
        finally:
            with self.lock:
                self._despachando.discard(job_id)
                if recusa:
                    self._liberar(job_id, info)
                    if recusa[0] == "MOTOR_OCUPADO":
                        # Janela conhecida: entre jobs.criar e aqui (o POST, até 10 s) a pasta existe e aparece como
                        # "aceito" (etapa ENTREGANDO) em GET /jobs e no painel; quem pediu ainda não tem o id (recebe 409 com
                        # tentar_em_s). O motor recusou sem começar (se já tinha o job, _enviar devolveu None),
                        # então apagar não deixa nada órfão no motor.
                        self.jobs.remover(job_id)
                    else:
                        self.jobs.marcar_erro(job_id, recusa[0], recusa[1], self.relogio())
        if recusa is None:
            return
        codigo, mensagem = recusa
        if codigo == "MOTOR_OCUPADO":
            raise ApiErro(409, "OCUPADO", f"o {info.motor} está ocupado com outro job; tente de novo em "
                                          f"{TENTAR_EM_S} s", {"tentar_em_s": TENTAR_EM_S})
        if codigo == "PROJETO_OCUPADO":
            raise ApiErro(409, codigo, mensagem, {"job": job_id})
        raise ApiErro(502, "MOTOR_INDISPONIVEL", f"{info.motor} não aceitou o job", {"job": job_id})

    # ---- fila de jobs pesados ------------------------------------------------------------------------------------
    # Uma rodada = (1) com `lock`: expira e lê a fila; (2) sem `lock`: /manifest (se preciso) e /health, uma vez por
    # motor; (3) com `lock`: decide e reserva o job (`_pesados[motor]` + `_despachando`); (4) sem `lock`: POST ao motor.
    # Assim um motor travado atrasa só a fila, nunca /estado, GET /jobs ou POST /jobs dos outros clientes.

    def _esperando(self, status: dict[str, Any], etapa: str) -> None:
        if status.get("etapa") == etapa:  # só grava quando muda (o laço roda a cada poucos segundos)
            return
        try:
            if self.jobs.ler(status["id"]).get("status") == NA_FILA:  # pode ter sido cancelado no meio da rodada
                self.jobs.atualizar(status["id"], self.relogio(), etapa=etapa)
        except ApiErro:
            pass  # pasta apagada no meio da rodada

    def _expirar(self, max_espera_s: float) -> list[dict[str, Any]]:
        agora = self.relogio()
        fila = []
        for status in self.jobs.na_fila():
            try:
                esperou = (agora - datetime.fromisoformat(status["criado_em"])).total_seconds()
            except (KeyError, TypeError, ValueError):
                esperou = max_espera_s + 1  # status malformado: não pode ficar preso na fila para sempre
            if esperou > max_espera_s:
                # quanto esperou, o limite e o último motivo da espera (ex.: GPU), para não sumir calado
                motivo = status.get("etapa") or "motor fora do ar ou GPU sempre ocupada"
                horas = f"{esperou / 3600:.1f}".replace(".", ",")
                limite = f"{max_espera_s / 3600:g}".replace(".", ",")
                mensagem = (f"esperou {horas} h na fila sem rodar (limite de {limite} h, STUDIO_FILA_MAX_H); "
                            f"último motivo: {motivo}")
                try:
                    self.jobs.marcar_erro(status["id"], "FILA_EXPIRADA", mensagem, agora)
                except ApiErro:
                    pass
            else:
                fila.append(status)
        return fila

    def _motivo(self, status: dict[str, Any], info: CapacidadeInfo | None, saude: dict[str, Any] | None,
                janela: JanelaProducao, margem_mb: int) -> str | None:
        """None se o job pode ir para o motor agora; senão o que ele está esperando."""
        if info is None:
            return f"aguardando o {status['motor']} ficar disponível"
        if info.vram_mb > 0:
            libera = janela.liberacao(self.relogio(), status.get("estimativa_s", 0))
            if libera:
                return f"{ESPERA_JANELA} ({libera.isoformat()})"
        if saude is None:
            return f"aguardando o {info.motor} responder"
        if info.vram_mb > 0 and self._falta_vram(info, saude, margem_mb):
            return ESPERA_VRAM
        return None

    def avancar_fila(self, janela: JanelaProducao, margem_mb: int, max_espera_s: float,
                     intervalo_minimo_s: float = 0.0) -> None:
        """Manda para o motor o 1º da fila que pode rodar agora (um pesado por motor; jobs de GPU grande (≥1 GB)
        continuam um de cada vez; um despacho por rodada). Chamar FORA de `lock`."""
        if time.monotonic() - self._ultima_rodada < intervalo_minimo_s:
            return
        if not self._rodada.acquire(blocking=False):
            return  # outra rodada em andamento já vai cuidar disso
        try:
            self._ultima_rodada = time.monotonic()
            escolhido = self._decidir(janela, margem_mb, max_espera_s)
            if escolhido is None:
                return
            job_id, info = escolhido
            recusa: tuple[str, str] | None = ("MOTOR_INDISPONIVEL", "erro interno ao entregar o job ao motor")
            try:
                recusa = self._enviar(job_id, info)  # (4)
            except Exception as falha:  # qualquer falha (não só HTTP) precisa liberar a vaga
                log.exception("erro ao entregar %s ao %s", job_id, info.motor)
                recusa = ("MOTOR_INDISPONIVEL", f"{info.motor}: {falha}")
            finally:
                with self.lock:
                    self._despachando.discard(job_id)
                    if recusa:
                        self._liberar(job_id, info)
                        try:
                            if recusa[0] == "MOTOR_OCUPADO":  # passageiro: volta para a fila, no mesmo lugar
                                # o motor descansa TENTAR_EM_S: a próxima rodada tenta os jobs de outros motores
                                self._ocupado_ate[info.motor] = self.relogio() + timedelta(seconds=TENTAR_EM_S)
                                self._voltar_para_fila(job_id)
                            else:
                                self.jobs.marcar_erro(job_id, recusa[0], recusa[1], self.relogio())
                        except Exception:
                            log.exception("não consegui marcar %s como erro", job_id)
                    else:
                        self._ocupado_ate.pop(info.motor, None)
        finally:
            self._rodada.release()
            self.cancelar_esgotados()

    def _em_descanso(self, motor: str, agora: datetime) -> bool:
        """Com `lock`. O motor respondeu 409 OCUPADO há menos de TENTAR_EM_S (limpa o prazo vencido)."""
        ate = self._ocupado_ate.get(motor)
        if ate is None:
            return False
        if agora >= ate:
            del self._ocupado_ate[motor]
            return False
        return True

    def _voltar_para_fila(self, job_id: str) -> None:
        """Com `lock`. O job foi reservado (aceito) mas o motor estava sem vaga: espera de novo na fila."""
        if self.jobs.ler(job_id).get("status") == "aceito":
            self.jobs.atualizar(job_id, self.relogio(), status=NA_FILA, etapa=MOTOR_OCUPADO)

    def _decidir(self, janela: JanelaProducao, margem_mb: int,
                 max_espera_s: float) -> tuple[str, CapacidadeInfo] | None:
        with self.lock:  # (1)
            fila = self._expirar(max_espera_s)
            if not fila:
                return None
            ocupados = dict(self._pesados)  # motor → job; foto para comparar em (3)
        # (2) rede sem `lock`, uma vez por motor
        if any(self.registro.info(s["capacidade"], s["motor"]) is None for s in fila):
            self.registro.atualizar()
        saudes: dict[str, dict[str, Any] | None] = {}

        def saude_do(motor: str | None) -> dict[str, Any] | None:
            url = self.registro.url_do_motor(motor) if motor else None
            if url is None:
                return None
            if url not in saudes:
                saudes[url] = self._saude(url)
            return saudes[url]

        saude_ocupado = {m: saude_do(m) for m in ocupados}
        infos = {s["id"]: self.registro.info(s["capacidade"], s["motor"]) for s in fila}
        for s in fila:
            if infos[s["id"]] is not None:
                saude_do(s["motor"])

        def em_cache(motor: str) -> dict[str, Any] | None:  # (3) não faz rede: motor sem resposta = None
            return saudes.get(self.registro.url_do_motor(motor) or "")

        with self.lock:  # (3)
            if self._pesados != ocupados:
                return None  # alguma vaga mudou de dono entre (1) e (3): decide na próxima rodada
            for motor, job_id in ocupados.items():
                try:
                    ativo = self.verificar(job_id, {motor: saude_ocupado[motor]})
                    ativo = ativo if ativo["status"] not in ESTADOS_FINAIS else None
                except ApiErro:
                    ativo = None
                except Exception:  # status.json ilegível: segura a vaga (seguro) e registra
                    log.exception("não consegui ler o job pesado atual %s", job_id)
                    continue
                if not ativo:
                    self._pesados.pop(motor, None)  # o verificar pode já ter liberado (teto)
            agora = self.relogio()
            for status in fila:
                info = infos[status["id"]]
                if self._em_descanso(status["motor"], agora):
                    self._esperando(status, MOTOR_OCUPADO)  # o motor recusou há pouco (409): pula, tenta os outros
                    continue
                if status["motor"] in self._pesados:
                    # sem o id do outro job: a etapa chega a clientes externos (MCP)
                    self._esperando(status, ESPERA_PESADO)
                    continue
                if info and info.vram_mb >= VRAM_GRANDE_MB and self._gpu_grande_de_outro(status["motor"]):
                    self._esperando(status, GPU_DE_OUTRO_MOTOR)  # sem id de job: a etapa chega ao MCP
                    continue
                try:
                    if self.jobs.ler(status["id"]).get("status") != NA_FILA:
                        continue  # cancelado ou expirado no meio da rodada
                    motivo = self._motivo(status, info, em_cache(status["motor"]) if info else None,
                                          janela, margem_mb)
                    if motivo:
                        self._esperando(status, motivo)
                        continue
                    self.jobs.atualizar(status["id"], self.relogio(), status="aceito", etapa=ENTREGANDO,
                                        despachado_em=self.relogio().isoformat())
                except ApiErro:
                    continue
                except Exception:  # um job estranho não pode travar a fila inteira
                    log.exception("erro avaliando %s na fila", status.get("id"))
                    continue
                self._pesados[status["motor"]] = status["id"]
                self._despachando.add(status["id"])
                return status["id"], info
        return None

    # ---- previsão de início dos jobs na fila (estimativa; sem rede) -------------------------------------------------

    def _restante_s(self, job_id: str, agora: datetime) -> float | None:
        """Quanto falta para o job pesado de uma vaga terminar, pela estimativa dele; None se não dá para saber."""
        try:
            status = self.jobs.ler(job_id)
            estimativa = status.get("estimativa_s") or 0
            inicio = datetime.fromisoformat(status.get("despachado_em") or status["criado_em"])
        except (ApiErro, OSError, KeyError, TypeError, ValueError):
            return None
        if status.get("status") in ESTADOS_FINAIS:
            return 0.0
        if not estimativa:
            return None
        return max(0.0, estimativa - (agora - inicio).total_seconds())

    def previsoes(self, janela: JanelaProducao) -> dict[str, str | None]:
        """id → previsão de início (ISO) de cada job na fila: o que falta do pesado atual do motor + as estimativas
        dos que estão à frente na fila do mesmo motor (+ o pesado de GPU grande de outro motor, para os grandes),
        empurrado para o fim da janela da produção se cair nela. None se algo à frente não tem estimativa, se a GPU
        está ocupada pela produção ou se o motor não está no registro. Sem rede; segura `lock` só para copiar as
        vagas."""
        agora = self.relogio()
        with self.lock:
            pesados = dict(self._pesados)
            descanso = {m: t for m, t in self._ocupado_ate.items() if t > agora}
        livre_em: dict[str, float | None] = {m: self._restante_s(j, agora) for m, j in pesados.items()}
        for motor, ate in descanso.items():  # recusou com 409: a fila só tenta de novo em TENTAR_EM_S
            atual = livre_em.get(motor, 0.0)
            livre_em[motor] = None if atual is None else max(atual, (ate - agora).total_seconds())
        grandes = {m: livre_em[m] for m, j in pesados.items() if self._gpu_grande(j)}
        resultado: dict[str, str | None] = {}
        for status in self.jobs.na_fila():
            motor = status["motor"]
            espera = livre_em.get(motor, 0.0)
            info = self.registro.info(status.get("capacidade", ""), motor)
            if info is not None and info.vram_mb >= VRAM_GRANDE_MB and espera is not None:
                outros = [t for m, t in grandes.items() if m != motor]
                espera = None if None in outros else max([espera, *outros])
            if espera is None or info is None or bloqueio_da_etapa(status.get("etapa")) == "vram":
                resultado[status["id"]] = None
                livre_em[motor] = None  # quem vem atrás também fica sem previsão
                continue
            inicio = agora + timedelta(seconds=espera)
            estimativa = status.get("estimativa_s") or 0
            if info.vram_mb > 0:
                libera = janela.liberacao(inicio, estimativa)
                if libera:
                    inicio = libera
            resultado[status["id"]] = inicio.isoformat()
            livre_em[motor] = (inicio - agora).total_seconds() + estimativa if estimativa else None
        return resultado

    def cancelar(self, job_id: str) -> dict[str, Any]:
        """Cancela um job que ainda está na fila (os que já foram para o motor não param no meio)."""
        status = self.jobs.ler(job_id)
        if status.get("status") != NA_FILA:
            raise ApiErro(409, "NAO_CANCELAVEL", "só dá para cancelar job que ainda está na fila",
                          {"status": status.get("status")})
        return self.jobs.marcar_erro(job_id, "CANCELADO", "cancelado por quem pediu", self.relogio())
