"""Permission-priority concurrent publish arbiter to prevent duplicate GitHub submissions."""

from __future__ import annotations

import asyncio
import heapq
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

_GITHUB_PERM_RANK: dict[str, int] = {
    "admin": 500,
    "maintain": 400,
    "write": 300,
    "triage": 200,
    "read": 100,
}
_PLATFORM_ROLE_RANK: dict[str, int] = {
    "admin": 30,
    "maintainer": 20,
    "contributor": 10,
}


def compute_actor_priority_rank(*, github_repo_perm: str, platform_role: str) -> int:
    """Compute strict numeric priority rank (higher wins concurrent publish races)."""
    return _GITHUB_PERM_RANK.get(github_repo_perm.lower(), 100) + _PLATFORM_ROLE_RANK.get(
        platform_role.lower(), 10
    )


@dataclass(order=True)
class _PriorityWaiter:
    neg_priority: int
    seq: int
    event: asyncio.Event = field(compare=False)


class _ResourcePriorityGate:
    """Single-resource mutual exclusion gate that always wakes the highest-priority waiter next."""

    def __init__(self, *, coalesce_ms: float = 120.0) -> None:
        self._busy = False
        self._seq = 0
        self._waiters: list[_PriorityWaiter] = []
        self._coalesce_seconds = max(0.0, coalesce_ms / 1000.0)

    async def acquire(self, priority: int) -> None:
        self._seq += 1
        waiter = _PriorityWaiter(neg_priority=-priority, seq=self._seq, event=asyncio.Event())
        heapq.heappush(self._waiters, waiter)

        if not self._busy:
            self._busy = True
            # Brief coalescing window so simultaneous clicks from two users can be ordered by permission rank
            if self._coalesce_seconds > 0:
                await asyncio.sleep(self._coalesce_seconds)
            self._wake_highest()

        await waiter.event.wait()

    def _wake_highest(self) -> None:
        if self._waiters:
            top = heapq.heappop(self._waiters)
            top.event.set()
        else:
            self._busy = False

    def release(self) -> None:
        self._wake_highest()


class PublishPriorityArbiter:
    """Coordinates concurrent publish/push requests per resource key so the highest-permission user wins cleanly."""

    def __init__(self, *, coalesce_ms: float = 120.0) -> None:
        self._coalesce_ms = coalesce_ms
        self._gates: dict[str, _ResourcePriorityGate] = {}

    @asynccontextmanager
    async def hold(
        self,
        resource_key: str,
        *,
        github_repo_perm: str,
        platform_role: str,
    ) -> AsyncIterator[int]:
        gate = self._gates.get(resource_key)
        if gate is None:
            gate = _ResourcePriorityGate(coalesce_ms=self._coalesce_ms)
            self._gates[resource_key] = gate
        rank = compute_actor_priority_rank(
            github_repo_perm=github_repo_perm, platform_role=platform_role
        )
        await gate.acquire(rank)
        try:
            yield rank
        finally:
            gate.release()


# Process-wide arbiter shared across FastAPI publish & conflict-push routes
PUBLISH_ARBITER = PublishPriorityArbiter(coalesce_ms=120.0)
