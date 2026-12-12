"""Quadro × veredito do QC (<nome>.qc.json do motor): REPROVADA aparece marcada e não vai para Aprovado nem para o
cliente (na tela e no servidor, pelo painel e pela API do MCP); sem veredito = selo "sem conferência", aprovável;
entrega forçada pelo painel ganha selo."""
import hashlib
import json
import os
import re

import pytest

from falsos import AUTH
from test_painel import OK, painel  # noqa: F401  (fixture do painel)
from test_painel_quadro import PREVIA, V1, _csrf, _post, coluna, mover_direto

ROTULO = "REPROVADA – não enviar ao cliente"
TOKEN_MCP = "m" * 40
MCP = {"Authorization": f"Bearer {TOKEN_MCP}"}


def gravar_qc(mp4, veredito, **extra):
    dados = mp4.read_bytes()
    j = {"previa": mp4.name, "sha256": hashlib.sha256(dados).hexdigest(), "tamanho": len(dados), "veredito": veredito,
         "problemas": ["texto cortado"], "avisos": [], **({"rotulo": ROTULO} if veredito == "REPROVADO" else {}),
         "origem": "previa", **extra, "em": "2026-12-08T12:00:00.000Z"}
    mp4.with_name(mp4.name[:-4] + ".qc.json").write_text(json.dumps(j), encoding="utf-8")


def arq(root, rel):
    return root / "clientes" / "orna" / "projetos" / "p1" / rel


def cartao(html, nome):
    m = re.search(rf'<li class="cartao versao" data-chave="[^"]*{re.escape(nome)}".*?</li>', html, re.S)
    assert m, nome
    return m.group(0)


@pytest.fixture
def reprovada(root, painel):
    gravar_qc(arq(root, ".tmp/previa-1.mp4"), "REPROVADO")
    gravar_qc(arq(root, "entregas/v1.mp4"), "APROVADO", origem="entregar")
    mover_direto(root, PREVIA, "revisao")  # em Revisão interna: Aprovar e Mandar ao cliente apareceriam
    return painel


def test_previa_reprovada_marcada_e_sem_aprovar_nem_mandar_ao_cliente(reprovada):
    html = reprovada.get("/painel/quadro", auth=OK).text
    c = cartao(coluna(html, "revisao"), "previa-1.mp4")
    assert ROTULO in c
    assert 'value="aprovado"' not in c and 'value="cliente"' not in c and "Reprovar" in c
    lateral = reprovada.get("/painel/quadro/versao", params={"chave": PREVIA, "parcial": "1"}, auth=OK).text
    assert ROTULO in lateral and 'value="aprovado"' not in lateral and 'value="cliente"' not in lateral
    assert 'id="reprovar"' in lateral


@pytest.mark.parametrize("para", ["aprovado", "cliente"])
def test_painel_recusa_aprovar_reprovada_no_servidor(reprovada, root, para):
    t = _csrf(reprovada)
    for cab in ({"X-Quadro": "fetch"}, {}):
        r = _post(reprovada, {"chave": PREVIA, "para": para, "de": "revisao", "csrf": t, "confirmado": "1"}, **cab)
        assert r.status_code == 409 and ROTULO in (r.json()["mensagem"] if cab else r.text)
    from studio_api.quadro import Revisoes
    assert Revisoes(root / "trabalho").todas()[PREVIA]["status"] == "revisao"


def test_reprovada_ainda_pode_ser_reprovada_no_quadro(reprovada):
    r = _post(reprovada, {"chave": PREVIA, "para": "reprovado", "csrf": _csrf(reprovada), "motivo": "QC: texto cortado"},
              **{"X-Quadro": "fetch"})
    assert r.status_code == 200 and r.json()["para"] == "reprovado"


def test_sem_veredito_selo_sem_conferencia_e_aprovavel(root, painel):
    gravar_qc(arq(root, "entregas/v1.mp4"), "APROVADO", origem="entregar")
    html = painel.get("/painel/quadro", auth=OK).text
    previa = re.search(r'<details class="antigas">.*?</details>', coluna(html, "produzido"), re.S).group(0)
    assert "sem conferência" in previa and ROTULO not in html  # a prévia (antiga do p1) sem veredito
    assert "sem conferência" not in cartao(coluna(html, "produzido"), "v1.mp4").split("<details")[0]
    mover_direto(root, PREVIA, "revisao")
    t = _csrf(painel)
    r = _post(painel, {"chave": PREVIA, "para": "aprovado", "de": "revisao", "csrf": t, "confirmado": "1"},
              **{"X-Quadro": "fetch"})
    assert r.status_code == 200 and r.json()["para"] == "aprovado"


def test_veredito_de_outro_conteudo_nao_bloqueia(root, painel):
    mp4 = arq(root, ".tmp/previa-1.mp4")
    gravar_qc(mp4, "REPROVADO")
    mp4.write_bytes(b"MP4")  # regravado depois do veredito: o veredito não é deste arquivo
    os.utime(mp4, (1_500, 1_500))  # prévia recente (< 10 s) ainda não aparece no quadro
    mover_direto(root, PREVIA, "revisao")
    lateral = painel.get("/painel/quadro/versao", params={"chave": PREVIA, "parcial": "1"}, auth=OK).text
    assert ROTULO not in lateral and "sem conferência" in lateral and 'value="aprovado"' in lateral


def test_entrega_forcada_pelo_painel_tem_selo(root, painel):
    gravar_qc(arq(root, "entregas/v1.mp4"), "REPROVADO", origem="entregar", forcado=True)
    html = painel.get("/painel/quadro", auth=OK).text
    assert "forçada pelo painel" in cartao(coluna(html, "produzido"), "v1.mp4")


# --- API do quadro (o MCP lê e move) --------------------------------------------------------------------------

@pytest.fixture
def api(montar, root, painel):
    gravar_qc(arq(root, ".tmp/previa-1.mp4"), "REPROVADO")
    mover_direto(root, PREVIA, "revisao")
    app, _ = montar(token_mcp=TOKEN_MCP)
    return app


def test_api_lista_o_veredito(api):
    versoes = {v["versao"]: v for v in api.get("/revisao", params={"cliente": "orna"}, headers=MCP).json()["versoes"]}
    assert versoes["previa-1.mp4"]["qc"] == "REPROVADO" and versoes["previa-1.mp4"]["aviso_qc"] == ROTULO
    assert versoes["v1.mp4"]["qc"] is None and versoes["v1.mp4"]["aviso_qc"] == "sem conferência"


@pytest.mark.parametrize("cab", [MCP, AUTH])
@pytest.mark.parametrize("para", ["aprovado", "cliente"])
def test_api_recusa_aprovar_reprovada(api, root, cab, para):
    r = api.post("/revisao/mover", headers=cab, json={"cliente": "orna", "projeto": "p1", "versao": "previa-1.mp4",
                                                      "para": para, "quem": "hermes-david"})
    assert r.status_code == 409 and r.json()["codigo"] == "VERSAO_REPROVADA_QC" and ROTULO in r.json()["mensagem"]
    from studio_api.quadro import Revisoes
    assert Revisoes(root / "trabalho").todas()[PREVIA]["status"] == "revisao"
