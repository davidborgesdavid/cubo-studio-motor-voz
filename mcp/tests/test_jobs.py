"""Tarefa 2: meus_jobs — os seus e os das suas marcas, sem ids alheios, com previsão e link da prévia."""
import json
from datetime import UTC, datetime, timedelta

from conftest import TOKEN_JOAO, TOKEN_SEM_VOZ


def _json(r):
    return json.loads(r["content"][0]["text"])


def _job(jid, cap, cliente, status, marca=None, **extra):
    return {"id": jid, "capacidade": cap, "status": status, "etapa": "", "progresso": 0.0, "cliente": cliente,
            "projeto": "reel-1" if marca else None, "criado_em": "2026-12-09T13:00:00+00:00",
            "atualizado_em": "2026-12-09T13:00:00+00:00", "estimativa_s": 1200,
            "previsao_inicio": None, "bloqueado_por": None,
            "marca": marca, **extra}


def test_meus_jobs_filtra_e_esconde_ids_alheios(montar, central):
    inicio = (datetime.now(UTC) + timedelta(minutes=20)).isoformat()
    meu = "j_20261209_130000_aaaa"
    central.lista_jobs = [
        _job(meu, "videos-produzir", "hermes-david", "na_fila", "acme", previsao_inicio=inicio,
             bloqueado_por="motor_ocupado", etapa="aguardando j_20261209_120000_ffff terminar"),
        _job("j_20261209_130000_bbbb", "videos-build", "hermes-joao", "rodando", "acme"),   # marca minha, de outro
        _job("j_20261209_130000_cccc", "videos-build", "hermes-joao", "rodando", "ldelinda"),  # marca alheia
        _job("j_20261209_130000_abab", "videos-render", "hermes-david", "aceito", "acme"),
        _job("j_20261209_130000_dddd", "falar", "hermes-joao", "concluido"),                     # sem marca, de outro
        _job("j_20261209_130000_eeee", "falar", "hermes-david", "concluido")]                    # sem marca, meu
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("meus_jobs"))
    texto = json.dumps(r)
    assert len(r["jobs"]) == 4 and "bbbb" not in texto and "cccc" not in texto and "dddd" not in texto
    fila = next(j for j in r["jobs"] if j.get("job_id") == meu)
    assert fila["cliente"] == "acme" and fila["projeto"] == "reel-1" and fila["comeca_por_volta_de"]
    assert "ffff" not in fila["etapa"] and "começa por volta de" in fila["para_o_usuario"]
    assert any(j.get("de_outra_pessoa") and j["cliente"] == "acme" for j in r["jobs"])
    # os status que a central manda: na_fila, aceito, rodando, concluido, erro
    assert r["resumo"] == {"na_fila": 1, "aceito": 1, "rodando": 1, "concluido": 1}


def test_meus_jobs_concluido_traz_link_da_previa(montar, central):
    _, s = montar()
    s.iniciar()
    jid = _json(s.chamar("produzir", {"cliente": "acme", "fonte": "acme-reel.mov"}))["job_id"]
    central.lista_jobs = [_job(jid, "videos-produzir", "hermes-david", "concluido", "acme")]
    r = _json(s.chamar("meus_jobs"))
    assert r["jobs"][0]["previa"]["url"].startswith("https://studio-mcp.cubosuite.com.br/a/")


def test_meus_jobs_vale_para_voz_ou_videos(montar, central):
    _, joao = montar(TOKEN_JOAO)  # só voz
    joao.iniciar()
    assert not joao.chamar("meus_jobs").get("isError")
    _, outro = montar(TOKEN_SEM_VOZ)  # só imagem
    outro.iniciar()
    r = outro.chamar("meus_jobs")
    assert r["isError"] and "PROIBIDO" in r["content"][0]["text"]


def test_meus_jobs_job_de_outro_token_sem_id_nem_cliente(montar, central):
    """A central manda id e cliente nulos para job que outro token criou (painel, voz): nunca é "meu"; com marca
    liberada aparece como de outra pessoa."""
    central.lista_jobs = [_job(None, "videos-render", None, "rodando", "acme"),
                          _job(None, "falar", None, "concluido")]
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("meus_jobs"))
    assert len(r["jobs"]) == 1  # a fala sem marca, de outro token, não aparece
    job = r["jobs"][0]
    assert job["de_outra_pessoa"] and job["cliente"] == "acme" and "job_id" not in job
