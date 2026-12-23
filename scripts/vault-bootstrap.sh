#!/usr/bin/env bash
# Vault configuration after `vault operator init`. Idempotent; re-run as secrets become available.
#   - kv-v2 at secret/
#   - kubernetes auth + read-only role for external-secrets
#   - userpass auth + an admin user, so the root token can stay in the password manager
#   - seed the secrets platform apps need; each one is optional and only written when provided
#
# Usage: VAULT_TOKEN=<root token> \
#        [VAULT_ADMIN_USER=<name> VAULT_ADMIN_PASSWORD=<pw>] \
#        [CF_API_TOKEN=<token>] \
#        [GRAFANA_ADMIN_PASSWORD=<pw>]   (generated if unset and secret/grafana doesn't exist yet) \
#        (also generates an API key per *arr app at secret/<app> if missing)
#        ./scripts/vault-bootstrap.sh
set -euo pipefail

: "${VAULT_TOKEN:?root token from vault operator init}"

v() { kubectl -n vault exec -i vault-0 -- env VAULT_TOKEN="$VAULT_TOKEN" vault "$@"; }
exists() { v kv metadata get "secret/$1" >/dev/null 2>&1; }

v secrets list -format=json | grep -q '"secret/"' || v secrets enable -path=secret kv-v2
v auth list -format=json | grep -q '"kubernetes/"' || v auth enable kubernetes
v write auth/kubernetes/config kubernetes_host=https://kubernetes.default.svc

v policy write external-secrets - <<'POLICY'
path "secret/data/*"     { capabilities = ["read"] }
path "secret/metadata/*" { capabilities = ["read", "list"] }
POLICY

v write auth/kubernetes/role/external-secrets \
  bound_service_account_names=external-secrets \
  bound_service_account_namespaces=external-secrets \
  policies=external-secrets \
  ttl=1h

v auth list -format=json | grep -q '"userpass/"' || v auth enable userpass

v policy write admin - <<'POLICY'
path "*" { capabilities = ["create", "read", "update", "patch", "delete", "list", "sudo"] }
POLICY

if [[ -n "${VAULT_ADMIN_USER:-}" && -n "${VAULT_ADMIN_PASSWORD:-}" ]]; then
  # Password goes over stdin so it never shows up in a process list.
  printf '%s' "$VAULT_ADMIN_PASSWORD" | v write "auth/userpass/users/$VAULT_ADMIN_USER" password=- token_policies=admin
else
  echo "skip userpass admin: set VAULT_ADMIN_USER and VAULT_ADMIN_PASSWORD" >&2
fi

if [[ -n "${CF_API_TOKEN:-}" ]]; then
  v kv put secret/cloudflare api-token="$CF_API_TOKEN"
else
  echo "skip secret/cloudflare: set CF_API_TOKEN (Zone:DNS:Edit on jimdaga.dev)" >&2
fi

if [[ -n "${GRAFANA_ADMIN_PASSWORD:-}" ]]; then
  v kv put secret/grafana admin-user=admin admin-password="$GRAFANA_ADMIN_PASSWORD"
elif ! exists grafana; then
  v kv put secret/grafana admin-user=admin admin-password="$(openssl rand -base64 24)"
  echo "generated secret/grafana; read it with: vault kv get secret/grafana" >&2
fi

# *arr API keys: generated here so Argo-deployed apps start with a known key (PROWLARR__AUTH__APIKEY etc.)
# and can be wired to each other over their APIs. Never overwritten once present.
for app in prowlarr radarr sonarr bookshelf gluetun; do   # gluetun: API key for its HTTP control server (VPN status)
  if ! exists "$app"; then
    v kv put "secret/$app" api-key="$(openssl rand -hex 16)" >/dev/null
    echo "generated secret/$app api-key" >&2
  fi
done

# Recyclarr 9 server API key (>= 32 chars; the server won't start without one) and the Unpackerr 1.x key Prometheus
# uses to scrape /metrics (60-150 chars). Never overwritten once present.
if ! exists recyclarr; then
  v kv put secret/recyclarr api-key="$(openssl rand -hex 32)" >/dev/null
  echo "generated secret/recyclarr api-key" >&2
fi
if ! exists unpackerr; then
  v kv put secret/unpackerr metrics-api-key="$(openssl rand -hex 40)" >/dev/null
  echo "generated secret/unpackerr metrics-api-key" >&2
fi

# n8n: the credential encryption key must exist before its first start (losing it makes stored credentials unreadable),
# and the Sonarr/Radarr -> n8n webhook password is shared by scripts/arr-wire.py and scripts/n8n-setup.sh.
# Never overwritten once present; n8n-setup.sh adds owner-email/owner-password/api-key to the same secret (kv patch).
if ! exists n8n; then
  v kv put secret/n8n encryption-key="$(openssl rand -hex 32)" webhook-password="$(openssl rand -hex 24)" >/dev/null
  echo "generated secret/n8n encryption-key + webhook-password" >&2
fi

# Family podcast: accounts of the upload inbox (argocd/apps/recordings). phone-password goes into the iPhone Shortcut.
# Hex only: the passwords are embedded in dufs' account rules. Never overwritten once present.
if ! exists podcast; then
  v kv put secret/podcast phone-password="$(openssl rand -hex 24)" n8n-password="$(openssl rand -hex 24)" >/dev/null
  echo "generated secret/podcast phone-password + n8n-password" >&2
fi

# Family podcast website (argocd/apps/castopod). Hex only (they end up in Castopod's quoted .env). Never overwritten.
if ! exists castopod; then
  v kv put secret/castopod db-password="$(openssl rand -hex 24)" db-root-password="$(openssl rand -hex 24)" \
    analytics-salt="$(openssl rand -hex 32)" api-password="$(openssl rand -hex 24)" >/dev/null
  echo "generated secret/castopod db-password + db-root-password + analytics-salt + api-password" >&2
fi
