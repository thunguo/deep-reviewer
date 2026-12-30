"""Daily PR Patrol engine and DBOS durable workflow/cron definitions."""

from __future__ import annotations

import asyncio
import logging
import random
from datetime import UTC, datetime
from typing import Any

import httpx
from dbos import DBOS, DBOSConfig, Queue  # noqa: F401
from reviewer_core.agent import (
    ReviewPipelineOrchestrator,
    apply_pr_terminal_state,
    diagnose_pr_ci_and_persist,
    is_ci_diagnosis_fresh,
    preserve_fresh_diagnosis,
    recover_stale_review_runs,
    resolve_best_repo_github_token,
    run_proactive_auto_review_batch,
)
from reviewer_core.config import Settings
from reviewer_core.forge import build_httpx_ssl_verify, normalize_github_api_base
from reviewer_core.forge.dispatch import (
    build_forge_client,
    fetch_forge_pull_full_context,
    is_gitlab_repo,
    resolve_repo_api_base,
)
from reviewer_core.forge.gitlab import GitLabForgeProvider
from reviewer_core.github_gateway import (
    GitHubGateway,
    NoMergeGuardTransport,
    PullRequestSnapshot,
    fetch_public_or_authed_open_pulls,
)
from reviewer_core.notifications import (
    NotificationDispatcher,
    NotificationEvent,
    build_web_deep_link,
)
from reviewer_core.persistence import (
    DatabaseManager,
    PatrolReport,
    PullRequestRecord,
    Repository,
    RepoSkillProfile,
    Workspace,
    WorkspaceStatus,
    prune_expired_operational_data,
)
from reviewer_core.sandbox import WorkspaceLifecycleService
from reviewer_core.security import TokenCipher
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pack_sdk import PackRegistry, validate_release_note_block, validate_wip_title

logger = logging.getLogger(__name__)


