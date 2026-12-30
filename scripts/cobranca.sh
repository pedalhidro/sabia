#!/usr/bin/env bash
# Prepara o sabiá pra cobrar em hidroreais. NÃO muda quem pode publicar: isso é o "mode" de
# app/hidroreais.json (app/README.md, "Quem pode publicar"). Pode rodar de novo à vontade.
#
#   scripts/cobranca.sh --dry-run   mostra os comandos, não muda nada
#   scripts/cobranca.sh preparar    cria o que falta, liga no serviço e confere
#   scripts/cobranca.sh conferir    só confere
#   scripts/cobranca.sh rede ARQUIVO DIMDIM
#                                   os hidroreais mudaram de rede: copia pra app/hidroreais.json o
#                                   que está no deployments/100.json deles e o endereço do servidor
#                                   novo do dimdim. Só escreve no arquivo; confira e publique
#
# Precisa desta versão do sabiá já no ar, e do gcloud logado como dono do projeto. Cria:
#   - uma conta de serviço só do sabiá. A de hoje é a padrão do projeto, dividida com outros
#     serviços: todos eles leriam a chave da carteira;
#   - um bucket PRIVADO pros pedidos (o das imagens é público);
#   - a carteira do sabiá e as senhas, de quem cuida e do robô, direto no Secret Manager. Nada
#     disso aparece na tela. A carteira nunca é trocada: a chave é o dinheiro que está nela.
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
  local url auth who said got
  url="$(g run services describe "$SERVICE" --region="$REGION" --format='value(status.url)')"
  # a senha vai pela entrada do curl, não pela linha de comando (que qualquer processo lê)
  auth="$(printf 'x:%s' "$(g secrets versions access latest --secret="$ADMIN")" | base64 | tr -d '\n')"
  said="$(printf 'header = "Authorization: Basic %s"\n' "$auth" | curl -sS -K - "$url/api/orders")"
  got="$(json 'd.get("account") or ""' <<<"$said")"
  [ -n "$got" ] || { echo "✗ o sabiá não abriu os pagamentos: $(json 'd.get("error")' <<<"$said")"; return 1; }
  account="$got"
  echo "✓ conta do sabiá: $account, com $(json 'd["balance"]' <<<"$said") hidroreais"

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

  echo "· a Agenda eu não vejo daqui: ela precisa estar compartilhada com $SA"

  said="$(curl -sS "$url/api/config")"
  echo "· modo no ar: $(json 'd["access"]["mode"]' <<<"$said") $(json 'd["access"]["closed"]' <<<"$said")"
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
if "memos" not in new:
    sys.exit("ERRO: essa rede não tem o contrato de recados (memos): sem ele o sabiá não sabe de quem é o pagamento")
text = open(path, encoding="utf-8").read()
for name, value in {"chain": new["chainId"], "token": new["token"]["address"], "memos": new["memos"],
                    "start_block": new["startBlock"], "rpc": nodes[new["chainId"]], "api": sys.argv[2].rstrip("/")}.items():
    text, n = re.subn(rf'^(  "{name}": ).*?(,?)$', lambda m: m[1] + json.dumps(value) + m[2], text, flags=re.M)
    assert n == 1, name
json.loads(text)
open(path, "w", encoding="utf-8").write(text)
PY
  git --no-pager diff -- app/hidroreais.json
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
 4. Guarde a senha de quem cuida num gerenciador de senhas:
      gcloud secrets versions access latest --secret=$ADMIN --project=$PROJECT
 5. Confira (scripts/cobranca.sh conferir) e só então troque o "mode" de app/hidroreais.json pra "pago".
E
}
