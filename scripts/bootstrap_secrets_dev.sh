#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

mkdir -p secrets auth/keycloak

_gen_hex() {
  # 32 hex chars (~128-bit)
  openssl rand -hex 16
}

_write_if_missing() {
  local path="$1"
  local value="$2"
  if [[ -f "$path" ]] && [[ -s "$path" ]]; then
    return 0
  fi
  umask 077
  printf '%s' "$value" >"$path"
}

# Dev secrets (generated once); override by editing these files locally.
# NOTE: We intentionally avoid shipping predictable defaults.
_write_if_missing "secrets/keycloak_admin_password" "$(_gen_hex)"
_write_if_missing "secrets/realm_admin_password" "$(_gen_hex)"
_write_if_missing "secrets/postgres_password" "$(_gen_hex)"

# Kernel DB URL for the Postgres override (written once; re-run after changing postgres_password).
if [[ ! -f "secrets/kernel_database_url" ]] || [[ ! -s "secrets/kernel_database_url" ]]; then
  umask 077
  POSTGRES_PASSWORD="$(cat secrets/postgres_password)"
  printf 'postgresql://postgres:%s@postgres:5432/intentguard' "$POSTGRES_PASSWORD" >"secrets/kernel_database_url"
fi

# Per-environment client secrets should be unique.
_write_if_missing "secrets/oidc_internal_client_secret" "$(_gen_hex)"
_write_if_missing "secrets/oidc_dashboard_client_secret" "$(_gen_hex)"

# Render Keycloak realm import from the tracked template.
TEMPLATE="auth/keycloak/realm-ibagk.json"
OUT="auth/keycloak/realm-ibagk.rendered.json"

INTERNAL_SECRET="$(cat secrets/oidc_internal_client_secret)"
DASHBOARD_SECRET="$(cat secrets/oidc_dashboard_client_secret)"
REALM_ADMIN_PASSWORD="$(cat secrets/realm_admin_password)"

sed \
  -e "s/__IBAGK_INTERNAL_CLIENT_SECRET__/${INTERNAL_SECRET}/g" \
  -e "s/__IBAGK_DASHBOARD_CLIENT_SECRET__/${DASHBOARD_SECRET}/g" \
  -e "s/__REALM_ADMIN_PASSWORD__/${REALM_ADMIN_PASSWORD}/g" \
  "$TEMPLATE" >"$OUT"

echo "Secrets bootstrapped in ./secrets (not committed)."
