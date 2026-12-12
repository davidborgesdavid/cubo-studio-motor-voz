"""Metadados MCP de todas as ferramentas num lugar só: título, anotações (readOnlyHint, destructiveHint,
idempotentHint, openWorldHint) e a descrição de cada parâmetro (o cliente mostra isso; "Esperar S" não ajuda).
Um teste garante que nenhuma ferramenta ou parâmetro fica sem."""
from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from .comum import LEITURA

ALTERA = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
AJUSTA = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)
CANCELA = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)
EXTERNA = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True)
# entrega ao cliente: não se desfaz e sai do estúdio — o cliente MCP pede confirmação antes
ENTREGA = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True)

FERRAMENTAS: dict[str, tuple[str, ToolAnnotations]] = {
    "estado_estudio": ("Estado do estúdio", LEITURA),
    "meus_jobs": ("Meus pedidos", LEITURA),
    "listar_vozes": ("Vozes disponíveis", LEITURA),
    "falar": ("Gerar narração", ALTERA),
    "resultado_fala": ("Buscar narração", LEITURA),
    "cancelar_fala": ("Cancelar narração na fila", CANCELA),
    "clonar_voz": ("Clonar voz (com consentimento)", ALTERA),
    "desenhar_voz": ("Desenhar voz nova", ALTERA),
    "resultado_desenho": ("Buscar desenho de voz", LEITURA),
    "pronuncia": ("Dicionário de pronúncia", AJUSTA),
    "meus_clientes": ("Meus clientes", LEITURA),
    # cria clientes/<slug>/ (não apaga nada; repetir dá "já existe", por isso não idempotente)
    "criar_cliente": ("Criar cliente novo", ALTERA),
    "comandos_video": ("Comandos do motor de vídeos", LEITURA),
    "video": ("Rodar comando de vídeo", ALTERA),
    "produzir": ("Produzir até a prévia", ALTERA),
    "ajustar": ("Ajustar a prévia", ALTERA),
    "resultado_video": ("Buscar resultado de vídeo", LEITURA),
    "cancelar_video": ("Cancelar vídeo na fila", CANCELA),
    "entregar": ("Entregar vídeo aprovado", ENTREGA),
    "projetos": ("Projetos do cliente", LEITURA),
    "revisao_listar": ("Quadro de revisão", LEITURA),
    "revisao_mover": ("Mover versão no quadro", ALTERA),
    "enviar_arquivo": ("Enviar arquivo", ALTERA),
    "trazer_arquivo": ("Trazer arquivo de um link", EXTERNA),
    "resultado_envio": ("Estado do envio", LEITURA),
    # cadastro do cliente (10/12)
    "cliente_ficha": ("Ficha do cadastro do cliente", LEITURA),
    "marca": ("Marca do cliente", EXTERNA),  # lê o site e baixa fontes/logo da internet (pela central)
    "receitas": ("Receitas do cliente", ALTERA),
    "prancha": ("Prancha de aprovação", ALTERA),
    "aprovar_cliente": ("Aprovar o cadastro do cliente", ALTERA),
    # motion (11/12): só leem o guia e o catálogo de telas do motor
    "motion_guia": ("Guia de escrita do motion", LEITURA),
    "motion_telas": ("Telas do palco (motion)", LEITURA),
    # blocos HTML aprovados (fase 2c): como a prancha — a amostra é job pesado, conta no limite e grava cache em
    # aprovacao/
    "blocos": ("Blocos HTML aprovados", ALTERA),
    # histórico (12/12): listar só lê; guardar/tirar estrela gravam o historico.json do job (não apaga nada)
    "historico": ("Histórico de gerações", ALTERA),
}

