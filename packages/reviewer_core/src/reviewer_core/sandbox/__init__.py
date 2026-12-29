"""Sandbox runtime, adaptive toolchain detector, and workspace lifecycle exports."""

from reviewer_core.sandbox.git_worktree import (
    TRUSTED_CONFIG_PATHSPECS,
    ConflictPatchVerification,
    GitMirrorWorktreeManager,
    MergePreparationResult,
    detect_untrusted_config_modifications,
    export_trusted_base_config,
)
from reviewer_core.sandbox.lifecycle import WorkspaceLifecycleService
from reviewer_core.sandbox.preflight import (
    PreflightPlan,
    PreflightResult,
    build_universal_preflight_plan,
    run_universal_preflight,
)
from reviewer_core.sandbox.runtime import (
    DockerIsolatedPodRuntime,
    DockerPodSandbox,
    LocalWorktreeRuntime,
    LocalWorktreeSandbox,
    OpenSandboxRuntime,
    ReadonlyNoSandboxBackend,
    ReadonlyNoSandboxRuntime,
    SandboxHandle,
    WorkspaceRuntime,
    build_docker_pause_run_kwargs,
    build_workspace_runtime,
    is_docker_available,
    sanitize_sandbox_env,
)
from reviewer_core.sandbox.toolchain import (
    LANGUAGE_SANDBOX_IMAGES,
    SandboxEffectiveMode,
    SandboxPlan,
    ToolchainFingerprint,
    detect_repo_toolchain,
    detect_sandbox_plan,
)

__all__ = [
    "LANGUAGE_SANDBOX_IMAGES",
    "TRUSTED_CONFIG_PATHSPECS",
    "ConflictPatchVerification",
    "DockerIsolatedPodRuntime",
    "DockerPodSandbox",
    "GitMirrorWorktreeManager",
    "LocalWorktreeRuntime",
    "LocalWorktreeSandbox",
    "MergePreparationResult",
    "OpenSandboxRuntime",
    "PreflightPlan",
    "PreflightResult",
    "ReadonlyNoSandboxBackend",
    "ReadonlyNoSandboxRuntime",
    "SandboxEffectiveMode",
    "SandboxHandle",
    "SandboxPlan",
    "ToolchainFingerprint",
    "WorkspaceLifecycleService",
    "WorkspaceRuntime",
    "build_docker_pause_run_kwargs",
    "build_universal_preflight_plan",
    "build_workspace_runtime",
    "detect_repo_toolchain",
    "detect_sandbox_plan",
    "detect_untrusted_config_modifications",
    "export_trusted_base_config",
    "is_docker_available",
    "run_universal_preflight",
    "sanitize_sandbox_env",
]
