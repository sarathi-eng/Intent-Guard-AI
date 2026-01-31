# Helm deployment (starter)

The chart in [deploy/helm/intentguard-ai](deploy/helm/intentguard-ai) deploys the **core application services**:
- kernel-api
- mcp-proxy
- tools-api
- graph-service
- dashboard

This repo also includes environment overlays to support a simple promotion story:
- [deploy/helm/intentguard-ai/values-dev.yaml](deploy/helm/intentguard-ai/values-dev.yaml)
- [deploy/helm/intentguard-ai/values-stage.yaml](deploy/helm/intentguard-ai/values-stage.yaml)
- [deploy/helm/intentguard-ai/values-prod.yaml](deploy/helm/intentguard-ai/values-prod.yaml)

## Install (dev)

Create secrets (example using kubectl literals; prefer External Secrets / Vault in real deployments):

```bash
kubectl create secret generic intentguard-oidc-internal \
  --from-literal=OIDC_CLIENT_SECRET='replace-me'

kubectl create secret generic intentguard-oidc-dashboard \
  --from-literal=OIDC_CLIENT_SECRET='replace-me'
```

```bash
helm upgrade --install intentguard deploy/helm/intentguard-ai \
  -f deploy/helm/intentguard-ai/values.yaml \
  -f deploy/helm/intentguard-ai/values-dev.yaml
```

## Install (stage)

```bash
helm upgrade --install intentguard deploy/helm/intentguard-ai \
  -f deploy/helm/intentguard-ai/values.yaml \
  -f deploy/helm/intentguard-ai/values-stage.yaml
```

## Install (prod)

```bash
helm upgrade --install intentguard deploy/helm/intentguard-ai \
  -f deploy/helm/intentguard-ai/values.yaml \
  -f deploy/helm/intentguard-ai/values-prod.yaml
```

## Notes
- These values files contain placeholders; do not commit real secrets.
- In production, wire secrets via Kubernetes Secrets / External Secrets.
- Dependencies (Keycloak, OPA, OTEL, Jaeger, Postgres, Grafana/Loki) should be deployed as separate Helm releases or managed services.

## Production hardening knobs

The chart supports optional per-service:
- `resources` (requests/limits)
- `autoscaling` (HPA)
- `pdb` (PodDisruptionBudget)
- `networkPolicy` (ingress-only NetworkPolicy)

These are disabled by default; enable via your env overlay values.

## Secret manager examples

- External Secrets Operator examples: [deploy/k8s/external-secrets](../k8s/external-secrets/README.md)

## Deploy-time image verification

- Kyverno policies for Cosign signature verification: [deploy/k8s/kyverno](../k8s/kyverno/README.md)
