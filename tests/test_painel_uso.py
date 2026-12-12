"""Uso e cotas (tela global): uso de hoje e dos últimos 30 dias por cliente e o limite editável."""
import json
import re

import pytest

from historico_falsos import AGORA, jid, job_falso
from studio_api.painel.casca import EM_BREVE
from test_painel import HASH, OK, painel  # noqa: F401

FORM = {"content-type": "application/x-www-form-urlencoded"}


@pytest.fixture
def tela(painel, montar, root):  # noqa: F811
    cliente, _ = montar(painel_senha_sha256=HASH, agora=AGORA, cota_padrao=10)
    for n in range(8):
        job_falso(root, jid(n), "falar", marca="orna")
    return cliente


def salvar(tela, **campos):
    t = re.search(r'name="csrf" value="([0-9a-f]+)"', tela.get("/painel/uso", auth=OK).text).group(1)
    return tela.post("/painel/uso", data={"csrf": t, **campos}, headers=FORM, auth=OK, follow_redirects=False)


def test_tabela_com_uso_e_limite(tela):
    html = tela.get("/painel/uso", auth=OK).text
    assert 'data-menu="uso" aria-current="page"' in html and "uso" not in EM_BREVE
    assert '<th scope="row">Orna</th><td class="uso-alerta">8 de 10</td><td>8</td>' in html
    assert 'placeholder="10"' in html
    assert tela.get("/painel/uso").status_code == 401


def test_salvar_e_voltar_ao_padrao(tela, root):
    r = salvar(tela, cliente="orna", limite="250")
    assert r.status_code == 303 and r.headers["location"] == "/painel/uso?salvo=1"
    assert json.loads((root / "trabalho" / "cotas.json").read_text(encoding="utf-8")) == {"orna": 250}
    assert "8 de 250" in tela.get("/painel/uso?salvo=1", auth=OK).text
    salvar(tela, cliente="orna", limite="")
    assert json.loads((root / "trabalho" / "cotas.json").read_text(encoding="utf-8")) == {}
    assert salvar(tela, cliente="orna", limite="abc").status_code == 400
    assert salvar(tela, cliente="orna", limite="0").status_code == 400
    assert salvar(tela, cliente="nada", limite="5").status_code == 400
    r = tela.post("/painel/uso", data={"csrf": "x", "cliente": "orna", "limite": "5"}, headers=FORM, auth=OK)
    assert r.status_code == 403


def test_salvar_nao_trava_o_laco(tela, monkeypatch):
    """I2: o POST (async) grava cotas.json e remonta a tela no threadpool, fora do laço de eventos."""
    import asyncio

    from studio_api.cota import Cota
    no_laco = []
    for nome in ("definir", "situacao"):
        original = getattr(Cota, nome)

        def espiao(*a, _original=original, **k):
            try:
                asyncio.get_running_loop()
                no_laco.append(_original.__name__)
            except RuntimeError:
                pass
            return _original(*a, **k)
        monkeypatch.setattr(Cota, nome, espiao)
    salvar(tela, cliente="orna", limite="250")
    salvar(tela, cliente="orna", limite="abc")
    assert no_laco == []
