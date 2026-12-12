"""Cadastro do cliente (escopo "videos", só clientes do token): cliente_ficha, marca, receitas, prancha,
aprovar_cliente e blocos (catálogo e amostra dos blocos HTML aprovados). O motor guarda e valida tudo (pp ficha/marca/receitas-cliente/prancha/aprovar); a central lê o site e
baixa as fontes do Google e o logo por URL com as proteções do trazer_arquivo. O MCP só repassa, põe `quem` (o nome do
token) e mostra a imagem da prancha/catálogo na conversa. Logo nunca é redesenhado; fonte só livre (OFL/Apache) ou a
própria do cliente. A aprovação vale para a prancha que o usuário viu: `hash` dela (ficha/prancha devolvem)."""
from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import TextContent

from .. import blocos as blocos_html
from ..acesso import Acesso
from ..central import Central, ErroEstudio
from ..comum import NA_FILA, Conteudo, achar_folha, imagem_jpeg
from ..config import Settings
from ..links import url_assinada

ESCOPO = "videos"
PREFIXO = "videos-"
LIMITE_LEVE_S = 120.0
ESPERA_ENVIOS_S = 40.0
CITACAO_MAX = 500
FAMILIA = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ]{0,59}$")
CONTROLE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
HASH = re.compile(r"^[0-9a-f]{12,64}$")  # o mesmo padrão do motor (pp aprovar)
ACOES_MARCA = ("sugerir", "gravar", "desfazer")
ACOES_RECEITAS = ("catalogo", "listar", "criar", "ajustar", "remover", "padrao", "favoritar", "desfazer")
# de_cliente: só a vitrine da agência ou o próprio cliente (igual ao motor, receitas-editar.js VITRINE)
VITRINE = ("prospecta", "cubo")
# blocos (fase 2c): o mesmo contrato do motor (pipeline/cli/blocos.js e comandos-remotos.js)
ACOES_BLOCOS = ("catalogo", "amostra")
NIVEIS_BLOCO = ("sobreposto",)  # tela-cheia: fase 3
ZONAS_BLOCO = ("topo", "meio-baixo", "canto-sup-esq", "canto-sup-dir", "canto-inf-esq")
NOME_BLOCO = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
BUSCA_MAX = 80
EM_ANDAMENTO = (*NA_FILA, "rodando")
TRAVADO = ("TRAVADO: outra alteração deste cliente está em andamento; tente de novo em instantes")


def resumo_ficha(f: dict[str, Any]) -> str:
    st = (f.get("aprovacao") or {}).get("status", "?")
    faltam = [k for k, v in (f.get("marca") or {}).items() if isinstance(v, dict) and v.get("estado") == "falta"]
    return (f"{f.get('nome', f.get('cliente'))}: cadastro {st}"
            + (f"; falta {', '.join(faltam)}" if faltam else "") + f". Próximo: {f.get('proximo_passo', '')}")


def traduzir(erro: ErroEstudio) -> ErroEstudio:
    """Trava do cadastro (uma alteração por cliente de cada vez): mensagem clara, sem o caminho da trava."""
    return ErroEstudio(TRAVADO, "TRAVADO") if erro.codigo == "TRAVADO" else erro


