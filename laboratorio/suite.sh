#!/usr/bin/env bash
cd /app
echo "SUITE-INICIO central $(nproc) cpus"
uv run --frozen pytest -q -rs -p no:cacheprovider > /tmp/central.log 2>&1; c=$?
grep -E '^(FAILED|ERROR)|passed|failed' /tmp/central.log | tail -40
echo "SUITE-FIM central status=$c"
echo "--- quadro 500 (3x, com tempos)"
for i in 1 2 3; do uv run --frozen pytest -q -p no:cacheprovider --durations=3 "tests/test_painel_quadro.py::test_quadro_com_500_versoes_rapido_e_pequeno" 2>&1 | grep -E 'passed|failed|s call|assert|ms' | head -8; done
echo "SUITE-INICIO mcp"
(cd mcp && uv run --frozen pytest -q -rs -p no:cacheprovider) > /tmp/mcp.log 2>&1; m=$?
grep -E '^(FAILED|ERROR)|passed|failed|SKIPPED' /tmp/mcp.log | tail -40
echo "SUITE-FIM mcp status=$m"
if [ $c -ne 0 ]; then echo "--- falhas da central (detalhe)"; sed -n '/= FAILURES =/,/short test summary/p' /tmp/central.log | tail -150; fi
if [ $m -ne 0 ]; then echo "--- falhas do mcp (detalhe)"; sed -n '/= FAILURES =/,/short test summary/p' /tmp/mcp.log | tail -150; fi
echo LAB-FIM
