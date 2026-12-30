"""Conflict resolution (`git apply` patch publisher under user's own GitHub identity) and Maintainer Daily Patrol routes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from reviewer_core.github_gateway import (
    PullRequestSnapshot,
    fetch_public_or_authed_open_pulls,
    format_conflict_comment_markdown,
)
from reviewer_core.persistence import (
    ConflictResolution,
    PatrolReport,
    PullRequestRecord,
    Repository,
    ReviewRun,
    User,
)
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    can_access_pr_for_user,
    can_view_repository,
    get_container,
    get_current_user,
    get_db_session,
    get_optional_github_gateway,
    get_user_own_decrypted_github_token,
    require_interactive_human_session,
    require_maintainer_or_admin,
    resolve_user_own_github_repo_permission,
)
from deepreviewer_api.publish_arbiter import PUBLISH_ARBITER
from deepreviewer_api.schemas.api import ConflictPublishRequest

router = APIRouter(prefix="/api", tags=["conflicts-and-patrol"])


@router.get("/conflicts")
async def list_conflicts(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    repos = list(
        (
            await session.execute(
                select(Repository).where(
                    or_(Repository.tenant_id == user.id, Repository.is_community_shared.is_(True))
                )
            )
        )
        .scalars()
        .all()
    )
    repo_map = {r.id: r for r in repos}
    if not repo_map:
        return {"conflicts": []}

    rows = (
        await session.execute(
            select(ConflictResolution).order_by(ConflictResolution.created_at.desc()).limit(50)
        )
    ).scalars().all()
    items = []
    for c in rows:
        run = await session.get(ReviewRun, c.review_run_id) if c.review_run_id else None
        repo_id = (run.repository_id if run else None) or c.repository_id
        repo = repo_map.get(repo_id) if repo_id else None
        if repo is None:
            continue
        author_login = run.pr_author if run else ""
        if not author_login:
            pr_rec = (
                await session.execute(
                    select(PullRequestRecord).where(
                        PullRequestRecord.repository_id == repo.id,
                        PullRequestRecord.pr_number == c.pr_number,
                    )
                )
            ).scalar_one_or_none()
            author_login = pr_rec.author_login if pr_rec else ""
        if not can_access_pr_for_user(user, repo, author_login):
            continue
        items.append(
            {
                "id": c.id,
                "review_run_id": c.review_run_id,
                "workspace_id": c.workspace_id,
                "repository_full_name": repo.full_name,
                "pr_number": c.pr_number,
                "base_branch": run.base_branch if run else repo.default_branch,
                "base_sha": c.base_sha,
                "head_sha": c.head_sha,
                "conflicted_files": c.conflicted_files_json or [],
                "git_apply_patch": c.git_apply_patch,
                "resolution_guide_markdown": c.resolution_guide_markdown,
                "verification_status": c.verification_status,
                "verification_log": c.verification_log,
                "published_by_login": c.published_by_login,
                "published_comment_id": c.published_comment_id,
                "published_at": c.published_at.isoformat() if c.published_at else None,
                "pushed_commit_sha": c.pushed_commit_sha,
                "pushed_by_login": c.pushed_by_login,
                "pushed_at": c.pushed_at.isoformat() if c.pushed_at else None,
                "created_at": c.created_at.isoformat(),
            }
        )
    return {"conflicts": items}


@router.post("/conflicts/{conflict_id}/publish")
async def publish_conflict_patch(
    conflict_id: str,
    req: ConflictPublishRequest,
    user: Annotated[User, Depends(require_interactive_human_session)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    conflict = await session.get(ConflictResolution, conflict_id)
    if conflict is None:
        raise HTTPException(status_code=404, detail="Conflict resolution not found")
    run = await session.get(ReviewRun, conflict.review_run_id) if conflict.review_run_id else None
    repo_id = (run.repository_id if run else None) or conflict.repository_id
    repo = await session.get(Repository, repo_id) if repo_id else None
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    pr_author = run.pr_author if run else ""
    if not pr_author:
        pr_rec = (
            await session.execute(
                select(PullRequestRecord).where(
                    PullRequestRecord.repository_id == repo.id,
                    PullRequestRecord.pr_number == conflict.pr_number,
                )
            )
        ).scalar_one_or_none()
        pr_author = pr_rec.author_login if pr_rec else ""
    if not can_access_pr_for_user(user, repo, pr_author):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权向他人 PR 发布补丁。")

    base_branch = (run.base_branch if run else None) or repo.default_branch
    comment_md = format_conflict_comment_markdown(
        pr_number=conflict.pr_number,
        base_branch=base_branch,
        conflicted_files=conflict.conflicted_files_json or [],
        git_apply_patch=conflict.git_apply_patch,
        resolution_guide_markdown=conflict.resolution_guide_markdown,
        verification_status=conflict.verification_status,
        verification_log=conflict.verification_log,
    )

    user_perm = await resolve_user_own_github_repo_permission(user, repo, container, session)
    async with PUBLISH_ARBITER.hold(
        f"conflict-publish:{conflict.id}",
        github_repo_perm=user_perm,
        platform_role=user.role,
    ):
        locked_conflict = (
            await session.execute(
                select(ConflictResolution)
                .where(ConflictResolution.id == conflict_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if locked_conflict is None:
            raise HTTPException(status_code=404, detail="Conflict resolution not found")
        if not req.dry_run and locked_conflict.published_at is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"该冲突补丁已由 @{locked_conflict.published_by_login or user.github_login} 发布至 GitHub，无需重复提交。",
            )

        mode = f"authenticated_as_@{user.github_login}"
        comment_id: int | None = None
        gw = await get_optional_github_gateway(user, container, session, prefer_pat=True)
        if not req.dry_run and gw is not None:
            async with gw:
                resp = await gw.publish_issue_comment(
                    repo.owner, repo.name, locked_conflict.pr_number, comment_md
                )
                comment_id = resp.get("id")
                mode = f"github_live_as_@{user.github_login}"

        if not req.dry_run:
            locked_conflict.published_by_login = user.github_login
            locked_conflict.published_at = datetime.now(UTC)
            if comment_id:
                locked_conflict.published_comment_id = comment_id
            await session.commit()

        return {
            "ok": True,
            "mode": mode,
            "acted_as_github_login": user.github_login,
            "comment_id": comment_id,
            "comment_markdown": comment_md,
            "merge_blocked": True,
        }


@router.get("/patrol/reports")
async def list_patrol_reports(
    user: Annotated[User, Depends(require_maintainer_or_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    repos = list(
        (
            await session.execute(
                select(Repository).where(
                    or_(Repository.tenant_id == user.id, Repository.is_community_shared.is_(True))
                )
            )
        )
        .scalars()
        .all()
    )
    repo_map = {r.id: r for r in repos}
    if not repo_map:
        return {"reports": []}

    rows = (
        await session.execute(
            select(PatrolReport)
            .where(PatrolReport.repository_id.in_(list(repo_map.keys())))
            .order_by(PatrolReport.created_at.desc())
            .limit(30)
        )
    ).scalars().all()
    items = []
    for r in rows:
        repo = repo_map.get(r.repository_id)
        items.append(
            {
                "id": r.id,
                "repository_id": r.repository_id,
                "repository_full_name": repo.full_name if repo else "",
                "patrol_date": r.patrol_date,
                "total_open_prs": r.total_open_prs,
                "conflicted_prs_count": r.conflicted_prs_count,
                "ci_failing_prs_count": r.ci_failing_prs_count,
                "missing_release_note_count": r.missing_release_note_count,
                "summary_markdown": r.summary_markdown,
                "items": r.items_json or [],
                "created_at": r.created_at.isoformat(),
            }
        )
    return {"reports": items}


@router.post("/patrol/run/{repo_id}")
async def run_patrol_now(
    repo_id: str,
    user: Annotated[User, Depends(require_maintainer_or_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    repo = await session.get(Repository, repo_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")

    gw = await get_optional_github_gateway(user, container, session)
    if gw is not None:
        async with gw:
            report = await container.patrol_service.run_patrol_for_repo(
                session, repository=repo, github_gateway=gw
            )
    else:
        user_token = await get_user_own_decrypted_github_token(user, container, session)
        try:
            live_pulls = await fetch_public_or_authed_open_pulls(
                repo.owner,
                repo.name,
                access_token=user_token,
                per_page=100,
                max_pages=10,
                request_timeout=12.0,
            )
        except Exception:
            live_pulls = []

        for snap in live_pulls:
            existing = (
                await session.execute(
                    select(PullRequestRecord).where(
                        PullRequestRecord.repository_id == repo.id,
                        PullRequestRecord.pr_number == snap.number,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    PullRequestRecord(
                        repository_id=repo.id,
                        pr_number=snap.number,
                        title=snap.title,
                        body=snap.body,
                        author_login=snap.author,
                        author_avatar_url=snap.author_avatar_url,
                        state="merged" if snap.merged else snap.state,
                        draft=snap.draft,
                        html_url=snap.html_url,
                        base_branch=snap.base_branch,
                        base_sha=snap.base_sha,
                        head_branch=snap.head_branch,
                        head_sha=snap.head_sha,
                        has_conflict=(snap.mergeable is False or snap.mergeable_state == "dirty"),
                        ci_status="pending",
                        labels_json=snap.labels,
                        github_updated_at=snap.updated_at,
                    )
                )
        await session.flush()

        open_db_prs = list(
            (
                await session.execute(
                    select(PullRequestRecord)
                    .where(
                        PullRequestRecord.repository_id == repo.id,
                        PullRequestRecord.state == "open",
                    )
                    .order_by(PullRequestRecord.pr_number.desc())
                )
            )
            .scalars()
            .all()
        )
        db_snapshots = [
            PullRequestSnapshot(
                number=p.pr_number,
                title=p.title,
                body=p.body,
                author=p.author_login,
                html_url=p.html_url,
                state=p.state,
                merged=False,
                draft=p.draft,
                base_branch=p.base_branch,
                base_sha=p.base_sha,
                head_branch=p.head_branch,
                head_sha=p.head_sha,
                mergeable=not p.has_conflict,
                mergeable_state="dirty" if p.has_conflict else "clean",
                labels=p.labels_json or [],
                updated_at=p.github_updated_at or p.updated_at.isoformat(),
                ci_status_hint=p.ci_status,
            )
            for p in open_db_prs
        ]
        report = await container.patrol_service.run_patrol_for_repo(
            session, repository=repo, mock_prs=db_snapshots
        )

    return {
        "report": {
            "id": report.id,
            "repository_id": repo.id,
            "repository_full_name": repo.full_name,
            "patrol_date": report.patrol_date,
            "total_open_prs": report.total_open_prs,
            "conflicted_prs_count": report.conflicted_prs_count,
            "ci_failing_prs_count": report.ci_failing_prs_count,
            "missing_release_note_count": report.missing_release_note_count,
            "summary_markdown": report.summary_markdown,
            "items": report.items_json or [],
        }
    }
