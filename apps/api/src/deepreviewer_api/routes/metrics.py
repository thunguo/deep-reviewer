"""Zero-dependency Prometheus `/metrics` exposition endpoint (OpenMetrics/Prometheus text 0.0.4).

Access control (zero-leak default):
  - If `METRICS_BEARER_TOKEN` is configured: requires constant-time `Authorization: Bearer <token>`.
  - Otherwise: allows loopback scrapes (`127.0.0.1`, `::1`) or authenticated platform Admin sessions.
"""

from __future__ import annotations

import hmac
import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from reviewer_core.persistence import (
    ApiToken,
    AuditLog,
    InstanceConfig,
    PullRequestRecord,
    Repository,
    ReviewRun,
    User,
    UserRole,
    Workspace,
    WorkspaceStatus,
)
from reviewer_core.security import decode_session_token
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import AppContainer, get_container, get_db_session
from reviewer_core import __version__ as DEEPRV_VERSION

router = APIRouter(tags=["observability"])
logger = logging.getLogger(__name__)
PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def _escape_label(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


async def _authorize_metrics_scrape(
    request: Request,
    container: AppContainer,
    session: AsyncSession,
) -> None:
    expected_tok = container.settings.metrics_bearer_token.strip()
    auth_hdr = request.headers.get("authorization", "")
    bearer = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""

    if expected_tok:
        if not bearer or not hmac.compare_digest(bearer, expected_tok):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing metrics bearer token.",
            )
        return

    # Without METRICS_BEARER_TOKEN, allow authenticated Admin sessions or loopback scrapes only
    session_tok = bearer or request.cookies.get("dr_session") or ""
    if session_tok and not session_tok.startswith("drv_"):
        try:
            payload = decode_session_token(
                session_tok, secret_key=container.settings.app_secret_key
            )
            user = await session.get(User, str(payload.get("sub") or ""))
            if user is not None and user.role == UserRole.ADMIN.value:
                return
        except Exception as exc:
            logger.debug("Metrics session token decode ignored: %s", exc)

    client_host = (request.client.host if request.client else "").strip()
    if client_host in _LOOPBACK_HOSTS and not request.headers.get("x-forwarded-for"):
        return

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Metrics endpoint requires METRICS_BEARER_TOKEN, loopback access, or an Admin session.",
    )


