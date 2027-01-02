"""PR Review execution, RBAC & multi-tenant access enforcement, per-user GitHub publish, feedback learning, and SSE stream."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from reviewer_core.agent import check_contributor_daily_quota
from reviewer_core.agent.finding_dedup import finding_overlaps_github_thread
from reviewer_core.agent.language import resolve_review_language
from reviewer_core.agent.report_export import (
    build_export_filename,
    render_review_json_payload,
    render_review_markdown,
    render_review_sarif_payload,
)
from reviewer_core.forge import (
    derive_forge_web_base,
    normalize_commit_status_mode,
    report_commit_status_best_effort,
    resolve_commit_status_from_publish,
)
from reviewer_core.github_gateway import parse_unified_diff
from reviewer_core.persistence import (
    ConflictResolution,
    FindingResolutionStatus,
    FindingStatus,
    InstanceConfig,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    TenantSetting,
    TraceEvent,
    User,
    Workspace,
    WorkspaceStatus,
    record_audit_event,
)
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from deepreviewer_api.active_reviews import cancel_review_task
from deepreviewer_api.deps import (
    AppContainer,
    can_access_pr_for_user,
    can_view_repository,
    get_container,
    get_current_user,
    get_db_session,
    get_optional_github_gateway,
    is_maintainer_or_admin_user,
    require_interactive_human_session,
    resolve_user_own_github_repo_permission,
)
from deepreviewer_api.publish_arbiter import PUBLISH_ARBITER
from deepreviewer_api.rate_limit import enforce_llm_rate_limit
from deepreviewer_api.schemas.api import (
    FindingFeedbackRequest,
    PublishReviewRequest,
    TriggerReviewRequest,
)
from reviewer_core import __version__ as DEEPRV_VERSION

router = APIRouter(prefix="/api/reviews", tags=["reviews"])


def _serialize_workspace(ws: Workspace | None) -> dict[str, Any] | None:
    if ws is None:
        return None
    remaining_seconds: int | None = None
    if ws.expires_at is not None:
        exp = ws.expires_at if ws.expires_at.tzinfo else ws.expires_at.replace(tzinfo=UTC)
        remaining_seconds = max(0, int((exp - datetime.now(UTC)).total_seconds()))
    return {
        "id": ws.id,
        "repository_id": ws.repository_id,
        "pr_number": ws.pr_number,
        "base_branch": ws.base_branch,
        "base_sha": ws.base_sha,
        "head_sha": ws.head_sha,
        "status": ws.status,
        "driver": ws.driver,
        "has_conflict": ws.has_conflict,
        "conflict_files": ws.conflict_files_json or [],
        "suspended_at": ws.suspended_at.isoformat() if ws.suspended_at else None,
        "expires_at": ws.expires_at.isoformat() if ws.expires_at else None,
        "remaining_ttl_seconds": remaining_seconds,
        "destroyed_at": ws.destroyed_at.isoformat() if ws.destroyed_at else None,
        "destroy_reason": ws.destroy_reason,
        "reactivation_count": ws.reactivation_count,
    }


def _serialize_finding(
    f: ReviewFinding,
    *,
    review_threads: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    has_existing_thread = finding_overlaps_github_thread(
        file_path=f.file_path,
        line_start=f.line_start,
        line_end=f.line_end,
        title=f.title,
        body_markdown=f.body_markdown,
        review_threads=review_threads,
    )
    return {
        "id": f.id,
        "rule_id": f.rule_id,
        "severity": f.severity,
        "category": f.category,
        "title": f.title,
        "body_markdown": f.body_markdown,
        "file_path": f.file_path,
        "line_start": f.line_start,
        "line_end": f.line_end,
        "side": f.side,
        "suggested_code": f.suggested_code,
        "suggestion_verified": bool(getattr(f, "suggestion_verified", False)),
        "suggestion_verified_patch_id": getattr(f, "suggestion_verified_patch_id", None),
        "suggestion_verification_summary": getattr(f, "suggestion_verification_summary", None),
        "evidence": f.evidence,
        "source_agent": f.source_agent,
        "status": f.status,
        "resolution_status": f.resolution_status or FindingResolutionStatus.OPEN.value,
        "resolution_note": f.resolution_note,
        "resolved_by_login": f.resolved_by_login,
        "resolved_at": f.resolved_at.isoformat() if f.resolved_at else None,
        "published_by_login": f.published_by_login,
        "github_comment_id": f.github_comment_id,
        "published_at": f.published_at.isoformat() if f.published_at else None,
        "has_existing_github_thread": has_existing_thread,
    }


def _serialize_run_summary(
    run: ReviewRun, repo: Repository | None = None, ws: Workspace | None = None
) -> dict[str, Any]:
    return {
        "id": run.id,
        "repository_id": run.repository_id,
        "repository_full_name": repo.full_name if repo else "",
        "pack_id": repo.pack_id if repo else "generic",
        "workspace_id": run.workspace_id,
        "workspace": _serialize_workspace(ws),
        "triggered_by_login": run.triggered_by_login,
        "pr_number": run.pr_number,
        "pr_title": run.pr_title,
        "pr_author": run.pr_author,
        "pr_url": run.pr_url,
        "base_branch": run.base_branch,
        "base_sha": run.base_sha,
        "head_sha": run.head_sha,
        "trigger_source": run.trigger_source,
        "status": run.status,
        "merge_verdict": run.merge_verdict,
        "sandbox_mode_used": run.sandbox_mode_used,
        "review_language_used": run.review_language_used,
        "estimated_cost_usd": run.estimated_cost_usd,
        "scorecard": run.scorecard_json or {},
        "token_usage": run.token_usage_json or {},
        "ci_summary": run.ci_summary_json or {},
        "published_review_id": run.published_review_id,
        "published_by_login": run.published_by_login,
        "published_at": run.published_at.isoformat() if run.published_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "created_at": run.created_at.isoformat(),
    }


async def _assert_run_access(
    run: ReviewRun | None, user: User, session: AsyncSession
) -> tuple[ReviewRun, Repository]:
    if run is None:
        raise HTTPException(status_code=404, detail="Review run not found")
    repo = await session.get(Repository, run.repository_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="Repository not found")
    if not repo.is_community_shared and repo.tenant_id != user.id:
        raise HTTPException(status_code=404, detail="Review run not found")
    if not can_access_pr_for_user(user, repo, run.pr_author):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="社区贡献者 (contributor) 仅可查看并操作本人提交的 Pull Request 审查记录。",
        )
    return run, repo


@router.get("")
async def list_reviews(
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
        return {"reviews": []}

    runs = (
        await session.execute(
            select(ReviewRun)
            .where(ReviewRun.repository_id.in_(list(repo_map.keys())))
            .order_by(ReviewRun.created_at.desc())
            .limit(50)
        )
    ).scalars().all()

    items = []
    for run in runs:
        repo = repo_map.get(run.repository_id)
        if repo is None or not can_access_pr_for_user(user, repo, run.pr_author):
            continue
        ws = await session.get(Workspace, run.workspace_id) if run.workspace_id else None
        items.append(_serialize_run_summary(run, repo, ws))
    return {"reviews": items}


@router.post("", status_code=status.HTTP_201_CREATED)
async def trigger_review(
    req: TriggerReviewRequest,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    enforce_llm_rate_limit(
        request,
        user_id=user.id,
        tier="heavy",
        endpoint="trigger_review",
        limit_rpm=container.settings.llm_heavy_rpm,
    )
    repo = await session.get(Repository, req.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")

    pr_title = req.pr_title
    pr_author = req.pr_author or user.github_login
    pr_body = req.pr_body
    web_base = derive_forge_web_base(
        repo.forge_api_base_url or container.settings.forge_api_base_url
    )
    pr_url = req.pr_url or f"{web_base}/{repo.full_name}/pull/{req.pr_number}"
    base_branch = req.base_branch or repo.default_branch
    raw_diff = req.raw_diff
    pr_labels = list(req.pr_labels)

    gw = await get_optional_github_gateway(user, container, session)
    if gw is not None and not raw_diff:
        try:
            async with gw:
                snap = await gw.get_pull_request(repo.owner, repo.name, req.pr_number)
                pr_title = pr_title or snap.title
                pr_author = snap.author or pr_author
                pr_body = pr_body or snap.body
                pr_url = snap.html_url or pr_url
                base_branch = snap.base_branch or base_branch
                pr_labels = pr_labels or snap.labels
                raw_diff = await gw.get_pull_diff(repo.owner, repo.name, req.pr_number)
        except Exception as exc:
            import logging

            logging.getLogger(__name__).warning("Live GitHub PR metadata fetch skipped: %s", exc)

    if not can_access_pr_for_user(user, repo, pr_author):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="社区贡献者 (contributor) 仅可对本人提交的 PR 发起审查。",
        )

    inst = await session.get(InstanceConfig, "default")
    allowed, used_today, daily_limit = await check_contributor_daily_quota(
        session, user=user, repo=repo, instance_cfg=inst
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"今日社区贡献者审查配额已用完（{used_today}/{daily_limit}），"
                "请明日再试或联系仓库 Maintainer。"
            ),
        )

    run = ReviewRun(
        tenant_id=repo.tenant_id,
        repository_id=repo.id,
        triggered_by_user_id=user.id,
        triggered_by_login=user.github_login,
        pr_number=req.pr_number,
        pr_title=pr_title or f"PR #{req.pr_number}",
        pr_author=pr_author,
        pr_body=pr_body,
        pr_url=pr_url,
        base_branch=base_branch,
        trigger_source="manual",
        status=ReviewStatus.QUEUED.value,
        raw_diff=raw_diff,
    )
    session.add(run)
    await session.flush()

    if req.run_sync:
        t_setting = (
            await session.execute(
                select(TenantSetting).where(TenantSetting.user_id == repo.tenant_id)
            )
        ).scalar_one_or_none()
        custom_key = (
            container.cipher.decrypt(
                t_setting.encrypted_sub2api_key, associated_data=repo.tenant_id
            )
            if t_setting and t_setting.encrypted_sub2api_key
            else (
                container.cipher.decrypt(
                    inst.encrypted_llm_api_key, associated_data="instance:default"
                )
                if inst and inst.encrypted_llm_api_key
                else None
            )
        )
        resolved_base_url = (
            (t_setting.sub2api_base_url if t_setting and t_setting.sub2api_base_url else None)
            or (inst.llm_base_url if inst else None)
        )
        resolved_overrides = (
            (t_setting.model_overrides_json if t_setting and t_setting.model_overrides_json else None)
            or (inst.model_overrides_json if inst else None)
        )
        await container.orchestrator.execute_review_run(
            session,
            review_run=run,
            repository=repo,
            repo_url=repo.clone_url or f"https://github.com/{repo.full_name}.git",
            pr_ref=req.pr_ref,
            pr_labels=pr_labels,
            tenant_sub2api_url=resolved_base_url,
            tenant_sub2api_key=custom_key,
            model_overrides=resolved_overrides,
            provider_preset=inst.llm_provider_preset if inst else None,
            llm_tier=inst.llm_tier if inst else None,
        )

    ws = await session.get(Workspace, run.workspace_id) if run.workspace_id else None
    return {"review": _serialize_run_summary(run, repo, ws)}


@router.get("/{run_id}")
async def get_review_detail(
    run_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    raw_run = await session.get(ReviewRun, run_id)
    run, repo = await _assert_run_access(raw_run, user, session)
    ws = await session.get(Workspace, run.workspace_id) if run.workspace_id else None
    findings = (
        await session.execute(
            select(ReviewFinding)
            .where(ReviewFinding.review_run_id == run.id)
            .order_by(ReviewFinding.severity.asc())
        )
    ).scalars().all()
    conflicts = (
        await session.execute(
            select(ConflictResolution).where(ConflictResolution.review_run_id == run.id)
        )
    ).scalars().all()
    trace_rows = (
        await session.execute(
            select(TraceEvent)
            .where(TraceEvent.review_run_id == run.id)
            .order_by(TraceEvent.id.asc())
        )
    ).scalars().all()

    data = _serialize_run_summary(run, repo, ws)
    data.update(
        {
            "pr_body": run.pr_body,
            "pr_digest": run.pr_digest_json or {},
            "summary_markdown": run.summary_markdown,
            "raw_diff": run.raw_diff,
            "previous_run_id": run.previous_run_id,
            "previous_head_sha": run.previous_head_sha,
            "incremental_diff": run.incremental_diff or "",
            "prior_verifications": run.prior_verifications_json or [],
            "issue_compliance": run.issue_compliance_json or [],
            "context_signals": run.context_signals_json or {},
            "e2e_summary": run.e2e_summary_json or {},
            "rubric_evaluations": run.rubric_evaluations_json or [],
            "trace_url": run.trace_url,
            "error_message": run.error_message,
            "findings": [_serialize_finding(f) for f in findings],
            "conflicts": [
                {
                    "id": c.id,
                    "repository_full_name": repo.full_name,
                    "pr_number": c.pr_number,
                    "base_branch": run.base_branch,
                    "conflicted_files": c.conflicted_files_json or [],
                    "git_apply_patch": c.git_apply_patch,
                    "resolution_guide_markdown": c.resolution_guide_markdown,
                    "verification_status": c.verification_status,
                    "verification_log": c.verification_log,
                    "published_by_login": c.published_by_login,
                    "published_comment_id": c.published_comment_id,
                    "published_at": c.published_at.isoformat() if c.published_at else None,
                }
                for c in conflicts
            ],
            "traces": [
                {
                    "id": t.id,
                    "review_run_id": t.review_run_id,
                    "event_type": t.event_type,
                    "agent_name": t.agent_name,
                    "title": t.title,
                    "payload": t.payload_json or {},
                    "created_at": t.created_at.isoformat(),
                }
                for t in trace_rows
            ],
        }
    )
    return {"review": data}


@router.post("/{run_id}/re-review")
async def trigger_re_review(
    run_id: str,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    raw_prev = await session.get(ReviewRun, run_id)
    prev, repo = await _assert_run_access(raw_prev, user, session)

    prev_findings = list(
        (
            await session.execute(
                select(ReviewFinding).where(ReviewFinding.review_run_id == prev.id)
            )
        )
        .scalars()
        .all()
    )
    open_unhandled = [
        f
        for f in prev_findings
        if (f.resolution_status or FindingResolutionStatus.OPEN.value)
        == FindingResolutionStatus.OPEN.value
        and f.status != FindingStatus.FALSE_POSITIVE.value
    ]
    if open_unhandled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"上次审查仍有 {len(open_unhandled)} 条意见未处理或未给反馈，且无新提交，暂不可重新审查。",
        )

    new_run = ReviewRun(
        tenant_id=repo.tenant_id,
        repository_id=repo.id,
        workspace_id=prev.workspace_id,
        triggered_by_user_id=user.id,
        triggered_by_login=user.github_login,
        pr_number=prev.pr_number,
        pr_title=prev.pr_title,
        pr_author=prev.pr_author,
        pr_body=prev.pr_body,
        pr_url=prev.pr_url,
        base_branch=prev.base_branch,
        trigger_source="re_review",
        status=ReviewStatus.QUEUED.value,
        raw_diff=prev.raw_diff,
    )
    session.add(new_run)
    await session.flush()

    web_base = derive_forge_web_base(
        repo.forge_api_base_url or container.settings.forge_api_base_url
    )
    await container.orchestrator.execute_review_run(
        session,
        review_run=new_run,
        repository=repo,
        repo_url=repo.clone_url or f"{web_base}/{repo.full_name}.git",
        pr_ref=prev.head_sha,
    )
    ws = await session.get(Workspace, new_run.workspace_id) if new_run.workspace_id else None
    return {"review": _serialize_run_summary(new_run, repo, ws)}


def _collect_diff_right_lines(raw_diff: str) -> dict[str, set[int]]:
    """Map each changed file path in `raw_diff` to the set of valid RIGHT-side line numbers inside its hunks."""
    valid: dict[str, set[int]] = {}
    if not raw_diff:
        return valid
    for pf in parse_unified_diff(raw_diff):
        lines_set = valid.setdefault(pf.path, set())
        for ln, _ in pf.added_lines:
            lines_set.add(ln)
    # Also include context lines inside hunks (GitHub allows commenting on context lines in the diff hunk too)
    current_path: str | None = None
    cur_right = 0
    in_hunk = False
    for raw_line in raw_diff.splitlines():
        if raw_line.startswith("diff --git "):
            parts = raw_line.split(" ")
            current_path = parts[-1][2:] if len(parts) >= 4 and parts[-1].startswith("b/") else None
            in_hunk = False
        elif raw_line.startswith("@@ ") and current_path:
            # @@ -a,b +c,d @@
            try:
                plus_part = raw_line.split("+")[1].split(" ")[0]
                cur_right = int(plus_part.split(",")[0])
                in_hunk = True
            except Exception:
                in_hunk = False
        elif in_hunk and current_path and (raw_line.startswith("+") or raw_line.startswith(" ")):
            valid.setdefault(current_path, set()).add(cur_right)
            cur_right += 1
    return valid


@router.post("/{run_id}/publish")
async def publish_review_to_github(
    run_id: str,
    req: PublishReviewRequest,
    user: Annotated[User, Depends(require_interactive_human_session)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Publish Review Summary + selected unpublished inline line-level comments atomically to GitHub STRICTLY under `user`'s OWN account.

    Protected by both permission-priority arbitration (higher GitHub/platform permission wins simultaneous clicks)
    and PostgreSQL `SELECT ... FOR UPDATE` row locking so concurrent clicks NEVER duplicate comments on GitHub.
    """
    raw_run = await session.get(ReviewRun, run_id)
    run_preview, repo = await _assert_run_access(raw_run, user, session)
    user_perm = await resolve_user_own_github_repo_permission(user, repo, container, session)

    async with PUBLISH_ARBITER.hold(
        f"review:{run_preview.id}",
        github_repo_perm=user_perm,
        platform_role=user.role,
    ):
        # Acquire PostgreSQL row-level lock and reload fresh state committed by any concurrent higher-priority submitter
        locked_run = (
            await session.execute(
                select(ReviewRun)
                .where(ReviewRun.id == run_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        run, repo = await _assert_run_access(locked_run, user, session)

        all_run_findings = list(
            (
                await session.execute(
                    select(ReviewFinding)
                    .where(ReviewFinding.review_run_id == run.id)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        already_published_summary = bool(
            run.published_at
            or any(f.status == FindingStatus.PUBLISHED.value for f in all_run_findings)
        )

        if req.finding_ids:
            findings = [
                f
                for f in all_run_findings
                if f.id in set(req.finding_ids) and f.status != FindingStatus.PUBLISHED.value
            ]
        elif not req.include_summary:
            findings = [
                f for f in all_run_findings if f.status != FindingStatus.PUBLISHED.value
            ]
        else:
            findings = []

        if already_published_summary and not findings:
            pub_by = (
                run.published_by_login
                or next((f.published_by_login for f in all_run_findings if f.published_by_login), None)
                or user.github_login
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"该审查结果已由 @{pub_by} 提交至 GitHub，无新增未发布评论，无需重复提交。",
            )

        diff_lines_map = _collect_diff_right_lines(run.raw_diff or "")
        inline_comments: list[dict[str, Any]] = []
        overflow_notes: list[str] = []

        for f in findings:
            comment_body = f"**[{f.severity}] {f.title}** (`{f.rule_id}`)\n\n{f.body_markdown}" + (
                f"\n\n```suggestion\n{f.suggested_code}\n```" if f.suggested_code else ""
            )
            if f.file_path and f.line_start:
                file_valid_lines = diff_lines_map.get(f.file_path, set())
                end_ln = f.line_end if (f.line_end and f.line_end >= f.line_start) else f.line_start
                target_end = end_ln if end_ln in file_valid_lines else (
                    f.line_start if f.line_start in file_valid_lines else None
                )
                if target_end is None and file_valid_lines:
                    in_range = sorted(ln for ln in file_valid_lines if f.line_start <= ln <= end_ln)
                    if in_range:
                        target_end = in_range[-1]
                if target_end is not None or not diff_lines_map:
                    actual_end = target_end if target_end is not None else end_ln
                    c_obj: dict[str, Any] = {
                        "path": f.file_path,
                        "line": actual_end,
                        "side": f.side or "RIGHT",
                        "body": comment_body,
                    }
                    if (
                        f.line_start < actual_end
                        and (f.line_start in file_valid_lines or not diff_lines_map)
                    ):
                        c_obj["start_line"] = f.line_start
                        c_obj["start_side"] = f.side or "RIGHT"
                    inline_comments.append(c_obj)
                    continue
            loc = f"`{f.file_path}:{f.line_start}`" if f.file_path and f.line_start else "PR 全局"
            overflow_notes.append(f"- **[{f.severity}] {f.title}** ({loc})\n  {f.body_markdown}")

        publish_lang = resolve_review_language(
            repo.review_language,
            pr_title=run.pr_title,
            pr_body=run.pr_body,
        )
        is_zh_pub = publish_lang == "zh"

        summary_body = (
            run.summary_markdown
            if (req.include_summary and run.summary_markdown and not already_published_summary)
            else (
                (
                    f"补充发布 {len(findings)} 条行内审查意见（by @{user.github_login}）。"
                    if is_zh_pub
                    else f"Published {len(findings)} additional inline review comment(s) (by @{user.github_login})."
                )
                if already_published_summary
                else f"DeepReviewer review submitted by @{user.github_login} ({len(findings)} finding(s))."
            )
        )
        if overflow_notes:
            overflow_heading = (
                "### 补充审查意见（PR 全局或变更块外行号）"
                if is_zh_pub
                else "### Additional Review Findings (PR-level or outside diff hunks)"
            )
            summary_body = (
                summary_body.rstrip()
                + f"\n\n---\n{overflow_heading}\n"
                + "\n".join(overflow_notes)
            )

        published_mode = f"authenticated_as_@{user.github_login}"
        github_review_id: int | None = None
        fallback_folded_inline = False
        publish_forge_token: str | None = None
        publish_api_base: str | None = repo.forge_api_base_url

        if (repo.forge_type or "github").strip().lower() == "gitlab":
            from reviewer_core.forge import GitLabForgeProvider

            from deepreviewer_api.deps import get_user_own_decrypted_gitlab_token

            gl_token, gl_base = await get_user_own_decrypted_gitlab_token(
                user, container, session
            )
            publish_forge_token = gl_token
            publish_api_base = repo.forge_api_base_url or gl_base or None
            if gl_token:
                try:
                    async with GitLabForgeProvider(
                        gl_token,
                        api_base_url=publish_api_base,
                        ca_bundle=container.settings.forge_ca_bundle or None,
                    ) as gl:
                        gl_resp = await gl.publish_review(
                            repo.owner,
                            repo.name,
                            run.pr_number,
                            body=summary_body,
                            event=req.event,
                            comments=inline_comments,
                            commit_id=run.head_sha or "",
                        )
                    github_review_id = gl_resp.get("id")
                    fallback_folded_inline = bool(gl_resp.get("fallback_folded_inline"))
                    published_mode = f"gitlab_live_as_@{user.github_login}"
                except httpx.HTTPStatusError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail=f"GitLab publish review failed (HTTP {exc.response.status_code}): {exc.response.text[:300]}",
                    ) from exc
        else:
            gw = await get_optional_github_gateway(
                user,
                container,
                session,
                prefer_pat=True,
                api_base_url=repo.forge_api_base_url,
            )
            if gw is not None:
                publish_forge_token = getattr(gw, "_access_token", None)
            if gw is not None and run.head_sha:
                try:
                    async with gw:
                        try:
                            gh_resp = await gw.publish_review(
                                repo.owner,
                                repo.name,
                                run.pr_number,
                                commit_id=run.head_sha,
                                body=summary_body,
                                comments=inline_comments,
                                event=req.event,
                            )
                        except httpx.HTTPStatusError as first_exc:
                            if first_exc.response.status_code == 422 and inline_comments:
                                # Gracefully fold unresolvable inline comments into review body and retry once
                                folded_heading = (
                                    "### 行内评论汇总（GitHub Diff 行号已偏移，自动折叠至正文）"
                                    if is_zh_pub
                                    else "### Inline Review Findings (folded into summary due to shifted diff lines)"
                                )
                                folded_lines = [
                                    f"- **`{c.get('path')}:L{c.get('line')}`**\n  {c.get('body')}"
                                    for c in inline_comments
                                ]
                                folded_body = (
                                    summary_body.rstrip()
                                    + f"\n\n---\n{folded_heading}\n"
                                    + "\n".join(folded_lines)
                                )
                                gh_resp = await gw.publish_review(
                                    repo.owner,
                                    repo.name,
                                    run.pr_number,
                                    commit_id=run.head_sha,
                                    body=folded_body,
                                    comments=[],
                                    event=req.event,
                                )
                                fallback_folded_inline = True
                            else:
                                raise
                        github_review_id = gh_resp.get("id")
                        published_mode = f"github_live_as_@{user.github_login}"
                except httpx.HTTPStatusError as exc:
                    err_text = exc.response.text[:400]
                    if exc.response.status_code == 403 and "OAuth App access restrictions" in err_text:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=(
                                f"`{repo.owner}` 组织开启了 OAuth App 写权限限制。请在左下角个人菜单绑定你本人的 "
                                "GitHub Classic PAT（ghp_ 开头，勾选 public_repo + workflow）后即可发布 Review 与行内评论。"
                            ),
                        ) from exc
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail=f"GitHub 发布 Review 失败（HTTP {exc.response.status_code}）：{err_text}",
                    ) from exc

        now = datetime.now(UTC)
        if not run.published_at:
            run.published_at = now
            run.published_by_login = user.github_login
            if github_review_id:
                run.published_review_id = github_review_id
        for f in findings:
            f.status = FindingStatus.PUBLISHED.value
            f.published_by_login = user.github_login
            f.published_at = now
            if github_review_id:
                f.github_comment_id = github_review_id
        commit_status_result: dict[str, Any] = {
            "attempted": False,
            "ok": False,
            "mode": normalize_commit_status_mode(getattr(repo, "commit_status_mode", "off")),
        }
        cs_mode = commit_status_result["mode"]
        if cs_mode in {"on_publish", "on_review"} and run.head_sha:
            unresolved_blockers = sum(
                1 for f in findings if (f.severity or "").upper() == "P0"
            )
            cs_state, cs_desc = resolve_commit_status_from_publish(
                event=req.event,
                unresolved_blockers=unresolved_blockers,
            )
            web_origin = (container.settings.web_base_url or "").strip().rstrip("/")
            target_url = f"{web_origin}/?run={run.id}" if web_origin else ""
            commit_status_result = await report_commit_status_best_effort(
                forge_type=repo.forge_type,
                access_token=publish_forge_token,
                owner=repo.owner,
                repo=repo.name,
                sha=run.head_sha,
                state=cs_state,
                description=cs_desc,
                target_url=target_url,
                api_base_url=publish_api_base,
                ca_bundle=container.settings.forge_ca_bundle or None,
            )
            commit_status_result["mode"] = cs_mode
            if commit_status_result.get("attempted"):
                await record_audit_event(
                    session,
                    action=(
                        "COMMIT_STATUS_REPORTED"
                        if commit_status_result.get("ok")
                        else "COMMIT_STATUS_FAILED"
                    ),
                    actor=user,
                    resource_type="review_run",
                    resource_id=run.id,
                    summary=(
                        f"Commit status `{cs_state}` for `{repo.full_name}@{run.head_sha[:8]}` "
                        f"({'ok' if commit_status_result.get('ok') else 'failed'})"
                    ),
                    metadata={
                        "repo": repo.full_name,
                        "sha": run.head_sha,
                        "state": cs_state,
                        "mode": cs_mode,
                        "error": commit_status_result.get("error"),
                    },
                )

        # Commit BEFORE releasing arbiter so the next waiter immediately sees published_at in Postgres!
        await session.commit()

        return {
            "ok": True,
            "mode": published_mode,
            "acted_as_github_login": user.github_login,
            "published_count": len(findings),
            "inline_comments_count": 0 if fallback_folded_inline else len(inline_comments),
            "fallback_folded_inline": fallback_folded_inline,
            "github_review_id": github_review_id,
            "commit_status": commit_status_result,
            "merge_blocked": True,
        }


@router.post("/{run_id}/findings/{finding_id}/feedback")
async def submit_finding_feedback(
    run_id: str,
    finding_id: str,
    req: FindingFeedbackRequest,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    raw_run = await session.get(ReviewRun, run_id)
    run, repo = await _assert_run_access(raw_run, user, session)

    finding = await session.get(ReviewFinding, finding_id)
    if finding is None or finding.review_run_id != run.id:
        raise HTTPException(status_code=404, detail="Finding not found")

    finding.status = req.status
    if req.status == FindingStatus.FALSE_POSITIVE.value:
        finding.resolution_status = FindingResolutionStatus.FALSE_POSITIVE.value
        finding.resolution_note = req.note or None
        finding.resolved_by_login = user.github_login
        finding.resolved_at = datetime.now(UTC)
    elif req.status == FindingStatus.DISMISSED.value:
        finding.resolution_status = FindingResolutionStatus.WONT_FIX.value
        finding.resolution_note = req.note or None
        finding.resolved_by_login = user.github_login
        finding.resolved_at = datetime.now(UTC)
    await session.flush()

    memory_updated = False
    if req.status == FindingStatus.FALSE_POSITIVE.value:
        await container.memory_feedback.record_false_positive_lesson(
            tenant_id=repo.tenant_id,
            repo_full_name=repo.full_name,
            finding=finding,
            reviewer_note=req.note,
        )
        memory_updated = True
    return {
        "ok": True,
        "finding_id": finding.id,
        "status": finding.status,
        "memory_updated": memory_updated,
    }


@router.post("/{run_id}/cancel")
async def cancel_review_run(
    run_id: str,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Cooperatively cancel a QUEUED or RUNNING review run and suspend its active sandbox."""
    raw_run = await session.get(ReviewRun, run_id)
    run, repo = await _assert_run_access(raw_run, user, session)

    can_cancel = (
        is_maintainer_or_admin_user(user)
        or (run.pr_author or "").lower() == (user.github_login or "").lower()
        or (run.triggered_by_login or "").lower() == (user.github_login or "").lower()
    )
    if not can_cancel:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the PR author, trigger user, or a repository maintainer/admin may cancel this review.",
        )

    if run.status == ReviewStatus.CANCELLED.value:
        return {
            "ok": True,
            "run_id": run.id,
            "status": ReviewStatus.CANCELLED.value,
            "already_cancelled": True,
            "task_cancelled": False,
        }

    if run.status not in {ReviewStatus.QUEUED.value, ReviewStatus.RUNNING.value}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Review run is already in terminal state '{run.status}' and cannot be cancelled.",
        )

    task_cancelled = cancel_review_task(run.id)
    run.status = ReviewStatus.CANCELLED.value
    run.completed_at = datetime.now(UTC)
    run.error_message = f"Cancelled by @{user.github_login}"

    workspace_suspended = False
    if run.workspace_id:
        ws = await session.get(Workspace, run.workspace_id)
        if ws is not None and ws.status == WorkspaceStatus.ACTIVE.value:
            try:
                await container.lifecycle.suspend_workspace(session, ws)
                workspace_suspended = True
            except Exception:
                workspace_suspended = False

    await container.event_bus.emit(
        session,
        review_run_id=run.id,
        tenant_id=run.tenant_id,
        agent_name="system",
        event_type="cancelled",
        title=f"Review cancelled by @{user.github_login}",
        payload={"cancelled_by": user.github_login, "task_cancelled": task_cancelled},
    )
    await record_audit_event(
        session,
        action="review.cancelled",
        actor=user,
        resource_type="review_run",
        resource_id=run.id,
        summary=f"Cancelled review run for {repo.full_name}#{run.pr_number} by @{user.github_login}",
        metadata={
            "repository": repo.full_name,
            "pr_number": run.pr_number,
            "task_cancelled": task_cancelled,
            "workspace_suspended": workspace_suspended,
        },
    )
    await session.flush()
    return {
        "ok": True,
        "run_id": run.id,
        "status": ReviewStatus.CANCELLED.value,
        "already_cancelled": False,
        "task_cancelled": task_cancelled,
        "workspace_suspended": workspace_suspended,
    }


@router.get("/{run_id}/export")
async def export_review_report(
    run_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    format: Literal["markdown", "sarif", "json"] = Query(default="markdown"),
    include_dismissed: bool = Query(default=False),
) -> Response:
    """Export a review run as Markdown, SARIF 2.1.0, or structured JSON (RBAC-enforced)."""
    raw_run = await session.get(ReviewRun, run_id)
    run, repo = await _assert_run_access(raw_run, user, session)
    findings = list(
        (
            await session.execute(
                select(ReviewFinding)
                .where(ReviewFinding.review_run_id == run.id)
                .order_by(ReviewFinding.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    filename = build_export_filename(repo, run, format)
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}

    if format == "markdown":
        md = render_review_markdown(
            run,
            repo,
            findings,
            include_dismissed=include_dismissed,
            version=DEEPRV_VERSION,
        )
        return Response(content=md, media_type="text/markdown; charset=utf-8", headers=headers)

    if format == "sarif":
        sarif_obj = render_review_sarif_payload(
            run,
            repo,
            findings,
            include_dismissed=include_dismissed,
            version=DEEPRV_VERSION,
        )
        return Response(
            content=json.dumps(sarif_obj, indent=2, ensure_ascii=False),
            media_type="application/sarif+json; charset=utf-8",
            headers=headers,
        )

    json_obj = render_review_json_payload(
        run,
        repo,
        findings,
        include_dismissed=include_dismissed,
        version=DEEPRV_VERSION,
    )
    return Response(
        content=json.dumps(json_obj, indent=2, ensure_ascii=False),
        media_type="application/json; charset=utf-8",
        headers=headers,
    )


@router.get("/{run_id}/stream")
async def stream_review_traces(
    run_id: str,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    raw_run = await session.get(ReviewRun, run_id)
    run, _repo = await _assert_run_access(raw_run, user, session)
    history = await container.event_bus.fetch_history(session, run.id, run.tenant_id)

    async def event_generator():
        async for ev in container.event_bus.subscribe(run_id, history=history):
            yield {
                "event": ev.get("event_type", "message"),
                "data": json.dumps(ev, ensure_ascii=False),
            }

    return EventSourceResponse(event_generator())
