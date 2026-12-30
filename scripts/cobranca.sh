#!/usr/bin/env bash
# Prepara o sabiá pra cobrar em hidroreais. NÃO muda quem pode publicar: isso é o "mode" de
# app/hidroreais.json (app/README.md, "Quem pode publicar"). Pode rodar de novo à vontade.
#
#   scripts/cobranca.sh --dry-run   mostra os comandos, não muda nada
#   scripts/cobranca.sh preparar    cria o que falta, liga no serviço e confere
#   scripts/cobranca.sh conferir    só confere
#   scripts/cobranca.sh rede ARQUIVO DIMDIM
#                                   os hidroreais mudaram de rede, ou ganharam o contrato que cria
#                                   moedas: copia pra app/hidroreais.json o que está no arquivo da
#                                   rede deles (ARQUIVO) e o endereço do servidor do dimdim (DIMDIM).
#                                   Só escreve no arquivo: publique o sabiá, e só então confira. Ex.:
#     scripts/cobranca.sh rede ../hidroreais/deployments/10200.json https://dimdim-api.pedalhidrografi.co
#
# Precisa desta versão do sabiá já no ar, e do gcloud logado como dono do projeto. Cria:
#   - uma conta de serviço só do sabiá. A de hoje é a padrão do projeto, dividida com outros
#     serviços: todos eles leriam a chave da carteira;
#   - um bucket PRIVADO pros pedidos (o das imagens é público);
#   - a carteira do sabiá e as senhas, de quem cuida e do robô, direto no Secret Manager. Nada
#     disso aparece na tela. Este script nunca troca a carteira: a chave é o dinheiro que está
#     nela. Se a chave vazar, o caminho está em app/README.md, "Se a chave do sabiá vazar".
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-pedal-hidrografico}"
REGION="${REGION:-southamerica-east1}"
SERVICE="${SERVICE:-ph-composer}"
BUCKET="${BUCKET:-${PROJECT}-composer}"
STATE_BUCKET="${STATE_BUCKET:-${BUCKET}-privado}"
SA_NAME="sabia-run"
SA="$SA_NAME@$PROJECT.iam.gserviceaccount.com"
WALLET="sabia-wallet-key"
ADMIN="sabia-admin-password"
BOT="sabia-app-password"              # o robô (pedalbot) já lê este

setting() { python3 -c 'import json, sys; print(json.load(open("app/hidroreais.json"))[sys.argv[1]])' "$1"; }
API="$(setting api)"                  # o servidor do dimdim
# o secret com a senha de administração dele (hidroreais, deploy/cloudrun.sh)
DIMDIM_ADMIN="admin-token"; [ "$(setting chain)" != 100 ] || DIMDIM_ADMIN="gnosis-admin-token"
account="0xENDERECO"                  # a conta do sabiá; quem descobre é o conferir

usage() { sed -n '2,/^set /p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'; exit 2; }
DRY=""
CMD=""
case "${1:-}" in
  --dry-run) DRY=1; CMD="preparar" ;;
  preparar|conferir) CMD="$1" ;;
  rede) [ $# -eq 3 ] || usage; CMD="rede" ;;
  *) usage ;;
esac

g() { gcloud "$@" --project="$PROJECT" --quiet; }
# Em --dry-run só mostra (em stderr: a saída dos comandos é calada).
run() { if [ -n "$DRY" ]; then { printf 'DRY:'; printf ' %q' "$@"; echo; } >&2; else "$@"; fi; }
die() { echo "ERRO: $*" >&2; exit 1; }
json() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }

# Dá à conta do sabiá um papel num recurso. Recém-criada, ela leva uns segundos pra existir em
# todo lugar: insiste.
allow() {
  local n said
  if [ -n "$DRY" ]; then run gcloud "$@" --member="serviceAccount:$SA"; return; fi
  for n in 1 2 3 4 5 6; do
    if said="$(g "$@" --member="serviceAccount:$SA" 2>&1 >/dev/null)"; then return 0; fi
    sleep 5
  done
  die "$said"
}

