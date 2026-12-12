# MCP do cubo-studio

Um servidor MCP só (Streamable HTTP), com as ferramentas do estúdio, para qualquer agente: cada Hermes, o Claude…
Roda como serviço `mcp` no mesmo app da central (`cubo-studio-api`) e fala com ela pela rede interna, com o token
restrito do MCP (`STUDIO_TOKEN_MCP`: voz + `videos-*`). Endereço público: `https://studio-mcp.cubosuite.com.br/mcp`
(túnel Cloudflare).

## Rotas

| Rota | Acesso |
|---|---|
| `/mcp` | `Authorization: Bearer <token do cliente>` ou, com o OAuth ligado, `Bearer <access token OAuth>` (vira `MCP_OAUTH_IDENTIDADE`) |
| `/.well-known/oauth-protected-resource[/mcp]`, `/.well-known/oauth-authorization-server`, `/register`, `/authorize`, `/entrar`, `/token` | só com `MCP_OAUTH_SENHA_SHA256`; sem ela, 404 (ver "Claude web: conector com senha") |
| `/a/<link>/<arquivo>` | link assinado (HMAC), expira em `MCP_LINK_HORAS`; abre inline e aceita `Range` (206/416), para o player do navegador tocar e avançar |
| `/e/<envio>/<n>` (PUT) e `/e/<envio>/concluir` (POST) | o `envio_id` (192 bits, uso único, 1 h renovada a cada parte) é a credencial; repassa em streaming à central (`/envios/...`) |
| `/saude` | livre |
| `/hermes` | livre: como conectar + o mesmo guia das `instructions` do MCP (`instrucoes.py`, texto-fonte único) |
| resto | 404 |

## Ferramentas

| Escopo | Ferramentas |
|---|---|
| `voz` | `estado_estudio`, `listar_vozes`, `falar`, `resultado_fala`, `cancelar_fala`, `desenhar_voz` (prévias), `resultado_desenho`, `pronuncia` |
| `voz-clonar` | `clonar_voz` e `desenhar_voz` com `nome` (cadastram perfis de voz, que são de todos: só para quem é dono das vozes) |
| `videos` | `meus_clientes`, `projetos`, `comandos_video`, `video`, `resultado_video`, `cancelar_video` (motor-videos), só nos `clientes` do token |
| `videos` + `clientes: ["*"]` | `criar_cliente` (cliente novo com a marca provisória; os outros tokens recebem `PROIBIDO`) |
| `videos` | `enviar_arquivo`, `trazer_arquivo`, `resultado_envio` → `produzir` → `ajustar` → `entregar` (do bruto à entrega) |
| `videos` | `revisao_listar`, `revisao_mover` (quadro de revisão) |
| `videos` ou `voz` | `meus_jobs` (fila, andamento e prévias prontas das últimas 24 h: os jobs do token e os das marcas dele, sem id alheio) |

Título, anotações MCP (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) e a descrição de cada
parâmetro ficam em `metadados.py` (um teste garante que nenhuma ferramenta fica sem).

O que a conversa recebe:
- **Prévia na conversa:** `produzir`, `ajustar`, `video previa` e `resultado_video` devolvem o link (inline, com
  Range), a frase pronta `para_o_usuario` ("Prévia pronta: <link> (vale 24 h)") e a `folha` de quadros da prévia como
  imagem JPEG (até 600 KB; acima disso só o link).
- **Espera legível:** job na fila ou rodando volta com `comeca_por_volta_de` (hora de Brasília, de
  `previsao_inicio`), `para_o_usuario` (com o motivo de `bloqueado_por`) e `consultar_de_novo_em_s` (proporcional à
  estimativa, de 20 s a 10 min).
- **Estimativa do produzir:** 1200 s (narrada 900 s, `ajustar` 600 s). A central só a usa para não despachar um job
  que tocaria o horário da produção e para a previsão da fila; o job que passar dela segue até o fim. O valor
  antigo (3600 s) travava a fila desde 10h15.
