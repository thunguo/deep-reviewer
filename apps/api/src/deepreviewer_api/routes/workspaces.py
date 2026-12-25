"""Workspace management routes: Maintainer/Admin-scoped 48h TTL pool, suspend, destroy, and reap expired."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from reviewer_core.persistence import Repository, User, Workspace
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    can_view_repository,
    get_container,
    get_db_session,
    require_maintainer_or_admin,
)
from deepreviewer_api.routes.reviews import _serialize_workspace

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])


@router.get("")
async def list_workspaces(
    user: Annotated[User, Depends(require_maintainer_or_admin)],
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
        return {"workspaces": []}

    rows = (
        await session.execute(
            select(Workspace)
            .where(Workspace.repository_id.in_(list(repo_map.keys())))
            .order_by(Workspace.updated_at.desc())
            .limit(100)
        )
    ).scalars().all()
    items = []
    for ws in rows:
        repo = repo_map.get(ws.repository_id)
        data = _serialize_workspace(ws)
        if data is not None:
            data["repository_full_name"] = repo.full_name if repo else ""
            items.append(data)
    return {"workspaces": items}


@router.post("/{workspace_id}/suspend")
async def suspend_workspace(
    workspace_id: str,
    user: Annotated[User, Depends(require_maintainer_or_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    ws = await session.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    repo = await session.get(Repository, ws.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Workspace not found")
    await container.lifecycle.suspend_workspace(session, ws)
    return {"workspace": _serialize_workspace(ws)}


@router.post("/{workspace_id}/destroy")
async def destroy_workspace(
    workspace_id: str,
    user: Annotated[User, Depends(require_maintainer_or_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    ws = await session.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    repo = await session.get(Repository, ws.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Workspace not found")
    await container.lifecycle.destroy_workspace(
        session,
        ws,
        reason="MANUAL",
        repo_full_name=repo.full_name if repo else None,
    )
    return {"workspace": _serialize_workspace(ws)}


@router.post("/reap-expired")
async def reap_expired(
    _user: Annotated[User, Depends(require_maintainer_or_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    destroyed = await container.lifecycle.reap_expired_workspaces(session)
    return {"ok": True, "destroyed_workspace_ids": destroyed, "count": len(destroyed)}


@router.post("/poll-merged")
async def poll_merged_prs_now(
    _user: Annotated[User, Depends(require_maintainer_or_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Webhook-free staggered check: query GitHub for merged/closed PRs and destroy their workspaces."""
    summary = await container.merge_poller.poll_active_workspaces(
        session, lifecycle=container.lifecycle, stagger_override_seconds=1.5
    )
    return {"ok": True, **summary}
