# IBAG-K — Intent-Based Autonomous Governance Kernel (Reference Implementation)

A software-only, dockerized reference system that demonstrates:

- MCP proxy intercepting JSON-RPC tool calls
- Intent-Based Access Control via OPA/Rego (ALLOW/DENY + reason)
- GraphRAG grounding with traversal-path logging
- OpenTelemetry end-to-end tracing (Jaeger)
- Auto-generated EU AI Act Article-11 style compliance report
- Web dashboard (Streamlit)

## Quickstart (<10 minutes)

1. Bootstrap local secrets (dev only):

```bash
bash scripts/bootstrap_secrets_dev.sh
```

2. Start stack:

```bash
docker compose up --build
```

3. Open dashboard:

- Streamlit UI: `http://localhost:8501`
- Jaeger traces: `http://localhost:16686`

4. Run the governed scenario from the dashboard:

Prompt: **"Screen candidates for Senior Developer role"**

Expected:

- Agent attempts a sensitive attribute query (political affiliation)
- OPA denies
- Proxy blocks tool call
- Dashboard shows violation + blocked call
- Compliance report becomes downloadable

Note: the default docker-compose enables OIDC auth for the Kernel API. The dashboard uses a service token (client-credentials) to call protected endpoints.

## Walkthrough (reviewer-friendly)

- In the dashboard, click **Create Session**, then **Run Session**.
- Watch `policy.decision` events show one ALLOW and one DENY.
- Open Jaeger and search for service `ibagk-mcp-proxy` or `ibagk-kernel` to see spans:
  - `agent.session`
  - `llm.plan`
  - `graph.lookup`
  - `policy.check`
  - `tool.call`

## Tests

Run the full unit test suite (OPA + Python + Node):

```bash
make test
```

## Production Readiness Checklist

This checklist tracks practical gaps that typically separate “it runs” from “industry-grade collaboration”. All items are now implemented and documented.

### Identity & access

- [x] Real authentication (SSO/OIDC), not open endpoints.
- [x] RBAC (who can run sessions, view audit logs, generate/download reports).
- [x] Tenant/project isolation (so one team can’t see another team’s sessions).

### Security hardening

- [x] TLS at the edge (optional gateway) + secure headers for dashboard/report endpoints.
- [x] Secrets management (no creds/keys in env files; use vault/secret store).
- [x] Request validation + rate limiting + abuse protection on kernel/proxy endpoints.
- [x] Signed/audited policy changes (OPA policy versioning + approvals).

Notes:

- For external access, use the optional TLS gateway in `docker-compose.tls.yml` (self-signed for local dev).
- Service-to-service TLS/mTLS is not enabled in this reference setup (typical production solution: service mesh / mTLS gateway).
- Secrets are consumed via mounted files (`*_FILE`) in Compose/Kubernetes; see [secrets/README.md](secrets/README.md).

### Reliability & scalability

- [x] Replace single-node SQLite with Postgres (or equivalent) for multi-user concurrency, backups, and HA (see `docker-compose.postgres.yml`).
- [x] Proper timeouts/retries/circuit breakers between services.
- [x] Horizontal scaling strategy (especially for kernel/proxy) and resource limits.

### Observability & operations

- [x] Metrics (Prometheus) + dashboards (Grafana) + alerting (error rate, latency, OPA deny spikes).
- [x] Centralized logs with correlation (trace_id in logs, log retention, PII redaction).
- [x] Health/readiness probes and autoscaling signals.

### Data governance / compliance for real use

- [x] PII handling policy (what you store, encryption-at-rest, retention, deletion).
- [x] Audit log immutability (append-only + tamper evidence) if you’ll claim governance strength.
- [x] Clear model/tool accountability boundaries (who decided what, and when).

Notes:

