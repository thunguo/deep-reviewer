"""Repository directory (shared community + tenant repos) with Admin-only onboarding/mutation and GHES/language/sandbox settings."""

from __future__ import annotations

import secrets
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from reviewer_core.forge import derive_gitlab_web_base, normalize_github_api_base
from reviewer_core.persistence import Repository, User, record_audit_event
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    can_view_repository,
    get_container,
    get_current_user,
    get_db_session,
    get_optional_github_gateway,
    require_admin,
)
from deepreviewer_api.rate_limit import extract_client_ip
from deepreviewer_api.schemas.api import (
    CreateRepoRequest,
    RotateWebhookSecretRequest,
    UpdateRepoRequest,
)

router = APIRouter(prefix="/api/repos", tags=["repositories"])


def _serialize_repo(repo: Repository) -> dict[str, Any]:
    return {
        "id": repo.id,
        "owner": repo.owner,
        "name": repo.name,
        "full_name": repo.full_name,
        "default_branch": repo.default_branch,
        "pack_id": repo.pack_id,
        "patrol_enabled": repo.patrol_enabled,
        "patrol_cron": repo.patrol_cron,
        "auto_publish_reviews": repo.auto_publish_reviews,
        "is_community_shared": repo.is_community_shared,
        "forge_type": repo.forge_type or "github",
        "forge_api_base_url": repo.forge_api_base_url,
        "review_language": repo.review_language or "auto",
        "sandbox_mode": repo.sandbox_mode or "auto",
        "sandbox_network_mode": repo.sandbox_network_mode or "bridge",
        "sandbox_image_override": repo.sandbox_image_override,
        "auto_review_enabled": bool(repo.auto_review_enabled),
        "commit_status_mode": repo.commit_status_mode or "off",
        "webhook_enabled": bool(repo.webhook_enabled),
        "has_webhook_secret": bool(repo.encrypted_webhook_secret),
        "webhook_path": (
            "/api/webhooks/gitlab"
            if (repo.forge_type or "").strip().lower() == "gitlab"
            else "/api/webhooks/github"
        ),
        "contributor_daily_limit": repo.contributor_daily_limit,
        "clone_url": repo.clone_url,
        "created_at": repo.created_at.isoformat(),
    }


