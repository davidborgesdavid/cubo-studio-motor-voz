"""Motores falsos e constantes para os testes da central."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SP = ZoneInfo("America/Sao_Paulo")
QUINTA_10H = datetime(2026, 11, 12, 10, 0, tzinfo=SP)
QUINTA_12H = datetime(2026, 11, 12, 12, 0, tzinfo=SP)


def cap(nome: str, pesada: bool = True, vram_mb: int = 0) -> dict:
    return {"nome": nome, "pesada": pesada, "vram_mb": vram_mb, "parametros": {"type": "object"}}


class MotorFalso:
    def __init__(self, nome, url, capacidades, vram_livre_mb=None, vivo=True, aceita_jobs=True):
        self.nome = nome
        self.url = url
        self.capacidades = capacidades
        self.vram_livre_mb = vram_livre_mb
        self.vivo = vivo
        self.aceita_jobs = aceita_jobs
        self.jobs_recebidos: list[str] = []
        self.jobs_ativos: set[str] = set()
        self.jobs_cancelados: list[str] = []  # DELETE /jobs/<id> recebidos
        self.modelo_carregado = False
        self.vram_residente_mb = None  # se definido, vai no /health (motor novo); None = motor antigo, sem o campo
        self.health_bruto = None  # se definido, é devolvido como corpo do /health
        self.espiao = None  # chamado com cada requisição recebida (testes de concorrência)
        self.timeout_apos_registrar = False
        self.timeout_sem_registrar = False
        self.falha_jobs = False  # POST /jobs responde 500 (motor quebrado; aceita_jobs=False é o 409 OCUPADO)

    def responder(self, req: httpx.Request) -> httpx.Response:
        if self.espiao:
            self.espiao(req)
        if req.method == "GET" and req.url.path == "/manifest":
            return httpx.Response(200, json={
                "nome": self.nome,
                "versao": "0.0.1",
                "usa_gpu": any(c["vram_mb"] > 0 for c in self.capacidades),
                "capacidades": self.capacidades,
            })
        if req.method == "GET" and req.url.path == "/health":
            if self.health_bruto is not None:
                return httpx.Response(200, json=self.health_bruto)
            gpu = None
            if self.vram_livre_mb is not None:
                gpu = {"vram_livre_mb": self.vram_livre_mb, "vram_total_mb": 12288}
            corpo = {"ok": True, "modelo_carregado": self.modelo_carregado, "ocupado": False, "gpu": gpu,
                     "jobs_ativos": sorted(self.jobs_ativos)}
            if self.vram_residente_mb is not None:
                corpo["vram_residente_mb"] = self.vram_residente_mb
            return httpx.Response(200, json=corpo)
        if req.method == "POST" and req.url.path == "/jobs":
            if self.falha_jobs:
                return httpx.Response(500, json={"codigo": "ERRO_INTERNO", "mensagem": "falhou"})
            if not self.aceita_jobs:
                return httpx.Response(409, json={"codigo": "OCUPADO", "mensagem": "motor ocupado"})
            if self.timeout_sem_registrar:
                raise httpx.ReadTimeout("sem resposta", request=req)
            job_id = json.loads(req.content)["job_id"]
            self.jobs_recebidos.append(job_id)
            self.jobs_ativos.add(job_id)
            if self.timeout_apos_registrar:
                raise httpx.ReadTimeout("sem resposta", request=req)
            return httpx.Response(202, json={"aceito": True})
        if req.method == "DELETE" and req.url.path.startswith("/jobs/"):
            job_id = req.url.path.rsplit("/", 1)[-1]
            self.jobs_cancelados.append(job_id)
            self.jobs_ativos.discard(job_id)
            return httpx.Response(200, json={"cancelado": True})
        return httpx.Response(404)


class RedeFalsa:
    """Transporte httpx que entrega cada requisição ao MotorFalso do host correspondente."""

    def __init__(self, motores: list[MotorFalso]):
        self.motores = motores

    def __call__(self, req: httpx.Request) -> httpx.Response:
        for motor in self.motores:
            if httpx.URL(motor.url).host == req.url.host:
                if not motor.vivo:
                    raise httpx.ConnectError("motor fora do ar", request=req)
                return motor.responder(req)
        raise httpx.ConnectError("host desconhecido", request=req)


def transcricao(vram_livre_mb: int | None = 10000) -> MotorFalso:
    return MotorFalso(
        "motor-transcricao", "http://motor-transcricao:8000",
        [cap("transcrever", pesada=True, vram_mb=4000)], vram_livre_mb=vram_livre_mb,
    )


def video() -> MotorFalso:
    return MotorFalso(
        "motor-video", "http://motor-video:8000",
        [cap("renderizar-hyperframes", pesada=True, vram_mb=0), cap("cortar", pesada=False, vram_mb=0)],
    )


def definir_status(raiz: Path, job_id: str, status: str) -> None:
    """Simula o motor terminando um job."""
    caminho = raiz / "trabalho" / job_id / "status.json"
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    dados["status"] = status
    caminho.write_text(json.dumps(dados), encoding="utf-8")


def gpu(nome: str, capacidade: str, vram_mb: int, vram_livre_mb: int | None = 10000) -> MotorFalso:
    """Motor com uma capacidade pesada que usa `vram_mb` de GPU (ex.: voz 5000, produção de vídeo 512)."""
    return MotorFalso(nome, f"http://{nome}:8000", [cap(capacidade, pesada=True, vram_mb=vram_mb)],
                      vram_livre_mb=vram_livre_mb)
