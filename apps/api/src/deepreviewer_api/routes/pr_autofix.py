"""Dedicated v4.0 Pull Request routes for Sandbox-Verified Autofix & Suggestions."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from reviewer_core.agent import (
    ModelRouterFactory,
    push_verified_fix_to_pr_branch,
    resolve_effective_repo_role,
    synthesize_and_verify_autofix,
)
from reviewer_core.forge.dispatch import is_gitlab_repo, resolve_repo_web_base
from reviewer_core.persistence import (
    GitHubCredential,
    PullRequestRecord,
    Repository,
    ReviewFinding,
    ReviewRun,
    TenantSetting,
    User,
    VerifiedFixPatch,
    Workspace,
    WorkspaceStatus,
    record_audit_event,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    can_access_pr_for_user,
    can_view_repository,
    get_container,
    get_current_user,
    get_db_session,
    require_interactive_human_session,
)
from deepreviewer_api.rate_limit import enforce_llm_rate_limit
from deepreviewer_api.schemas.api import (
    AutofixPushBranchRequest,
    AutofixVerifyRequest,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/prs", tags=["pull-requests-autofix"])


def serialize_verified_patch(patch: VerifiedFixPatch) -> dict[str, Any]:
    return {
        "id": patch.id,
        "repository_id": patch.repository_id,
        "review_run_id": patch.review_run_id,
        "pr_number": patch.pr_number,
        "head_sha": patch.head_sha,
        "finding_ids": list(patch.finding_ids_json or []),
        "target_files": list(patch.target_files_json or []),
        "git_apply_patch": patch.git_apply_patch,
        "per_finding_suggestions": dict(patch.per_finding_suggestions_json or {}),
        "explanation_markdown": patch.explanation_markdown,
        "verification_status": patch.verification_status,
        "verification_commands": list(patch.verification_commands_json or []),
        "verification_log": patch.verification_log,
        "repair_attempts": patch.repair_attempts,
        "applied_to_findings_at": (
            patch.applied_to_findings_at.isoformat() if patch.applied_to_findings_at else None
        ),
        "pushed_commit_sha": patch.pushed_commit_sha,
        "pushed_by_login": patch.pushed_by_login,
        "pushed_at": patch.pushed_at.isoformat() if patch.pushed_at else None,
        "created_by_login": patch.created_by_login,
        "created_at": patch.created_at.isoformat(),
    }


async def _load_authorized_pr(
    pr_id: str,
    user: User,
    session: AsyncSession,
) -> tuple[PullRequestRecord, Repository]:
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this Pull Request.",
        )
    return pr, repo


@router.get("/{pr_id}/autofix")
async def list_verified_fix_patches(
    pr_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """List synthesized & sandbox-verified autofix patches for a PR."""
    pr, repo = await _load_authorized_pr(pr_id, user, session)
    rows = list(
        (
            await session.execute(
                select(VerifiedFixPatch)
                .where(
                    VerifiedFixPatch.repository_id == repo.id,
                    VerifiedFixPatch.pr_number == pr.pr_number,
                )
                .order_by(VerifiedFixPatch.created_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    return {"patches": [serialize_verified_patch(r) for r in rows]}


@router.post("/{pr_id}/autofix/verify")
async def verify_autofix_for_findings(
    pr_id: str,
    req: AutofixVerifyRequest,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Synthesize and sandbox-verify a fix patch for 1..15 selected ReviewFindings."""
    enforce_llm_rate_limit(
        request,
        user_id=user.id,
        tier="interactive",
        endpoint="pr_autofix",
        limit_rpm=container.settings.llm_interactive_rpm,
    )
    pr, repo = await _load_authorized_pr(pr_id, user, session)

    runs = list(
        (
            await session.execute(
                select(ReviewRun)
                .where(
                    ReviewRun.repository_id == repo.id,
                    ReviewRun.pr_number == pr.pr_number,
                )
                .order_by(ReviewRun.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    if not runs:
        raise HTTPException(status_code=404, detail="No review runs found for this PR")
    target_run = (
        next((r for r in runs if r.id == req.run_id), runs[0]) if req.run_id else runs[0]
    )

    clean_ids = list(dict.fromkeys(fid.strip() for fid in req.finding_ids if fid.strip()))
    findings = list(
        (
            await session.execute(
                select(ReviewFinding).where(
                    ReviewFinding.id.in_(clean_ids),
                    ReviewFinding.review_run_id == target_run.id,
                )
            )
        )
        .scalars()
        .all()
    )
    if not findings:
        raise HTTPException(status_code=404, detail="No matching findings found in the selected review run")

    ws = (
        await session.execute(
            select(Workspace)
            .where(
                Workspace.repository_id == repo.id,
                Workspace.pr_number == pr.pr_number,
                Workspace.status != WorkspaceStatus.DESTROYED.value,
            )
            .order_by(Workspace.updated_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    wt_path = Path(ws.worktree_path) if (ws and ws.worktree_path) else None
    if wt_path is not None and not wt_path.exists():  # noqa: ASYNC240
        wt_path = None

    t_setting = (
        await session.execute(
            select(TenantSetting).where(TenantSetting.user_id == repo.tenant_id)
        )
    ).scalar_one_or_none()
    custom_key = (
        container.cipher.decrypt(
            t_setting.encrypted_sub2api_key, associated_data=repo.tenant_id
        )
        if t_setting and t_setting.encrypted_sub2api_key
        else None
    )
    llm: Any | None = None
    if bool(custom_key or container.settings.has_live_llm_key):
        try:
            rf = ModelRouterFactory.from_settings(
                container.settings,
                tenant_base_url=t_setting.sub2api_base_url if t_setting else None,
                tenant_api_key=custom_key,
                role_overrides=t_setting.model_overrides_json if t_setting else None,
            )
            llm = rf.build_model("chief_reviewer", temperature=0.0)
        except Exception as exc:
            logger.warning("Autofix live LLM init skipped: %s", exc)

    try:
        result = await synthesize_and_verify_autofix(
            findings=findings,
            worktree_path=wt_path,
            head_sha=pr.head_sha or target_run.head_sha or "",
            sandbox_mode=repo.sandbox_mode or "auto",
            allow_sandbox=req.allow_sandbox,
            llm=llm,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    patch_row = VerifiedFixPatch(
        tenant_id=repo.tenant_id,
        repository_id=repo.id,
        review_run_id=target_run.id,
        pr_number=pr.pr_number,
        head_sha=result.head_sha,
        finding_ids_json=[f.id for f in findings],
        target_files_json=result.target_files,
        git_apply_patch=result.git_apply_patch,
        per_finding_suggestions_json=result.per_finding_suggestions,
        explanation_markdown=result.explanation_markdown,
        verification_status=result.verification_status,
        verification_commands_json=result.verification_commands,
        verification_log=result.verification_log,
        repair_attempts=result.repair_attempts,
        created_by_login=user.github_login,
    )
    session.add(patch_row)
    await session.flush()

    return {"ok": True, "patch": serialize_verified_patch(patch_row)}


@router.post("/{pr_id}/autofix/{patch_id}/apply-suggestions")
async def apply_verified_patch_to_findings(
    pr_id: str,
    patch_id: str,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Write sandbox-verified `suggested_code` and `Verified` badge onto matched ReviewFindings."""
    pr, repo = await _load_authorized_pr(pr_id, user, session)
    patch = await session.get(VerifiedFixPatch, patch_id)
    if patch is None or patch.repository_id != repo.id or patch.pr_number != pr.pr_number:
        raise HTTPException(status_code=404, detail="Verified fix patch not found")

    finding_ids = list(patch.finding_ids_json or [])
    findings = list(
        (
            await session.execute(
                select(ReviewFinding).where(
                    ReviewFinding.id.in_(finding_ids),
                    ReviewFinding.review_run_id == patch.review_run_id,
                )
            )
        )
        .scalars()
        .all()
    )
    if not findings:
        raise HTTPException(status_code=404, detail="Target findings not found")

    per_sug = dict(patch.per_finding_suggestions_json or {})
    is_passed = patch.verification_status == "VERIFIED_PASSED"
    cmds_summary = ", ".join(patch.verification_commands_json or [])[:180]
    summary_text = (
        f"Sandbox verified ({cmds_summary or 'compile/test passed'})"
        if is_passed
        else f"Patch synthesized ({patch.verification_status})"
    )

    updated_ids: list[str] = []
    for f in findings:
        sug_entry = per_sug.get(f.id)
        if isinstance(sug_entry, dict) and str(sug_entry.get("suggested_code") or "").strip():
            f.suggested_code = str(sug_entry["suggested_code"])
        f.suggestion_verified = is_passed
        f.suggestion_verified_patch_id = patch.id
        f.suggestion_verification_summary = summary_text[:300]
        updated_ids.append(f.id)

    patch.applied_to_findings_at = datetime.now(UTC)
    await record_audit_event(
        session,
        actor=user,
        action="autofix_apply_suggestions",
        resource_type="verified_fix_patch",
        resource_id=patch.id,
        summary=f"Applied verified fix suggestions to {len(updated_ids)} finding(s) on {repo.full_name}#{pr.pr_number}",
        metadata={
            "pr_number": pr.pr_number,
            "verification_status": patch.verification_status,
            "finding_ids": updated_ids,
        },
        ip_address=request.client.host if request.client else None,
    )
    await session.flush()

    return {
        "ok": True,
        "updated_finding_ids": updated_ids,
        "suggestion_verified": is_passed,
        "patch": serialize_verified_patch(patch),
    }


@router.post("/{pr_id}/autofix/{patch_id}/push-branch")
async def push_verified_autofix_to_branch(
    pr_id: str,
    patch_id: str,
    req: AutofixPushBranchRequest,
    request: Request,
    user: Annotated[User, Depends(require_interactive_human_session)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Zero-Trust human-confirmed push of a verified fix commit onto the PR head branch."""
    if not req.confirm_push:
        raise HTTPException(
            status_code=400,
            detail="Explicit human confirmation (`confirm_push: true`) is required before pushing a commit.",
        )
    pr, repo = await _load_authorized_pr(pr_id, user, session)
    eff_role = resolve_effective_repo_role(user, repo)
    if eff_role not in {"admin", "maintainer"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only repository maintainers or admins may push verified fix commits.",
        )
    patch = await session.get(VerifiedFixPatch, patch_id)
    if patch is None or patch.repository_id != repo.id or patch.pr_number != pr.pr_number:
        raise HTTPException(status_code=404, detail="Verified fix patch not found")
    if patch.verification_status == "VERIFICATION_FAILED":
        raise HTTPException(
            status_code=400,
            detail="Cannot push a patch whose sandbox verification failed.",
        )

    same_repo = (pr.head_repo_full_name or repo.full_name).lower() == repo.full_name.lower()
    if not same_repo and not pr.maintainer_can_modify:
        raise HTTPException(
            status_code=403,
            detail="Fork PR does not allow maintainer edits; download and share the git apply patch instead.",
        )

    cred = (
        await session.execute(
            select(GitHubCredential).where(GitHubCredential.user_id == user.id)
        )
    ).scalar_one_or_none()
    access_token = ""
    if cred is not None:
        if is_gitlab_repo(repo) and cred.encrypted_gitlab_pat_token:
            access_token = container.cipher.decrypt(
                cred.encrypted_gitlab_pat_token, associated_data=f"gitlab:{user.id}"
            )
        elif cred.encrypted_pat_token:
            access_token = container.cipher.decrypt(cred.encrypted_pat_token, associated_data=user.id)
        elif cred.encrypted_access_token:
            access_token = container.cipher.decrypt(
                cred.encrypted_access_token, associated_data=user.id
            )
    if not access_token or access_token.startswith("gho_demo_"):
        raise HTTPException(
            status_code=400,
            detail="Please configure your personal forge PAT before pushing commits.",
        )

    web_base = resolve_repo_web_base(repo)
    base_repo_url = repo.clone_url or f"{web_base}/{repo.full_name}.git"
    try:
        new_sha = await push_verified_fix_to_pr_branch(
            git_manager=container.git_manager,
            base_repo_full_name=repo.full_name,
            base_repo_url=base_repo_url,
            head_repo_full_name=pr.head_repo_full_name or repo.full_name,
            head_branch=pr.head_branch,
            base_branch=pr.base_branch,
            pr_number=pr.pr_number,
            expected_head_sha=patch.head_sha,
            git_apply_patch=patch.git_apply_patch,
            actor_github_login=user.github_login,
            actor_access_token=access_token,
            commit_message=req.commit_message,
            forge_api_base_url=repo.forge_api_base_url,
            ca_bundle=container.settings.forge_ca_bundle or None,
            forge_type=repo.forge_type or "github",
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    patch.pushed_commit_sha = new_sha
    patch.pushed_by_login = user.github_login
    patch.pushed_at = datetime.now(UTC)
    pr.head_sha = new_sha
    await record_audit_event(
        session,
        actor=user,
        action="autofix_push_branch",
        resource_type="verified_fix_patch",
        resource_id=patch.id,
        summary=f"Pushed verified autofix commit {new_sha[:7]} to {pr.head_repo_full_name or repo.full_name}:{pr.head_branch}",
        metadata={
            "pr_number": pr.pr_number,
            "commit_sha": new_sha,
            "finding_ids": list(patch.finding_ids_json or []),
        },
        ip_address=request.client.host if request.client else None,
    )
    await session.flush()

    return {
        "ok": True,
        "commit_sha": new_sha,
        "patch": serialize_verified_patch(patch),
    }
