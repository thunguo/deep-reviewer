"""Repository Skill Profile & AI Auto-Bootstrap endpoints (`/api/repos/{id}/profile`, `/bootstrap`, `/export`)."""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import yaml
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pack_sdk.models import SkillPackManifest
from pydantic import BaseModel, Field
from reviewer_core.agent.model_router import ModelRouterFactory
from reviewer_core.agent.repo_bootstrap import (
    BOOTSTRAP_MAX_BUDGET_USD,
    RepoBootstrapWorkflow,
    build_deepreviewer_zip,
)
from reviewer_core.github_gateway import parse_unified_diff
from reviewer_core.persistence import (
    InstanceConfig,
    PullRequestRecord,
    Repository,
    RepoSkillProfile,
    TenantSetting,
    User,
    Workspace,
)
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    get_container,
    get_current_user,
    get_db_session,
    is_maintainer_or_admin_user,
    require_admin,
)
from deepreviewer_api.rate_limit import enforce_llm_rate_limit
from pack_sdk import (
    DEFAULT_CHECKS_YAML_TEMPLATE,
    evaluate_policy_checks,
    extract_inline_suppressions,
    filter_suppressed_findings,
    parse_checks_yaml,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/repos", tags=["repo-profiles"])


class BootstrapRepoRequest(BaseModel):
    use_live_llm: bool = True
    local_repo_path: str | None = None


class UpdateRepoProfileRequest(BaseModel):
    pack_yaml: str = ""
    rubric_md: str = ""
    checks_yaml: str = ""
    skills_json: list[dict[str, Any]] = Field(default_factory=list)


class UpdateRepoMemoryRequest(BaseModel):
    content: str = ""


class DryRunChecksRequest(BaseModel):
    checks_yaml: str = ""
    pr_id: str | None = None
    diff_text: str | None = None


def _serialize_profile(
    repo: Repository,
    profile: RepoSkillProfile | None,
    effective_pack_source: str,
    effective_pack_id: str,
    effective_pack_name: str,
) -> dict[str, Any]:
    return {
        "repository_id": repo.id,
        "full_name": repo.full_name,
        "has_custom_profile": profile is not None,
        "source": profile.source if profile else effective_pack_source,
        "effective_pack_source": effective_pack_source,
        "effective_pack_id": effective_pack_id,
        "effective_pack_name": effective_pack_name,
        "pack_yaml": profile.pack_yaml if profile else "",
        "rubric_md": profile.rubric_markdown if profile else "",
        "checks_yaml": profile.checks_yaml if profile else "",
        "default_checks_yaml_template": DEFAULT_CHECKS_YAML_TEMPLATE,
        "skills_json": list(profile.skills_json or []) if profile else [],
        "detected_languages": list(profile.detected_languages_json or []) if profile else [],
        "detected_toolchain": repo.sandbox_image_override or "auto",
        "sandbox_mode": repo.sandbox_mode,
        "default_sandbox_image": repo.sandbox_image_override,
        "bootstrap_status": profile.bootstrap_status if profile else "IDLE",
        "bootstrap_cost_usd": profile.bootstrap_cost_usd if profile else 0.0,
        "bootstrapped_at": (
            profile.bootstrapped_at.isoformat() if profile and profile.bootstrapped_at else None
        ),
        "updated_at": profile.updated_at.isoformat() if profile and profile.updated_at else None,
        "max_bootstrap_budget_usd": BOOTSTRAP_MAX_BUDGET_USD,
    }


async def _get_accessible_repo(
    session: AsyncSession, *, user: User, repo_id: str
) -> Repository:
    repo = (
        await session.execute(
            select(Repository).where(
                Repository.id == repo_id,
                or_(Repository.tenant_id == user.id, Repository.is_community_shared.is_(True)),
            )
        )
    ).scalar_one_or_none()
    if repo is None:
        raise HTTPException(status_code=404, detail="Repository not found")
    return repo


def _prepare_bootstrap_dir(
    local_repo_path: str | None,
    worktree_path: str | None,
    clone_url: str | None,
    repo_full_name: str,
) -> tuple[Path | None, Path | None]:
    """Resolve a local checkout directory or shallow-clone into a temp directory (runs in worker thread)."""
    if local_repo_path:
        candidate = Path(local_repo_path)
        if candidate.exists() and candidate.is_dir():
            return candidate, None

    if worktree_path:
        wt = Path(worktree_path)
        if wt.exists() and wt.is_dir():
            return wt, None

    if clone_url:
        temp_checkout = Path(tempfile.mkdtemp(prefix="deepreviewer_bootstrap_"))
        try:
            proc = subprocess.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "25",
                    "--single-branch",
                    clone_url,
                    str(temp_checkout / "repo"),
                ],
                capture_output=True,
                text=True,
                timeout=45,
                check=False,
            )
            if proc.returncode == 0 and (temp_checkout / "repo").exists():
                return temp_checkout / "repo", temp_checkout
            logger.warning(
                "Shallow clone failed for bootstrap of %s: %s",
                repo_full_name,
                proc.stderr[:240],
            )
        except Exception as exc:
            logger.warning("Shallow clone skipped for %s: %s", repo_full_name, exc)
        shutil.rmtree(temp_checkout, ignore_errors=True)
    return None, None