ESPERAR = "Quantos segundos esperar o resultado nesta chamada (0–80; passou disso, volta o job_id para consultar)."
COMUNS = {
    "cliente": "Identificador do cliente (marca), como em meus_clientes (ex.: \"prospecta\").",
    "projeto": "Nome do projeto do cliente, como em projetos (minúsculas, números e hífen).",
    "job_id": "O job_id devolvido pela chamada que não terminou.",
    "esperar_s": ESPERAR,
    "idioma": "Idioma da fala (padrão \"pt\").",
}
PARAMETROS: dict[tuple[str, str], str] = {
    ("listar_vozes", "genero"): "Filtro: \"feminina\" ou \"masculino\".",
    ("listar_vozes", "motor"): "Filtro: \"omnivoice\" (sotaque brasileiro nativo) ou \"voicebox\".",
    ("listar_vozes", "detalhe"): "true devolve tudo o que o motor sabe de cada voz.",
    ("listar_vozes", "idade"): "Filtro: \"criança\", \"adolescente\", \"jovem\", \"adulta\" ou \"madura\".",
    ("listar_vozes", "origem"): "Filtro: \"desenhada\" ou \"clonada\".",
    ("listar_vozes", "dono"): "Filtro: \"compartilhadas\" ou o cliente dono da voz.",
    ("falar", "texto"): "O texto a falar, como se fala (frases curtas; a voz já normaliza siglas e números).",
    ("falar", "voz"): "Nome da voz, como em listar_vozes (ex.: \"Helena\"). Use voz ou vozes.",
    ("falar", "vozes"): "Até 4 vozes para comparar o mesmo texto (no lugar de voz): um áudio e um job por voz.",
    ("falar", "formato"): "\"mp3\" (padrão) ou \"wav\".",
    ("falar", "instrucao"): "Estilo da fala, só nos motores que aceitam (Voicebox Qwen).",
    ("falar", "modelo"): "Motor do Voicebox para esta fala (raro; o padrão da voz já serve).",
    ("falar", "semente"): "Semente para repetir a mesma leitura.",
    ("falar", "velocidade"): "0.5–2.0; >1 fala mais rápido (todas as vozes).",
    ("falar", "versao"): "Só vozes OmniVoice: a versão da voz (ex.: \"v2\"); sem ela, a ativa.",
    ("falar", "cliente"): "Marca do texto, como em meus_clientes: a voz usa o dicionário de pronúncia dela "
                          "(opcional; não muda quem é dono das vozes).",
    ("clonar_voz", "nome"): "Nome da voz nova (nome de pessoa).",
    ("clonar_voz", "amostra_base64"): "A amostra de fala limpa, em base64.",
    ("clonar_voz", "nome_arquivo"): "Nome da amostra com extensão (ex.: amostra.wav), para saber o formato.",
    ("clonar_voz", "consentimento"): "true só com autorização expressa do dono da voz.",
    ("clonar_voz", "transcricao"): "O que é dito na amostra, palavra por palavra (melhora a voz).",
    ("clonar_voz", "adicionar"): "true para acrescentar a amostra a uma voz do Voicebox que já existe.",
    ("clonar_voz", "modelo_padrao"): "\"omnivoice\" (padrão, sotaque brasileiro) ou um motor do Voicebox.",
    ("desenhar_voz", "descricao"): "Atributos separados por vírgula (ex.: \"feminina, jovem, agudo\").",
    ("desenhar_voz", "nome"): "Sem nome: só prévias. Com nome (e a semente escolhida): cadastra a voz.",
    ("desenhar_voz", "semente"): "Semente da primeira prévia (ou a escolhida, ao cadastrar).",
    ("desenhar_voz", "variacoes"): "Quantas prévias gerar (1–4).",
    ("desenhar_voz", "texto_referencia"): "Texto que as prévias falam (opcional).",
    ("pronuncia", "acao"): "\"listar\", \"adicionar\", \"remover\" ou \"testar\".",
    ("pronuncia", "termo"): "A palavra como escrita (adicionar/remover).",
    ("pronuncia", "falar_como"): "Como a voz deve falar o termo (adicionar).",
    ("pronuncia", "texto"): "Texto para testar como a voz vai ler (testar).",
    ("criar_cliente", "cliente"): "Identificador do cliente novo: minúsculas, números, - e _ (ex.: \"otica-sol\").",
    ("criar_cliente", "nome"): "Nome do cliente como aparece, 1–80 caracteres (ex.: \"Ótica Sol\").",
    ("video", "comando"): "Um comando de comandos_video (ex.: \"receitas\", \"manifesto\", \"build\").",
    ("video", "opcoes"): "Opções do comando, como em comandos_video (ex.: {\"receita\": \"pergunta\"}).",
    ("produzir", "fonte"): "O nome_final de resultado_envio (ex.: acme-reel-abril.mov).",
    ("produzir", "fontes"): "Vários arquivos do mesmo vídeo: o nome_final de cada envio, na ordem em que aparecem "
                            "(o motor emenda num bruto só). Use no lugar de fonte, nunca junto; sem limite de quantidade.",
    ("produzir", "receita"): "Receita do cliente (meus_clientes); sem ela, a padrão.",
    ("produzir", "voz"): "Voz da narração (receita narrada), como em listar_vozes.",
    ("produzir", "decisoes"): "Respostas às pendências: {chave: valor} (audio.denoise, gancho, roteiro, cta, "
                              "narracao_job, edicao, destaques, cenas, trocar, blocos; motion = {roteiro_md, cenas_ts, "
                              "video_tsx}, os três na 1ª vez).",
    ("ajustar", "mudancas"): "Só o que muda: {\"gancho\", \"cta\", \"roteiro\", \"destaques\", \"cenas\", "
                             "\"trocar\", \"blocos\", \"motion\": {só os arquivos que mudaram}}.",
    ("motion_telas", "tela"): "O id de uma tela (da lista de motion_telas) para ver a ficha dela; sem ele, a lista.",
    ("entregar", "versao"): "Arquivo da versão aprovada (ex.: previa-3.mp4); sem ela, a mais recente.",
    ("revisao_listar", "projeto"): "Só as versões deste projeto (opcional).",
    ("revisao_mover", "versao"): "Arquivo da versão (ex.: v2.mp4 ou previa-3.mp4).",
    ("revisao_mover", "para"): "\"revisao\", \"cliente\", \"aprovado\" ou \"reprovado\".",
    ("revisao_mover", "motivo"): "Obrigatório ao reprovar (1–500 caracteres): o que precisa mudar.",
    ("enviar_arquivo", "nome"): "Nome do arquivo com extensão (ex.: reel-abril.mov).",
    ("enviar_arquivo", "tipo"): "\"bruto\" (gravação), \"material\" (b-roll, música, imagem) ou \"marca\" (logo, fonte).",
    ("enviar_arquivo", "tamanho"): "Tamanho do arquivo em bytes.",
    ("enviar_arquivo", "sha256"): "sha256 do arquivo inteiro (64 caracteres hexadecimais).",
    ("trazer_arquivo", "nome"): "Nome do arquivo com extensão.",
    ("trazer_arquivo", "tipo"): "\"bruto\", \"material\" ou \"marca\".",
    ("trazer_arquivo", "url"): "Link https público que aponta direto para o arquivo.",
    ("resultado_envio", "envio_id"): "O envio_id devolvido por enviar_arquivo ou trazer_arquivo.",
    ("meus_jobs", "horas"): "Janela em horas, de 1 a 72 (padrão 24).",
    ("marca", "acao"): "\"sugerir\" (pelo site ou pela paleta do logo; nada gravado), \"gravar\" ou \"desfazer\".",
    ("marca", "site"): "sugerir: link https do site do cliente (cores e fontes lidas de lá).",
    ("marca", "cores"): "{primaria, fundo, texto, superficie, texto_secundario, fundo_claro, borda} em #RRGGBB.",
    ("marca", "fontes"): "{titulo, texto} pelo nome no Google Fonts (só OFL/Apache) ou {familia, licenca: \"propria\"}.",
    ("marca", "logo"): "Nome do PNG já enviado (enviar_arquivo tipo marca). Nunca redesenhe o logo.",
    ("marca", "logo_url"): "Link https direto do PNG do logo (o estúdio baixa).",
    ("marca", "cta"): "{texto, apoio?, links?} da chamada final.",
    ("marca", "tema"): "\"escuro\" ou \"claro\".",
    ("receitas", "acao"): "catalogo | listar | criar | ajustar | remover | padrao | favoritar | desfazer.",
    ("receitas", "nome"): "Nome da receita do cliente (minúsculas, números e hífen).",
    ("receitas", "modelo"): "criar: receita global, motor (começar do zero) ou receita de de_cliente.",
    ("receitas", "de_cliente"): "criar: copiar da vitrine da agência (\"prospecta\", \"cubo\") ou do próprio cliente.",
    ("receitas", "opcoes"): "ajustar/criar: {opção: valor}; inválida volta ENTRADA_INVALIDA com as válidas.",
    ("receitas", "favorita"): "favoritar: true ou false.",
    ("prancha", "video_amostra"): "true gera também 6 s em mp4 por receita (demora mais).",
    ("aprovar_cliente", "citacao"): "As palavras do usuário ao aprovar (ou ao pedir para desfazer), 1–500 caracteres.",
    ("aprovar_cliente", "hash"): "O hash da prancha que o usuário viu (vem da última prancha); obrigatório para aprovar.",
    ("aprovar_cliente", "receitas"): "Quais receitas aprovar (padrão: todas).",
    ("blocos", "acao"): "catalogo (os blocos com o esquema) | amostra (quadro do bloco com a marca do cliente).",
    ("blocos", "busca"): "catalogo: palavras em português (ex.: \"preço\", \"desconto\"); sem ela, todos.",
    ("blocos", "nivel"): "catalogo: \"sobreposto\" (o único nesta fase).",
    ("blocos", "bloco"): "amostra: o nome do bloco no catálogo (ex.: \"preco-de-por\").",
    ("blocos", "parametros"): "amostra: {parâmetro: valor} do esquema; sem ele, padrões + exemplo. Nunca HTML.",
    ("blocos", "zona"): "amostra: topo | meio-baixo | canto-sup-esq | canto-sup-dir | canto-inf-esq (sem ela, a 1ª).",
    ("aprovar_cliente", "desfazer"): "true volta à aprovação anterior (sem hash).",
    ("historico", "acao"): "\"listar\" (padrão), \"guardar\" (estrela: não expira), \"tirar_estrela\" ou \"link\".",
    ("historico", "tipo"): "listar: \"voz\", \"video\", \"animacao\" ou \"imagem\"; vazio = todos.",
    ("historico", "periodo"): "listar: \"hoje\", \"7\" ou \"30\" (dias); vazio = os 30 dias.",
    ("historico", "guardados"): "listar: true = só os com estrela.",
    ("historico", "expirando"): "listar: true = só os que expiram em até 3 dias.",
    ("historico", "job_id"): "guardar, tirar_estrela e link: o job_id de uma geração sua (vem no listar).",
}


