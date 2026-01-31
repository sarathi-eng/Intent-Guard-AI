from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except Exception:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


MAX_BODY_BYTES = _env_int("MAX_BODY_BYTES", 256 * 1024)

RATE_LIMIT_ENABLED = _env_bool("RATE_LIMIT_ENABLED", True)
RATE_LIMIT_RPM = _env_int("RATE_LIMIT_RPM", 120)
RATE_LIMIT_BURST = _env_int("RATE_LIMIT_BURST", 30)

RATE_LIMIT_EVENTS_RPM = _env_int("RATE_LIMIT_EVENTS_RPM", 600)
RATE_LIMIT_EVENTS_BURST = _env_int("RATE_LIMIT_EVENTS_BURST", 120)

HSTS_ENABLED = _env_bool("HSTS_ENABLED", False)


class MaxBodySizeMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable[[Request], Response]) -> Response:
        cl = request.headers.get("content-length")
        if cl:
            try:
                if int(cl) > MAX_BODY_BYTES:
                    return Response(content="Request too large", status_code=413)
            except Exception:
                pass
        return await call_next(request)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable[[Request], Response]) -> Response:
        resp = await call_next(request)

        # Generic hardening headers.
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=(), payment=()")
        resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")

        # Tight-ish CSP for HTML reports. Allows inline styles (template uses <style>) and Google Fonts.
        csp = (
            "default-src 'self'; "
            "img-src 'self' data:; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src https://fonts.gstatic.com data:; "
            "script-src 'self'; "
            "base-uri 'self'; "
            "frame-ancestors 'none'"
        )
        if resp.headers.get("content-type", "").startswith("text/html"):
            resp.headers.setdefault("Content-Security-Policy", csp)

        # Only enable HSTS when you are actually behind TLS.
        if HSTS_ENABLED:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

        return resp


@dataclass
class _Bucket:
    tokens: float
    last_ts: float


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app):
        super().__init__(app)
        self._buckets: dict[str, _Bucket] = {}

    def _key(self, request: Request) -> str:
        # Prefer bearer token (user/service identity) when present; fall back to client IP.
        auth = request.headers.get("authorization") or request.headers.get("Authorization")
        if auth and auth.lower().startswith("bearer "):
            return f"token:{auth[7:64]}"
        host = request.client.host if request.client else "unknown"
        return f"ip:{host}"

    def _limits_for_path(self, path: str) -> tuple[int, int]:
        if path.startswith("/events"):
            return RATE_LIMIT_EVENTS_RPM, RATE_LIMIT_EVENTS_BURST
        return RATE_LIMIT_RPM, RATE_LIMIT_BURST

    async def dispatch(self, request: Request, call_next: Callable[[Request], Response]) -> Response:
        if not RATE_LIMIT_ENABLED:
            return await call_next(request)
        if request.url.path == "/health":
            return await call_next(request)

        rpm, burst = self._limits_for_path(request.url.path)
        refill_per_sec = rpm / 60.0
        key = self._key(request)
        now = time.time()
        b = self._buckets.get(key)
        if not b:
            b = _Bucket(tokens=float(burst), last_ts=now)
            self._buckets[key] = b

        elapsed = max(0.0, now - b.last_ts)
        b.tokens = min(float(burst), b.tokens + elapsed * refill_per_sec)
        b.last_ts = now

        if b.tokens < 1.0:
            return Response(content="Too Many Requests", status_code=429)
        b.tokens -= 1.0

        return await call_next(request)
