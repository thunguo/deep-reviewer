"""Multi-tenant & Community RBAC SQLAlchemy 2.0 ORM schema for DeepReviewer."""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _uuid_str() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    """Declarative base for all DeepReviewer tables."""


class UserRole(enum.StrEnum):
    ADMIN = "admin"
    MAINTAINER = "maintainer"
    CONTRIBUTOR = "contributor"


class WorkspaceStatus(enum.StrEnum):
    PROVISIONING = "PROVISIONING"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    REACTIVATING = "REACTIVATING"
    DESTROYING = "DESTROYING"
    DESTROYED = "DESTROYED"
    ERROR = "ERROR"


class ReviewStatus(enum.StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class MergeVerdict(enum.StrEnum):
    PENDING = "PENDING"
    READY_TO_MERGE = "READY_TO_MERGE"
    READY_WITH_MINOR_NITS = "READY_WITH_MINOR_NITS"
    NEEDS_AUTHOR_CHANGES = "NEEDS_AUTHOR_CHANGES"
    CONFLICT_OR_CI_BLOCKED = "CONFLICT_OR_CI_BLOCKED"
    ARCHITECTURE_HIGH_RISK = "ARCHITECTURE_HIGH_RISK"


class FindingStatus(enum.StrEnum):
    PENDING = "PENDING"
    PUBLISHED = "PUBLISHED"
    FALSE_POSITIVE = "FALSE_POSITIVE"
    DISMISSED = "DISMISSED"


class FindingResolutionStatus(enum.StrEnum):
    OPEN = "OPEN"
    ADDRESSED = "ADDRESSED"
    WONT_FIX = "WONT_FIX"
    FALSE_POSITIVE = "FALSE_POSITIVE"


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    github_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    github_login: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    auth_provider: Mapped[str] = mapped_column(String(32), default="github")
    external_subject: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True, index=True
    )
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    role: Mapped[str] = mapped_column(String(32), default=UserRole.CONTRIBUTOR.value)
    role_override: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ui_language: Mapped[str] = mapped_column(String(16), default="auto")
    is_local_solo_owner: Mapped[bool] = mapped_column(Boolean, default=False)
    github_repo_permissions_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    github_permissions_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    credential: Mapped[GitHubCredential | None] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )
    settings: Mapped[TenantSetting | None] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )


class GitHubCredential(Base):
    __tablename__ = "github_credentials"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True
    )
    encrypted_access_token: Mapped[str] = mapped_column(Text)
    scopes: Mapped[str] = mapped_column(String(500), default="public_repo,read:user,workflow")
    encrypted_pat_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    pat_scopes: Mapped[str] = mapped_column(String(500), default="")
    encrypted_gitlab_pat_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    encrypted_gitlab_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    gitlab_token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    gitlab_base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    gitlab_username: Mapped[str | None] = mapped_column(String(120), nullable=True)
    token_type: Mapped[str] = mapped_column(String(32), default="bearer")
    rate_limit_remaining: Mapped[int] = mapped_column(Integer, default=5000)
    rate_limit_reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    user: Mapped[User] = relationship(back_populates="credential")


