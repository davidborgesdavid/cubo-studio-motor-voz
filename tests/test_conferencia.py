"""Veredito do QC por vídeo: <nome>.qc.json ao lado do mp4 (gravado pelo motor), só vale com sha256 e tamanho iguais."""
import hashlib
import json
import os

import pytest

from studio_api.conferencia import MAX_QC_BYTES, ROTULO_REPROVADA, CacheHash, arquivo_qc, conferencia


def qc(mp4, veredito="REPROVADO", **mudar):
    dados = mp4.read_bytes()
    j = {"previa": mp4.name, "sha256": hashlib.sha256(dados).hexdigest(), "tamanho": len(dados), "veredito": veredito,
         "problemas": ["texto cortado"], "avisos": [],
         **({"rotulo": ROTULO_REPROVADA} if veredito == "REPROVADO" else {}),
         "origem": "previa", "em": "2026-12-08T12:00:00.000Z", **mudar}
    j = {k: v for k, v in j.items() if v is not ...}
    arquivo_qc(mp4).write_text(json.dumps(j), encoding="utf-8")
    return j


@pytest.fixture
def mp4(tmp_path):
    f = tmp_path / ".tmp" / "previa-3.mp4"
    f.parent.mkdir()
    f.write_bytes(b"video-final")
    return f


def test_nome_do_veredito_ao_lado_do_mp4(mp4):
    assert arquivo_qc(mp4) == mp4.parent / "previa-3.qc.json"


@pytest.mark.parametrize("veredito", ["APROVADO", "COM AVISOS", "REPROVADO"])
def test_veredito_que_casa_com_o_arquivo(mp4, veredito):
    qc(mp4, veredito)
    c = conferencia(mp4, CacheHash())
    assert c is not None and c.veredito == veredito and c.reprovada == (veredito == "REPROVADO") and not c.forcado


def test_sem_veredito_e_sem_conferencia(mp4):
    assert conferencia(mp4, CacheHash()) is None


def test_entrega_forcada(tmp_path):
    f = tmp_path / "output-reel-v2.mp4"
    f.write_bytes(b"entrega")
    qc(f, "REPROVADO", origem="entregar", forcado=True)
    c = conferencia(f, CacheHash())
    assert c.forcado and c.reprovada


@pytest.mark.parametrize("mudar", [
    {"sha256": "0" * 64},                      # outro conteúdo
    {"tamanho": 999},                          # outro tamanho
    {"tamanho": True},                         # bool não é número
    {"tamanho": "11"},
    {"previa": "previa-2.mp4"},                # veredito de outra prévia
    {"veredito": "OK"},
    {"veredito": None},
    {"sha256": "ABC"},
    {"sha256": ["x"]},
    {"forcado": "sim"},                        # forcado só true
])
def test_veredito_que_nao_casa_vira_sem_conferencia(mp4, mudar):
    qc(mp4, **mudar)
    assert conferencia(mp4, CacheHash()) is None


@pytest.mark.parametrize("conteudo", [b"[1, 2]", b"{nao json", b"\xff\xfe", b"", b'"texto"'])
def test_json_ilegivel_ou_de_outro_tipo(mp4, conteudo):
    arquivo_qc(mp4).write_bytes(conteudo)
    assert conferencia(mp4, CacheHash()) is None


def test_json_grande_demais_nem_e_lido(mp4):
    j = qc(mp4)
    arquivo_qc(mp4).write_text(json.dumps({**j, "problemas": ["x" * MAX_QC_BYTES]}), encoding="utf-8")
    assert conferencia(mp4, CacheHash()) is None


def test_mp4_regravado_depois_do_veredito(mp4):
    qc(mp4)
    cache = CacheHash()
    assert conferencia(mp4, cache).reprovada
    mp4.write_bytes(b"video-novo!")  # mesmo tamanho não: o hash muda de qualquer jeito
    os.utime(mp4, (5_000, 5_000))
    assert conferencia(mp4, cache) is None


def test_hash_em_cache_por_caminho_tamanho_e_mtime(mp4, monkeypatch):
    qc(mp4)
    cache = CacheHash()
    chamadas = []
    original = cache._calcular
    monkeypatch.setattr(cache, "_calcular", lambda f: chamadas.append(f) or original(f))
    for _ in range(3):
        assert conferencia(mp4, cache).reprovada
    assert len(chamadas) == 1
    os.utime(mp4, (7_000, 7_000))  # mtime mudou: calcula de novo
    conferencia(mp4, cache)
    assert len(chamadas) == 2


def test_sem_veredito_nao_calcula_hash(mp4, monkeypatch):
    cache = CacheHash()
    monkeypatch.setattr(cache, "_calcular", lambda f: pytest.fail("não devia ler o vídeo"))
    assert conferencia(mp4, cache) is None
    qc(mp4, tamanho=1)  # tamanho já não bate: nem lê o vídeo
    assert conferencia(mp4, cache) is None


@pytest.mark.skipif(os.name == "nt", reason="symlink no Windows exige privilégio")
def test_nao_segue_link(mp4, tmp_path):
    real = tmp_path / "fora.qc.json"
    j = qc(mp4)
    arquivo_qc(mp4).unlink()
    real.write_text(json.dumps(j), encoding="utf-8")
    arquivo_qc(mp4).symlink_to(real)
    assert conferencia(mp4, CacheHash()) is None
    arquivo_qc(mp4).unlink()
    qc(mp4)
    link = tmp_path / "link.mp4"
    link.symlink_to(mp4)
    arquivo_qc(link).write_text(json.dumps({**j, "previa": "link.mp4"}), encoding="utf-8")
    assert conferencia(link, CacheHash()) is None


def test_veredito_que_e_pasta_nao_quebra(mp4):
    arquivo_qc(mp4).mkdir()
    assert conferencia(mp4, CacheHash()) is None
