# Release compose (prebuilt images)

This folder provides a simple promotion story: build and push images in CI, then run **dev/stage/prod** using pinned tags.

## Run dev

```bash
docker compose -f deploy/compose/docker-compose.release.yml --env-file deploy/compose/dev.env up
```

## Run stage

```bash
docker compose -f deploy/compose/docker-compose.release.yml --env-file deploy/compose/stage.env up
```

## Run prod

```bash
docker compose -f deploy/compose/docker-compose.release.yml --env-file deploy/compose/prod.env up
```

Notes:
- Replace `REPO` and secrets in the env files.
- Do not put real secrets in env files. Use Docker secrets (mounted files) or your platform secret store (Kubernetes Secrets / Vault / External Secrets).

Local/dev helper:

```bash
bash scripts/bootstrap_secrets_dev.sh
```
