# tests/test_arquivos.py
import threading

from motor.arquivos import escrever_json, ler_json


def test_escritas_concorrentes_no_mesmo_arquivo(tmp_path):
    alvo = tmp_path / "status.json"
    escrito = [{"t": t, "i": i} for t in range(8) for i in range(50)]
    erros = []

    def escritor(t):
        try:
            for i in range(50):
                escrever_json(alvo, {"t": t, "i": i})
        except Exception as erro:  # noqa: BLE001
            erros.append(erro)

    threads = [threading.Thread(target=escritor, args=(t,)) for t in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert erros == []
    assert ler_json(alvo) in escrito
    assert list(tmp_path.glob("*.tmp")) == []
    assert list(tmp_path.glob(".*.tmp")) == []