def registrar(mcp: MCPServer, central: Central, acesso: Acesso, cfg: Settings) -> None:
    async def liberar(ctx: Context, cliente: str) -> str:
        quem = acesso.exigir(ctx, ESCOPO)
        await acesso.exigir_marca(quem, cliente)
        return quem

    async def rodar(cmd: str, parametros: dict[str, Any], quem: str) -> tuple[dict[str, Any], dict[str, Any]]:
        acesso.contar_job(quem)
        try:
            status = await central.job_leve(PREFIXO + cmd, parametros, quem, min(LIMITE_LEVE_S, cfg.espera_max_s))
        except ErroEstudio as e:
            raise traduzir(e) from None
        saidas = status.get("saidas", [])
        res = next((s for s in saidas if s.endswith("resultado.json")), None)
        return (await central.ler_json(res) if res else {}), status

    async def com_imagem(corpo: dict[str, Any], status: dict[str, Any], dados: dict[str, Any]) -> Conteudo:
        conteudo: Conteudo = [TextContent(type="text", text=json.dumps(corpo, ensure_ascii=False))]
        folha = achar_folha(status.get("saidas", []), dados.get("folha"))
        if folha:
            try:
                img = imagem_jpeg(await central.ler_bytes(folha))
            except ErroEstudio:
                img = None
            if img:
                conteudo.append(img)
        return conteudo

    async def esperar_envios(ids: list[str], quem: str) -> list[dict[str, Any]]:
        fim, prontos = time.monotonic() + ESPERA_ENVIOS_S, []
        for eid in ids:
            while True:
                e = await central.ler_envio(eid, quem)
                if e["estado"] in ("concluido", "erro") or time.monotonic() >= fim:
                    break
                await asyncio.sleep(central.intervalo_s)
            if e["estado"] == "erro":
                raise ErroEstudio(f"DOWNLOAD_FALHOU: {e.get('nome') or eid} não chegou "
                                  f"({(e.get('erro') or {}).get('mensagem') or e['estado']}) — nada foi gravado; tente de novo")
            if e["estado"] != "concluido":
                raise ErroEstudio(f"EM_ANDAMENTO: {e.get('nome') or eid} ainda chegando; consulte "
                                  f"resultado_envio(envio_id=\"{eid}\") e, concluído, grave a marca de novo (nada foi "
                                  "gravado ainda)", "EM_ANDAMENTO")
            prontos.append(e)
        return prontos

    @mcp.tool()
    async def cliente_ficha(ctx: Context, cliente: str) -> dict[str, Any]:
        """Checklist do cadastro do cliente: marca (cores, fontes, logo, CTA: ok/falta/nao_se_aplica), receitas, prancha
        (em dia/velha, com o hash) e aprovação (pendente/aprovado/alterado), com o proximo_passo. Comece e retome o
        cadastro por aqui."""
        quem = await liberar(ctx, cliente)
        dados, _ = await rodar("ficha", {"cliente": cliente}, quem)
        return {**dados, "para_o_usuario": resumo_ficha(dados)}

    @mcp.tool()
    async def marca(ctx: Context, cliente: str, acao: str, site: str | None = None, cores: dict | None = None,
                    fontes: dict | None = None, logo: str | None = None, logo_url: str | None = None,
                    cta: dict | None = None, tema: str | None = None) -> Conteudo:
        """Marca do cliente. acao="sugerir": com `site` (https) lê cores e fontes do site; sem site, a paleta do logo já
        enviado (nada é gravado: mostre e confirme). acao="gravar": tudo de uma vez ou aos poucos — cores {primaria,
        fundo, texto, superficie, texto_secundario, fundo_claro, borda} em #RRGGBB; fontes {titulo, texto} pelo NOME no
        Google Fonts (só livres, OFL/Apache; o estúdio baixa) ou {familia, licenca:"propria"} para a fonte enviada pelo
        cliente; logo = nome do PNG já enviado (enviar_arquivo tipo marca) ou logo_url = link https direto do PNG; cta
        {texto, apoio?, links?}; tema escuro|claro. acao="desfazer": volta a última gravação. Nunca redesenhe o logo."""
        quem = await liberar(ctx, cliente)
        if acao not in ACOES_MARCA:
            raise ErroEstudio(f"ENTRADA_INVALIDA: acao {acao!r} (use {' | '.join(ACOES_MARCA)})")
        if acao == "sugerir" and site:
            if not isinstance(site, str) or not site.startswith("https://") or len(site) > 2000:
                raise ErroEstudio("ENTRADA_INVALIDA: site = link https público")
            acesso.contar_job(quem)  # a central lê o site: conta no limite por hora
            s = await central.marca_site({"quem": quem, "cliente": cliente, "url": site})
            return [TextContent(type="text", text=json.dumps({"sugestao": s, "para_o_usuario":
                    "Sugestão lida do site (nada gravado): confirme as cores e as fontes antes de gravar."},
                    ensure_ascii=False))]
        if acao in ("sugerir", "desfazer"):
            dados, status = await rodar("marca", {"cliente": cliente,
                                                  "acao": "sugerir-logo" if acao == "sugerir" else "desfazer"}, quem)
            return await com_imagem(dados, status, dados)
        pedido: dict[str, Any] = {"cliente": cliente, "acao": "gravar"}
        if cores is not None:
            pedido["cores"] = cores
        if cta is not None:
            pedido["cta"] = cta
        if tema is not None:
            pedido["tema"] = tema
        if logo_url is not None and (not isinstance(logo_url, str) or not logo_url.startswith("https://")
                                     or len(logo_url) > 2000):
            raise ErroEstudio("ENTRADA_INVALIDA: logo_url = link https público direto do PNG")
        if fontes is not None:
            if not isinstance(fontes, dict):
                raise ErroEstudio("ENTRADA_INVALIDA: fontes = {titulo: \"Lexend\", texto: \"Source Sans 3\"}")
            gravar: dict[str, Any] = {}
            google: dict[str, dict[str, Any]] = {}
            for papel, f in fontes.items():
                if isinstance(f, dict) and f.get("licenca") == "propria":
                    gravar[papel] = f
                    continue
                familia = f if isinstance(f, str) else f.get("familia") if isinstance(f, dict) else None
                if not isinstance(familia, str) or not FAMILIA.fullmatch(familia.strip()):
                    raise ErroEstudio(f"ENTRADA_INVALIDA: fontes.{papel} = nome da família no Google Fonts (ex.: \"Lexend\")")
                familia = familia.strip()
                if familia not in google:
                    acesso.contar_job(quem)  # licença + CSS + .woff2 baixados pela central
                    r = await central.fontes_google({"quem": quem, "cliente": cliente, "familia": familia})
                    await esperar_envios([e["id"] for e in r["envios"]], quem)
                    google[familia] = {"familia": familia, "licenca": r["licenca"], "origem": "Google Fonts"}
                gravar[papel] = google[familia]
            pedido["fontes"] = gravar
        if logo_url is not None:
            acesso.contar_job(quem)
            env = await central.trazer_envio({"quem": quem, "cliente": cliente, "nome": f"{cliente}-logo.png",
                                              "tipo": "marca", "url": logo_url})
            e = (await esperar_envios([env["id"]], quem))[0]
            final = str(e.get("nome_final") or "").rsplit("/", 1)[-1]
            if not final.endswith(".png"):
                raise ErroEstudio("ENTRADA_INVALIDA: o logo precisa ser PNG (peça o PNG oficial; nunca redesenhe)")
            pedido["logo"] = final
        elif logo is not None:
            pedido["logo"] = logo
        if len(pedido) == 2:
            raise ErroEstudio("ENTRADA_INVALIDA: nada a gravar (cores, fontes, logo/logo_url, cta, tema)")
        dados, _ = await rodar("marca", pedido, quem)
        dados["para_o_usuario"] = (f"Gravado: {', '.join(dados.get('gravados', []))}."
                                   + (f" Avisos: {'; '.join(dados['avisos'][:3])}." if dados.get("avisos") else ""))
        return [TextContent(type="text", text=json.dumps(dados, ensure_ascii=False))]

    @mcp.tool()
    async def receitas(ctx: Context, cliente: str, acao: str, nome: str | None = None, modelo: str | None = None,
                       de_cliente: str | None = None, opcoes: dict | None = None, favorita: bool | None = None) -> Conteudo:
        """Receitas do cliente. acao: catalogo (modelos com imagem) | listar | criar (nome + modelo: receita global, motor
        para começar do zero, ou receita da vitrine da agência — prospecta, cubo — com de_cliente) | ajustar (nome +
        opcoes) | remover | padrao | favoritar (favorita=true/false) | desfazer. Opção inválida volta ENTRADA_INVALIDA
        com as válidas. Posição da legenda (modelo seca): legenda_pos baixo|centro|topo e, para o ajuste fino,
        legenda_ajuste em px sobre ela (positivo desce, negativo sobe; até ±200, ex.: {"legenda_ajuste": -40} sobe
        40 px). Visual da legenda (seca): legenda_tamanho 46–60 px, legenda_cor e destaque_cor clara | escura |
        primaria | #RRGGBB (ex.: {"legenda_cor": "#FFD400"}). Blocos fixos (seca, todo vídeo da receita): opção
        "blocos" = lista de blocos HTML APROVADOS, cada um {"bloco": nome, "quando": "inteiro" | "inicio" | "fim",
        "dura": s (1 a 10; só com inicio/fim — inteiro vai do começo ao fim), "parametros": {..}, "zona"?}. Ex.: {"blocos":
        [{"bloco": "preco-de-por", "quando": "fim", "dura": 3, "parametros": {"de": "R$ 197", "por": "R$ 97"}}]}.
        Escolha o bloco em blocos(acao="catalogo") e mostre blocos(acao="amostra") ao usuário antes de gravar.
        Nunca HTML, CSS ou código livre (chave html/css/js/script/codigo é recusada); "blocos": [] tira os fixos.
        Para mudar só um vídeo, use ajustar com "trocar" (ex.: {"blocos": []} tira os fixos só nele) ou "blocos"."""
        quem = await liberar(ctx, cliente)
        if acao not in ACOES_RECEITAS:
            raise ErroEstudio(f"ENTRADA_INVALIDA: acao {acao!r} (use {' | '.join(ACOES_RECEITAS)})")
        if de_cliente is not None and not (isinstance(de_cliente, str) and (de_cliente in VITRINE or de_cliente == cliente)):
            raise ErroEstudio(f"ENTRADA_INVALIDA: de_cliente só aceita a vitrine da agência ({', '.join(VITRINE)}) ou o "
                              "próprio cliente")
        if isinstance(opcoes, dict) and "blocos" in opcoes:  # forma + nada de HTML livre; o conteúdo é do motor
            blocos_html.conferir_fixos(opcoes["blocos"], "opcoes.blocos", vazia=True)
        pedido = {"cliente": cliente, "acao": acao, **{k: v for k, v in {
            "nome": nome, "modelo": modelo, "de_cliente": de_cliente, "opcoes": opcoes,
            "favorita": favorita}.items() if v is not None}}
        dados, status = await rodar("receitas-cliente", pedido, quem)
        return await com_imagem(dados, status, dados)

    @mcp.tool()
    async def prancha(ctx: Context, cliente: str, video_amostra: bool = False) -> Conteudo:
        """Prancha de aprovação: ficha da marca (cores, fontes, logo nos dois fundos) e um quadro de cada receita com a
        marca, como imagem na conversa, com o `hash` dela. video_amostra=true gera também 6 s em mp4 por receita
        (demora mais). Mostre e peça o "aprovado" explícito do usuário; aprove com o hash desta prancha."""
        quem = await liberar(ctx, cliente)
        acesso.contar_job(quem)
        try:
            job_id = await central.criar_job(PREFIXO + "prancha", {"cliente": cliente,
                                                                   "video_amostra": bool(video_amostra)}, cliente=quem)
            status = await central.esperar(job_id, cfg.espera_max_s)
        except ErroEstudio as e:
            raise traduzir(e) from None
        if status["status"] in ("erro", "falhou"):
            erro = status.get("erro") or {}
            raise traduzir(ErroEstudio(f"{erro.get('codigo') or 'ERRO'}: a prancha falhou: "
                                       f"{erro.get('mensagem') or status['status']}", erro.get("codigo")))
        if status["status"] != "concluido":
            return [TextContent(type="text", text=json.dumps({"job_id": job_id, "status": status["status"],
                    "aviso": "a prancha ainda está sendo gerada: chame resultado_video com este job_id"},
                    ensure_ascii=False))]
        res = next((s for s in status.get("saidas", []) if s.endswith("resultado.json")), None)
        dados = await central.ler_json(res) if res else {}
        corpo = {"job_id": job_id, "prancha": dados.get("prancha"), "hash": dados.get("hash"),
                 "amostras": dados.get("amostras", []),
                 "para_o_usuario": "Esta é a prancha da marca e das receitas. Está aprovado? (responda \"aprovado\" "
                                   "para liberar as entregas, ou diga o que mudar)"}
        return await com_imagem(corpo, status, dados)

    def link(caminho: str) -> str:
        return url_assinada(cfg.segredo_links.get_secret_value(), cfg.url_publica, caminho, cfg.link_horas)

    def checar_blocos(acao: str, busca: str | None, nivel: str | None, bloco: str | None,
                      parametros: dict | None, zona: str | None) -> dict[str, Any]:
        """A forma do pedido (o motor confere o resto: catálogo, esquema, zona do bloco) → as opções do job."""
        if acao not in ACOES_BLOCOS:
            raise ErroEstudio(f"ENTRADA_INVALIDA: acao {acao!r} (use {' | '.join(ACOES_BLOCOS)})")
        if acao == "catalogo":
            if any(x is not None for x in (bloco, parametros, zona)):
                raise ErroEstudio("ENTRADA_INVALIDA: bloco, parametros e zona são da amostra; o catalogo aceita busca "
                                  "e nivel")
            if busca is not None and (not isinstance(busca, str) or len(busca) > BUSCA_MAX
                                      or any(unicodedata.category(c) in ("Cc", "Cf") for c in busca)):
                raise ErroEstudio(f"ENTRADA_INVALIDA: busca = texto de uma linha, até {BUSCA_MAX} caracteres "
                                  "(ex.: \"preço\", \"whatsapp\")")
            if nivel is not None and nivel not in NIVEIS_BLOCO:
                raise ErroEstudio(f"ENTRADA_INVALIDA: nivel {nivel!r} — use {' | '.join(NIVEIS_BLOCO)} (tela cheia "
                                  "entra depois)")
            return {k: v for k, v in (("busca", busca), ("nivel", nivel)) if v is not None}
        if busca is not None or nivel is not None:
            raise ErroEstudio("ENTRADA_INVALIDA: busca e nivel são do catalogo; a amostra aceita bloco, parametros e zona")
        if not isinstance(bloco, str) or not NOME_BLOCO.fullmatch(bloco):
            raise ErroEstudio("ENTRADA_INVALIDA: bloco = o nome de um bloco do catálogo (minúsculas, números e hífen, "
                              "ex.: \"preco-de-por\"); veja blocos(acao=\"catalogo\")")
        if zona is not None and zona not in ZONAS_BLOCO:
            raise ErroEstudio(f"ENTRADA_INVALIDA: zona {zona!r} — use {' | '.join(ZONAS_BLOCO)} (uma das zonas do bloco)")
        blocos_html.conferir_parametros(parametros)
        return {k: v for k, v in (("bloco", bloco), ("parametros", parametros), ("zona", zona)) if v is not None}

    @mcp.tool()
    async def blocos(ctx: Context, cliente: str, acao: str, busca: str | None = None, nivel: str | None = None,
                     bloco: str | None = None, parametros: dict | None = None, zona: str | None = None) -> Conteudo:
        """Blocos HTML APROVADOS (preço de/por, oferta…) que entram sobre o vídeo — nunca HTML, CSS ou código livre.
        acao: catalogo (busca? em português, ex.: "preço", "desconto"; nivel? "sobreposto") devolve os blocos com o
        esquema (parametros: tipo, max, obrigatorio, padrao, cadastro = campo da ficha do cliente que preenche;
        zonas; duracao; minimo) e a imagem de referência em marca neutra | amostra (bloco + parametros? + zona?)
        devolve um quadro 1080×1920 do bloco no ar com a MARCA DO CLIENTE (sem parametros: padrões + exemplo do
        esquema; exemplo_usado diz quais). Fluxo: busque no catalogo, mostre a amostra ao usuário com os valores
        dele e só depois use no ajustar (mudancas "blocos", por vídeo) ou nas receitas (opcoes "blocos", fixos de
        todo vídeo). `pendencias` da amostra = o que resolver antes de usar, ex.: contraste baixo da cor primária
        da marca no bloco → sugira "cor": "escura" (ou "clara") nos parametros e mostre a amostra de novo.
        `ligados`: false = blocos desligados no servidor; avise o usuário (vídeo com bloco não sai até religarem).
        Bloco inexistente, parâmetro fora do esquema ou zona que o bloco não aceita voltam ENTRADA_INVALIDA com o
        válido."""
        quem = await liberar(ctx, cliente)
        opcoes = checar_blocos(acao, busca, nivel, bloco, parametros, zona)
        if acao == "catalogo":
            dados, status = await rodar("blocos-catalogo", {"cliente": cliente, **opcoes}, quem)
            if not any(s.endswith("resultado.json") for s in status.get("saidas", [])) \
                    or not isinstance(dados.get("blocos"), list):
                raise ErroEstudio("SAIDA_INVALIDA: o catálogo dos blocos voltou sem a lista (resultado.json) — tente "
                                  "de novo; se repetir, chame um humano", "SAIDA_INVALIDA")
            lista = dados["blocos"]
            corpo: dict[str, Any] = {
                "blocos": lista, "ligados": dados.get("ligados"),
                "para_o_usuario": (f"{len(lista)} bloco(s) aprovado(s). Escolha um e veja a amostra com a sua marca "
                                   "antes de usar." if lista else "Nenhum bloco aprovado com essa busca; tente outras "
                                   "palavras ou o catálogo inteiro (sem busca).")}
            blocos_html.avisar_desligados(corpo, dados)
            return await blocos_html.com_imagem(central, link, corpo, status, dados)
        # amostra: pesada (Chrome), como a prancha
        acesso.contar_job(quem)
        try:
            job_id = await central.criar_job(PREFIXO + "blocos-amostra", {"cliente": cliente, **opcoes}, cliente=quem)
            status = await central.esperar(job_id, cfg.espera_max_s)
        except ErroEstudio as e:
            raise traduzir(e) from None
        if status["status"] in ("erro", "falhou"):
            erro = status.get("erro") or {}
            raise traduzir(ErroEstudio(f"{erro.get('codigo') or 'ERRO'}: a amostra do bloco falhou: "
                                       f"{erro.get('mensagem') or status['status']}", erro.get("codigo")))
        if status["status"] in EM_ANDAMENTO:
            return [TextContent(type="text", text=json.dumps({"job_id": job_id, "status": status["status"],
                    "aviso": "a amostra ainda está sendo gerada: chame resultado_video com este job_id"},
                    ensure_ascii=False))]
        if status["status"] != "concluido":  # cancelado ou outro fim sem amostra
            raise ErroEstudio(f"ERRO: a amostra do bloco não saiu (o job terminou como {status['status']!r}); "
                              "peça de novo", "ERRO")
        return await blocos_html.resposta_amostra(central, link, status)

    @mcp.tool()
    async def aprovar_cliente(ctx: Context, cliente: str, citacao: str, hash: str | None = None,
                              receitas: list[str] | None = None, desfazer: bool = False) -> dict[str, Any]:
        """Registra o "aprovado" do usuário (SÓ depois de ele dizer explicitamente, olhando a prancha). citacao = as
        palavras dele. hash = o hash da prancha que ele viu (devolvido pela última prancha; obrigatório para aprovar).
        receitas = quais aprovar (padrão: todas). desfazer=true volta à aprovação anterior (citacao = o pedido dele;
        sem hash). Recusa se faltar cores, fontes ou logo, ou se a marca mudou depois da prancha."""
        quem = await liberar(ctx, cliente)
        txt = citacao.strip() if isinstance(citacao, str) else ""
        if not txt or len(txt) > CITACAO_MAX or CONTROLE.search(txt):
            raise ErroEstudio(f"ENTRADA_INVALIDA: citacao = as palavras do usuário (1 a {CITACAO_MAX} caracteres); só "
                              "aprove depois do \"aprovado\" explícito dele")
        pedido: dict[str, Any] = {"cliente": cliente, "acao": "desfazer" if desfazer else "aprovar", "citacao": txt}
        if not desfazer:
            if not isinstance(hash, str) or not HASH.fullmatch(hash):
                raise ErroEstudio("ENTRADA_INVALIDA: hash = o hash da prancha que o usuário viu (12+ caracteres, da "
                                  "última chamada a prancha); gere a prancha, mostre e espere o \"aprovado\"")
            pedido["hash"] = hash
            if receitas is not None:
                pedido["receitas"] = receitas
        pedido["quem"] = quem
        dados, _ = await rodar("aprovar", pedido, quem)
        return {**dados, "para_o_usuario": "Aprovação desfeita." if desfazer else
                f"Aprovado ({dados.get('status')}): as entregas de {cliente} estão liberadas."}
