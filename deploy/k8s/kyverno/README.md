# Kyverno (deploy-time image signature verification)

These are optional **example** Kyverno policies to enforce that IntentGuard images are signed.

They are intended to complement the release workflow which signs images using **Cosign keyless** (GitHub Actions OIDC).

## Install Kyverno

Install Kyverno using the official Helm chart for your cluster.

## Apply (start in Audit)

Start by running in `Audit` mode, observe PolicyReports, then switch to `Enforce`.

```bash
kubectl apply -f deploy/k8s/kyverno/verify-intentguard-images-signed.yaml
```

## Configure the policy

Edit these fields in the policy before enabling enforcement:

- `imageReferences`: set your org/repo prefix, e.g. `ghcr.io/<org>/intentguard-ai-*:*`
- `keyless.issuer`: typically `https://token.actions.githubusercontent.com`
- `keyless.subject`: set to your repository/workflow identity (recommended: pin to release workflow and tags)

Example subject patterns you might use:
- `https://github.com/<org>/<repo>/.github/workflows/release.yml@refs/tags/v*`

## Notes

- Signature verification requires Kyverno to have access to the public Rekor transparency log.
- If you use a private Sigstore deployment, adjust accordingly.
- Consider also enforcing digest pinning (deploy by `@sha256:...`) for the highest integrity.
