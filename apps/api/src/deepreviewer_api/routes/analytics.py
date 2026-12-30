"""Maintainer Quality, False-Positive Signal & Cost Analytics API (zero extra DB tables)."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from reviewer_core.persistence import (
    FindingResolutionStatus,
    FindingStatus,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    User,
)
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    get_current_user,
    get_db_session,
    is_maintainer_or_admin_user,
)

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/summary")
async def get_analytics_summary(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    repository_id: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
) -> dict[str, Any]:
    """Return aggregated quality, false-positive, throughput, and cost metrics for Maintainers & Admins."""
    if not is_maintainer_or_admin_user(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only repository maintainers or admins can view quality and cost analytics.",
        )

    repos = list(
        (
            await session.execute(
                select(Repository).where(
                    or_(Repository.is_community_shared.is_(True), Repository.tenant_id == user.id)
                )
            )
        )
        .scalars()
        .all()
    )
    repo_map = {r.id: r for r in repos if (not repository_id or r.id == repository_id)}
    if not repo_map:
        return {
            "window_days": days,
            "repository_id": repository_id,
            "total_reviews": 0,
            "completed_reviews": 0,
            "failed_reviews": 0,
            "cancelled_reviews": 0,
            "avg_duration_seconds": 0.0,
            "total_cost_usd": 0.0,
            "avg_cost_per_review_usd": 0.0,
            "total_tokens": 0,
            "avg_cache_hit_rate": 0.0,
            "findings_summary": {
                "total": 0,
                "published": 0,
                "addressed": 0,
                "wont_fix": 0,
                "false_positive": 0,
                "open": 0,
                "human_manual": 0,
                "ai_generated": 0,
                "adoption_rate": 0.0,
                "false_positive_rate": 0.0,
            },
            "severity_counts": {"P0": 0, "P1": 0, "P2": 0},
            "verdict_counts": {},
            "daily_series": [],
            "rule_leaderboard": [],
            "by_repository": [],
        }

    cutoff = datetime.now(UTC) - timedelta(days=days)
    runs = list(
        (
            await session.execute(
                select(ReviewRun)
                .where(
                    ReviewRun.repository_id.in_(list(repo_map.keys())),
                    ReviewRun.created_at >= cutoff,
                )
                .order_by(ReviewRun.created_at.asc())
            )
        )
        .scalars()
        .all()
    )

    run_ids = [r.id for r in runs]
    findings: list[ReviewFinding] = []
    if run_ids:
        findings = list(
            (
                await session.execute(
                    select(ReviewFinding).where(ReviewFinding.review_run_id.in_(run_ids))
                )
            )
            .scalars()
            .all()
        )

    run_by_id = {r.id: r for r in runs}

    total_reviews = len(runs)
    completed_reviews = 0
    failed_reviews = 0
    cancelled_reviews = 0
    durations: list[float] = []
    total_cost_usd = 0.0
    total_tokens = 0
    cache_rates: list[float] = []
    verdict_counts: dict[str, int] = defaultdict(int)

    # Pre-seed daily buckets for smooth continuous chart x-axis (up to 30 days shown or `days`)
    today = datetime.now(UTC).date()
    chart_days = min(days, 30)
    daily_map: dict[str, dict[str, Any]] = {}
    for offset in range(chart_days - 1, -1, -1):
        d_str = (today - timedelta(days=offset)).isoformat()
        daily_map[d_str] = {"date": d_str, "reviews": 0, "cost_usd": 0.0, "findings": 0}

    repo_stats: dict[str, dict[str, Any]] = {
        rid: {
            "repository_id": rid,
            "full_name": repo.full_name,
            "reviews": 0,
            "cost_usd": 0.0,
            "findings": 0,
            "false_positives": 0,
        }
        for rid, repo in repo_map.items()
    }

    for r in runs:
        if r.status == ReviewStatus.COMPLETED.value:
            completed_reviews += 1
        elif r.status == ReviewStatus.FAILED.value:
            failed_reviews += 1
        elif r.status == ReviewStatus.CANCELLED.value:
            cancelled_reviews += 1

        if r.started_at and r.completed_at:
            s_ts = r.started_at if r.started_at.tzinfo else r.started_at.replace(tzinfo=UTC)
            e_ts = r.completed_at if r.completed_at.tzinfo else r.completed_at.replace(tzinfo=UTC)
            delta = (e_ts - s_ts).total_seconds()
            if 0 <= delta <= 7200:
                durations.append(delta)

        usage = r.token_usage_json if isinstance(r.token_usage_json, dict) else {}
        run_cost = float(r.estimated_cost_usd or usage.get("estimated_cost_usd") or 0.0)
        run_tokens = int(usage.get("total_tokens") or 0)
        total_cost_usd += run_cost
        total_tokens += run_tokens
        if run_tokens > 0 and isinstance(usage.get("cache_hit_rate"), (int, float)):
            cache_rates.append(float(usage["cache_hit_rate"]))

        if r.merge_verdict:
            verdict_counts[r.merge_verdict] += 1

        created_day = (
            (r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=UTC))
            .date()
            .isoformat()
        )
        if created_day in daily_map:
            daily_map[created_day]["reviews"] += 1
            daily_map[created_day]["cost_usd"] += run_cost

        if r.repository_id in repo_stats:
            repo_stats[r.repository_id]["reviews"] += 1
            repo_stats[r.repository_id]["cost_usd"] += run_cost

    # Findings aggregation
    sev_counts = {"P0": 0, "P1": 0, "P2": 0}
    published_cnt = 0
    addressed_cnt = 0
    wont_fix_cnt = 0
    fp_cnt = 0
    open_cnt = 0
    human_cnt = 0
    ai_cnt = 0
    rule_map: dict[str, dict[str, Any]] = {}

    for f in findings:
        if f.severity in sev_counts:
            sev_counts[f.severity] += 1

        is_pub = f.status == FindingStatus.PUBLISHED.value
        res_st = f.resolution_status or FindingResolutionStatus.OPEN.value
        is_fp = (
            f.status == FindingStatus.FALSE_POSITIVE.value
            or res_st == FindingResolutionStatus.FALSE_POSITIVE.value
        )
        is_addr = res_st == FindingResolutionStatus.ADDRESSED.value
        is_wf = res_st == FindingResolutionStatus.WONT_FIX.value

        if is_pub:
            published_cnt += 1
        if is_fp:
            fp_cnt += 1
        elif is_addr:
            addressed_cnt += 1
        elif is_wf:
            wont_fix_cnt += 1
        else:
            open_cnt += 1

        if f.rule_id == "HUMAN-REVIEW" or (f.source_agent or "").startswith("human:"):
            human_cnt += 1
        else:
            ai_cnt += 1

        parent_run = run_by_id.get(f.review_run_id)
        if parent_run is not None:
            rday = (
                (
                    parent_run.created_at
                    if parent_run.created_at.tzinfo
                    else parent_run.created_at.replace(tzinfo=UTC)
                )
                .date()
                .isoformat()
            )
            if rday in daily_map:
                daily_map[rday]["findings"] += 1
            if parent_run.repository_id in repo_stats:
                repo_stats[parent_run.repository_id]["findings"] += 1
                if is_fp:
                    repo_stats[parent_run.repository_id]["false_positives"] += 1

        rk = (f.rule_id or "GENERAL").strip()
        if rk not in rule_map:
            rule_map[rk] = {
                "rule_id": rk,
                "category": f.category or "code_review",
                "total": 0,
                "published": 0,
                "addressed": 0,
                "false_positive": 0,
            }
        rule_map[rk]["total"] += 1
        if is_pub:
            rule_map[rk]["published"] += 1
        if is_addr:
            rule_map[rk]["addressed"] += 1
        if is_fp:
            rule_map[rk]["false_positive"] += 1

    total_findings = len(findings)
    actionable_cnt = len(
        [
            f
            for f in findings
            if f.status == FindingStatus.PUBLISHED.value
            or f.resolution_status == FindingResolutionStatus.ADDRESSED.value
        ]
    )
    adoption_rate = round(actionable_cnt / total_findings, 4) if total_findings else 0.0
    fp_rate = round(fp_cnt / total_findings, 4) if total_findings else 0.0

    rule_leaderboard = sorted(
        [
            {
                **row,
                "fp_rate": round(row["false_positive"] / row["total"], 4)
                if row["total"]
                else 0.0,
            }
            for row in rule_map.values()
        ],
        key=lambda x: (-x["total"], x["rule_id"]),
    )[:15]

    by_repo_out = sorted(
        [
            {
                "repository_id": rs["repository_id"],
                "full_name": rs["full_name"],
                "reviews": rs["reviews"],
                "cost_usd": round(rs["cost_usd"], 4),
                "findings": rs["findings"],
                "false_positive_rate": round(rs["false_positives"] / rs["findings"], 4)
                if rs["findings"]
                else 0.0,
            }
            for rs in repo_stats.values()
        ],
        key=lambda x: (-x["reviews"], x["full_name"]),
    )

    daily_series = [
        {
            "date": item["date"],
            "reviews": item["reviews"],
            "cost_usd": round(item["cost_usd"], 4),
            "findings": item["findings"],
        }
        for item in daily_map.values()
    ]

    return {
        "window_days": days,
        "repository_id": repository_id,
        "total_reviews": total_reviews,
        "completed_reviews": completed_reviews,
        "failed_reviews": failed_reviews,
        "cancelled_reviews": cancelled_reviews,
        "avg_duration_seconds": round(sum(durations) / len(durations), 1)
        if durations
        else 0.0,
        "total_cost_usd": round(total_cost_usd, 4),
        "avg_cost_per_review_usd": round(total_cost_usd / total_reviews, 4)
        if total_reviews
        else 0.0,
        "total_tokens": total_tokens,
        "avg_cache_hit_rate": round(sum(cache_rates) / len(cache_rates), 4)
        if cache_rates
        else 0.0,
        "findings_summary": {
            "total": total_findings,
            "published": published_cnt,
            "addressed": addressed_cnt,
            "wont_fix": wont_fix_cnt,
            "false_positive": fp_cnt,
            "open": open_cnt,
            "human_manual": human_cnt,
            "ai_generated": ai_cnt,
            "adoption_rate": adoption_rate,
            "false_positive_rate": fp_rate,
        },
        "severity_counts": sev_counts,
        "verdict_counts": dict(verdict_counts),
        "daily_series": daily_series,
        "rule_leaderboard": rule_leaderboard,
        "by_repository": by_repo_out,
    }
