# cubo-studio-api

Central do cubo-studio: recebe comandos das skills, aplica a trava de um job pesado por vez, bloqueia GPU na
janela de produção, confere VRAM e despacha para os motores. Spec: repo `cubo-studio-infra`.

## Variáveis de ambiente

| Variável | Obrigatória | Padrão | Exemplo |
|---|---|---|---|
| `STUDIO_ROOT` | sim | `/studio` (Docker) | `/studio` |
| `STUDIO_TOKEN` | sim (≥ 32 caracteres) | | gerado com `openssl rand -hex 32` |
| `STUDIO_TOKEN_VOZ` | não (≥ 32 caracteres; vazio = desligado) | | token restrito a `falar`, `clonar-voz` e `listar-vozes`, para acesso externo (Hermes) |
| `STUDIO_TOKEN_MCP` | não (≥ 32 caracteres; vazio = desligado) | | token do MCP: voz + motor de vídeos (`videos-*`), mesmas regras de arquivo do de voz; lista só as capacidades dele |
| `STUDIO_MOTORES` | sim | `[]` | `["http://motor-video:8000","http://motor-transcricao:8000"]` |
| `STUDIO_PADROES` | não | `{}` | `{"transcrever":"motor-transcricao"}` |
| `STUDIO_JANELA_DIAS` | não | `[0,1,2,3,4]` | 0 = segunda |
| `STUDIO_JANELA_INICIO` / `STUDIO_JANELA_FIM` | não | `11:15` / `13:00` | |
| `STUDIO_FUSO` | não | `America/Sao_Paulo` | |
| `STUDIO_VRAM_MARGEM_MB` | não | `1024` | |
| `STUDIO_MAX_LEVES` | não | `2` | |
| `STUDIO_MAX_ARQUIVO_MB` | não | `50` | teto do `PUT /arquivos` e do `GET /arquivos` só do token de voz; o GET dos tokens completo e do MCP não tem teto (streaming com Range: links de entrega) |
| `STUDIO_MOTOR_TOLERANCIA_S` | não | `60` | segundos de falha contínua do `/health` até marcar o job como erro |
| `STUDIO_FILA` | não | `true` | `false` volta ao comportamento antigo (409/423 para job pesado) |
| `STUDIO_FILA_INTERVALO_S` | não | `5` | de quanto em quanto tempo a fila anda sozinha |
| `STUDIO_FILA_MAX_H` | não | `24` | job que espera mais que isso vira erro `FILA_EXPIRADA` (a mensagem diz quanto esperou e o último motivo, ex.: GPU) |
| `STUDIO_JOBS_CACHE_S` | não | `1.5` | por quanto tempo a varredura de `trabalho/` (GET `/jobs`, `/estado`, fila) é reaproveitada (0–5; 0 = sem cache). Escrita da própria central invalida na hora; o que o motor grava aparece em até esse tempo |
| `STUDIO_TETO_MIN_S` | não | `10800` | teto de execução de cada job = `max(3 × estimativa_s, isto)` (3 h = o `timeout_s` do render e do entregar no motor de vídeos); passou, vira `TEMPO_ESGOTADO`, a vaga é liberada e a central pede `DELETE /jobs/{id}` ao motor (melhor esforço; os motores ainda não têm a rota — 404/405 é esperado — e o job para no próximo passo do motor) |

## Endpoints

Todos exigem `Authorization: Bearer <token>`, exceto `GET /saude`.

Pelo endereço público (túnel Cloudflare, detectado pelos cabeçalhos `Cf-Ray`/`Cf-Connecting-Ip`) o token completo
recebe `403 PROIBIDO`: lá só vale o token de voz. Os tokens completo e do MCP ficam na rede interna (Tailscale e a
rede do compose: o MCP chama `http://api:8000`).

Cada job grava `escopo_origem` (`total`, `voz`, `mcp`, `painel` ou `central`) no `job.json` e no status. Os tokens
de voz e do MCP só leem/cancelam (`GET`/`DELETE /jobs/{id}`, `GET /arquivos/trabalho/<id>/saida/...`) jobs que eles
mesmos criaram; job antigo, sem o campo, só o token completo vê.

Jobs de antes do `escopo_origem` são migrados a cada subida (idempotente: quem já tem o campo não é tocado):
`origem` `painel`/`central` no `job.json` vira esse escopo; `videos-*`/`pronuncia` com `cliente` viram `mcp` (era o
único token restrito que os pedia); os de voz (`falar`, `clonar-voz`...) ficam sem, porque voz e MCP pedem as mesmas
capacidades e o `cliente` não diz qual token foi — esses só o token completo vê.

Com o `STUDIO_TOKEN_VOZ` (escopo de voz) a central responde `403 PROIBIDO` a tudo que não seja: `GET /estado`;
`GET /jobs`; `POST /jobs` de `falar`/`clonar-voz`/`listar-vozes` com entradas só em `trabalho/hermes/`;
`GET`/`DELETE /jobs/{id}` e `GET /arquivos/trabalho/<id>/saida/...` de jobs criados por ele;
`PUT /arquivos/trabalho/hermes/...`. A capacidade `pronuncia` (dicionário de pronúncia por marca) é só do token do
MCP, que confere a marca do usuário.

