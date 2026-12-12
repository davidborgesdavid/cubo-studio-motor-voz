"""Chave da versão e montagem das colunas do quadro (versões + jobs de vídeo da central)."""
import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from studio_api.painel.quadro import achar_por_nome, achar_versao, chave_de, montar_colunas
from studio_api.painel.revisao import versoes
from studio_api.quadro import Revisoes, jobs_de_video

AGORA = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


def cliente(root, nome="orna", projetos=("p1",), entregas=("v1.mp4",), previas=("previa-1.mp4",)):
    c = root / "clientes" / nome
    (c / "projetos").mkdir(parents=True, exist_ok=True)
    (c / "cliente.json").write_text(json.dumps({"nome": nome.title()}))
    t = 1_000
    for p in projetos:
        (c / "projetos" / p / "entregas").mkdir(parents=True)
        (c / "projetos" / p / ".tmp").mkdir()
        (c / "projetos" / p / "video.json").write_text(json.dumps({"receita": "narrado"}))
        for arq in entregas:
            f = c / "projetos" / p / "entregas" / arq
            f.write_bytes(b"mp4")
            t += 10
            os.utime(f, (t, t))
        for arq in previas:
            f = c / "projetos" / p / ".tmp" / arq
            f.write_bytes(b"mp4")
            t += 10
            os.utime(f, (t, t))
    return c


def test_chave_estavel_por_cliente_projeto_tipo_e_arquivo(root):
    cliente(root)
    lista = versoes(root / "clientes")
    assert sorted(chave_de(v) for v in lista) == ["orna/p1/entrega/v1.mp4", "orna/p1/previa/previa-1.mp4"]


def test_achar_versao_so_entre_as_liberadas(root):
    c = cliente(root)
    (c / "projetos" / "p1" / ".tmp" / "render-v1.mp4").write_bytes(b"x")
    (c / "docs").mkdir()
    (c / "docs" / "x.mp4").write_bytes(b"x")
    cd = root / "clientes"
    assert achar_versao(cd, set(), "orna/p1/entrega/v1.mp4").nome == "v1.mp4"
    assert achar_versao(cd, set(), "orna/p1/previa/previa-1.mp4").tipo == "previa"
    for ruim in ["orna/p1/previa/render-v1.mp4", "orna/p1/entrega/nao.mp4", "orna/p1/entrega/../../docs/x.mp4",
                 "orna/../orna/p1/entrega/v1.mp4", "orna/p1/entrega/v1.mp4\0", "orna/p1/outro/v1.mp4",
                 "orna/p1/entrega", "Orna/p1/entrega/v1.mp4", "orna/p1/entrega/v1.mp4/x", "", "../x/y/z/w.mp4",
                 "orna/p1/previa/v1.mp4", "orna/p1/entrega/.v1.mp4", "orna\\p1\\entrega\\v1.mp4"]:
        assert achar_versao(cd, set(), ruim) is None, ruim


def test_achar_versao_recusa_symlink_para_fora(root, tmp_path_factory):
    c = cliente(root)
    fora = tmp_path_factory.mktemp("fora") / "segredo.mp4"
    fora.write_bytes(b"x")
    try:
        os.symlink(fora, c / "projetos" / "p1" / "entregas" / "link.mp4")
    except OSError:
        pytest.skip("sem permissão para criar symlink neste Windows")
    assert achar_versao(root / "clientes", set(), "orna/p1/entrega/link.mp4") is None


def test_achar_por_nome_para_o_mcp(root):
    cliente(root)
    cd = root / "clientes"
    assert chave_de(achar_por_nome(cd, set(), "orna", "p1", "v1.mp4")) == "orna/p1/entrega/v1.mp4"
    assert chave_de(achar_por_nome(cd, set(), "orna", "p1", "previa-1.mp4")) == "orna/p1/previa/previa-1.mp4"
    assert achar_por_nome(cd, set(), "orna", "p1", "../v1.mp4") is None
    assert achar_por_nome(cd, set(), "outro", "p1", "v1.mp4") is None


def job(trabalho, jid, capacidade, status, parametros, erro=None, atualizado=AGORA):
    p = trabalho / jid
    p.mkdir(parents=True)
    (p / "job.json").write_text(json.dumps({"id": jid, "capacidade": capacidade, "parametros": parametros}))
    (p / "status.json").write_text(json.dumps({
        "id": jid, "capacidade": capacidade, "motor": "motor-videos", "status": status, "etapa": "renderizando",
        "progresso": 0.4, "erro": erro, "criado_em": AGORA.isoformat(), "atualizado_em": atualizado.isoformat()}))


def test_jobs_de_video_vao_para_fila_e_produzindo(root):
    t = root / "trabalho"
    pr = {"cliente": "orna", "projeto": "p1"}
    job(t, "j_20261206_140000_0001", "videos-previa", "na_fila", pr)
    job(t, "j_20261206_140000_0002", "videos-entregar", "rodando", pr)
    job(t, "j_20261206_140000_0003", "videos-render", "erro", pr, erro={"codigo": "X", "mensagem": "faltou a narração"})
    job(t, "j_20261206_140000_0004", "videos-previa", "concluido", pr)
    job(t, "j_20261206_140000_0005", "falar", "na_fila", pr)                       # voz não entra
    job(t, "j_20261206_140000_0006", "gerar-imagem", "rodando", pr)            # imagem não entra
    job(t, "j_20261206_140000_0007", "videos-receitas", "rodando", {"cliente": "orna"})  # não produz vídeo
    job(t, "j_20261206_140000_0008", "videos-previa", "erro", pr, erro={"mensagem": "velho"},
        atualizado=AGORA - timedelta(days=2))                                      # erro antigo some
    job(t, "j_20261206_140000_0009", "videos-previa", "na_fila", {"cliente": "../x", "projeto": "p1"})
    (t / "hermes").mkdir()
    (t / "j_20261206_140000_000a").mkdir()                                        # sem status.json
    lista = jobs_de_video(t, AGORA)
    por_id = {j["id"][-4:]: j for j in lista}
    assert sorted(por_id) == ["0001", "0002", "0003"]
    assert por_id["0001"]["coluna"] == "fila" and por_id["0002"]["coluna"] == "produzindo"
    assert por_id["0003"]["coluna"] == "produzindo" and por_id["0003"]["erro"] == "faltou a narração"
    assert por_id["0002"]["comando"] == "entregar" and por_id["0002"]["cliente"] == "orna"