# Os secrets que o serviço monta hoje, um por linha: VARIÁVEL secret
mounted() {
  g run services describe "$SERVICE" --region="$REGION" --format=json | python3 -c '
import json, sys
for c in json.load(sys.stdin)["spec"]["template"]["spec"]["containers"]:
    for e in c.get("env", []):
        ref = e.get("valueFrom", {}).get("secretKeyRef")
        if ref: print(e["name"], ref["name"])'
}

password() { openssl rand -base64 30 | tr '+/' '-_' | tr -d '\n'; }

# Guarda num secret o que vier pela entrada, se ele ainda não tem valor: nunca troca nada. O "create"
# são duas chamadas; cortado no meio, deixa o secret vazio, e aqui ele é completado.
secret() {
  local has
  if ! g secrets describe "$1" >/dev/null 2>&1; then
    if [ -n "$DRY" ]; then cat >/dev/null; echo "DRY: criar o secret $1" >&2; return; fi
    g secrets create "$1" --replication-policy=automatic --data-file=- >/dev/null; echo "  $1: criado"; return
  fi
  # à parte, pra que não conseguir listar pare tudo, em vez de parecer que está vazio
  has="$(g secrets versions list "$1" --limit=1 --format='value(name)')"
  if [ -n "$has" ]; then echo "  $1: já existe"; cat >/dev/null
  elif [ -n "$DRY" ]; then cat >/dev/null; echo "DRY: completar o secret $1" >&2
  else g secrets versions add "$1" --data-file=- >/dev/null; echo "  $1: completado"; fi
}

preparar() {
  local url now s
  url="$(g run services describe "$SERVICE" --region="$REGION" --format='value(status.url)')"
  curl -fsS "$url/api/config" | json 'd["access"]["mode"]' >/dev/null 2>&1 \
    || die "o sabiá que está no ar ainda não sabe cobrar. Publique esta versão antes (com mode \"livre\", nada muda)."
  now="$(mounted)"

  echo "→ Conta de serviço $SA"
  if ! g iam service-accounts describe "$SA" >/dev/null 2>&1; then
    run gcloud iam service-accounts create "$SA_NAME" --project="$PROJECT" --display-name="sabiá (Cloud Run)"
  fi

  echo "→ Bucket privado gs://$STATE_BUCKET"
  if ! g storage buckets describe "gs://$STATE_BUCKET" >/dev/null 2>&1; then
    run gcloud storage buckets create "gs://$STATE_BUCKET" --project="$PROJECT" --location="$REGION" \
      --uniform-bucket-level-access --public-access-prevention
  fi
  # versões antigas por 90 dias: a rede de segurança de um pedido estragado
  local rule; rule="$(mktemp)"
  echo '{"rule":[{"action":{"type":"Delete"},"condition":{"daysSinceNoncurrentTime":90}}]}' > "$rule"
  run gcloud storage buckets update "gs://$STATE_BUCKET" --project="$PROJECT" --versioning --lifecycle-file="$rule"
  rm -f "$rule"
  allow storage buckets add-iam-policy-binding "gs://$BUCKET" --role=roles/storage.objectUser
  allow storage buckets add-iam-policy-binding "gs://$STATE_BUCKET" --role=roles/storage.objectUser

  echo "→ Carteira e senhas"
  openssl rand -hex 32 | tr -d '\n' | secret "$WALLET"
  password | secret "$ADMIN"
  if grep -q '^BOT_PASSWORD ' <<<"$now"; then echo "  $BOT: já existe"
  elif [ -n "$DRY" ]; then echo "DRY: trocar a senha do robô ($BOT)" >&2
  else
    # a senha antiga era a do site inteiro, e gente a conhece; esta é só do robô. Se a consulta falhar,
    # o "create" recusa o que já existe e para tudo, em vez de a antiga ficar
    g secrets describe "$BOT" >/dev/null 2>&1 || g secrets create "$BOT" --replication-policy=automatic >/dev/null
    password | g secrets versions add "$BOT" --data-file=- >/dev/null; echo "  $BOT: senha nova"
  fi
  for s in $(awk '{print $2}' <<<"$now" | sort -u) "$WALLET" "$ADMIN" "$BOT"; do
    allow secrets add-iam-policy-binding "$s" --role=roles/secretmanager.secretAccessor
  done
  # o sabiá renova o próprio token do Instagram toda semana, e guarda o novo
  allow secrets add-iam-policy-binding ig-access-token --role=roles/secretmanager.secretVersionAdder

  # quem publica o serviço (o deploy automático) precisa poder usar a conta nova
  for s in $(g run revisions list --service="$SERVICE" --region="$REGION" --limit=50 --format=json \
             | json '"\n".join({r["metadata"].get("annotations", {}).get("serving.knative.dev/creator", "") for r in d})' \
             | grep 'gserviceaccount\.com$' || true); do
    run gcloud iam service-accounts add-iam-policy-binding "$SA" --project="$PROJECT" \
      --member="serviceAccount:$s" --role=roles/iam.serviceAccountUser >/dev/null
    echo "  $s pode publicar com ela"
  done

  echo "→ $SERVICE: conta, bucket e secrets novos"
  run gcloud run services update "$SERVICE" --project="$PROJECT" --region="$REGION" --quiet \
    --service-account="$SA" --update-env-vars="STATE_BUCKET=$STATE_BUCKET" \
    --update-secrets="SABIA_WALLET_KEY=$WALLET:latest,ADMIN_PASSWORD=$ADMIN:latest,BOT_PASSWORD=$BOT:latest"
  # uma volta de versão feita no console prende o tráfego nela, e nada novo entra no ar até soltar
  run gcloud run services update-traffic "$SERVICE" --project="$PROJECT" --region="$REGION" --quiet --to-latest
}

