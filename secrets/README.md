# Secrets (local/dev)

This repo is set up to avoid putting secrets directly into env files.

## Docker Compose (local/dev)

Create local secret files (not committed) with:

```bash
bash scripts/bootstrap_secrets_dev.sh
```

This creates:
- `secrets/oidc_internal_client_secret`
- `secrets/oidc_dashboard_client_secret`
- `secrets/keycloak_admin_password`
- `secrets/realm_admin_password`
- `secrets/postgres_password`

Then start the stack:

```bash
docker compose up --build
```

## Kubernetes

For Kubernetes, prefer:
- Kubernetes `Secret` objects
- External Secrets Operator / Vault / cloud secret managers

The Helm chart supports `envFrom` secrets per service; see [deploy/helm/README.md](../deploy/helm/README.md).
