"""Ferramentas de voz (escopo "voz"): Voicebox na GPU do cubo-render, pela central."""
from __future__ import annotations

import base64
import binascii
import json
import re
import secrets
import time
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from mcp.server.mcpserver import Audio, Context, MCPServer
from mcp.types import AudioContent, TextContent

Conteudo = list[TextContent | AudioContent]

from ..acesso import Acesso
from ..central import Central, ErroEstudio
from ..comum import aviso_historico, espera_legivel
from ..config import Settings
from ..links import assinar

ESCOPO = "voz"
ID_JOB = re.compile(r"j_\d{8}_\d{6}_[0-9a-f]{4}")
VERSAO = re.compile(r"v[1-9][0-9]{0,5}")
MAX_VOZES_COMPARAR = 4
MAX_CARACTERES_COMPARAR = 2500   # vale também no falar com uma voz pelo MCP (spec C.1); o POST /jobs direto não
ESCOPO_CLONAR = "voz-clonar"
ACOES_PRONUNCIA = ("listar", "adicionar", "remover", "testar")
EXTENSOES_AMOSTRA = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac", ".webm", ".opus"}
MAX_AMOSTRA_MB = 15
CACHE_VOZES_S = 600
TONS = (("muito grave", "muito grave"), ("very low", "muito grave"), ("muito agudo", "muito agudo"),
        ("very high", "muito agudo"), ("grave", "grave"), ("low pitch", "grave"), ("agudo", "agudo"),
        ("high pitch", "agudo"), ("médio", "médio"), ("medio", "médio"), ("moderate", "médio"))
# a ordem importa: "young adult" antes de "adult"
IDADES = (("child", "criança"), ("criança", "criança"), ("teenager", "adolescente"), ("adolescente", "adolescente"),
          ("young adult", "jovem"), ("jovem", "jovem"), ("middle-aged", "adulta"), ("adult", "adulta"),
          ("elderly", "madura"), ("idos", "madura"), ("madura", "madura"))


def idade_da_voz(v: dict[str, Any]) -> str | None:
    d = str(v.get("descricao") or "").lower()
    return next((idade for chave, idade in IDADES if chave in d), None)


def resumo_voz(v: dict[str, Any]) -> dict[str, Any]:
    """{nome, genero, tom, motor} e, nas OmniVoice, origem, versao_ativa e versoes (sem id interno nem notas)."""
    d = str(v.get("descricao") or "").lower()
    genero = "feminina" if re.search(r"\b(feminin|mulher|female)", d) else \
        "masculino" if re.search(r"\b(masculin|homem|male)", d) else None
    tom = next((t for chave, t in TONS if chave in d), None)
    motor = "omnivoice" if v.get("tipo") == "omnivoice" or v.get("modelo_padrao") == "omnivoice" else "voicebox"
    resumo = {"nome": v.get("nome"), "genero": genero, "tom": tom, "motor": motor}
    if motor == "omnivoice" and "ativa" in v:  # motor com versões (10/12/2026); "ativa": null = sem versão válida
        ativa = v["ativa"] if isinstance(v["ativa"], str) else None
        resumo |= {"origem": v.get("origem"), "versao_ativa": ativa, "versoes": v.get("versoes", 1)}
    return resumo


def substituicoes_curtas(lista: Any, maximo: int = 8) -> str | None:
    """[{termo, falado}, ...] do fala.json -> "SP → São Paulo; leads → lides (+3)"."""
    if not isinstance(lista, list):
        return None
    pares = [f"{x.get('termo')} → {x.get('falado')}" for x in lista
             if isinstance(x, dict) and x.get("termo") and x.get("falado") is not None]
    if not pares:
        return None
    resto = len(pares) - maximo
    return "; ".join(pares[:maximo]) + (f" (+{resto})" if resto > 0 else "")