@router.get("/metrics")
async def prometheus_metrics(
    request: Request,
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Expose live PostgreSQL-backed Prometheus metrics in text format 0.0.4."""
    await _authorize_metrics_scrape(request, container, session)

    now = datetime.now(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    repo_rows = (
        await session.execute(
            select(Repository.forge_type, func.count(Repository.id)).group_by(Repository.forge_type)
        )
    ).all()
    pr_rows = (
        await session.execute(
            select(PullRequestRecord.state, func.count(PullRequestRecord.id)).group_by(
                PullRequestRecord.state
            )
        )
    ).all()
    run_status_rows = (
        await session.execute(
            select(ReviewRun.status, func.count(ReviewRun.id)).group_by(ReviewRun.status)
        )
    ).all()
    verdict_rows = (
        await session.execute(
            select(ReviewRun.merge_verdict, func.count(ReviewRun.id))
            .where(ReviewRun.merge_verdict.is_not(None))
            .group_by(ReviewRun.merge_verdict)
        )
    ).all()
    ws_rows = (
        await session.execute(
            select(Workspace.status, func.count(Workspace.id))
            .where(
                Workspace.status.in_(
                    [WorkspaceStatus.ACTIVE.value, WorkspaceStatus.SUSPENDED.value]
                )
            )
            .group_by(Workspace.status)
        )
    ).all()
    active_tokens = int(
        (
            await session.execute(
                select(func.count(ApiToken.id)).where(ApiToken.revoked_at.is_(None))
            )
        ).scalar_one()
        or 0
    )
    audit_total = int(
        (await session.execute(select(func.count(AuditLog.id)))).scalar_one() or 0
    )
    spend_today = float(
        (
            await session.execute(
                select(func.coalesce(func.sum(ReviewRun.estimated_cost_usd), 0.0)).where(
                    ReviewRun.created_at >= day_start
                )
            )
        ).scalar_one()
        or 0.0
    )
    spend_month = float(
        (
            await session.execute(
                select(func.coalesce(func.sum(ReviewRun.estimated_cost_usd), 0.0)).where(
                    ReviewRun.created_at >= month_start
                )
            )
        ).scalar_one()
        or 0.0
    )
    inst = await session.get(InstanceConfig, "default")
    daily_limit = (
        inst.daily_budget_usd
        if inst is not None and inst.daily_budget_usd is not None
        else container.settings.daily_budget_usd
    )
    monthly_limit = (
        inst.monthly_budget_usd
        if inst is not None and inst.monthly_budget_usd is not None
        else container.settings.monthly_budget_usd
    )

    lines: list[str] = [
        "# HELP deepreviewer_build_info DeepReviewer build version metadata.",
        "# TYPE deepreviewer_build_info gauge",
        f'deepreviewer_build_info{{version="{_escape_label(DEEPRV_VERSION)}"}} 1',
        "# HELP deepreviewer_repositories_total Tracked repositories grouped by forge type.",
        "# TYPE deepreviewer_repositories_total gauge",
    ]
    for forge_type, cnt in repo_rows:
        ft = _escape_label(str(forge_type or "github"))
        lines.append(f'deepreviewer_repositories_total{{forge_type="{ft}"}} {int(cnt)}')

    lines.extend(
        [
            "# HELP deepreviewer_pull_requests_total Synced pull/merge requests grouped by state.",
            "# TYPE deepreviewer_pull_requests_total gauge",
        ]
    )
    for st, cnt in pr_rows:
        lines.append(
            f'deepreviewer_pull_requests_total{{state="{_escape_label(str(st or "unknown"))}"}} {int(cnt)}'
        )

    lines.extend(
        [
            "# HELP deepreviewer_review_runs_total Total AI review runs grouped by execution status.",
            "# TYPE deepreviewer_review_runs_total counter",
        ]
    )
    for st, cnt in run_status_rows:
        lines.append(
            f'deepreviewer_review_runs_total{{status="{_escape_label(str(st or "unknown"))}"}} {int(cnt)}'
        )

    lines.extend(
        [
            "# HELP deepreviewer_review_verdicts_total Completed review verdicts grouped by outcome.",
            "# TYPE deepreviewer_review_verdicts_total counter",
        ]
    )
    for vd, cnt in verdict_rows:
        lines.append(
            f'deepreviewer_review_verdicts_total{{verdict="{_escape_label(str(vd or "unknown"))}"}} {int(cnt)}'
        )

    lines.extend(
        [
            "# HELP deepreviewer_workspaces_active Active and suspended sandbox workspaces.",
            "# TYPE deepreviewer_workspaces_active gauge",
        ]
    )
    for st, cnt in ws_rows:
        lines.append(
            f'deepreviewer_workspaces_active{{status="{_escape_label(str(st or "unknown"))}"}} {int(cnt)}'
        )

    lines.extend(
        [
            "# HELP deepreviewer_api_tokens_active Active (non-revoked) personal API tokens.",
            "# TYPE deepreviewer_api_tokens_active gauge",
            f"deepreviewer_api_tokens_active {active_tokens}",
            "# HELP deepreviewer_audit_events_total Total recorded security audit events.",
            "# TYPE deepreviewer_audit_events_total counter",
            f"deepreviewer_audit_events_total {audit_total}",
            "# HELP deepreviewer_llm_spend_today_usd Estimated LLM API spend today (UTC) in USD.",
            "# TYPE deepreviewer_llm_spend_today_usd gauge",
            f"deepreviewer_llm_spend_today_usd {spend_today:.6f}",
            "# HELP deepreviewer_llm_spend_month_usd Estimated LLM API spend current month (UTC) in USD.",
            "# TYPE deepreviewer_llm_spend_month_usd gauge",
            f"deepreviewer_llm_spend_month_usd {spend_month:.6f}",
        ]
    )
    if daily_limit is not None:
        lines.extend(
            [
                "# HELP deepreviewer_budget_daily_limit_usd Configured daily LLM budget cap in USD.",
                "# TYPE deepreviewer_budget_daily_limit_usd gauge",
                f"deepreviewer_budget_daily_limit_usd {float(daily_limit):.6f}",
            ]
        )
    if monthly_limit is not None:
        lines.extend(
            [
                "# HELP deepreviewer_budget_monthly_limit_usd Configured monthly LLM budget cap in USD.",
                "# TYPE deepreviewer_budget_monthly_limit_usd gauge",
                f"deepreviewer_budget_monthly_limit_usd {float(monthly_limit):.6f}",
            ]
        )

    return Response(content="\n".join(lines) + "\n", media_type=PROMETHEUS_CONTENT_TYPE)
