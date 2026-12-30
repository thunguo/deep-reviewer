"""Admin-only user & RBAC role management routes (`/api/admin/users`)."""

from __future__ import annotations

import csv
import io
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from reviewer_core.forge import GitLabForgeProvider, normalize_github_api_base
from reviewer_core.forge.dispatch import is_gitlab_repo, resolve_repo_api_base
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
    get_user_own_decrypted_forge_token,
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


def _sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula injection (`=`, `+`, `-`, `@`, tab, CR) in exported CSV cells."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


@router.get("/audit-logs/export")
async def export_audit_logs(
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    format: Annotated[Literal["csv", "jsonl"], Query()] = "csv",
    action: Annotated[str | None, Query()] = None,
    actor: Annotated[str | None, Query()] = None,
    days: Annotated[int | None, Query(ge=1, le=365)] = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 2000,
) -> Response:
    """Export filtered security & governance audit logs as CSV or JSONL for compliance."""
    since = (datetime.now(UTC) - timedelta(days=days)) if days is not None else None
    logs = await query_audit_logs(
        session,
        action=action,
        actor_login=actor,
        since=since,
        limit=limit,
        max_limit=5000,
    )
    if format == "jsonl":
        body = "\n".join(json.dumps(row, ensure_ascii=False) for row in logs)
        if body:
            body += "\n"
        return Response(
            content=body.encode("utf-8"),
            media_type="application/x-ndjson; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="deepreviewer-audit-logs.jsonl"'
            },
        )

    buf = io.StringIO()
    fieldnames = [
        "created_at",
        "actor_login",
        "action",
        "resource_type",
        "resource_id",
        "summary",
        "ip_address",
        "metadata",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in logs:
        writer.writerow(
            {
                "created_at": _sanitize_csv_cell(row.get("created_at")),
                "actor_login": _sanitize_csv_cell(row.get("actor_login")),
                "action": _sanitize_csv_cell(row.get("action")),
                "resource_type": _sanitize_csv_cell(row.get("resource_type")),
                "resource_id": _sanitize_csv_cell(row.get("resource_id")),
                "summary": _sanitize_csv_cell(row.get("summary")),
                "ip_address": _sanitize_csv_cell(row.get("ip_address") or ""),
                "metadata": _sanitize_csv_cell(
                    json.dumps(row.get("metadata") or {}, ensure_ascii=False)
                ),
            }
        )
    return Response(
        content=buf.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="deepreviewer-audit-logs.csv"'
        },
    )


@router.post("/users/{target_user_id}/sync-permissions")
async def sync_user_github_repo_permissions(
    target_user_id: str,
    _admin: Annotated[User, Depends(require_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Query GitHub and GitLab APIs using `target`'s own credentials to refresh real repository permissions."""
    target = await session.get(User, target_user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    repos = list((await session.execute(select(Repository))).scalars().all())
    perms = dict(target.github_repo_permissions_json or {})
    synced_forges: set[str] = set()
    has_any_write = False
    has_any_token = False

    for r in repos:
        tok = await get_user_own_decrypted_forge_token(target, r, container, session)
        if not tok or tok.startswith("gho_demo_"):
            continue
        has_any_token = True
        try:
            if is_gitlab_repo(r):
                gl_api_base = resolve_repo_api_base(
                    r, default_github_api_base=container.settings.forge_api_base_url
                )
                async with GitLabForgeProvider(
                    tok,
                    api_base_url=gl_api_base,
                    ca_bundle=container.settings.forge_ca_bundle or None,
                ) as gl:
                    perm = await gl.get_repo_permission(r.owner, r.name)
                synced_forges.add("gitlab")
            else:
                api_base = normalize_github_api_base(
                    r.forge_api_base_url or container.settings.forge_api_base_url or None
                )
                perm = await check_user_github_repo_permission(
                    r.owner, r.name, access_token=tok, api_base=api_base
                )
                synced_forges.add("github")
            perms[r.full_name] = perm
            if perm in {"admin", "maintain", "write"}:
                has_any_write = True
        except Exception as exc:
            logger.debug(
                "Permission check skipped for %s on %s: %s",
                target.github_login,
                r.full_name,
                exc,
            )

    if synced_forges:
        target.github_repo_permissions_json = perms
        target.github_permissions_synced_at = datetime.now(UTC)
        if target.role != UserRole.ADMIN.value and not target.role_override:
            target.role = UserRole.MAINTAINER.value if has_any_write else UserRole.CONTRIBUTOR.value
        await session.flush()

    if len(synced_forges) > 1:
        source = "multi_forge_live"
    elif "gitlab" in synced_forges:
        source = "gitlab_live"
    elif "github" in synced_forges:
        source = "github_live"
    else:
        source = "cached"

    return {
        "ok": True,
        "source": source,
        "user": _serialize_admin_user(target, has_any_token),
    }
