"""Repository directory (shared community + tenant repos) with Admin-only onboarding/mutation."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from reviewer_core.persistence import Repository, User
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
from deepreviewer_api.schemas.api import CreateRepoRequest, UpdateRepoRequest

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
    user: Annotated[User, Depends(require_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    if "/" not in req.full_name:
        raise HTTPException(status_code=400, detail="full_name must be in `owner/repo` format")
    owner, name = [p.strip() for p in req.full_name.split("/", 1)]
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
        clone_url=req.clone_url or f"https://github.com/{full_name}.git",
    )
    session.add(repo)
    await session.flush()
    return {"repository": _serialize_repo(repo)}


@router.patch("/{repo_id}")
async def update_repository(
    repo_id: str,
    req: UpdateRepoRequest,
    user: Annotated[User, Depends(require_admin)],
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
    await session.flush()
    return {"repository": _serialize_repo(repo)}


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
    gw = await get_optional_github_gateway(user, container, session)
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
                "head_sha": p.head_sha,
                "draft": p.draft,
                "mergeable": p.mergeable,
                "updated_at": p.updated_at,
            }
            for p in pulls
        ],
    }
