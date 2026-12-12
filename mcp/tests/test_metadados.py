"""Tarefa 11: título, anotações e descrição de cada parâmetro em todas as ferramentas."""


def _ferramentas(s):
    return {t["name"]: t for t in s.corpo(s.pedir("tools/list"))["result"]["tools"]}


def test_toda_ferramenta_tem_titulo_anotacoes_e_parametros_descritos(montar):
    _, s = montar()
    s.iniciar()
    ferramentas = _ferramentas(s)
    assert len(ferramentas) >= 24
    for nome, f in ferramentas.items():
        assert f.get("title"), nome
        anot = f.get("annotations") or {}
        assert {"readOnlyHint", "destructiveHint", "idempotentHint"} <= set(anot), nome
        for param, prop in f["inputSchema"].get("properties", {}).items():
            assert prop.get("description"), (nome, param)
            assert "title" not in prop, (nome, param)


def test_anotacoes_coerentes(montar):
    _, s = montar()
    s.iniciar()
    f = _ferramentas(s)
    for nome in ("meus_jobs", "listar_vozes", "projetos", "revisao_listar", "resultado_video", "meus_clientes"):
        assert f[nome]["annotations"]["readOnlyHint"] is True, nome
    for nome in ("entregar", "produzir", "ajustar", "falar", "revisao_mover"):
        assert f[nome]["annotations"]["readOnlyHint"] is False, nome
    assert f["cancelar_video"]["annotations"]["destructiveHint"] is True
    assert f["trazer_arquivo"]["annotations"]["openWorldHint"] is True


def test_entregar_pede_confirmacao(montar):
    # entrega ao cliente: muda o mundo lá fora e não se desfaz — o cliente MCP deve confirmar antes
    _, s = montar()
    s.iniciar()
    anot = _ferramentas(s)["entregar"]["annotations"]
    assert anot["destructiveHint"] is True and anot["openWorldHint"] is True and anot["idempotentHint"] is False


def test_sdk_sem_gerente_de_ferramentas_da_erro_claro():
    import pytest
    from studio_mcp.metadados import ferramentas_registradas

    class SdkNovo:
        pass

    with pytest.raises(RuntimeError, match="SDK do MCP mudou"):
        ferramentas_registradas(SdkNovo())


def test_gerente_publico_tem_preferencia():
    from studio_mcp.metadados import ferramentas_registradas

    class Gerente:
        def list_tools(self):
            return ["publica"]

    class SdkFuturo:
        tool_manager = Gerente()

    assert ferramentas_registradas(SdkFuturo()) == ["publica"]