def ferramentas_registradas(mcp: MCPServer) -> list[Any]:
    """As ferramentas registradas, com título/anotações/parâmetros editáveis. O SDK não tem API pública para isso:
    este é o ÚNICO ponto que toca no gerente interno (`tool_manager`, se um dia ficar público; hoje `_tool_manager`).
    Se o SDK mudar, falha aqui na subida com a explicação (o teste de metadados também pega)."""
    for nome in ("tool_manager", "_tool_manager"):
        listar = getattr(getattr(mcp, nome, None), "list_tools", None)
        if callable(listar):
            return list(listar())
    raise RuntimeError("metadados: a versão do SDK do MCP mudou (sem tool_manager/_tool_manager.list_tools); "
                       "ajuste studio_mcp.metadados.ferramentas_registradas para o jeito novo de listar as ferramentas")


def aplicar(mcp: MCPServer) -> None:
    for ferramenta in ferramentas_registradas(mcp):
        if ferramenta.name in FERRAMENTAS:
            ferramenta.title, ferramenta.annotations = FERRAMENTAS[ferramenta.name]
        for nome, prop in (ferramenta.parameters.get("properties") or {}).items():
            descricao = PARAMETROS.get((ferramenta.name, nome)) or prop.get("description") or COMUNS.get(nome)
            if descricao:
                prop["description"] = descricao
            prop.pop("title", None)  # "Esperar S", "Job Id": o título automático do pydantic não diz nada
