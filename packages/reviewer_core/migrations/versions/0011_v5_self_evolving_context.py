"""DeepReviewer v5.0 additive migration: structured TeamMemoryEntry, GoldenEvalCase/Run, and PR/Review engineering context signals.

Revision ID: 0011_v5_self_evolving_context
Revises: 0010_v4_closed_loop_review
Create Date: 2027-01-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_v5_self_evolving_context"
down_revision = "0010_v4_closed_loop_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)

    if insp.has_table("pull_requests"):
        cols = {c["name"] for c in insp.get_columns("pull_requests")}
        for col in (
            "linked_issues_json",
            "codeowners_json",
            "git_hotspots_json",
            "external_alerts_json",
        ):
            if col not in cols:
                op.add_column(
                    "pull_requests",
                    sa.Column(col, sa.JSON(), nullable=False, server_default="[]"),
                )

    if insp.has_table("review_runs"):
        cols = {c["name"] for c in insp.get_columns("review_runs")}
        if "issue_compliance_json" not in cols:
            op.add_column(
                "review_runs",
                sa.Column("issue_compliance_json", sa.JSON(), nullable=False, server_default="[]"),
            )
        if "context_signals_json" not in cols:
            op.add_column(
                "review_runs",
                sa.Column("context_signals_json", sa.JSON(), nullable=False, server_default="{}"),
            )

    if not insp.has_table("team_memory_entries"):
        op.create_table(
            "team_memory_entries",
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
            sa.Column("kind", sa.String(length=32), nullable=False, server_default="team_convention"),
            sa.Column("title", sa.String(length=240), nullable=False, server_default=""),
            sa.Column("rule_summary", sa.Text(), nullable=False, server_default=""),
            sa.Column("path_glob", sa.String(length=240), nullable=False, server_default="**"),
            sa.Column("source_kind", sa.String(length=32), nullable=False, server_default="fp_feedback"),
            sa.Column("evidence_count", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("evidence_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("candidate_check_yaml", sa.Text(), nullable=False, server_default=""),
            sa.Column("promoted_check_id", sa.String(length=64), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="PROPOSED"),
            sa.Column("reviewed_by_login", sa.String(length=120), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_team_memory_entries_tenant_id", "team_memory_entries", ["tenant_id"])
        op.create_index("ix_team_memory_entries_repository_id", "team_memory_entries", ["repository_id"])
        op.create_index("ix_team_memory_entries_status", "team_memory_entries", ["status"])
        op.create_index("ix_team_memory_entries_created_at", "team_memory_entries", ["created_at"])
        op.create_index(
            "ix_team_memory_repo_status",
            "team_memory_entries",
            ["repository_id", "status"],
        )

    if not insp.has_table("golden_eval_cases"):
        op.create_table(
            "golden_eval_cases",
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
            sa.Column("pr_number", sa.Integer(), nullable=False),
            sa.Column("pr_title", sa.String(length=500), nullable=False, server_default=""),
            sa.Column(
                "source_run_id",
                sa.String(length=36),
                sa.ForeignKey("review_runs.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("raw_diff", sa.Text(), nullable=False, server_default=""),
            sa.Column("expected_tp_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("expected_fp_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("is_pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_by_login", sa.String(length=120), nullable=False, server_default="system"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("repository_id", "pr_number", name="uq_golden_case_repo_pr"),
        )
        op.create_index("ix_golden_eval_cases_tenant_id", "golden_eval_cases", ["tenant_id"])
        op.create_index("ix_golden_eval_cases_repository_id", "golden_eval_cases", ["repository_id"])
        op.create_index("ix_golden_eval_cases_pr_number", "golden_eval_cases", ["pr_number"])
        op.create_index("ix_golden_eval_cases_created_at", "golden_eval_cases", ["created_at"])

    if not insp.has_table("golden_eval_runs"):
        op.create_table(
            "golden_eval_runs",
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
            sa.Column("mode", sa.String(length=32), nullable=False, server_default="policy_zero_cost"),
            sa.Column("candidate_label", sa.String(length=160), nullable=False, server_default="Current Policy"),
            sa.Column("config_snapshot_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("case_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("tp_hits", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("fp_hits", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("fn_misses", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("precision", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("recall", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("f1_score", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("baseline_precision", sa.Float(), nullable=True),
            sa.Column("baseline_recall", sa.Float(), nullable=True),
            sa.Column("baseline_f1", sa.Float(), nullable=True),
            sa.Column("estimated_cost_usd", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("case_results_json", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("created_by_login", sa.String(length=120), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_golden_eval_runs_tenant_id", "golden_eval_runs", ["tenant_id"])
        op.create_index("ix_golden_eval_runs_repository_id", "golden_eval_runs", ["repository_id"])
        op.create_index("ix_golden_eval_runs_created_at", "golden_eval_runs", ["created_at"])
        op.create_index(
            "ix_golden_eval_runs_repo_created",
            "golden_eval_runs",
            ["repository_id", "created_at"],
        )


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)

    for tbl in ("golden_eval_runs", "golden_eval_cases", "team_memory_entries"):
        if insp.has_table(tbl):
            op.drop_table(tbl)

    if insp.has_table("review_runs"):
        cols = {c["name"] for c in insp.get_columns("review_runs")}
        for col in ("context_signals_json", "issue_compliance_json"):
            if col in cols:
                op.drop_column("review_runs", col)

    if insp.has_table("pull_requests"):
        cols = {c["name"] for c in insp.get_columns("pull_requests")}
        for col in (
            "external_alerts_json",
            "git_hotspots_json",
            "codeowners_json",
            "linked_issues_json",
        ):
            if col in cols:
                op.drop_column("pull_requests", col)
