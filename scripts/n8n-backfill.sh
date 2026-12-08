#!/usr/bin/env bash
# One-off (re-runnable) ErsatzTV curator backfill: every movie/show in Jellyfin's Movies + Shows libraries without the
# ai-reviewed tag goes through the n8n workflow, one every --interval seconds, without Discord posts; prints a summary.
# Keys come from the cluster secrets (never printed). No Vault token needed.
#   scripts/n8n-backfill.sh [--dry-run] [--limit N] [--interval SECONDS]
set -euo pipefail
key() { kubectl -n media get secret "$1" -o jsonpath="{.data.$2}" | base64 -d; }
export JELLYFIN_KEY=$(key jellyfin-arr JELLYFIN_KEY) N8N_WEBHOOK_PASSWORD=$(key n8n-webhook N8N_WEBHOOK_PASSWORD)
kubectl -n media port-forward svc/jellyfin 18096:8096 >/dev/null 2>&1 & p1=$!
kubectl -n n8n port-forward svc/n8n 15678:5678 >/dev/null 2>&1 & p2=$!
trap 'kill $p1 $p2 2>/dev/null' EXIT
for _ in $(seq 1 30); do curl -sf -o /dev/null http://127.0.0.1:18096/health && break; sleep 0.5; done
for _ in $(seq 1 30); do curl -sf -o /dev/null http://127.0.0.1:15678/healthz && break; sleep 0.5; done
python3 "$(dirname "$0")/n8n-backfill.py" "$@"
