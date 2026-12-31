"""DeepReviewer v4.0 additive migration: Copilot multi-turn persistence, sandbox-verified autofix patches, and Round-over-Round incremental verification.

Revision ID: 0010_v4_closed_loop_review
Revises: 0009_v1_15_commit_status_mode
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_v4_closed_loop_review"
down_revision = "0009_v1_15_commit_status_mode"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)

    if insp.has_table("review_runs"):
        cols = {c["name"] for c in insp.get_columns("review_runs")}
        if "previous_run_id" not in cols:
            op.add_column("review_runs", sa.Column("previous_run_id", sa.String(length=36), nullable=True))
        if "previous_head_sha" not in cols:
            op.add_column("review_runs", sa.Column("previous_head_sha", sa.String(length=64), nullable=True))
        if "incremental_diff" not in cols:
            op.add_column(
                "review_runs",
                sa.Column("incremental_diff", sa.Text(), nullable=False, server_default=""),
            )
        if "prior_verifications_json" not in cols:
            op.add_column(
                "review_runs",
                sa.Column("prior_verifications_json", sa.JSON(), nullable=False, server_default="[]"),
            )

    if insp.has_table("review_findings"):
        cols = {c["name"] for c in insp.get_columns("review_findings")}
        if "suggestion_verified" not in cols:
            op.add_column(
                "review_findings",
                sa.Column("suggestion_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
            )
        if "suggestion_verified_patch_id" not in cols:
            op.add_column(
                "review_findings",
                sa.Column("suggestion_verified_patch_id", sa.String(length=36), nullable=True),
            )
        if "suggestion_verification_summary" not in cols:
            op.add_column(
                "review_findings",
                sa.Column("suggestion_verification_summary", sa.String(length=300), nullable=True),
            )

    if not insp.has_table("copilot_messages"):
        op.create_table(
            "copilot_messages",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "repository_id",
                sa.String(length=36),
                sa.ForeignKey("repositories.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("pr_number", sa.Integer(), nullable=False),
            sa.Column(
                "review_run_id",
                sa.String(length=36),
                sa.ForeignKey("review_runs.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "tenant_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("role", sa.String(length=16), nullable=False, server_default="user"),
            sa.Column("author_login", sa.String(length=120), nullable=False, server_default=""),
            sa.Column("content_markdown", sa.Text(), nullable=False, server_default=""),
            sa.Column("model_used", sa.String(length=120), nullable=True),
            sa.Column("response_language", sa.String(length=16), nullable=False, server_default="en"),
            sa.Column("context_labels_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("tool_calls_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("sandbox_used", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_copilot_messages_repository_id", "copilot_messages", ["repository_id"])
        op.create_index("ix_copilot_messages_pr_number", "copilot_messages", ["pr_number"])
        op.create_index("ix_copilot_messages_review_run_id", "copilot_messages", ["review_run_id"])
        op.create_index("ix_copilot_messages_tenant_id", "copilot_messages", ["tenant_id"])
        op.create_index("ix_copilot_messages_created_at", "copilot_messages", ["created_at"])
        op.create_index(
            "ix_copilot_messages_repo_pr_created",
            "copilot_messages",
            ["repository_id", "pr_number", "created_at"],
        )

    if not insp.has_table("verified_fix_patches"):
        op.create_table(
            "verified_fix_patches",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "tenant_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "repository_id",
                sa.String(length=36),
                sa.ForeignKey("repositories.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "review_run_id",
                sa.String(length=36),
                sa.ForeignKey("review_runs.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("pr_number", sa.Integer(), nullable=False),
            sa.Column("head_sha", sa.String(length=64), nullable=False, server_default=""),
            sa.Column("finding_ids_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("target_files_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("git_apply_patch", sa.Text(), nullable=False, server_default=""),
            sa.Column("per_finding_suggestions_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("explanation_markdown", sa.Text(), nullable=False, server_default=""),
            sa.Column(
                "verification_status",
                sa.String(length=32),
                nullable=False,
                server_default="UNVERIFIED_NO_SANDBOX",
            ),
            sa.Column("verification_commands_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("verification_log", sa.Text(), nullable=False, server_default=""),
            sa.Column("repair_attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("applied_to_findings_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("pushed_commit_sha", sa.String(length=64), nullable=True),
            sa.Column("pushed_by_login", sa.String(length=120), nullable=True),
            sa.Column("pushed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by_login", sa.String(length=120), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_verified_fix_patches_tenant_id", "verified_fix_patches", ["tenant_id"])
        op.create_index("ix_verified_fix_patches_repository_id", "verified_fix_patches", ["repository_id"])
        op.create_index("ix_verified_fix_patches_review_run_id", "verified_fix_patches", ["review_run_id"])
        op.create_index("ix_verified_fix_patches_pr_number", "verified_fix_patches", ["pr_number"])
        op.create_index("ix_verified_fix_patches_created_at", "verified_fix_patches", ["created_at"])
        op.create_index(
            "ix_verified_fix_patches_repo_pr_created",
            "verified_fix_patches",
            ["repository_id", "pr_number", "created_at"],
        )


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)

    if insp.has_table("verified_fix_patches"):
        op.drop_table("verified_fix_patches")
    if insp.has_table("copilot_messages"):
        op.drop_table("copilot_messages")

    if insp.has_table("review_findings"):
        cols = {c["name"] for c in insp.get_columns("review_findings")}
        for col in (
            "suggestion_verification_summary",
            "suggestion_verified_patch_id",
            "suggestion_verified",
        ):
            if col in cols:
                op.drop_column("review_findings", col)

    if insp.has_table("review_runs"):
        cols = {c["name"] for c in insp.get_columns("review_runs")}
        for col in (
            "prior_verifications_json",
            "incremental_diff",
            "previous_head_sha",
            "previous_run_id",
        ):
            if col in cols:
                op.drop_column("review_runs", col)
