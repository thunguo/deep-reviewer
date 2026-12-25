"""GitHub Webhook receiver: destroys suspended workspaces immediately when a PR is merged or closed."""

from __future__ import annotations

import hashlib
import hmac
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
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
    if not verify_github_signature(container.settings.github_webhook_secret, raw_body, x_hub_signature_256):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook signature")

    payload = await request.json()
    if x_github_event == "pull_request":
        action = str(payload.get("action") or "")
        pr = payload.get("pull_request") or {}
        repo = payload.get("repository") or {}
        repo_full_name = str(repo.get("full_name") or "")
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

    return {"ok": True, "action": "ignored", "event": x_github_event}
