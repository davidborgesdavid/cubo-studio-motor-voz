"""Reserva do envio: download https com anti-SSRF (DNS antes de cada salto, redirecionamento à mão, IP do par)."""
import hashlib

import httpx
import pytest

from studio_api import trazer as T
from studio_api.erros import ApiErro

DNS = {"exemplo.com": ["93.184.216.34"], "cdn.exemplo.com": ["93.184.216.35"], "interno": ["10.0.0.5"],
       "rebind": ["93.184.216.36", "127.0.0.1"]}


def resolver(host, porta, **kw):
    if host not in DNS:
        raise OSError("sem DNS")
    return [(2, 1, 6, "", (ip, porta)) for ip in DNS[host]]


def cliente(rota):
    return httpx.Client(transport=httpx.MockTransport(rota))


def baixar(url, destino, limite=100, rota=lambda req: httpx.Response(200, content=b"abc")):
    return T.baixar(url, destino, limite, cliente(rota), resolver=resolver, exigir_par=False)


def test_ip_publico():
    assert T.ip_publico("8.8.8.8")
    for ip in ("10.0.0.1", "127.0.0.1", "169.254.169.254", "::1", "fd00::1", "100.64.0.1", "0.0.0.0", "224.0.0.1"):
        assert not T.ip_publico(ip), ip


def test_baixa_https_publico(tmp_path):
    total, sha = baixar("https://exemplo.com/v.mp4", tmp_path / "a")
    assert (total, sha) == (3, hashlib.sha256(b"abc").hexdigest())
    assert (tmp_path / "a").read_bytes() == b"abc"


@pytest.mark.parametrize("url", ["http://exemplo.com/a", "https://exemplo.com:8443/a", "ftp://exemplo.com/a",
                                 "https://interno/a", "https://rebind/a", "https://user:pw@exemplo.com/a",
                                 "https://10.0.0.5/a", "https://nao-existe/a"])
def test_recusa_url(url, tmp_path):
    with pytest.raises(ApiErro) as e:
        baixar(url, tmp_path / "a")
    assert e.value.codigo == "URL_PROIBIDA"
    assert not (tmp_path / "a").exists()


def test_redirecionamento_seguido_a_mao_e_conferido(tmp_path):
    pedidos = []

    def rota(req):
        pedidos.append(req.url.host)
        if req.url.host == "exemplo.com":
            return httpx.Response(302, headers={"Location": "https://cdn.exemplo.com/v.mp4"})
        return httpx.Response(200, content=b"video")
    assert baixar("https://exemplo.com/v", tmp_path / "a", rota=rota)[0] == 5
    assert pedidos == ["exemplo.com", "cdn.exemplo.com"]


def test_redirecionamento_para_ip_privado_recusado(tmp_path):
    pedidos = []

    def rota(req):
        pedidos.append(req.url.host)
        return httpx.Response(302, headers={"Location": "https://interno/admin"})
    with pytest.raises(ApiErro) as e:
        baixar("https://exemplo.com/v", tmp_path / "a", rota=rota)
    assert e.value.codigo == "URL_PROIBIDA" and pedidos == ["exemplo.com"]


def test_limite_de_tamanho_e_http_ruim(tmp_path):
    with pytest.raises(ApiErro) as e:
        baixar("https://exemplo.com/v", tmp_path / "a", limite=2)
    assert e.value.codigo == "GRANDE_DEMAIS" and not (tmp_path / "a").exists()
    with pytest.raises(ApiErro) as e:
        baixar("https://exemplo.com/v", tmp_path / "a", rota=lambda req: httpx.Response(403))
    assert e.value.codigo == "DOWNLOAD_FALHOU"


def test_par_conectado_privado_ou_desconhecido_recusado(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "endereco_do_par", lambda r: "10.0.0.9")
    with pytest.raises(ApiErro) as e:
        T.baixar("https://exemplo.com/v", tmp_path / "a", 100, cliente(lambda req: httpx.Response(200, content=b"x")),
                 resolver=resolver, exigir_par=False)
    assert e.value.codigo == "URL_PROIBIDA"
    monkeypatch.setattr(T, "endereco_do_par", lambda r: None)
    with pytest.raises(ApiErro) as e:
        T.baixar("https://exemplo.com/v", tmp_path / "a", 100, cliente(lambda req: httpx.Response(200, content=b"x")),
                 resolver=resolver, exigir_par=True)
    assert e.value.codigo == "URL_PROIBIDA"


def test_servidor_lento_estoura_o_prazo_mesmo_mandando_pouco(tmp_path):
    """1 byte por vez (o relógio anda 20 s a cada consulta): o prazo é conferido a cada leitura, não a cada 1 MB."""
    agora = [0.0]

    def relogio():
        agora[0] += 20
        return agora[0]

    def gotas():
        for _ in range(10):
            yield b"a"
    with pytest.raises(ApiErro) as e:
        T.baixar("https://exemplo.com/v", tmp_path / "a", 100,
                 cliente(lambda req: httpx.Response(200, content=gotas())),
                 resolver=resolver, exigir_par=False, max_s=60, relogio=relogio)
    assert e.value.codigo == "DOWNLOAD_LENTO" and not (tmp_path / "a").exists()


def test_prazo_conta_desde_o_primeiro_salto(tmp_path):
    agora = [0.0]

    def relogio():
        return agora[0]

    def rota(req):
        agora[0] += 50  # cada salto gasta 50 s
        if req.url.host == "exemplo.com":
            return httpx.Response(302, headers={"Location": "https://cdn.exemplo.com/v.mp4"})
        return httpx.Response(200, content=b"video")
    with pytest.raises(ApiErro) as e:
        T.baixar("https://exemplo.com/v", tmp_path / "a", 100, cliente(rota), resolver=resolver, exigir_par=False,
                 max_s=60, relogio=relogio)
    assert e.value.codigo == "DOWNLOAD_LENTO"


def test_nat64_e_proibido():
    for ip in ("64:ff9b::a00:5", "64:ff9b::7f00:1", "64:ff9b:1::a00:5"):  # 10.0.0.5 / 127.0.0.1 pela tradução NAT64
        assert not T.ip_publico(ip), ip


def test_pede_sem_compressao(tmp_path):
    vistos = []

    def rota(req):
        vistos.append(req.headers.get("accept-encoding"))
        return httpx.Response(200, content=b"abc")
    baixar("https://exemplo.com/v", tmp_path / "a", rota=rota)
    assert vistos == ["identity"]