class PatrolService:
    """Scans open PRs for conflicts, failing CI, missing bilingual release-notes, and WIP blockers."""

    def __init__(
        self,
        *,
        pack_registry: PackRegistry,
        cipher: TokenCipher,
        web_base_url: str = "http://localhost:3000",
    ) -> None:
        self.pack_registry = pack_registry
        self.cipher = cipher
        self.web_base_url = web_base_url

    async def run_patrol_for_repo(
        self,
        session: AsyncSession,
        *,
        repository: Repository,
        github_gateway: GitHubGateway | GitLabForgeProvider | None = None,
        mock_prs: list[PullRequestSnapshot] | None = None,
    ) -> PatrolReport:
        profile_row = (
            await session.execute(
                select(RepoSkillProfile).where(RepoSkillProfile.repository_id == repository.id).limit(1)
            )
        ).scalar_one_or_none()
        bootstrapped_dict = (
            {
                "pack_yaml": profile_row.pack_yaml,
                "rubric_md": profile_row.rubric_markdown,
                "skills_json": profile_row.skills_json,
            }
            if profile_row is not None
            else None
        )
        pack = self.pack_registry.resolve_effective_pack(
            repository.full_name,
            preferred_pack_id=repository.pack_id,
            bootstrapped_profile=bootstrapped_dict,
        )

        prs: list[PullRequestSnapshot] = []
        if mock_prs is not None:
            prs = mock_prs
        elif isinstance(github_gateway, GitLabForgeProvider) or (
            github_gateway is not None and is_gitlab_repo(repository)
        ):
            prs = await github_gateway.list_open_pulls(repository.owner, repository.name, per_page=50)
        elif github_gateway is not None:
            # Prefer GraphQL open-PR scan so real `mergeable=CONFLICTING` & CI rollup are populated in 1 call
            gh_token = github_gateway._client.headers.get("Authorization", "").replace("Bearer ", "").strip()
            repo_api_base = normalize_github_api_base(repository.forge_api_base_url)
            try:
                prs = await fetch_public_or_authed_open_pulls(
                    repository.owner,
                    repository.name,
                    access_token=gh_token or None,
                    per_page=100,
                    max_pages=5,
                    request_timeout=15.0,
                    api_base=repo_api_base,
                )
            except Exception as exc:
                logger.debug("GraphQL patrol fetch fallback to REST: %s", exc)
                prs = await github_gateway.list_open_pulls(repository.owner, repository.name, per_page=50)

        items: list[dict[str, Any]] = []
        conflicted_count = 0
        ci_failing_count = 0
        missing_rn_count = 0

        for pr in prs:
            has_conflict = pr.mergeable is False or pr.mergeable_state == "dirty"
            if has_conflict:
                conflicted_count += 1

            ci_overall = pr.ci_status_hint or "unknown"
            failing_checks: list[str] = []
            if pr.ci_summary_hint:
                ci_overall = str(pr.ci_summary_hint.get("overall") or ci_overall)
                failing_checks = [
                    str(f.get("name") or "")
                    for f in (pr.ci_summary_hint.get("failing") or [])
                    if isinstance(f, dict)
                ]
            elif github_gateway is not None and pr.head_sha:
                try:
                    ci = await github_gateway.get_ci_summary(repository.owner, repository.name, pr.head_sha)
                    ci_overall = ci.get("overall", ci_overall)
                    failing_checks = [f["name"] for f in ci.get("failing", [])]
                except Exception as exc:
                    logger.warning("Patrol CI fetch failed for %s#%d: %s", repository.full_name, pr.number, exc)
            if ci_overall == "failing":
                ci_failing_count += 1

            rn_issues = (
                validate_release_note_block(pr.body)
                if pack.manifest.has_norm_rule("release_note_block")
                else []
            )
            wip_issues = (
                validate_wip_title(pr.title, pr.labels)
                if pack.manifest.has_norm_rule("wip_title_block")
                else []
            )
            if rn_issues:
                missing_rn_count += 1

            risk_flags: list[str] = []
            if has_conflict:
                risk_flags.append("MERGE_CONFLICT")
            if ci_overall == "failing":
                risk_flags.append("CI_FAILING")
            if rn_issues:
                risk_flags.append("MISSING_RELEASE_NOTE")
            if wip_issues:
                risk_flags.append("WIP_BLOCKED")

            items.append(
                {
                    "pr_number": pr.number,
                    "title": pr.title,
                    "author": pr.author,
                    "html_url": pr.html_url,
                    "base_branch": pr.base_branch,
                    "head_sha": pr.head_sha,
                    "has_conflict": has_conflict,
                    "ci_status": ci_overall,
                    "failing_checks": failing_checks,
                    "missing_release_note": bool(rn_issues),
                    "wip_blocked": bool(wip_issues),
                    "risk_flags": risk_flags,
                    "updated_at": pr.updated_at,
                }
            )

        today = datetime.now(UTC).strftime("%Y-%m-%d")
        summary_lines = [
            f"## Daily PR Patrol Digest — `{repository.full_name}` ({today})",
            f"- **Open PRs Scanned**: {len(prs)}",
            f"- **Merge Conflicts**: {conflicted_count}",
            f"- **CI Failing**: {ci_failing_count}",
            f"- **Missing/Invalid `release-note`**: {missing_rn_count}",
        ]
        if items:
            summary_lines.append("\n### Actionable PRs")
            for it in items:
                flags = ", ".join(it["risk_flags"]) or "HEALTHY"
                summary_lines.append(f"- **#{it['pr_number']}** `{it['title']}` (@{it['author']}) — `{flags}`")

        report = PatrolReport(
            tenant_id=repository.tenant_id,
            repository_id=repository.id,
            patrol_date=today,
            total_open_prs=len(prs),
            conflicted_prs_count=conflicted_count,
            ci_failing_prs_count=ci_failing_count,
            missing_release_note_count=missing_rn_count,
            summary_markdown="\n".join(summary_lines),
            items_json=items,
        )
        session.add(report)
        await session.flush()

        # Dispatch high-signal daily patrol summary notification (idempotent per repo+date)
        try:
            from reviewer_core.config import get_settings

            dispatcher = NotificationDispatcher(
                cipher=self.cipher,
                allow_private_targets=get_settings().allow_private_webhook_targets,
            )
            await dispatcher.dispatch_event(
                session,
                event=NotificationEvent(
                    event_type="patrol_summary",
                    title=f"Daily PR Patrol — {repository.full_name} ({today})",
                    summary=(
                        f"Scanned {len(prs)} open PR(s): {conflicted_count} conflict(s), "
                        f"{ci_failing_count} CI failing, {missing_rn_count} missing release-note."
                    ),
                    repo_full_name=repository.full_name,
                    url=build_web_deep_link(self.web_base_url, "/patrol"),
                    severity="warning" if (conflicted_count or ci_failing_count) else "info",
                    fields={
                        "Open PRs": str(len(prs)),
                        "Conflicts": str(conflicted_count),
                        "CI Failing": str(ci_failing_count),
                    },
                ),
                idempotency_key=f"patrol:{repository.id}:{today}",
                repository_id=repository.id,
            )
        except Exception as notify_exc:
            logger.debug("Patrol notification dispatch skipped: %s", notify_exc)
        return report


