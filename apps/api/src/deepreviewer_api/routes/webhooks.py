"""Optional GitHub Webhook receiver (zero-webhook ETag polling remains default first-class).

Supports both per-repository encrypted `webhook_secret` (`webhook_enabled=True`) and legacy global
`GITHUB_WEBHOOK_SECRET`. Destroys suspended workspaces immediately on PR close/merge.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from reviewer_core.persistence import Repository
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import AppContainer, get_container, get_db_session

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


def verify_github_signature(secret: str, payload: bytes, signature_header: str | None) -> bool:
    if not secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)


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
            # Repo stays on default zero-webhook polling mode -> ignore gracefully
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
        pr = payload.get("pull_request") or {}
        pr_number = int(pr.get("number") or 0)
        merged = bool(pr.get("merged", False))

        if action == "closed" and repo_full_name and pr_number > 0:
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
        if action in {"opened", "reopened", "synchronize"} and repo_full_name and pr_number > 0:
            return {
                "ok": True,
                "action": "pr_event_acknowledged",
                "event_action": action,
                "repository": repo_full_name,
                "pr_number": pr_number,
            }

    return {"ok": True, "action": "ignored", "event": x_github_event}
