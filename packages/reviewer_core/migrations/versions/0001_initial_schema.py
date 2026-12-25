"""Initial multi-tenant DeepReviewer schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-25
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("github_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("github_login", sa.String(120), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=True),
        sa.Column("email", sa.String(255), nullable=True),
        sa.Column("avatar_url", sa.String(500), nullable=True),
        sa.Column("role", sa.String(32), nullable=False, server_default="member"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_github_id", "users", ["github_id"])
    op.create_index("ix_users_github_login", "users", ["github_login"])

    op.create_table(
        "github_credentials",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("encrypted_access_token", sa.Text(), nullable=False),
        sa.Column("scopes", sa.String(500), nullable=False),
        sa.Column("token_type", sa.String(32), nullable=False),
        sa.Column("rate_limit_remaining", sa.Integer(), nullable=False, server_default="5000"),
        sa.Column("rate_limit_reset_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "tenant_settings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("sub2api_base_url", sa.String(500), nullable=True),
        sa.Column("encrypted_sub2api_key", sa.Text(), nullable=True),
        sa.Column("model_overrides_json", sa.JSON(), nullable=False),
        sa.Column("default_patrol_cron", sa.String(64), nullable=False),
        sa.Column("auto_publish_patrol_comments", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("langfuse_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("langsmith_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "repositories",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner", sa.String(120), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("full_name", sa.String(320), nullable=False),
        sa.Column("default_branch", sa.String(120), nullable=False),
        sa.Column("pack_id", sa.String(64), nullable=False),
        sa.Column("patrol_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("patrol_cron", sa.String(64), nullable=False),
        sa.Column("auto_publish_reviews", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("clone_url", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "full_name", name="uq_tenant_repo_full_name"),
    )
    op.create_index("ix_repositories_tenant_id", "repositories", ["tenant_id"])

    op.create_table(
        "workspaces",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_id", sa.String(36), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pr_number", sa.Integer(), nullable=False),
        sa.Column("base_branch", sa.String(120), nullable=False),
        sa.Column("base_sha", sa.String(64), nullable=True),
        sa.Column("head_sha", sa.String(64), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("driver", sa.String(48), nullable=False),
        sa.Column("worktree_path", sa.String(600), nullable=True),
        sa.Column("container_id", sa.String(128), nullable=True),
        sa.Column("pause_container_id", sa.String(128), nullable=True),
        sa.Column("active_sidecars_json", sa.JSON(), nullable=False),
        sa.Column("has_conflict", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("conflict_files_json", sa.JSON(), nullable=False),
        sa.Column("langgraph_thread_id", sa.String(128), nullable=False),
        sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("destroyed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("destroy_reason", sa.String(64), nullable=True),
        sa.Column("reactivation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_workspaces_tenant_repo_pr", "workspaces", ["tenant_id", "repository_id", "pr_number"])
    op.create_index("ix_workspaces_status_expires", "workspaces", ["status", "expires_at"])

    op.create_table(
        "review_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_id", sa.String(36), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True),
        sa.Column("pr_number", sa.Integer(), nullable=False),
        sa.Column("pr_title", sa.String(500), nullable=False),
        sa.Column("pr_author", sa.String(120), nullable=False),
        sa.Column("pr_body", sa.Text(), nullable=False),
        sa.Column("pr_url", sa.String(600), nullable=False),
        sa.Column("base_branch", sa.String(120), nullable=False),
        sa.Column("base_sha", sa.String(64), nullable=True),
        sa.Column("head_sha", sa.String(64), nullable=True),
        sa.Column("trigger_source", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("merge_verdict", sa.String(48), nullable=False),
        sa.Column("scorecard_json", sa.JSON(), nullable=False),
        sa.Column("summary_markdown", sa.Text(), nullable=False),
        sa.Column("raw_diff", sa.Text(), nullable=False),
        sa.Column("ci_summary_json", sa.JSON(), nullable=False),
        sa.Column("e2e_summary_json", sa.JSON(), nullable=False),
        sa.Column("rubric_evaluations_json", sa.JSON(), nullable=False),
        sa.Column("trace_url", sa.String(600), nullable=True),
        sa.Column("token_usage_json", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_review_runs_tenant_repo_pr", "review_runs", ["tenant_id", "repository_id", "pr_number"])

    op.create_table(
        "review_findings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("review_run_id", sa.String(36), sa.ForeignKey("review_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rule_id", sa.String(64), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("body_markdown", sa.Text(), nullable=False),
        sa.Column("file_path", sa.String(600), nullable=True),
        sa.Column("line_start", sa.Integer(), nullable=True),
        sa.Column("line_end", sa.Integer(), nullable=True),
        sa.Column("side", sa.String(16), nullable=False),
        sa.Column("suggested_code", sa.Text(), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("source_agent", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("github_comment_id", sa.BigInteger(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_review_findings_run", "review_findings", ["review_run_id"])

    op.create_table(
        "conflict_resolutions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("review_run_id", sa.String(36), sa.ForeignKey("review_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("workspace_id", sa.String(36), sa.ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pr_number", sa.Integer(), nullable=False),
        sa.Column("base_sha", sa.String(64), nullable=True),
        sa.Column("head_sha", sa.String(64), nullable=True),
        sa.Column("conflicted_files_json", sa.JSON(), nullable=False),
        sa.Column("git_apply_patch", sa.Text(), nullable=False),
        sa.Column("resolution_guide_markdown", sa.Text(), nullable=False),
        sa.Column("verification_status", sa.String(32), nullable=False),
        sa.Column("verification_log", sa.Text(), nullable=False),
        sa.Column("published_comment_id", sa.BigInteger(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "patrol_reports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_id", sa.String(36), sa.ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("patrol_date", sa.String(32), nullable=False),
        sa.Column("total_open_prs", sa.Integer(), nullable=False),
        sa.Column("conflicted_prs_count", sa.Integer(), nullable=False),
        sa.Column("ci_failing_prs_count", sa.Integer(), nullable=False),
        sa.Column("missing_release_note_count", sa.Integer(), nullable=False),
        sa.Column("summary_markdown", sa.Text(), nullable=False),
        sa.Column("items_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "trace_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("review_run_id", sa.String(36), sa.ForeignKey("review_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("agent_name", sa.String(64), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_trace_events_run_id", "trace_events", ["review_run_id", "id"])


def downgrade() -> None:
    for table in [
        "trace_events",
        "patrol_reports",
        "conflict_resolutions",
        "review_findings",
        "review_runs",
        "workspaces",
        "repositories",
        "tenant_settings",
        "github_credentials",
        "users",
    ]:
        op.drop_table(table)
