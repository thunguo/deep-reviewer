"""Dedicated v5.0 Pull Request routes for Engineering Context Intelligence (Linked Issues, CODEOWNERS, Git Hotspots & SARIF 2.1.0 Ingestion)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from reviewer_core.agent.context_intelligence import (
    compute_git_hotspots,
    evaluate_issue_compliance,
    external_alerts_to_finding_items,
    fetch_github_check_run_annotations,
    fetch_linked_issues,
    match_codeowners_for_paths,
    parse_sarif_2_1_0_alerts,
    user_matches_codeowners,
)
from reviewer_core.agent.finding_dedup import dedup_static_and_llm_findings
from reviewer_core.agent.schemas import FindingItem
from reviewer_core.forge.dispatch import is_gitlab_repo, resolve_repo_api_base
from reviewer_core.github_gateway import parse_unified_diff
from reviewer_core.persistence import (
    FindingResolutionStatus,
    FindingStatus,
    PullRequestRecord,
    Repository,
    ReviewFinding,
    ReviewRun,
    User,
    Workspace,
    WorkspaceStatus,
    record_audit_event,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    can_access_pr_for_user,
    can_view_repository,
    get_container,
    get_current_user,
    get_db_session,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/prs", tags=["pull-requests-context"])


class SarifIngestRequest(BaseModel):
    sarif: dict[str, Any] = Field(..., description="OASIS SARIF 2.1.0 JSON log payload")
    tool_name: str | None = Field(default=None, max_length=80)
    replace_tool_alerts: bool = True


async def _load_authorized_pr(
    pr_id: str,
    user: User,
    session: AsyncSession,
) -> tuple[PullRequestRecord, Repository]:
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this Pull Request.",
        )
    return pr, repo


@router.get("/{pr_id}/context")
async def get_pr_context_signals(
    pr_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Return structured Engineering Context Signals for a PR (Linked Issues, Compliance, CODEOWNERS, Git Hotspots, External Alerts)."""
    pr, repo = await _load_authorized_pr(pr_id, user, session)
    latest_run = (
        await session.execute(
            select(ReviewRun)
            .where(
                ReviewRun.repository_id == repo.id,
                ReviewRun.pr_number == pr.pr_number,
            )
            .order_by(ReviewRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    codeowners = list(pr.codeowners_json or [])
    return {
        "ok": True,
        "pr_id": pr.id,
        "pr_number": pr.pr_number,
        "repository_full_name": repo.full_name,
        "linked_issues": list(pr.linked_issues_json or []),
        "issue_compliance": list(latest_run.issue_compliance_json or []) if latest_run else [],
        "codeowners": codeowners,
        "owned_by_viewer": user_matches_codeowners(codeowners, user.github_login),
        "git_hotspots": list(pr.git_hotspots_json or []),
        "external_alerts": list(pr.external_alerts_json or []),
        "context_signals": dict(latest_run.context_signals_json or {}) if latest_run else {},
    }


@router.post("/{pr_id}/external-alerts/sarif")
async def ingest_pr_sarif_alerts(
    pr_id: str,
    req: SarifIngestRequest,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Ingest external CI/SAST OASIS SARIF 2.1.0 alerts into the PR unified triage surface (works with user session or `drv_...` API Token)."""
    pr, repo = await _load_authorized_pr(pr_id, user, session)

    try:
        parsed_alerts = parse_sarif_2_1_0_alerts(
            req.sarif, default_tool=(req.tool_name or "sarif")
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    existing_alerts = list(pr.external_alerts_json or [])
    incoming_sources = {str(a.get("source_agent") or "") for a in parsed_alerts}
    if req.replace_tool_alerts and incoming_sources:
        kept_alerts = [
            a
            for a in existing_alerts
            if isinstance(a, dict) and str(a.get("source_agent") or "") not in incoming_sources
        ]
    else:
        kept_alerts = existing_alerts

    merged_alerts = (kept_alerts + parsed_alerts)[:60]
    pr.external_alerts_json = merged_alerts

    # Materialize deduplicated external findings onto the latest ReviewRun if one exists
    materialized_count = 0
    latest_run = (
        await session.execute(
            select(ReviewRun)
            .where(
                ReviewRun.repository_id == repo.id,
                ReviewRun.pr_number == pr.pr_number,
            )
            .order_by(ReviewRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if latest_run is not None and parsed_alerts:
        current_findings = list(
            (
                await session.execute(
                    select(ReviewFinding).where(ReviewFinding.review_run_id == latest_run.id)
                )
            )
            .scalars()
            .all()
        )
        if req.replace_tool_alerts and incoming_sources:
            kept_rows = []
            for f in current_findings:
                if f.source_agent in incoming_sources and f.status == FindingStatus.PENDING.value:
                    await session.delete(f)
                else:
                    kept_rows.append(f)
            current_findings = kept_rows
            await session.flush()

        candidate_items = external_alerts_to_finding_items(parsed_alerts)
        deduped_all, _ = dedup_static_and_llm_findings(current_findings, candidate_items)
        new_items = [x for x in deduped_all if isinstance(x, FindingItem)]
        for item in new_items:
            session.add(
                ReviewFinding(
                    review_run_id=latest_run.id,
                    tenant_id=repo.tenant_id,
                    rule_id=item.rule_id,
                    severity=item.severity,
                    category=item.category,
                    title=item.title,
                    body_markdown=item.body_markdown,
                    file_path=item.file_path,
                    line_start=item.line_start,
                    line_end=item.line_end,
                    side="RIGHT",
                    source_agent=item.source_agent,
                    status=FindingStatus.PENDING.value,
                    resolution_status=FindingResolutionStatus.OPEN.value,
                )
            )
            materialized_count += 1

    await record_audit_event(
        session,
        actor=user,
        action="pr_ingest_sarif",
        resource_type="pull_request",
        resource_id=pr.id,
        summary=f"Ingested {len(parsed_alerts)} SARIF alert(s) on {repo.full_name}#{pr.pr_number}",
        metadata={
            "pr_number": pr.pr_number,
            "ingested_count": len(parsed_alerts),
            "materialized_findings": materialized_count,
            "tools": sorted(incoming_sources),
        },
        ip_address=request.client.host if request.client else None,
    )
    await session.flush()

    return {
        "ok": True,
        "ingested_count": len(parsed_alerts),
        "materialized_findings": materialized_count,
        "external_alerts": merged_alerts,
    }


@router.post("/{pr_id}/context/refresh")
async def refresh_pr_context_signals(
    pr_id: str,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Re-scan CODEOWNERS, Git 90d Hotspots, Linked Issues, and Check Run Annotations for a PR."""
    pr, repo = await _load_authorized_pr(pr_id, user, session)
    ws = (
        await session.execute(
            select(Workspace)
            .where(
                Workspace.repository_id == repo.id,
                Workspace.pr_number == pr.pr_number,
                Workspace.status != WorkspaceStatus.DESTROYED.value,
            )
            .order_by(Workspace.updated_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    wt_path = Path(ws.worktree_path) if (ws and ws.worktree_path) else None
    if wt_path is not None and not wt_path.exists():  # noqa: ASYNC240
        wt_path = None

    latest_run = (
        await session.execute(
            select(ReviewRun)
            .where(
                ReviewRun.repository_id == repo.id,
                ReviewRun.pr_number == pr.pr_number,
            )
            .order_by(ReviewRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    diff_src = (latest_run.raw_diff if latest_run else "") or pr.raw_diff_cache or ""
    changed_paths = [pf.path for pf in parse_unified_diff(diff_src) if pf.path]

    codeowners = match_codeowners_for_paths(changed_paths=changed_paths, worktree_path=wt_path)
    hotspots = compute_git_hotspots(worktree_path=wt_path, changed_paths=changed_paths)

    repo_api_base = resolve_repo_api_base(
        repo, default_github_api_base=container.settings.forge_api_base_url
    )
    linked_issues = await fetch_linked_issues(
        pr_title=pr.title,
        pr_body=pr.body,
        repo_full_name=repo.full_name,
        forge_type=repo.forge_type or "github",
        api_base_url=repo_api_base,
        ca_bundle=container.settings.forge_ca_bundle or None,
    )
    if linked_issues:
        pr.linked_issues_json = linked_issues
    if codeowners:
        pr.codeowners_json = codeowners
    if hotspots:
        pr.git_hotspots_json = hotspots

    if not is_gitlab_repo(repo) and pr.ci_summary_json:
        ann_alerts = await fetch_github_check_run_annotations(
            owner=repo.owner,
            repo=repo.name,
            ci_summary=pr.ci_summary_json,
            api_base_url=repo_api_base,
            ca_bundle=container.settings.forge_ca_bundle or None,
        )
        if ann_alerts:
            existing = list(pr.external_alerts_json or [])
            seen = {
                (a.get("source_agent"), a.get("file_path"), a.get("line_start"), a.get("rule_id"))
                for a in existing
                if isinstance(a, dict)
            }
            for a in ann_alerts:
                k = (a.get("source_agent"), a.get("file_path"), a.get("line_start"), a.get("rule_id"))
                if k not in seen:
                    existing.append(a)
                    seen.add(k)
            pr.external_alerts_json = existing[:60]

    checklist: list[dict[str, Any]] = []
    if latest_run is not None and (pr.linked_issues_json or []):
        checklist, _ = await evaluate_issue_compliance(
            linked_issues=pr.linked_issues_json,
            pr_title=pr.title,
            raw_diff=diff_src,
            changed_paths=changed_paths,
            review_language=latest_run.review_language_used or "en",
        )
        latest_run.issue_compliance_json = checklist

    await session.flush()
    return {
        "ok": True,
        "linked_issues": list(pr.linked_issues_json or []),
        "issue_compliance": checklist,
        "codeowners": list(pr.codeowners_json or []),
        "owned_by_viewer": user_matches_codeowners(pr.codeowners_json, user.github_login),
        "git_hotspots": list(pr.git_hotspots_json or []),
        "external_alerts": list(pr.external_alerts_json or []),
    }
