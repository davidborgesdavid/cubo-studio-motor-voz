"""Ferramentas de vídeo (escopo "videos"): o motor-videos (receitas, projetos, render, entrega), pela central.

Cada Hermes só enxerga os clientes da lista dele (`clientes` em MCP_CLIENTES; "*" = todos) e só os próprios jobs.
"""
from __future__ import annotations

import asyncio
import json
import re
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import TextContent

from .. import blocos as blocos_html
from ..acesso import Acesso
from ..central import Central, ErroEstudio
from ..comum import Conteudo, _instante, achar_folha, aviso_historico, espera_legivel, imagem_jpeg
from ..config import Settings
from ..links import assinar, caminho_versao

ESCOPO = "videos"
PREFIXO = "videos-"
NOME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")
ID_JOB = re.compile(r"j_\d{8}_\d{6}_[0-9a-f]{4}")
# criar_cliente (10/12): o comando leve cliente-novo do motor; nome = texto livre de uma linha (o motor confere igual)
NOME_CLIENTE_MAX = 80
CONTROLE = re.compile(r"[\x00-\x1f\x7f]")
LIMITE_LEVE_S = 30
# Lista FECHADA do que o Hermes pode pedir ao motor de vídeos (os remotos de `pp comandos --json`). Comando novo só
# entra aqui de propósito; apagar (e qualquer outro destrutivo) nunca: é do painel da central. master avulso deixou de
# ser remoto (revisão 08/12): o MCP entrega só pelo entregar (render + master + conferência).
COMANDOS = frozenset({
    "novo", "receitas", "manifesto", "live", "audio", "transcrever", "tomadas", "olhos", "cortes", "camera",
    "narracao", "build", "previa", "render", "entregar", "conferir", "qc-source", "qc-check",
    "qc-fontes", "qc-layout", "rosto", "linha",
})
# comandos que só leem (o resto cria ou muda arquivos do projeto): comandos_video marca cada um com `altera`
SO_LEEM = frozenset({"receitas", "manifesto", "conferir", "qc-source", "qc-check", "qc-fontes", "qc-layout"})
# comandos que têm ferramenta própria com as checagens dela: o `video` recusa e comandos_video marca com a nota
# (entregar: última prévia, versão, quadro, trava por projeto e o "aprovado" do usuário)
POR_FERRAMENTA = {"entregar": "use a ferramenta entregar(cliente, projeto, versao?) depois do \"aprovado\" "
                              "explícito do usuário; o video não entrega"}
# comandos que só fazem sentido num projeto: sem ele, a resposta lista os projetos do cliente
PEDEM_PROJETO = frozenset({"manifesto", "build", "previa", "render", "entregar", "narracao"})
# produzir (peça 2): ferramenta própria, fora da lista do `video`
FONTE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,150}$")      # o nome_final de resultado_envio
# decisão humana, só pelo painel da central (job com origem "painel"): o MCP nunca manda (revisão 08/12 I2)
SO_PAINEL = frozenset({"forcar", "origem"})
PROJETO_PP = re.compile(r"^[a-z0-9][a-z0-9-]{0,99}$")    # o pp novo só aceita [a-z0-9-]
RECEITA = re.compile(r"^[a-z0-9-]{1,60}$")
DECISOES = frozenset({"audio.denoise", "gancho", "roteiro", "cta", "narracao_job", "edicao", "destaques", "cenas",
                      "trocar", "motion", "blocos"})
# ajustar: o que o usuário costuma pedir para trocar depois de ver a prévia (o motor invalida o build e refaz a prévia)
# trocar: opções da receita só neste vídeo ({peça: valor}; null tira todas) — o motor mescla e valida
# blocos: blocos HTML aprovados neste vídeo (lista, null ou {adicionar, mudar, remover}); o MCP confere só a forma
# e recusa HTML livre (blocos.py), o motor confere catálogo, esquema, fala e zona
MUDANCAS = {"gancho": str, "cta": str, "roteiro": (str, list, dict), "destaques": list, "cenas": list, "trocar": dict,
            "motion": dict, "blocos": (list, dict)}
EDICAO = ("descartar", "manter")  # public/ editado à mão no Studio: o usuário decide, nunca o agente sozinho
DECISOES_MAX = 32_000
# motion (11/12): os três arquivos que o modelo escreve (o motor exige os três na 1ª vez; ajustar manda só os que mudaram)
MOTION_ARQUIVOS = ("roteiro_md", "cenas_ts", "video_tsx")
# motion: o motor recusa o pedido (parâmetros) acima de 64 000 caracteres de json.dumps(ensure_ascii=False) (motor/videos.py
# MAX_PEDIDO); o MCP mede os parâmetros inteiros do mesmo jeito (cliente, projeto, receita + decisões, com o escape de aspas,
# quebras de linha e barras do TSX) e para em 63 000, folga de 1 000 para o que a central acrescentar
MOTION_PEDIDO_MAX = 63_000
MOTION_ARQUIVO_MAX = 60_000  # o motor confere igual (e limita o pedido inteiro a 64 000)
# fontes (vários arquivos do mesmo vídeo): sem limite de quantidade — o motor tem as guardas do bruto (1 h de gravação
# somada, disco, tempo). Só o pedido em JSON tem teto (≈ 1.200 nomes de 150 caracteres), como as decisões
FONTES_MAX = 200_000
# Estimativa do produzir (s): a central só a usa para não DESPACHAR um job que tocaria o horário da produção
# (11h15–13h) e para a previsão da fila. 1 h travava a fila desde 10h15; um reel de 1–2 min roda em ~10–20 min na
# receita com bruto, a narrada (sem transcrição/cortes) é mais curta e um ajuste refaz só build + prévia. Se um job
# passar da estimativa, ele segue até o fim (a central não corta) — por isso o valor é conservador, não exato.
ESTIMATIVA_PRODUZIR_S = 1200
ESTIMATIVA_NARRADA_S = 900
ESTIMATIVA_AJUSTE_S = 600
# motion: a prévia rascunho de um vídeo de ~2 min sai em ~1–3 min no servidor (o render final 1920x1080, só na entrega,
# leva ~3–6 min); produzir e ajustar do motion refazem só a prévia
ESTIMATIVA_MOTION_S = 300
AVISO_PENDENTE = ("Faltam decisões deste vídeo. Pergunte ao usuário cada item de `pendencias`, recomendando a "
                  "`sugestao`, e chame produzir de novo com o mesmo cliente/fonte/projeto e `decisoes` = "
                  "{chave: valor} (vídeo de vários arquivos: a mesma lista inteira em `fontes`, ou só o `projeto` — "
                  "nunca só um dos arquivos). "
                  "Roteiro (sugestao null): proponha os cards a partir de contexto.transcricao no formato de "
                  "contexto.formato; mostre o roteiro proposto e espere o ok antes de chamar produzir de novo. "
                  "As etapas feitas não se repetem.")