def test_montar_colunas_por_status_e_produzido_recolhe_as_antigas(root):
    cliente(root, entregas=("v1.mp4", "v2.mp4", "v3.mp4"), previas=())
    cliente(root, nome="ldelinda", projetos=("a",), entregas=("v1.mp4",), previas=())
    cd = root / "clientes"
    loja = Revisoes(root / "trabalho")
    loja.mover("ldelinda/a/entrega/v1.mp4", "revisao", "david", agora=AGORA)
    colunas = montar_colunas(versoes(cd), loja.todas(), [], finais=False)
    assert list(colunas) == ["fila", "produzindo", "produzido", "revisao", "cliente"]
    grupos = colunas["produzido"]
    assert len(grupos) == 1                                    # um grupo por projeto
    assert grupos[0].principal.nome == "v3.mp4" and [v.nome for v in grupos[0].antigas] == ["v2.mp4", "v1.mp4"]
    assert [g.principal.nome for g in colunas["revisao"]] == ["v1.mp4"]
    com_finais = montar_colunas(versoes(cd), loja.todas(), [], finais=True)
    assert list(com_finais)[-2:] == ["aprovado", "reprovado"]


def test_montar_colunas_filtra_cliente(root):
    cliente(root)
    cliente(root, nome="ldelinda", projetos=("a",))
    colunas = montar_colunas(versoes(root / "clientes"), {}, [{"id": "j", "coluna": "fila", "cliente": "orna"}],
                             finais=False, cliente="ldelinda")
    assert {g.principal.cliente for g in colunas["produzido"]} == {"ldelinda"}
    assert colunas["fila"] == []


def test_nomes_fora_do_padrao_valem_se_estao_na_listagem(root):
    """Versão com espaço, acento ou maiúscula no nome (do arquivo ou do projeto) é uma versão como outra qualquer."""
    cliente(root, projetos=("Reel Natal",), entregas=("Reel final.mp4", "versão.mp4"), previas=("previa-Ç 1.mp4",))
    cd = root / "clientes"
    for chave in ["orna/Reel Natal/entrega/Reel final.mp4", "orna/Reel Natal/entrega/versão.mp4",
                  "orna/Reel Natal/previa/previa-Ç 1.mp4"]:
        v = achar_versao(cd, set(), chave)
        assert v is not None and chave_de(v) == chave, chave
    assert achar_por_nome(cd, set(), "orna", "Reel Natal", "Reel final.mp4") is not None
    for ruim in ["orna/Reel Natal/entrega/../versão.mp4", "orna/../entrega/versão.mp4", "orna/./entrega/versão.mp4",
                 "orna/Reel Natal/entrega/versão.mp4\0", "orna/Reel Natal/entrega/a\versão.mp4",
                 "orna/Reel Natal/entrega/nao existe.mp4"]:
        assert achar_versao(cd, set(), ruim) is None, ruim


def test_jobs_de_video_para_de_ler_nos_concluidos_antigos(root, monkeypatch):
    import studio_api.quadro as q
    t = root / "trabalho"
    pr = {"cliente": "orna", "projeto": "p1"}
    job(t, "j_20261206_140000_0001", "videos-previa", "na_fila", pr)
    job(t, "j_20261201_100000_0002", "videos-previa", "concluido", pr)   # concluído de 5 dias atrás: para aqui
    for i in range(20):
        job(t, f"j_20261120_1000{i:02d}_0003", "videos-previa", "concluido", pr)
    lidos = []
    real = q._ler
    monkeypatch.setattr(q, "_ler", lambda arq: (lidos.append(arq.parent.name), real(arq))[1])
    assert [j["id"] for j in jobs_de_video(t, AGORA)] == ["j_20261206_140000_0001"]
    assert not any(n.startswith("j_20261120") for n in lidos)


def test_erro_sai_de_produzindo_quando_um_job_posterior_igual_conclui(root):
    t = root / "trabalho"
    pr, outro = {"cliente": "orna", "projeto": "p1"}, {"cliente": "orna", "projeto": "p2"}
    erro = {"mensagem": "falhou"}
    job(t, "j_20261206_100000_0001", "videos-previa", "erro", pr, erro=erro)        # refeito depois: some
    job(t, "j_20261206_110000_0002", "videos-previa", "concluido", pr)
    job(t, "j_20261206_100000_0003", "videos-entregar", "erro", pr, erro=erro)      # comando diferente: fica
    job(t, "j_20261206_120000_0004", "videos-previa", "erro", outro, erro=erro)     # concluído é anterior: fica
    job(t, "j_20261206_110000_0005", "videos-previa", "concluido", outro)
    job(t, "j_20261206_100000_0006", "videos-render", "erro", pr, erro=erro)        # posterior falhou também: fica
    job(t, "j_20261206_110000_0007", "videos-render", "erro", pr, erro=erro)
    ids = sorted(j["id"][-4:] for j in jobs_de_video(t, AGORA))
    assert ids == ["0003", "0004", "0006", "0007"]
