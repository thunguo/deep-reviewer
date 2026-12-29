"""Bounded in-memory sliding-window rate limiter for Solo authentication and onboarding endpoints."""

from __future__ import annotations

import time
from collections import deque

from fastapi import Request


class AuthRateLimiter:
    """Sliding-window failed-attempt lockout keyed by `(endpoint, client_ip)` with bounded memory."""

    def __init__(
        self,
        *,
        max_failures: int = 5,
        window_seconds: int = 900,
        max_buckets: int = 4096,
    ) -> None:
        self.max_failures = max(1, max_failures)
        self.window_seconds = max(10, window_seconds)
        self.max_buckets = max(64, max_buckets)
        self._buckets: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._buckets.get(key)
        if q is None:
            return deque()
        cutoff = now - self.window_seconds
        while q and q[0] <= cutoff:
            q.popleft()
        if not q:
            self._buckets.pop(key, None)
        return q

    def check_allowed(self, key: str, *, now: float | None = None) -> tuple[bool, int]:
        ts = now if now is not None else time.monotonic()
        q = self._prune(key, ts)
        if len(q) >= self.max_failures:
            retry_after = max(1, int(self.window_seconds - (ts - q[0])) + 1)
            return False, retry_after
        return True, 0

    def record_failure(self, key: str, *, now: float | None = None) -> None:
        ts = now if now is not None else time.monotonic()
        q = self._prune(key, ts)
        if key not in self._buckets:
            if len(self._buckets) >= self.max_buckets:
                # Evict oldest bucket cleanly to keep memory strictly bounded
                oldest_key = next(iter(self._buckets))
                self._buckets.pop(oldest_key, None)
            self._buckets[key] = q
        q.append(ts)

    def record_success(self, key: str) -> None:
        self._buckets.pop(key, None)

    def reset(self) -> None:
        self._buckets.clear()


def extract_client_ip(request: Request) -> str:
    """Resolve client IP from X-Forwarded-For first hop or direct peer address."""
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        first = xff.split(",", 1)[0].strip()
        if first:
            return first[:64]
    if request.client and request.client.host:
        return str(request.client.host)[:64]
    return "unknown"


AUTH_RATE_LIMITER = AuthRateLimiter(max_failures=5, window_seconds=900)
