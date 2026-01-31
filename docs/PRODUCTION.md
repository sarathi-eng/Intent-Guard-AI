# Production deployment runbook

This repo supports two production paths:

1) **Kubernetes (recommended)** using the Helm chart in `deploy/helm/intentguard-ai`.
2) **Docker Compose (single-node)** using prebuilt images + a gateway.

The core services are:

- `kernel-api` (FastAPI)
- `mcp-proxy` (Fastify)
- `tools-api` (FastAPI)
- `graph-service` (FastAPI)
- `dashboard` (Streamlit)

## 0) Preconditions (applies to all)

- A real domain name (e.g. `intentguard.example.com`).
- A real TLS termination path (Ingress or the Caddy gateway).
- An OIDC provider (Keycloak in prod mode, or a managed IdP).
- A production database (Postgres) + backups.
- A secret manager (External Secrets Operator/Vault/cloud secret manager) or Kubernetes Secrets.

## 1) Build + publish images

Use CI to build and push immutable tags.

- Tag images: `vX.Y.Z` (avoid `latest`).
- Push to: `ghcr.io/<org>/intentguard-ai-<service>:vX.Y.Z`.

Services and image names:

- `intentguard-ai-kernel-api`
- `intentguard-ai-mcp-proxy`
- `intentguard-ai-tools-api`
- `intentguard-ai-graph-service`
- `intentguard-ai-dashboard`

## 2) Provision secrets

### Required application secrets

- OIDC client secret for internal service-to-service token (`ibagk-internal`).
- OIDC client secret for dashboard (`ibagk-dashboard`).
- Database credentials (Postgres URL recommended).

### Kubernetes (recommended)

Example with plain Secrets (replace with External Secrets in real deployments):

```bash
kubectl create secret generic intentguard-oidc-internal \
  --from-literal=OIDC_CLIENT_SECRET='REPLACE_ME'

kubectl create secret generic intentguard-oidc-dashboard \
  --from-literal=OIDC_CLIENT_SECRET='REPLACE_ME'

kubectl create secret generic intentguard-kernel-db \
  --from-literal=DATABASE_URL='postgresql://USER:PASSWORD@HOST:5432/DBNAME?sslmode=require'
```

Database credentials should be provisioned separately (managed Postgres or a DB release) and injected as env vars/Secrets.

### External Secrets Operator (cloud secret managers)

If you use AWS/GCP/Azure secret managers, use External Secrets Operator (ESO) to sync secrets into Kubernetes Secrets.

See examples:

- [deploy/k8s/external-secrets/README.md](deploy/k8s/external-secrets/README.md)

The Helm chart expects these Kubernetes Secrets (created by ESO or manually):

- `intentguard-oidc-internal` with key `OIDC_CLIENT_SECRET`
- `intentguard-oidc-dashboard` with key `OIDC_CLIENT_SECRET`
- `intentguard-kernel-db` with key `DATABASE_URL`

## 3) Kubernetes deployment (Helm)

### 3.1 Configure values

Start from:

- `deploy/helm/intentguard-ai/values.yaml`
- `deploy/helm/intentguard-ai/values-prod.yaml`

You must replace placeholders:

- `global.imageRepo`
- `global.imageTag`
- OIDC URLs + issuers for your IdP

Ingress/TLS settings live in `deploy/helm/intentguard-ai/values-prod.yaml` under `ingress.*`.

Database settings:

- In production, do not put DB credentials in values files.
- Provide `DATABASE_URL` via the `intentguard-kernel-db` Secret (or via External Secrets Operator syncing into that Secret).
- The production overlay sets `REQUIRE_DATABASE_URL=true` so the kernel fails fast if DB config is missing.

### 3.2 Install/upgrade

```bash
helm upgrade --install intentguard deploy/helm/intentguard-ai \
  -f deploy/helm/intentguard-ai/values.yaml \
  -f deploy/helm/intentguard-ai/values-prod.yaml
```

### 3.3 Ingress/TLS

This chart can create an Ingress when `ingress.enabled=true`.

Recommended approach (generic Kubernetes):

- Install an ingress controller (commonly `ingress-nginx`).
- Install cert-manager (optional but recommended) and a `ClusterIssuer` (e.g. Let’s Encrypt).
- Set these values in `values-prod.yaml`:

  - `ingress.host` (your public domain)
  - `ingress.className` (your ingress class)
  - `ingress.tls.secretName` (the cert secret name)
  - `ingress.annotations` (add `cert-manager.io/cluster-issuer` if using cert-manager)

The Ingress routes:

- `/rpc` -> `mcp-proxy`
- `/health`, `/ready`, `/metrics`, `/events`, `/ws`, `/demo`, `/sessions`, `/reports` -> `kernel-api`
- `/` -> `dashboard`

#### AWS ALB (EKS)

If you’re deploying on AWS, the recommended ingress path is the AWS Load Balancer Controller (ALB).

Prereqs:

- EKS cluster with OIDC provider enabled
- AWS Load Balancer Controller installed (with IRSA)
- An ACM certificate for your public hostname

See also:

