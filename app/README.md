# Composer multi-canal de anúncios (sabiá)

Front-end + backend pra compor um anúncio e **cross-postar** — uma aba por
canal, cada uma com **preview ao vivo**, limites e validação próprios:

| canal | provedor | texto | mídia |
| --- | --- | --- | --- |
| Instagram | Graph API (fluxo próprio, `instagram.py`) | legenda ≤2150 | 1–10 JPEG, em ordem |
| Reel | Graph API (`media_type=REELS`, mesma conta/token) | legenda ≤2150 (funciona igual à do post) | 1 vídeo MP4/MOV, 9:16, 3 s–15 min, até 31 MB (o Cloud Run recusa envio de mais de 32) |
| WhatsApp | Whapi.Cloud (`channels.py`; ver aviso de ToS em `scripts/post_whatsapp.py`) | ≤2150 | ≤1 |
| Telegram | Bot API oficial | ≤1024 (legenda) | ≤10, em ordem (media group) |
| Mastodon | API da instância | ≤500 | ≤4, em ordem |
| Reddit | API oficial (app "script") | título ≤300 + corpo ≤40000 | viram links no corpo |
| E-mail | SMTP | assunto ≤255 + corpo | anexos |
| Agenda | Google Calendar API v3 (evento na agenda que o [calendario.pedalhidrografi.co](https://calendario.pedalhidrografi.co) exibe) | título ≤255 + descrição ≤2150 + início/fim/local | — |

**Texto alternativo (acessibilidade):** cada imagem tem um campo Alt
(`schema:description` no RDF) — ideal em todo canal (Aviso SHACL) e
**obrigatório no Mastodon** (Violação; regra do ursal.zone — vai no
`description` do upload de mídia). No Reddit o alt entra no texto do link da
foto. Com `ANTHROPIC_API_KEY` configurada, o botão ✨ sugere o alt via Claude
Opus 5 com thinking (~US$0,01/imagem; a sugestão sai com o crédito do modelo
e fica editável — modelo trocável em `alt_ai.MODEL`).

## O post universal (🌐, a primeira aba)

A matriz do cross-posting (`ph:UniversalPost` + `ph:UniversalPostShape`):
escreva **blocos de texto em escada** — cada degrau é a diferença entre os
limites de texto consecutivos dos canais, então a soma dos blocos 1..N é
exatamente o limite do canal do degrau N:

| bloco | orçamento | soma | entra em |
| --- | --- | --- | --- |
| 1 | 500 | 500 | todos (até o Mastodon) |
| 2 | 524 | 1024 | todos menos Mastodon |
| 3 | 1126 | 2150 | WhatsApp, Instagram, Reel, Agenda, Reddit, e-mail |
| 4 | 37850 | 40000 | Reddit e e-mail |
| 5 | 60000 | 100000 | só e-mail |

Os blocos são emendados por **concatenação pura** (sem separador automático) —
pontuação e quebras entram no fim de cada bloco. Junte até 20 imagens e
**derive**: a app grava a matriz no TTL, corta o texto na escada pra cada
canal, **recorta cada imagem na proporção ⭐ do canal** (JPEG 1080px, recorte
central) e preenche todas as abas. Nada é publicado nesse passo — revise e
publique canal a canal; cada anúncio derivado sai com `prov:wasDerivedFrom`
apontando pra matriz. A escada é *derivada* da tabela de canais em
`ttl_store.text_ladder()`, e o `test_channels.py` confere que a shape (SHACL
estático) codifica os mesmos degraus — mudou limite de canal, a shape
acompanha.

## Quem pode publicar

Ler é de todo mundo. Publicar e apagar dependem do `mode` de `app/hidroreais.json`
(`access.py`):

| `mode` | quem publica | quem apaga |
| --- | --- | --- |
| `livre` | qualquer pessoa | qualquer pessoa |
| `senha` | quem cuida do sabiá e o robô do Telegram | quem cuida apaga tudo, a qualquer hora e com quantas curtidas tiver; o robô, só o que ele publicou |
| `pago` | os dois acima, e quem paga em hidroreais | igual, e quem pagou apaga o próprio anúncio até dar os presentes |

Fora quem cuida, só dá pra apagar nas primeiras 24 h (no Instagram, enquanto tiver menos de 5 curtidas,
2 comentários e 300 views; o Reel sai como a foto). Reddit e e-mail não se apagam por aqui, nem por quem
cuida: só na própria rede. Pra devolver o dinheiro de um pedido assim, quem cuida apaga por lá, toca em
**Liberar** nessa rede e depois em **Devolver**.

Quem cuida entra com a senha `ADMIN_PASSWORD`; o robô (`pedalbot`) manda a `BOT_PASSWORD`.
Senha com menos de 16 letras não vale. Um `mode` escrito errado, uma senha ou a carteira
faltando **fecham** a porta, nunca abrem. Trocar o `mode` é um commit: publica sozinho na `main`.

| campo | o que é |
| --- | --- |
| `price` | hidroreais por anúncio |
| `gift_each`, `gift_people` | quanto ganha cada pessoa presenteada, e quantas são |
| `chain`, `token`, `memos`, `rpc` | a rede da moeda, os dois contratos (o da moeda e o das mensagens) e os servidores por onde ler |
| `start_block` | desde que bloco procurar pagamentos: o de quando a conta do sabiá passou a valer nesta rede |
| `app`, `api` | endereços do dimdim |

## Publicar com hidroreais

Um pagamento de `price` pra conta do sabiá vale **um anúncio, uma vez em cada rede**. Com ele no
ar numa rede social, quem pagou escolhe até `gift_people` pessoas do dimdim, menos a si, e cada
uma ganha `gift_each` da conta do sabiá.

- **O pagamento é um pagamento comum do dimdim**, com o código do pedido na mensagem
  (`Anúncio K7F3-9QXM`). O navegador inventa um segredo e o guarda; o código sai dele. Antes de
  o dinheiro chegar, o servidor não guarda nada. Quem perde o segredo (limpou o navegador sem
  guardar o link do pedido) perde o pedido: quem cuida pode devolver o dinheiro.
- **Preço e presente ficam fixados quando a página vê o pagamento pela primeira vez.** Mudar o
  arquivo depois não muda esse pedido; mude quando ninguém estiver no meio de um pagamento.
- **Uma rede recusou?** A vez volta. **Não respondeu?** O sabiá não repete sozinho, porque o
  anúncio pode ter saído: no Instagram ele mesmo confere (e só diz que não saiu depois de 5
  minutos), nas outras pergunta a quem publicou.
- **Devolução:** quem pagou pega o dinheiro de volta enquanto nada saiu, até 5 vezes por dia (os
  envios do dia são de todo mundo); quem cuida, enquanto não houver nada no ar nem presente dado.
  Pagamento errado ou em dobro também volta.
- **Os presentes abrem com o anúncio no ar** (Agenda e e-mail sozinhos não contam). Depois do
  primeiro, só quem cuida apaga o anúncio. O dimdim manda até 20 transferências por dia de cada conta.
- **O que ele não resolve:** alguém pode convidar a si mesmo com um segundo telefone e se
  presentear. São pessoas, não contas: isso se resolve conversando.

Mora em `orders.py` (o pedido), `coin.py` (a moeda e o dimdim) e `state.py` (o bucket privado).
Os pedidos ficam em `orders/<rede>/<pagamento>`, os pagamentos vistos em `payments/<rede>/<conta>`,
quem publicou cada anúncio em `authors/…`.

### Ligar a cobrança

1. Publique esta versão com `mode` `"livre"`: nada muda pra ninguém.
2. `scripts/cobranca.sh --dry-run` mostra o que vai fazer; `scripts/cobranca.sh preparar` faz:
   conta de serviço própria, bucket privado, carteira e senhas no Secret Manager. Siga o que ele
   pedir no fim (Agenda, robô, dimdim, guardar a senha).
3. Se os hidroreais vão mudar de rede, mude **antes** de cobrar: um pedido vale só na rede em que
   foi pago. A conta do sabiá é a que o passo 2 mostrou.
   - No `npm run move:coins` do hidroreais, ela vai junto e ganha nome:
     `ALSO_HOLDERS=0xCONTA RENAME='{"0xCONTA":"sabiá"}'`. Sem nome, quem for pagar vê só o endereço.
   - No `server/.env.gnosis` de lá, `RELAY_LIMITS={"0xCONTA": 100}`: 20 envios por dia, o normal,
     são os presentes de só 4 anúncios.
   - Aqui, `scripts/cobranca.sh rede ../hidroreais/deployments/100.json https://<servidor novo>` troca
     de uma vez tudo que depende da rede. Publique, e cadastre a conta no dimdim novo (o `preparar`
     mostra o comando).
4. `scripts/cobranca.sh conferir` sem nenhum ✗.
5. Troque o `mode` pra `"pago"`.

### Parar, trocar a senha, achar um pagamento

- **Parar às pressas:** `mode` `"senha"`. Para tudo o que é de quem pagou, inclusive presentes, e
  volta de onde estava com `"pago"`. Não volte a versão pelo console do Cloud Run pra isso: a antiga
  pode ser uma em que qualquer pessoa publica.
- **Trocar a senha de quem cuida** (o segundo bloco derruba a antiga; o terceiro mostra a nova, pra
  guardar num gerenciador de senhas):

  ```bash
  openssl rand -base64 30 | tr '+/' '-_' | tr -d '\n' | gcloud secrets versions add sabia-admin-password --data-file=- --project=pedal-hidrografico
  ```

  ```bash
  gcloud run services update ph-composer --project=pedal-hidrografico --region=southamerica-east1 --update-labels=senha=$(date +%s)
  gcloud run services update-traffic ph-composer --project=pedal-hidrografico --region=southamerica-east1 --to-latest
  ```

  ```bash
  gcloud secrets versions access latest --secret=sabia-admin-password --project=pedal-hidrografico
  ```

- **"Paguei e a página não viu":** quem cuida procura pelo nome, pelo endereço ou pela mensagem. Se
  está no dimdim e não na lista, apague `payments/<rede>/<conta>.json` do bucket privado e publique
  de novo: o sabiá relê tudo desde o `start_block`. Os pedidos não se perdem.
- **Nunca apague o secret `sabia-wallet-key`:** é o dinheiro que está na conta.

### Ensaiar sem gastar

```bash
cd app && python fakes.py      # moeda, dimdim e redes de mentira em http://127.0.0.1:8080
```

O começo do `fakes.py` diz como ensaiar cada defeito (rede que recusa ou não responde, dimdim no
limite, moeda fora do ar).

## Vindo do amora (🎨 Arte de anúncio)

O último passo da arte de anúncio do amora salva o passeio no Censo e abre
esta página com o post pronto em `#amora=<base64url(JSON)>`:

```json
{"v": 1, "source": "amora", "title": "…", "text": "legenda",
 "images": [{"url": "https://storage.googleapis.com/phidro-state/tour_assets/…", "alt": "…"}],
 "event": {"title": "…", "start": "AAAA-MM-DDTHH:MM", "place": "ponto de encontro", "text": "…"},
 "link": "https://amora.pedalhidrografi.co/passeio/<slug>"}
```

`importFromAmora` (composer.html) preenche a aba 🌐 — título, a legenda cortada
na escada (`splitLadder`: corta no último parágrafo/linha/fim de frase que cabe
em cada bloco; os blocos emendados devolvem o texto exato), a arte com o alt —
e a aba 📅 Agenda (título, início, local, descrição). Vai pelo **fragmento**,
então nunca chega no servidor nem nos logs; depois de ler, a página tira o
fragmento da URL (recarregar não reimporta). **Nada é publicado**: a pessoa
confere e usa 🌐/📣 como sempre. Imagem só de `storage.googleapis.com/phidro-state/`
(o bucket do amora, CORS aberto) ou `amora.pedalhidrografi.co`. Mudou o formato
→ mude o `openSabia` de `amora/web/lib/poster.js` junto.

## Ferramentas de composição

O botão **📋 copiar** leva texto+imagens de uma aba pras outras (cortando nos
limites de cada canal; vídeo não vira imagem — do Reel só o texto viaja). O
**✂️ ajustar** abre um editor de imagem no navegador que **corta** (arrastável),
**preenche** (fundo borrado) ou **estica** cada imagem pra proporção do canal —
os presets e a proporção ⭐ vêm das shapes, e o resultado sai JPEG 1080px (o
único formato que o Instagram publica). Cada publicação é gravada no dataset
TTL na forma que o shape do canal espera (`definitions/shapes.ttl`) e validada
com SHACL.

As **especificações de mídia** (proporção recomendada, tamanho máximo, formatos
aceitos — incl. vídeo, ainda não enviado pela app) moram como anotações nas
shapes (`ph:recommendedAspectRatio`, `ph:maxImageBytes`,
`ph:acceptedImageFormat`…) — a app as lê de lá (`/api/config` → `media`) pra
montar hints/checagens; não há números duplicados no código.

Roda local (dry-run) e no **Cloud Run + Cloud Storage**.

## Contagem de uso e créditos públicos

`static/atencao.js`, `static/creditos.js` e `static/creditos.css` são **cópias**
de `pedalhidro/atencao/client/`: mude lá e copie pra cá sem editar. Ao copiar,
atualize o `?v=` (8 primeiros dígitos do sha256 do arquivo; o `test_orders.py` confere) no `composer.html`.

- **Contagem de uso** (`atencao.js`): tempo de composição e posts que saíram,
  em totais por dia, sem identificar ninguém.
- **Créditos públicos da Abirutolândia** (`creditos.js` + `creditos.css`): lê o
  saldo da caixa comum que paga a nuvem destes sites (`atencao.pedalhidrografi.co/pool`).
  Mostra o saldo ao lado do título (🪙, que abre a recarga por Pix) e um aviso no
  rodapé quando está acabando. Com os créditos **esgotados**, só a sugestão de
  alt por IA (✨, `/api/alt-suggest`, a única API paga por uso) é desligada, e só
  no navegador (o endpoint segue aberto); no lugar do ✨ entra o motivo, com o
  caminho da recarga, e ele volta sozinho quando alguém recarrega. Publicar e
  todo o resto seguem. Se a caixa não puder ser lida, nada é desligado.

## Rodar local (dry-run, sem postar de verdade)

```bash
cd app
pip install -r requirements.txt
uvicorn main:app --reload --port 8080
# abra http://localhost:8080
```

Sem `GCS_BUCKET`, o app entra em **DRY_RUN**: salva as imagens em `app/uploads/`,
escreve o post em `definitions/data_manual.ttl` (com `ph:isPosted`) e **não**
chama o Instagram (o Instagram exige URLs públicas, que o localhost não tem).
Após salvar, roda SHACL e mostra violações, se houver.

## Variáveis de ambiente

| Var | Local | Cloud Run |
| --- | --- | --- |
| `IG_ACCESS_TOKEN` | (não precisa em dry-run) | token de publicação (`IG…`, graph.instagram.com) |
| `IG_MANAGE_TOKEN` | — | token p/ DELETE com `instagram_manage_contents` (pode ser `EAA…`, graph.facebook.com); usa `IG_ACCESS_TOKEN` se vazio |
| `IG_USER_ID` | `me` | `me` ou id numérico |
| `GCS_BUCKET` | — | bucket público p/ imagens (ativa modo GCS) |
| `DATA_TTL` | `definitions/data_manual.ttl` | `gs://<bucket>/data_manual.ttl` |
| `DRY_RUN` | `true` (default sem bucket) | `false` |
| `PORT` | `8080` | injetado pelo Cloud Run |
| `APP_PASSWORD` | — | tranca o site inteiro, leitura também; vazio = site público |
| `ADMIN_PASSWORD`, `BOT_PASSWORD` | — | senhas de quem cuida e do robô (≥ 16 letras) |
| `SABIA_WALLET_KEY` | — | chave da conta do sabiá no dimdim (64 hex) |
| `STATE_BUCKET` | — | bucket **privado** dos pedidos; nunca o das imagens |
| `STATE_DIR` | pasta, pra testar sem bucket | — |
| `HIDROREAIS_FILE`, `PUBLIC_URL` | só pra testar | — |

(Os valores também podem vir do `.env` na raiz do repo.)

### Canais de cross-posting (todos opcionais)

Canal sem as suas vars aparece como **não configurado** na aba (bolinha cinza):
ainda salva rascunho e roda em dry-run, mas recusa publicar ao vivo (400 com a
lista do que falta).

| Canal | Vars |
| --- | --- |
| WhatsApp | `WHAPI_TOKEN`, `WHAPI_ANNOUNCE_GROUP` (id do grupo de anúncios; descubra com `python scripts/post_whatsapp.py --list-announce`) |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (`@nomedocanal` ou `-100…`; o bot precisa ser admin) |
| Mastodon | `MASTODON_BASE_URL` (ex.: `https://ciclo.social`), `MASTODON_ACCESS_TOKEN` (escopo write) |
| Reddit | `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, `REDDIT_USERNAME`, `REDDIT_PASSWORD`, `REDDIT_SUBREDDIT` (app tipo "script" em reddit.com/prefs/apps) |
| E-mail | `SMTP_HOST`, `SMTP_PORT` (587; 465 = SSL), `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`, `EMAIL_TO` (ponto e vírgula separa) |
| Agenda | `GCAL_CALENDAR_ID` (id `…@group.calendar.google.com` da agenda do grupo), `GCAL_TIMEZONE` (padrão `America/Sao_Paulo`). **Sem token**: a credencial é ADC — na Cloud Run, compartilhe a agenda com a SA de runtime ("Fazer alterações em eventos"); localmente, `gcloud auth application-default login` |
| ✨ Alt por IA | `ANTHROPIC_API_KEY` (console.anthropic.com) — opcional; sem ela o botão some e o resto funciona normal |

## Cloud Run

Use o script da raiz do repo — cria o bucket (imagens + `data_manual.ttl`),
sobe os tokens do `.env` pro Secret Manager, e faz o deploy:

```bash
./deploy.sh
# overrides: REGION=us-central1 BUCKET=meu-bucket IG_USER_ID=<id> SEED_DATA=1 ./deploy.sh
# trocar o token de publicação no ar pelo do .env: RESET_IG_TOKEN=1 ./deploy.sh
```

O que ele faz:

- **Bucket público, sem listagem** (`allUsers:legacyObjectReader`) — o Instagram
  precisa baixar as imagens por URL pública. O `data_manual.ttl` mora no mesmo
  bucket (também fica público; é conteúdo de divulgação, não segredo). Os pedidos
  em hidroreais moram em outro, privado (`scripts/cobranca.sh`).
- **Filesystem efêmero do Cloud Run** → tanto imagens quanto `.ttl` vão pro GCS
  (`GCS_BUCKET` + `DATA_TTL=gs://…`). Shapes/ontologia ficam embutidos na imagem.
- **Site público** (`--allow-unauthenticated`): quem publica é o `mode` que diz
  (acima), não o Cloud Run.
- `SEED_DATA=1` sobe seu `definitions/data_manual.ttl` local pro bucket uma vez.

## Conferir os tokens

```bash
python scripts/check_tokens.py   # só leitura: não posta nem apaga; sai 1 se apagar estiver quebrado
```

### Renovação automática do `IG_ACCESS_TOKEN`

O token de publicação dura 60 dias, mas **renova indefinidamente enquanto
válido** — e a app faz isso sozinha: `POST /api/token-refresh` (app/tokens.py)
chama o `refresh_access_token`, troca o token em memória e grava uma versão
nova no secret `ig-access-token` (local: no `.env`). O `deploy.sh` cria um job
do **Cloud Scheduler** (`ig-token-refresh`, toda segunda 09:00 SP) que chama a
rota, então o token só morre se ficar >60 dias sem renovar (serviço fora do ar)
ou se a conta trocar de senha/revogar o app — aí é refazer o login uma vez, pôr
o token novo no `.env` e rodar `RESET_IG_TOKEN=1 ./deploy.sh`. Sem essa variável
o `deploy.sh` **não mexe** num `ig-access-token` que já está no ar: a cópia do
`.env` não acompanha as renovações e trocaria o token vivo por um velho.
A resposta da rota nunca inclui o token, só metadados; ela também
confere o `IG_MANAGE_TOKEN`: se está vivo e se ainda enxerga o post mais recente.
Esse só renova com login manual (`scripts/refresh_manage_token.py`).

**Publicar e apagar usam tokens e hosts diferentes** — dá pra publicar
perfeitamente e mesmo assim nunca conseguir apagar:

| | publicar | apagar |
| --- | --- | --- |
| token | `IG_ACCESS_TOKEN` (Instagram Login, `IG…`) | `IG_MANAGE_TOKEN` (Facebook Login, `EAA…`) |
| host | `graph.instagram.com` | `graph.facebook.com` |
| permissões | `instagram_business_content_publish` | `instagram_basic` + `instagram_manage_contents` |

`graph.instagram.com` responde `Unsupported delete request`: **não existe**
DELETE lá. Quando o token de apagar morre, a app continua publicando e só o ✕
quebra (422, com o motivo na tela). Rode o `check_tokens.py` nessa hora.

O `IG_MANAGE_TOKEN` é um token de PÁGINA tirado de um token de usuário de longa
duração (`python scripts/refresh_manage_token.py`). Ele tem **dois relógios
independentes**:

- `expires_at = 0` — **não expira**. Só cai se a senha da admin mudar, se as
  permissões forem revogadas ou o app removido.
- `data_access_expires_at` — **90 dias** desde a última autorização da pessoa.
  Pela documentação, depois disso o token continua *válido*, mas as chamadas
  param de devolver dados até reautorizar. Na prática, em dez/2026 ele lia a
  mídia normalmente 70 dias depois da data, e um login novo não a moveu. Por
  isso a UI ignora a data e avisa só quando o token morre ou deixa de enxergar
  o post mais recente.

Um token pego direto no Graph API Explorer é **curto (~1h)** — não use.

## Testar

```bash
cd app && python test_post_delete.py   # Instagram: Graph API falsa; não toca na conta real
cd app && python test_channels.py      # demais canais: APIs falsas (Whapi/Telegram/Mastodon/Reddit/SMTP/Agenda)
cd app && python test_orders.py        # quem pode publicar, pagamentos, presentes e devoluções, com o mundo do fakes.py
```

O `test_channels.py` cobre a forma RDF de cada canal (imagem única no
WhatsApp, lista ordenada no Telegram/Mastodon, conjunto no Reddit/e-mail), os
limites que viram 400 (texto, contagem, formato e tamanho de imagem — lidos
das shapes), a trava de confirmação (409), canal sem config (400) e rascunhos
sem chamada de rede.

Cobre o carrossel, a trava de engajamento e o fato de que os tipos derivados
pelas `sh:rule` (`ph:AppOwnedInstagramPost`, `ph:DeletableInstagramPost`)
**nunca** podem ser gravados no `.ttl`: como as regras só acrescentam tipos, um
`ph:DeletableInstagramPost` persistido faria um post popular seguir removível
pra sempre, furando a trava.

## Limites / pendências

- **Permissão de publicação:** o token precisa de `instagram_business_content_publish`
  (escopo extra; o token de leitura que pega posts não basta).
- **Posicionamento de tags:** a API exige `x,y` por conta marcada; usamos o centro
  (0.5, 0.5) por padrão. Dá pra evoluir pra arrastar a tag na imagem.
- **Colaboradoras:** enviadas como `collaborators` na criação do container; a
  pessoa precisa aceitar o convite no app dela (comportamento do Instagram).
- **Vídeo:** só o Reel envia vídeo (um MP4/MOV; o processamento na API demora —
  a app espera ~3 min). O POST de Instagram segue imagem-só de propósito. Nos
  demais canais as shapes já documentam formatos/tamanhos de vídeo pra um
  suporte futuro (`ph:acceptedVideoFormat`, `ph:maxVideoBytes`).
- **Reddit + imagens:** entram como links no corpo do post (o upload nativo de
  galeria exige lease S3; fora do escopo).
- **`location_id`:** o Instagram aceita o id da página de localização (ex.: `2094742`),
  não um nome livre — busque o id antes.
