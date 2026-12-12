"""Jobs falsos no disco para os testes do histórico e da cota (o motor não roda)."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

AGORA = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)  # sexta, 12h em São Paulo


def jid(n: int, quando: datetime = AGORA) -> str:
    """Id de job com a data de `quando` (o id começa pela data em UTC) e um sufixo de 4 hex."""
    return f"j_{quando.astimezone(UTC):%Y%m%d_%H%M%S}_{n:04x}"


def job_falso(raiz: Path, job_id: str, capacidade: str, *, criado_em: datetime = AGORA, status: str = "concluido",
              marca: str | None = None, parametros: dict | None = None, saidas: dict[str, bytes] | None = None,
              resultado: dict | None = None, origem: str | None = None, escopo_origem: str | None = "painel",
              cliente: str | None = "painel", motor: str = "motor-x") -> Path:
    """Cria trabalho/<job_id>/ com job.json, status.json e as saídas (nome relativo a saida/ → bytes).
    resultado: grava saida/resultado.json (vídeos)."""
    pasta = raiz / "trabalho" / job_id
    (pasta / "saida").mkdir(parents=True, exist_ok=True)
    saidas = dict(saidas or {})
    if resultado is not None:
        saidas["resultado.json"] = json.dumps(resultado).encode()
    rel = []
    for nome, dados in saidas.items():
        arq = pasta / "saida" / nome
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_bytes(dados)
        rel.append(f"trabalho/{job_id}/saida/{nome}")
    iso = criado_em.isoformat()
    job = {"id": job_id, "capacidade": capacidade, "motor": motor, "entradas": [], "parametros": parametros or {},
           "estimativa_s": 0, "cliente": cliente, "criado_em": iso,
           **({"origem": origem} if origem else {}), **({"escopo_origem": escopo_origem} if escopo_origem else {}),
           **({"marca": marca} if marca else {})}
    st = {"id": job_id, "capacidade": capacidade, "motor": motor, "status": status, "pesada": False,
          "progresso": 1.0 if status == "concluido" else 0.5, "etapa": "", "saidas": rel, "erro": None,
          "estimativa_s": 0, "cliente": cliente, "criado_em": iso, "atualizado_em": iso,
          **({"escopo_origem": escopo_origem} if escopo_origem else {}), **({"marca": marca} if marca else {})}
    (pasta / "job.json").write_text(json.dumps(job), encoding="utf-8")
    (pasta / "status.json").write_text(json.dumps(st), encoding="utf-8")
    return pasta


def inicio_antigo(raiz: Path, quando: datetime = AGORA - timedelta(days=365)) -> None:
    """Grava trabalho/historico-inicio.json como se a limpeza rodasse desde `quando` (sem a carência da implantação)."""
    (raiz / "trabalho").mkdir(parents=True, exist_ok=True)
    (raiz / "trabalho" / "historico-inicio.json").write_text(json.dumps({"inicio": quando.isoformat()}),
                                                             encoding="utf-8")


def dias(n: float) -> timedelta:
    return timedelta(days=n)
