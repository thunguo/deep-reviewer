"""Bounded in-memory sliding-window rate limiters for auth & expensive LLM endpoints."""

from __future__ import annotations

import time
from collections import deque
from typing import Literal

from fastapi import HTTPException, Request, status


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


class RequestRateLimiter:
    """Bounded sliding-window request rate limiter keyed by `(tier, endpoint, identity)`."""

    def __init__(
        self,
        *,
        default_max_requests: int = 12,
        window_seconds: int = 60,
        max_buckets: int = 4096,
    ) -> None:
        self.default_max_requests = max(1, default_max_requests)
        self.window_seconds = max(1, window_seconds)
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

    def consume(
        self,
        key: str,
        *,
        max_requests: int | None = None,
        now: float | None = None,
    ) -> tuple[bool, int]:
        limit = self.default_max_requests if max_requests is None else max_requests
        if limit <= 0:
            return True, 0
        ts = now if now is not None else time.monotonic()
        q = self._prune(key, ts)
        if len(q) >= limit:
            retry_after = max(1, int(self.window_seconds - (ts - q[0])) + 1)
            return False, retry_after
        if key not in self._buckets:
            if len(self._buckets) >= self.max_buckets:
                oldest_key = next(iter(self._buckets))
                self._buckets.pop(oldest_key, None)
            self._buckets[key] = q
        q.append(ts)
        return True, 0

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
LLM_RATE_LIMITER = RequestRateLimiter(default_max_requests=12, window_seconds=60)


def enforce_llm_rate_limit(
    request: Request,
    *,
    user_id: str | None,
    tier: Literal["interactive", "heavy"],
    endpoint: str,
    limit_rpm: int | None = None,
) -> None:
    """Enforce per-user (or per-IP for unauthenticated routes) sliding-window RPM cap on LLM endpoints."""
    default_limit = 12 if tier == "interactive" else 6
    resolved_limit = default_limit if limit_rpm is None else int(limit_rpm)
    if resolved_limit <= 0:
        return
    identity = f"user:{user_id}" if user_id else f"ip:{extract_client_ip(request)}"
    key = f"{tier}:{endpoint}:{identity}"
    allowed, retry_after = LLM_RATE_LIMITER.consume(key, max_requests=resolved_limit)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Rate limit exceeded for AI endpoint ({resolved_limit}/min). "
                f"Please wait {retry_after}s before retrying."
            ),
            headers={"Retry-After": str(retry_after)},
        )
