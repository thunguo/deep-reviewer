"""Admin-only platform settings (multi-provider LLM routing, budget guardrails, patrol cron) and Domain Skill Packs catalog."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from reviewer_core.agent import (
    evaluate_instance_budget,
    get_provider_preset,
    resolve_tier_models,
)
from reviewer_core.persistence import (
    TenantSetting,
    User,
    prune_expired_operational_data,
    record_audit_event,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import AppContainer, get_container, get_db_session, require_admin
from deepreviewer_api.rate_limit import extract_client_ip
from deepreviewer_api.routes.setup import ensure_instance_config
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
    inst, _ = await ensure_instance_config(session, cfg)
    row = (
        await session.execute(select(TenantSetting).where(TenantSetting.user_id == user.id))
    ).scalar_one_or_none()

    preset_id = inst.llm_provider_preset or cfg.llm_provider_preset or "custom"
    llm_tier = inst.llm_tier or cfg.llm_tier or "balanced"
    if preset_id != "custom":
        default_models = resolve_tier_models(preset_id, llm_tier)
    else:
        default_models = {
            "chief_reviewer": cfg.model_chief_reviewer,
            "invariant_reviewer": cfg.model_invariant_reviewer,
            "static_auditor": cfg.model_static_auditor,
            "e2e_engineer": cfg.model_e2e_engineer,
            "conflict_specialist": cfg.model_conflict_specialist,
            "rubric_grader": cfg.model_rubric_grader,
        }

    merged_models = {
        **default_models,
        **(inst.model_overrides_json or {}),
        **(row.model_overrides_json if row else {}),
    }
    resolved_base = (
        (row.sub2api_base_url if row and row.sub2api_base_url else None)
        or inst.llm_base_url
        or cfg.sub2api_base_url
    )
    budget = await evaluate_instance_budget(session, inst)
    has_custom_key = bool((row and row.encrypted_sub2api_key) or inst.encrypted_llm_api_key)

    return {
        "deployment_mode": inst.deployment_mode,
        "onboarding_completed": inst.onboarding_completed,
        "llm_provider_preset": preset_id,
        "llm_tier": llm_tier,
        "llm_base_url": resolved_base,
        "sub2api_base_url": resolved_base,
        "has_custom_llm_key": has_custom_key,
        "has_custom_sub2api_key": has_custom_key,
        "has_platform_sub2api_key": cfg.has_live_llm_key,
        "model_overrides": merged_models,
        "fallback_llm_provider_preset": inst.fallback_llm_provider_preset or "",
        "fallback_llm_base_url": inst.fallback_llm_base_url or "",
        "has_fallback_llm_key": bool(inst.encrypted_fallback_llm_api_key),
        "fallback_llm_tier": inst.fallback_llm_tier or "balanced",
        "retention_days": int(inst.retention_days or 90),
        "daily_budget_usd": inst.daily_budget_usd,
        "monthly_budget_usd": inst.monthly_budget_usd,
        "budget_alert_ratio": inst.budget_alert_ratio,
        "budget_snapshot": budget.to_dict(),
        "contributor_daily_review_limit": inst.contributor_daily_review_limit,
        "default_ui_language": inst.default_ui_language,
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
    request: Request,
    user: Annotated[User, Depends(require_admin)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    inst, _ = await ensure_instance_config(session, container.settings)
    row = (
        await session.execute(select(TenantSetting).where(TenantSetting.user_id == user.id))
    ).scalar_one_or_none()
    if row is None:
        row = TenantSetting(user_id=user.id)
        session.add(row)

    preset_changed = False
    if req.llm_provider_preset is not None:
        preset = get_provider_preset(req.llm_provider_preset)
        if preset.id != inst.llm_provider_preset:
            preset_changed = True
        inst.llm_provider_preset = preset.id

    tier_changed = False
    if req.llm_tier is not None:
        if req.llm_tier != inst.llm_tier:
            tier_changed = True
        inst.llm_tier = req.llm_tier

    incoming_base = req.llm_base_url if req.llm_base_url is not None else req.sub2api_base_url
    if incoming_base is not None:
        cleaned_base = incoming_base.strip()
        row.sub2api_base_url = cleaned_base
        inst.llm_base_url = cleaned_base
    elif preset_changed:
        preset = get_provider_preset(inst.llm_provider_preset)
        if preset.default_base_url:
            inst.llm_base_url = preset.default_base_url
            row.sub2api_base_url = preset.default_base_url

    incoming_key = req.llm_api_key if req.llm_api_key is not None else req.sub2api_api_key
    if incoming_key is not None and incoming_key.strip():
        cleaned_key = incoming_key.strip()
        row.encrypted_sub2api_key = container.cipher.encrypt(cleaned_key, associated_data=user.id)
        inst.encrypted_llm_api_key = container.cipher.encrypt(
            cleaned_key, associated_data="instance:default"
        )

    if req.model_overrides is not None:
        row.model_overrides_json = req.model_overrides
        inst.model_overrides_json = req.model_overrides
    elif preset_changed or tier_changed:
        derived = resolve_tier_models(inst.llm_provider_preset, inst.llm_tier)
        row.model_overrides_json = derived
        inst.model_overrides_json = derived

    if req.daily_budget_usd is not None:
        inst.daily_budget_usd = req.daily_budget_usd if req.daily_budget_usd > 0 else None
    if req.monthly_budget_usd is not None:
        inst.monthly_budget_usd = req.monthly_budget_usd if req.monthly_budget_usd > 0 else None
    if req.budget_alert_ratio is not None:
        inst.budget_alert_ratio = req.budget_alert_ratio
    if req.contributor_daily_review_limit is not None:
        inst.contributor_daily_review_limit = req.contributor_daily_review_limit
    if req.default_ui_language is not None:
        inst.default_ui_language = req.default_ui_language
    if req.fallback_llm_provider_preset is not None:
        cleaned_fb = req.fallback_llm_provider_preset.strip().lower()
        inst.fallback_llm_provider_preset = cleaned_fb or None
        if not cleaned_fb:
            inst.encrypted_fallback_llm_api_key = None
            inst.fallback_llm_base_url = None
    if req.fallback_llm_base_url is not None:
        inst.fallback_llm_base_url = req.fallback_llm_base_url.strip() or None
    if req.fallback_llm_api_key is not None and req.fallback_llm_api_key.strip():
        inst.encrypted_fallback_llm_api_key = container.cipher.encrypt(
            req.fallback_llm_api_key.strip(),
            associated_data="instance:default:fallback",
        )
    if req.fallback_llm_tier is not None:
        inst.fallback_llm_tier = req.fallback_llm_tier
    if req.retention_days is not None:
        inst.retention_days = int(req.retention_days)

    await record_audit_event(
        session,
        action="SETTINGS_UPDATED",
        actor=user,
        resource_type="instance_config",
        resource_id="default",
        summary=(
            f"Updated platform settings (provider={inst.llm_provider_preset}, "
            f"fallback={inst.fallback_llm_provider_preset or 'none'}, retention={inst.retention_days}d)"
        ),
        ip_address=extract_client_ip(request),
    )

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


@router.post("/settings/retention/prune")
async def trigger_manual_retention_prune(
    request: Request,
    user: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Manually execute data retention pruning using the configured `retention_days` policy."""
    res = await prune_expired_operational_data(session)
    await record_audit_event(
        session,
        action="RETENTION_PRUNED",
        actor=user,
        resource_type="database",
        resource_id="operational_data",
        summary=(
            f"Pruned records older than {res.retention_days}d: "
            f"{res.trace_events_deleted} traces, {res.notification_deliveries_deleted} deliveries, "
            f"{res.patrol_reports_deleted} patrol reports, {res.review_diffs_cleared} diffs cleared"
        ),
        metadata=res.to_dict(),
        ip_address=extract_client_ip(request),
    )
    return {"ok": True, "result": res.to_dict()}