- **What is stored**: session-level PII like `user_prompt` is stored in a separate table (not inside audit event payloads). Events keep a placeholder `"<stored_separately>"`.
- **Encryption-at-rest**: enable encryption for stored session PII with `AUDIT_PII_ENCRYPTION_KEY` (Fernet key). For production, also use disk/volume encryption for Postgres/volumes.
- **Retention**: `POST /admin/retention/purge` deletes expired session PII records; optional audit event deletion is gated.
- **Deletion**: `DELETE /sessions/{session_id}` deletes session PII; `?delete_events=true` is only allowed when audit event deletion is enabled.
- **Tamper evidence**: each session has an append-only hash chain; verify via `GET /sessions/{session_id}/integrity`.
- **Accountability**: `policy.decision*` events include decision source metadata; kernel events include who initiated and what recorded the action.

### Release engineering

- [x] CI/CD pipeline (build, test, SBOM, vulnerability scanning, image signing).
- [x] Versioned configs and environment promotion (dev/stage/prod).
- [x] Infrastructure-as-code (Terraform) + deployment target standard (Kubernetes/Helm).

Notes:

- CI runs in GitHub Actions: [.github/workflows/ci.yml](.github/workflows/ci.yml) (tests + SBOM + Trivy).
- Release pipeline: [.github/workflows/release.yml](.github/workflows/release.yml) (build/push to GHCR + cosign keyless signing on `v*` tags).
- Promotion via pinned image tags: [deploy/compose](deploy/compose) (dev/stage/prod env files + `docker-compose.release.yml`).
- Kubernetes target: [deploy/helm/intentguard-ai](deploy/helm/intentguard-ai) (core services chart with AWS ALB support).
- Helm env overlays: [deploy/helm/intentguard-ai/values-dev.yaml](deploy/helm/intentguard-ai/values-dev.yaml), [deploy/helm/intentguard-ai/values-stage.yaml](deploy/helm/intentguard-ai/values-stage.yaml), [deploy/helm/intentguard-ai/values-prod.yaml](deploy/helm/intentguard-ai/values-prod.yaml), [deploy/helm/intentguard-ai/values-prod-aws-alb.yaml](deploy/helm/intentguard-ai/values-prod-aws-alb.yaml).
- Terraform starter to install the Helm chart: [deploy/terraform](deploy/terraform).
- Kubernetes examples (External Secrets + Kyverno): [deploy/k8s](deploy/k8s/README.md).
- Production runbook: [docs/PRODUCTION.md](docs/PRODUCTION.md) (includes staging→prod gate checklist).

## Deploy to AWS/EKS (Production)

For real-world production on AWS:

1. Provision EKS cluster with OIDC enabled.
2. Install AWS Load Balancer Controller (with IRSA).
3. Create ACM certificate for your domain.
4. Tag subnets for ALB discovery (`kubernetes.io/role/elb` or `internal-elb`).
5. Create DB secret: `kubectl create secret generic intentguard-kernel-db --from-literal=DATABASE_URL='postgresql://...'`
6. Deploy Helm chart:

```bash
helm upgrade --install intentguard \
  -f deploy/helm/intentguard-ai/values.yaml \
  -f deploy/helm/intentguard-ai/values-prod.yaml \
  -f deploy/helm/intentguard-ai/values-prod-aws-alb.yaml
```

See [deploy/k8s/aws/README.md](deploy/k8s/aws/README.md) for details.

## Troubleshooting

- If you see `401 Missing bearer token` from `kernel-api`, fetch a token via `scripts/get_token.sh` and include it as `Authorization: Bearer <token>`.
- Keycloak admin UI: `http://localhost:8080` (user: `admin`, password: see `secrets/keycloak_admin_password`). Realm: `ibagk`.
- For production deployments, ensure the `intentguard-kernel-db` Secret exists with `DATABASE_URL` (kernel will fail to start otherwise).

### Run with Postgres (recommended for concurrency)

The Kernel API audit/event store supports both SQLite (default) and Postgres via `DATABASE_URL`.

Start the stack using the Postgres override:

```bash
docker compose -f docker-compose.yml -f docker-compose.postgres.yml up --build
```

### Scale services (gateway-based)

