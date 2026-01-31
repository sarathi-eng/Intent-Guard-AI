# OPA Policies (Rego)

- Main policy: `ibagk.rego`
- Decision endpoint used by the MCP proxy:

```bash
curl -s http://localhost:8181/v1/data/ibagk/decision \
  -H 'content-type: application/json' \
  -d '{"input":{"context":{"use_case":"hr_recruitment"},"action":{"tool":"candidate_search","args":{"attribute":"political_affiliation"}}}}' | jq
```

Expected: `allow=false` with a human-readable `reason`.

## Policy approvals (manifest)

For hardening, the MCP proxy pins policy changes via [policies/manifest.json](policies/manifest.json).
If the sha256 in the manifest does not match `ibagk.rego`, the proxy will block tool calls.

Update the manifest after any policy change:

```bash
chmod +x scripts/update_policy_manifest.sh
./scripts/update_policy_manifest.sh policies/ibagk.rego policies/manifest.json
```