O token do MCP também lê (`GET /arquivos/...`, com `Range`) a mídia das versões que ele linka em `projetos` e
`revisao_listar`: `clientes/<marca>/projetos/<projeto>/entregas/*.mp4|jpg`, `.tmp/previa-*.mp4|jpg` e
`.tmp/*folha*.jpg` — o caminho pedido e o resolvido (symlinks seguidos) têm de casar a regra; a marca do usuário o
MCP confere antes de assinar o link.

`GET /estado` para token restrito: `trava` sem `job` e `por_motor` só `{motor: true}`; na `fila`, `id` e `cliente`
só dos jobs do `?cliente=<usuário>` pedido (o MCP manda o usuário dele) e do mesmo escopo; dos outros, só
`capacidade`, `etapa` e `posicao` (na fila do mesmo motor).

| Método | Caminho | Função |
|---|---|---|
| GET | `/saude` | Vivo (para o healthcheck) |
| GET | `/capacidades` | Capacidades, motores, padrão, parâmetros |
| GET | `/estado` | Trava, leves ativos, janela, GPU |
| POST | `/jobs` | `{capacidade, motor?, entradas[], parametros{}, estimativa_s?}` → 202 |
| GET | `/jobs?horas=24` | `{"jobs": [{id, capacidade, status, etapa, progresso, cliente, projeto, criado_em, atualizado_em, estimativa_s, previsao_inicio, bloqueado_por, marca}]}`: ativos + finalizados nas últimas `horas` (1–168), mais novos primeiro, máx. 100. `cliente` = quem pediu (o usuário do MCP); `marca` = `parametros.cliente` dos `videos-*`. Total vê tudo; mcp, as capacidades dele, com `id` e `cliente` só dos que ele criou (os demais com `null`); voz, os que criou |
| GET | `/jobs/{id}` | Status do job (na fila: `posicao`, `previsao_inicio`, `bloqueado_por`) |
| GET | `/arquivos/{caminho}` | Lê arquivo pequeno |
| PUT | `/arquivos/trabalho/{caminho}` | Envia arquivo pequeno |
| GET | `/revisao?cliente=<marca>` | Versões da marca no quadro de revisão (status, histórico, último motivo de reprovação). Tokens total e mcp |
| POST | `/revisao/mover` | `{cliente, projeto, versao, para, motivo?, de?, quem}` → move a versão no quadro (409 se a transição não vale). Tokens total e mcp |

