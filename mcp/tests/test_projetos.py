"""Tarefa 4: projetos com versões e links; revisao_listar com link e histórico enxuto."""
import json

from studio_mcp.links import verificar


def _json(r):
    return json.loads(r["content"][0]["text"])


def test_projetos_lista_versoes_com_qc_quadro_e_link(montar, central, cfg):
    central.leves["videos-projetos"] = {"projetos": [
        {"projeto": "velho", "receita": "pergunta", "atualizado_em": "2026-12-01T10:00:00+00:00", "versoes": []},
        {"projeto": "reel-1", "receita": "pergunta", "atualizado_em": "2026-12-09T13:00:00+00:00",
         "versoes": [{"versao": "v1.mp4", "qc": "APROVADO", "status_quadro": "reprovado"},
                     {"versao": "previa-2.mp4", "qc": None, "status_quadro": "produzido"}]}]}
    _, s = montar()
    s.iniciar()
    r = _json(s.chamar("projetos", {"cliente": "acme"}))
    assert [p["projeto"] for p in r["projetos"]] == ["reel-1", "velho"] and r["projetos"][0]["atualizado"] == "09/12 10:00"
    v1, previa = r["projetos"][0]["versoes"]
    assert (v1["qc"], v1["status_quadro"]) == ("APROVADO", "reprovado")
    segredo = cfg.segredo_links.get_secret_value()
    caminho = lambda u: verificar(segredo, u.split("/a/", 1)[1].split("/", 1)[0])
    assert caminho(v1["url"]) == "clientes/acme/projetos/reel-1/entregas/v1.mp4"
    assert caminho(previa["url"]) == "clientes/acme/projetos/reel-1/.tmp/previa-2.mp4"
    assert central.corpos[-1]["parametros"] == {"cliente": "acme"}


def test_projetos_de_marca_alheia_nao_roda(montar, central):
    _, s = montar()
    s.iniciar()
    r = s.chamar("projetos", {"cliente": "ldelinda"})
    assert r["isError"] and "NAO_ENCONTRADO" in r["content"][0]["text"]
    assert not any(c["capacidade"] == "videos-projetos" for c in central.corpos)


def test_revisao_listar_com_link_e_historico_enxuto(montar, central, cfg):
    central.revisao["acme"][0]["historico"] = [
        {"de": "revisao", "para": "aprovado", "quem": "claude-web-david", "via": "mcp",
         "quando": "2026-12-07T17:03:00+00:00", "motivo": None, "arquivo": {"mtime": 1.5, "tamanho": 99}},
        {"de": "aprovado", "para": "reprovado", "quem": "painel", "quando": "2026-12-08T12:00:00+00:00",
         "motivo": "logo cortado", "arquivo": {"mtime": 1.5, "tamanho": 99}}]
    central.revisao["acme"][0]["produzido_em"] = "2026-12-07T16:00:00+00:00"
    _, s = montar()
    s.iniciar()
    v1 = next(v for v in _json(s.chamar("revisao_listar", {"cliente": "acme"}))["versoes"] if v["versao"] == "v1.mp4")
    assert v1["historico"] == ["aprovado por claude-web-david em 07/12 14:03",
                               "reprovado por painel em 08/12 09:00: logo cortado"]
    assert v1["produzido_em"] == "07/12 13:00" and "mtime" not in json.dumps(v1)
    token = v1["url"].split("/a/", 1)[1].split("/", 1)[0]
    assert verificar(cfg.segredo_links.get_secret_value(), token) == "clientes/acme/projetos/reel-1/entregas/v1.mp4"


def test_links_de_projetos_e_revisao_listar_abrem(montar, central):
    # a central falsa aplica as regras de escopo da real: link que daria 403 lá dá 404 aqui
    from conftest import HOST
    central.leves["videos-projetos"] = {"projetos": [
        {"projeto": "reel-1", "receita": "pergunta", "atualizado_em": "2026-12-09T13:00:00+00:00",
         "versoes": [{"versao": "v2.mp4"}, {"versao": "previa-3.mp4"}]}]}
    central.arquivos["clientes/acme/projetos/reel-1/entregas/v2.mp4"] = b"entrega"
    central.arquivos["clientes/acme/projetos/reel-1/.tmp/previa-3.mp4"] = b"previa"
    http, s = montar()
    s.iniciar()
    local = lambda u: u.split("cubosuite.com.br", 1)[1]
    v2, previa = _json(s.chamar("projetos", {"cliente": "acme"}))["projetos"][0]["versoes"]
    assert http.get(local(v2["url"]), headers={"Host": HOST}).content == b"entrega"
    assert http.get(local(previa["url"]), headers={"Host": HOST}).content == b"previa"
    v2 = next(v for v in _json(s.chamar("revisao_listar", {"cliente": "acme"}))["versoes"] if v["versao"] == "v2.mp4")
    assert http.get(local(v2["url"]), headers={"Host": HOST}).status_code == 200


def test_central_falsa_recusa_o_que_a_real_recusa(central):
    from conftest import mcp_pode_ler
    assert not mcp_pode_ler("clientes/acme/cliente.json", {})
    assert not mcp_pode_ler("clientes/acme/projetos/p/.tmp/rascunho.mp4", {})
    assert not mcp_pode_ler("trabalho/j_20261203_120000_0000/saida/x.json", {})  # job que não é dele
    assert mcp_pode_ler("trabalho/j_20261203_120000_0000/saida/x.json", {"j_20261203_120000_0000": {}})
    assert mcp_pode_ler("clientes/acme/projetos/p/.tmp/folha-1.jpg", {})