conferir() {
  local url auth who said got running
  url="$(g run services describe "$SERVICE" --region="$REGION" --format='value(status.url)')"
  # a senha vai pela entrada do curl, não pela linha de comando (que qualquer processo lê)
  auth="$(printf 'x:%s' "$(g secrets versions access latest --secret="$ADMIN")" | base64 | tr -d '\n')"
  said="$(printf 'header = "Authorization: Basic %s"\n' "$auth" | curl -sS -K - "$url/api/orders")"
  got="$(json 'd.get("account") or ""' <<<"$said")"
  [ -n "$got" ] || { echo "✗ o sabiá não abriu os pagamentos: $(json 'd.get("error")' <<<"$said")"; return 1; }
  account="$got"
  echo "✓ conta do sabiá: $account, com $(json 'd["balance"]' <<<"$said") hidroreais"
  # por que contrato o sabiá NO AR cria moedas ("" = nenhum; "?" = a versão no ar é de antes disso)
  running="$(json 'd.get("minter", "?") or ""' <<<"$said")"

  # a moeda, os recados e o dimdim configurados são mesmo os que estão na rede?
  said="$(json 'd.get("closed", "a versão no ar ainda não confere a moeda: publique esta")' <<<"$said")"
  if [ -z "$said" ]; then echo "✓ a moeda e o dimdim conferem com a rede"; else echo "✗ $said"; fi

  who="$(curl -sS "$API/directory" | json "[m.get('name') or '' for m in d if m['address'].lower() == '$account'.lower()]" || true)"
  case "$who" in
    "[]"|"") echo "✗ ela ainda não está no dimdim ($API): cadastre antes de cobrar" ;;
    "['']") echo "✗ está no dimdim, mas sem nome: quem for pagar vê só o endereço (app/README.md, \"Ligar a cobrança\")" ;;
    *) echo "✓ está no dimdim: $who" ;;
  esac

  # o que o job semanal faz. Falhando por permissão logo depois de "preparar", espere um minuto.
  said="$(curl -sS -X POST "$url/api/token-refresh")"
  case "$(json 'd.get("ok"), d.get("refreshed")' <<<"$said")" in
    "True True") echo "✓ renova e guarda o token do Instagram" ;;
    "True"*) echo "· o token do Instagram foi renovado há pouco; amanhã rode \"$0 conferir\" de novo" ;;
    *) echo "✗ não renovou o token do Instagram: $said" ;;
  esac

  minting "$account" "$running"

  echo "· a Agenda eu não vejo daqui: ela precisa estar compartilhada com $SA"

  said="$(curl -sS "$url/api/config")"
  echo "· modo no ar: $(json 'd["access"]["mode"]' <<<"$said") $(json 'd["access"]["closed"]' <<<"$said")"
}

