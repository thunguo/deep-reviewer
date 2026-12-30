"""Lightweight append-only security & governance audit trail service."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewer_core.persistence.models import AuditLog, User


async def record_audit_event(
    session: AsyncSession,
    *,
    action: str,
    actor: User | None = None,
    actor_login: str | None = None,
    resource_type: str = "",
    resource_id: str = "",
    summary: str = "",
    metadata: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    """Append an immutable audit log entry within the active database transaction."""
    row = AuditLog(
        actor_user_id=actor.id if actor is not None else None,
        actor_login=(
            actor_login
            or (actor.github_login if actor is not None else "system")
        )[:120],
        action=action[:64],
        resource_type=resource_type[:48],
        resource_id=str(resource_id)[:120],
        summary=summary[:500],
        metadata_json=dict(metadata or {}),
        ip_address=ip_address[:64] if ip_address else None,
    )
    session.add(row)
    await session.flush()
    return row


async def query_audit_logs(
    session: AsyncSession,
    *,
    action: str | None = None,
    actor_login: str | None = None,
    since: datetime | None = None,
    limit: int = 100,
    max_limit: int = 500,
) -> list[dict[str, Any]]:
    """Query recent audit log entries newest-first."""
    stmt = select(AuditLog).order_by(desc(AuditLog.created_at))
    if action and action.strip():
        stmt = stmt.where(AuditLog.action == action.strip())
    if actor_login and actor_login.strip():
        stmt = stmt.where(AuditLog.actor_login == actor_login.strip())
    if since is not None:
        stmt = stmt.where(AuditLog.created_at >= since)
    stmt = stmt.limit(max(1, min(limit, max_limit)))
    rows = list((await session.execute(stmt)).scalars().all())
    return [
        {
            "id": r.id,
            "actor_user_id": r.actor_user_id,
            "actor_login": r.actor_login,
            "action": r.action,
            "resource_type": r.resource_type,
            "resource_id": r.resource_id,
            "summary": r.summary,
            "metadata": r.metadata_json or {},
            "ip_address": r.ip_address,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
