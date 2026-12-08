#!/usr/bin/env bash
# Apply argocd/apps/ersatztv/smart-collections.yaml to ErsatzTV through its API (created/updated by name, never deleted).
# API key from /config/api-secrets.json in the pod (never printed).
#   ./scripts/ersatztv-setup.sh [--dry-run]
set -euo pipefail
export ETV_KEY=$(kubectl -n media exec deploy/ersatztv -c app -- python3 -c \
  "import json;print(json.load(open('/config/api-secrets.json'))['ApiKey'])" 2>/dev/null)
[[ -n "$ETV_KEY" ]] || { echo "no ErsatzTV API key in /config/api-secrets.json" >&2; exit 1; }
export COLLECTIONS="$(cd "$(dirname "$0")/.." && pwd)/argocd/apps/ersatztv/smart-collections.yaml"

kubectl -n media port-forward svc/ersatztv 18409:8409 >/dev/null 2>&1 & pf=$!
trap 'kill $pf 2>/dev/null' EXIT
for _ in $(seq 1 30); do curl -sf -o /dev/null http://127.0.0.1:18409/api/version && break; sleep 0.5; done

# needs PyYAML: the bastion has it; elsewhere fall back to uv
py=(python3)
python3 -c 'import yaml' 2>/dev/null || { command -v uv >/dev/null && py=(uv run -q --with pyyaml python3); }
"${py[@]}" "$(dirname "$0")/ersatztv-setup.py" "$@"
