# cubo-studio-motor-voz

Motor de voz do cubo-studio. É um **adaptador**: segue o contrato dos motores (`/manifest`, `/health`, `/jobs`,
pasta `trabalho/<job_id>/`) e repassa o trabalho para a API HTTP do **[Voicebox](https://github.com/jamiepine/voicebox)**,
que roda como outro serviço no mesmo compose e é quem usa a GPU (Qwen3-TTS, Chatterbox Multilingual etc.).

A UI do Voicebox fica em `https://voz.cubosuite.com.br` (basic auth no Traefik) para uso direto; as skills usam o
motor-voz pela central.

> **Regra:** clone só a **sua** voz ou a de quem te deu autorização expressa. `clonar-voz` recusa o job sem
> `consentimento: true` e grava a declaração (com data) na descrição do perfil e no `voz.json`.

## Capacidades

| Capacidade | Faixa | Entradas | Parâmetros | Saídas |
|---|---|---|---|---|
| `falar` | pesada, GPU (via Voicebox), `vram_mb` 5000 | nenhuma, ou um `.txt` (UTF-8) | `voz` (nome ou id, obrigatório), `texto` (senão usa o `.txt`; até 50 000 caracteres), `modelo` (`qwen`, `chatterbox`, … ; padrão: o do perfil, senão `qwen`), `tamanho_modelo` (`1.7B`/`0.6B`, só Qwen; padrão 1.7B), `idioma` (`pt`), `formato` (`wav`/`mp3`, padrão `wav`), `semente`, `instrucao`, `velocidade` (0.5–2.0), `cliente`, `normalizar` (padrão `true`: escreve o texto como se fala, ver [Pronúncia pt-BR](#pronúncia-pt-br-o-texto-como-se-fala-não-como-se-escreve)), `versao` (só OmniVoice, ex. `v2`; padrão: a ativa). Voz OmniVoice (tipo `omnivoice` no `listar-vozes`) vai para o `desenhista`, a menos que `modelo` peça um motor do Voicebox | `fala.wav` ou `fala.mp3`, `fala.json` (com `texto`, `texto_falado`, `substituicoes`, `avisos` e, no OmniVoice, `versao`) |
| `clonar-voz` | pesada, GPU (via Voicebox), `vram_mb` 3000 | uma amostra de áudio (`.wav .mp3 .m4a .ogg .flac .aac .webm .opus`, 2 a 30 s) | `nome` (obrigatório, a menos que venha `versao_de`), `consentimento: true` (obrigatório), `transcricao` (o que é dito na amostra; sem ela o Whisper do Voicebox transcreve), `idioma` (`pt`), `modelo_padrao` (`omnivoice` = salva no desenhista, sotaque brasileiro, amostra de 3 a 15 s; acima de 15 s o motor corta nos primeiros 15 s, refaz a transcrição e grava aviso no voz.json; os outros criam perfil no Voicebox), `descricao`, `adicionar` (acrescenta a amostra a um perfil existente). Só omnivoice: `versao_de` (nova versão de uma voz do mesmo dono), `ativar` (padrão `true`), `nota`, `velocidade` | `voz.json` (com `versao`) |
| `listar-vozes` | leve, sem GPU | nenhuma | `cliente` | `vozes.json` (OmniVoice com `origem`, `ativa` e `versoes`) |
| `pronuncia` | leve, sem GPU | nenhuma | `acao` (`listar`, `adicionar`, `remover`, `proibir`, `testar`), `cliente`, `termo`, `falar_como`, `texto` (ver [Pronúncia pt-BR](#pronúncia-pt-br-o-texto-como-se-fala-não-como-se-escreve)) | `pronuncia.json` |
| `desenhar-voz` | pesada, GPU (serviço `desenhista`, OmniVoice BR-PT 0.6B), `vram_mb` 4000 | nenhuma | `descricao` (obrigatório: atributos separados por vírgula, ex. `feminina, jovem, agudo`), `nome` (sem ele: só prévias; com ele: salva a voz OmniVoice), `semente` (0), `variacoes` (1–4, só sem nome), `texto_referencia`, `idioma` (`pt`), `formato` (`mp3`), `versao_de` (em vez de `nome`: salva como nova versão dessa voz), `ativar` (padrão `true`), `nota`, `velocidade` (padrão da voz salva) | `previa-s<semente>.mp3`, `desenho.json` |
| `gerenciar-voz` | leve, sem GPU (roda com o Voicebox fora do ar) | nenhuma | `acao` (`listar_versoes`, `ativar`, `renomear`, `apagar_versao`), `voz` (obrigatório), `versao`, `novo_nome`, `cliente` (ver [Versões das vozes OmniVoice](#versões-das-vozes-omnivoice)) | `gerenciar.json` |

Para pt-BR, os dois candidatos são `modelo: "qwen"` (Qwen3-TTS) e `modelo: "chatterbox"` (Chatterbox Multilingual).
O usuário escolhe de ouvido: gere a mesma frase com os dois (ou fixe `modelo_padrao` no perfil e omita `modelo`).
O Voicebox só tem o código `pt` (não distingue pt-BR de pt-PT); o sotaque vem da amostra clonada.

### Erros

| Código | Quando |
|---|---|
| `ENTRADA_INVALIDA` | parâmetro faltando/errado, sem consentimento, amostra fora de 2–30 s ou recusada pelo Voicebox (HTTP 400/413/422) |
| `VOZ_NAO_ENCONTRADA` | `voz` não existe (veja `listar-vozes`) |
| `VOZ_JA_EXISTE` | `clonar-voz` com nome já usado e sem `adicionar: true`; `desenhar-voz` ou `gerenciar-voz` (`renomear`) com nome já usado |
| `VERSAO_NAO_ENCONTRADA` | `falar` ou `gerenciar-voz` com `versao` que a voz não tem |
| `VOICEBOX_INDISPONIVEL` | o serviço `voicebox` não responde |
| `FALHA_FERRAMENTA` | o Voicebox falhou (HTTP 5xx, geração `failed`, ex.: CUDA sem memória), o ffmpeg falhou ou passou de 300 s (MP3, amostra, velocidade), ou o dicionário de pronúncia do cliente está ilegível |
| `NAO_ENCONTRADO` | o Voicebox ou o desenhista respondeu 404 a outra coisa (ex.: áudio da geração sumiu, voz apagada entre a lista e o pedido) |
| `TEMPO_ESGOTADO` | geração passou de `VOICEBOX_TIMEOUT_S` (a geração é cancelada no Voicebox) |

### Carregar e descarregar

O adaptador não carrega modelo. `carregar()` só confere `GET /health` do Voicebox. `descarregar()` (depois de
`MOTOR_OCIOSO_S` sem job) consulta `GET /models/status` e chama `POST /models/{nome}/unload` para cada modelo
carregado, devolvendo a VRAM à produção.

O Voicebox **não descarrega sozinho** quando ocioso. Para cobrir o uso direto pela UI, o adaptador roda também um
**vigia** (`VOZ_DESCARREGAR_APOS_S`, padrão 600 s; 0 desliga; `VOICEBOX_OCIOSO_S` é o nome antigo): a cada 60 s
olha `GET /tasks/active` e `GET /models/status`; se há modelo carregado e nenhuma geração/download por esse tempo,
descarrega tudo.

### VRAM residente (`/health`)

O `/health` do adaptador traz `vram_servicos_mb` (`{"voicebox": MB, "desenhista": MB}`: `vram_used_mb` do
`/health` do Voicebox e `vram_mb` do `/health` do desenhista; serviço sem resposta conta 0) e `vram_residente_mb`
(`{capacidade: MB}`, a soma dos dois para cada capacidade de GPU). A central desconta esse valor do `vram_mb` da
capacidade: sem isso, um modelo parado na GPU fazia a fila esperar por ele mesmo. A soma vale porque, antes de cada
job, o motor libera o que o job não vai usar: fala OmniVoice e desenhar-voz descarregam o Voicebox; fala no
Voicebox descarrega o desenhista e o Whisper; transcrição descarrega o desenhista e os modelos de fala. A sonda usa
0,7 s por serviço e fica 15 s em cache. Limite: dentro do Voicebox, dois modelos de fala diferentes (ex.: Qwen e
Chatterbox) não são trocados um pelo outro; a margem de VRAM da central cobre a diferença.

### desenhar-voz (voz por descrição)

O serviço `desenhista` roda o **OmniVoice BR-PT** (`edwixx/omnivoice-brpt-v15`, fine-tune brasileiro do
`k2-fsa/OmniVoice`). Trocou o Qwen3-TTS VoiceDesign em 04/12/2026: o Qwen soou estrangeiro com qualquer descrição
(ele cai no sotaque inglês sem um áudio nativo de referência); o OmniVoice soou nativo no teste de ouvido.
**Pesos CC-BY-NC: uso interno do time, nada comercial.**

- A `descricao` é uma lista fechada de atributos (um por grupo): gênero (`masculino`/`feminina`), idade
  (`criança`, `adolescente`, `jovem`, `adulto`, `idoso`), tom (`muito grave`, `grave`, `médio`, `agudo`,
  `muito agudo`), `sussurro` e `sotaque brasileiro`; também aceita os nomes em inglês do OmniVoice. Texto livre
  é recusado (422) com a lista.
- Com `nome`, a prévia (descrição + semente) vira a **referência** de uma voz salva em
  `/data/david/cubo-studio/vozes-omni/<cliente>/<nome>/` (`referencia.wav` + `voz.json` com o texto exato). O
  `falar` com essa voz clona a referência, então o timbre é o mesmo em qualquer texto.
- **Vozes por cliente:** cada voz OmniVoice tem um dono: o grupo `compartilhadas` (de todos) ou um cliente
  (id da pasta do cliente, ex.: `ornamentare`, `cubo`). O nome é único entre todos os clientes. As do Voicebox
  contam como compartilhadas.
  - Voz compartilhada: qualquer um usa, com ou sem `cliente`.
  - Voz com dono: só quem manda `cliente` igual ao dono. Sem `cliente` (ou com outro), `falar` responde como
    se ela não existisse (`VOZ_NAO_ENCONTRADA`, a mesma mensagem) e `listar-vozes` não a mostra.
  - `desenhar-voz` com nome: `cliente` diz o dono; sem ele, vai para `compartilhadas`.
  - `clonar-voz` com `modelo_padrao: "omnivoice"` salva uma voz real (com consentimento) e **exige** `cliente`,
    que não pode ser `compartilhadas`: voz de pessoa real nunca fica disponível para todos. Nos motores do
    Voicebox, que não guardam dono, `cliente` é recusado (use o OmniVoice).
  - O desenhista aplica a mesma regra: o motor manda no `POST /falar` o `voz_id` (`grupo/slug`) e o `cliente`,
    e o desenhista só resolve vozes do cliente e as compartilhadas. Chamada antiga só com o nome procura só
    nesses grupos. Pastas antigas `vozes-omni/<voz>/` (sem grupo) contam como compartilhadas.
  - `velocidade` no `voz.json` (0.5 a 2.0) é o ritmo padrão da voz quando o pedido não traz um; valor inválido
    é ignorado (fica no log).
- O modelo carrega no primeiro pedido (~2,7 GB de VRAM, ~2,1 GB de RAM) e descarrega sozinho depois de
  `VOZ_DESCARREGAR_APOS_S` (600 s; `DESENHISTA_OCIOSO_S` é o nome antigo) ou quando o motor fica ocioso. Fala de ~10 s em ~3,5 s; texto longo é gerado em
  pedaços pelo próprio OmniVoice.
- Imagem própria (`python:3.12-slim` + torch 2.8 cu128): o transformers 5.x do OmniVoice não convive com o
  `qwen-tts` do Voicebox. `USE_HUB_KERNELS=0` e sem o pacote `kernels`: os kernels do Hub compilam com Triton e
  pedem um compilador C que a imagem não tem.

### Versões das vozes OmniVoice

Desde 10/12/2026 (laboratório de vozes do painel). As vozes do Voicebox não têm versões.

- **Layout:** `vozes-omni/<grupo>/<slug>/versoes/vN/{referencia.wav, voz.json}`, com `ativa: "vN"` e
  `ultima_versao` no `voz.json` da raiz. O nome fica só na raiz; os metadados ficam em cada versão.
- **Voz antiga (sem `versoes/`)** é lida como `v1` direto da raiz, sem mexer em nada. A voz recém-criada também
  nasce assim (layout plano). Na **primeira versão nova**, a raiz é *copiada* para `versoes/v1` e ganha `ativa`; a
  `referencia.wav` e os campos antigos da raiz **nunca saem** (se o código antigo voltar, ele fala a v1).
- **Metadados por versão:** `versao`, `origem` (`desenhada` | `clonada`), `atributos`, `semente`,
  `texto_referencia`, `velocidade`, `idioma`, `criada_em`, `nota`, mais `descricao`, `duracao_referencia_s` e
  `modelo`. Nas vozes antigas, `origem` sai do prefixo `"Voz desenhada ("` da descrição (senão `clonada`), e
  `semente`/`atributos` são lidos dessa descrição. A `descricao` das desenhadas continua com esse prefixo.
- **Nova versão:** `desenhar-voz` ou `clonar-voz` (omnivoice) com `versao_de: "<nome da voz>"`. A versão fica no
  mesmo grupo da voz. Só o dono muda a voz: `cliente` igual ao dono; voz compartilhada só sem `cliente`. Voz de
  outro cliente = `VOZ_NAO_ENCONTRADA`. `ativar: false` guarda a versão sem trocar a ativa. Números de versões
  apagadas não voltam.
- **`gerenciar-voz`** (leve, `gerenciar.json` = `{"acao", "nome", "cliente", "voz_id", "ativa", "versoes": [...]}`,
  cada versão com os metadados e `ativa: true|false`):
  - `listar_versoes`: quem pode usar a voz;
  - `ativar` (`versao`), `renomear` (`novo_nome`, único entre todas as vozes, inclusive as do Voicebox quando ele
    responde; muda a pasta e, portanto, o `voz_id` `<grupo>/<slug>`: quem guardou o `voz_id` antigo precisa do novo,
    que vem no `gerenciar.json`) e `apagar_versao` (`versao`; recusa a ativa e a única; apagar a voz inteira não é por
    aqui): só o dono.
- **`falar`** com `versao` usa essa versão (e a velocidade padrão dela); sem `versao`, a ativa. O `fala.json`
  grava a `versao` usada.
- **Concorrência:** cada voz tem uma trava no desenhista; os JSON são gravados de forma atômica (temporário +
  `os.replace`) e a pasta da versão nasce como temporária e só é renomeada pronta.
- **Endpoints do desenhista:** `POST /vozes` (campos novos `versao_de`, `ativar`, `origem`, `atributos`,
  `semente`, `nota`, `velocidade`), `GET /vozes/{grupo}/{slug}/versoes?cliente=`,
  `POST /vozes/{grupo}/{slug}/ativar` `{"versao","cliente"?}`, `POST /vozes/{grupo}/{slug}/renomear`
  `{"novo_nome","cliente"?}`, `DELETE /vozes/{grupo}/{slug}/versoes/{versao}?cliente=` e `versao` no `POST /falar`.
  O cache de prompt é por pasta da versão (mtime + tamanho da referência).

## Pronúncia pt-BR (o texto como se fala, não como se escreve)

Antes de gerar, o `falar` reescreve o texto do jeito que um locutor brasileiro lê: `R$ 1.500` vira "mil e
quinhentos reais", `SP` vira "São Paulo", `lead` vira "lide", `CNPJ` vira "cê ene pê jota". Vale para **todas as
vozes** (OmniVoice e Voicebox) quando `idioma` é `pt` (o padrão) e `normalizar` não é `false`. Quem chama (Claude
web, Hermes) manda o texto escrito normal, o mesmo da legenda; o motor cuida da fala.

O `fala.json` mostra o que aconteceu:

```json
{
  "normalizado": true,
  "texto": "Gere leads em SP por R$ 1.500.",
  "texto_falado": "Gere lides em São Paulo por mil e quinhentos reais.",
  "substituicoes": [{"termo": "leads", "falado": "lides"}, {"termo": "SP", "falado": "São Paulo"},
                    {"termo": "R$ 1.500", "falado": "mil e quinhentos reais"}],
  "avisos": []
}
```

`avisos` lista o que merece revisão sem derrubar a fala: dicionário do cliente ilegível ou fora do formato (aí vale
só o global, sem as proibidas do cliente, até o arquivo ser corrigido) e sobras que o normalizador tirou do texto
falado em vez de mandar para a voz (hífen solto ou grudado em número por extenso, `+`, caracteres invisíveis).

Princípio das regras: **estragar uma palavra normal é pior que deixar de trocar**; na dúvida, o normalizador não
troca. Por isso UF só vira estado com contexto de lugar ("em SP", "Goiânia, GO", "SC e PR"; sem contexto só SP, RJ,
MG, RS, SC, DF e BA), sigla antes de número fica sigla ("AP 32", "SP-330"), "x" só é "versus" entre dois nomes com
maiúscula ("Brasil x Argentina", não "raio X"), "°" é ordinal antes de substantivo ("5° andar") e grau no resto, e
em texto todo em maiúsculas "IA", "IR", "TI"... só viram sigla depois de determinante ("O IR", "A IA"). Data com
mês de 1 algarismo ("5/3") só vira data com contexto forte ("dia 5/3", "até 10/5", "5/3 às 19h", "de 1/4 a 30/4");
sem ele é fração ("1/4 da pizza"). "+500" colado é "mais de"; "+ 2" com espaço é soma. Hífen com espaço antes de
número separa ("Al. Santos, 1000 - 3º andar"); "menos" só com o hífen colado ("-5°C"). Romano depois de nome
desconhecido ("Rocky II") fica como está: sem lista de nomes, "Nome II" é ambíguo (nome, sigla, letra) e a regra
erraria mais do que acertaria; para um caso recorrente, ponha o termo no dicionário do cliente. O corpus de
regressão com frases reais fica em `tests/test_falado_corpus.py` (listas "deve virar" e "não pode mudar").

### Camadas (a de cima vence)

1. **Dicionário do cliente**: `<PRONUNCIA_DIR>/<cliente>.json` (no servidor,
   `/data/david/cubo-studio/trabalho/pronuncia/<cliente>.json`, no volume de trabalho que o motor já monta), escolhido
   pelo `pronuncia_cliente` do pedido (a marca do texto) ou, sem ele, pelo `cliente` (dono das vozes). Pasta e
   arquivo nascem sob demanda na capacidade `pronuncia`, que não depende do Voicebox estar no ar. Formato: `{"termos": {"Ornamentare": "ornamentári"}, "proibidas": ["Ornamentari"]}`.
2. **Dicionário global**: `src/motor/dicionario/global.json`, versionado no repo (siglas, anglicismos de
   marketing, abreviações). Mudou? É commit + deploy.
3. **Regras** (`src/motor/falado.py`): números, moeda, datas, horas, porcentagem, ordinais, unidades, intervalos,
   telefone/CEP/CPF/CNPJ, UFs, siglas desconhecidas, @perfil, URLs, e-mails, hashtags, emojis, símbolos e listas.

Casamento dos termos: palavra inteira e sem diferenciar maiúsculas ("Lead", "LEAD", "lead"); a primeira letra
maiúscula do original é mantida. Exceção: sigla toda em maiúsculas **com vogal** (`ROI`, `IA`, `TI`) só casa em
maiúsculas, porque em minúsculas é palavra do português ("roi", "ia", "ti"); sigla sem vogal (`CNPJ`) casa também
em minúsculas; abreviação minúscula sem vogal (`tb`, `vc`) não casa toda em maiúsculas (`TB` é terabyte). Alguns
termos só valem com contexto: unidade logo depois de número fica para as regras de número ("5 TB"), `case` só com
determinante antes ("nosso case", não "case com ela") e `ex.` só como "por ex.", "ex.:" ou "(ex.". Termo de uma
palavra ganha o plural sozinho (`lead` -> `lide` também faz `leads` -> `lides`). Termo
do cliente tira do caminho o global igual e os globais que o contêm (se o cliente define `Ads`, o global `Meta Ads`
não se aplica).

**Proibidas**: palavras que nunca podem sair faladas para aquele cliente (ex.: a grafia errada da marca). Se o texto
falado contiver uma, o `falar` recusa o job com `ENTRADA_INVALIDA` explicando qual, antes de usar a GPU.

### Como adicionar um termo do cliente

Capacidade `pronuncia` (leve, sem GPU, não gera áudio):

| `acao` | Parâmetros | Devolve (`pronuncia.json`) |
|---|---|---|
| `listar` | `cliente` (opcional) | `global` (todos os termos do global) e `dicionario` do cliente |
| `adicionar` | `cliente`, `termo` (até 60), `falar_como` (até 120) | o `dicionario` do cliente atualizado |
| `remover` | `cliente`, `termo` | `removido` e o `dicionario` (tira de termos e de proibidas) |
| `proibir` | `cliente`, `termo` | o `dicionario` com a proibida |
| `testar` | `texto` (até 5 000), `cliente` (opcional) | `texto_falado`, `substituicoes`, `proibidas_encontradas`, `avisos` |

Até 500 termos e 100 proibidas por cliente; termo de 1 caractere ou palavra comum ("de", "que", "em") é recusado
em `adicionar` e `proibir` (casaria em todo texto), mas `remover` aceita, para limpar termo antigo. A escrita é
atômica (arquivo temporário + rename); a trava é só em memória, o que basta com um processo e `max_simultaneos=1`. O fluxo bom: escreva
`falar_como` como a palavra seria lida em português (acento na sílaba forte), rode `testar` com uma frase real,
gere uma fala curta e ouça. Exemplos:

```json
{"acao": "adicionar", "cliente": "ornamentare", "termo": "Ornamentare", "falar_como": "ornamentári"}
{"acao": "adicionar", "cliente": "cubo", "termo": "Cubo Suite", "falar_como": "cubo suíti"}
{"acao": "proibir", "cliente": "ornamentare", "termo": "Ornamentari"}
{"acao": "testar", "cliente": "cubo", "texto": "A Cubo Suite gera 3x mais leads em SP."}
```

### O que as regras fazem (exemplos)

| Escrito | Falado |
|---|---|
| `R$ 14,5 mi` · `R$ 1.500,50` · `R$ 0,99` | catorze vírgula cinco milhões de reais · mil e quinhentos reais e cinquenta centavos · noventa e nove centavos |
| `2 unidades` · `200 vagas` · `2.000.000 pessoas` | duas unidades · duzentas vagas · dois milhões de pessoas (gênero pela palavra seguinte) |
| `07/12` · `15/12/2026` · `1/10` | sete de dezembro · quinze de dezembro de dois mil e vinte e seis · primeiro de outubro |
| `15h` · `15h30` · `21h` | quinze horas · quinze e trinta · vinte e uma horas |
| `15%` · `1º` · `2ª` · `3x` · `3x4` | quinze por cento · primeiro · segunda · três vezes · três por quatro |
| `5 km` · `500g` · `120 m²` · `10k` · `5M` | cinco quilômetros · quinhentos gramas · cento e vinte metros quadrados · dez mil · cinco milhões |
| `10-20 dias` · `entre 10-20%` · `2020-2025` | de dez a vinte dias · entre dez e vinte por cento · de dois mil e vinte a dois mil e vinte e cinco |
| `(11) 99876-5432` | onze, nove nove oito sete meia, cinco quatro três dois (6 = "meia" em telefone) |
| `ABF` · `FGTS` · `ONU` · `SEBRAE` · `KPIs` | á bê éfe · éfe gê tê ésse · onu · sebrae · cá pê ís |
| `em SP` · `Campinas/SP` · `Aracaju, SE` | em São Paulo · Campinas, São Paulo · Aracaju, Sergipe |
| `@CuboSuite` · `#reels` · `prospecta.digital` | arroba cubo suite · réxitégui rius · prospecta ponto digital |
| `Sr.` · `vc` · `c/` · `etc.` · `nº` | Senhor · você · com · et cétera · número |
| emojis, `**markdown**`, marcadores de lista, `—` | some · some · pausa (ponto no fim da linha) · vírgula |

Sigla desconhecida em maiúsculas: sem vogal, soletra; até 4 letras e impronunciável (`ABF`, `INSS`), soletra; senão
lê como palavra (`ONU`, `PIX`, `SEBRAE`). Texto quase todo em MAIÚSCULAS (grito de anúncio) não soletra palavras
com vogal. UFs que também são palavras (`SE`, `TO`, `PA`, `MA`, `ES`, `AM`, `PI`, `AL`) só viram estado com
contexto de lugar ("Aracaju, SE", "em SE."). `normalizar: false` manda o texto como veio (as proibidas continuam
valendo).

## Voicebox: fatos verificados

Verificados lendo o código da tag `v0.5.0` (commit `2bcb98d1a8b6fe05e15fbc1559e3085669e4035d`) e a documentação
do repositório, em 12/11/2026. Nada disso foi executado (sem Docker/GPU locais).

| Fato | Fonte |
|---|---|
| Repositório oficial `jamiepine/voicebox`, licença MIT, "The open-source AI voice studio". Última release: **v0.5.0** (25/04/2026); `main` seguiu com commits até out/2026 sem nova release. | `gh repo view`, `gh release list` |
| **Roda headless em Docker**, com a UI web servida pelo próprio backend (FastAPI na porta **17493**). Além do app desktop (Tauri) existe modo servidor. | `docs/content/docs/overview/docker.mdx`; `backend/app.py` (`_mount_frontend`) |
| **Não há imagem publicada**: o Dockerfile da raiz (3 estágios: Bun/Vite → pip → `python:3.11-slim`) é construído localmente; `ghcr.io/jamiepine/voicebox` está como "Coming Soon". | `Dockerfile`; seção "Prebuilt Images" do docker.mdx |
| GPU NVIDIA: a doc manda acrescentar `deploy.resources.reservations.devices` (driver nvidia) ao compose. O Dockerfile instala `torch` do PyPI (rodas Linux x86_64 já trazem CUDA). | docker.mdx "GPU Acceleration"; `backend/requirements.txt` |
| **Sem autenticação** na UI/API: "The API has no built-in authentication… put a reverse proxy with auth in front of it." | docker.mdx "Exposing to Your Network" |
| Dados em `/app/data` (diretório `data` relativo ao WORKDIR `/app`): banco SQLite, `profiles/`, `generations/`, `cache/`. Pesos no cache do Hugging Face (`VOICEBOX_MODELS_DIR` → `HF_HUB_CACHE`). | `backend/config.py`; `Dockerfile`; docker.mdx "Volumes" |
| Variáveis: `LOG_LEVEL`, `VOICEBOX_MODELS_DIR`, `VOICEBOX_CORS_ORIGINS`. A UI web usa `window.location.origin` como servidor, então funciona atrás de um domínio. | docker.mdx; `app/src/stores/serverStore.ts` |
| Motores e idiomas: Qwen3-TTS 1.7B/0.6B (10 idiomas, inclui `pt`); **Chatterbox TTS (Multilingual)** `ResembleAI/chatterbox` via `ChatterboxMultilingualTTS` (23 idiomas, inclui `pt`); Chatterbox Turbo (só `en`); LuxTTS (só `en`); TADA 1B (`en`) e 3B-ml (inclui `pt`); Kokoro 82M (vozes prontas, inclui `pt`); Qwen CustomVoice (vozes prontas). Whisper para transcrição. | `backend/backends/__init__.py` (`ModelConfig`), `backend/backends/chatterbox_backend.py` |
| VRAM: Qwen3-TTS ~3,5 GB (1.7B) / ~1,2 GB (0.6B); LuxTTS ~1 GB; Kokoro ~150 MB. Chatterbox Multilingual: **sem número oficial** (download ~3,2 GB; estimado ~4 GB em uso). Troubleshooting pede "6GB+" de VRAM. | `docs/.../preset-voices.mdx`, `introduction.mdx`, `troubleshooting.mdx`, `size_mb` no `ModelConfig` |
| **Não descarrega quando ocioso**: há só descarregamento manual (`POST /models/unload` para o Qwen padrão e `POST /models/{model_name}/unload` para qualquer um). | `backend/routes/models.py`; nenhuma rotina de ociosidade no backend |
| Clonagem: `POST /profiles` (JSON `name`, `language`, `voice_type: "cloned"`, `default_engine`, `description`) e `POST /profiles/{id}/samples` (multipart `file` + `reference_text` obrigatório). Amostra entre **2 e 30 s**, não silenciosa. | `backend/routes/profiles.py`, `backend/utils/audio.py` (`validate_and_load_reference_audio`) |
| Geração assíncrona: `POST /generate` (`profile_id`, `text` até 50 000, `language`, `engine`, `model_size`, `seed`, `instruct`) responde já com `status: "generating"`; estado em `GET /history/{id}` (`loading_model` → `generating` → `completed`/`failed`) ou SSE `GET /generate/{id}/status`; cancelar em `POST /generate/{id}/cancel`. Se o modelo não está baixado, a própria geração baixa. | `backend/routes/generations.py`, `history.py`, `services/generation.py` |
| Saída: **WAV** (`generations/<id>.wav`, ou `<id>_processed.wav` com efeitos), servido em `GET /audio/{id}`. MP3 não existe: o adaptador converte com ffmpeg. | `backend/services/generation.py`, `backend/routes/audio.py` |
| Outros endpoints usados: `GET /profiles`, `POST /transcribe` (responde **202** enquanto o Whisper baixa), `GET /tasks/active`, `GET /models/status`, `GET /health`. | `backend/routes/*.py` |
| `engine` omitido em `/generate` vira `"qwen"`; `engine: null` faz o Voicebox usar o `default_engine` do perfil. | `GenerationRequest` e `_resolve_generation_engine` |

### Riscos e o que só dá para confirmar rodando

- **Build não reprodutível:** o Dockerfile do Voicebox usa `torch>=2.2.0` e instala o Qwen3-TTS de
  `git+https://github.com/QwenLM/Qwen3-TTS.git` (HEAD). Um build futuro pode puxar um `torch` com CUDA mais nova do
  que o driver do servidor aceita. Confira em `GET /health` do Voicebox: `gpu_type` deve ser `CUDA (NVIDIA GeForce RTX 3060)`.
- VRAM real do Chatterbox Multilingual e do Qwen3-TTS em pt na RTX 3060 (o `vram_mb` do manifest é estimativa).
- Rodar com `user: "1001:1001"` (a imagem cria o usuário `voicebox`): o compose aponta `HOME` para dentro de
  `/app/data`; confirmar que nenhuma biblioteca tenta gravar em `/home/voicebox`.
- Se o Coolify aceita `build.context` com URL git (o Docker Compose aceita). Plano B: no servidor,
  `docker build -t voicebox:0.5.0 https://github.com/jamiepine/voicebox.git#v0.5.0` e trocar `build:` por
  `image: voicebox:0.5.0` no serviço `voicebox`.
- Qualidade do pt-BR de cada modelo (decisão de ouvido).

## Implantação (Coolify)

Um único app **Docker Compose** com dois serviços (`voicebox` + `motor`), em `docker-compose.yml` na raiz.
Por que junto: o adaptador não serve para nada sem o Voicebox, os dois sobem e descem juntos, e o adaptador acha o
Voicebox pelo nome do serviço (`http://voicebox:17493`) sem depender do UUID de outro app.

1. No servidor, crie as pastas com dono `david` (UID 1001):
   `/data/david/cubo-studio/voicebox` e `/data/david/cubo-studio/modelos` (esta já existe se o motor-transcricao subiu).
   Os dicionários de pronúncia não precisam de pasta nova: usam `trabalho/pronuncia` no volume de trabalho já
   montado (a subpasta nasce no primeiro `adicionar`).
2. Novo recurso → repositório `cubo-studio-motor-voz` (deploy key) → build pack **Docker Compose**.
3. Ligue **Connect to Predefined Network** e **Consistent Container Names**. A central fala com o adaptador em
   `motor-<uuid do app>:8000`.
4. Domínio: só no serviço **voicebox**: `https://voz.cubosuite.com.br:17493` (o `:17493` diz ao Coolify a porta do
   container). O serviço `motor` fica sem domínio.
5. Variáveis do app:
   - `VOICEBOX_BASICAUTH` (obrigatória): saída de `htpasswd -nbB david 'SENHA'`, formato `david:$2y$05$...`.
     O Docker Compose interpola `$` em `.env`; se o login falhar, troque cada `$` do hash por `$$` no valor da
     variável (ou cole o hash direto no label, como manda a doc do Coolify).
   - Opcionais: `VOZ_DESCARREGAR_APOS_S` (600), `VOICEBOX_TIMEOUT_S` (1800), `MOTOR_OCIOSO_S` (120).
6. DNS: `voz.cubosuite.com.br` apontando para o servidor.
7. Depois do deploy: abrir `https://voz.cubosuite.com.br` em janela anônima (deve pedir senha), ver
   `GET /health` do Voicebox com `gpu_available: true`, e cadastrar o motor na central.

Basic auth via labels segue a doc do Coolify (Knowledge Base → Proxy → Traefik → Basic Auth): um label define o
middleware (`traefik.http.middlewares.voz-auth.basicauth.users=...`) e `coolify.traefik.middlewares=voz-auth`
o anexa ao roteador que o Coolify gera (nomes no padrão `http-0-<uuid>…` / `https-0-<uuid>…`). Sem o basic auth o Voicebox fica aberto ao
mundo, inclusive `POST /shutdown` e `POST /models/migrate`.

## Variáveis de ambiente (adaptador)

| Variável | Padrão | Função |
|---|---|---|
| `VOICEBOX_URL` | `http://voicebox:17493` | onde está a API do Voicebox |
| `VOICEBOX_TIMEOUT_S` | `1800` | tempo máximo de uma geração (inclui baixar o modelo na 1ª vez) |
| `VOZ_DESCARREGAR_APOS_S` | `600` | vigia: descarrega os modelos do Voicebox (e o desenhista, no serviço dele) parados há este tempo (0 desliga) |
| `STUDIO_ROOT` | `/studio` | raiz compartilhada com a central |
| `MOTOR_OCIOSO_S` | `120` | segundos sem job até o executor chamar `descarregar()` |
| `MOTOR_MAX_SIMULTANEOS` | `1` | jobs simultâneos |
| `PRONUNCIA_DIR` | `$STUDIO_ROOT/trabalho/pronuncia` | dicionários de pronúncia por cliente (`<cliente>.json`) |
| `ELEVENLABS_API_KEY` | vazio | chave da ElevenLabs para a narração dos comerciais. **Só neste serviço.** Vazia: rotas respondem `NARRACAO_DESLIGADA` (503) |
| `NARRACAO_CHAVE` | vazio | chave (32+ caracteres) que a central manda em `x-narracao-chave`. Vazia: as rotas `/narracao/*` nem existem. Curta demais: desliga só a narração |
| `NARRACAO_OMNI_LIMITE_S` | `600` | limite (s) de uma fala OmniVoice da narração; estourado, a cena volta `OMNIVOICE_INDISPONIVEL` e a narração não fica presa. Valor inválido: vale o padrão, com aviso no log |

As duas chaves saem do ambiente na subida (nenhum subprocesso do motor as herda). Isso não as esconde de quem lê `/proc/1/environ` ou faz `docker inspect` no contêiner do motor. `NARRACAO_CHAVE` curta demais (menos de 32) desliga só a narração, com erro no log. No Coolify, as variáveis do app chegam a todos os serviços: por isso `voicebox` e `desenhista` trazem as duas com o valor `fora-deste-servico`, tratado como ausente (um teste exige isso em todo serviço que não seja o `motor`; serviço novo no compose precisa do mesmo bloqueio).

## Narração dos comerciais (ElevenLabs e OmniVoice)

Rotas diretas, fora da fila de jobs e separadas do `falar`; todas pedem o cabeçalho `x-narracao-chave` (401 sem ele).
Qualquer marca (`cliente`, o id da pasta do cliente, `[a-z0-9][a-z0-9_-]{0,49}`; `vozes` é reservado). A estimativa
não gasta; só `gerar` gasta, e só o que foi estimado.

| Rota | Corpo | Resposta |
|---|---|---|
| `GET /narracao/vozes?cliente=` | | `{vozes: [{voz, nome, motor, dono, amostra_url?}], aviso?}` (as da marca e as compartilhadas; sem `cliente`, só as compartilhadas) |
| `POST /narracao/vozes` | `{voice_id, nome, dono, modelo?}` | a voz com `amostra_url` e `creditos_amostra` (repetir não duplica nem paga de novo) |
| `POST /narracao/{cliente}/{projeto}/estimar` | `{cenas: [{id, texto, voz?}], voz?, refazer?, inteira?}` | orçamento, teto de créditos, saldo; cada cena com `voz`, `motor`, `creditos_max`, `duracao_estimada_s` |
| `POST /narracao/{cliente}/{projeto}/gerar` | `{orcamento, espera_s?}` (0 a 45) | `pronto`, ou `gerando` (repetir até pronto) |
| `GET /narracao/{cliente}/{projeto}/pacote/{orcamento}` | | `{cenas: [...]}` com `mp3` em base64; cena OmniVoice com `palavras: null` |
| `GET /narracao/{cliente}/{projeto}` | | gasto do projeto da marca e saldo |
| `/narracao/{projeto}/...` (as de antes) | | as mesmas quatro, como `cubo`, só ElevenLabs e só os códigos antigos (abaixo) |

**Rotas antigas.** Ficam para a central de produção até ela migrar: valem como `cliente=cubo` (`/narracao/p1` e
`/narracao/cubo/p1` são a mesma conta), só com vozes ElevenLabs (voz `omnivoice:` no estimar, ou orçamento com cena
OmniVoice no gerar e no pacote, é `ENTRADA_INVALIDA` 400) e só com os códigos que essa central conhece:
`VOZ_INVALIDA` e `VOZ_JA_EXISTE` viram `ENTRADA_INVALIDA` 400 (a lista de vozes fica só na mensagem),
`OMNIVOICE_INDISPONIVEL` vira `NARRACAO_DESLIGADA` 503, e qualquer outro código novo vira `NARRACAO_FALHOU` 500.

**Vozes.** `voz` é o slug do cadastro (ElevenLabs, ex. `elvis`) ou `omnivoice:<grupo>/<slug>` (biblioteca do
desenhista, sem cadastro). Sem `voz`: `elvis`. A da cena vence a do roteiro. Cada voz tem dono (`compartilhadas` ou uma
marca); voz de outra marca é `VOZ_INVALIDA` (422) com `vozes` (as válidas). O cadastro das ElevenLabs fica em
`narracao/vozes.json` (nasce com a Elvis; a chave do cache das vozes guardadas não mudou). `POST /narracao/vozes`
confere o voice_id na conta (a chave precisa da permissão de ler vozes) e gera a amostra (a frase padrão da
biblioteca, ~262 créditos) em `narracao/amostras/<slug>.mp3`; o gasto das amostras fica em
`narracao/amostras/gastos.jsonl`, fora da conta dos projetos. `amostra_url` é o caminho a partir da raiz do estúdio
(`narracao/amostras/...` ou `vozes-omni/amostras/...`). **Um cadastro por vez:** com outro em andamento, a resposta é
`VOZ_OCUPADA` (429, cobrado `nao`) na hora; repita depois. O cadastro (conferência e amostra) pode levar ~190 s: quem
chama precisa de timeout de pelo menos 200 s. Ele não ocupa as vagas das esperas de `gerar`. Nome repetido, ou o mesmo
voice_id com outro nome, é `VOZ_JA_EXISTE` (409); se a voz é da mesma marca, a mensagem diz o nome cadastrado, e
repetir o pedido com esse nome completa a amostra que faltar.

**OmniVoice.** Cena OmniVoice não gasta crédito (`creditos_max: 0`): a fala sai pelo mesmo `falar` do motor (pronúncia
da marca, tags), ocupando a vaga de job do motor enquanto fala (até 15 min esperando a vaga; depois `VOZ_OCUPADA`), e
volta sem tempos (`palavras: null`): a central alinha com o motor de transcrição. Uma fala que passa de
`NARRACAO_OMNI_LIMITE_S` (padrão 600 s) vira `OMNIVOICE_INDISPONIVEL` (503, nada gasto; o pedido continua por fazer);
biblioteca fora do ar também. **Licença:** os pesos do OmniVoice são CC-BY-NC, só para uso interno; o estimar traz esse
aviso, e usar a voz em peça publicada é decisão do David. Tomada (um pedido para o roteiro inteiro) só quando todas as
cenas usam a mesma voz ElevenLabs.

**Marca nos dados.** Os do Cubo continuam onde estavam (`gastos/<projeto>.jsonl`, índice `<projeto>/<cena>`); os de
outra marca ficam em `gastos/<marca>/<projeto>.jsonl` e `<marca>/<projeto>/<cena>`. Orçamento sem `cliente` é do Cubo.

Erros: `{codigo, mensagem, cobrado}` (`nao`, `talvez` ou `sim`). HTTP: `NARRACAO_DESLIGADA` 503, `ORCAMENTO_INVALIDO` 404,
`SALDO_INSUFICIENTE` 402, `SALDO_INDISPONIVEL` 502, `CHAVE_RECUSADA` 502, `VOZ_OCUPADA` 429, `VOZ_INCERTA` 502,
`TEMPOS_INESPERADOS` 502, `FFMPEG_FALHOU` 502 (voz guardada, repetir não gasta), `NARRACAO_FALHOU` 500,
`ENTRADA_INVALIDA` 400, `VOZ_INVALIDA` 422 (com `vozes`), `VOZ_JA_EXISTE` 409, `OMNIVOICE_INDISPONIVEL` 503 (os três
últimos só nas rotas por marca). `/health` ganha `narracao: {ligada, gerando}`.

Estado em `/studio/narracao` (volume `/data/david/cubo-studio/narracao`, dono UID 1001, criar antes; não apagar: é o
que evita cobrar a mesma voz duas vezes). **Um processo por pasta:** uma trava de arquivo deixa a narração desligada
(com aviso no log) num segundo processo, e também se a pasta não estiver gravável; o resto do serviço sobe igual.
Mantenha 1 worker e não faça deploy com dois contêineres do motor ao mesmo tempo. Na parada, o serviço chama `Narracao.parar()` (nenhum pedido novo sai), espera até 175 s (contados do sinal de parada) o que está no ar e grava; o resto fica `a_enviar`. O deploy usa o tempo de parada da configuração do app no Coolify (padrão 30 s), não o do compose: configure 190 s no app e confira `narracao.gerando` no `/health` antes de todo deploy. Com o deploy automático ligado, o push já publica: confira `narracao.gerando` ANTES do push. Até 8 esperas de `gerar` ao mesmo tempo; acima disso, `VOZ_OCUPADA` (429, cobrado `nao`).

## Limitações

- O primeiro `falar` com um modelo novo baixa os pesos (GBs) dentro do job; pode levar minutos.
- O `vram_mb` do manifest é estimativa: a VRAM é do processo do Voicebox, não deste motor, e o Voicebox pode
  manter mais de um modelo carregado (ex.: Whisper + Chatterbox) até o vigia ou o executor descarregar.
- Uso pela UI não passa pela central: a central não sabe que a GPU está ocupada nesse momento.
- Um idioma só por geração; o Voicebox divide textos longos em pedaços de 800 caracteres com crossfade.
- Basic auth é uma senha compartilhada, sem contas nem MFA.

## Desenvolvimento

```bash
uv sync
uv run pytest -q
```

Os testes trocam o Voicebox por `tests/falso.py` (`ClienteFalso`) e testam o cliente HTTP real com
`httpx.MockTransport`. A suíte `tests/contrato/` é a do template, sem alterações. As pastas e a regra de dono do desenhista ficam em
`desenhista/vozes.py` (sem torch) e são testadas em `tests/test_servidor_desenhista.py`.

### Usuário do container
O adaptador roda com `APP_UID`/`APP_GID` (build args, padrão 1001 = usuário `david` no cubo-render); o serviço
`voicebox` roda com `user: "1001:1001"` no compose. Assim tudo em `/data/david/cubo-studio` fica com dono `david`.