ROTULO_REPROVADA = "REPROVADA – não enviar ao cliente"  # o mesmo do motor (pp produzir), se ele não mandar
SUFIXO_REPROVADA = "-REPROVADA.mp4"  # o motor só devolve a prévia reprovada com esta marca no nome
AVISO_REPROVADO = ("A prévia foi REPROVADA no controle de qualidade (qc) e não está pronta. O link em "
                   "`previa_reprovada` é só para o usuário ver o problema: mostre a ele com o `rotulo` e os `problemas` "
                   "(e os `avisos`), e não envie ao cliente nem trate como pronta. Faça a `pergunta` e ofereça as "
                   "`saidas` (corrigir e rodar produzir de novo, decidir a edição, ou chamar um humano); o usuário "
                   "decide, nunca você sozinho. Nunca entregue uma prévia reprovada.")
MAIS_ANTIGO = datetime.min.replace(tzinfo=UTC)
ABERTOS = frozenset({"na_fila", "aceito", "rodando"})  # status de job ainda não terminado na central
# o projeto "mudou depois da prévia" só acima disto: o atualizado_em do catálogo (ms) e o mtime do quadro (µs) vêm do
# mesmo arquivo quando a prévia é a última coisa gravada
FOLGA_ATUALIZADO = timedelta(seconds=1)
# entregas em andamento: job_id → (cliente, projeto, versao, status original) para o resultado_video desfazer a
# aprovação se o motor recusar a versão depois da espera do entregar (memória; perde no reinício, o painel resolve)
ENTREGAS_ABERTAS_MAX = 200
AVISO_PREVIA = ("Mostre a prévia na conversa (para_o_usuario + a folha de quadros) com os avisos. Nada foi entregue: "
                "só depois do \"aprovado\" explícito do usuário, entregar(cliente, projeto). Mudanças: ajustar.")


def estimativa_produzir(receita: str | None, decisoes: dict[str, Any], ajuste: bool = False) -> int:
    if receita == "motion" or "motion" in decisoes:
        return ESTIMATIVA_MOTION_S
    if ajuste:
        return ESTIMATIVA_AJUSTE_S
    if receita and "narr" in receita:
        return ESTIMATIVA_NARRADA_S
    return ESTIMATIVA_PRODUZIR_S


def conferir_motion(motion: Any) -> None:
    """decisoes.motion / mudancas.motion: {roteiro_md, cenas_ts, video_tsx} (textos; o motor confere o resto)."""
    if not isinstance(motion, dict) or not motion:
        raise ErroEstudio(f"ENTRADA_INVALIDA: motion = objeto com {', '.join(MOTION_ARQUIVOS)} (textos)")
    fora = sorted(set(motion) - set(MOTION_ARQUIVOS))
    if fora:
        raise ErroEstudio(f"ENTRADA_INVALIDA: motion não tem {fora}; aceita {', '.join(MOTION_ARQUIVOS)}")
    for nome, texto in motion.items():
        if not isinstance(texto, str) or not texto.strip() or len(texto) > MOTION_ARQUIVO_MAX:
            raise ErroEstudio(f"ENTRADA_INVALIDA: motion.{nome} precisa ser um texto não vazio de até "
                              f"{MOTION_ARQUIVO_MAX} caracteres")


def projeto_de(cliente: str, fonte: str) -> str:
    """acme-reel-abril.mov → reel-abril (o envio grava brutos/<cliente>-<nome>.<ext>; o prefixo não se repete)."""
    base = PurePosixPath(fonte).stem
    return base[len(cliente) + 1:] if base.startswith(f"{cliente}-") else base


def eh_previa(v: dict[str, Any]) -> bool:
    tipo = v.get("tipo")
    return tipo == "previa" or (tipo is None and str(v.get("versao") or "").startswith("previa"))


def numero_da_versao(v: dict[str, Any]) -> int:
    """O último número do nome, sem a extensão (o 4 de "mp4" não conta): previa-10.mp4 → 10."""
    numeros = re.findall(r"\d+", PurePosixPath(str(v.get("versao") or "")).stem)
    return int(numeros[-1]) if numeros else -1


def chave_de_ordem(versoes: list[dict[str, Any]]):
    """Mais nova = maior. Todas com `produzido_em` (o mtime que o quadro manda): pela data, comparando instantes (com
    o fuso; texto com deslocamentos diferentes ordena errado) e, no empate, pelo número no nome. Alguma sem data:
    pelo número no nome (previa-10 depois de previa-9), e a data só desempata."""
    def instante(v: dict[str, Any]) -> datetime:
        return _instante(v.get("produzido_em")) or MAIS_ANTIGO

    if all(_instante(v.get("produzido_em")) for v in versoes):
        return lambda v: (instante(v), numero_da_versao(v))
    return lambda v: (numero_da_versao(v), instante(v))


def mais_nova(versoes: list[dict[str, Any]]) -> dict[str, Any]:
    return max(versoes, key=chave_de_ordem(versoes))


