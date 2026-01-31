#!/usr/bin/env bash
set -euo pipefail

POLICY_FILE=${1:-policies/ibagk.rego}
MANIFEST_FILE=${2:-policies/manifest.json}
APPROVED_BY=${APPROVED_BY:-${USER:-unknown}}
CHANGE_ID=${CHANGE_ID:-manual}
NOW_UTC=$(date -u +%Y-%m-%dT%H:%M:%SZ)

SHA=$(sha256sum "$POLICY_FILE" | awk '{print $1}')

cat > "$MANIFEST_FILE" <<EOF
{
  "policy_file": "$(basename "$POLICY_FILE")",
  "sha256": "$SHA",
  "approved_by": "$APPROVED_BY",
  "approved_at": "$NOW_UTC",
  "change_id": "$CHANGE_ID"
}
EOF

echo "Wrote $MANIFEST_FILE with sha256=$SHA"
