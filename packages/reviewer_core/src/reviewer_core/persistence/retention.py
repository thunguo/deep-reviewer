"""Data retention & pruning service: trims old traces, notification deliveries, patrol reports, and raw_diff blobs while preserving findings & AGENTS.md memory."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from reviewer_core.persistence.models import (
    InstanceConfig,
    NotificationDelivery,
    PatrolReport,
    ReviewRun,
    TraceEvent,
)

logger = logging.getLogger(__name__)

MIN_RETENTION_DAYS = 7
MAX_RETENTION_DAYS = 3650
DEFAULT_RETENTION_DAYS = 90


@dataclass(slots=True)
class RetentionPruneResult:
    retention_days: int
    cutoff_iso: str
    trace_events_deleted: int
    notification_deliveries_deleted: int
    patrol_reports_deleted: int
    review_diffs_cleared: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "retention_days": self.retention_days,
            "cutoff_iso": self.cutoff_iso,
            "trace_events_deleted": self.trace_events_deleted,
            "notification_deliveries_deleted": self.notification_deliveries_deleted,
            "patrol_reports_deleted": self.patrol_reports_deleted,
            "review_diffs_cleared": self.review_diffs_cleared,
        }


async def prune_expired_operational_data(
    session: AsyncSession,
    *,
    retention_days: int | None = None,
) -> RetentionPruneResult:
    """Prune expired operational blobs older than `retention_days` without deleting review findings or analytics metrics."""
    days = retention_days
    if days is None:
        inst = await session.get(InstanceConfig, "default")
        days = int(inst.retention_days) if (inst and inst.retention_days) else DEFAULT_RETENTION_DAYS
    days = max(MIN_RETENTION_DAYS, min(MAX_RETENTION_DAYS, int(days)))
    cutoff = datetime.now(UTC) - timedelta(days=days)

    res_traces = await session.execute(
        delete(TraceEvent).where(TraceEvent.created_at < cutoff)
    )
    res_deliveries = await session.execute(
        delete(NotificationDelivery).where(NotificationDelivery.created_at < cutoff)
    )
    res_patrols = await session.execute(
        delete(PatrolReport).where(PatrolReport.created_at < cutoff)
    )
    res_diffs = await session.execute(
        update(ReviewRun)
        .where(ReviewRun.created_at < cutoff, ReviewRun.raw_diff != "")
        .values(raw_diff="")
    )
    await session.flush()

    result = RetentionPruneResult(
        retention_days=days,
        cutoff_iso=cutoff.isoformat(),
        trace_events_deleted=int(getattr(res_traces, "rowcount", 0) or 0),
        notification_deliveries_deleted=int(getattr(res_deliveries, "rowcount", 0) or 0),
        patrol_reports_deleted=int(getattr(res_patrols, "rowcount", 0) or 0),
        review_diffs_cleared=int(getattr(res_diffs, "rowcount", 0) or 0),
    )
    logger.info("Data retention prune completed (%dd): %s", days, result.to_dict())
    return result
