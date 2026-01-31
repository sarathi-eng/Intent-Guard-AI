# Terraform (starter)

This is a minimal Terraform starter that deploys the **IntentGuard AI core Helm chart**.

## Prereqs
- Kubernetes cluster + kubeconfig
- Terraform

## Usage

```bash
cd deploy/terraform
terraform init
terraform apply \
  -var namespace=intentguard \
  -var release_name=intentguard \
  -var image_repo=your-org/intentguard-ai \
  -var image_tag=v0.1.0
```

This installs the local chart from `../helm/intentguard-ai`.

In a real setup, you would also manage:
- Keycloak, OPA, OTEL collector, Jaeger, Postgres, Grafana/Loki as Helm dependencies (separate releases)
- Secrets via External Secrets / Vault
- Ingress + TLS (cert-manager)
