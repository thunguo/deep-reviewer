"""Proactive background auto-reviewer: automatically discovers new/updated non-Draft PRs and generates Draft reviews (NEVER auto-submits to GitHub)."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewer_core.agent.budget_guard import evaluate_instance_budget
from reviewer_core.agent.ci_diagnoser import preserve_fresh_diagnosis
from reviewer_core.agent.deep_reviewer import (
    ReviewPipelineOrchestrator,
    recover_stale_review_runs,
    try_acquire_pr_review_advisory_lock,
)
from reviewer_core.config import Settings
from reviewer_core.forge import (
    is_live_forge_pr_url,
)
from reviewer_core.forge.dispatch import (
    build_forge_client,
    fetch_forge_open_pulls,
    fetch_forge_pull_full_context,
    fetch_forge_single_pull,
    is_gitlab_repo,
    resolve_repo_api_base,
    resolve_repo_web_base,
)
from reviewer_core.github_gateway import (
    PullRequestSnapshot,
    fetch_single_pull_state_summary,
)
from reviewer_core.notifications import (
    NotificationDispatcher,
    NotificationEvent,
    build_web_deep_link,
)
from reviewer_core.persistence import (
    DatabaseManager,
    GitHubCredential,
    InstanceConfig,
    PullRequestRecord,
    Repository,
    ReviewRun,
    ReviewStatus,
    TenantSetting,
    User,
    Workspace,
    WorkspaceStatus,
)
from reviewer_core.sandbox import WorkspaceLifecycleService
from reviewer_core.security import TokenCipher

logger = logging.getLogger(__name__)


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


async def resolve_best_repo_github_token(
    session: AsyncSession,
    cipher: TokenCipher,
    repo: Repository,
) -> str | None:
    """Resolve the best live forge token for background polling (GitLab PAT for GitLab repos; GitHub Classic PAT/OAuth for GitHub repos)."""
    if is_gitlab_repo(repo):
        tenant_cred = (
            await session.execute(
                select(GitHubCredential).where(GitHubCredential.user_id == repo.tenant_id)
            )
        ).scalar_one_or_none()

        def _extract_gitlab_token(cred: GitHubCredential | None, user_id: str) -> str | None:
            if cred is None or not cred.encrypted_gitlab_pat_token:
                return None
            try:
                pat = cipher.decrypt(
                    cred.encrypted_gitlab_pat_token, associated_data=f"gitlab:{user_id}"
                )
                return pat or None
            except Exception as exc:
                logger.debug("Failed to decrypt GitLab PAT for user %s: %s", user_id, exc)
                return None

        token = _extract_gitlab_token(tenant_cred, repo.tenant_id)
        if token:
            return token
        rows = (
            await session.execute(
                select(GitHubCredential, User.id)
                .join(User, User.id == GitHubCredential.user_id)
                .where(
                    User.role.in_(["admin", "maintainer"]),
                    GitHubCredential.encrypted_gitlab_pat_token.is_not(None),
                )
                .order_by(GitHubCredential.updated_at.desc())
                .limit(5)
            )
        ).all()
        for cred, uid in rows:
            fallback_tok = _extract_gitlab_token(cred, uid)
            if fallback_tok:
                return fallback_tok
        return None

    tenant_cred = (
        await session.execute(
            select(GitHubCredential).where(GitHubCredential.user_id == repo.tenant_id)
        )
    ).scalar_one_or_none()

    def _extract_live_token(cred: GitHubCredential | None, user_id: str) -> str | None:
        if cred is None:
            return None
        if cred.encrypted_pat_token:
            try:
                pat = cipher.decrypt(cred.encrypted_pat_token, associated_data=user_id)
                if pat and not pat.startswith("gho_demo_"):
                    return pat
            except Exception as exc:
                logger.debug("Failed to decrypt PAT for user %s: %s", user_id, exc)
        if cred.encrypted_access_token:
            try:
                tok = cipher.decrypt(cred.encrypted_access_token, associated_data=user_id)
                if tok and not tok.startswith("gho_demo_"):
                    return tok
            except Exception as exc:
                logger.debug("Failed to decrypt OAuth token for user %s: %s", user_id, exc)
        return None

    token = _extract_live_token(tenant_cred, repo.tenant_id)
    if token:
        return token

    # Fallback: try most recently updated admin/maintainer credential for read-only background sync
    rows = (
        await session.execute(
            select(GitHubCredential, User.id)
            .join(User, User.id == GitHubCredential.user_id)
            .where(User.role.in_(["admin", "maintainer"]))
            .order_by(GitHubCredential.updated_at.desc())
            .limit(5)
        )
    ).all()
    for cred, uid in rows:
        fallback_tok = _extract_live_token(cred, uid)
        if fallback_tok:
            return fallback_tok
    return None


async def apply_pr_terminal_state(
    session: AsyncSession,
    *,
    pr: PullRequestRecord,
    snap: PullRequestSnapshot,
    repo_full_name: str,
    lifecycle: WorkspaceLifecycleService | None = None,
) -> bool:
    """Apply `merged` or `closed` state from GitHub snapshot and destroy any active/suspended workspaces.

    Returns True if the PR transitioned into a terminal state (`merged` / `closed`).
    """
    is_merged = bool(snap.merged or snap.state == "merged" or snap.merged_at)
    is_closed = str(snap.state or "").lower() == "closed"
    if not is_merged and not is_closed:
        return False

    pr.state = "merged" if is_merged else "closed"
    pr.draft = False
    pr.has_conflict = False
    pr.auto_review_eligible_reason = None
    if is_merged:
        if snap.merged_by:
            pr.merged_by_login = snap.merged_by
        parsed_merged_at = _parse_iso_datetime(snap.merged_at)
        if parsed_merged_at is not None:
            pr.merged_at = parsed_merged_at
        elif pr.merged_at is None:
            pr.merged_at = datetime.now(UTC)

    if lifecycle is not None:
        ws_rows = list(
            (
                await session.execute(
                    select(Workspace).where(
                        Workspace.repository_id == pr.repository_id,
                        Workspace.pr_number == pr.pr_number,
                        Workspace.status != WorkspaceStatus.DESTROYED.value,
                    )
                )
            )
            .scalars()
            .all()
        )
        reason = "PR_MERGED" if is_merged else "PR_CLOSED"
        for ws in ws_rows:
            try:
                await lifecycle.destroy_workspace(
                    session, ws, reason=reason, repo_full_name=repo_full_name
                )
            except Exception as ws_exc:
                logger.warning(
                    "Failed to destroy workspace %s after %s#%d became %s: %s",
                    ws.id,
                    repo_full_name,
                    pr.pr_number,
                    pr.state,
                    ws_exc,
                )
    return True


async def reconcile_closed_or_merged_prs(
    session: AsyncSession,
    *,
    repo: Repository,
    live_open_numbers: set[int],
    access_token: str | None,
    lifecycle: WorkspaceLifecycleService | None = None,
    sync_complete: bool = True,
    max_checks: int = 30,
) -> dict[str, int]:
    """Reconcile locally-open PRs that disappeared from GitHub's open PR list (merged or closed on GitHub)."""
    if not sync_complete:
        return {"checked": 0, "merged": 0, "closed": 0}

    stmt = select(PullRequestRecord).where(
        PullRequestRecord.repository_id == repo.id,
        PullRequestRecord.state == "open",
    )
    if live_open_numbers:
        stmt = stmt.where(PullRequestRecord.pr_number.not_in(live_open_numbers))
    missing_open_prs = list(
        (
            await session.execute(
                stmt.order_by(PullRequestRecord.pr_number.desc()).limit(max_checks)
            )
        )
        .scalars()
        .all()
    )
    if not missing_open_prs:
        return {"checked": 0, "merged": 0, "closed": 0}

    checked = 0
    merged_cnt = 0
    closed_cnt = 0

    for idx, pr_rec in enumerate(missing_open_prs):
        if idx > 0:
            await asyncio.sleep(0.35)
        try:
            snap: PullRequestSnapshot | None
            if is_gitlab_repo(repo):
                snap = await fetch_forge_single_pull(
                    repo,
                    pr_rec.pr_number,
                    access_token=access_token,
                    request_timeout=10.0,
                )
            else:
                snap = await fetch_single_pull_state_summary(
                    repo.owner,
                    repo.name,
                    pr_rec.pr_number,
                    access_token=access_token,
                    request_timeout=10.0,
                )
            checked += 1
            if snap is None:
                continue
            changed = await apply_pr_terminal_state(
                session,
                pr=pr_rec,
                snap=snap,
                repo_full_name=repo.full_name,
                lifecycle=lifecycle,
            )
            if changed:
                if pr_rec.state == "merged":
                    merged_cnt += 1
                else:
                    closed_cnt += 1
                logger.info(
                    "Reconciled %s#%d from open -> %s (merged_by=%s)",
                    repo.full_name,
                    pr_rec.pr_number,
                    pr_rec.state,
                    pr_rec.merged_by_login or "-",
                )
        except Exception as exc:
            logger.warning(
                "Failed to reconcile missing open PR %s#%d: %s",
                repo.full_name,
                pr_rec.pr_number,
                exc,
            )

    return {"checked": checked, "merged": merged_cnt, "closed": closed_cnt}


