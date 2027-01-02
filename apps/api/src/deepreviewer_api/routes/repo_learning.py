"""Dedicated v5.0 Repository Learning & Golden Eval API routes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from reviewer_core.agent.team_learning import (
    mine_merged_prs_for_team_memories,
    preview_check_promotion_dry_run,
    promote_entry_to_checks_yaml,
    propose_memory_entry,
    sync_active_memories_to_store,
)
from reviewer_core.persistence import (
    Repository,
    TeamMemoryEntry,
    User,
    record_audit_event,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    can_view_repository,
    get_container,
    get_current_user,
    get_db_session,
    is_maintainer_or_admin_user,
)

router = APIRouter(prefix="/api/repos", tags=["repo-learning-v5"])


class CreateMemoryEntryRequest(BaseModel):
    kind: Literal["suppress_fp", "team_convention", "security_invariant"] = "team_convention"
    title: str = Field(..., min_length=3, max_length=240)
    rule_summary: str = Field(..., min_length=3, max_length=2000)
    path_glob: str = Field(default="**", max_length=240)
    candidate_check_yaml: str = Field(default="", max_length=8000)


class ReviewMemoryEntryRequest(BaseModel):
    action: Literal["approve", "archive", "reopen"]
    title: str | None = Field(default=None, max_length=240)
    rule_summary: str | None = Field(default=None, max_length=2000)
    path_glob: str | None = Field(default=None, max_length=240)
    candidate_check_yaml: str | None = Field(default=None, max_length=8000)


class PreviewPromotionRequest(BaseModel):
    candidate_check_yaml: str | None = Field(default=None, max_length=8000)
    max_prs: int = Field(default=25, ge=1, le=50)


class PromoteCheckRequest(BaseModel):
    candidate_check_yaml: str | None = Field(default=None, max_length=8000)


def serialize_memory_entry(e: TeamMemoryEntry) -> dict[str, Any]:
    return {
        "id": e.id,
        "repository_id": e.repository_id,
        "kind": e.kind,
        "title": e.title,
        "rule_summary": e.rule_summary,
        "path_glob": e.path_glob,
        "source_kind": e.source_kind,
        "evidence_count": e.evidence_count,
        "evidence": list(e.evidence_json or []),
        "candidate_check_yaml": e.candidate_check_yaml or "",
        "promoted_check_id": e.promoted_check_id,
        "status": e.status,
        "reviewed_by_login": e.reviewed_by_login,
        "reviewed_at": e.reviewed_at.isoformat() if e.reviewed_at else None,
        "created_at": e.created_at.isoformat(),
        "updated_at": e.updated_at.isoformat(),
    }


async def _load_repo_for_learning(
    repo_id: str,
    user: User,
    session: AsyncSession,
    *,
    require_maintainer: bool = False,
) -> Repository:
    repo = await session.get(Repository, repo_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if require_maintainer and not is_maintainer_or_admin_user(user) and repo.tenant_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only repository maintainers or admins may modify team memory or rules.",
        )
    return repo


@router.get("/{repo_id}/memory/entries")
async def list_team_memory_entries(
    repo_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    repo = await _load_repo_for_learning(repo_id, user, session)
    rows = list(
        (
            await session.execute(
                select(TeamMemoryEntry)
                .where(TeamMemoryEntry.repository_id == repo.id)
                .order_by(
                    TeamMemoryEntry.evidence_count.desc(),
                    TeamMemoryEntry.updated_at.desc(),
                )
            )
        )
        .scalars()
        .all()
    )
    return {
        "entries": [serialize_memory_entry(r) for r in rows],
        "counts": {
            "proposed": sum(1 for r in rows if r.status == "PROPOSED"),
            "active": sum(1 for r in rows if r.status == "ACTIVE"),
            "promoted": sum(1 for r in rows if r.status == "PROMOTED_TO_CHECK"),
            "archived": sum(1 for r in rows if r.status == "ARCHIVED"),
        },
    }


@router.post("/{repo_id}/memory/entries", status_code=status.HTTP_201_CREATED)
async def create_team_memory_entry(
    repo_id: str,
    req: CreateMemoryEntryRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    repo = await _load_repo_for_learning(repo_id, user, session, require_maintainer=True)
    entry = await propose_memory_entry(
        session,
        tenant_id=repo.tenant_id,
        repository_id=repo.id,
        kind=req.kind,
        title=req.title,
        rule_summary=req.rule_summary,
        path_glob=req.path_glob,
        source_kind="manual_finding",
        evidence_item={"created_by": user.github_login},
        candidate_check_yaml=req.candidate_check_yaml,
    )
    return {"ok": True, "entry": serialize_memory_entry(entry)}


@router.post("/{repo_id}/memory/entries/{entry_id}/review")
async def review_team_memory_entry(
    repo_id: str,
    entry_id: str,
    req: ReviewMemoryEntryRequest,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Human-in-the-loop approval or archival of a structured TeamMemoryEntry; syncs bounded `/memories/AGENTS.md`."""
    repo = await _load_repo_for_learning(repo_id, user, session, require_maintainer=True)
    entry = await session.get(TeamMemoryEntry, entry_id)
    if entry is None or entry.repository_id != repo.id:
        raise HTTPException(status_code=404, detail="Team memory entry not found")

    if req.title is not None and req.title.strip():
        entry.title = req.title.strip()[:240]
    if req.rule_summary is not None and req.rule_summary.strip():
        entry.rule_summary = req.rule_summary.strip()[:2000]
    if req.path_glob is not None and req.path_glob.strip():
        entry.path_glob = req.path_glob.strip()[:240]
    if req.candidate_check_yaml is not None:
        entry.candidate_check_yaml = req.candidate_check_yaml

    if req.action == "approve":
        entry.status = "ACTIVE"
    elif req.action == "archive":
        entry.status = "ARCHIVED"
    else:
        entry.status = "PROPOSED"
    entry.reviewed_by_login = user.github_login
    entry.reviewed_at = datetime.now(UTC)
    await session.flush()

    rendered_md = await sync_active_memories_to_store(
        session,
        persistence=container.persistence,
        tenant_id=repo.tenant_id,
        repository_id=repo.id,
        repo_full_name=repo.full_name,
    )
    await record_audit_event(
        session,
        actor=user,
        action=f"team_memory_{req.action}",
        resource_type="team_memory_entry",
        resource_id=entry.id,
        summary=f"{req.action.upper()} team memory '{entry.title}' on {repo.full_name}",
        metadata={"repository": repo.full_name, "path_glob": entry.path_glob},
        ip_address=request.client.host if request.client else None,
    )
    return {
        "ok": True,
        "entry": serialize_memory_entry(entry),
        "rendered_agents_md_chars": len(rendered_md),
    }


