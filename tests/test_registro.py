import httpx
import pytest

from falsos import MotorFalso, RedeFalsa, cap
from studio_api.erros import ApiErro
from studio_api.registro import Registro


def montar(*motores, padroes=None):
    http = httpx.Client(transport=httpx.MockTransport(RedeFalsa(list(motores))))
    registro = Registro(http, [m.url for m in motores], padroes or {})
    registro.atualizar()
    return registro


def motor(nome, *caps, vivo=True):
    return MotorFalso(nome, f"http://{nome}:8000", list(caps), vivo=vivo)


def test_lista_capacidades_de_todos_os_motores():
    registro = montar(motor("motor-a", cap("transcrever", True, 4000)), motor("motor-b", cap("cortar", False)))
    lista = registro.listar()["capacidades"]
    assert set(lista) == {"transcrever", "cortar"}
    assert lista["transcrever"]["padrao"] == "motor-a"
    assert lista["transcrever"]["motores"]["motor-a"]["vram_mb"] == 4000


def test_resolve_motor_unico_sem_padrao():
    info = montar(motor("motor-a", cap("transcrever", True, 4000))).resolver("transcrever")
    assert (info.motor, info.url, info.pesada, info.vram_mb) == ("motor-a", "http://motor-a:8000", True, 4000)


def test_varios_motores_usam_o_padrao_ou_o_pedido():
    registro = montar(
        motor("motor-a", cap("transcrever")), motor("motor-b", cap("transcrever")),
        padroes={"transcrever": "motor-b"},
    )
    assert registro.resolver("transcrever").motor == "motor-b"
    assert registro.resolver("transcrever", "motor-a").motor == "motor-a"


def test_varios_motores_sem_padrao_exige_motor():
    registro = montar(motor("motor-a", cap("transcrever")), motor("motor-b", cap("transcrever")))
    with pytest.raises(ApiErro) as erro:
        registro.resolver("transcrever")
    assert erro.value.status == 400


def test_capacidade_desconhecida():
    with pytest.raises(ApiErro) as erro:
        montar(motor("motor-a", cap("transcrever"))).resolver("voar")
    assert erro.value.status == 400
    assert erro.value.detalhes["disponiveis"] == ["transcrever"]


def test_motor_que_nao_oferece_a_capacidade():
    with pytest.raises(ApiErro) as erro:
        montar(motor("motor-a", cap("transcrever"))).resolver("transcrever", "motor-x")
    assert erro.value.status == 400


def test_motor_fora_do_ar_vai_para_erros():
    registro = montar(motor("motor-a", cap("transcrever")), motor("motor-b", cap("cortar"), vivo=False))
    assert "cortar" not in registro.listar()["capacidades"]
    assert "http://motor-b:8000" in registro.erros


def test_resolver_reconsulta_quando_nao_conhece_a_capacidade():
    b = motor("motor-b", cap("cortar"), vivo=False)
    registro = montar(b)
    b.vivo = True
    assert registro.resolver("cortar").motor == "motor-b"


def test_info_e_url_do_motor():
    registro = montar(motor("motor-a", cap("transcrever")))
    assert registro.info("transcrever", "motor-a").nome == "transcrever"
    assert registro.info("transcrever", "motor-x") is None
    assert registro.url_do_motor("motor-a") == "http://motor-a:8000"
    assert registro.url_do_motor("motor-x") is None
