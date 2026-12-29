"""Optional GitHub Webhook receiver (zero-webhook ETag polling remains default first-class).

Supports both per-repository encrypted `webhook_secret` (`webhook_enabled=True`) and legacy global
`GITHUB_WEBHOOK_SECRET`. On PR open/synchronize/ready_for_review, upserts the PR record immediately
and schedules a budget-guarded background draft auto-review (never auto-publishes to GitHub).
On PR close/merge, updates PR state and destroys suspended workspaces immediately.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from reviewer_core.agent import run_proactive_auto_review_batch
from reviewer_core.forge import derive_forge_web_base
from reviewer_core.persistence import PullRequestRecord, Repository
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import AppContainer, get_container, get_db_session

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])
logger = logging.getLogger(__name__)
_WEBHOOK_BG_TASKS: set[asyncio.Task[Any]] = set()


def verify_github_signature(secret: str, payload: bytes, signature_header: str | None) -> bool:
    if not secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)


def _schedule_webhook_auto_review(container: AppContainer, *, repository_id: str) -> None:
    async def _runner() -> None:
        try:
            await run_proactive_auto_review_batch(
                db=container.db,
                settings=container.settings,
                cipher=container.cipher,
                orchestrator=container.orchestrator,
                repository_id=repository_id,
                max_prs=1,
            )
        except Exception as exc:
            logger.warning("Webhook-triggered auto-review failed for repo %s: %s", repository_id, exc)

    task = asyncio.create_task(_runner())
    _WEBHOOK_BG_TASKS.add(task)
    task.add_done_callback(_WEBHOOK_BG_TASKS.discard)


@router.post("/github")
async def github_webhook(
    request: Request,
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    x_github_event: Annotated[str | None, Header(alias="X-GitHub-Event")] = None,
    x_hub_signature_256: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
) -> dict[str, Any]:
    raw_body = await request.body()
    payload = await request.json()
    repo_obj = payload.get("repository") or {}
    repo_full_name = str(repo_obj.get("full_name") or "").strip()

    # Check per-repository opt-in webhook config first; fall back to global secret for legacy compatibility
    repo_row: Repository | None = None
    if repo_full_name:
        repo_row = (
            await session.execute(
                select(Repository).where(Repository.full_name == repo_full_name).limit(1)
            )
        ).scalar_one_or_none()

    effective_secret = container.settings.github_webhook_secret
    if repo_row is not None:
        if repo_row.webhook_enabled and repo_row.encrypted_webhook_secret:
            effective_secret = container.cipher.decrypt(
                repo_row.encrypted_webhook_secret,
                associated_data=f"repo:{repo_row.full_name}",
            )
        elif not repo_row.webhook_enabled and not container.settings.github_webhook_secret:
            return {
                "ok": True,
                "action": "ignored_webhook_disabled",
                "mode": "zero_webhook_polling",
                "repository": repo_full_name,
            }

    if not verify_github_signature(effective_secret, raw_body, x_hub_signature_256):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook signature",
        )

    if x_github_event == "pull_request":
        action = str(payload.get("action") or "")
        pr_payload = payload.get("pull_request") or {}
        pr_number = int(pr_payload.get("number") or 0)
        merged = bool(pr_payload.get("merged", False))

        if action == "closed" and repo_full_name and pr_number > 0:
            if repo_row is not None:
                pr_rec = (
                    await session.execute(
                        select(PullRequestRecord).where(
                            PullRequestRecord.repository_id == repo_row.id,
                            PullRequestRecord.pr_number == pr_number,
                        )
                    )
                ).scalar_one_or_none()
                if pr_rec is not None:
                    pr_rec.state = "merged" if merged else "closed"
                    if merged:
                        merged_by = (pr_payload.get("merged_by") or {}).get("login")
                        if merged_by:
                            pr_rec.merged_by_login = str(merged_by)
                        pr_rec.merged_at = datetime.now(UTC)
                    await session.flush()

            destroyed = await container.lifecycle.destroy_for_closed_pr(
                session,
                repo_full_name=repo_full_name,
                pr_number=pr_number,
                merged=merged,
            )
            return {
                "ok": True,
                "action": "workspaces_destroyed",
                "reason": "PR_MERGED" if merged else "PR_CLOSED",
                "destroyed_workspace_ids": destroyed,
            }

        if (
            action in {"opened", "reopened", "synchronize", "ready_for_review"}
            and repo_full_name
            and pr_number > 0
        ):
            queued_auto_review = False
            if repo_row is not None:
                head_obj = pr_payload.get("head") or {}
                base_obj = pr_payload.get("base") or {}
                author_obj = pr_payload.get("user") or {}
                web_base = derive_forge_web_base(
                    repo_row.forge_api_base_url or container.settings.forge_api_base_url
                )
                is_draft = bool(pr_payload.get("draft", False))
                head_sha = str(head_obj.get("sha") or "")
                base_sha = str(base_obj.get("sha") or "")

                pr_rec = (
                    await session.execute(
                        select(PullRequestRecord).where(
                            PullRequestRecord.repository_id == repo_row.id,
                            PullRequestRecord.pr_number == pr_number,
                        )
                    )
                ).scalar_one_or_none()
                if pr_rec is None:
                    pr_rec = PullRequestRecord(
                        repository_id=repo_row.id,
                        pr_number=pr_number,
                        title=str(pr_payload.get("title") or f"PR #{pr_number}"),
                        body=str(pr_payload.get("body") or ""),
                        author_login=str(author_obj.get("login") or "contributor"),
                        author_avatar_url=str(author_obj.get("avatar_url") or ""),
                        state="open",
                        draft=is_draft,
                        html_url=str(
                            pr_payload.get("html_url")
                            or f"{web_base}/{repo_row.full_name}/pull/{pr_number}"
                        ),
                        base_branch=str(base_obj.get("ref") or repo_row.default_branch),
                        base_sha=base_sha,
                        head_branch=str(head_obj.get("ref") or ""),
                        head_sha=head_sha,
                        head_repo_full_name=str(
                            (head_obj.get("repo") or {}).get("full_name") or ""
                        ),
                    )
                    session.add(pr_rec)
                else:
                    pr_rec.state = "open"
                    pr_rec.draft = is_draft
                    if pr_payload.get("title"):
                        pr_rec.title = str(pr_payload["title"])
                    if pr_payload.get("body") is not None:
                        pr_rec.body = str(pr_payload["body"])
                    if head_sha and head_sha != pr_rec.head_sha:
                        pr_rec.head_sha = head_sha
                        pr_rec.raw_diff_cache = ""
                    if base_sha:
                        pr_rec.base_sha = base_sha
                await session.flush()

                if (
                    repo_row.auto_review_enabled
                    and not is_draft
                    and not bool(payload.get("_skip_bg_review"))
                ):
                    _schedule_webhook_auto_review(container, repository_id=repo_row.id)
                    queued_auto_review = True

            return {
                "ok": True,
                "action": "pr_synced_and_queued" if queued_auto_review else "pr_synced",
                "event_action": action,
                "repository": repo_full_name,
                "pr_number": pr_number,
                "auto_review_queued": queued_auto_review,
            }

    return {"ok": True, "action": "ignored", "event": x_github_event}


@router.post("/gitlab")
async def gitlab_webhook(
    request: Request,
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    x_gitlab_event: Annotated[str | None, Header(alias="X-Gitlab-Event")] = None,
    x_gitlab_token: Annotated[str | None, Header(alias="X-Gitlab-Token")] = None,
) -> dict[str, Any]:
    """Optional GitLab Merge Request Webhook receiver verified via constant-time `X-Gitlab-Token`."""
    from reviewer_core.forge import derive_gitlab_web_base

    payload = await request.json()
    project = payload.get("project") or {}
    repo_full_name = str(project.get("path_with_namespace") or "").strip()

    repo_row: Repository | None = None
    if repo_full_name:
        repo_row = (
            await session.execute(
                select(Repository)
                .where(
                    Repository.full_name == repo_full_name,
                    Repository.forge_type == "gitlab",
                )
                .limit(1)
            )
        ).scalar_one_or_none()

    effective_secret = ""
    if repo_row is not None:
        if repo_row.webhook_enabled and repo_row.encrypted_webhook_secret:
            effective_secret = container.cipher.decrypt(
                repo_row.encrypted_webhook_secret,
                associated_data=f"repo:{repo_row.full_name}",
            )
        elif not repo_row.webhook_enabled:
            return {
                "ok": True,
                "action": "ignored_webhook_disabled",
                "mode": "zero_webhook_polling",
                "repository": repo_full_name,
            }

    if effective_secret and not hmac.compare_digest(effective_secret, str(x_gitlab_token or "")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid GitLab webhook token",
        )

    event_kind = str(payload.get("object_kind") or "").lower()
    if event_kind == "merge_request" or (x_gitlab_event or "").lower() == "merge request hook":
        attrs = payload.get("object_attributes") or {}
        action = str(attrs.get("action") or "").lower()
        mr_iid = int(attrs.get("iid") or 0)
        mr_state = str(attrs.get("state") or "opened").lower()

        if (action in {"close", "merge"} or mr_state in {"closed", "merged"}) and repo_full_name and mr_iid > 0:
            merged = action == "merge" or mr_state == "merged"
            if repo_row is not None:
                pr_rec = (
                    await session.execute(
                        select(PullRequestRecord).where(
                            PullRequestRecord.repository_id == repo_row.id,
                            PullRequestRecord.pr_number == mr_iid,
                        )
                    )
                ).scalar_one_or_none()
                if pr_rec is not None:
                    pr_rec.state = "merged" if merged else "closed"
                    if merged:
                        actor = (payload.get("user") or {}).get("username")
                        if actor:
                            pr_rec.merged_by_login = str(actor)
                        pr_rec.merged_at = datetime.now(UTC)
                    await session.flush()

            destroyed = await container.lifecycle.destroy_for_closed_pr(
                session,
                repo_full_name=repo_full_name,
                pr_number=mr_iid,
                merged=merged,
            )
            return {
                "ok": True,
                "action": "workspaces_destroyed",
                "reason": "MR_MERGED" if merged else "MR_CLOSED",
                "destroyed_workspace_ids": destroyed,
            }

        if action in {"open", "reopen", "update"} and repo_full_name and mr_iid > 0:
            queued_auto_review = False
            if repo_row is not None:
                last_commit = attrs.get("last_commit") or {}
                head_sha = str(last_commit.get("id") or attrs.get("sha") or "")
                is_draft = bool(attrs.get("draft") or attrs.get("work_in_progress"))
                web_base = derive_gitlab_web_base(repo_row.forge_api_base_url)
                author_login = str((payload.get("user") or {}).get("username") or "contributor")

                pr_rec = (
                    await session.execute(
                        select(PullRequestRecord).where(
                            PullRequestRecord.repository_id == repo_row.id,
                            PullRequestRecord.pr_number == mr_iid,
                        )
                    )
                ).scalar_one_or_none()
                if pr_rec is None:
                    pr_rec = PullRequestRecord(
                        repository_id=repo_row.id,
                        pr_number=mr_iid,
                        title=str(attrs.get("title") or f"MR !{mr_iid}"),
                        body=str(attrs.get("description") or ""),
                        author_login=author_login,
                        state="open",
                        draft=is_draft,
                        html_url=str(
                            attrs.get("url")
                            or f"{web_base}/{repo_row.full_name}/-/merge_requests/{mr_iid}"
                        ),
                        base_branch=str(attrs.get("target_branch") or repo_row.default_branch),
                        head_branch=str(attrs.get("source_branch") or ""),
                        head_sha=head_sha,
                    )
                    session.add(pr_rec)
                else:
                    pr_rec.state = "open"
                    pr_rec.draft = is_draft
                    if attrs.get("title"):
                        pr_rec.title = str(attrs["title"])
                    if attrs.get("description") is not None:
                        pr_rec.body = str(attrs["description"])
                    if head_sha and head_sha != pr_rec.head_sha:
                        pr_rec.head_sha = head_sha
                        pr_rec.raw_diff_cache = ""
                await session.flush()

                if (
                    repo_row.auto_review_enabled
                    and not is_draft
                    and not bool(payload.get("_skip_bg_review"))
                ):
                    _schedule_webhook_auto_review(container, repository_id=repo_row.id)
                    queued_auto_review = True

            return {
                "ok": True,
                "action": "mr_synced_and_queued" if queued_auto_review else "mr_synced",
                "event_action": action,
                "repository": repo_full_name,
                "pr_number": mr_iid,
                "auto_review_queued": queued_auto_review,
            }

    return {"ok": True, "action": "ignored", "event": x_gitlab_event or event_kind}
