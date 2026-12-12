"""Histórico, parte 1: marca no job, cota padrão e historico.json reservado."""
import json
from datetime import UTC, datetime

from falsos import AUTH
from studio_api.config import Settings
from studio_api.jobs import Jobs
from studio_api.registro import CapacidadeInfo

INFO = CapacidadeInfo("falar", "motor-voz", "http://x:8000", True, 5000, {"type": "object"})
AGORA = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)


def test_criar_grava_a_marca_no_job_e_no_status(tmp_path):
    jobs = Jobs(tmp_path)
    status = jobs.criar(INFO, [], {"texto": "oi"}, AGORA, marca="orna")
    pasta = tmp_path / "trabalho" / status["id"]
    assert json.loads((pasta / "job.json").read_text(encoding="utf-8"))["marca"] == "orna"
    assert status["marca"] == "orna" and jobs.ler(status["id"])["marca"] == "orna"


def test_sem_marca_nao_grava_a_chave(tmp_path):
    jobs = Jobs(tmp_path)
    status = jobs.criar(INFO, [], {}, AGORA)
    assert "marca" not in status
    assert "marca" not in json.loads((tmp_path / "trabalho" / status["id"] / "job.json").read_text(encoding="utf-8"))


def test_cota_padrao_e_100(tmp_path):
    assert Settings(root=tmp_path, token="t" * 40).cota_padrao == 100


def test_put_de_historico_json_e_recusado(montar, root):
    cliente, _ = montar()
    (root / "trabalho" / "j_20261212_150000_abcd").mkdir()
    r = cliente.put("/arquivos/trabalho/j_20261212_150000_abcd/historico.json", content=b"{}", headers=AUTH)
    assert r.status_code in (400, 403)


from datetime import timedelta  # noqa: E402

from historico_falsos import AGORA as AGORA_H, jid, job_falso  # noqa: E402
from studio_api import historico as H  # noqa: E402


def test_ler_sem_arquivo_ou_torto_devolve_vazio(tmp_path):
    assert H.ler(tmp_path) == {}
    (tmp_path / H.ARQUIVO).write_text("{torto", encoding="utf-8")
    assert H.ler(tmp_path) == {}
    (tmp_path / H.ARQUIVO).write_text("[1]", encoding="utf-8")
    assert H.ler(tmp_path) == {}


def test_marcar_grava_e_remove_chaves(tmp_path):
    assert H.marcar(tmp_path, guardado=True, titulo="Abertura") == {"guardado": True, "titulo": "Abertura"}
    assert H.marcar(tmp_path, preferida=True)["preferida"] is True
    assert H.marcar(tmp_path, guardado=None, titulo="", preferida=False) == {}
    assert H.ler(tmp_path) == {}


def test_expira_em_30_dias_e_estrela_nunca(root):
    pasta = job_falso(root, jid(1), "falar")
    status = json.loads((pasta / "status.json").read_text(encoding="utf-8"))
    assert H.expira_em(status, {}) == AGORA_H + timedelta(days=30)
    assert H.expira_em(status, {"guardado": True}) is None
    assert H.expira_em({"criado_em": "lixo"}, {}) is None


def test_expira_em_conta_a_carencia_da_implantacao(root):
    """Job de antes da implantação: vence 30 dias depois do início da limpeza, não 30 dias depois de criado."""
    velho = AGORA_H - timedelta(days=60)
    status = {"criado_em": velho.isoformat()}
    assert H.expira_em(status, {}, inicio=AGORA_H) == AGORA_H + timedelta(days=30)
    assert H.expira_em(status, {}, inicio=None) == velho + timedelta(days=30)
    novo = {"criado_em": (AGORA_H + timedelta(days=2)).isoformat()}
    assert H.expira_em(novo, {}, inicio=AGORA_H) == AGORA_H + timedelta(days=32)