def registrar(mcp: MCPServer, central: Central, acesso: Acesso, cfg: Settings) -> None:
    def link(caminho: str) -> str:
        token = assinar(cfg.segredo_links.get_secret_value(), caminho, cfg.link_horas)
        return f"{cfg.url_publica.rstrip('/')}/a/{token}/{PurePosixPath(caminho).name}"

    async def entregar(status: dict[str, Any]) -> Conteudo:
        saidas: list[str] = status.get("saidas", [])
        audio = next((s for s in saidas if s.endswith((".mp3", ".wav"))), None)
        meta = next((s for s in saidas if s.endswith("fala.json")), None)
        if not audio:
            raise ErroEstudio(f"job {status['id']} terminou sem áudio")
        dados = await central.ler_bytes(audio)
        resumo = {
            "job_id": status["id"],
            "arquivo": PurePosixPath(audio).name,
            "bytes": len(dados),
            "url": link(audio),
            "url_expira_em_horas": cfg.link_horas,
            "detalhes": await central.ler_json(meta) if meta else None,
        }
        detalhes = resumo["detalhes"] if isinstance(resumo["detalhes"], dict) else {}
        falado = detalhes.get("texto_falado")
        if falado:  # como o motor leu o texto (siglas, números, anglicismos, dicionário da marca)
            resumo["texto_falado"] = falado
        trocas = substituicoes_curtas(detalhes.pop("substituicoes", None))
        if trocas:
            resumo["substituicoes"] = trocas
        resumo |= aviso_historico(status)
        resposta: Conteudo = [TextContent(text=json.dumps(resumo, ensure_ascii=False))]
        if len(dados) <= cfg.audio_inline_mb * 1024 * 1024:
            resposta.append(Audio(data=dados, format=PurePosixPath(audio).suffix.lstrip(".")).to_audio_content())
        return resposta

    def espera(esperar_s: int) -> int:
        return max(0, min(esperar_s, cfg.espera_max_s))

    def com_dono(nome: str, parametros: dict[str, Any]) -> dict[str, Any]:
        """Põe o `cliente` do motor de voz (dono das vozes) a partir do token; o Hermes nunca escolhe."""
        dono = cfg.clientes[nome].cliente_voz
        if dono:
            parametros["cliente"] = dono
        else:
            parametros.pop("cliente", None)
        return parametros

    async def job_do_cliente(job_id: str, cliente: str, capacidade: str = "falar") -> dict[str, Any]:
        """Só o cliente que pediu enxerga o job (mesma resposta para alheio e inexistente)."""
        try:
            status = await central.ler_job(job_id)
        except ErroEstudio:
            status = {}
        if status.get("cliente") != cliente or status.get("capacidade") != capacidade:
            raise ErroEstudio(f"NAO_ENCONTRADO: nenhum {capacidade} seu com o id {job_id}")
        return status

    async def entregar_desenho(status: dict[str, Any]) -> Conteudo:
        saidas: list[str] = status.get("saidas", [])
        meta = next((s for s in saidas if s.endswith("desenho.json")), None)
        if not meta:
            raise ErroEstudio(f"job {status['id']} terminou sem desenho.json")
        dados = await central.ler_json(meta)
        por_nome = {PurePosixPath(s).name: s for s in saidas}
        resposta: Conteudo = []
        for previa in dados.get("previas", []):
            caminho = por_nome.get(previa.get("arquivo", ""))
            if caminho:
                previa["url"] = link(caminho)
                audio = await central.ler_bytes(caminho)
                if len(audio) <= cfg.audio_inline_mb * 1024 * 1024:
                    resposta.append(Audio(data=audio, format=PurePosixPath(caminho).suffix.lstrip("."))
                                    .to_audio_content())
        corpo = {"job_id": status["id"], **dados, "url_expira_em_horas": cfg.link_horas, **aviso_historico(status)}
        return [TextContent(text=json.dumps(corpo, ensure_ascii=False)), *resposta]

    def etapa(texto: Any, proprio: str) -> Any:
        """Ids de jobs de outros clientes nunca saem do MCP, nem dentro da etapa."""
        if not isinstance(texto, str):
            return texto
        return ID_JOB.sub(lambda m: m.group(0) if m.group(0) == proprio else "outro job", texto)

    def pendente(status: dict[str, Any], aviso: str | None = None) -> Conteudo:
        corpo = {"job_id": status["id"], "status": status["status"], "progresso": status.get("progresso"),
                 "etapa": etapa(status.get("etapa"), status["id"]), "posicao_na_fila": status.get("posicao"),
                 **espera_legivel(status)}
        if aviso:
            corpo["aviso"] = aviso
        return [TextContent(text=json.dumps(corpo, ensure_ascii=False))]

    @mcp.tool()
    async def estado_estudio(ctx: Context) -> dict[str, Any]:
        """Se o estúdio está livre: trava de job pesado (uma por motor: a voz não espera o vídeo), janela de
        produção (GPU bloqueada 11h15–13h em dias úteis) e VRAM livre."""
        cliente = acesso.exigir(ctx, ESCOPO)
        estado = await central.estado(cliente)
        fila = estado.get("fila") or []
        # a central só manda id e cliente nos jobs deste usuário; ids alheios não saem daqui (nem dentro da etapa):
        # só os seus e quantos há na fila no total
        estado["fila"] = [{**{k: v for k, v in f.items() if k != "cliente"}, "etapa": etapa(f.get("etapa"), f.get("id"))}
                          for f in fila if f.get("id") and f.get("cliente") == cliente]
        estado["fila_total"] = len(fila)
        trava = estado.get("trava") or {}
        if trava.get("job") or trava.get("por_motor"):  # por_motor traz ids de jobs alheios: não sai daqui
            estado["trava"] = {"ocupada": True}
        return estado

    cache_vozes: dict[str, tuple[float, dict[str, Any]]] = {}

    async def vozes_do(nome: str) -> tuple[dict[str, Any], str | None]:
        """vozes.json do dono das vozes do token, com cache de 10 min. Motor ocupado: a lista guardada (mesmo
        velha), com aviso; sem lista guardada, o erro sobe."""
        chave = cfg.clientes[nome].cliente_voz or ""
        guardada = cache_vozes.get(chave)
        if guardada and time.monotonic() - guardada[0] < CACHE_VOZES_S:
            return guardada[1], None
        try:
            acesso.contar_job(nome)
            status = await central.job_leve("listar-vozes", com_dono(nome, {}), nome, cfg.espera_max_s)
            dados = await central.ler_json(next(s for s in status["saidas"] if s.endswith("vozes.json")))
        except ErroEstudio:
            if guardada:
                return guardada[1], "o motor de voz está ocupado: esta é a última lista guardada"
            raise
        cache_vozes[chave] = (time.monotonic(), dados)
        return dados, None

    @mcp.tool()
    async def listar_vozes(ctx: Context, genero: str | None = None, motor: str | None = None,
                           idade: str | None = None, origem: str | None = None, dono: str | None = None,
                           detalhe: bool = False) -> dict[str, Any]:
        """Vozes que você pode usar em `falar`: nome, gênero, tom e motor (OmniVoice primeiro: sotaque brasileiro
        nativo). Filtros opcionais (os mesmos da biblioteca do painel): genero ("feminina" ou "masculino"), motor
        ("omnivoice" ou "voicebox"), idade ("criança", "adolescente", "jovem", "adulta", "madura"), origem
        ("desenhada" ou "clonada") e dono ("compartilhadas" ou o cliente dono da voz).
        detalhe=true devolve tudo o que o motor sabe de cada voz (idioma, amostras, velocidade, descrição).
        Vozes OmniVoice trazem também origem, versao_ativa, versoes e, quando existe, amostra_url: a mesma frase
        padrão em todas as vozes, para comparar (link de 24 h). `tags` lista as tags que o texto do falar aceita;
        para ouvir outra versão, use falar com versao."""
        nome = acesso.exigir(ctx, ESCOPO)
        dados, aviso = await vozes_do(nome)
        vozes = [v for v in dados.get("vozes") or [] if isinstance(v, dict)]
        resumo = sorted((resumo_voz(v) | {"_v": v} for v in vozes),
                        key=lambda r: (r["motor"] != "omnivoice", str(r["nome"] or "").casefold()))
        if genero:
            alvo = "feminina" if genero.strip().lower().startswith("f") else "masculino"
            resumo = [r for r in resumo if r["genero"] == alvo]
        if motor:
            resumo = [r for r in resumo if r["motor"] == motor.strip().lower()]
        if idade:
            resumo = [r for r in resumo if idade_da_voz(r["_v"]) == idade.strip().lower()]
        if origem:
            resumo = [r for r in resumo if r["_v"].get("origem") == origem.strip().lower()]
        if dono:
            resumo = [r for r in resumo if r["_v"].get("cliente") == dono.strip().lower()]

        def com_amostra(r: dict[str, Any]) -> dict[str, Any]:
            saida = r["_v"] if detalhe else {k: x for k, x in r.items() if k != "_v"}
            amostra = r["_v"].get("amostra")
            if (isinstance(amostra, str) and amostra.startswith("amostras/")
                    and ".." not in amostra.split("/") and amostra.endswith(".wav")):
                saida = {**saida, "amostra_url": link(f"vozes-omni/{amostra}")}
            return saida

        corpo: dict[str, Any] = {"vozes": [com_amostra(r) for r in resumo], "total": len(resumo)}
        if isinstance(dados.get("tags"), dict):
            corpo["tags"] = dados["tags"]
        for a in (aviso, dados.get("aviso")):
            if a:
                corpo["aviso"] = a
        return corpo

    async def falar_varias(nome: str, texto: str, vozes: list[str], idioma: str, formato: str,
                           semente: int | None, velocidade: float | None, cliente: str | None,
                           esperar_s: int) -> Conteudo:
        limpas = [v.strip() for v in vozes]
        if (not 1 <= len(limpas) <= MAX_VOZES_COMPARAR or not all(limpas)
                or len({v.casefold() for v in limpas}) != len(limpas)):
            raise ErroEstudio(f"ENTRADA_INVALIDA: vozes: de 1 a {MAX_VOZES_COMPARAR} nomes diferentes")
        if velocidade is not None and not 0.7 <= velocidade <= 1.3:
            raise ErroEstudio("ENTRADA_INVALIDA: com vozes, velocidade de 0.7 a 1.3")
        if cliente:
            await acesso.exigir_marca(nome, cliente)
        acesso.verificar_jobs(nome, len(limpas))   # confere antes; conta só o que a central aceitar
        corpo: dict[str, Any] = {"texto": texto, "vozes": limpas, "cliente": nome, "idioma": idioma,
                                 "formato": formato}
        dono = cfg.clientes[nome].cliente_voz
        for chave, valor in (("dono_vozes", dono or None), ("pronuncia_cliente", cliente or None),
                             ("velocidade", velocidade), ("semente", semente)):
            if valor is not None:
                corpo[chave] = valor
        criadas = await central.criar_falas(corpo)
        acesso.registrar_jobs(nome, sum(1 for f in criadas.get("falas") or [] if f.get("job_id")))
        fim = time.monotonic() + espera(esperar_s)
        linhas: list[dict[str, Any]] = []
        audios: Conteudo = []
        for fala in criadas.get("falas") or []:
            if "erro" in fala:
                linhas.append({"voz": fala["voz"], "erro": fala["erro"]})
                continue
            # esperar, entregar e ler o resumo no mesmo try: o erro de uma voz (no motor, sem áudio, resumo torto)
            # vira erro só na linha dela
            try:
                status = await central.esperar(fala["job_id"], max(0.0, fim - time.monotonic()))
                if status["status"] == "concluido":
                    entregue = await entregar(status)
                    resumo = json.loads(entregue[0].text)
            except (ErroEstudio, ValueError, KeyError, IndexError, AttributeError) as falhou:
                codigo = falhou.codigo if isinstance(falhou, ErroEstudio) else "ERRO"
                linhas.append({"voz": fala["voz"], "job_id": fala["job_id"],
                               "erro": {"codigo": codigo, "mensagem": str(falhou)}})
                continue
            linha: dict[str, Any] = {"voz": fala["voz"], "job_id": fala["job_id"], "expira_em": fala.get("expira_em")}
            if status["status"] != "concluido":
                linha |= {"status": status["status"],
                          "aviso": "ainda não terminou; chame resultado_fala com este job_id"}
            else:
                linha |= {"status": "concluido", "url": resumo["url"], "arquivo": resumo["arquivo"]}
                for chave in ("texto_falado", "substituicoes"):
                    if resumo.get(chave):
                        linha[chave] = resumo[chave]
                avisos = (resumo.get("detalhes") or {}).get("avisos")
                if avisos:
                    linha["avisos"] = avisos
                audios += entregue[1:]
            linhas.append(linha)
        resposta = {"vozes": linhas, "semente": criadas.get("semente"), "cota": criadas.get("cota"),
                    "url_expira_em_horas": cfg.link_horas}
        resposta |= aviso_historico({"cota": criadas.get("cota")})  # "cota_do_dia" legível (a cota é da marca)
        return [TextContent(text=json.dumps(resposta, ensure_ascii=False)), *audios]

    @mcp.tool()
    async def falar(ctx: Context, texto: str, voz: str | None = None, vozes: list[str] | None = None,
                    idioma: str = "pt", formato: str = "mp3", instrucao: str | None = None,
                    modelo: str | None = None, semente: int | None = None, velocidade: float | None = None,
                    versao: str | None = None, esperar_s: int = 80, cliente: str | None = None) -> Conteudo:
        """Gera áudio falado (TTS) na GPU do cubo-studio com uma voz cadastrada (veja listar_vozes).

        Texto até 2500 caracteres. Use `voz` (uma) ou `vozes` (até 4, para comparar o mesmo texto; velocidade
        0.7–1.3): cada voz vira um job e conta 1 na cota do dia; a resposta traz, por voz, o job, a url do áudio,
        a expiração (30 dias) e a cota restante. Falha de uma voz não derruba as outras.

        Tags no texto (as mesmas da tela Criar voz; tag que não vale sai do texto e vira aviso):
        [pausa] (0,4 s) e [pausa longa] (1 s) em qualquer voz; {termo|pronúncia} para a pronúncia só ali
        (ex.: {SGT|ésse gê tê}); sons não verbais só nas vozes OmniVoice, sempre no meio da frase (com texto antes
        e depois): [risada], [suspiro], [ôh!] (surpresa), [ãh?] (pergunta) e [hmm] (desagrado).

        Devolve o áudio embutido (até 5 MB) e uma `url` de download que expira em 24 h.
        Se a geração passar de `esperar_s` (máx. 80), devolve `job_id`: chame `resultado_fala` com ele.
        formato: "mp3" ou "wav". instrucao: estilo da fala, nos motores que aceitam (só com `voz`).
        velocidade: 0.5–2.0, em todas as vozes; >1 fala mais rápido. OmniVoice gera na velocidade pedida;
        nas outras o áudio é ajustado depois, sem mudar o tom.
        cliente: a marca do texto (uma das suas, veja meus_clientes): a voz usa o dicionário de pronúncia dela
        (veja `pronuncia`) e a fala conta na cota do dia dela. Sem cliente, vale a sua marca, se você só tiver uma.
        O resultado traz texto_falado e as substituicoes feitas.
        versao: só vozes OmniVoice e só com `voz`; a versão da voz (ex.: "v2"). Sem ela, a ativa (veja
        versao_ativa em listar_vozes).
        """
        nome = acesso.exigir(ctx, ESCOPO)
        if not texto.strip():
            raise ErroEstudio("ENTRADA_INVALIDA: texto vazio")
        if (voz is None) == (vozes is None):
            raise ErroEstudio("ENTRADA_INVALIDA: use voz (uma) ou vozes (até 4), um dos dois")
        if len(texto) > MAX_CARACTERES_COMPARAR:   # só pelo MCP: o POST /jobs direto segue com o limite do motor
            raise ErroEstudio(f"ENTRADA_INVALIDA: o texto vai até {MAX_CARACTERES_COMPARAR} caracteres "
                              f"(veio {len(texto)})")
        if cliente:
            await acesso.exigir_marca(nome, cliente)
        else:  # a marca é quem conta na cota: com uma só, ela é o padrão
            minhas = cfg.clientes[nome].clientes
            cliente = minhas[0] if len(minhas) == 1 and minhas[0] != "*" else None
        if vozes is not None:
            if instrucao is not None or modelo is not None or versao is not None:
                raise ErroEstudio("ENTRADA_INVALIDA: com vozes, sem instrucao, modelo nem versao")
            return await falar_varias(nome, texto, vozes, idioma, formato, semente, velocidade, cliente, esperar_s)
        if versao is not None and not VERSAO.fullmatch(versao):
            raise ErroEstudio("ENTRADA_INVALIDA: versao no formato v1, v2… (veja versao_ativa em listar_vozes)")
        acesso.contar_job(nome)
        parametros: dict[str, Any] = {"voz": voz, "texto": texto, "idioma": idioma, "formato": formato}
        # o motor recebe o dono das vozes em `cliente` (com_dono) e a marca em `pronuncia_cliente` (o dicionário)
        for chave, valor in (("instrucao", instrucao), ("modelo", modelo), ("semente", semente),
                             ("velocidade", velocidade), ("versao", versao), ("pronuncia_cliente", cliente or None)):
            if valor is not None:
                parametros[chave] = valor
        status = await central.esperar(await central.criar_job("falar", com_dono(nome, parametros), cliente=nome),
                                       espera(esperar_s))
        if status["status"] != "concluido":
            return pendente(status, "ainda não terminou (veja etapa); chame resultado_fala com este job_id")
        return await entregar(status)

    @mcp.tool()
    async def resultado_fala(ctx: Context, job_id: str, esperar_s: int = 80) -> Conteudo:
        """Pega o áudio de um `falar` que passou do tempo de espera (mesma resposta do `falar`)."""
        cliente = acesso.exigir(ctx, ESCOPO)
        await job_do_cliente(job_id, cliente)
        status = await central.esperar(job_id, espera(esperar_s))
        if status["status"] != "concluido":
            return pendente(status)
        return await entregar(status)

    @mcp.tool()
    async def cancelar_fala(ctx: Context, job_id: str) -> dict[str, Any]:
        """Tira da fila um `falar` que ainda não começou (o que já está gerando vai até o fim)."""
        cliente = acesso.exigir(ctx, ESCOPO)
        await job_do_cliente(job_id, cliente)
        status = await central.cancelar(job_id)
        return {"job_id": job_id, "status": status.get("status"), "cancelado": True}

    @mcp.tool()
    async def clonar_voz(ctx: Context, nome: str, amostra_base64: str, nome_arquivo: str, consentimento: bool,
                         transcricao: str | None = None, idioma: str = "pt", adicionar: bool = False,
                         modelo_padrao: str | None = "omnivoice") -> Any:
        """Cadastra uma voz a partir de uma amostra de fala limpa, enviada em base64.

        consentimento precisa ser true: só a voz do próprio usuário ou com autorização expressa do dono.
        nome_arquivo: nome com extensão (ex.: amostra.wav), para saber o formato.
        modelo_padrao: "omnivoice" (padrão; sotaque brasileiro; amostra de 3–15 s terminando em frase completa,
        uma amostra só) ou um motor do Voicebox ("chatterbox", "qwen"; 10–30 s; aceita adicionar).
        transcricao: o que é dito na amostra, palavra por palavra (melhora a voz); sem ela, o estúdio transcreve.
        adicionar: true para acrescentar a amostra a uma voz do Voicebox que já existe.
        """
        cliente = acesso.exigir(ctx, ESCOPO_CLONAR)
        if not cfg.clientes[cliente].cliente_voz:
            raise ErroEstudio("PROIBIDO: este token não pode clonar voz: falta cliente_voz na configuração")
        if consentimento is not True:
            raise ErroEstudio("CONSENTIMENTO: clonar_voz exige consentimento true (voz própria ou autorizada)")
        sufixo = PurePosixPath(nome_arquivo).suffix.lower()
        if sufixo not in EXTENSOES_AMOSTRA:
            raise ErroEstudio(f"ENTRADA_INVALIDA: formato {sufixo or '?'} (use {', '.join(sorted(EXTENSOES_AMOSTRA))})")
        try:
            dados = base64.b64decode(amostra_base64, validate=True)
        except (binascii.Error, ValueError):
            raise ErroEstudio("ENTRADA_INVALIDA: amostra_base64 não é base64 válido") from None
        if not dados or len(dados) > MAX_AMOSTRA_MB * 1024 * 1024:
            raise ErroEstudio(f"ENTRADA_INVALIDA: amostra vazia ou acima de {MAX_AMOSTRA_MB} MB")
        acesso.contar_job(cliente)
        seguro = re.sub(r"[^a-z0-9-]+", "-", f"{cliente}-{nome}".lower()).strip("-")[:60]
        remoto = f"trabalho/hermes/{datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(3)}_{seguro}{sufixo}"
        await central.enviar(remoto, dados)
        parametros: dict[str, Any] = {"nome": nome, "consentimento": True, "idioma": idioma, "adicionar": adicionar}
        if modelo_padrao:
            parametros["modelo_padrao"] = modelo_padrao
        if transcricao:
            parametros["transcricao"] = transcricao
        status = await central.esperar(await central.criar_job("clonar-voz", com_dono(cliente, parametros), [remoto],
                                                               cliente=cliente), cfg.espera_max_s)
        if status["status"] != "concluido":
            return {"job_id": status["id"], "status": status["status"],
                    "aviso": "ainda cadastrando; confira depois com listar_vozes"}
        return await central.ler_json(next(s for s in status["saidas"] if s.endswith("voz.json")))

    @mcp.tool()
    async def desenhar_voz(ctx: Context, descricao: str, nome: str | None = None, semente: int = 0,
                           variacoes: int = 1, texto_referencia: str | None = None, idioma: str = "pt",
                           esperar_s: int = 80) -> Conteudo:
        """Cria uma voz nova com sotaque brasileiro a partir de ATRIBUTOS (OmniVoice BR-PT), sem amostra de ninguém.

        1) Sem `nome`: gera prévias para ouvir (variacoes 1–4, sementes seguidas a partir de `semente`).
        2) Com `nome` e a `semente` da prévia escolhida: salva a voz no estúdio; depois use em `falar`.
        descricao: atributos separados por vírgula, no máximo um de cada grupo — gênero (feminina/masculino),
        idade (criança, adolescente, jovem, adulto, idoso), tom (muito grave, grave, médio, agudo, muito agudo),
        e opcionais "sussurro" e "sotaque brasileiro". Ex.: "feminina, jovem, agudo". Texto livre é recusado.
        O timbre muda muito com a semente: gere 3–4 prévias e deixe o usuário escolher.
        Criar (com nome) exige a permissão de cadastrar vozes. Se voltar job_id, chame `resultado_desenho`.
        """
        cliente = acesso.exigir(ctx, ESCOPO_CLONAR if nome else ESCOPO)
        if not descricao.strip():
            raise ErroEstudio("ENTRADA_INVALIDA: descricao vazia")
        acesso.contar_job(cliente)
        parametros: dict[str, Any] = {"descricao": descricao, "semente": semente, "variacoes": variacoes,
                                      "idioma": idioma, "formato": "mp3"}
        if nome:
            parametros["nome"] = nome
        if texto_referencia:
            parametros["texto_referencia"] = texto_referencia
        status = await central.esperar(await central.criar_job("desenhar-voz", com_dono(cliente, parametros),
                                                               cliente=cliente),
                                       espera(esperar_s))
        if status["status"] != "concluido":
            return pendente(status, "ainda desenhando (veja etapa); chame resultado_desenho com este job_id")
        return await entregar_desenho(status)

    @mcp.tool()
    async def resultado_desenho(ctx: Context, job_id: str, esperar_s: int = 80) -> Conteudo:
        """Pega o resultado de um `desenhar_voz` que passou do tempo de espera."""
        cliente = acesso.exigir(ctx, ESCOPO)
        await job_do_cliente(job_id, cliente, "desenhar-voz")
        status = await central.esperar(job_id, espera(esperar_s))
        if status["status"] != "concluido":
            return pendente(status)
        return await entregar_desenho(status)


    @mcp.tool()
    async def pronuncia(ctx: Context, cliente: str, acao: str, termo: str | None = None,
                        falar_como: str | None = None, texto: str | None = None) -> dict[str, Any]:
        """Dicionário de pronúncia da voz por cliente. A voz já fala como se fala em pt-BR (SP → São Paulo,
        lead → lide, R$ 1.500 → mil e quinhentos reais); use isto só quando uma palavra sair errada.
        acao: "listar" (global e do cliente), "adicionar" (termo + falar_como, ex.: "Prospecta" → "Prospéqta"),
        "remover" (termo) ou "testar" (texto → texto_falado, como a voz vai ler, sem gerar áudio)."""
        nome = acesso.exigir(ctx, ESCOPO)
        await acesso.exigir_marca(nome, cliente)
        if acao not in ACOES_PRONUNCIA:
            raise ErroEstudio(f"ENTRADA_INVALIDA: acao = {', '.join(ACOES_PRONUNCIA)}")
        faltando = {"adicionar": ("termo", "falar_como"), "remover": ("termo",), "testar": ("texto",)}.get(acao, ())
        valores = {"termo": termo, "falar_como": falar_como, "texto": texto}
        vazios = [k for k in faltando if not (valores[k] or "").strip()]
        if vazios:
            raise ErroEstudio(f"ENTRADA_INVALIDA: {acao} precisa de {' e '.join(vazios)}")
        for campo, maximo in (("termo", 60), ("falar_como", 120), ("texto", 2000)):
            if valores[campo] is not None and len(valores[campo]) > maximo:
                raise ErroEstudio(f"ENTRADA_INVALIDA: {campo} com mais de {maximo} caracteres")
        parametros: dict[str, Any] = {"acao": acao, "cliente": cliente,
                                      **{k: valores[k].strip() for k in faltando}}
        if acao in ("adicionar", "remover"):
            acesso.contar_job(nome)
        status = await central.job_leve("pronuncia", parametros, nome, cfg.espera_max_s)
        jsons = [s for s in status.get("saidas", []) if s.endswith(".json")]
        arquivo = next((s for s in jsons if s.endswith("pronuncia.json")), jsons[0] if jsons else None)
        dados = await central.ler_json(arquivo) if arquivo else {}
        # listar: "global" (termos do repo) e "dicionario" ({termos, proibidas} da marca em "cliente")
        return {"acao": acao, **(dados if isinstance(dados, dict) else {})}
