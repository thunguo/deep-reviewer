"""Pydantic v2 models for pluggable DeepReviewer Domain Skill Packs."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field


class CompanionRepoSpec(BaseModel):
    """Additional repository mounted alongside the target repo (e.g. seata-go-samples)."""

    name: str
    repo_url: str
    default_branch: str = "main"
    mount_path: str = "/samples"
    read_only: bool = True


class SandboxToolchainSpec(BaseModel):
    """Sandbox container image & toolchain configuration."""

    image_tag: str = "deepreviewer/sandbox-generic:latest"
    dockerfile: str | None = None
    primary_toolchain: str = "auto"
    e2e_toolchain: str | None = None
    default_timeout_seconds: int = 300
    env_vars: dict[str, str] = Field(default_factory=dict)
    shared_cache_dirs: list[str] = Field(default_factory=list)
    preflight_commands: list[str] = Field(default_factory=list)


class SidecarServiceSpec(BaseModel):
    """One sidecar container attached to the PR workspace's isolated Pod network."""

    name: str
    image: str
    env: dict[str, str] = Field(default_factory=dict)
    command: list[str] = Field(default_factory=list)
    ports: list[int] = Field(default_factory=list)
    healthcheck_cmd: list[str] = Field(default_factory=list)
    startup_timeout_seconds: int = 60
    init_sql_files: list[str] = Field(default_factory=list)


class SidecarProfileSpec(BaseModel):
    """Named multi-container E2E test topology (e.g. seata-at-mysql, seata-xa-dual-mysql)."""

    name: str
    description: str
    services: list[SidecarServiceSpec] = Field(default_factory=list)
    chaos_actions: list[str] = Field(default_factory=list)


class NormRuleSpec(BaseModel):
    """Declarative repository governance / static compliance rule."""

    id: str
    name: str
    description: str
    severity: Literal["P0", "P1", "P2"] = "P1"
    rule_type: Literal[
        "forbidden_paths",
        "release_note_block",
        "wip_title_block",
        "license_header",
        "go_version_guard",
        "import_grouping",
        "custom",
    ] = "custom"
    params: dict[str, Any] = Field(default_factory=dict)


class SkillEntry(BaseModel):
    """Parsed metadata for a progressive-disclosure SKILL.md bundle."""

    name: str
    description: str
    relative_path: str
    absolute_path: Path
    path_triggers: list[str] = Field(default_factory=list)
    license: str | None = None


class SkillPackManifest(BaseModel):
    """Declarative manifest loaded from packs/<pack_id>/pack.yaml."""

    id: str
    name: str
    version: str = "1.0.0"
    description: str
    repo_patterns: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    default_base_branch: str = "main"
    companion_repos: list[CompanionRepoSpec] = Field(default_factory=list)
    sandbox: SandboxToolchainSpec = Field(default_factory=SandboxToolchainSpec)
    sidecar_profiles_dir: str = "env_profiles"
    skills_dir: str = "skills"
    rubric_file: str = "rubric.md"
    norm_rules: list[NormRuleSpec] = Field(default_factory=list)
    protected_branches: list[str] = Field(default_factory=lambda: ["main", "master", "1.*", "2.*"])
    secret_allowlist_paths: list[str] = Field(default_factory=list)

    def has_norm_rule(self, rule_type: str) -> bool:
        """Check whether this pack declares a specific governance/static norm rule type."""
        return any(r.rule_type == rule_type for r in self.norm_rules)

    def get_norm_rules(self, rule_type: str) -> list[NormRuleSpec]:
        """Return all declared norm rules of a given type."""
        return [r for r in self.norm_rules if r.rule_type == rule_type]


class LoadedSkillPack(BaseModel):
    """Fully materialized Domain Skill Pack ready to wire into DeepAgents."""

    manifest: SkillPackManifest
    root_dir: Path
    skills: list[SkillEntry] = Field(default_factory=list)
    rubric_text: str = ""
    sidecar_profiles: dict[str, SidecarProfileSpec] = Field(default_factory=dict)
    source: Literal["repo_config", "bootstrapped", "builtin_pack", "generic"] = "builtin_pack"
    extra_instructions: str = ""

    @property
    def pack_id(self) -> str:
        return self.manifest.id

    @property
    def skills_root_dir(self) -> Path:
        return self.root_dir / self.manifest.skills_dir