async def sync_open_prs_for_repository(
    db: DatabaseManager,
    *,
    repo: Repository,
    access_token: str | None,
    lifecycle: WorkspaceLifecycleService | None = None,
) -> int:
    """Sync live open PRs (including new PRs, new commits, AND PRs merged/closed on GitHub)."""
    per_page = 100
    max_pages = 5
    snaps = await fetch_forge_open_pulls(
        repo,
        access_token=access_token,
        per_page=per_page,
        max_pages=max_pages,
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

        # Reconcile locally-open PRs that were merged or closed directly on GitHub
        await reconcile_closed_or_merged_prs(
            session,
            repo=repo,
            live_open_numbers={s.number for s in snaps},
            access_token=access_token,
            lifecycle=lifecycle,
            sync_complete=len(snaps) < (per_page * max_pages),
        )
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
        await recover_stale_review_runs(session, timeout_minutes=20)
        inst = await session.get(InstanceConfig, "default")
        budget = await evaluate_instance_budget(session, inst)
        if budget.exceeded:
            logger.warning(
                "Auto-review paused: instance LLM budget exceeded (daily=$%.4f/%s, monthly=$%.4f/%s)",
                budget.daily_spent_usd,
                budget.daily_budget_usd,
                budget.monthly_spent_usd,
                budget.monthly_budget_usd,
            )
            try:
                today_key = datetime.now(UTC).strftime("%Y-%m-%d")
                dispatcher = NotificationDispatcher(
                    cipher=cipher,
                    allow_private_targets=settings.allow_private_webhook_targets,
                )
                await dispatcher.dispatch_event(
                    session,
                    event=NotificationEvent(
                        event_type="budget_alert",
                        title="DeepReviewer Budget Limit Reached (100%)",
                        summary=(
                            f"Background auto-review has been paused to protect your API budget. "
                            f"Daily: ${budget.daily_spent_usd:.2f}, Monthly: ${budget.monthly_spent_usd:.2f}."
                        ),
                        url=build_web_deep_link(settings.web_base_url, "/settings/ai"),
                        severity="critical",
                        fields={
                            "Daily Spend": f"${budget.daily_spent_usd:.2f}",
                            "Monthly Spend": f"${budget.monthly_spent_usd:.2f}",
                        },
                    ),
                    idempotency_key=f"budget_100:{today_key}",
                )
            except Exception as notify_exc:
                logger.debug("Budget 100% alert skipped: %s", notify_exc)
            return {
                "enabled": True,
                "budget_paused": True,
                "budget": budget.to_dict(),
                "reviewed_count": 0,
                "reviewed_prs": [],
                "skipped": 0,
            }

        # Cache-affinity ordering: group by pack_id & repository so consecutive reviews hit the same 24h KV-cache
        repo_stmt = (
            select(Repository)
            .where(Repository.auto_review_enabled.is_(True))
            .order_by(Repository.pack_id.asc(), Repository.full_name.asc())
        )
        if repository_id:
            repo_stmt = repo_stmt.where(Repository.id == repository_id)
        repos = list((await session.execute(repo_stmt)).scalars().all())
        repo_tokens: list[tuple[Repository, str | None]] = []
        for repo in repos:
            tok = await resolve_best_repo_github_token(session, cipher, repo)
            repo_tokens.append((repo, tok))

    reviewed_prs: list[dict[str, Any]] = []
    skipped = 0

    for repo, tok in repo_tokens:
        if len(reviewed_prs) >= limit:
            break

        # 1. Sync latest PRs & reconcile GitHub-merged/closed PRs (works with PAT/OAuth or public fallback)
        try:
            await sync_open_prs_for_repository(
                db,
                repo=repo,
                access_token=tok,
                lifecycle=orchestrator.lifecycle,
            )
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
                    if not await try_acquire_pr_review_advisory_lock(
                        run_sess, repository_id=repo.id, pr_number=pr_number
                    ):
                        logger.info(
                            "Skipping auto-review for %s#%d: advisory lock held by another worker",
                            repo.full_name,
                            pr_number,
                        )
                        continue
                    pr_item = await run_sess.get(PullRequestRecord, pr_id)
                    repo_row = await run_sess.get(Repository, repo.id)
                    if pr_item is None or repo_row is None or pr_item.state != "open" or pr_item.draft:
                        continue

                    # Refresh full CI + timeline + diff right before reviewing
                    repo_api_base = resolve_repo_api_base(
                        repo_row, default_github_api_base=settings.forge_api_base_url
                    )
                    if tok and is_live_forge_pr_url(
                        pr_item.html_url,
                        api_base_url=repo_api_base,
                        forge_type=repo_row.forge_type,
                    ):
                        try:
                            snap, ci_sum, tl_data, raw_diff = await fetch_forge_pull_full_context(
                                repo_row,
                                pr_item.pr_number,
                                access_token=tok,
                                include_diff=True,
                                default_github_api_base=settings.forge_api_base_url,
                                ca_bundle=settings.forge_ca_bundle or None,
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
                    inst_row = await exec_sess.get(InstanceConfig, "default")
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
                        else (
                            cipher.decrypt(
                                inst_row.encrypted_llm_api_key, associated_data="instance:default"
                            )
                            if inst_row and inst_row.encrypted_llm_api_key
                            else None
                        )
                    )
                    resolved_url = (
                        (t_setting.sub2api_base_url if t_setting and t_setting.sub2api_base_url else None)
                        or (inst_row.llm_base_url if inst_row else None)
                    )
                    resolved_overrides = (
                        (t_setting.model_overrides_json if t_setting and t_setting.model_overrides_json else None)
                        or (inst_row.model_overrides_json if inst_row else None)
                    )
                    repo_web_base = resolve_repo_web_base(
                        repo_row, default_github_api_base=settings.forge_api_base_url
                    )
                    gw = build_forge_client(
                        repo_row,
                        access_token=tok,
                        default_github_api_base=settings.forge_api_base_url,
                        ca_bundle=settings.forge_ca_bundle or None,
                    )
                    try:
                        await orchestrator.execute_review_run(
                            exec_sess,
                            review_run=run_row,
                            repository=repo_row,
                            repo_url=repo_row.clone_url
                            or f"{repo_web_base}/{repo_row.full_name}.git",
                            pr_ref=None,
                            pr_labels=pr_row.labels_json or [],
                            github_gateway=gw,
                            pr_timeline=pr_row.timeline_json or {},
                            tenant_sub2api_url=resolved_url,
                            tenant_sub2api_key=custom_key,
                            model_overrides=resolved_overrides,
                            provider_preset=inst_row.llm_provider_preset if inst_row else None,
                            llm_tier=inst_row.llm_tier if inst_row else None,
                            git_access_token=tok,
                        )
                    finally:
                        if gw is not None:
                            await gw.aclose()
                    if pr_row.head_sha:
                        run_row.head_sha = pr_row.head_sha
                    await exec_sess.flush()

                    # Dispatch high-signal review_draft_ready notification (idempotent per run_id)
                    try:
                        dispatcher = NotificationDispatcher(
                            cipher=cipher,
                            allow_private_targets=settings.allow_private_webhook_targets,
                        )
                        await dispatcher.dispatch_event(
                            exec_sess,
                            event=NotificationEvent(
                                event_type="review_draft_ready",
                                title=f"Review Draft Ready: {repo_row.full_name}#{pr_row.pr_number}",
                                summary=f"{pr_row.title} — Verdict: {run_row.merge_verdict}",
                                url=build_web_deep_link(settings.web_base_url, f"/prs/{pr_row.id}"),
                                repo_full_name=repo_row.full_name,
                                severity=(
                                    "warning"
                                    if run_row.merge_verdict
                                    in {"NEEDS_AUTHOR_CHANGES", "ARCHITECTURE_HIGH_RISK", "CONFLICT_OR_CI_BLOCKED"}
                                    else "info"
                                ),
                                fields={
                                    "Verdict": str(run_row.merge_verdict),
                                    "Cost": f"${float(run_row.estimated_cost_usd or 0.0):.3f}",
                                    "Author": f"@{pr_row.author_login}",
                                },
                            ),
                            idempotency_key=f"review_draft:{run_row.id}",
                            repository_id=repo_row.id,
                        )
                    except Exception as notify_exc:
                        logger.debug("Review draft notification skipped: %s", notify_exc)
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
