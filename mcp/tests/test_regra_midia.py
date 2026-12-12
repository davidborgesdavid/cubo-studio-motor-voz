"""A regra da mídia das versões da central falsa (conftest) é a mesma da central real (studio_api/app.py)."""
import re
from pathlib import Path

import pytest

import conftest

APP = Path(__file__).resolve().parents[2] / "src" / "studio_api" / "app.py"


def regra_da_central() -> re.Pattern:
    """Executa só o trecho `_SEG = ...` / `MIDIA_MCP = re.compile(...)` do app.py da central (sem importar FastAPI)."""
    linhas = APP.read_text(encoding="utf-8").splitlines()
    inicio = next(i for i, ln in enumerate(linhas) if ln.startswith("_SEG = "))
    comeco_regra = next(i for i in range(inicio, len(linhas)) if linhas[i].startswith("MIDIA_MCP = re.compile("))
    fim = next(i for i in range(comeco_regra, len(linhas)) if linhas[i].rstrip().endswith('")'))
    espaco = {"re": re}
    exec("\n".join(linhas[inicio:fim + 1]), espaco)
    return espaco["MIDIA_MCP"]


@pytest.mark.skipif(not APP.is_file(), reason="sem o código da central ao lado (repo separado)")
def test_regra_da_midia_e_a_mesma_da_central():
    assert regra_da_central().pattern == conftest.MIDIA_MCP.pattern


def regra_da_amostra() -> re.Pattern:
    linha = next(ln for ln in APP.read_text(encoding="utf-8").splitlines() if ln.startswith("AMOSTRA_MCP = "))
    espaco = {"re": re}
    exec(linha, espaco)
    return espaco["AMOSTRA_MCP"]


@pytest.mark.skipif(not APP.is_file(), reason="sem o código da central ao lado (repo separado)")
def test_regra_da_amostra_e_a_mesma_da_central():
    assert regra_da_amostra().pattern == conftest.AMOSTRA_MCP.pattern
    assert conftest.mcp_pode_ler("vozes-omni/amostras/compartilhadas/helena/v1.wav", {})
    assert not conftest.mcp_pode_ler("vozes-omni/compartilhadas/helena/referencia.wav", {})
