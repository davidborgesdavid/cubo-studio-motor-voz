# tests/test_api_arquivos.py
import pytest

from falsos import AUTH, MotorFalso, cap, video


def test_le_arquivo_pequeno(montar, root):
    (root / "saida" / "x.json").write_text('{"a": 1}', encoding="utf-8")
    cliente, _ = montar(video())
    resposta = cliente.get("/arquivos/saida/x.json", headers=AUTH)
    assert resposta.status_code == 200
    assert resposta.json() == {"a": 1}


def test_le_inexistente_404(montar):
    cliente, _ = montar(video())
    assert cliente.get("/arquivos/saida/nada.json", headers=AUTH).status_code == 404


def test_envia_para_trabalho(montar, root):
    cliente, _ = montar(video())
    resposta = cliente.put("/arquivos/trabalho/comp/index.html", headers=AUTH, content=b"<html></html>")
    assert resposta.status_code == 200, resposta.text
    assert resposta.json() == {"caminho": "trabalho/comp/index.html", "bytes": 13}
    assert (root / "trabalho" / "comp" / "index.html").read_bytes() == b"<html></html>"


def test_envio_fora_de_trabalho_400(montar):
    cliente, _ = montar(video())
    assert cliente.put("/arquivos/entrada/x.txt", headers=AUTH, content=b"x").status_code == 400


def test_limite_de_tamanho_vale_para_o_envio(montar, root):
    cliente, _ = montar(video(), max_arquivo_mb=1)
    resposta = cliente.put("/arquivos/trabalho/grande.bin", headers=AUTH, content=b"0" * (2 * 1024 * 1024))
    assert resposta.status_code == 400


def test_token_completo_baixa_arquivo_acima_do_limite_com_range(montar, root):
    # links de entrega: o vídeo final passa de max_arquivo_mb; o GET é streaming (FileResponse), sem teto
    (root / "saida" / "grande.bin").write_bytes(b"0123456789" * (200 * 1024))
    cliente, _ = montar(video(), max_arquivo_mb=1)
    assert cliente.get("/arquivos/saida/grande.bin", headers=AUTH).status_code == 200
    r = cliente.get("/arquivos/saida/grande.bin", headers={**AUTH, "Range": "bytes=2-4"})
    assert r.status_code == 206 and r.content == b"234"


def test_token_de_voz_tem_teto_no_download(montar, root):
    voz = {"Authorization": f"Bearer {'z' * 40}"}
    cliente, _ = montar(MotorFalso("motor-voz", "http://motor-voz:8000", [cap("falar", pesada=False)]),
                        max_arquivo_mb=1, token_voz="z" * 40)
    pedido = cliente.post("/jobs", headers=voz, json={"capacidade": "falar"})
    assert pedido.status_code == 202, pedido.text
    job = pedido.json()["id"]
    (root / "trabalho" / job / "saida" / "grande.mp3").write_bytes(b"0" * (2 * 1024 * 1024))
    (root / "trabalho" / job / "saida" / "ok.mp3").write_bytes(b"0" * 10)
    r = cliente.get(f"/arquivos/trabalho/{job}/saida/grande.mp3", headers=voz)
    assert r.status_code == 400 and r.json()["detalhes"]["limite_bytes"] == 1024 * 1024
    assert cliente.get(f"/arquivos/trabalho/{job}/saida/ok.mp3", headers=voz).status_code == 200


def test_arquivos_exigem_token(montar):
    cliente, _ = montar(video())
    assert cliente.get("/arquivos/saida/x.json").status_code == 401


def test_content_length_acima_do_limite_400(montar, root):
    cliente, _ = montar(video(), max_arquivo_mb=1)
    resposta = cliente.put("/arquivos/trabalho/a.bin", headers=AUTH, content=b"0" * (1024 * 1024 + 1))
    assert resposta.status_code == 400
    assert not (root / "trabalho" / "a.bin").exists()


def test_stream_acima_do_limite_aborta_e_limpa(montar, root):
    def pedacos():
        for _ in range(3):
            yield b"0" * (512 * 1024)

    cliente, _ = montar(video(), max_arquivo_mb=1)
    resposta = cliente.put("/arquivos/trabalho/s/a.bin", headers=AUTH, content=pedacos())
    assert resposta.status_code == 400
    assert not (root / "trabalho" / "s" / "a.bin").exists()
    assert list((root / "trabalho" / "s").glob("*")) == []


def test_envio_para_diretorio_400(montar, root):
    (root / "trabalho" / "pasta").mkdir()
    cliente, _ = montar(video())
    assert cliente.put("/arquivos/trabalho/pasta", headers=AUTH, content=b"x").status_code == 400


def test_envio_para_a_propria_trabalho_400(montar):
    cliente, _ = montar(video())
    assert cliente.put("/arquivos/trabalho", headers=AUTH, content=b"x").status_code == 400


@pytest.mark.parametrize("nome", ["job.json", "status.json", "log.txt"])
def test_nomes_reservados_do_job_400(montar, nome):
    cliente, _ = montar(video())
    assert cliente.put(f"/arquivos/trabalho/j_20261112_100000_abcd/{nome}", headers=AUTH, content=b"x").status_code == 400
    assert cliente.put(f"/arquivos/trabalho/j_20261112_100000_abcd/saida/{nome}", headers=AUTH, content=b"x").status_code == 400


def test_nome_reservado_vale_em_qualquer_lugar_de_trabalho(montar):
    cliente, _ = montar(video())
    assert cliente.put("/arquivos/trabalho/comp/status.json", headers=AUTH, content=b"x").status_code == 400
    assert cliente.put("/arquivos/trabalho/Log.txt", headers=AUTH, content=b"x").status_code == 400


def test_pai_que_e_arquivo_400(montar):
    cliente, _ = montar(video())
    assert cliente.put("/arquivos/trabalho/arq.txt", headers=AUTH, content=b"x").status_code == 200
    assert cliente.put("/arquivos/trabalho/arq.txt/filho.txt", headers=AUTH, content=b"x").status_code == 400


def test_nome_reservado_ignora_maiusculas(montar):
    cliente, _ = montar(video())
    assert cliente.put("/arquivos/trabalho/j_20261112_100000_abcd/JOB.JSON", headers=AUTH, content=b"x").status_code == 400
