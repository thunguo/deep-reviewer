"""Proactive background auto-reviewer: automatically discovers new/updated non-Draft PRs and generates Draft reviews (NEVER auto-submits to GitHub)."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from reviewer_core.agent.ci_diagnoser import preserve_fresh_diagnosis
from reviewer_core.agent.deep_reviewer import ReviewPipelineOrchestrator
from reviewer_core.config import Settings
from reviewer_core.github_gateway import (
    GitHubGateway,
    fetch_public_or_authed_open_pulls,
    fetch_pull_request_full_context,
)
from reviewer_core.persistence import (
    DatabaseManager,
    GitHubCredential,
    PullRequestRecord,
    Repository,
    ReviewRun,
    ReviewStatus,
    TenantSetting,
)
from reviewer_core.security import TokenCipher

logger = logging.getLogger(__name__)


async def sync_open_prs_for_repository(
    db: DatabaseManager,
    *,
    repo: Repository,
    access_token: str | None,
) -> int:
    """Sync live open PRs (including new PRs & new head commits) via single GraphQL query."""
    snaps = await fetch_public_or_authed_open_pulls(
        repo.owner,
        repo.name,
        access_token=access_token,
        per_page=100,
        max_pages=5,
        request_timeout=15.0,
    )
    synced = 0
    async with db.session() as session:
        # Check if this repository already has a synced PR baseline.
        # Initial bootstrap imports historical PRs as baseline (auto_review_eligible_reason=None)
        # so we NEVER burn API budget backfilling old historical PRs.
        existing_pr_count = int(
            (
                await session.execute(
                    select(func.count(PullRequestRecord.id)).where(
                        PullRequestRecord.repository_id == repo.id
                    )
                )
            ).scalar_one()
            or 0
        )
        repo_has_baseline = existing_pr_count > 0

        for snap in snaps:
            existing = (
                await session.execute(
                    select(PullRequestRecord).where(
                        PullRequestRecord.repository_id == repo.id,
                        PullRequestRecord.pr_number == snap.number,
                    )
                )
            ).scalar_one_or_none()
            is_open_ready = (not snap.merged) and snap.state == "open" and (not snap.draft)
            if existing is None:
                eligible_reason = (
                    "auto_new_pr" if (repo_has_baseline and is_open_ready) else None
                )
                session.add(
                    PullRequestRecord(
                        repository_id=repo.id,
                        pr_number=snap.number,
                        title=snap.title,
                        body=snap.body,
                        author_login=snap.author,
                        author_avatar_url=snap.author_avatar_url
                        or f"https://avatars.githubusercontent.com/{snap.author}",
                        state="merged" if snap.merged else snap.state,
                        draft=snap.draft,
                        html_url=snap.html_url,
                        base_branch=snap.base_branch,
                        base_sha=snap.base_sha,
                        head_branch=snap.head_branch,
                        head_sha=snap.head_sha,
                        head_repo_full_name=snap.head_repo_full_name,
                        maintainer_can_modify=snap.maintainer_can_modify,
                        additions=snap.additions,
                        deletions=snap.deletions,
                        changed_files=snap.changed_files,
                        has_conflict=(
                            snap.mergeable is False or snap.mergeable_state == "dirty"
                        ),
                        ci_status=snap.ci_status_hint or "pending",
                        ci_summary_json=snap.ci_summary_hint or {},
                        timeline_json=(
                            {"merge_gate": snap.merge_gate_hint} if snap.merge_gate_hint else {}
                        ),
                        labels_json=snap.labels,
                        auto_review_eligible_reason=eligible_reason,
                        github_updated_at=snap.updated_at,
                    )
                )
                synced += 1
            else:
                was_draft = bool(existing.draft)
                head_changed = bool(
                    snap.head_sha and existing.head_sha and existing.head_sha != snap.head_sha
                )
                existing.title = snap.title or existing.title
                existing.body = snap.body or existing.body
                existing.state = "merged" if snap.merged else snap.state
                existing.draft = snap.draft
                if head_changed:
                    existing.head_sha = snap.head_sha
                    existing.raw_diff_cache = ""
                elif snap.head_sha and not existing.head_sha:
                    existing.head_sha = snap.head_sha

                if not is_open_ready:
                    existing.auto_review_eligible_reason = None
                elif head_changed:
                    existing.auto_review_eligible_reason = "auto_new_commit"
                elif was_draft and not snap.draft:
                    existing.auto_review_eligible_reason = "auto_ready_for_review"
                if snap.base_sha:
                    existing.base_sha = snap.base_sha
                if snap.head_repo_full_name:
                    existing.head_repo_full_name = snap.head_repo_full_name
                existing.maintainer_can_modify = snap.maintainer_can_modify
                if snap.additions or snap.deletions or snap.changed_files:
                    existing.additions = snap.additions
                    existing.deletions = snap.deletions
                    existing.changed_files = snap.changed_files
                if snap.mergeable is not None:
                    existing.has_conflict = (
                        snap.mergeable is False or snap.mergeable_state == "dirty"
                    )
                if snap.ci_status_hint:
                    existing.ci_status = snap.ci_status_hint
                if snap.ci_summary_hint:
                    existing.ci_summary_json = preserve_fresh_diagnosis(
                        snap.ci_summary_hint,
                        existing.ci_summary_json,
                        head_sha=snap.head_sha or existing.head_sha,
                    )
                if snap.merge_gate_hint:
                    tl_copy = dict(existing.timeline_json or {})
                    tl_copy["merge_gate"] = snap.merge_gate_hint
                    existing.timeline_json = tl_copy
                existing.labels_json = snap.labels or existing.labels_json
                existing.github_updated_at = snap.updated_at
                synced += 1
        await session.flush()
    return synced


async def run_proactive_auto_review_batch(
    *,
    db: DatabaseManager,
    settings: Settings,
    cipher: TokenCipher,
    orchestrator: ReviewPipelineOrchestrator,
    max_prs: int | None = None,
    stagger_seconds: float | None = None,
    repository_id: str | None = None,
) -> dict[str, Any]:
    """Discover new/updated open non-Draft PRs and execute Draft AI Reviews in the background (NEVER publishes to GitHub)."""
    if not settings.auto_review_enabled:
        return {"enabled": False, "reviewed_prs": [], "skipped": 0}

    limit = max(1, max_prs if max_prs is not None else settings.auto_review_batch_size)
    delay = (
        settings.auto_review_stagger_seconds
        if stagger_seconds is None
        else max(0.0, stagger_seconds)
    )

    async with db.session() as session:
        # Cache-affinity ordering: group by pack_id & repository so consecutive reviews hit the same 24h KV-cache
        repo_stmt = select(Repository).order_by(Repository.pack_id.asc(), Repository.full_name.asc())
        if repository_id:
            repo_stmt = repo_stmt.where(Repository.id == repository_id)
        repos = list((await session.execute(repo_stmt)).scalars().all())
        repo_tokens: list[tuple[Repository, str | None]] = []
        for repo in repos:
            cred = (
                await session.execute(
                    select(GitHubCredential).where(GitHubCredential.user_id == repo.tenant_id)
                )
            ).scalar_one_or_none()
            tok = (
                cipher.decrypt(cred.encrypted_access_token, associated_data=repo.tenant_id)
                if cred
                else None
            )
            if tok and tok.startswith("gho_demo_"):
                tok = None
            repo_tokens.append((repo, tok))

    reviewed_prs: list[dict[str, Any]] = []
    skipped = 0

    for repo, tok in repo_tokens:
        if len(reviewed_prs) >= limit:
            break

        # 1. Sync latest PRs & head SHAs from GitHub first so newly opened PRs / new pushes are immediately caught
        if tok:
            try:
                await sync_open_prs_for_repository(db, repo=repo, access_token=tok)
            except Exception as exc:
                logger.warning("Auto-review GitHub sync skipped for %s: %s", repo.full_name, exc)

        # 2. Identify eligible open, non-Draft PRs needing initial review or incremental review for new commit
        candidates: list[tuple[str, int, str]] = []
        async with db.session() as session:
            open_prs = list(
                (
                    await session.execute(
                        select(PullRequestRecord)
                        .where(
                            PullRequestRecord.repository_id == repo.id,
                            PullRequestRecord.state == "open",
                            PullRequestRecord.draft.is_(False),
                        )
                        .order_by(PullRequestRecord.pr_number.desc())
                    )
                )
                .scalars()
                .all()
            )
            for pr in open_prs:
                runs = list(
                    (
                        await session.execute(
                            select(ReviewRun)
                            .where(
                                ReviewRun.repository_id == repo.id,
                                ReviewRun.pr_number == pr.pr_number,
                            )
                            .order_by(ReviewRun.created_at.desc())
                            .limit(3)
                        )
                    )
                    .scalars()
                    .all()
                )
                # Skip if a review is already queued or running
                if any(
                    r.status in {ReviewStatus.QUEUED.value, ReviewStatus.RUNNING.value}
                    for r in runs
                ):
                    skipped += 1
                    continue

                latest = runs[0] if runs else None
                # STRICT POLICY: Auto-review ONLY triggers for:
                #   1. Newly opened PRs / Draft->Ready transitions / new commits flagged by sync (`auto_review_eligible_reason`)
                #   2. Previously reviewed PRs whose `head_sha` advanced past the last completed review
                # Historical pre-existing unreviewed PRs (`latest is None` and `auto_review_eligible_reason is None`) are NEVER auto-backfilled.
                if pr.auto_review_eligible_reason:
                    if (
                        latest is not None
                        and latest.status == ReviewStatus.COMPLETED.value
                        and pr.head_sha
                        and latest.head_sha == pr.head_sha
                    ):
                        # Already reviewed at this exact commit
                        pr.auto_review_eligible_reason = None
                        skipped += 1
                    else:
                        candidates.append((pr.id, pr.pr_number, pr.auto_review_eligible_reason))
                elif (
                    latest is not None
                    and latest.status == ReviewStatus.COMPLETED.value
                    and pr.head_sha
                    and latest.head_sha
                    and pr.head_sha != latest.head_sha
                ):
                    candidates.append((pr.id, pr.pr_number, "auto_new_commit"))
                else:
                    skipped += 1

        # 3. Execute draft reviews sequentially with staggered spacing (respecting batch cap)
        for idx, (pr_id, pr_number, trigger_source) in enumerate(candidates):
            if len(reviewed_prs) >= limit:
                break
            if idx > 0 and delay > 0:
                await asyncio.sleep(delay)

            try:
                async with db.session() as run_sess:
                    pr_item = await run_sess.get(PullRequestRecord, pr_id)
                    repo_row = await run_sess.get(Repository, repo.id)
                    if pr_item is None or repo_row is None or pr_item.state != "open" or pr_item.draft:
                        continue

                    # Refresh full CI + timeline + diff right before reviewing
                    if tok and pr_item.html_url.startswith("https://github.com/"):
                        try:
                            snap, ci_sum, tl_data, raw_diff = await fetch_pull_request_full_context(
                                repo_row.owner,
                                repo_row.name,
                                pr_item.pr_number,
                                access_token=tok,
                                include_diff=True,
                                request_timeout=15.0,
                            )
                            merged_ci = preserve_fresh_diagnosis(
                                ci_sum, pr_item.ci_summary_json, head_sha=snap.head_sha or pr_item.head_sha
                            )
                            pr_item.ci_status = str(merged_ci.get("overall") or pr_item.ci_status)
                            pr_item.ci_summary_json = merged_ci
                            pr_item.timeline_json = tl_data
                            if raw_diff:
                                pr_item.raw_diff_cache = raw_diff
                            if snap.head_sha:
                                pr_item.head_sha = snap.head_sha
                        except Exception as ctx_exc:
                            logger.debug("Auto-review context refresh skipped for #%d: %s", pr_number, ctx_exc)

                    latest_existing = (
                        await run_sess.execute(
                            select(ReviewRun)
                            .where(
                                ReviewRun.repository_id == repo_row.id,
                                ReviewRun.pr_number == pr_item.pr_number,
                            )
                            .order_by(ReviewRun.created_at.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()

                    run = ReviewRun(
                        tenant_id=repo_row.tenant_id,
                        repository_id=repo_row.id,
                        workspace_id=latest_existing.workspace_id if latest_existing else None,
                        triggered_by_user_id=None,
                        triggered_by_login="auto-reviewer",
                        pr_number=pr_item.pr_number,
                        pr_title=pr_item.title,
                        pr_author=pr_item.author_login,
                        pr_body=pr_item.body,
                        pr_url=pr_item.html_url,
                        base_branch=pr_item.base_branch,
                        base_sha=pr_item.base_sha or None,
                        head_sha=pr_item.head_sha or None,
                        trigger_source=trigger_source,
                        status=ReviewStatus.RUNNING.value,
                        started_at=datetime.now(UTC),
                        raw_diff=pr_item.raw_diff_cache or "",
                        ci_summary_json=pr_item.ci_summary_json or {},
                    )
                    run_sess.add(run)
                    pr_item.auto_review_eligible_reason = None
                    await run_sess.flush()
                    run_id = run.id
                # Committed `ReviewRun` row so live SSE traces commit immediately too!

                async with db.session() as exec_sess:
                    run_row = await exec_sess.get(ReviewRun, run_id)
                    pr_row = await exec_sess.get(PullRequestRecord, pr_id)
                    repo_row = await exec_sess.get(Repository, repo.id)
                    if run_row is None or pr_row is None or repo_row is None:
                        continue
                    t_setting = (
                        await exec_sess.execute(
                            select(TenantSetting).where(TenantSetting.user_id == repo_row.tenant_id)
                        )
                    ).scalar_one_or_none()
                    custom_key = (
                        cipher.decrypt(
                            t_setting.encrypted_sub2api_key, associated_data=repo_row.tenant_id
                        )
                        if t_setting and t_setting.encrypted_sub2api_key
                        else None
                    )
                    gw = GitHubGateway(tok) if tok else None
                    try:
                        await orchestrator.execute_review_run(
                            exec_sess,
                            review_run=run_row,
                            repository=repo_row,
                            repo_url=repo_row.clone_url
                            or f"https://github.com/{repo_row.full_name}.git",
                            pr_ref=None,
                            pr_labels=pr_row.labels_json or [],
                            github_gateway=gw,
                            pr_timeline=pr_row.timeline_json or {},
                            tenant_sub2api_url=t_setting.sub2api_base_url if t_setting else None,
                            tenant_sub2api_key=custom_key,
                            model_overrides=t_setting.model_overrides_json if t_setting else None,
                        )
                    finally:
                        if gw is not None:
                            await gw.aclose()
                    if pr_row.head_sha:
                        run_row.head_sha = pr_row.head_sha
                    await exec_sess.flush()
                    reviewed_prs.append(
                        {
                            "repository": repo_row.full_name,
                            "pr_number": pr_row.pr_number,
                            "run_id": run_row.id,
                            "trigger_source": trigger_source,
                            "verdict": run_row.merge_verdict,
                            "status": run_row.status,
                        }
                    )
                    logger.info(
                        "Proactive auto-review draft completed for %s#%d (%s -> %s)",
                        repo_row.full_name,
                        pr_row.pr_number,
                        trigger_source,
                        run_row.merge_verdict,
                    )
            except Exception as exc:
                logger.exception(
                    "Proactive auto-review failed for %s#%d: %s", repo.full_name, pr_number, exc
                )

    return {
        "enabled": True,
        "reviewed_count": len(reviewed_prs),
        "reviewed_prs": reviewed_prs,
        "skipped": skipped,
    }