Erros: `{codigo, mensagem, detalhes}` com `400 ENTRADA_INVALIDA`, `401 NAO_AUTORIZADO`, `404 NAO_ENCONTRADO`,
`409 OCUPADO` (com `previsao_fim` quando o job atual tem `estimativa_s`), `423 JANELA_PRODUCAO`,
`502 MOTOR_INDISPONIVEL`, `503 VRAM_INSUFICIENTE`. Um job em andamento pode virar erro com
`MOTOR_INDISPONIVEL` (motor sem responder por `STUDIO_MOTOR_TOLERANCIA_S`), `MOTOR_PERDEU_JOB` ou
`TEMPO_ESGOTADO` (passou do teto, ver `STUDIO_TETO_MIN_S`).
Motor sem vaga (o motor responde `409 OCUPADO`, ex.: o motor-voz com 1 vaga rodando um `listar-vozes`): job pesado
na fila volta para `na_fila` (`etapa` "aguardando o motor terminar o job atual"); job despachado direto (leve)
recebe `409 OCUPADO` com `detalhes.tentar_em_s` (15) e a pasta dele é apagada (o motor nem o recebeu).
Enquanto o POST ao motor está em andamento (até 10 s), o job aparece `aceito` com `etapa` "entregando ao motor": nessa
janela ele ainda pode sumir (o 409 acima). Os dois motores (voz e vídeos) trocam a etapa quando começam ("carregando
modelo"/"processando"); de qualquer forma a leitura (GET /jobs e GET /jobs/{id}) só mostra "entregando ao motor" com o
job `aceito` — rodando ou terminado, a etapa sai "" (derivada; o `status.json` do motor não é regravado).
`POST /jobs` nunca marca `origem` e recusa (403 `PROIBIDO`) `videos-entregar` com `forcar`: forçar uma entrega
reprovada é decisão humana, só pelo painel (job com `origem: "painel"`); o motor recusa `forcar` de outra origem.

Quadro de revisão: o status de cada versão fica em `trabalho/revisao/revisoes.json` (escrita atômica, com trava;
`PUT /arquivos` não grava em `trabalho/revisao/`). O painel mostra o quadro em `/painel/quadro`.

`PUT /arquivos/trabalho/...` recusa (400) diretórios, a própria pasta `trabalho` e, dentro de
`trabalho/` (em qualquer nível, sem diferenciar maiúsculas), os nomes reservados `job.json`, `status.json` e `log.txt`. O corpo é gravado em
streaming e abortado ao passar de `STUDIO_MAX_ARQUIVO_MB`.

## Fila de jobs pesados

Com `STUDIO_FILA=true` (padrão), job pesado **nunca** recebe `409 OCUPADO`, `423 JANELA_PRODUCAO` nem
`503 VRAM_INSUFICIENTE`: entra com `status: "na_fila"`, `posicao` e `etapa` dizendo o que espera (a vez, o fim do
horário da produção, a GPU liberar, o motor responder). A cada `STUDIO_FILA_INTERVALO_S` (e a cada `GET /jobs/{id}`
de job na fila) a central manda para o motor o 1º da fila que pode rodar agora, sempre um pesado por vez. Um job
preso (motor fora do ar, janela) não segura os de trás que podem rodar (ex.: render sem GPU durante a janela).
GPU ocupada pela produção aparece como pouca VRAM livre, e o job espera. A fila vive nas pastas dos jobs: sobrevive
a reinício. Jobs leves continuam sem fila. `GET /estado` lista a fila.

Job na fila traz `previsao_inicio` (ISO, estimativa: o que falta do pesado atual do motor + as `estimativa_s` à
frente no mesmo motor + o pesado de GPU grande de outro motor, para os grandes; empurrado para o fim da janela se
cair nela; `null` se algo à frente não tem estimativa ou a GPU está com a produção) e `bloqueado_por`, sem ids:
`motor_ocupado`, `gpu_ocupada_outro_motor`, `janela`, `vram` (ou `null`).

## Vivacidade dos jobs

Para um job não finalizado a central consulta o `/health` do motor (timeout de 2 s), que deve trazer
`jobs_ativos`:

- job presente em `jobs_ativos` (ou `jobs_ativos` ausente): vivo;
- saúde OK mas job ausente de `jobs_ativos` e `status.json` ainda não final: erro `MOTOR_PERDEU_JOB`;
- `/health` falhando: o job continua ocupando a trava até a falha durar `STUDIO_MOTOR_TOLERANCIA_S`
  seguidos, quando vira erro `MOTOR_INDISPONIVEL`.

Após reiniciar a central, cada job não finalizado volta à vaga dele (pesada ou leve, pelo manifest ou, com o motor
fora do ar, pelo `pesada` gravado no status; job antigo sem o campo conta como pesado). Com a fila ligada, um pesado
ainda `aceito` que o motor (respondendo) não mostra em `jobs_ativos` nunca começou: volta para a fila.

Se o despacho (`POST /jobs` no motor) estoura o tempo, a central consulta o `/health`: se o job já está em
`jobs_ativos`, o despacho vale como aceito; em recusa ou conexão negada o job vira erro e o cliente recebe 502.

Respostas de `/health` malformadas (não-objeto, `gpu` sem `vram_livre_mb` inteiro) contam como motor indisponível.
Se o motor informa `modelo_carregado: true` e não informa `vram_residente_mb` (motor antigo), a checagem de VRAM
livre é dispensada (o modelo já ocupa a VRAM). Com `vram_residente_mb`, o `modelo_carregado` é ignorado (o
motor-voz o mantém verdadeiro 120 s depois de descarregar) e vale só o desconto do residente.
Se informa `vram_residente_mb` (`{capacidade: MB}`: a VRAM que ele já ocupa e que o job reaproveita ou que ele
libera antes de carregar), a central exige `max(0, vram_mb - residente) + margem` livres em vez de
`vram_mb + margem`. Sem o campo (motor antigo), ou com valor que não seja inteiro >= 0, vale 0: o comportamento de
antes. Sem isso, o modelo parado do próprio motor fazia a fila esperar por ele mesmo.

Nenhuma chamada de rede aos motores (`/health`, `/manifest`, despacho, cancelamento) acontece com o lock da central:
o `/health` é buscado antes e a decisão (vagas, erros) é tomada depois, com o lock; o despacho reserva a vaga com o
lock e faz o `POST` sem ele. Um motor lento atrasa só quem espera por ele.

## Painel

Senha própria (HTTP Basic, `STUDIO_PAINEL_SENHA_SHA256`), também para o Studio. 10 senhas erradas em 10 min do mesmo
IP (`Cf-Connecting-Ip`; sem ele, o IP do par) bloqueiam esse IP por 15 min com `429` e `Retry-After` (em memória:
reiniciar a central zera).

## Documentação interativa

`/docs`, `/redoc` e `/openapi.json` ficam desativados; esta README é a referência da API.

## Desenvolvimento

```bash
uv run pytest
STUDIO_ROOT=/caminho STUDIO_TOKEN=$(openssl rand -hex 32) uv run uvicorn studio_api.servidor:app --port 8100
```

### Usuário do container
O processo roda com `APP_UID`/`APP_GID` (build args, padrão 1001 = usuário `david` no cubo-render),
para os arquivos em `/studio` ficarem com dono `david`. Em outra máquina, sobrescreva nas
**Build Variables** do Coolify.
