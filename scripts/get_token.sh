#!/usr/bin/env bash
set -euo pipefail

TOKEN_URL=${OIDC_TOKEN_URL:-http://localhost:8080/realms/ibagk/protocol/openid-connect/token}
CLIENT_ID=${OIDC_CLIENT_ID:-ibagk-dashboard}

CLIENT_SECRET=${OIDC_CLIENT_SECRET:-}
if [[ -z "$CLIENT_SECRET" ]]; then
  if [[ -n "${OIDC_CLIENT_SECRET_FILE:-}" ]] && [[ -f "$OIDC_CLIENT_SECRET_FILE" ]]; then
    CLIENT_SECRET="$(cat "$OIDC_CLIENT_SECRET_FILE")"
  elif [[ -f "./secrets/oidc_dashboard_client_secret" ]]; then
    CLIENT_SECRET="$(cat ./secrets/oidc_dashboard_client_secret)"
  fi
fi

if [[ -z "$CLIENT_SECRET" ]]; then
  echo "Missing OIDC client secret. Run: bash scripts/bootstrap_secrets_dev.sh" >&2
  exit 2
fi

curl -sS "$TOKEN_URL" \
  -H 'content-type: application/x-www-form-urlencoded' \
  -d "grant_type=client_credentials" \
  -d "client_id=$CLIENT_ID" \
  -d "client_secret=$CLIENT_SECRET" \
  | python -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