def registrar(mcp: MCPServer, central: Central, acesso: Acesso, cfg: Settings) -> None:
    def link(caminho: str) -> str:
        token = assinar(cfg.segredo_links.get_secret_value(), caminho, cfg.link_horas)
        return f"{cfg.url_publica.rstrip('/')}/a/{token}/{PurePosixPath(caminho).name}"

    def frase_previa(url: str, reprovada: bool = False) -> str:
        if reprovada:
            return (f"Prévia REPROVADA no controle de qualidade (só para você ver; não enviar ao cliente): {url} "
                    f"(vale {cfg.link_horas} h)")
        return f"Prévia pronta: {url} (vale {cfg.link_horas} h)"

    def espera(esperar_s: int) -> int:
        return max(0, min(esperar_s, cfg.espera_max_s))

    # uma entrega por (marca, projeto) de cada vez, do começo até o job existir: dois entregar juntos passariam os dois
    # pela checagem de projeto livre antes de qualquer job aparecer no GET /jobs (um processo MCP; a central e o motor
    # ainda conferem do lado deles)
    travas_entrega: dict[tuple[str, str], asyncio.Lock] = {}
    entregas_abertas: OrderedDict[str, tuple[str, str, str, str]] = OrderedDict()

    async def job_do_cliente(job_id: str, nome: str) -> dict[str, Any]:
        try:
            status = await central.ler_job(job_id)
        except ErroEstudio:
            status = {}
        if status.get("cliente") != nome or not str(status.get("capacidade", "")).startswith(PREFIXO):
            raise ErroEstudio(f"NAO_ENCONTRADO: nenhum job de vídeo seu com o id {job_id}")
        return status

    async def fala_do_cliente(job_id: Any, nome: str) -> None:
        """A narração usa o áudio de um job `falar`: só vale job do próprio Hermes (alheio = inexistente)."""
        status: dict[str, Any] = {}
        if isinstance(job_id, str) and ID_JOB.fullmatch(job_id):
            try:
                status = await central.ler_job(job_id)
            except ErroEstudio:
                status = {}
        if status.get("cliente") != nome or status.get("capacidade") != "falar":
            raise ErroEstudio(f"NAO_ENCONTRADO: nenhum falar seu com o id {job_id}")

    def etapa(texto: Any, proprio: str) -> Any:
        if not isinstance(texto, str):
            return texto
        return ID_JOB.sub(lambda m: m.group(0) if m.group(0) == proprio else "outro job", texto)

    def corpo_produzir(status: dict[str, Any], dados: dict[str, Any]) -> dict[str, Any]:
        p = dados.get("produzir") or {}
        corpo: dict[str, Any] = {"job_id": status["id"], "comando": "produzir", "status": status["status"],
                                 "cliente": dados.get("cliente"), "projeto": dados.get("projeto"),
                                 "estado": p.get("estado"), "receita": p.get("receita"), "motor": p.get("motor"),
                                 "feitas": p.get("feitas", []),
                                 # auditoria 07/12: avisos de todas as etapas e o veredito do QC da prévia
                                 "avisos": p.get("avisos") if isinstance(p.get("avisos"), list) else [],
                                 "qc": p.get("qc") if isinstance(p.get("qc"), dict) else None}
        blocos = p.get("blocos")
        if isinstance(blocos, dict) and isinstance(blocos.get("linhas"), list):  # o que mostrar ao usuário
            corpo["blocos"] = {"linhas": [str(x) for x in blocos["linhas"]],
                               **({"arquivo": blocos["arquivo"]} if isinstance(blocos.get("arquivo"), str) else {})}
        if p.get("estado") == "pendente":
            return corpo | {"parou_antes_de": p.get("parou_antes_de"), "pendencias": p.get("pendencias", []),
                            "aviso": AVISO_PENDENTE}
        if p.get("estado") == "reprovado":  # link só da prévia marcada (-REPROVADA), nunca como "previa" pronta
            rotulo = p.get("rotulo") if isinstance(p.get("rotulo"), str) and p.get("rotulo") else ROTULO_REPROVADA
            marcada = next((s for s in status.get("saidas", []) if s.endswith("/arquivos/previa" + SUFIXO_REPROVADA)),
                           None)
            url = link(marcada) if marcada else None
            return corpo | {"problemas": p.get("problemas", []),
                            "previa_reprovada": ({"nome": PurePosixPath(marcada).name, "url": url,
                                                  "rotulo": rotulo} if marcada else None),
                            **({"para_o_usuario": frase_previa(url, reprovada=True)} if url else {}),
                            "_folha": achar_folha(status.get("saidas", []), p.get("folha")),
                            "url_expira_em_horas": cfg.link_horas, "rotulo": rotulo,
                            "pergunta": p.get("pergunta"),
                            "saidas": p.get("saidas") if isinstance(p.get("saidas"), list) else [],
                            "aviso": AVISO_REPROVADO}
        previa = next((s for s in status.get("saidas", []) if s.endswith("/arquivos/previa.mp4")), None)
        url = link(previa) if previa else None
        return corpo | {"previa": {"nome": "previa.mp4", "url": url} if previa else None,
                        **({"para_o_usuario": frase_previa(url)} if url else {}),
                        "_folha": achar_folha(status.get("saidas", []), p.get("folha")),
                        "url_expira_em_horas": cfg.link_horas, "duracao_s": p.get("duracao_s"), "voz": p.get("voz"),
                        "decisoes": p.get("decisoes", {}), "aviso": AVISO_PREVIA}

    async def resposta(status: dict[str, Any]) -> Conteudo:
        """O JSON do resultado e, se houver, a folha de quadros da prévia como imagem (aparece na conversa)."""
        if status["capacidade"] == PREFIXO + "blocos-amostra" and status["status"] == "concluido":
            return await blocos_html.resposta_amostra(central, link, status)  # o mesmo corpo da ferramenta blocos
        corpo = await corpo_resposta(status)
        if status["status"] == "concluido":
            corpo |= aviso_historico(status)
        folha = corpo.pop("_folha", None)
        conteudo: Conteudo = [TextContent(type="text", text=json.dumps(corpo, ensure_ascii=False))]
        if folha:
            try:
                imagem = imagem_jpeg(await central.ler_bytes(folha))
            except ErroEstudio:
                imagem = None
            if imagem:
                conteudo.append(imagem)
        return conteudo

    async def corpo_resposta(status: dict[str, Any]) -> dict[str, Any]:
        corpo: dict[str, Any] = {"job_id": status["id"], "comando": status["capacidade"].removeprefix(PREFIXO),
                                 "status": status["status"]}
        if status["status"] != "concluido":
            corpo |= {"progresso": status.get("progresso"), "etapa": etapa(status.get("etapa"), status["id"]),
                      "posicao_na_fila": status.get("posicao"),
                      **espera_legivel(status),
                      "aviso": "ainda não terminou; chame resultado_video com este job_id depois de "
                               "consultar_de_novo_em_s (não peça de novo) e conte ao usuário o para_o_usuario"}
            return corpo
        saidas: list[str] = status.get("saidas", [])
        resultado = next((s for s in saidas if s.endswith("/resultado.json")), None)
        corpo["arquivos"] = [{"nome": PurePosixPath(s).name, "url": link(s)} for s in saidas if s != resultado]
        corpo["url_expira_em_horas"] = cfg.link_horas
        if resultado:
            dados = await central.ler_json(resultado)
            if status["capacidade"] == PREFIXO + "produzir":
                return corpo_produzir(status, dados)
            corpo["projeto"] = dados.get("projeto")
            corpo["cliente"] = dados.get("cliente")
            for campo in ("qc", "aviso"):  # prévia avulsa: veredito do QC; reprovada: "REPROVADA – não enviar ao cliente"
                if dados.get(campo) is not None:
                    corpo[campo] = dados[campo]
            if dados.get("texto"):  # o que o comando imprimiu (listas de receitas, manifesto, relatórios)
                corpo["texto"] = dados["texto"]
            corpo["_folha"] = achar_folha(saidas, dados.get("folha")) if dados.get("folha") else None
        if corpo["comando"] == "previa":
            mp4s = [s for s in saidas if s.endswith(".mp4")]
            previa = next((s for s in mp4s if "previa" in PurePosixPath(s).name), mp4s[0] if mp4s else None)
            if previa:
                reprovada = "REPROVADA" in str(corpo.get("aviso", "")) or "REPROVADA" in previa
                corpo["para_o_usuario"] = frase_previa(link(previa), reprovada)
        return corpo

    @mcp.tool()
    async def meus_clientes(ctx: Context) -> dict[str, Any]:
        """Clientes (marcas) que você pode editar, com nome, receitas, receita padrão e número de projetos.
        Use o campo `cliente` (identificador) nas outras ferramentas."""
        nome = acesso.exigir(ctx, ESCOPO)
        marcas, ok = await acesso.marcas.do_token(nome)
        campos = ("cliente", "nome", "receitas", "receita_padrao", "projetos")
        corpo: dict[str, Any] = {"clientes": [{k: m.get(k) for k in campos if k in m} for m in marcas]}
        if not ok:
            corpo["aviso"] = "o motor de vídeos não respondeu agora: só os identificadores; tente de novo em instantes"
        return corpo

    @mcp.tool()
    async def criar_cliente(ctx: Context, cliente: str, nome: str) -> dict[str, Any]:
        """Cria um cliente (marca) novo no estúdio: a pasta do cliente com a marca provisória (cores e fontes neutras).
        Use quando o cliente pedido não existe em meus_clientes e o usuário confirma que é novo. `cliente` é o
        identificador (minúsculas, números, - e _; ex.: "otica-sol"), `nome` é como o cliente se chama
        ("Ótica Sol"). Depois, a marca (logo, cores e fontes) ainda falta: diga isso ao usuário."""
        quem = acesso.exigir(ctx, ESCOPO)
        if "*" not in cfg.clientes[quem].clientes:
            raise ErroEstudio("PROIBIDO: seu acesso é só a marcas definidas; peça a quem administra o estúdio para "
                              "criar o cliente")
        if not isinstance(cliente, str) or not NOME.fullmatch(cliente):
            raise ErroEstudio(f"ENTRADA_INVALIDA: cliente {cliente!r} inválido — só letras minúsculas, números, - e _, "
                              "começando por letra ou número (ex.: \"otica-sol\")")
        texto = nome.strip() if isinstance(nome, str) else ""
        if not texto or len(texto) > NOME_CLIENTE_MAX or CONTROLE.search(nome):
            raise ErroEstudio(f"ENTRADA_INVALIDA: nome com 1 a {NOME_CLIENTE_MAX} caracteres, numa linha só "
                              "(ex.: \"Ótica Sol\")")
        catalogo = await acesso.marcas.catalogo(quem)
        if catalogo and any(c["cliente"] == cliente for c in catalogo):
            raise ErroEstudio(f"ENTRADA_INVALIDA: o cliente {cliente!r} já existe — use-o (meus_clientes) ou escolha "
                              "outro identificador")
        acesso.contar_job(quem)
        try:
            status = await central.job_leve(PREFIXO + "cliente-novo", {"cliente": cliente, "nome": texto}, quem,
                                            min(LIMITE_LEVE_S, cfg.espera_max_s))
        finally:
            acesso.marcas.invalidar()  # o catálogo (meus_clientes) relê na próxima chamada e já traz o novo
        resultado = next((s for s in status.get("saidas", []) if s.endswith("resultado.json")), None)
        dados = await central.ler_json(resultado) if resultado else {}
        pendente = dados.get("pendente") if isinstance(dados.get("pendente"), list) else []
        return {"cliente": cliente, "nome": texto, "pendente": pendente,
                "para_o_usuario": f"Cliente {texto} criado. Falta a marca (logo, cores, fontes) e a aprovação — "
                                  "vamos fazer o cadastro agora.",
                "proximo": f"cliente_ficha(cliente=\"{cliente}\") e siga o proximo_passo: kit de marca de outro "
                           "conector, se houver; senão logo por enviar_arquivo (tipo marca) ou logo_url, depois "
                           "cores e fontes na ferramenta marca, receitas, prancha e aprovar_cliente."}

    @mcp.tool()
    async def comandos_video(ctx: Context) -> dict[str, Any]:
        """Comandos do motor de vídeos e as opções de cada um (o que `video` aceita em `comando` e `opcoes`)."""
        acesso.exigir(ctx, ESCOPO)
        caps = (await central.capacidades()).get("capacidades", {})
        comandos = {}
        for nome_cap, info in sorted(caps.items()):
            if not nome_cap.startswith(PREFIXO) or nome_cap.removeprefix(PREFIXO) not in COMANDOS:
                continue
            motor = next(iter(info["motores"].values()))
            props = dict(motor["parametros"].get("properties", {}))
            alvo = "projeto" if "projeto" in props else "cliente"
            props.pop("cliente", None)
            props.pop("projeto", None)
            comando = nome_cap.removeprefix(PREFIXO)
            comandos[comando] = {"pede": alvo, "pesado": motor["pesada"], "altera": comando not in SO_LEEM,
                                 "opcoes": props}
            if comando in POR_FERRAMENTA:
                comandos[comando]["nota"] = POR_FERRAMENTA[comando]
        return {"comandos": comandos}

    @mcp.tool()
    async def video(ctx: Context, comando: str, cliente: str, projeto: str | None = None,
                    opcoes: dict[str, Any] | None = None, esperar_s: int = 80) -> Conteudo:
        """Roda um comando do motor de vídeos num cliente (e projeto). Veja `comandos_video`.

        Fluxo típico de um reel: novo (cria o projeto pela receita) → build → previa; a entrega é só pela ferramenta
        entregar (o video recusa o comando entregar).
        Comandos pesados entram na fila da GPU: se voltar job_id sem arquivos, chame resultado_video depois.
        """
        nome = acesso.exigir(ctx, ESCOPO)
        await acesso.exigir_marca(nome, cliente)
        if comando not in COMANDOS:
            raise ErroEstudio(f"ENTRADA_INVALIDA: comando inválido {comando!r}; veja comandos_video")
        if comando in POR_FERRAMENTA:
            raise ErroEstudio(f"ENTRADA_INVALIDA: {comando} não roda pelo video: {POR_FERRAMENTA[comando]}")
        if projeto is not None and not NOME.fullmatch(projeto):
            raise ErroEstudio("ENTRADA_INVALIDA: projeto só com letras minúsculas, números, - e _")
        if projeto is None and comando in PEDEM_PROJETO:
            lista = await acesso.marcas.projetos(nome, cliente)
            nomes = ", ".join(p["projeto"] for p in (lista or [])[:20])
            raise ErroEstudio(f"ENTRADA_INVALIDA: {comando} precisa do projeto. "
                              + (f"Projetos de {cliente}: {nomes}." if nomes else f"Veja projetos({cliente!r})."))
        proibidas = sorted(SO_PAINEL & set(opcoes or {}))
        if proibidas:
            raise ErroEstudio(f"PROIBIDO: {', '.join(proibidas)} só pelo painel da central (decisão humana). Entrega "
                              "reprovada: mostre os problemas ao usuário e peça a decisão; ele força pelo painel ou "
                              "pede a correção")
        if comando == "narracao" and "job" in (opcoes or {}):
            await fala_do_cliente((opcoes or {})["job"], nome)
        parametros: dict[str, Any] = {**(opcoes or {}), "cliente": cliente}
        if projeto is not None:
            parametros["projeto"] = projeto
        acesso.contar_job(nome)
        job_id = await central.criar_job(PREFIXO + comando, parametros, cliente=nome)
        return await resposta(await central.esperar(job_id, espera(esperar_s)))

    @mcp.tool()
    async def produzir(ctx: Context, cliente: str, fonte: str | None = None, receita: str | None = None,
                       voz: str | None = None, decisoes: dict[str, Any] | None = None, projeto: str | None = None,
                       esperar_s: int = 80, fontes: list[str] | None = None) -> Conteudo:
        """Do bruto à prévia num job só: cria o projeto (se preciso) e roda as etapas da receita até a prévia.

        fonte: o nome_final de resultado_envio (ex.: acme-reel-abril.mov); o projeto sai dele (reel-abril), ou passe
        `projeto` (obrigatório nas receitas sem bruto: narrada e motion). Sem receita: a padrão do cliente.
        fontes: quando o usuário mandar VÁRIOS arquivos de gravação do mesmo vídeo, passe todos (nome_final de cada
        envio) em `fontes`, na ordem em que devem aparecer no vídeo — se a ordem não for óbvia, pergunte antes. O
        motor emenda tudo num bruto só (cada arquivo é tratado como uma tomada) e o resto segue igual; o projeto sai
        da 1ª. Use `fonte` OU `fontes`, nunca os dois; sem limite de quantidade; não vale na narrada nem no motion.
        Nas chamadas seguintes (decisões), mande a mesma lista inteira em `fontes` ou só o `projeto` (mesma lista
        não refaz a emenda; outra ordem ou outro arquivo refaz). Um arquivo só da lista não desfaz a emenda; para usar
        só um deles, outro projeto.
        Volta estado "pendente" com `pendencias` (cada uma com `sugestao`): pergunte ao usuário e chame de novo com
        `decisoes` (audio.denoise, gancho, roteiro, cta, narracao_job, edicao; blocos, trocar e motion como no
        ajustar — motion com os três arquivos na 1ª vez). edicao = "descartar" (guarda uma cópia e refaz o build) ou
        "manter" (segue com o que foi editado à mão no Studio): sempre pergunte ao usuário.
        Volta estado "previa" com o link (24 h) só quando o qc (controle de qualidade da prévia) passou. Com blocos, a
        resposta traz `blocos.linhas` (id · bloco · trecho · zona · textos; "(do cadastro: campo)" = valor que veio
        da ficha do cliente): mostre essas linhas ao usuário junto com a prévia.
        Estado "reprovado": `previa_reprovada` = link (24 h) da prévia marcada REPROVADA, com `rotulo`, `problemas`,
        `pergunta` e `saidas`. Mostre ao usuário (nunca ao cliente), faça a pergunta e ofereça as saidas; ele decide.
        Toda resposta traz `avisos` (de todas as etapas) e `qc` {veredito, problemas, avisos}: conte os avisos ao
        usuário junto com a prévia.
        Nunca entrega: depois do "aprovado" do usuário, entregar. Demorou? resultado_video com o job_id.
        """
        nome = acesso.exigir(ctx, ESCOPO)
        return await rodar_produzir(nome, cliente, fonte, receita, voz, decisoes, projeto, esperar_s, fontes=fontes)

    def confere_fonte(cliente: str, fonte: Any, rotulo: str = "fonte") -> None:
        if not isinstance(fonte, str) or not FONTE.fullmatch(fonte):
            raise ErroEstudio(f"ENTRADA_INVALIDA: {rotulo} = o nome_final de resultado_envio (ex.: acme-reel.mov)")
        if not fonte.startswith(f"{cliente}-"):  # brutos/ é de todas as marcas
            raise ErroEstudio(f"ENTRADA_INVALIDA: a {rotulo} precisa ser um bruto de {cliente} (começa com \"{cliente}-\"); "
                              "use o nome_final de resultado_envio")

    def confere_fontes(cliente: str, fontes: Any) -> list[str]:
        """Lista ordenada de brutos do mesmo vídeo: cada um com as regras da fonte, sem repetir, sem limite de quantidade
        (só o tamanho do pedido tem teto)."""
        if not isinstance(fontes, list) or not fontes:
            raise ErroEstudio("ENTRADA_INVALIDA: fontes = lista com o nome_final de cada envio, na ordem do vídeo")
        if len(json.dumps(fontes, ensure_ascii=False)) > FONTES_MAX:
            raise ErroEstudio(f"ENTRADA_INVALIDA: lista de fontes grande demais (máximo {FONTES_MAX} caracteres)")
        for i, f in enumerate(fontes, 1):
            confere_fonte(cliente, f, f"fontes item {i}")
        repetidas = sorted({f for f in fontes if fontes.count(f) > 1})
        if repetidas:
            raise ErroEstudio(f"ENTRADA_INVALIDA: fontes com arquivo repetido ({', '.join(repetidas)}); cada um entra uma vez")
        return list(fontes)

    async def rodar_produzir(nome: str, cliente: str, fonte: str | None, receita: str | None, voz: str | None,
                             decisoes: dict[str, Any] | None, projeto: str | None, esperar_s: int,
                             ajuste: bool = False, fontes: list[str] | None = None) -> Conteudo:
        await acesso.exigir_marca(nome, cliente)
        if fonte is not None and fontes is not None:
            raise ErroEstudio("ENTRADA_INVALIDA: passe fonte (um arquivo) ou fontes (vários, na ordem do vídeo), não os dois")
        if fonte is not None:
            confere_fonte(cliente, fonte)
        if fontes is not None:
            fontes = confere_fontes(cliente, fontes)
            if len(fontes) == 1:  # um arquivo só: igual à fonte
                fonte, fontes = fontes[0], None
        if projeto is None:
            primeira = fonte if fonte is not None else (fontes[0] if fontes else None)
            if primeira is None:
                raise ErroEstudio("ENTRADA_INVALIDA: passe a fonte (nome_final do envio), as fontes ou o projeto "
                                  "(receita narrada)")
            projeto = projeto_de(cliente, primeira)
        if not PROJETO_PP.fullmatch(projeto):
            raise ErroEstudio("ENTRADA_INVALIDA: projeto só com letras minúsculas, números e hífen")
        if receita is not None and not RECEITA.fullmatch(receita):
            raise ErroEstudio("ENTRADA_INVALIDA: receita inválida; veja video receitas")
        if voz is not None and not 0 < len(voz) <= 64:
            raise ErroEstudio("ENTRADA_INVALIDA: voz = nome de listar_vozes")
        decisoes = decisoes or {}
        fora = sorted(set(decisoes) - DECISOES)
        if fora:
            raise ErroEstudio(f"ENTRADA_INVALIDA: decisões desconhecidas {fora}; aceitas: {', '.join(sorted(DECISOES))}")
        if "edicao" in decisoes and decisoes["edicao"] not in EDICAO:
            raise ErroEstudio('ENTRADA_INVALIDA: edicao = "descartar" ou "manter"')
        if "motion" in decisoes:
            conferir_motion(decisoes["motion"])
        if "motion" not in decisoes and len(json.dumps(decisoes, ensure_ascii=False)) > DECISOES_MAX:
            raise ErroEstudio(f"ENTRADA_INVALIDA: decisões grandes demais (máximo {DECISOES_MAX} caracteres)")
        if "blocos" in decisoes:
            blocos_html.conferir_video(decisoes["blocos"])
        if isinstance(decisoes.get("trocar"), dict) and "blocos" in decisoes["trocar"]:
            blocos_html.conferir_fixos(decisoes["trocar"]["blocos"], "trocar.blocos", vazia=True)
        if "narracao_job" in decisoes:
            await fala_do_cliente(decisoes["narracao_job"], nome)
        parametros: dict[str, Any] = {"cliente": cliente, "projeto": projeto,
                                      **{k: v for k, v in (("fonte", fonte), ("fontes", fontes), ("receita", receita),
                                                           ("voz", voz)) if v is not None}}
        if decisoes:
            parametros["decisoes"] = decisoes
        if "motion" in decisoes:
            tamanho = len(json.dumps(parametros, ensure_ascii=False))
            if tamanho > MOTION_PEDIDO_MAX:
                raise ErroEstudio(f"ENTRADA_INVALIDA: o motion tem {tamanho} caracteres e o máximo é "
                                  f"{MOTION_PEDIDO_MAX} (contando aspas, quebras de linha e barras do código). "
                                  "Encurte o motion: menos cenas, falas mais curtas, menos comentários e código repetido")
        acesso.contar_job(nome)
        job_id = await central.criar_job(PREFIXO + "produzir", parametros, cliente=nome,
                                         estimativa_s=estimativa_produzir(receita, decisoes, ajuste))
        return await resposta(await central.esperar(job_id, espera(esperar_s)))

    @mcp.tool()
    async def ajustar(ctx: Context, cliente: str, projeto: str, mudancas: dict[str, Any],
                      esperar_s: int = 80) -> Conteudo:
        """Atalho para "troca o gancho / o CTA / o roteiro / os destaques / as cenas / põe um bloco" depois de ver a
        prévia: refaz o projeto com as mudanças e devolve a prévia nova (link + folha de quadros), como o produzir.
        mudancas: {"gancho": texto, "cta": texto, "roteiro": texto ou lista de cards, "destaques": [..],
        "cenas": [..], "trocar": {peça: valor}, "blocos": {..}, "motion": {..}} — só o que mudou. trocar = opções da
        receita só neste vídeo, sem mexer na receita (ex.: {"legenda_ajuste": -40} sobe a legenda 40 px;
        {"legenda_pos": "centro"}; {"blocos": []} tira os blocos fixos da receita); acumula com as trocas anteriores,
        peça null volta à da receita e "trocar": null tira todas.
        "motion": {roteiro_md, cenas_ts, video_tsx} só com os arquivos que mudaram (projeto de receita motion; veja
        motion_guia).
        "blocos" (receita seca) = blocos HTML APROVADOS sobre o vídeo (preço, oferta…): nunca HTML, CSS ou código
        livre — chave html/css/js/script/codigo é recusada. Os blocos e os parâmetros de cada um estão em
        blocos(acao="catalogo"); bloco inexistente volta ENTRADA_INVALIDA com os parecidos. Formas:
        {"adicionar": [pedido, ..], "mudar": {id: {chave: valor}}, "remover": [ids]} (nessa ordem: remover, mudar,
        adicionar; no mudar, chave null apaga e "parametros" mescla), a lista completa (substitui) ou null (tira
        todos). Pedido: {"id"?: "preco-1" (sem id o motor dá "<bloco>-<n>"), "bloco": nome, "parametros": {..},
        ÂNCORA, DURAÇÃO, "zona"?, "animacao"?: false}. ÂNCORA = "fala": palavras da fala como na transcrição
        (1ª ocorrência; "vez": n para a n-ésima) com "atraso" opcional de -1 a 1 s, OU "em": segundo do vídeo
        editado. DURAÇÃO = "dura": 1 a 10 s (ou "frase" = até o fim da frase falada, só com "fala"), OU "ate_fala":
        palavras onde o bloco sai; sem nenhuma, a duração do bloco. Sem "zona" o motor escolhe sozinho a 1ª zona
        livre de rosto, legenda e título (zonas: topo, meio-baixo, canto-sup-esq, canto-sup-dir, canto-inf-esq);
        só passe zona se o usuário pedir. Até 12 blocos por vídeo (com os fixos). Ex.: {"blocos": {"adicionar":
        [{"bloco": "preco-de-por", "fala": "desconto", "atraso": -0.3, "dura": 3, "parametros": {"de": "R$ 197",
        "por": "R$ 97"}}]}}. Parâmetro fora do esquema, fala que não existe ou zona sem espaço voltam
        ENTRADA_INVALIDA com o válido: corrija e chame de novo. Antes de pôr um bloco novo, mostre ao usuário
        blocos(acao="amostra") com os valores dele (e resolva as pendencias dela, ex.: contraste). A resposta traz
        `blocos.linhas` (id · bloco · trecho · zona escolhida · textos; "(do cadastro: campo)" = dado que veio da
        ficha do cliente): mostre essas linhas ao usuário junto com a prévia.
        Mostre a prévia nova e espere o ok antes de entregar."""
        nome = acesso.exigir(ctx, ESCOPO)
        if not isinstance(mudancas, dict) or not mudancas:
            raise ErroEstudio(f"ENTRADA_INVALIDA: diga o que muda em mudancas ({', '.join(MUDANCAS)})")
        fora = sorted(set(mudancas) - set(MUDANCAS))
        if fora:
            raise ErroEstudio(f"ENTRADA_INVALIDA: ajustar não muda {fora}; aceita {', '.join(MUDANCAS)}. Para outras "
                              "decisões use produzir com decisoes")
        if "trocar" in mudancas and isinstance(mudancas["trocar"], dict) and "motor" in mudancas["trocar"]:
            raise ErroEstudio("ENTRADA_INVALIDA: trocar não troca o motor — escolha outra receita no produzir")
        for chave, valor in mudancas.items():
            if chave == "trocar" and valor is None:  # null tira todas as trocas (volta à receita pura)
                continue
            if chave == "motion":  # só os arquivos que mudaram
                conferir_motion(valor)
                continue
            if chave == "blocos":  # forma + nada de HTML livre (null tira todos); o conteúdo é do motor
                blocos_html.conferir_video(valor)
                continue
            if not isinstance(valor, MUDANCAS[chave]) or (isinstance(valor, (str, list, dict)) and not valor)                     or (isinstance(valor, str) and not valor.strip()):
                tipo = "um texto" if MUDANCAS[chave] is str else "uma lista" if MUDANCAS[chave] is list else "um objeto {peça: valor}" if MUDANCAS[chave] is dict else                     "um texto ou uma lista de cards"
                raise ErroEstudio(f"ENTRADA_INVALIDA: {chave} precisa ser {tipo} não vazio")
        return await rodar_produzir(nome, cliente, None, None, None, mudancas, projeto, esperar_s, ajuste=True)

    @mcp.tool()
    async def resultado_video(ctx: Context, job_id: str, esperar_s: int = 60) -> Conteudo:
        """Resultado de um `video` que voltou sem terminar (arquivos com links de download)."""
        nome = acesso.exigir(ctx, ESCOPO)
        await job_do_cliente(job_id, nome)
        try:
            status = await central.esperar(job_id, espera(esperar_s))
        except ErroEstudio as e:
            aberta = entregas_abertas.pop(job_id, None)
            if aberta is None or e.codigo != "ENTRADA_INVALIDA":
                raise
            raise ErroEstudio(f"{e} {await desfazer_aprovacao(*aberta, nome)}", e.codigo, e.detalhes) from None
        if status.get("status") == "concluido":
            entregas_abertas.pop(job_id, None)
        return await resposta(status)

    @mcp.tool()
    async def cancelar_video(ctx: Context, job_id: str) -> dict[str, Any]:
        """Tira da fila um `video` que ainda não começou."""
        nome = acesso.exigir(ctx, ESCOPO)
        await job_do_cliente(job_id, nome)
        status = await central.cancelar(job_id)
        return {"job_id": job_id, "status": status.get("status"), "cancelado": True}

    def exigir_estado_atual(v: dict[str, Any], todas: list[dict[str, Any]]) -> None:
        """O motor entrega o estado ATUAL do projeto, que é o da última prévia: outra versão sairia diferente do que
        foi aprovado. Vale a última prévia; uma entrega só se nenhuma prévia veio depois dela (re-entrega)."""
        previas = [x for x in todas if eh_previa(x)]
        if not previas:
            return
        ultima = mais_nova(previas)
        ordem = chave_de_ordem([*previas, v])
        if v is ultima or (not eh_previa(v) and ordem(v) >= ordem(ultima)):
            return
        raise ErroEstudio(f"VERSAO_DESATUALIZADA: a versão {v.get('versao')} não é a última prévia do projeto "
                          f"({ultima.get('versao')}); gere a prévia de novo ou aprove a última. A entrega sai do "
                          "estado atual do projeto, não de uma versão antiga.")

    async def exigir_projeto_livre(cliente: str, projeto: str) -> None:
        """Job de vídeo aberto no projeto (na fila, aceito, rodando) muda o estado que a entrega leva: o que sairia
        não é o que o usuário aprovou. O GET /jobs traz marca e projeto até de job de outro token."""
        # GET /jobs = ativos (sempre, qualquer idade) + terminados nas últimas `horas`, cortado em 100: horas=1 (o
        # mínimo) deixa o corte para os ativos, que são o que importa aqui
        abertos = [j for j in await central.listar_jobs(horas=1)
                   if str(j.get("capacidade") or "").startswith(PREFIXO) and j.get("status") in ABERTOS
                   and j.get("marca") == cliente and j.get("projeto") == projeto]
        if abertos:
            lista = ", ".join(f"{j.get('capacidade')} ({j.get('status')})" for j in abertos[:5])
            raise ErroEstudio(f"PROJETO_OCUPADO: há job de vídeo deste projeto na fila ou rodando ({lista}). Espere "
                              "terminar, mostre a prévia nova ao usuário e só entregue depois do aprovado dela.")

    async def exigir_projeto_sem_mudanca(nome: str, cliente: str, projeto: str, v: dict[str, Any],
                                         todas: list[dict[str, Any]]) -> None:
        """Só para motor que não aceita `versao` (fallback): o projeto (`atualizado_em` do catálogo) mudou depois da
        última coisa gravada nele (prévias E entregas: a 1ª entrega também mexe no projeto)? Então a entrega sairia
        diferente. Compara instantes (com o fuso). Catálogo sem resposta ou sem a data: não decide aqui. Com `versao`,
        quem confere é o motor, pelo conteúdo (o build que gerou a prévia)."""
        referencia = [*todas, v]
        produzido = max((t for x in referencia if (t := _instante(x.get("produzido_em")))), default=None)
        lista = await acesso.marcas.projetos(nome, cliente)
        p = next((x for x in lista or [] if x.get("projeto") == projeto), None)
        atualizado = _instante((p or {}).get("atualizado_em"))
        if produzido is None or atualizado is None or atualizado <= produzido + FOLGA_ATUALIZADO:
            return
        raise ErroEstudio(f"VERSAO_DESATUALIZADA: o projeto {projeto} mudou depois da prévia {v.get('versao')} "
                          "(alguém mexeu nele depois): a entrega sairia diferente do aprovado. Gere a prévia de novo, "
                          "mostre ao usuário e entregue depois do aprovado dela.")

    async def desfazer_aprovacao(cliente: str, projeto: str, versao: str, original: str, nome: str) -> str:
        """A entrega não aconteceu (job não criado, ou o motor recusou a versão): a versão não pode ficar Aprovada. O
        quadro só deixa Aprovado → Revisão interna; se estava Com o cliente, volta para lá. Produzido não volta (fica
        na revisão interna). Melhor esforço: devolve a frase de onde a versão ficou, para a mensagem do erro."""
        if original == "aprovado":  # já estava aprovada antes desta entrega: nada a desfazer
            return f"A versão {versao} continua Aprovada no quadro."
        voltas = ["revisao", *(["cliente"] if original == "cliente" else [])]
        feitas: list[str] = []
        for para in voltas:
            try:
                await central.revisao_mover(cliente, projeto, versao, para, "entrega não aconteceu: aprovação desfeita",
                                            quem=nome)
                feitas.append(para)
            except ErroEstudio:
                break
        if feitas == ["revisao", "cliente"]:
            return f"Aprovação desfeita: a versão voltou para Com o cliente ({versao})."
        if feitas:
            return f"Aprovação desfeita: a versão ficou em Revisão interna ({versao})."
        return (f"Não deu para desfazer a aprovação: a versão {versao} ficou Aprovada no quadro sem entrega; mova pelo "
                "painel (revisão interna).")

    async def entregar_aceita_versao() -> bool:
        """O comando entregar do motor declara `versao` nos parâmetros? Falha fechada: sem ler o /capacidades, sem
        `videos-entregar` ou sem o schema dele, MOTOR_INDISPONIVEL (antes de mexer no quadro). False só quando o
        schema foi lido e não declara `versao` (motor antigo, que recusa opção desconhecida)."""
        indisponivel = ErroEstudio("MOTOR_INDISPONIVEL: não deu para consultar o motor de vídeos agora (o comando "
                                   "entregar não apareceu): tente de novo em instantes. Nada mudou no quadro.")
        try:
            info = (await central.capacidades()).get("capacidades", {}).get(PREFIXO + "entregar")
            motor = next(iter((info.get("motores") or {}).values()))
            props = motor["parametros"]["properties"]
        except (ErroEstudio, AttributeError, TypeError, KeyError, StopIteration):
            raise indisponivel from None
        if not isinstance(props, dict):
            raise indisponivel
        return "versao" in props

    def ja_entregue(cliente: str, projeto: str, v: dict[str, Any]) -> dict[str, Any]:
        url = link(caminho_versao(cliente, projeto, v["versao"], v.get("tipo")))
        return {"cliente": cliente, "projeto": projeto, "versao_aprovada": v["versao"], "status": "concluido",
                "ja_entregue": True, "entrega": {"nome": v["versao"], "url": url},
                "url_expira_em_horas": cfg.link_horas,
                "para_o_usuario": f"Já entregue: {url} (vale {cfg.link_horas} h)",
                "aviso": "esta versão já foi entregue e nenhuma prévia é mais nova: nada foi renderizado de novo. Para "
                         "mudar o vídeo, ajustar (gera prévia nova) e entregar depois do aprovado dela."}

    async def comecar_entrega(nome: str, cliente: str, projeto: str, versao: str | None
                              ) -> dict[str, Any] | tuple[str, dict[str, Any], str]:
        """Da escolha da versão até o job existir (com a trava do projeto). Devolve a resposta pronta (já entregue) ou
        (job_id, versão, status original no quadro)."""
        todas = [v for v in (await central.revisao_listar(cliente)).get("versoes", []) if v.get("projeto") == projeto]
        if not todas:
            raise ErroEstudio(f"NAO_ENCONTRADO: o projeto {projeto!r} não tem versão produzida; veja projetos({cliente!r})")
        if versao is None:
            v = mais_nova(todas)
        else:
            v = next((x for x in todas if x.get("versao") == versao), None)
            if v is None:
                raise ErroEstudio(f"NAO_ENCONTRADO: versão {versao!r} não encontrada; versões de {projeto}: "
                                  + ", ".join(str(x.get("versao")) for x in todas))
        if str(v.get("qc") or "").upper().startswith("REPROVAD") or "REPROVADA" in str(v.get("aviso_qc") or ""):
            raise ErroEstudio(f"VERSAO_REPROVADA_QC: {v.get('versao')} foi REPROVADA no controle de qualidade e não é "
                              "entregue. Mostre os problemas ao usuário e gere outra versão (ajustar ou produzir).")
        if v.get("status") == "reprovado":
            motivo = v.get("ultimo_motivo_reprovacao")
            raise ErroEstudio(f"VERSAO_REPROVADA: {v.get('versao')} foi reprovada no quadro"
                              + (f" ({motivo})" if motivo else "") + "; refaça antes de entregar.")
        exigir_estado_atual(v, todas)
        await exigir_projeto_livre(cliente, projeto)  # antes de mexer no quadro
        original = str(v.get("status"))
        caminho = {"produzido": ("revisao", "aprovado"), "revisao": ("aprovado",), "cliente": ("aprovado",)}
        if not eh_previa(v):
            # uma entrega (mp4 de entregas/) e nenhuma prévia mais nova (exigir_estado_atual): o vídeo já existe. Sem
            # job (o motor só aceita versao=previa-N.mp4 e renderizaria o mesmo estado); no quadro, só a aprovação
            for para in caminho.get(original, ()):
                await central.revisao_mover(cliente, projeto, v["versao"], para, None, quem=nome)
            return ja_entregue(cliente, projeto, v)
        parametros = {"cliente": cliente, "projeto": projeto}
        if await entregar_aceita_versao():  # falha fechada; o motor confere: a última prévia e o build que a gerou
            parametros["versao"] = v["versao"]
        else:  # motor antigo, sem versao: o MCP confere pela data do catálogo (prévias e entregas)
            await exigir_projeto_sem_mudanca(nome, cliente, projeto, v, todas)
        acesso.contar_job(nome)  # antes de mexer no quadro: no limite, nada muda
        for para in caminho.get(original, ()):
            await central.revisao_mover(cliente, projeto, v["versao"], para, None, quem=nome)
        try:
            job_id = await central.criar_job(PREFIXO + "entregar", parametros, cliente=nome,
                                             estimativa_s=ESTIMATIVA_AJUSTE_S)
        except ErroEstudio as e:
            raise ErroEstudio(f"{e} {await desfazer_aprovacao(cliente, projeto, v['versao'], original, nome)}",
                              e.codigo, e.detalhes) from None
        entregas_abertas[job_id] = (cliente, projeto, v["versao"], original)
        while len(entregas_abertas) > ENTREGAS_ABERTAS_MAX:
            entregas_abertas.popitem(last=False)
        return job_id, v, original

    @mcp.tool()
    async def entregar(ctx: Context, cliente: str, projeto: str, versao: str | None = None,
                       esperar_s: int = 80) -> dict[str, Any]:
        """Entrega o vídeo aprovado: move a versão para "aprovado" no quadro de revisão e roda a entrega do motor
        (render final, áudio em −14 LUFS, conferência); devolve o link final (24 h).
        Só depois do "aprovado" explícito do usuário NESTA conversa — nunca por conta própria. Sem `versao`: a
        versão mais recente do projeto. Só a última prévia (o motor entrega o estado atual do projeto): outra, ou o
        projeto mexido depois dela, dá VERSAO_DESATUALIZADA; job de vídeo do projeto na fila ou rodando dá
        PROJETO_OCUPADO (espere e mostre a prévia nova). Já entregue (a entrega é mais nova que todas as prévias):
        volta o link do mp4 existente (`ja_entregue`), sem renderizar de novo. Se a entrega não começar ou o motor
        recusar a versão, a aprovação é desfeita (a mensagem diz onde a versão ficou).
        Versão REPROVADA (QC ou quadro) nunca é entregue e não existe forcar."""
        nome = acesso.exigir(ctx, ESCOPO)
        await acesso.exigir_marca(nome, cliente)
        if not NOME.fullmatch(projeto or ""):
            raise ErroEstudio("ENTRADA_INVALIDA: projeto só com letras minúsculas, números, - e _ (veja projetos)")
        trava = travas_entrega.setdefault((cliente, projeto), asyncio.Lock())
        if trava.locked():
            raise ErroEstudio(f"PROJETO_OCUPADO: outra entrega de {projeto} está começando agora. Espere uns segundos "
                              "e veja meus_jobs (ou chame entregar de novo: se já foi entregue, volta o link).")
        async with trava:
            pronto = await comecar_entrega(nome, cliente, projeto, versao)
        if isinstance(pronto, dict):
            return pronto
        job_id, v, original = pronto
        try:
            status = await central.esperar(job_id, espera(esperar_s))
        except ErroEstudio as e:
            entregas_abertas.pop(job_id, None)
            if e.codigo != "ENTRADA_INVALIDA":  # só a recusa da versão (não é a última prévia / do build atual)
                raise
            raise ErroEstudio(f"{e} {await desfazer_aprovacao(cliente, projeto, v['versao'], original, nome)}",
                              e.codigo, e.detalhes) from None
        if status["status"] == "concluido":
            entregas_abertas.pop(job_id, None)
        corpo: dict[str, Any] = {"job_id": job_id, "cliente": cliente, "projeto": projeto,
                                 "versao_aprovada": v["versao"], "status": status["status"]}
        if status["status"] != "concluido":
            return corpo | espera_legivel(status) | {
                "aviso": "aprovada no quadro; a entrega está rodando: chame resultado_video com este job_id"}
        mp4 = [s for s in status.get("saidas", []) if s.endswith(".mp4")]
        final = next((s for s in mp4 if "/entregas/" in s), mp4[0] if mp4 else None)
        if final:
            corpo |= {"entrega": {"nome": PurePosixPath(final).name, "url": link(final)},
                      "url_expira_em_horas": cfg.link_horas,
                      "para_o_usuario": f"Entregue: {link(final)} (vale {cfg.link_horas} h)"}
        return corpo
