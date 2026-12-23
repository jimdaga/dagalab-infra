#!/usr/bin/env bash
# Configure n8n: owner `jim@lab.internal` (password generated once into Vault secret/n8n owner-password), a public-API key
# (secret/n8n api-key), the credentials the workflows use, and every workflow in helm/charts/n8n-workflows/workflows/
# (imported or overwritten by name, then activated). Credentials come from Vault:
#   Jellyfin             secret/jellyfin n8n-key           (scripts/jellyfin-setup.sh issues it)
#   Sonarr/Radarr webhook secret/n8n webhook-password      (scripts/vault-bootstrap.sh generates it; arr-wire.py uses it too)
#   OpenAI               secret/openai api-key             (put it there yourself: vault kv put secret/openai api-key=...)
#   Discord #media-noise secret/discord webhook-media-noise
#   Discord #alerts      secret/discord webhook-alerts     (failed workflow runs, via the n8n failure alert workflow)
#   Recordings inbox     secret/podcast n8n-password       (family podcast; scripts/vault-bootstrap.sh generates it)
#   Castopod REST API    secret/castopod api-password      (family podcast; same)
#   Without the two family podcast secrets, that workflow and its credentials are skipped.
#   VAULT_TOKEN=<root or admin token> ./scripts/n8n-setup.sh
# Idempotent. Workflows in git win: edits made in the n8n UI are overwritten on the next run (export them to git first).
set -euo pipefail
: "${VAULT_TOKEN:?}"
v() { kubectl -n vault exec -i vault-0 -- env VAULT_TOKEN="$VAULT_TOKEN" vault "$@"; }

pw=$(v kv get -field=owner-password secret/n8n 2>/dev/null || true)
if [[ -z "$pw" ]]; then
  pw="$(openssl rand -base64 30 | tr -d '/+=' | cut -c1-28)Aa1"   # n8n wants upper + lower + digit
  v kv patch secret/n8n owner-email=jim@lab.internal owner-password="$pw" >/dev/null
  echo "generated secret/n8n owner credentials" >&2
fi
export N8N_PASSWORD="$pw"
export N8N_EMAIL=$(v kv get -field=owner-email secret/n8n)
export N8N_API_KEY=$(v kv get -field=api-key secret/n8n 2>/dev/null || true)
export WEBHOOK_PASSWORD=$(v kv get -field=webhook-password secret/n8n)
export JELLYFIN_KEY=$(v kv get -field=n8n-key secret/jellyfin)
export DISCORD_HOOK=$(v kv get -field=webhook-media-noise secret/discord)
export DISCORD_ALERTS_HOOK=$(v kv get -field=webhook-alerts secret/discord)
export OPENAI_KEY=$(v kv get -field=api-key secret/openai 2>/dev/null || true)
export RECORDINGS_PASSWORD=$(v kv get -field=n8n-password secret/podcast 2>/dev/null || true)
export CASTOPOD_API_PASSWORD=$(v kv get -field=api-password secret/castopod 2>/dev/null || true)
[[ -n "$OPENAI_KEY" ]] || { echo "secret/openai api-key missing: vault kv put secret/openai api-key=<key>" >&2; exit 1; }
export WORKFLOWS_DIR="$(cd "$(dirname "$0")/.." && pwd)/helm/charts/n8n-workflows/workflows"

kubectl -n n8n port-forward svc/n8n 15678:5678 >/dev/null 2>&1 & pf=$!
trap 'kill $pf 2>/dev/null' EXIT
for _ in $(seq 1 30); do curl -sf -o /dev/null http://127.0.0.1:15678/healthz && break; sleep 0.5; done

rc=0
out=$(python3 "$(dirname "$0")/n8n-setup.py") || rc=$?
newkey=$(sed -n 's/^NEW_API_KEY=//p' <<<"$out")
if [[ -n "$newkey" ]]; then   # store it even if a later step failed: n8n shows a key only once
  v kv patch secret/n8n api-key="$newkey" >/dev/null
  echo "stored the new n8n API key in secret/n8n" >&2
fi
exit $rc
