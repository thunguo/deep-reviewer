"""Admin-only user & RBAC role management routes (`/api/admin/users`)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from reviewer_core.forge import normalize_github_api_base
from reviewer_core.github_gateway import check_user_github_repo_permission
from reviewer_core.persistence import (
    GitHubCredential,
    Repository,
    User,
    UserRole,
    query_audit_logs,
    record_audit_event,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    get_container,
    get_db_session,
    get_user_own_decrypted_github_token,
    require_admin,
)
from deepreviewer_api.rate_limit import extract_client_ip
from deepreviewer_api.schemas.api import UpdateUserRoleRequest

router = APIRouter(prefix="/api/admin", tags=["admin"])
logger = logging.getLogger(__name__)


def _serialize_admin_user(user: User, has_cred: bool) -> dict[str, Any]:
    return {
        "id": user.id,
        "github_id": user.github_id,
        "github_login": user.github_login,
        "auth_provider": getattr(user, "auth_provider", "github") or "github",
        "name": user.name,
        "email": user.email,
        "avatar_url": user.avatar_url,
        "role": user.role,
        "role_override": user.role_override,
        "github_connected": has_cred,
        "github_repo_permissions": user.github_repo_permissions_json or {},
        "github_permissions_synced_at": (
            user.github_permissions_synced_at.isoformat()
            if user.github_permissions_synced_at
            else None
        ),
        "created_at": user.created_at.isoformat(),
    }


@router.get("/users")
async def list_platform_users(
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    users = (
        await session.execute(select(User).order_by(User.created_at.asc()))
    ).scalars().all()
    cred_user_ids = set(
        (await session.execute(select(GitHubCredential.user_id))).scalars().all()
    )
    return {
        "users": [_serialize_admin_user(u, u.id in cred_user_ids) for u in users]
    }


@router.patch("/users/{target_user_id}/role")
async def update_platform_user_role(
    target_user_id: str,
    req: UpdateUserRoleRequest,
    request: Request,
    admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    target = await session.get(User, target_user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if target.role == UserRole.ADMIN.value and req.role != UserRole.ADMIN.value:
        admin_count = (
            await session.execute(
                select(func.count()).select_from(User).where(User.role == UserRole.ADMIN.value)
            )
        ).scalar_one()
        if admin_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="系统至少需要保留一名平台管理员 (admin)，不可降级最后一名管理员。",
            )

    target.role = req.role
    target.role_override = (req.role_override or "").strip() or req.role
    if req.github_repo_permissions is not None:
        merged = dict(target.github_repo_permissions_json or {})
        merged.update(req.github_repo_permissions)
        target.github_repo_permissions_json = merged

    await record_audit_event(
        session,
        action="USER_ROLE_UPDATED",
        actor=admin,
        resource_type="user",
        resource_id=target.id,
        summary=f"Changed @{target.github_login} role to `{target.role}`",
        metadata={"target_login": target.github_login, "role": target.role},
        ip_address=extract_client_ip(request),
    )
    await session.flush()
    has_cred = (
        await session.execute(
            select(GitHubCredential.id).where(GitHubCredential.user_id == target.id)
        )
    ).scalar_one_or_none() is not None
    return {
        "ok": True,
        "updated_by": admin.github_login,
        "user": _serialize_admin_user(target, has_cred),
    }


@router.get("/audit-logs")
async def list_audit_logs(
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    action: Annotated[str | None, Query()] = None,
    actor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    """Return newest-first append-only security & governance audit logs."""
    logs = await query_audit_logs(session, action=action, actor_login=actor, limit=limit)
    return {"logs": logs}


@router.post("/users/{target_user_id}/sync-permissions")
async def sync_user_github_repo_permissions(
    target_user_id: str,
    _admin: Annotated[User, Depends(require_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Query GitHub API using `target`'s own OAuth token to refresh real repository permissions."""
    target = await session.get(User, target_user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    token = await get_user_own_decrypted_github_token(target, container, session)
    repos = list((await session.execute(select(Repository))).scalars().all())
    perms = dict(target.github_repo_permissions_json or {})
    source = "cached"
    if token and not token.startswith("gho_demo_"):
        has_any_write = False
        for r in repos:
            try:
                api_base = normalize_github_api_base(
                    r.forge_api_base_url or container.settings.forge_api_base_url or None
                )
                perm = await check_user_github_repo_permission(
                    r.owner, r.name, access_token=token, api_base=api_base
                )
                perms[r.full_name] = perm
                if perm in {"admin", "maintain", "write"}:
                    has_any_write = True
                source = "github_live"
            except Exception as exc:
                logger.debug("Permission check skipped for %s on %s: %s", target.github_login, r.full_name, exc)
        target.github_repo_permissions_json = perms
        target.github_permissions_synced_at = datetime.now(UTC)
        if target.role != UserRole.ADMIN.value and not target.role_override:
            target.role = UserRole.MAINTAINER.value if has_any_write else UserRole.CONTRIBUTOR.value
        await session.flush()

    return {
        "ok": True,
        "source": source,
        "user": _serialize_admin_user(target, token is not None),
    }
