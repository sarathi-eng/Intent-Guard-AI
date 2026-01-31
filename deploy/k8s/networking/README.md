# Networking (Kubernetes)

This repo’s recommended production path is Helm + an Ingress controller.

## Option A (recommended): Helm-managed Ingress

The chart `deploy/helm/intentguard-ai` includes an optional Ingress template.

Enable it in `deploy/helm/intentguard-ai/values-prod.yaml`:

- `ingress.enabled: true`
- `ingress.className: nginx`
- `ingress.host: <your-domain>`
- `ingress.tls.secretName: <tls-secret>`

If you use cert-manager:

- Add `cert-manager.io/cluster-issuer: letsencrypt-prod` under `ingress.annotations`
- Ensure the referenced `ClusterIssuer` exists

## Option B: Bring your own Ingress

If you already have a platform-specific gateway (ALB, GCLB, Traefik, Istio), disable Helm ingress and configure routing:

- `/rpc` -> `mcp-proxy`
- `/health`, `/ready`, `/metrics`, `/events`, `/ws`, `/demo`, `/sessions`, `/reports` -> `kernel-api`
- `/` -> `dashboard`