class TenantSetting(Base):
    __tablename__ = "tenant_settings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True
    )
    sub2api_base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    encrypted_sub2api_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_overrides_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    default_patrol_cron: Mapped[str] = mapped_column(String(64), default="0 9 * * *")
    auto_publish_patrol_comments: Mapped[bool] = mapped_column(Boolean, default=False)
    langfuse_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    langsmith_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    user: Mapped[User] = relationship(back_populates="settings")


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("tenant_id", "full_name", name="uq_tenant_repo_full_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    owner: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(String(200))
    full_name: Mapped[str] = mapped_column(String(320), index=True)
    default_branch: Mapped[str] = mapped_column(String(120), default="master")
    pack_id: Mapped[str] = mapped_column(String(64), default="generic")
    patrol_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    patrol_cron: Mapped[str] = mapped_column(String(64), default="0 9 * * *")
    auto_publish_reviews: Mapped[bool] = mapped_column(Boolean, default=False)
    is_community_shared: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    forge_type: Mapped[str] = mapped_column(String(24), default="github")
    forge_api_base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    review_language: Mapped[str] = mapped_column(String(16), default="auto")
    sandbox_mode: Mapped[str] = mapped_column(String(32), default="auto")
    sandbox_network_mode: Mapped[str] = mapped_column(String(16), default="bridge")
    sandbox_image_override: Mapped[str | None] = mapped_column(String(255), nullable=True)
    auto_review_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    commit_status_mode: Mapped[str] = mapped_column(String(24), default="off")
    webhook_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    encrypted_webhook_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    contributor_daily_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    clone_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class PullRequestRecord(Base):
    """Synced GitHub Pull Request catalog for repository-driven review discovery."""

    __tablename__ = "pull_requests"
    __table_args__ = (
        UniqueConstraint("repository_id", "pr_number", name="uq_repo_pr_number"),
        Index("ix_pull_requests_repo_author", "repository_id", "author_login"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    repository_id: Mapped[str] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    pr_number: Mapped[int] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(500), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    author_login: Mapped[str] = mapped_column(String(120), index=True)
    author_avatar_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    state: Mapped[str] = mapped_column(String(24), default="open", index=True)
    draft: Mapped[bool] = mapped_column(Boolean, default=False)
    html_url: Mapped[str] = mapped_column(String(600), default="")
    base_branch: Mapped[str] = mapped_column(String(120), default="master")
    base_sha: Mapped[str] = mapped_column(String(64), default="")
    head_branch: Mapped[str] = mapped_column(String(160), default="")
    head_sha: Mapped[str] = mapped_column(String(64), default="")
    head_repo_full_name: Mapped[str] = mapped_column(String(255), default="")
    maintainer_can_modify: Mapped[bool] = mapped_column(Boolean, default=False)
    additions: Mapped[int] = mapped_column(Integer, default=0)
    deletions: Mapped[int] = mapped_column(Integer, default=0)
    changed_files: Mapped[int] = mapped_column(Integer, default=0)
    has_conflict: Mapped[bool] = mapped_column(Boolean, default=False)
    ci_status: Mapped[str] = mapped_column(String(32), default="pending")
    ci_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    timeline_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    pr_digest_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    labels_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    linked_issues_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    codeowners_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    git_hotspots_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    external_alerts_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    raw_diff_cache: Mapped[str] = mapped_column(Text, default="")
    merged_by_login: Mapped[str | None] = mapped_column(String(120), nullable=True)
    merged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auto_review_eligible_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    github_updated_at: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (
        Index("ix_workspaces_tenant_repo_pr", "tenant_id", "repository_id", "pr_number"),
        Index("ix_workspaces_status_expires", "status", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    pr_number: Mapped[int] = mapped_column(Integer, index=True)
    base_branch: Mapped[str] = mapped_column(String(120), default="master")
    base_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    head_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default=WorkspaceStatus.PROVISIONING.value, index=True)
    driver: Mapped[str] = mapped_column(String(48), default="docker_isolated_pod")
    worktree_path: Mapped[str | None] = mapped_column(String(600), nullable=True)
    container_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    pause_container_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    active_sidecars_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    has_conflict: Mapped[bool] = mapped_column(Boolean, default=False)
    conflict_files_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    langgraph_thread_id: Mapped[str] = mapped_column(String(128), default=_uuid_str)
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    destroyed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    destroy_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reactivation_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class ReviewRun(Base):
    __tablename__ = "review_runs"
    __table_args__ = (Index("ix_review_runs_tenant_repo_pr", "tenant_id", "repository_id", "pr_number"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    workspace_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True, index=True
    )
    triggered_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    triggered_by_login: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pr_number: Mapped[int] = mapped_column(Integer, index=True)
    pr_title: Mapped[str] = mapped_column(String(500), default="")
    pr_author: Mapped[str] = mapped_column(String(120), default="")
    pr_body: Mapped[str] = mapped_column(Text, default="")
    pr_url: Mapped[str] = mapped_column(String(600), default="")
    base_branch: Mapped[str] = mapped_column(String(120), default="master")
    base_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    head_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    trigger_source: Mapped[str] = mapped_column(String(32), default="manual")
    status: Mapped[str] = mapped_column(String(32), default=ReviewStatus.QUEUED.value, index=True)
    merge_verdict: Mapped[str] = mapped_column(String(48), default=MergeVerdict.PENDING.value)
    scorecard_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    pr_digest_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    summary_markdown: Mapped[str] = mapped_column(Text, default="")
    raw_diff: Mapped[str] = mapped_column(Text, default="")
    ci_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    e2e_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    rubric_evaluations_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    trace_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    token_usage_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    review_language_used: Mapped[str] = mapped_column(String(16), default="en")
    sandbox_mode_used: Mapped[str] = mapped_column(String(32), default="docker_isolated_pod")
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    previous_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    previous_head_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    incremental_diff: Mapped[str] = mapped_column(Text, default="")
    prior_verifications_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    issue_compliance_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    context_signals_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    published_review_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    published_by_login: Mapped[str | None] = mapped_column(String(120), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    findings: Mapped[list[ReviewFinding]] = relationship(
        back_populates="review_run", cascade="all, delete-orphan"
    )


class ReviewFinding(Base):
    __tablename__ = "review_findings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    review_run_id: Mapped[str] = mapped_column(ForeignKey("review_runs.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    rule_id: Mapped[str] = mapped_column(String(64), default="AGENT-REVIEW")
    severity: Mapped[str] = mapped_column(String(16), default="P1")
    category: Mapped[str] = mapped_column(String(64), default="correctness")
    title: Mapped[str] = mapped_column(String(500))
    body_markdown: Mapped[str] = mapped_column(Text)
    file_path: Mapped[str | None] = mapped_column(String(600), nullable=True)
    line_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    line_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    side: Mapped[str] = mapped_column(String(16), default="RIGHT")
    suggested_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    suggestion_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    suggestion_verified_patch_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    suggestion_verification_summary: Mapped[str | None] = mapped_column(String(300), nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_agent: Mapped[str] = mapped_column(String(64), default="chief_reviewer")
    status: Mapped[str] = mapped_column(String(32), default=FindingStatus.PENDING.value)
    resolution_status: Mapped[str] = mapped_column(
        String(32), default=FindingResolutionStatus.OPEN.value
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by_login: Mapped[str | None] = mapped_column(String(120), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by_login: Mapped[str | None] = mapped_column(String(120), nullable=True)
    github_comment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    review_run: Mapped[ReviewRun] = relationship(back_populates="findings")


class ConflictResolution(Base):
    __tablename__ = "conflict_resolutions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    review_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("review_runs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    repository_id: Mapped[str | None] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=True, index=True
    )
    workspace_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True
    )
    tenant_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    pr_number: Mapped[int] = mapped_column(Integer, index=True)
    base_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    head_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    conflicted_files_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    git_apply_patch: Mapped[str] = mapped_column(Text, default="")
    resolution_guide_markdown: Mapped[str] = mapped_column(Text, default="")
    verification_status: Mapped[str] = mapped_column(String(32), default="PENDING")
    verification_log: Mapped[str] = mapped_column(Text, default="")
    published_by_login: Mapped[str | None] = mapped_column(String(120), nullable=True)
    published_comment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pushed_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pushed_by_login: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class PatrolReport(Base):
    __tablename__ = "patrol_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    patrol_date: Mapped[str] = mapped_column(String(32), index=True)
    total_open_prs: Mapped[int] = mapped_column(Integer, default=0)
    conflicted_prs_count: Mapped[int] = mapped_column(Integer, default=0)
    ci_failing_prs_count: Mapped[int] = mapped_column(Integer, default=0)
    missing_release_note_count: Mapped[int] = mapped_column(Integer, default=0)
    summary_markdown: Mapped[str] = mapped_column(Text, default="")
    items_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class TraceEvent(Base):
    __tablename__ = "trace_events"
    __table_args__ = (Index("ix_trace_events_run_id", "review_run_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    review_run_id: Mapped[str] = mapped_column(ForeignKey("review_runs.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(48))
    agent_name: Mapped[str] = mapped_column(String(64), default="chief_reviewer")
    title: Mapped[str] = mapped_column(String(300), default="")
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class InstanceConfig(Base):
    """Singleton instance-level configuration for Solo / Community dual-mode deployment."""

    __tablename__ = "instance_configs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="default")
    deployment_mode: Mapped[str] = mapped_column(String(24), default="solo")
    onboarding_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    solo_password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    setup_token_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    llm_provider_preset: Mapped[str] = mapped_column(String(48), default="custom")
    llm_base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    encrypted_llm_api_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    llm_tier: Mapped[str] = mapped_column(String(24), default="balanced")
    model_overrides_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    fallback_llm_provider_preset: Mapped[str | None] = mapped_column(String(48), nullable=True)
    fallback_llm_base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    encrypted_fallback_llm_api_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    fallback_llm_tier: Mapped[str] = mapped_column(String(24), default="balanced")
    retention_days: Mapped[int] = mapped_column(Integer, default=90)
    daily_budget_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    monthly_budget_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    budget_alert_ratio: Mapped[float] = mapped_column(Float, default=0.8)
    contributor_daily_review_limit: Mapped[int] = mapped_column(Integer, default=3)
    default_ui_language: Mapped[str] = mapped_column(String(16), default="auto")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class RepoSkillProfile(Base):
    """Per-repository domain skill profile loaded from `.deepreviewer/` or AI Auto-Bootstrap."""

    __tablename__ = "repo_skill_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    repository_id: Mapped[str] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), unique=True, index=True
    )
    source: Mapped[str] = mapped_column(String(32), default="builtin_pack")
    repo_config_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pack_yaml: Mapped[str] = mapped_column(Text, default="")
    rubric_markdown: Mapped[str] = mapped_column(Text, default="")
    checks_yaml: Mapped[str] = mapped_column(Text, default="")
    skills_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    detected_languages_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    bootstrap_status: Mapped[str] = mapped_column(String(24), default="IDLE")
    bootstrap_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    bootstrap_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    bootstrapped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class NotificationChannel(Base):
    """Outbound high-signal notification webhook channel (Slack, Discord, Feishu, Telegram, Generic)."""

    __tablename__ = "notification_channels"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    repository_id: Mapped[str | None] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    channel_type: Mapped[str] = mapped_column(String(32))
    encrypted_target_url: Mapped[str] = mapped_column(Text)
    encrypted_signing_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    events_json: Mapped[list[str]] = mapped_column(
        JSON, default=lambda: ["review_draft_ready", "patrol_summary", "budget_alert"]
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class NotificationDelivery(Base):
    """Idempotent outbound notification delivery audit log."""

    __tablename__ = "notification_deliveries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    channel_id: Mapped[str] = mapped_column(
        ForeignKey("notification_channels.id", ondelete="CASCADE"), index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True)
    event_type: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(24), default="PENDING")
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_preview_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AuditLog(Base):
    """Append-only security & governance audit trail for sensitive workbench operations."""

    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_created_action", "created_at", "action"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    actor_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_login: Mapped[str] = mapped_column(String(120), default="system", index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    resource_type: Mapped[str] = mapped_column(String(48), default="")
    resource_id: Mapped[str] = mapped_column(String(120), default="")
    summary: Mapped[str] = mapped_column(String(500), default="")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )


class ApiToken(Base):
    """Scoped Personal API Token (`drv_...`) for headless CLI & IDE MCP clients.

    Only the SHA-256 digest (`token_hash`) and display prefix (`token_prefix`) are persisted.
    API tokens are strictly barred at the HTTP layer from human-only forge write operations
    (publishing reviews, approving PRs/MRs, pushing branches, or merging).
    """

    __tablename__ = "api_tokens"
    __table_args__ = (Index("ix_api_tokens_user_revoked", "user_id", "revoked_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    token_prefix: Mapped[str] = mapped_column(String(24))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    scopes_json: Mapped[list[str]] = mapped_column(
        JSON, default=lambda: ["read", "review", "triage"]
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class CopilotMessage(Base):
    """Persisted multi-turn Agentic Copilot conversation turn scoped to a PR."""

    __tablename__ = "copilot_messages"
    __table_args__ = (
        Index("ix_copilot_messages_repo_pr_created", "repository_id", "pr_number", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    repository_id: Mapped[str] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    pr_number: Mapped[int] = mapped_column(Integer, index=True)
    review_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("review_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16), default="user")
    author_login: Mapped[str] = mapped_column(String(120), default="")
    content_markdown: Mapped[str] = mapped_column(Text, default="")
    model_used: Mapped[str | None] = mapped_column(String(120), nullable=True)
    response_language: Mapped[str] = mapped_column(String(16), default="en")
    context_labels_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    tool_calls_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    sandbox_used: Mapped[bool] = mapped_column(Boolean, default=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class VerifiedFixPatch(Base):
    """Sandbox-verified autofix patch synthesized for one or more ReviewFindings."""

    __tablename__ = "verified_fix_patches"
    __table_args__ = (
        Index("ix_verified_fix_patches_repo_pr_created", "repository_id", "pr_number", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    repository_id: Mapped[str] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    review_run_id: Mapped[str] = mapped_column(
        ForeignKey("review_runs.id", ondelete="CASCADE"), index=True
    )
    pr_number: Mapped[int] = mapped_column(Integer, index=True)
    head_sha: Mapped[str] = mapped_column(String(64), default="")
    finding_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    target_files_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    git_apply_patch: Mapped[str] = mapped_column(Text, default="")
    per_finding_suggestions_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    explanation_markdown: Mapped[str] = mapped_column(Text, default="")
    verification_status: Mapped[str] = mapped_column(String(32), default="UNVERIFIED_NO_SANDBOX")
    verification_commands_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    verification_log: Mapped[str] = mapped_column(Text, default="")
    repair_attempts: Mapped[int] = mapped_column(Integer, default=0)
    applied_to_findings_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    pushed_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pushed_by_login: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_login: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class TeamMemoryEntry(Base):
    """Structured human-reviewed repository learning entry (PROPOSED -> ACTIVE / PROMOTED_TO_CHECK / ARCHIVED)."""

    __tablename__ = "team_memory_entries"
    __table_args__ = (
        Index("ix_team_memory_repo_status", "repository_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    repository_id: Mapped[str] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(32), default="team_convention")
    title: Mapped[str] = mapped_column(String(240), default="")
    rule_summary: Mapped[str] = mapped_column(Text, default="")
    path_glob: Mapped[str] = mapped_column(String(240), default="**")
    source_kind: Mapped[str] = mapped_column(String(32), default="fp_feedback")
    evidence_count: Mapped[int] = mapped_column(Integer, default=1)
    evidence_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    candidate_check_yaml: Mapped[str] = mapped_column(Text, default="")
    promoted_check_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="PROPOSED", index=True)
    reviewed_by_login: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class GoldenEvalCase(Base):
    """Curated or pinned Golden PR benchmark case derived from real human-triaged reviews."""

    __tablename__ = "golden_eval_cases"
    __table_args__ = (
        UniqueConstraint("repository_id", "pr_number", name="uq_golden_case_repo_pr"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    repository_id: Mapped[str] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    pr_number: Mapped[int] = mapped_column(Integer, index=True)
    pr_title: Mapped[str] = mapped_column(String(500), default="")
    source_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("review_runs.id", ondelete="SET NULL"), nullable=True
    )
    raw_diff: Mapped[str] = mapped_column(Text, default="")
    expected_tp_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    expected_fp_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by_login: Mapped[str] = mapped_column(String(120), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class GoldenEvalRun(Base):
    """Persisted Precision/Recall/F1 quality regression evaluation run against GoldenEvalCases."""

    __tablename__ = "golden_eval_runs"
    __table_args__ = (
        Index("ix_golden_eval_runs_repo_created", "repository_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    repository_id: Mapped[str] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    mode: Mapped[str] = mapped_column(String(32), default="policy_zero_cost")
    candidate_label: Mapped[str] = mapped_column(String(160), default="Current Policy")
    config_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    case_count: Mapped[int] = mapped_column(Integer, default=0)
    tp_hits: Mapped[int] = mapped_column(Integer, default=0)
    fp_hits: Mapped[int] = mapped_column(Integer, default=0)
    fn_misses: Mapped[int] = mapped_column(Integer, default=0)
    precision: Mapped[float] = mapped_column(Float, default=0.0)
    recall: Mapped[float] = mapped_column(Float, default=0.0)
    f1_score: Mapped[float] = mapped_column(Float, default=0.0)
    baseline_precision: Mapped[float | None] = mapped_column(Float, nullable=True)
    baseline_recall: Mapped[float | None] = mapped_column(Float, nullable=True)
    baseline_f1: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    case_results_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_by_login: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
