from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass

import httpx


@dataclass
class CircuitBreakerConfig:
    failure_threshold: int = 5
    reset_timeout_s: float = 30.0


class CircuitBreaker:
    def __init__(self, name: str, config: CircuitBreakerConfig | None = None):
        self.name = name
        self.config = config or CircuitBreakerConfig()
        self._failures = 0
        self._opened_until = 0.0

    def allow_request(self) -> bool:
        now = time.time()
        if now < self._opened_until:
            return False
        return True

    def on_success(self) -> None:
        self._failures = 0
        self._opened_until = 0.0

    def on_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.config.failure_threshold:
            self._opened_until = time.time() + self.config.reset_timeout_s

    @property
    def is_open(self) -> bool:
        return time.time() < self._opened_until


class DownstreamUnavailable(RuntimeError):
    pass


def _is_retryable_status(status_code: int) -> bool:
    return status_code in {408, 425, 429, 500, 502, 503, 504}


def _is_retryable_exc(exc: Exception) -> bool:
    return isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
            httpx.ConnectError,
            httpx.ReadError,
        ),
    )


async def request_with_resilience(
    client: httpx.AsyncClient,
    *,
    method: str,
    url: str,
    json: object | None = None,
    headers: dict[str, str] | None = None,
    timeout_s: float = 5.0,
    retries: int = 2,
    backoff_initial_s: float = 0.2,
    backoff_max_s: float = 2.0,
    breaker: CircuitBreaker | None = None,
) -> httpx.Response:
    if breaker and not breaker.allow_request():
        raise DownstreamUnavailable(f"circuit open: {breaker.name}")

    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = await client.request(
                method,
                url,
                json=json,
                headers=headers,
                timeout=httpx.Timeout(timeout_s),
            )
            if _is_retryable_status(resp.status_code) and attempt < retries:
                if breaker:
                    breaker.on_failure()
                delay = min(backoff_max_s, backoff_initial_s * (2**attempt))
                delay = delay * (0.7 + random.random() * 0.6)
                await asyncio.sleep(delay)
                continue

            resp.raise_for_status()
            if breaker:
                breaker.on_success()
            return resp
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            retryable = _is_retryable_exc(exc)
            if breaker:
                breaker.on_failure()
            if (not retryable) or attempt >= retries:
                break
            delay = min(backoff_max_s, backoff_initial_s * (2**attempt))
            delay = delay * (0.7 + random.random() * 0.6)
            await asyncio.sleep(delay)

    if isinstance(last_exc, Exception):
        raise last_exc
    raise RuntimeError("request failed")
