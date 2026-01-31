# AWS / EKS deployment notes

This repo’s Helm chart supports `ingress.provider: alb` for the AWS Load Balancer Controller.

## Prereqs

- An EKS cluster with the OIDC provider enabled
- AWS Load Balancer Controller installed (via IRSA)
- A public DNS zone for your domain (Route53 recommended)
- An ACM certificate for your hostname (same region as the cluster)

## VPC / subnet tags (required for ALB)

Ensure your subnets are tagged so the controller can discover them:

- Public subnets (internet-facing): tag `kubernetes.io/role/elb` = `1`
- Private subnets (internal): tag `kubernetes.io/role/internal-elb` = `1`

Also ensure the cluster tag exists on the subnets (varies by cluster provisioning tooling).

## Install AWS Load Balancer Controller

Install using the official AWS docs for your EKS version.

What matters for this repo:

- The controller must be running in the cluster.
- Your Ingresses should use `ingressClassName: alb` and `kubernetes.io/ingress.class: alb`.

## Optional: ExternalDNS

If you want DNS records to be created automatically:

- Install ExternalDNS with access to Route53.
- Add ExternalDNS annotations via `ingress.annotations` in Helm values.

Example:

```yaml
ingress:
  annotations:
    external-dns.alpha.kubernetes.io/hostname: intentguard.example.com
```

## Values

Use the base prod overlay plus the ALB overlay:

- `deploy/helm/intentguard-ai/values-prod.yaml`
- `deploy/helm/intentguard-ai/values-prod-aws-alb.yaml`

Key settings:

- `ingress.host`
- `ingress.alb.certificateArn`
- `ingress.annotations.alb.ingress.kubernetes.io/ssl-redirect: "443"`

## Database secret (required)

Production expects the kernel DB URL to come from a Kubernetes Secret named `intentguard-kernel-db` with key `DATABASE_URL`.

Example:

```bash
kubectl create secret generic intentguard-kernel-db \
  --from-literal=DATABASE_URL='postgresql://USER:PASSWORD@HOST:5432/DBNAME?sslmode=require'
```

If you are using External Secrets Operator, create an ExternalSecret that syncs `DATABASE_URL` into that Secret name.