class StaggeredPRMergePoller:
    """Webhook-free staggered PR merge-state poller for Apache/* repositories.

    Spreads GitHub API checks across time (`stagger_seconds` + jitter), uses `If-None-Match`
    ETag caching (304 responses consume zero GitHub rate-limit quota), and stops early if
    `X-RateLimit-Remaining` drops below `min_rate_limit`. Immediately destroys suspended/active
    48h sandboxes as soon as a PR is detected as merged or closed.
    """

    def __init__(
        self,
        *,
        cipher: TokenCipher,
        stagger_seconds: float = 15.0,
        min_rate_limit: int = 100,
    ) -> None:
        self.cipher = cipher
        self.stagger_seconds = max(0.0, stagger_seconds)
        self.min_rate_limit = max(0, min_rate_limit)
        self._etag_cache: dict[str, str] = {}

    async def _fetch_pr_state(
        self,
        *,
        owner: str,
        repo: str,
        pr_number: int,
        access_token: str | None = None,
        client: httpx.AsyncClient | None = None,
        api_base: str | None = None,
        ca_bundle: str | None = None,
    ) -> tuple[str, dict[str, Any] | None, int | None]:
        """Return `(status_kind, payload_or_none, remaining_quota)` where status_kind is `ok`|`not_modified`|`rate_limited`|`error`."""
        resolved_base = normalize_github_api_base(api_base)
        path = f"/repos/{owner}/{repo}/pulls/{pr_number}"
        cache_key = f"{resolved_base}|{owner}/{repo}#{pr_number}"
        headers: dict[str, str] = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "DeepReviewer-Cloud/1.0",
        }
        if access_token and not access_token.startswith("gho_demo_"):
            headers["Authorization"] = f"Bearer {access_token}"
        if cache_key in self._etag_cache:
            headers["If-None-Match"] = self._etag_cache[cache_key]

        owns_client = client is None
        http_client = client or httpx.AsyncClient(
            base_url=resolved_base,
            transport=NoMergeGuardTransport(),
            verify=build_httpx_ssl_verify(ca_bundle),
            timeout=15.0,
        )
        try:
            resp = await http_client.get(path, headers=headers)
            if resp.status_code == 401 and "Authorization" in headers:
                logger.warning(
                    "PR merge poll got 401 for %s#%d; retrying unauthenticated",
                    f"{owner}/{repo}",
                    pr_number,
                )
                anon_headers = {k: v for k, v in headers.items() if k != "Authorization"}
                resp = await http_client.get(path, headers=anon_headers)
            rem_hdr = resp.headers.get("x-ratelimit-remaining")
            remaining = int(rem_hdr) if (rem_hdr and rem_hdr.isdigit()) else None

            if resp.status_code == 304:
                return "not_modified", None, remaining
            if resp.status_code in {403, 429} and (
                remaining == 0 or "rate limit" in resp.text.lower() or resp.status_code == 429
            ):
                return "rate_limited", None, remaining
            if resp.status_code != 200:
                logger.debug(
                    "PR merge poll HTTP %s for %s#%d", resp.status_code, f"{owner}/{repo}", pr_number
                )
                return "error", None, remaining

            etag = resp.headers.get("etag")
            if etag:
                self._etag_cache[cache_key] = etag
            return "ok", resp.json(), remaining
        finally:
            if owns_client:
                await http_client.aclose()

    async def poll_active_workspaces(
        self,
        session: AsyncSession,
        *,
        lifecycle: WorkspaceLifecycleService,
        stagger_override_seconds: float | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Check every non-destroyed PR workspace with staggered spacing and destroy merged/closed ones."""
        ws_rows = list(
            (
                await session.execute(
                    select(Workspace)
                    .where(Workspace.status != WorkspaceStatus.DESTROYED.value)
                    .order_by(Workspace.updated_at.asc())
                )
            )
            .scalars()
            .all()
        )
        if not ws_rows:
            return {
                "checked_count": 0,
                "not_modified_count": 0,
                "destroyed_workspace_ids": [],
                "merged_prs": [],
                "closed_prs": [],
                "rate_limit_stopped": False,
                "stagger_seconds": self.stagger_seconds,
            }

        repo_ids = list({w.repository_id for w in ws_rows})
        repos = {
            r.id: r
            for r in (
                await session.execute(select(Repository).where(Repository.id.in_(repo_ids)))
            )
            .scalars()
            .all()
        }

        # Group non-destroyed workspaces by `(repository_id, pr_number)` so we never query the same PR twice
        grouped: dict[tuple[str, int], list[Workspace]] = {}
        for ws in ws_rows:
            grouped.setdefault((ws.repository_id, ws.pr_number), []).append(ws)

        effective_stagger = (
            self.stagger_seconds if stagger_override_seconds is None else max(0.0, stagger_override_seconds)
        )
        checked_count = 0
        not_modified_count = 0
        destroyed_ids: list[str] = []
        merged_prs: list[str] = []
        closed_prs: list[str] = []
        rate_limit_stopped = False

        # Cache decrypted tokens per `(tenant_id, forge_type)` for this poll cycle
        token_cache: dict[tuple[str, str], str | None] = {}

        for idx, ((repo_id, pr_number), workspaces) in enumerate(grouped.items()):
            repo = repos.get(repo_id)
            if repo is None:
                continue

            if idx > 0 and effective_stagger > 0:
                jitter = random.uniform(0.0, min(3.0, effective_stagger * 0.2))  # noqa: S311
                await asyncio.sleep(effective_stagger + jitter)

            tok_key = (repo.tenant_id, (repo.forge_type or "github").strip().lower())
            if tok_key not in token_cache:
                token_cache[tok_key] = await resolve_best_repo_github_token(
                    session, self.cipher, repo
                )

            status_kind: str
            data: dict[str, Any] | None
            remaining: int | None
            if is_gitlab_repo(repo):
                gl_tok = token_cache[tok_key]
                if not gl_tok:
                    continue
                try:
                    async with GitLabForgeProvider(
                        gl_tok,
                        api_base_url=resolve_repo_api_base(repo),
                    ) as gl:
                        snap = await gl.get_pull_request(repo.owner, repo.name, pr_number)
                    status_kind = "ok"
                    data = {
                        "merged": snap.merged,
                        "merged_at": snap.merged_at,
                        "state": snap.state,
                        "merged_by": {"login": snap.merged_by} if snap.merged_by else None,
                        "head": {"sha": snap.head_sha},
                        "mergeable": snap.mergeable,
                        "mergeable_state": snap.mergeable_state,
                    }
                    remaining = None
                except Exception as gl_exc:
                    logger.debug(
                        "GitLab MR merge poll failed for %s!%d: %s",
                        repo.full_name,
                        pr_number,
                        gl_exc,
                    )
                    status_kind, data, remaining = "error", None, None
            else:
                status_kind, data, remaining = await self._fetch_pr_state(
                    owner=repo.owner,
                    repo=repo.name,
                    pr_number=pr_number,
                    access_token=token_cache[tok_key],
                    client=http_client,
                    api_base=repo.forge_api_base_url,
                )
            checked_count += 1

            if status_kind == "rate_limited":
                logger.warning(
                    "GitHub rate limit reached while polling %s#%d; stopping batch early",
                    repo.full_name,
                    pr_number,
                )
                rate_limit_stopped = True
                break

            if status_kind == "not_modified":
                not_modified_count += 1
            elif status_kind == "ok" and data is not None:
                is_merged = bool(data.get("merged") or data.get("merged_at"))
                state = str(data.get("state") or "open")
                pr_rec = (
                    await session.execute(
                        select(PullRequestRecord).where(
                            PullRequestRecord.repository_id == repo.id,
                            PullRequestRecord.pr_number == pr_number,
                        )
                    )
                ).scalar_one_or_none()

                if is_merged or state == "closed":
                    reason = "PR_MERGED" if is_merged else "PR_CLOSED"
                    for ws in workspaces:
                        await lifecycle.destroy_workspace(
                            session, ws, reason=reason, repo_full_name=repo.full_name
                        )
                        destroyed_ids.append(ws.id)
                    if pr_rec is not None:
                        pr_rec.state = "merged" if is_merged else "closed"
                        if is_merged:
                            merged_by = (data.get("merged_by") or {}).get("login")
                            if merged_by:
                                pr_rec.merged_by_login = str(merged_by)
                            pr_rec.merged_at = datetime.now(UTC)
                    tag = f"{repo.full_name}#{pr_number}"
                    if is_merged:
                        merged_prs.append(tag)
                    else:
                        closed_prs.append(tag)
                elif pr_rec is not None:
                    head_sha = str((data.get("head") or {}).get("sha") or "")
                    if head_sha:
                        pr_rec.head_sha = head_sha
                    if data.get("mergeable") is not None:
                        pr_rec.has_conflict = (
                            data.get("mergeable") is False
                            or str(data.get("mergeable_state") or "") == "dirty"
                        )

            if remaining is not None and remaining < self.min_rate_limit:
                logger.info(
                    "GitHub rate-limit floor reached (remaining=%d < %d); deferring remaining PRs to next cycle",
                    remaining,
                    self.min_rate_limit,
                )
                rate_limit_stopped = True
                break

        await session.flush()
        return {
            "checked_count": checked_count,
            "not_modified_count": not_modified_count,
            "destroyed_workspace_ids": destroyed_ids,
            "merged_prs": merged_prs,
            "closed_prs": closed_prs,
            "rate_limit_stopped": rate_limit_stopped,
            "stagger_seconds": effective_stagger,
        }


class DBOSRuntimeController:
    """Initializes DBOS on PostgreSQL for durable review queues, 48h TTL reaping, and daily PR patrol."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.launched = False
        self.review_queue: Queue | None = None

    async def init_and_launch_async(
        self,
        *,
        db: DatabaseManager,
        lifecycle: WorkspaceLifecycleService,
        patrol_service: PatrolService,
        cipher: TokenCipher,
        orchestrator: ReviewPipelineOrchestrator | None = None,
    ) -> bool:
        """Configure and launch DBOS against PostgreSQL inside an async runtime."""
        if not self.settings.dbos_database_url.startswith(("postgres://", "postgresql://")):
            logger.info("Skipping DBOS launch (non-PostgreSQL database URL)")
            return False
        if self.launched:
            return True

        config: DBOSConfig = {
            "name": "deepreviewer",
            "system_database_url": self.settings.dbos_database_url,
        }
        DBOS(config=config)

        @DBOS.workflow()
        async def reap_expired_workspaces_cron(scheduled_time: datetime, _context: Any) -> None:
            async with db.session() as session:
                destroyed = await lifecycle.reap_expired_workspaces(session, now=scheduled_time)
                logger.info("DBOS 48h TTL reaper ran at %s; destroyed %d workspace(s)", scheduled_time, len(destroyed))

        @DBOS.workflow()
        async def daily_pr_patrol_cron(scheduled_time: datetime, _context: Any) -> None:
            count = 0
            ca_bundle = self.settings.forge_ca_bundle or None
            async with db.session() as session:
                repos = list((await session.execute(select(Repository).where(Repository.patrol_enabled.is_(True)))).scalars().all())
                for repo in repos:
                    token = await resolve_best_repo_github_token(session, cipher, repo)
                    if not token:
                        continue
                    gw = build_forge_client(
                        repo,
                        access_token=token,
                        default_github_api_base=self.settings.forge_api_base_url,
                        ca_bundle=ca_bundle,
                    )
                    if gw is None:
                        continue
                    async with gw:
                        await patrol_service.run_patrol_for_repo(session, repository=repo, github_gateway=gw)
                        count += 1
            logger.info("DBOS daily PR patrol ran at %s; scanned %d repos", scheduled_time, count)

        @DBOS.workflow()
        async def stale_review_run_reaper_cron(scheduled_time: datetime, _context: Any) -> None:
            async with db.session() as session:
                recovered = await recover_stale_review_runs(
                    session, timeout_minutes=20, now=scheduled_time
                )
                if recovered:
                    logger.warning(
                        "DBOS stale review reaper recovered %d stuck run(s) at %s",
                        len(recovered),
                        scheduled_time,
                    )

        merge_poller = StaggeredPRMergePoller(
            cipher=cipher,
            stagger_seconds=self.settings.pr_merge_poll_stagger_seconds,
            min_rate_limit=self.settings.pr_merge_poll_min_rate_limit,
        )

        @DBOS.workflow()
        async def staggered_pr_merge_poller_cron(scheduled_time: datetime, _context: Any) -> None:
            async with db.session() as session:
                summary = await merge_poller.poll_active_workspaces(
                    session, lifecycle=lifecycle
                )
                logger.info(
                    "DBOS staggered PR merge poller ran at %s: checked=%d, 304=%d, destroyed=%d, rate_limit_stopped=%s",
                    scheduled_time,
                    summary["checked_count"],
                    summary["not_modified_count"],
                    len(summary["destroyed_workspace_ids"]),
                    summary["rate_limit_stopped"],
                )

        @DBOS.workflow()
        async def staggered_pr_context_and_ci_diagnosis_cron(
            scheduled_time: datetime, _context: Any
        ) -> None:
            """Webhook-free staggered background sync of open PR CI/timeline + proactive AI CI failure diagnosis."""
            enriched = 0
            diagnosed = 0
            ca_bundle = self.settings.forge_ca_bundle or None
            async with db.session() as session:
                repos = list((await session.execute(select(Repository))).scalars().all())
                repo_tasks: list[tuple[Repository, str | None]] = []
                for repo in repos:
                    tok = await resolve_best_repo_github_token(session, cipher, repo)
                    repo_tasks.append((repo, tok))

            for repo_obj, tok in repo_tasks:
                repo_id, owner, name = repo_obj.id, repo_obj.owner, repo_obj.name
                async with db.session() as sess:
                    open_prs = list(
                        (
                            await sess.execute(
                                select(PullRequestRecord)
                                .where(
                                    PullRequestRecord.repository_id == repo_id,
                                    PullRequestRecord.state == "open",
                                )
                                .order_by(PullRequestRecord.pr_number.desc())
                            )
                        )
                        .scalars()
                        .all()
                    )
                    items = [
                        (p.id, p.pr_number, p.head_sha, dict(p.ci_summary_json or {}))
                        for p in open_prs
                    ]

                for idx, (pid, pr_num, head_sha, old_ci) in enumerate(items):
                    if idx > 0:
                        await asyncio.sleep(4.0 + random.uniform(0.0, 2.0))  # noqa: S311
                    try:
                        snap, ci_sum, tl_data, fetched_diff = await fetch_forge_pull_full_context(
                            repo_obj,
                            pr_num,
                            access_token=tok,
                            include_diff=False,
                            default_github_api_base=self.settings.forge_api_base_url,
                            ca_bundle=ca_bundle,
                            request_timeout=12.0,
                        )
                        new_sha = snap.head_sha or head_sha
                        merged_ci = preserve_fresh_diagnosis(ci_sum, old_ci, head_sha=new_sha)
                        async with db.session() as up_sess:
                            pr_row = await up_sess.get(PullRequestRecord, pid)
                            if pr_row is not None:
                                is_terminal = await apply_pr_terminal_state(
                                    up_sess,
                                    pr=pr_row,
                                    snap=snap,
                                    repo_full_name=f"{owner}/{name}",
                                    lifecycle=lifecycle,
                                )
                                if not is_terminal:
                                    pr_row.state = "merged" if snap.merged else snap.state
                                if new_sha and pr_row.head_sha != new_sha:
                                    pr_row.head_sha = new_sha
                                    pr_row.raw_diff_cache = ""
                                if not is_terminal and snap.mergeable is not None:
                                    pr_row.has_conflict = (
                                        snap.mergeable is False or snap.mergeable_state == "dirty"
                                    )
                                pr_row.ci_status = str(merged_ci.get("overall") or pr_row.ci_status)
                                pr_row.ci_summary_json = merged_ci
                                pr_row.timeline_json = tl_data
                                if fetched_diff and not pr_row.raw_diff_cache:
                                    pr_row.raw_diff_cache = fetched_diff
                                await up_sess.flush()
                        enriched += 1

                        if (
                            snap.state == "open"
                            and int(merged_ci.get("failing_count") or 0) > 0
                            and not is_ci_diagnosis_fresh(merged_ci, head_sha=new_sha)
                        ):
                            await diagnose_pr_ci_and_persist(
                                db=db,
                                settings=self.settings,
                                cipher=cipher,
                                pack_registry=patrol_service.pack_registry,
                                pr_id=pid,
                                access_token=tok,
                            )
                            diagnosed += 1
                    except Exception as exc:
                        logger.debug(
                            "Staggered context/CI poll skipped for %s/%s#%d: %s",
                            owner,
                            name,
                            pr_num,
                            exc,
                        )
            logger.info(
                "DBOS staggered PR context & CI diagnosis ran at %s: enriched=%d, diagnosed=%d",
                scheduled_time,
                enriched,
                diagnosed,
            )

        @DBOS.workflow()
        async def data_retention_pruner_cron(
            scheduled_time: datetime, _context: Any
        ) -> None:
            async with db.session() as session:
                res = await prune_expired_operational_data(session)
            logger.info(
                "DBOS data retention pruner ran at %s: %s",
                scheduled_time,
                res.to_dict(),
            )

        @DBOS.workflow()
        async def staggered_proactive_auto_review_cron(
            scheduled_time: datetime, _context: Any
        ) -> None:
            if orchestrator is None or not self.settings.auto_review_enabled:
                return
            result = await run_proactive_auto_review_batch(
                db=db,
                settings=self.settings,
                cipher=cipher,
                orchestrator=orchestrator,
            )
            logger.info(
                "DBOS proactive auto-review ran at %s: reviewed=%d, skipped=%d",
                scheduled_time,
                result.get("reviewed_count", 0),
                result.get("skipped", 0),
            )

        DBOS.launch()
        self.review_queue = await DBOS.register_queue_async(
            "pr_reviews",
            concurrency=self.settings.max_concurrent_reviews,
        )
        schedules: list[Any] = [
            {
                "schedule_name": "workspace-48h-ttl-reaper",
                "workflow_fn": reap_expired_workspaces_cron,
                "schedule": "0 * * * *",
                "context": None,
            },
            {
                "schedule_name": "stale-review-run-reaper",
                "workflow_fn": stale_review_run_reaper_cron,
                "schedule": "*/10 * * * *",
                "context": None,
            },
            {
                "schedule_name": "staggered-pr-merge-poller",
                "workflow_fn": staggered_pr_merge_poller_cron,
                "schedule": self.settings.pr_merge_poll_cron,
                "context": None,
            },
            {
                "schedule_name": "staggered-pr-context-and-ci-diagnosis",
                "workflow_fn": staggered_pr_context_and_ci_diagnosis_cron,
                "schedule": "*/30 * * * *",
                "context": None,
            },
            {
                "schedule_name": "daily-pr-patrol",
                "workflow_fn": daily_pr_patrol_cron,
                "schedule": self.settings.default_patrol_cron,
                "context": None,
            },
            {
                "schedule_name": "data-retention-pruner",
                "workflow_fn": data_retention_pruner_cron,
                "schedule": "0 3 * * *",
                "context": None,
            },
        ]
        if orchestrator is not None and self.settings.auto_review_enabled:
            schedules.append(
                {
                    "schedule_name": "staggered-proactive-auto-review",
                    "workflow_fn": staggered_proactive_auto_review_cron,
                    "schedule": self.settings.auto_review_cron,
                    "context": None,
                }
            )
        await DBOS.apply_schedules_async(schedules)
        self.launched = True
        logger.info("DBOS durable workflow engine launched against PostgreSQL with dynamic schedules")
        return True

    def shutdown(self) -> None:
        if self.launched:
            try:
                DBOS.destroy()
            except Exception as exc:
                logger.warning("DBOS shutdown warning: %s", exc)
            self.launched = False
