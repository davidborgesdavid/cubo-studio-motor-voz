import pytest

from studio_api.caminhos import resolver
from studio_api.erros import ApiErro


def test_caminho_relativo_ok(tmp_path):
    raiz = tmp_path.resolve()
    assert resolver(raiz, "entrada/a.mp4") == raiz / "entrada" / "a.mp4"


@pytest.mark.parametrize(
    "ruim",
    [
        "",
        ".",
        "/etc/passwd",
        "../fora.txt",
        "entrada/../../fora.txt",
        "C:/Windows/x.txt",
        "entrada\\..\\..\\fora.txt",
        "a\x00b",
        "...",
    ],
)
def test_caminho_invalido(tmp_path, ruim):
    with pytest.raises(ApiErro) as erro:
        resolver(tmp_path.resolve(), ruim)
    assert erro.value.status == 400
    assert erro.value.codigo == "ENTRADA_INVALIDA"