@router.get("")
async def list_repositories(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(Repository)
            .where(or_(Repository.tenant_id == user.id, Repository.is_community_shared.is_(True)))
            .order_by(Repository.created_at.desc())
        )
    ).scalars().all()
    return {"repositories": [_serialize_repo(r) for r in rows]}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_repository(
    req: CreateRepoRequest,
    request: Request,
    user: Annotated[User, Depends(require_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    if "/" not in req.full_name:
        raise HTTPException(
            status_code=400,
            detail="full_name must be in `owner/repo` (or GitLab `group/subgroup/repo`) format",
        )
    cleaned_full = req.full_name.strip().strip("/")
    if req.forge_type == "gitlab":
        owner, name = [p.strip() for p in cleaned_full.rsplit("/", 1)]
    else:
        owner, name = [p.strip() for p in cleaned_full.split("/", 1)]
    full_name = f"{owner}/{name}"

    existing = (
        await session.execute(
            select(Repository).where(
                Repository.tenant_id == user.id, Repository.full_name == full_name
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return {"repository": _serialize_repo(existing)}

    pack = container.pack_registry.resolve_for_repo(full_name, preferred_pack_id=req.pack_id)
    forge_base = req.forge_api_base_url.strip() if req.forge_api_base_url else None
    if req.forge_type == "gitlab":
        clone_host = derive_gitlab_web_base(forge_base)
    else:
        clone_host = "https://github.com"
        if forge_base:
            norm = normalize_github_api_base(forge_base)
            if norm.endswith("/api/v3"):
                clone_host = norm[: -len("/api/v3")]
    enc_wh_secret = (
        container.cipher.encrypt(req.webhook_secret.strip(), associated_data=f"repo:{full_name}")
        if req.webhook_secret and req.webhook_secret.strip()
        else None
    )

    repo = Repository(
        tenant_id=user.id,
        owner=owner,
        name=name,
        full_name=full_name,
        default_branch=req.default_branch or pack.manifest.default_base_branch,
        pack_id=pack.pack_id,
        patrol_enabled=req.patrol_enabled,
        patrol_cron=req.patrol_cron,
        auto_publish_reviews=req.auto_publish_reviews,
        is_community_shared=req.is_community_shared,
        forge_type=req.forge_type,
        forge_api_base_url=forge_base,
        review_language=req.review_language,
        sandbox_mode=req.sandbox_mode,
        sandbox_network_mode=req.sandbox_network_mode,
        sandbox_image_override=(req.sandbox_image_override or "").strip() or None,
        auto_review_enabled=req.auto_review_enabled,
        commit_status_mode=req.commit_status_mode,
        webhook_enabled=req.webhook_enabled,
        encrypted_webhook_secret=enc_wh_secret,
        contributor_daily_limit=req.contributor_daily_limit,
        clone_url=req.clone_url or f"{clone_host}/{full_name}.git",
    )
    session.add(repo)
    await session.flush()
    await record_audit_event(
        session,
        action="REPO_ADDED",
        actor=user,
        resource_type="repository",
        resource_id=repo.id,
        summary=f"Added {repo.forge_type} repository `{repo.full_name}`",
        metadata={"forge_type": repo.forge_type, "full_name": repo.full_name},
        ip_address=extract_client_ip(request),
    )
    return {"repository": _serialize_repo(repo)}


@router.patch("/{repo_id}")
async def update_repository(
    repo_id: str,
    req: UpdateRepoRequest,
    request: Request,
    user: Annotated[User, Depends(require_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    repo = await session.get(Repository, repo_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if req.default_branch is not None:
        repo.default_branch = req.default_branch
    if req.pack_id is not None:
        repo.pack_id = req.pack_id
    if req.patrol_enabled is not None:
        repo.patrol_enabled = req.patrol_enabled
    if req.patrol_cron is not None:
        repo.patrol_cron = req.patrol_cron
    if req.auto_publish_reviews is not None:
        repo.auto_publish_reviews = req.auto_publish_reviews
    if req.is_community_shared is not None:
        repo.is_community_shared = req.is_community_shared
    if req.forge_api_base_url is not None:
        repo.forge_api_base_url = req.forge_api_base_url.strip() or None
    if req.review_language is not None:
        repo.review_language = req.review_language
    if req.sandbox_mode is not None:
        repo.sandbox_mode = req.sandbox_mode
    if req.sandbox_network_mode is not None:
        repo.sandbox_network_mode = req.sandbox_network_mode
    if req.sandbox_image_override is not None:
        repo.sandbox_image_override = req.sandbox_image_override.strip() or None
    if req.auto_review_enabled is not None:
        repo.auto_review_enabled = req.auto_review_enabled
    if req.commit_status_mode is not None:
        repo.commit_status_mode = req.commit_status_mode
    if req.webhook_enabled is not None:
        repo.webhook_enabled = req.webhook_enabled
    if req.clear_webhook_secret:
        repo.encrypted_webhook_secret = None
        await record_audit_event(
            session,
            action="WEBHOOK_SECRET_CLEARED",
            actor=user,
            resource_type="repository",
            resource_id=repo.id,
            summary=f"Cleared webhook secret for `{repo.full_name}`",
            metadata={"full_name": repo.full_name},
            ip_address=extract_client_ip(request),
        )
    elif req.webhook_secret is not None and req.webhook_secret.strip():
        repo.encrypted_webhook_secret = container.cipher.encrypt(
            req.webhook_secret.strip(), associated_data=f"repo:{repo.full_name}"
        )
        await record_audit_event(
            session,
            action="WEBHOOK_SECRET_UPDATED",
            actor=user,
            resource_type="repository",
            resource_id=repo.id,
            summary=f"Updated webhook secret for `{repo.full_name}`",
            metadata={"full_name": repo.full_name},
            ip_address=extract_client_ip(request),
        )
    if req.clear_contributor_daily_limit or (
        "contributor_daily_limit" in req.model_fields_set and req.contributor_daily_limit is None
    ):
        repo.contributor_daily_limit = None
    elif req.contributor_daily_limit is not None:
        repo.contributor_daily_limit = req.contributor_daily_limit
    await session.flush()
    return {"repository": _serialize_repo(repo)}


@router.post("/{repo_id}/webhook-secret/rotate")
async def rotate_repository_webhook_secret(
    repo_id: str,
    request: Request,
    user: Annotated[User, Depends(require_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    req: RotateWebhookSecretRequest | None = None,
) -> dict[str, Any]:
    """Generate and AES-256-GCM encrypt a fresh 256-bit per-repo webhook secret (returned once)."""
    repo = await session.get(Repository, repo_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")

    raw_secret = f"drwh_{secrets.token_hex(28)}"
    repo.encrypted_webhook_secret = container.cipher.encrypt(
        raw_secret, associated_data=f"repo:{repo.full_name}"
    )
    if req is None or req.enable_webhook:
        repo.webhook_enabled = True
    await session.flush()

    await record_audit_event(
        session,
        action="WEBHOOK_SECRET_ROTATED",
        actor=user,
        resource_type="repository",
        resource_id=repo.id,
        summary=f"Rotated webhook secret for `{repo.full_name}`",
        metadata={"full_name": repo.full_name, "webhook_enabled": bool(repo.webhook_enabled)},
        ip_address=extract_client_ip(request),
    )
    serialized = _serialize_repo(repo)
    return {
        "ok": True,
        "webhook_secret": raw_secret,
        "webhook_path": serialized["webhook_path"],
        "repository": serialized,
    }


@router.delete("/{repo_id}")
async def delete_repository(
    repo_id: str,
    user: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    repo = await session.get(Repository, repo_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    await session.delete(repo)
    await session.flush()
    return {"ok": True}


@router.get("/{repo_id}/pulls")
async def list_repo_pulls(
    repo_id: str,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    repo = await session.get(Repository, repo_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    gw = await get_optional_github_gateway(
        user, container, session, api_base_url=repo.forge_api_base_url
    )
    if gw is None:
        return {"pulls": [], "source": "no_live_github_token"}
    async with gw:
        pulls = await gw.list_open_pulls(repo.owner, repo.name)
    return {
        "source": "github_api",
        "pulls": [
            {
                "number": p.number,
                "title": p.title,
                "author": p.author,
                "html_url": p.html_url,
                "base_branch": p.base_branch,
                "head_branch": p.head_branch,
                "head_sha": p.head_sha,
                "draft": p.draft,
                "labels": p.labels,
                "updated_at": p.updated_at,
            }
            for p in pulls
        ],
    }
