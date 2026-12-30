"""In-process registry tracking live background review tasks for cooperative cancellation."""

from __future__ import annotations

import asyncio
from typing import Any

_ACTIVE_REVIEW_TASKS: dict[str, asyncio.Task[Any]] = {}


def register_review_task(run_id: str, task: asyncio.Task[Any]) -> None:
    """Register an active background review task keyed by `ReviewRun.id`."""
    _ACTIVE_REVIEW_TASKS[run_id] = task

    def _cleanup(_done: asyncio.Task[Any]) -> None:
        if _ACTIVE_REVIEW_TASKS.get(run_id) is _done:
            _ACTIVE_REVIEW_TASKS.pop(run_id, None)

    task.add_done_callback(_cleanup)


def unregister_review_task(run_id: str) -> None:
    """Remove a review task entry if still registered."""
    _ACTIVE_REVIEW_TASKS.pop(run_id, None)


def has_active_review_task(run_id: str) -> bool:
    """Return True if an unfinished task is currently tracked for `run_id`."""
    task = _ACTIVE_REVIEW_TASKS.get(run_id)
    return task is not None and not task.done()


def cancel_review_task(run_id: str) -> bool:
    """Request cooperative cancellation of a tracked background review task.

    Returns True when a live unfinished asyncio.Task was found and `.cancel()` was called.
    """
    task = _ACTIVE_REVIEW_TASKS.get(run_id)
    if task is None or task.done():
        _ACTIVE_REVIEW_TASKS.pop(run_id, None)
        return False
    return bool(task.cancel())
