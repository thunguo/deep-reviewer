"""Workspace Lifecycle State Machine: PROVISIONING -> ACTIVE -> SUSPENDED (48h TTL) -> REACTIVATING / DESTROYED."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewer_core.persistence.models import Repository, Workspace, WorkspaceStatus
from reviewer_core.sandbox.git_worktree import GitMirrorWorktreeManager, MergePreparationResult
from reviewer_core.sandbox.runtime import (
    DockerIsolatedPodRuntime,
    ReadonlyNoSandboxRuntime,
    SandboxHandle,
    WorkspaceRuntime,
    arun_runtime_call,
    is_docker_available,
)
from reviewer_core.sandbox.toolchain import SandboxPlan, detect_sandbox_plan

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class WorkspaceLifecycleService:
    """Orchestrates PR workspace provisioning, 0-compute suspension, re-review reactivation, and merge/48h destruction."""

    def __init__(
        self,
        *,
        git_manager: GitMirrorWorktreeManager,
        runtime: WorkspaceRuntime,
        suspend_ttl_hours: int = 48,
    ) -> None:
        self.git_manager = git_manager
        self.runtime = runtime
        self.suspend_ttl_hours = suspend_ttl_hours

    def _to_handle(self, ws: Workspace) -> SandboxHandle:
        return SandboxHandle(
            workspace_id=ws.id,
            driver=ws.driver,
            worktree_path=Path(ws.worktree_path) if ws.worktree_path else Path("."),
            container_id=ws.container_id,
            pause_container_id=ws.pause_container_id,
            active_sidecars=list(ws.active_sidecars_json or []),
        )

    async def activate_or_provision(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        repository: Repository,
        pr_number: int,
        repo_url: str,
        base_branch: str,
        image: str,
        pr_ref: str | None = None,
        companion_mounts: dict[str, str] | None = None,
        extra_env: dict[str, str] | None = None,
        sandbox_mode_override: str | None = None,
        sandbox_network_mode_override: str | None = None,
        git_access_token: str | None = None,
        ca_bundle: str | None = None,
        forge_type: str | None = None,
    ) -> tuple[Workspace, SandboxHandle, MergePreparationResult]:
        """Activate a SUSPENDED workspace (warm resume) or provision/rehydrate a fresh one from latest base."""
        resolved_forge_type = (
            forge_type or getattr(repository, "forge_type", None) or "github"
        ).strip().lower()
        stmt = (
            select(Workspace)
            .where(
                Workspace.tenant_id == tenant_id,
                Workspace.repository_id == repository.id,
                Workspace.pr_number == pr_number,
            )
            .order_by(Workspace.created_at.desc())
            .limit(1)
        )
        existing = (await session.execute(stmt)).scalar_one_or_none()

        # Case 1: Existing SUSPENDED workspace -> Reactivate warmly!
        if existing is not None and existing.status == WorkspaceStatus.SUSPENDED.value and existing.worktree_path:
            wt_path = Path(existing.worktree_path)
            if wt_path.exists():  # noqa: ASYNC240
                existing.status = WorkspaceStatus.REACTIVATING.value
                existing.expires_at = None
                existing.suspended_at = None
                await session.flush()

                handle = self._to_handle(existing)
                await arun_runtime_call(self.runtime.resume, handle)
                mirror_path = await arun_runtime_call(
                    self.git_manager.ensure_mirror,
                    repository.full_name,
                    repo_url,
                    access_token=git_access_token,
                    ca_bundle=ca_bundle,
                    forge_type=resolved_forge_type,
                )
                merge_res = await self.git_manager.async_existing_worktree(
                    mirror_path=mirror_path,
                    worktree_path=wt_path,
                    repo_url=repo_url,
                    base_branch=base_branch,
                    pr_number=pr_number,
                    pr_ref=pr_ref,
                    access_token=git_access_token,
                    ca_bundle=ca_bundle,
                    forge_type=resolved_forge_type,
                )

                existing.status = WorkspaceStatus.ACTIVE.value
                existing.base_sha = merge_res.base_sha
                existing.head_sha = merge_res.head_sha
                existing.has_conflict = merge_res.has_conflict
                existing.conflict_files_json = merge_res.conflicted_files
                existing.reactivation_count = (existing.reactivation_count or 0) + 1
                await session.flush()
                logger.info(
                    "Reactivated workspace %s for %s#%d (reactivation #%d)",
                    existing.id,
                    repository.full_name,
                    pr_number,
                    existing.reactivation_count,
                )
                return existing, handle, merge_res

        # Case 2: Existing ACTIVE workspace -> sync in place
        if existing is not None and existing.status == WorkspaceStatus.ACTIVE.value and existing.worktree_path:
            wt_path = Path(existing.worktree_path)
            if wt_path.exists():
                handle = self._to_handle(existing)
                mirror_path = await arun_runtime_call(
                    self.git_manager.ensure_mirror,
                    repository.full_name,
                    repo_url,
                    access_token=git_access_token,
                    ca_bundle=ca_bundle,
                    forge_type=resolved_forge_type,
                )
                merge_res = await self.git_manager.async_existing_worktree(
                    mirror_path=mirror_path,
                    worktree_path=wt_path,
                    repo_url=repo_url,
                    base_branch=base_branch,
                    pr_number=pr_number,
                    pr_ref=pr_ref,
                    access_token=git_access_token,
                    ca_bundle=ca_bundle,
                    forge_type=resolved_forge_type,
                )
                existing.base_sha = merge_res.base_sha
                existing.head_sha = merge_res.head_sha
                existing.has_conflict = merge_res.has_conflict
                existing.conflict_files_json = merge_res.conflicted_files
                await session.flush()
                return existing, handle, merge_res

        # Case 3: No active/suspended workspace (or previously DESTROYED after 48h) -> Provision fresh (preserve thread_id if re-hydrating!)
        thread_id = existing.langgraph_thread_id if existing is not None else str(uuid.uuid4())
        ws = Workspace(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            repository_id=repository.id,
            pr_number=pr_number,
            base_branch=base_branch,
            status=WorkspaceStatus.PROVISIONING.value,
            driver=self.runtime.driver_name,
            langgraph_thread_id=thread_id,
            reactivation_count=(existing.reactivation_count + 1) if existing is not None else 0,
        )
        session.add(ws)
        await session.flush()

        try:
            merge_res = await self.git_manager.aprepare_pr_worktree(
                workspace_id=ws.id,
                repo_full_name=repository.full_name,
                repo_url=repo_url,
                base_branch=base_branch,
                pr_number=pr_number,
                pr_ref=pr_ref,
                access_token=git_access_token,
                ca_bundle=ca_bundle,
                forge_type=resolved_forge_type,
            )

            # Resolve 3-tier adaptive sandbox plan once worktree is checked out
            effective_sandbox_mode = sandbox_mode_override or getattr(repository, "sandbox_mode", "auto") or "auto"
            docker_ok = True
            if isinstance(self.runtime, DockerIsolatedPodRuntime):
                docker_ok = await arun_runtime_call(is_docker_available, self.runtime._docker_host)

            plan: SandboxPlan = detect_sandbox_plan(
                merge_res.worktree_path,
                repo_sandbox_mode=effective_sandbox_mode,
                custom_image=getattr(repository, "sandbox_image_override", None),
                pack_image=image,
                docker_available=docker_ok,
            )

            target_runtime: WorkspaceRuntime = self.runtime
            if plan.mode == "readonly_no_sandbox":
                target_runtime = ReadonlyNoSandboxRuntime()
                ws.driver = target_runtime.driver_name

            effective_network_mode = (
                sandbox_network_mode_override
                or getattr(repository, "sandbox_network_mode", "bridge")
                or "bridge"
            )
            try:
                handle = await arun_runtime_call(
                    target_runtime.provision,
                    workspace_id=ws.id,
                    worktree_path=merge_res.worktree_path,
                    image=plan.image,
                    companion_mounts=companion_mounts,
                    extra_env=extra_env,
                    mem_limit=plan.mem_limit,
                    nano_cpus=plan.nano_cpus,
                    pids_limit=plan.pids_limit,
                    network_mode=effective_network_mode,
                )
            except Exception as prov_exc:
                if isinstance(target_runtime, DockerIsolatedPodRuntime):
                    logger.warning(
                        "Docker sandbox provision failed for %s#%d (%s); falling back to readonly_no_sandbox",
                        repository.full_name,
                        pr_number,
                        prov_exc,
                    )
                    fallback_rt = ReadonlyNoSandboxRuntime()
                    ws.driver = fallback_rt.driver_name
                    handle = await arun_runtime_call(
                        fallback_rt.provision,
                        workspace_id=ws.id,
                        worktree_path=merge_res.worktree_path,
                        image="none",
                    )
                else:
                    raise

            ws.worktree_path = str(merge_res.worktree_path)
            ws.container_id = handle.container_id
            ws.pause_container_id = handle.pause_container_id
            ws.base_sha = merge_res.base_sha
            ws.head_sha = merge_res.head_sha
            ws.has_conflict = merge_res.has_conflict
            ws.conflict_files_json = merge_res.conflicted_files
            ws.status = WorkspaceStatus.ACTIVE.value
            await session.flush()
            return ws, handle, merge_res
        except Exception:
            ws.status = WorkspaceStatus.ERROR.value
            await session.flush()
            raise

    async def suspend_workspace(
        self,
        session: AsyncSession,
        workspace: Workspace,
        *,
        now: datetime | None = None,
        ttl_hours: int | None = None,
    ) -> Workspace:
        """Suspend workspace immediately after review: free sidecar & container compute, start 48h TTL."""
        ts = now or _utcnow()
        effective_ttl = ttl_hours if ttl_hours is not None else self.suspend_ttl_hours
        handle = self._to_handle(workspace)
        await arun_runtime_call(self.runtime.suspend, handle)

        workspace.active_sidecars_json = []
        workspace.status = WorkspaceStatus.SUSPENDED.value
        workspace.suspended_at = ts
        workspace.expires_at = ts + timedelta(hours=effective_ttl)
        await session.flush()
        logger.info("Suspended workspace %s; scheduled auto-destroy at %s", workspace.id, workspace.expires_at.isoformat())
        return workspace

    async def destroy_workspace(
        self,
        session: AsyncSession,
        workspace: Workspace,
        *,
        reason: str,
        repo_full_name: str | None = None,
        now: datetime | None = None,
    ) -> Workspace:
        """Permanently destroy containers, sidecars, and git worktree while preserving DB review records."""
        if workspace.status == WorkspaceStatus.DESTROYED.value:
            return workspace

        workspace.status = WorkspaceStatus.DESTROYING.value
        await session.flush()

        handle = self._to_handle(workspace)
        await arun_runtime_call(self.runtime.destroy, handle)

        if workspace.worktree_path:
            mirror_path: Path | None = None
            if repo_full_name:
                candidate = self.git_manager.mirror_root / f"{repo_full_name.replace('/', '_')}.git"
                if candidate.exists():
                    mirror_path = candidate
            await self.git_manager.aremove_worktree(mirror_path, Path(workspace.worktree_path))

        workspace.active_sidecars_json = []
        workspace.status = WorkspaceStatus.DESTROYED.value
        workspace.destroyed_at = now or _utcnow()
        workspace.destroy_reason = reason
        workspace.expires_at = None
        await session.flush()
        logger.info("Destroyed workspace %s (reason=%s)", workspace.id, reason)
        return workspace

    async def reap_expired_workspaces(self, session: AsyncSession, *, now: datetime | None = None) -> list[str]:
        """Destroy all SUSPENDED workspaces whose 48h idle TTL has expired without reactivation."""
        cutoff = now or _utcnow()
        stmt = select(Workspace).where(
            Workspace.status == WorkspaceStatus.SUSPENDED.value,
            Workspace.expires_at.is_not(None),
            Workspace.expires_at <= cutoff,
        )
        expired = list((await session.execute(stmt)).scalars().all())
        destroyed_ids: list[str] = []
        for ws in expired:
            repo = await session.get(Repository, ws.repository_id)
            await self.destroy_workspace(
                session,
                ws,
                reason="TTL_48H_EXPIRED",
                repo_full_name=repo.full_name if repo else None,
                now=cutoff,
            )
            destroyed_ids.append(ws.id)
        return destroyed_ids

    async def destroy_for_closed_pr(
        self,
        session: AsyncSession,
        *,
        repo_full_name: str,
        pr_number: int,
        merged: bool,
        now: datetime | None = None,
    ) -> list[str]:
        """Immediately destroy all workspaces belonging to a merged or closed PR."""
        stmt = (
            select(Workspace)
            .join(Repository, Workspace.repository_id == Repository.id)
            .where(
                Repository.full_name == repo_full_name,
                Workspace.pr_number == pr_number,
                Workspace.status != WorkspaceStatus.DESTROYED.value,
            )
        )
        targets = list((await session.execute(stmt)).scalars().all())
        reason = "PR_MERGED" if merged else "PR_CLOSED"
        destroyed_ids: list[str] = []
        for ws in targets:
            await self.destroy_workspace(
                session,
                ws,
                reason=reason,
                repo_full_name=repo_full_name,
                now=now,
            )
            destroyed_ids.append(ws.id)
        return destroyed_ids
