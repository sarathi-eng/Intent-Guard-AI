# External Secrets (examples)

These manifests are **examples** for using the External Secrets Operator (ESO) to inject secrets without committing them to git.

They are intentionally provider-agnostic: you must configure a `SecretStore` / `ClusterSecretStore` for your environment (Vault / AWS / GCP / Azure / etc).

Provider examples included:

- Vault (generic): `secretstore-example.yaml`
- AWS Secrets Manager (IRSA): `clustersecretstore-aws-secretsmanager-irsa.yaml`
- GCP Secret Manager (Workload Identity): `clustersecretstore-gcp-secretmanager-workload-identity.yaml`
- Azure Key Vault (Workload Identity): `clustersecretstore-azure-keyvault-workload-identity.yaml`

## Why ESO + rotation matters

- Kubernetes `Secret` values can be rotated in the external manager (Vault/SM/etc).
- ESO periodically syncs (`refreshInterval`) into Kubernetes `Secret` objects.
- Pods **do not automatically restart** when an env var sourced from a Secret changes.
  - Options:
    - Trigger `kubectl rollout restart deploy/...` on rotation.
    - Use a controller like Stakater Reloader.
    - Mount secrets as volumes and have the app read from files (still not automatic for env vars).

## What these examples create

- `ExternalSecret` for OIDC service account used by internal services (mcp-proxy/tools-api/graph-service).
- `ExternalSecret` for dashboard OIDC client.

The resulting Kubernetes Secrets match the names referenced in the Helm overlays:

- `intentguard-oidc-internal`
- `intentguard-oidc-dashboard`

## Apply

1) Install External Secrets Operator in your cluster.
2) Configure a `SecretStore`/`ClusterSecretStore` (see `secretstore-example.yaml`).
3) Apply the `ExternalSecret` resources.

### Vault (example)

```bash
kubectl apply -f deploy/k8s/external-secrets/secretstore-example.yaml
kubectl apply -f deploy/k8s/external-secrets/externalsecret-oidc-internal.yaml
kubectl apply -f deploy/k8s/external-secrets/externalsecret-oidc-dashboard.yaml
```

### AWS Secrets Manager (IRSA)

```bash
kubectl apply -f deploy/k8s/external-secrets/clustersecretstore-aws-secretsmanager-irsa.yaml
kubectl apply -f deploy/k8s/external-secrets/externalsecret-oidc-internal.aws.yaml
kubectl apply -f deploy/k8s/external-secrets/externalsecret-oidc-dashboard.aws.yaml
```

### GCP Secret Manager (Workload Identity)

```bash
kubectl apply -f deploy/k8s/external-secrets/clustersecretstore-gcp-secretmanager-workload-identity.yaml
kubectl apply -f deploy/k8s/external-secrets/externalsecret-oidc-internal.gcp.yaml
kubectl apply -f deploy/k8s/external-secrets/externalsecret-oidc-dashboard.gcp.yaml
```

### Azure Key Vault (Workload Identity)

```bash
kubectl apply -f deploy/k8s/external-secrets/clustersecretstore-azure-keyvault-workload-identity.yaml
kubectl apply -f deploy/k8s/external-secrets/externalsecret-oidc-internal.azure.yaml
kubectl apply -f deploy/k8s/external-secrets/externalsecret-oidc-dashboard.azure.yaml
```

## Rotation playbook (minimal)

- Rotate secret in your external manager.
- Wait for ESO sync (or force refresh).
- Restart workloads to pick up new env values:

```bash
kubectl rollout restart deploy/intentguard-intentguard-ai-mcp-proxy
kubectl rollout restart deploy/intentguard-intentguard-ai-tools-api
kubectl rollout restart deploy/intentguard-intentguard-ai-graph-service
kubectl rollout restart deploy/intentguard-intentguard-ai-dashboard
```

For production, automate restarts (Reloader) and add monitoring/alerts on sync failures.
