"""Admin-only platform settings (sub2api routing, patrol cron, tracing toggles) and Domain Skill Packs catalog."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from reviewer_core.persistence import TenantSetting, User
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import AppContainer, get_container, get_db_session, require_admin
from deepreviewer_api.schemas.api import UpdateSettingsRequest

router = APIRouter(prefix="/api", tags=["settings-and-packs"])


@router.get("/packs")
async def list_skill_packs(
    _admin: Annotated[User, Depends(require_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    packs = []
    for p in container.pack_registry.list_packs():
        packs.append(
            {
                "id": p.pack_id,
                "name": p.manifest.name,
                "version": p.manifest.version,
                "description": p.manifest.description,
                "repo_patterns": p.manifest.repo_patterns,
                "languages": p.manifest.languages,
                "default_base_branch": p.manifest.default_base_branch,
                "sandbox_image": p.manifest.sandbox.image_tag,
                "primary_toolchain": p.manifest.sandbox.primary_toolchain,
                "e2e_toolchain": p.manifest.sandbox.e2e_toolchain,
                "skills": [
                    {"name": s.name, "description": s.description, "triggers": s.path_triggers}
                    for s in p.skills
                ],
                "sidecar_profiles": list(p.sidecar_profiles.keys()),
                "norm_rules_count": len(p.manifest.norm_rules),
                "has_rubric": bool(p.rubric_text),
            }
        )
    return {"packs": packs}


@router.get("/settings")
async def get_tenant_settings(
    user: Annotated[User, Depends(require_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    cfg = container.settings
    row = (
        await session.execute(select(TenantSetting).where(TenantSetting.user_id == user.id))
    ).scalar_one_or_none()
    default_models = {
        "chief_reviewer": cfg.model_chief_reviewer,
        "invariant_reviewer": cfg.model_invariant_reviewer,
        "static_auditor": cfg.model_static_auditor,
        "e2e_engineer": cfg.model_e2e_engineer,
        "conflict_specialist": cfg.model_conflict_specialist,
        "rubric_grader": cfg.model_rubric_grader,
    }
    return {
        "sub2api_base_url": (
            row.sub2api_base_url if row and row.sub2api_base_url else cfg.sub2api_base_url
        ),
        "has_custom_sub2api_key": bool(row and row.encrypted_sub2api_key),
        "has_platform_sub2api_key": cfg.has_live_llm_key,
        "model_overrides": {**default_models, **(row.model_overrides_json if row else {})},
        "default_patrol_cron": row.default_patrol_cron if row else cfg.default_patrol_cron,
        "auto_publish_patrol_comments": row.auto_publish_patrol_comments if row else False,
        "langfuse_enabled": row.langfuse_enabled if row else cfg.langfuse_enabled,
        "langsmith_enabled": row.langsmith_enabled if row else cfg.langsmith_tracing,
        "sandbox_driver": cfg.sandbox_driver,
        "workspace_suspend_ttl_hours": cfg.workspace_suspend_ttl_hours,
        "zero_trust_no_merge": True,
    }


@router.put("/settings")
async def update_tenant_settings(
    req: UpdateSettingsRequest,
    user: Annotated[User, Depends(require_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    row = (
        await session.execute(select(TenantSetting).where(TenantSetting.user_id == user.id))
    ).scalar_one_or_none()
    if row is None:
        row = TenantSetting(user_id=user.id)
        session.add(row)

    if req.sub2api_base_url is not None:
        row.sub2api_base_url = req.sub2api_base_url.strip()
    if req.sub2api_api_key is not None and req.sub2api_api_key.strip():
        row.encrypted_sub2api_key = container.cipher.encrypt(
            req.sub2api_api_key.strip(), associated_data=user.id
        )
    if req.model_overrides is not None:
        row.model_overrides_json = req.model_overrides
    if req.default_patrol_cron is not None:
        row.default_patrol_cron = req.default_patrol_cron
    if req.auto_publish_patrol_comments is not None:
        row.auto_publish_patrol_comments = req.auto_publish_patrol_comments
    if req.langfuse_enabled is not None:
        row.langfuse_enabled = req.langfuse_enabled
    if req.langsmith_enabled is not None:
        row.langsmith_enabled = req.langsmith_enabled
    await session.flush()
    return await get_tenant_settings(user=user, container=container, session=session)