@router.get("/{repo_id}/profile")
async def get_repo_profile(
    repo_id: str,
    user: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    repo = await _get_accessible_repo(session, user=user, repo_id=repo_id)
    profile = (
        await session.execute(
            select(RepoSkillProfile).where(RepoSkillProfile.repository_id == repo.id).limit(1)
        )
    ).scalar_one_or_none()

    bootstrapped_dict = (
        {
            "pack_yaml": profile.pack_yaml,
            "rubric_md": profile.rubric_markdown,
            "skills_json": profile.skills_json,
        }
        if profile is not None
        else None
    )
    eff = container.pack_registry.resolve_effective_pack(
        repo.full_name,
        preferred_pack_id=repo.pack_id,
        bootstrapped_profile=bootstrapped_dict,
    )
    return {
        "profile": _serialize_profile(
            repo, profile, eff.source, eff.pack_id, eff.manifest.name
        )
    }


@router.post("/{repo_id}/bootstrap")
async def bootstrap_repo_profile(
    repo_id: str,
    body: BootstrapRepoRequest,
    request: Request,
    user: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    enforce_llm_rate_limit(
        request,
        user_id=user.id,
        tier="heavy",
        endpoint="repo_bootstrap",
        limit_rpm=container.settings.llm_heavy_rpm,
    )
    repo = await _get_accessible_repo(session, user=user, repo_id=repo_id)

    ws = (
        await session.execute(
            select(Workspace)
            .where(
                Workspace.repository_id == repo.id,
                Workspace.worktree_path.is_not(None),
            )
            .order_by(Workspace.updated_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    inspect_dir, temp_checkout = await asyncio.to_thread(
        _prepare_bootstrap_dir,
        body.local_repo_path,
        ws.worktree_path if ws else None,
        repo.clone_url,
        repo.full_name,
    )

    # Build ModelRouterFactory using TenantSettings / InstanceConfig / Settings credentials
    tenant_cfg = (
        await session.execute(
            select(TenantSetting).where(TenantSetting.user_id == user.id).limit(1)
        )
    ).scalar_one_or_none()
    inst = (await session.execute(select(InstanceConfig).limit(1))).scalar_one_or_none()

    api_key: str | None = None
    base_url: str | None = None
    if tenant_cfg and tenant_cfg.encrypted_sub2api_key:
        api_key = container.cipher.decrypt(tenant_cfg.encrypted_sub2api_key)
    elif inst and inst.encrypted_llm_api_key:
        api_key = container.cipher.decrypt(inst.encrypted_llm_api_key)

    if tenant_cfg and tenant_cfg.sub2api_base_url:
        base_url = tenant_cfg.sub2api_base_url
    elif inst and inst.llm_base_url:
        base_url = inst.llm_base_url

    provider_preset = (
        inst.llm_provider_preset if inst and inst.llm_provider_preset else None
    )
    llm_tier = inst.llm_tier if inst and inst.llm_tier else None

    router_factory = ModelRouterFactory.from_settings(
        container.settings,
        tenant_base_url=base_url,
        tenant_api_key=api_key,
        role_overrides=(tenant_cfg.model_overrides_json or {}) if tenant_cfg else None,
        provider_preset=provider_preset,
        llm_tier=llm_tier,
    )

    try:
        workflow = RepoBootstrapWorkflow(max_budget_usd=BOOTSTRAP_MAX_BUDGET_USD)
        result = await workflow.run(
            repo_full_name=repo.full_name,
            repo_path=inspect_dir,
            default_branch=repo.default_branch or "main",
            model_router=router_factory,
            use_live_llm=body.use_live_llm,
        )
    finally:
        if temp_checkout is not None:
            shutil.rmtree(temp_checkout, ignore_errors=True)

    profile = (
        await session.execute(
            select(RepoSkillProfile).where(RepoSkillProfile.repository_id == repo.id).limit(1)
        )
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if profile is None:
        profile = RepoSkillProfile(
            repository_id=repo.id,
            source="bootstrapped",
            pack_yaml=result.pack_yaml,
            rubric_markdown=result.rubric_md,
            skills_json=result.skills_json,
            detected_languages_json=result.detected_languages,
            bootstrap_status="COMPLETED",
            bootstrap_cost_usd=result.estimated_cost_usd,
            bootstrapped_at=now,
        )
        session.add(profile)
    else:
        profile.source = "bootstrapped"
        profile.pack_yaml = result.pack_yaml
        profile.rubric_markdown = result.rubric_md
        profile.skills_json = result.skills_json
        profile.detected_languages_json = result.detected_languages
        profile.bootstrap_status = "COMPLETED"
        profile.bootstrap_cost_usd = result.estimated_cost_usd
        profile.bootstrapped_at = now

    await session.flush()
    eff = container.pack_registry.resolve_effective_pack(
        repo.full_name,
        preferred_pack_id=repo.pack_id,
        bootstrapped_profile={
            "pack_yaml": profile.pack_yaml,
            "rubric_md": profile.rubric_markdown,
            "skills_json": profile.skills_json,
        },
    )
    return {
        "ok": True,
        "summary": result.summary,
        "used_llm": result.used_llm,
        "estimated_cost_usd": result.estimated_cost_usd,
        "recommended_sandbox_image": result.recommended_sandbox_image,
        "detected_manifests": result.detected_manifests,
        "detected_ci_files": result.detected_ci_files,
        "detected_linters": result.detected_linters,
        "profile": _serialize_profile(
            repo, profile, eff.source, eff.pack_id, eff.manifest.name
        ),
    }


@router.put("/{repo_id}/profile")
async def update_repo_profile(
    repo_id: str,
    body: UpdateRepoProfileRequest,
    user: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    repo = await _get_accessible_repo(session, user=user, repo_id=repo_id)

    if body.pack_yaml.strip():
        try:
            raw = yaml.safe_load(body.pack_yaml) or {}
            if not isinstance(raw, dict):
                raise ValueError("pack.yaml must be a YAML mapping")
            raw.setdefault("id", repo.name.lower())
            raw.setdefault("name", f"{repo.full_name} Pack")
            raw.setdefault("description", f"Custom profile for {repo.full_name}")
            SkillPackManifest.model_validate(raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid pack.yaml: {exc}") from exc

    if body.checks_yaml.strip():
        try:
            parse_checks_yaml(body.checks_yaml)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid checks.yaml: {exc}") from exc

    profile = (
        await session.execute(
            select(RepoSkillProfile).where(RepoSkillProfile.repository_id == repo.id).limit(1)
        )
    ).scalar_one_or_none()
    if profile is None:
        profile = RepoSkillProfile(
            repository_id=repo.id,
            source="bootstrapped",
            pack_yaml=body.pack_yaml,
            rubric_markdown=body.rubric_md,
            checks_yaml=body.checks_yaml,
            skills_json=body.skills_json,
            bootstrap_status="COMPLETED",
        )
        session.add(profile)
    else:
        profile.pack_yaml = body.pack_yaml
        profile.rubric_markdown = body.rubric_md
        profile.checks_yaml = body.checks_yaml
        profile.skills_json = body.skills_json
    await session.flush()

    eff = container.pack_registry.resolve_effective_pack(
        repo.full_name,
        preferred_pack_id=repo.pack_id,
        bootstrapped_profile={
            "pack_yaml": profile.pack_yaml,
            "rubric_md": profile.rubric_markdown,
            "skills_json": profile.skills_json,
        },
    )
    return {
        "ok": True,
        "profile": _serialize_profile(
            repo, profile, eff.source, eff.pack_id, eff.manifest.name
        ),
    }


@router.get("/{repo_id}/profile/export")
async def export_repo_profile_zip(
    repo_id: str,
    user: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> Response:
    repo = await _get_accessible_repo(session, user=user, repo_id=repo_id)
    profile = (
        await session.execute(
            select(RepoSkillProfile).where(RepoSkillProfile.repository_id == repo.id).limit(1)
        )
    ).scalar_one_or_none()

    if profile is not None and (profile.pack_yaml or profile.rubric_markdown or profile.skills_json):
        pack_yaml = profile.pack_yaml
        rubric_md = profile.rubric_markdown
        skills_json = list(profile.skills_json or [])
    else:
        eff = container.pack_registry.resolve_for_repo(
            repo.full_name, preferred_pack_id=repo.pack_id
        )
        pack_yaml = yaml.safe_dump(
            eff.manifest.model_dump(mode="json"), sort_keys=False, allow_unicode=True
        )
        rubric_md = eff.rubric_text or f"# Review Rubric — {repo.full_name}\n"
        skills_json = [
            {
                "name": sk.name,
                "description": sk.description,
                "path_triggers": sk.path_triggers,
                "content": sk.absolute_path.read_text(encoding="utf-8", errors="ignore")
                if sk.absolute_path.exists()
                else f"# {sk.name}\n\n{sk.description}\n",
            }
            for sk in eff.skills
        ]

    archive_bytes = build_deepreviewer_zip(
        pack_yaml=pack_yaml,
        rubric_md=rubric_md,
        skills_json=skills_json,
        checks_yaml=(profile.checks_yaml if profile else ""),
    )
    safe_name = repo.full_name.replace("/", "-")
    return Response(
        content=archive_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}-deepreviewer.zip"'
        },
    )


def _memory_namespace(tenant_id: str, repo_full_name: str) -> tuple[str, str, str]:
    import re

    safe_t = re.sub(r"[^A-Za-z0-9_.@+:~-]", "__", tenant_id)
    safe_r = re.sub(r"[^A-Za-z0-9_.@+:~-]", "__", repo_full_name)
    return ("memories", safe_t, safe_r)


@router.get("/{repo_id}/memory")
async def get_repo_memory(
    repo_id: str,
    user: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    """Read learned false-positive / reviewer memory (`/memories/AGENTS.md`) for this repository."""
    repo = await _get_accessible_repo(session, user=user, repo_id=repo_id)
    content = ""
    modified_at: str | None = None
    if container.persistence.store is not None:
        ns = _memory_namespace(repo.tenant_id, repo.full_name)
        item = await container.persistence.store.aget(ns, "AGENTS.md")
        if item and isinstance(item.value, dict):
            content = str(item.value.get("content") or "")
            raw_mod = item.value.get("modified_at")
            modified_at = str(raw_mod) if raw_mod else None
    return {
        "repository_id": repo.id,
        "full_name": repo.full_name,
        "content": content,
        "modified_at": modified_at,
    }


@router.put("/{repo_id}/memory")
async def update_repo_memory(
    repo_id: str,
    body: UpdateRepoMemoryRequest,
    user: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    """Edit or clear learned repository memory (`/memories/AGENTS.md`) directly from the UI."""
    repo = await _get_accessible_repo(session, user=user, repo_id=repo_id)
    now_iso = datetime.now(UTC).isoformat()
    cleaned = body.content.strip()
    if container.persistence.store is not None:
        ns = _memory_namespace(repo.tenant_id, repo.full_name)
        await container.persistence.store.aput(
            ns,
            "AGENTS.md",
            {
                "content": (cleaned + "\n") if cleaned else "",
                "encoding": "utf-8",
                "modified_at": now_iso,
            },
        )
    return {
        "ok": True,
        "repository_id": repo.id,
        "full_name": repo.full_name,
        "content": (cleaned + "\n") if cleaned else "",
        "modified_at": now_iso,
    }


@router.post("/{repo_id}/checks/dry-run")
async def dry_run_repo_policy_checks(
    repo_id: str,
    body: DryRunChecksRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Validate and execute draft `.deepreviewer/checks.yaml` at $0 cost against a synced PR or pasted diff."""
    if not is_maintainer_or_admin_user(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only repository maintainers or admins can dry-run policy checks.",
        )
    repo = await _get_accessible_repo(session, user=user, repo_id=repo_id)

    try:
        policy = parse_checks_yaml(body.checks_yaml)
    except Exception as exc:
        return {
            "ok": False,
            "valid_yaml": False,
            "validation_error": str(exc),
            "rules_count": 0,
            "files_scanned": 0,
            "source_label": "",
            "findings": [],
            "suppressed_count": 0,
            "suppressed_findings": [],
        }

    raw_diff = ""
    source_label = "Custom Diff"
    if body.pr_id and body.pr_id.strip():
        pr_row = await session.get(PullRequestRecord, body.pr_id.strip())
        if pr_row is None or pr_row.repository_id != repo.id:
            raise HTTPException(status_code=404, detail="Pull Request not found in this repository")
        raw_diff = pr_row.raw_diff_cache or ""
        prefix = "!" if (repo.forge_type or "").lower() == "gitlab" else "#"
        source_label = f"{prefix}{pr_row.pr_number} {pr_row.title[:60]}"
    elif body.diff_text:
        raw_diff = body.diff_text[:500_000]

    parsed_files = parse_unified_diff(raw_diff) if raw_diff.strip() else []
    raw_findings = (
        evaluate_policy_checks(policy, parsed_files=parsed_files) if parsed_files else []
    )
    directives = extract_inline_suppressions(parsed_files) if parsed_files else {}
    kept_findings, suppressed_records = filter_suppressed_findings(raw_findings, directives)

    return {
        "ok": True,
        "valid_yaml": True,
        "validation_error": None,
        "rules_count": len([r for r in policy.checks if r.enabled]),
        "files_scanned": len(parsed_files),
        "source_label": source_label,
        "findings": [
            {
                "rule_id": f.rule_id,
                "severity": f.severity,
                "category": f.category,
                "title": f.title,
                "message": f.message,
                "file_path": f.file_path,
                "line": f.line,
                "suggestion": f.suggestion,
            }
            for f in kept_findings
        ],
        "suppressed_count": len(suppressed_records),
        "suppressed_findings": suppressed_records,
    }
