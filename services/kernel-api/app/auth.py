from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Callable

import httpx
from fastapi import Depends, HTTPException, Request, status
from jose import jwt


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


AUTH_ENABLED = _env_bool("AUTH_ENABLED", default=False)

OIDC_JWKS_URL = os.getenv("OIDC_JWKS_URL", "").strip()
OIDC_ACCEPTED_ISSUERS = [
    s.strip().rstrip("/")
    for s in os.getenv("OIDC_ACCEPTED_ISSUERS", "").split(",")
    if s.strip()
]
OIDC_ALLOWED_AZP = {s.strip() for s in os.getenv("OIDC_ALLOWED_AZP", "").split(",") if s.strip()}


@dataclass(frozen=True)
class Principal:
    claims: dict[str, Any]

    @property
    def subject(self) -> str | None:
        return self.claims.get("sub")

    @property
    def azp(self) -> str | None:
        return self.claims.get("azp")

    @property
    def roles(self) -> set[str]:
        out: set[str] = set()

        realm_access = self.claims.get("realm_access") or {}
        realm_roles = realm_access.get("roles") or []
        if isinstance(realm_roles, list):
            out |= {str(r) for r in realm_roles}

        # Keycloak commonly encodes client roles under resource_access.
        # Example: {"resource_access": {"my-client": {"roles": ["runner"]}}}
        resource_access = self.claims.get("resource_access") or {}
        if isinstance(resource_access, dict):
            for _client, access in resource_access.items():
                if not isinstance(access, dict):
                    continue
                client_roles = access.get("roles") or []
                if isinstance(client_roles, list):
                    out |= {str(r) for r in client_roles}

        return out

    @property
    def tenant_id(self) -> str:
        # Prefer explicit tenant claims; fall back to a safe default for demo service accounts.
        for key in ("ibagk_tenant", "tenant", "org", "tid"):
            val = self.claims.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return "default"

    @property
    def project_id(self) -> str | None:
        for key in ("ibagk_project", "project", "pid"):
            val = self.claims.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return None


_jwks_cache: dict[str, Any] | None = None
_jwks_cache_exp: float = 0.0


async def _get_jwks() -> dict[str, Any]:
    global _jwks_cache, _jwks_cache_exp
    now = time.time()
    if _jwks_cache and now < _jwks_cache_exp:
        return _jwks_cache
    if not OIDC_JWKS_URL:
        raise RuntimeError("OIDC_JWKS_URL is not configured")

    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.get(OIDC_JWKS_URL)
        r.raise_for_status()
        jwks = r.json()

    _jwks_cache = jwks
    _jwks_cache_exp = now + 300.0
    return jwks


def _bearer_token_from_request(request: Request) -> str | None:
    auth = request.headers.get("authorization") or request.headers.get("Authorization")
    if not auth:
        return None
    parts = auth.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip()


async def get_current_principal(request: Request) -> Principal:
    if not AUTH_ENABLED:
        return Principal(claims={"sub": "anonymous", "realm_access": {"roles": ["admin"]}})

    token = _bearer_token_from_request(request)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")

    jwks = await _get_jwks()

    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        key = None
        for k in jwks.get("keys", []):
            if k.get("kid") == kid:
                key = k
                break
        if not key:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown token key id")

        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            options={
                "verify_aud": False,
            },
        )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    iss = str(claims.get("iss") or "").rstrip("/")
    if OIDC_ACCEPTED_ISSUERS and iss not in OIDC_ACCEPTED_ISSUERS:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token issuer")

    azp = str(claims.get("azp") or "")
    if OIDC_ALLOWED_AZP and azp not in OIDC_ALLOWED_AZP:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Client not allowed")

    return Principal(claims=claims)


def require_role(*required_roles: str) -> Callable[[Principal], Principal]:
    required = {r for r in required_roles if r}

    async def _dep(principal: Principal = Depends(get_current_principal)) -> Principal:
        if not AUTH_ENABLED:
            return principal
        if not required:
            return principal
        if principal.roles.intersection(required) or ("admin" in principal.roles):
            return principal
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")

    return _dep


def require_azp(*allowed_azp: str) -> Callable[[Principal], Principal]:
    allowed = {a for a in allowed_azp if a}

    async def _dep(principal: Principal = Depends(get_current_principal)) -> Principal:
        if not AUTH_ENABLED:
            return principal
        if not allowed:
            return principal
        if principal.azp and principal.azp in allowed:
            return principal
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Client not allowed for this endpoint")

    return _dep