- **`meus_clientes`:** nome, receitas, receita padrão e nº de projetos, pelo comando `clientes` do motor (cache de 10
  min), filtrado pelo token; sem o motor, só os identificadores. Cliente errado = `NAO_ENCONTRADO` com sugestão
  ("Você quis dizer 'acme'?") e a lista dos seus, sem o nome do token.
- **`criar_cliente(cliente, nome)`:** só token com `clientes: ["*"]` (os outros: `PROIBIDO` "seu acesso é só a marcas
  definidas"). Roda o comando leve `videos-cliente-novo` do motor (`pp cliente-novo`): cria `clientes/<cliente>/`
  com a marca provisória (`_pendente`: logo, cores, fontes, CTA). Já existe = `ENTRADA_INVALIDA` (nada é
  sobrescrito). Responde `para_o_usuario` ("Cliente <nome> criado. Falta a marca: logo, cores e fontes — preencha no
  painel/pasta marca/"), `pendente` e `proximo`; o cache de `meus_clientes` é invalidado, então o novo já aparece.
- **`projetos(cliente)`:** projetos (mais recente primeiro) com versões, QC, status no quadro e link de cada versão.
  `revisao_listar` também traz o link e o histórico em frases ("aprovado por claude-web-david em 07/12 14:03").
- **`entregar(cliente, projeto, versao?)`:** move a versão até aprovado no quadro e roda `videos-entregar`; nunca
  entrega versão REPROVADA (QC ou quadro) e não tem `forcar`. As instruções mandam chamar só depois do "aprovado"
  explícito do usuário. Só entrega a última prévia e manda `versao=previa-N.mp4` ao motor, que confere pelo build
  (lê o schema no `/capacidades`; sem conseguir ler, `MOTOR_INDISPONIVEL` antes de mexer no quadro; motor antigo sem
  `versao`: o MCP confere pela data do catálogo, contando prévias e entregas). Já entregue (a entrega é mais nova
  que todas as prévias): devolve o link do mp4 existente (`ja_entregue`), sem job. Job do projeto aberto (GET /jobs
  com `horas=1`: os ativos sempre vêm) ou outra entrega do mesmo projeto começando (trava em memória por marca e
  projeto): `PROJETO_OCUPADO`. Job não criado ou versão recusada pelo motor (`ENTRADA_INVALIDA`, também quando chega
  pelo `resultado_video`): a aprovação é desfeita e a mensagem diz onde a versão ficou ("a versão ficou em Revisão
  interna").
- **`ajustar(cliente, projeto, mudancas)`:** `gancho`, `cta`, `roteiro`, `destaques`, `cenas` → `produzir` do projeto
  com essas decisões.
- **`listar_vozes`:** `{nome, genero, tom, motor}` (OmniVoice primeiro), filtros `genero`/`motor`, `detalhe: true`
  devolve o completo; cache de 10 min por dono das vozes; motor ocupado (409 `OCUPADO`) tenta de novo após
  `tentar_em_s` e, se não der, usa a última lista guardada.
- **`pronuncia(cliente, acao, termo?, falar_como?, texto?)`:** listar/adicionar/remover/testar no dicionário do
  motor de voz (o dicionário é o da marca `cliente`). `falar(..., cliente=<marca>)` manda a marca ao motor como
  `pronuncia_cliente` e mostra o `texto_falado` e as `substituicoes` (curtas: "SP → São Paulo; leads → lides").
- **Erros:** argumento faltando ou de tipo errado vira `ENTRADA_INVALIDA` em pt-BR (sem o texto do pydantic);
  comando de projeto sem projeto lista os projetos do cliente; `MOTOR_PERDEU_JOB`, `MOTOR_INDISPONIVEL`,
  `TEMPO_ESGOTADO` e `OCUPADO` chegam com o que fazer.

Quadro de revisão: `revisao_listar(cliente, projeto?)` devolve as versões da marca com `status` e
`ultimo_motivo_reprovacao`; `revisao_mover(cliente, projeto, versao, para, motivo?)` move uma versão (`versao` = nome do
arquivo; `para` = `revisao`, `cliente`, `aprovado` ou `reprovado`, este com motivo de 1–500 caracteres). Caminhos:
produzido → revisao → cliente → aprovado|reprovado; revisao → aprovado|reprovado; reprovado → revisao; aprovado → revisao (desfazer). O histórico
guarda o nome do token. Usa o escopo `videos` (revisar faz parte do fluxo do reel e não pede mexer em `MCP_CLIENTES`);
marca fora de `clientes` recebe o mesmo "não encontrado" de uma marca que não existe.

Cada job leva o nome do cliente (`cliente` na central): `resultado_fala` e `cancelar_fala` só funcionam nos
jobs do próprio cliente, e `estado_estudio` mostra só a fila dele (mais `fila_total`).

`falar` devolve o áudio embutido (até `MCP_AUDIO_INLINE_MB`) e uma `url`. Espera no máximo `MCP_ESPERA_MAX_S`
(80 s: o túnel corta resposta parada por 100 s); passou disso, devolve `job_id` para `resultado_fala`.

Nova área = `src/studio_mcp/ferramentas/<área>.py` com `registrar(...)`, um escopo novo e o token restrito
correspondente na central.

## Envio de arquivos e produzir

- `enviar_arquivo(cliente, nome, tipo, tamanho, sha256)` cria o envio na central (`POST /envios`) e devolve
  `url_parte` (`/e/<envio>/{n}`), `url_concluir`, `parte_bytes` (50 MB: o túnel recusa pedido acima de 100 MB),
  `partes`, `expira_em` e `instrucoes` (Python e curl). Conta 1 pedido no limite por hora.
- As partes chegam sem token em `/e/...` e vão em streaming para `PUT /envios/<id>/partes/<n>` na central (pela rede
  interna, com `STUDIO_TOKEN_MCP`). Cada parte tem o tamanho exato; reenvio substitui.
- O concluir devolve 202: a central junta em segundo plano, confere tamanho, sha256 e o tipo pela assinatura do
  conteúdo e cria o job `videos-receber` (`origem: "central"`; nenhum token pede essa capacidade), que confere com
  ffprobe e copia para `brutos/<cliente>-<nome>.<ext>` (bruto; o prefixo só entra se o nome ainda não começa
  com `<cliente>-`), `clientes/<c>/materiais/{videos,audio,fotos}/`
  (material) ou `clientes/<c>/marca/{logo,fontes}/` (marca). Nome em uso com outro conteúdo = `NOME_EM_USO`.
- Limites: 4 GB (bruto/material), 50 MB (marca); 2 envios abertos por token; disco acima de 85% =
  `DISCO_CHEIO`, em qualquer tamanho (só o disco dos envios, `/data` no host, contando a reserva dos envios em
  curso; a conta é a do `df`, sem os blocos reservados do root);
  partes abandonadas somem em 2 h. Envio de outro token = "não encontrado".
- `trazer_arquivo(cliente, nome, tipo, url)`: a central baixa de `https` público (sem IP interno, nem por
  redirecionamento ou DNS), com os mesmos limites e 30 min no máximo.
- `produzir(cliente, fonte, receita?, voz?, decisoes?, projeto?)` cria `videos-produzir` (pesado, exclusivo no
  projeto: nenhum outro `videos-*` do projeto roda junto). Termina em `estado: "pendente"` (com `pendencias`) ou
  `estado: "previa"` (link de 24 h) ou `estado: "reprovado"` (QC reprovou: `previa_reprovada` = link de 24 h do
  arquivo `previa-REPROVADA.mp4`, com `rotulo`, `problemas`, `pergunta` e `saidas` — para o usuário, nunca para o
  cliente). `resultado_video` acompanha quando passa de 80 s. Nunca entrega.
- `entregar` e `video entregar` nunca levam `forcar` (nem `origem`): o MCP recusa com `PROIBIDO`; forçar é decisão humana, só pelo
  painel (job com `origem: "painel"`). `master` avulso não é mais remoto. Erros `TRAVADO` e `ENTRADA_INVALIDA` do
  motor chegam com o que fazer.

Claude web: precisa de "Execução de código" ligada e de `studio-mcp.cubosuite.com.br` liberado no acesso à rede.

## Variáveis

| Variável | Exemplo |
|---|---|
| `MCP_CENTRAL_TOKEN` | o mesmo valor de `STUDIO_TOKEN_MCP` (o nome antigo `MCP_CENTRAL_TOKEN_VOZ` ainda vale) |
| `MCP_CLIENTES` | `{"hermes-cubo":{"token_sha256":"<sha256 do token>","escopos":["voz","videos"],"clientes":["cubo"]}}` (`clientes: ["*"]` = todos) |
| `MCP_SEGREDO_LINKS` | `openssl rand -hex 32` |
| `MCP_URL_PUBLICA` | `https://studio-mcp.cubosuite.com.br` |
| `MCP_HOSTS` | `["studio-mcp.cubosuite.com.br"]` |
| `MCP_JOBS_POR_HORA` | `60` (por cliente) |
| `MCP_OAUTH_SENHA_SHA256` | sha256 da senha do estúdio (`scripts/criar-senha-mcp.sh` no `cubo-render`); vazio = OAuth desligado |
| `MCP_OAUTH_IDENTIDADE` | `claude-web-david` (padrão); precisa existir em `MCP_CLIENTES`, senão a configuração não carrega |
| `MCP_OAUTH_REDIRECTS` | `["https://claude.ai/api/mcp/auth_callback","https://claude.com/api/mcp/auth_callback"]` (padrão; comparação exata) |
| `MCP_OAUTH_DIR` | `/studio/mcp-oauth` (padrão; volume próprio, guarda só hashes em `oauth.json`) |

O nome de cada token (a chave em `MCP_CLIENTES`) segue `^[A-Za-z0-9_.-]{1,64}$` (vai para a central como `cliente`
dos jobs e `quem` no quadro); fora disso a configuração não carrega.

Campos de cada token em `MCP_CLIENTES`:

| Campo | Para quê |
|---|---|
| `token_sha256` | sha256 do token (o token em si nunca fica aqui) |
| `escopos` | `voz`, `voz-clonar`, `videos`... |
| `clientes` | marcas que o token edita no motor de vídeos (`["*"]` = todas) |
| `cliente_voz` | opcional; dono das vozes no motor de voz (`^[a-z0-9][a-z0-9_-]{0,49}$`). O MCP manda esse valor como `cliente` ao motor em `listar_vozes`, `falar`, `desenhar_voz` e `clonar_voz`; o Hermes nunca escolhe (o `cliente` de `falar` é a marca, só para o dicionário de pronúncia). Sem ele, o motor só enxerga as vozes compartilhadas e `clonar_voz` é recusado |

Exemplo: o Hermes e o Claude web do David editam vídeo e geram narração (`videos` + `voz`) e usam a voz "David
Borges", que é do grupo `cubo`:

```json
{"hermes-david": {"token_sha256": "<sha256 do token>", "escopos": ["voz", "videos"],
                  "clientes": ["*"], "cliente_voz": "cubo"},
 "claude-web-david": {"token_sha256": "<sha256 do token>", "escopos": ["voz", "videos"],
                      "clientes": ["*"], "cliente_voz": "cubo"}}
```

Recomendação de escopos: quem produz vídeo precisa de `videos` **e** `voz` (narração, pronúncia, vozes). `voz-clonar`
só quando o usuário pedir para cadastrar vozes (é a permissão de criar/alterar perfis de voz de todos); sem pedido,
deixe de fora.

Novo cliente: gerar um token (`openssl rand -hex 32`), guardar só o sha256 em `MCP_CLIENTES` e entregar o token ao
dono (no `.env` dele, nunca no chat).

## Claude web: conector com senha

O claude.ai (navegador e celular) entra pelo OAuth do próprio MCP, com uma senha do estúdio, e passa a usar as
ferramentas como `MCP_OAUTH_IDENTIDADE` (padrão `claude-web-david`), com os escopos, clientes e `cliente_voz` dela em
`MCP_CLIENTES`. O Hermes continua com o Bearer de sempre.

Ligar (uma vez):

1. No host, criar a pasta do volume com dono UID 1001 (o usuário do container):
   `sudo mkdir -p /data/david/cubo-studio/mcp-oauth && sudo chown 1001:1001 /data/david/cubo-studio/mcp-oauth && sudo chmod 700 /data/david/cubo-studio/mcp-oauth`.
2. No terminal do David, no `cubo-render`: `bash scripts/criar-senha-mcp.sh`. A senha aparece uma vez (guardar no
   gerenciador de senhas); o script imprime só o sha256.
3. No Coolify (app `cubo-studio-api`): `MCP_OAUTH_SENHA_SHA256=<sha256>`. Conferir que `claude-web-david` existe em
   `MCP_CLIENTES` (o `token_sha256` dele pode ser de um token qualquer que ninguém usa). Redeploy.
4. No claude.ai: Configurações → Conectores → Adicionar conector personalizado → URL
   `https://studio-mcp.cubosuite.com.br/mcp` (sem Client ID/Secret) → Conectar → a página "Cubo Studio" pede a senha.

Como funciona: `/mcp` sem token responde 401 com `WWW-Authenticate: Bearer resource_metadata=".../.well-known/oauth-protected-resource/mcp"`;
o claude.ai lê os metadados, faz o cadastro dinâmico em `/register` (só `redirect_uri` de `MCP_OAUTH_REDIRECTS`), abre
`/authorize` (PKCE S256 obrigatório), que leva à página `/entrar`. Senha certa → código de uso único (5 min) →
`/token` dá access token de 1 h e refresh de 30 dias, que gira a cada uso (o claude.ai renova sozinho).

- 5 senhas erradas por IP (`CF-Connecting-IP`) a cada 15 min; depois, 429 até a janela passar. Cada página de
  senha aceita 5 erros e depois queima; acima de 50 erros de todos em 15 min, 429 para todos (o IP do cabeçalho é
  forjável se alguém chegar ao container sem passar pela Cloudflare).
- O container só recebe tráfego pelo cloudflared (`expose`, sem `ports` no compose); por isso o `CF-Connecting-IP`
  é confiável. Não publique a porta 8000.
- Cadastro: 10 por IP por hora; no máximo 100 clientes, e só sai quem nunca concluiu login (o claude.ai logado fica).
  `/authorize`: 30 por IP a cada 10 min; no máximo 200 páginas de senha abertas.
- `resource` diferente de `https://studio-mcp.cubosuite.com.br/mcp` no `/authorize`: `invalid_target`.
- Sem pasta gravável o MCP não sobe (erro claro no log). `oauth.json` corrompido: o MCP sobe vazio (guarda o
  arquivo ruim como `oauth.json.corrompido-<hora>`) e o claude.ai pede a senha de novo.
- Segredos de cliente, códigos e tokens ficam só como sha256 em `MCP_OAUTH_DIR/oauth.json` (sobrevive a reinícios).
- Página sem JavaScript, com token CSRF no formulário, `X-Frame-Options: DENY`, CSP `frame-ancestors 'none'` e
  `Referrer-Policy: same-origin` (aceita `Origin` do próprio estúdio ou `null`); mostra o nome do cliente e o
  aviso "só digite a senha se você acabou de clicar em Conectar no claude.ai".

**Emergência** (senha vazou, celular perdido): rodar o script de novo e trocar `MCP_OAUTH_SENHA_SHA256` no Coolify.
Todos os tokens emitidos morrem no redeploy (cada um guarda a "geração" da senha); o claude.ai pede a senha nova.
Para desligar de vez, apagar a variável: as rotas OAuth voltam a 404.

## Hermes

```yaml
mcp_servers:
  cubo-studio:
    url: "https://studio-mcp.cubosuite.com.br/mcp"
    headers:
      Authorization: "Bearer ${CUBO_STUDIO_MCP_TOKEN}"
    timeout: 120
```

## Testes

`uv run --group dev pytest`