# O sabiá consegue criar as moedas que faltam pros presentes? Lê o contrato do arquivo ("minter") na
# rede, o que o dimdim diz que usa ("selfMinter") e o que o sabiá NO AR diz que usa: faltando um,
# sendo diferentes, ou com limite 0 no banco, os presentes dependem do saldo da conta. O arquivo
# sozinho não prova nada: depois do "rede", ele só vale quando for publicado.
minting() {
  python3 - "$1" "$API" "$2" <<'PY' || echo "✗ o sabiá não pode criar moedas nesta rede: os presentes dependem do saldo"
import json, sys, urllib.request
conf = json.load(open("app/hidroreais.json"))
account, api, running, minter = sys.argv[1], sys.argv[2], sys.argv[3], conf.get("minter") or ""
NO = "✗ o sabiá não pode criar moedas nesta rede: os presentes dependem do saldo"


def ask(url, body=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "sabia-cobranca/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.load(resp)


def read(selector):   # limitOf(address) e leftToday(address) do contrato
    data = selector + account[2:].lower().rjust(64, "0")
    for node in conf["rpc"]:
        try:
            return int(ask(node, {"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                                  "params": [{"to": minter, "data": data}, "latest"]})["result"], 16)
        except Exception:
            continue
    no("a rede da moeda não respondeu")


def no(why):
    print(NO + "\n  · " + why)
    sys.exit(0)


if not minter:
    no('"minter" está vazio em app/hidroreais.json'
       + (" (o sabiá no ar ainda cria por %s, até esta versão ser publicada)" % running if running.startswith("0x") else ""))
if running.lower() != minter.lower():
    no("o sabiá que está no ar ainda não cria moedas por esse contrato (no ar: %s): publique esta versão e confira de novo"
       % ({"": "nenhum", "?": "uma versão de antes disso"}.get(running, running)))
try:
    theirs = ask(api + "/config").get("selfMinter") or ""
except Exception:
    no("o dimdim não respondeu")
if theirs.lower() != minter.lower():
    no("o dimdim não entrega pedidos de criar moedas por esse contrato (selfMinter: %s)" % (theirs or "nenhum"))
limit, left = read("0x546a2ca4"), read("0xac26de0c")
if not limit:
    no("o banco ainda não deu limite à conta do sabiá (dimdim, #/bank → Ajustes: 400 por dia)")
print("✓ o sabiá pode criar até %s hidroreais hoje" % (left // 10 ** 18))
PY
}

# Troca valor por valor, sem mexer no resto do arquivo.
rede() {
  python3 - "$1" "$2" <<'PY'
import json, re, sys
new, path = json.load(open(sys.argv[1])), "app/hidroreais.json"
nodes = {100: ["https://rpc.gnosischain.com", "https://gnosis-rpc.publicnode.com"],
         10200: ["https://rpc.chiadochain.net", "https://gnosis-chiado-rpc.publicnode.com"]}
if not sys.argv[2].startswith("https://"):
    sys.exit("ERRO: o endereço do dimdim começa com https://")
text = open(path, encoding="utf-8").read()
if "memos" not in new:
    # O arquivo dos hidroreais pode ainda não trazer o contrato de recados. Na mesma rede e com a mesma
    # moeda, o que o sabiá já usa continua valendo; em outra rede, sem ele não dá pra cobrar.
    old = json.loads(text)
    if new["chainId"] != old["chain"] or new["token"]["address"].lower() != old["token"].lower():
        sys.exit("ERRO: essa rede não tem o contrato de recados (memos): sem ele o sabiá não sabe de quem é o pagamento")
    new["memos"] = old["memos"]
    print("· o arquivo não traz o contrato de recados (memos): a rede e a moeda são as mesmas, fica o que já estava")
# "minter" = o contrato que cria moedas nessa rede (selfMinter); sem ele fica "", e os presentes dependem do saldo
for name, value in {"chain": new["chainId"], "token": new["token"]["address"], "memos": new["memos"],
                    "minter": new.get("selfMinter") or "",
                    "start_block": new["startBlock"], "rpc": nodes[new["chainId"]], "api": sys.argv[2].rstrip("/")}.items():
    text, n = re.subn(rf'^(  "{name}": ).*?(,?)$', lambda m: m[1] + json.dumps(value) + m[2], text, flags=re.M)
    assert n == 1, name
json.loads(text)
open(path, "w", encoding="utf-8").write(text)
PY
  git --no-pager diff -- app/hidroreais.json
  echo "· só o arquivo mudou: publique o sabiá, e depois rode \"$0 conferir\""
}

if [ "$CMD" = rede ]; then rede "$2" "$3"; exit; fi
"$CMD"
# a lista do que falta sai mesmo que a conferência não passe: o serviço já está com a conta nova
[ "$CMD" = conferir ] || { echo; [ -n "$DRY" ] || conferir || true; cat <<E

Falta, à mão, nesta ordem:
 1. Agenda: compartilhe com $SA
    (permissão "Fazer alterações nos eventos"), senão o canal Agenda para.
 2. Robô do Telegram: faça ele ler a senha nova (enquanto o modo é "livre", ele funciona com a velha).
      gcloud run services update ph-bot-worker --project=$PROJECT --region=$REGION --update-labels=senha=$(date +%s)
      gcloud run services update ph-bot-webhook --project=$PROJECT --region=$REGION --update-labels=senha=$(date +%s)
 3. dimdim: cadastre a conta do sabiá, se o ✗ acima diz que ela não está lá.
      curl -X POST $API/admin/members -H 'content-type: application/json' -d '{"address":"$account"}' \\
        -H "Authorization: Bearer \$(gcloud secrets versions access latest --secret=$DIMDIM_ADMIN --project=$PROJECT)"
 4. Presentes: cada anúncio dá até 100 hidroreais e paga 20, então o sabiá cria o que falta.
    Se o ✗ acima diz que ele não pode criar moedas, nesta ordem (app/README.md, "Ligar a cobrança"):
    - O contrato que cria moedas publicado na rede e no servidor do dimdim (hidroreais,
      docs/MAINNET.md, 1.7). Só depois disso o dimdim mostra "Emissão própria" em #/bank → Ajustes.
    - Lá, o banco dá à conta $account o limite de 400 por dia.
    - No servidor do dimdim, RELAY_LIMITS={"$account": 100}: os 20 envios por dia de uma conta
      comum são os presentes de só 4 anúncios, e cada criação de moedas também conta como um envio.
    - Aqui: scripts/cobranca.sh rede <o deployments/<rede>.json do hidroreais> $API
      e publique o sabiá: o "conferir" só dá o ✓ quando o que está no ar usa o contrato.
 5. Guarde a senha de quem cuida num gerenciador de senhas:
      gcloud secrets versions access latest --secret=$ADMIN --project=$PROJECT
 6. Confira (scripts/cobranca.sh conferir) e só então troque o "mode" de app/hidroreais.json pra "pago".
E
}