- [deploy/k8s/aws/README.md](deploy/k8s/aws/README.md)

Values:

- Start with the existing prod overlay and add the ALB overlay:
  - `deploy/helm/intentguard-ai/values-prod.yaml`
  - `deploy/helm/intentguard-ai/values-prod-aws-alb.yaml`
- Set `ingress.host` to your domain.
- Set `ingress.alb.certificateArn` to your ACM cert ARN.

Example:

```bash
helm upgrade --install intentguard deploy/helm/intentguard-ai \
  -f deploy/helm/intentguard-ai/values.yaml \
  -f deploy/helm/intentguard-ai/values-prod.yaml \
  -f deploy/helm/intentguard-ai/values-prod-aws-alb.yaml
```

### 3.4 Post-deploy checks

- `/health` returns 200
- `/ready` returns 200
- `/metrics` is reachable internally
- Dashboard loads and can authenticate
- Tool calls are policy-enforced (OPA deny/allow)

### 3.4.1 Staging -> production gate checklist

Do these in staging before promoting the same image tags to production:

- Pods are stable: `kubectl -n <ns> get pods` all Ready, no CrashLoopBackOff
- Ingress/ALB has healthy targets for all backends
- Kernel DB readiness: `GET /ready` returns 200 (DB reachable)
- Auth path works end-to-end (dashboard token -> kernel endpoints)
- Policy path validated (at least one allow + one deny)
- Canary rehearsal at 1–10% and metrics/logs look clean
- Rollback rehearsal (disable canary or revert `global.imageTag`)
- Alerts exist and fire in staging (5xx, latency, OPA denials, DB errors)

## 3.5 Resilience (PDB / NetworkPolicy)

The production overlay enables by default:

- PodDisruptionBudgets (PDBs) for all services
- Ingress-only NetworkPolicies for all services

Tune in `deploy/helm/intentguard-ai/values-prod.yaml`:

- `services.<name>.pdb.*`
- `services.<name>.networkPolicy.*`

If you run `ingress-nginx` in a dedicated namespace, ensure the `allowFrom` namespaceSelector matches your cluster labels.

## 3.6 Autoscaling (HPA)

The production overlay enables CPU-based HPA for:

- `kernel-api`
- `mcp-proxy`
- `dashboard`

Optional RPS-based HPA is supported via `services.<name>.autoscaling.metrics`, but it requires a custom metrics API (commonly Prometheus Adapter).

## 3.7 Canary rollout (Helm values)

This chart supports canary rollouts via Helm values.

Canary has two routing implementations depending on `ingress.provider`:

- `nginx`: nginx-ingress canary Ingress annotations (separate canary Ingress)
- `alb`: AWS Load Balancer Controller weighted forward actions (ALB Ingress resources are split by backend so each can use an appropriate health check)

- Enable per-service canary deployments:
  - `services.kernel-api.canary.enabled: true`
  - `services.mcp-proxy.canary.enabled: true`
  - `services.dashboard.canary.enabled: true`
  - set `services.<name>.canary.imageTag` to your canary tag

- Enable canary ingress routing:
  - `ingress.canary.enabled: true`
  - `ingress.canary.weight: 10` (percentage)

Optional header routing (send only requests with a header to canary):

- `ingress.canary.header: X-Canary`
- `ingress.canary.headerValue: always`

Rollout procedure:

- Deploy canary at low weight (e.g. 1-10%)
- Monitor error rate/latency + OPA denies
- Increase weight gradually
- Disable canary when finished (or promote by moving the main `global.imageTag`)

## 4) Single-node production (Docker Compose)

This path is for small deployments. It’s not HA.

### 4.1 Configure env + secrets

- Copy and edit `deploy/compose/prod.env`.
- Provide real secret files (do **not** store in env files).

### 4.2 Run

Use the release compose and the production override (exposes only the gateway):

```bash
docker compose \
  -f deploy/compose/docker-compose.release.yml \
  -f deploy/compose/docker-compose.release.prod.yml \
  --env-file deploy/compose/prod.env \
  up -d
```

`deploy/compose/docker-compose.release.prod.yml` uses `caddy/Caddyfile.prod`.

## 5) Observability

Recommended minimum:

- OpenTelemetry collector + traces -> Jaeger/Tempo
- Prometheus scraping `/metrics`
- Centralized logs (Loki/ELK)

In production:

- alert on 5xx rate, latency, OPA denial spikes, DB errors

## 6) Backups + retention

- Postgres: PITR or daily backups + restore drills.
- Audit/event retention: decide retention window and enforce it operationally.

## 7) Rollback procedure

- Keep last known-good image tags.
- Roll back via Helm:

```bash
helm rollback intentguard
```

- For Compose: redeploy the previous `IMAGE_TAG`.

## 8) Security checklist (minimum)

- TLS everywhere (public + internal if crossing networks).
- Strong secrets + rotation.
- OIDC issuer/azp locked down.
- Rate limiting enabled.
- NetworkPolicies enabled in K8s (ingress-only is supported by the chart).
- Resource limits set.
- Run containers as non-root (Dockerfiles + Helm securityContext).