@router.post("/{repo_id}/memory/entries/{entry_id}/preview-promotion")
async def preview_team_memory_promotion(
    repo_id: str,
    entry_id: str,
    req: PreviewPromotionRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Run `$0` Dry-Run preview of a memory entry's candidate `checks.yaml` rule across recent PR diffs."""
    repo = await _load_repo_for_learning(repo_id, user, session, require_maintainer=True)
    entry = await session.get(TeamMemoryEntry, entry_id)
    if entry is None or entry.repository_id != repo.id:
        raise HTTPException(status_code=404, detail="Team memory entry not found")

    yaml_text = (req.candidate_check_yaml or entry.candidate_check_yaml or "").strip()
    return await preview_check_promotion_dry_run(
        session,
        repository_id=repo.id,
        candidate_check_yaml=yaml_text,
        max_prs=req.max_prs,
    )


@router.post("/{repo_id}/memory/entries/{entry_id}/promote-check")
async def promote_team_memory_to_check(
    repo_id: str,
    entry_id: str,
    req: PromoteCheckRequest,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Human-confirmed 1-click promotion of a memory entry into `$0` declarative `checks.yaml`."""
    repo = await _load_repo_for_learning(repo_id, user, session, require_maintainer=True)
    entry = await session.get(TeamMemoryEntry, entry_id)
    if entry is None or entry.repository_id != repo.id:
        raise HTTPException(status_code=404, detail="Team memory entry not found")

    yaml_text = (req.candidate_check_yaml or entry.candidate_check_yaml or "").strip()
    try:
        rule_id, merged_yaml = await promote_entry_to_checks_yaml(
            session,
            repository=repo,
            entry=entry,
            candidate_check_yaml=yaml_text,
            actor_login=user.github_login,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await sync_active_memories_to_store(
        session,
        persistence=container.persistence,
        tenant_id=repo.tenant_id,
        repository_id=repo.id,
        repo_full_name=repo.full_name,
    )
    await record_audit_event(
        session,
        actor=user,
        action="team_memory_promote_check",
        resource_type="repo_skill_profile",
        resource_id=repo.id,
        summary=f"Promoted memory '{entry.title}' to $0 check `{rule_id}` on {repo.full_name}",
        metadata={"rule_id": rule_id, "entry_id": entry.id},
        ip_address=request.client.host if request.client else None,
    )
    return {
        "ok": True,
        "promoted_check_id": rule_id,
        "checks_yaml": merged_yaml,
        "entry": serialize_memory_entry(entry),
    }


@router.post("/{repo_id}/memory/mine-prs")
async def mine_repository_merged_prs(
    repo_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Mine historical PR reviews & human findings into structured `PROPOSED` TeamMemoryEntries."""
    repo = await _load_repo_for_learning(repo_id, user, session, require_maintainer=True)
    mined = await mine_merged_prs_for_team_memories(session, repository=repo, max_prs=30)
    return {
        "ok": True,
        "mined_count": len(mined),
        "entries": [serialize_memory_entry(e) for e in mined],
    }