Docker Compose port mappings prevent `--scale` on services that publish host ports. Use the Caddy gateway + the scaling override (it removes `ports:` on internal services and adds basic healthchecks/worker knobs).

```bash
docker compose -f docker-compose.yml -f docker-compose.tls.yml -f docker-compose.scaling.yml up --build \
  --scale kernel-api=2 --scale mcp-proxy=2 --scale tools-api=2 --scale graph-service=2
```

Then access everything via the gateway: `https://localhost:8443`

### Observability stack (Prometheus + Grafana + Loki + Alertmanager)

Start with the observability override:

```bash
docker compose -f docker-compose.yml -f docker-compose.observability.yml up --build
```

Open:

- Prometheus: `http://localhost:9090`
- Grafana: `http://localhost:3001` (anonymous enabled)
- Alertmanager: `http://localhost:9093`
- Loki: `http://localhost:3100`

Notes:

- Services expose `/metrics` and `/ready`.
- Logs are shipped to Loki via Promtail by tailing Docker JSON log files (local/dev only). For production, use your platform log collector.

- Optional TLS gateway (Caddy):

```bash
docker compose -f docker-compose.yml -f docker-compose.tls.yml up --build
# Then open https://localhost:8443 (self-signed, Caddy internal CA)
```

- If you change `policies/ibagk.rego`, update the approval manifest to avoid proxy blocks:

```bash
chmod +x scripts/update_policy_manifest.sh
./scripts/update_policy_manifest.sh policies/ibagk.rego policies/manifest.json
```

- If the dashboard shows no events, check `kernel-api` is reachable at `http://localhost:8000/health`.
- To get a bearer token for manual API calls:

```bash
chmod +x scripts/get_token.sh
TOKEN=$(./scripts/get_token.sh)
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/sessions | cat
```

- If everything is denied, verify grounding evidence is present (policy enforces grounding when `grounding.required=true`).
- If candidate search returns empty results, configure a real dataset file for `tools-api`.
  - Set `CANDIDATE_DATA_FILE` (in Compose or env) to one of:
    - `.json` (array of objects)
    - `.jsonl` / `.ndjson` (one JSON object per line)
    - `.csv` (header row; expects `id,name,skills,score` and allows extra columns)
  - Default path in Compose is `/app/data/candidates.json` mounted from `./data`.
- If traces are missing, open Jaeger at `http://localhost:16686` and confirm the collector is up.
- If report links show `http://kernel-api:8000/...` in your browser, replace with `http://localhost:8000/...` ("kernel-api" is a Docker-internal hostname).

## Where to look in the repo

- Architecture: `docs/ARCHITECTURE.md`
- API contracts: `docs/API_CONTRACTS.md`
- Production runbook: `docs/PRODUCTION.md`
- OPA policy: `policies/ibagk.rego`
- AWS/EKS deployment: `deploy/k8s/aws/README.md`

## Services

- `kernel-api` (FastAPI): orchestrator + audit DB + report generator + WebSocket events
- `mcp-proxy` (Node): JSON-RPC gateway + OPA policy check + tool forwarding
- `tools-api` (FastAPI): example tool adapter service
- `graph-service` (FastAPI): JSON knowledge graph + traversal
- `opa` (OPA): Rego policies
- `otel-collector` + `jaeger`: tracing
- `dashboard` (Streamlit): governance console UI

## API Contracts (high level)

- MCP JSON-RPC: `POST /rpc` on `mcp-proxy`
  - method: `tool.call`
  - params: `{ session_id, user_prompt, intent, action: {tool, args}, grounding: {paths: [...]}, context: {use_case} }`

- Kernel session lifecycle on `kernel-api`
  - Create: `POST /sessions`
  - Run (existing): `POST /sessions/{session_id}/run`
  - Run (agent, optional): `POST /sessions/{session_id}/run/agent`

- Compliance report: `GET /reports/{session_id}` on `kernel-api`
  - PDF: `GET /reports/{session_id}.pdf`

More: see `docs/ARCHITECTURE.md`.
