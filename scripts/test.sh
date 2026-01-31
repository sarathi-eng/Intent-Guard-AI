#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# If you have optional override stacks running (e.g. observability), Compose may
# warn about "orphan" containers when invoking a different compose config.
export COMPOSE_IGNORE_ORPHANS=1

if ! command -v docker >/dev/null 2>&1; then
  echo "docker is required" >&2
  exit 127
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "docker compose (v2) is required" >&2
  exit 127
fi

echo "==> Bootstrapping local secrets (dev/test)"
bash scripts/bootstrap_secrets_dev.sh

if [[ "${SKIP_BUILD:-}" != "1" ]]; then
  echo "==> Building images (set SKIP_BUILD=1 to skip)"
  docker compose build opa kernel-api tools-api graph-service mcp-proxy
fi

echo "==> OPA policy tests"
docker compose run --rm opa test /policies -v

echo "==> kernel-api unit tests"
docker compose run --rm kernel-api pytest -q

echo "==> tools-api unit tests"
docker compose run --rm tools-api pytest -q

echo "==> graph-service unit tests"
docker compose run --rm graph-service pytest -q

echo "==> mcp-proxy unit tests"
docker compose run --rm mcp-proxy npm test

echo "All tests passed."