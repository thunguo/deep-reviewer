"""Dedicated v4.0 Pull Request routes for Round-over-Round Verification Acceptance & Agentic Copilot."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from reviewer_core.persistence import (
    FindingResolutionStatus,
    PullRequestRecord,
    Repository,
    ReviewFinding,
    ReviewRun,
    User,
    record_audit_event,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    can_access_pr_for_user,
    can_view_repository,
    get_current_user,
    get_db_session,
)
from deepreviewer_api.schemas.api import AcceptVerificationsRequest

router = APIRouter(prefix="/api/prs", tags=["pull-requests-v4"])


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


@router.post("/{pr_id}/verifications/accept")
async def accept_verified_fixed_findings(
    pr_id: str,
    req: AcceptVerificationsRequest,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Human-confirmed batch transition of verified-fixed prior findings to `ADDRESSED`."""
    pr, repo = await _load_authorized_pr(pr_id, user, session)

    runs = list(
        (
            await session.execute(
                select(ReviewRun)
                .where(
                    ReviewRun.repository_id == repo.id,
                    ReviewRun.pr_number == pr.pr_number,
                )
                .order_by(ReviewRun.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    run_ids = {r.id for r in runs}
    if not run_ids:
        raise HTTPException(status_code=404, detail="No review runs found for this PR")

    target_ids = list(dict.fromkeys(fid.strip() for fid in req.finding_ids if fid.strip()))
    if not target_ids:
        raise HTTPException(status_code=400, detail="finding_ids cannot be empty")

    findings = list(
        (
            await session.execute(
                select(ReviewFinding).where(
                    ReviewFinding.id.in_(target_ids),
                    ReviewFinding.review_run_id.in_(run_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    if not findings:
        raise HTTPException(status_code=404, detail="No matching findings found on this PR")

    now = datetime.now(UTC)
    note_text = req.note.strip() or "Confirmed fixed via Round-over-Round verification."
    accepted_ids: list[str] = []
    for f in findings:
        f.resolution_status = FindingResolutionStatus.ADDRESSED.value
        f.resolution_note = note_text
        f.resolved_by_login = user.github_login
        f.resolved_at = now
        accepted_ids.append(f.id)

    # Sync `prior_resolution_status` inside the active review run's `prior_verifications_json`
    active_run = (
        next((r for r in runs if r.id == req.run_id), runs[0])
        if req.run_id
        else runs[0]
    )
    accepted_set = set(accepted_ids)
    updated_matrix: list[dict[str, Any]] = []
    for item in active_run.prior_verifications_json or []:
        if isinstance(item, dict):
            row = dict(item)
            if str(row.get("prior_finding_id") or "") in accepted_set:
                row["prior_resolution_status"] = FindingResolutionStatus.ADDRESSED.value
            updated_matrix.append(row)
    active_run.prior_verifications_json = updated_matrix

    await record_audit_event(
        session,
        actor=user,
        action="verifications_accept_batch",
        resource_type="pull_request",
        resource_id=pr.id,
        summary=f"Accepted {len(accepted_ids)} verified-fixed prior finding(s) as ADDRESSED on {repo.full_name}#{pr.pr_number}",
        metadata={
            "pr_number": pr.pr_number,
            "run_id": active_run.id,
            "accepted_finding_ids": accepted_ids,
        },
        ip_address=request.client.host if request.client else None,
    )
    await session.flush()

    return {
        "ok": True,
        "accepted_count": len(accepted_ids),
        "accepted_finding_ids": accepted_ids,
        "prior_verifications": updated_matrix,
    }
