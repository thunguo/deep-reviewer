"""DeepReviewer v1.6 additive migration: GitLab credentials, fallback LLM failover, retention_days, and AuditLog table.

Revision ID: 0004_v1_6_gitlab_resilience_audit
Revises: 0003_v1_3_sandbox_network_mode
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_v1_6_gitlab_resilience"
down_revision = "0003_v1_3_sandbox_network_mode"
branch_labels = None
depends_on = None


def _existing_columns(conn: sa.Connection, table_name: str) -> set[str]:
    insp = sa.inspect(conn)
    if not insp.has_table(table_name):
        return set()
    return {col["name"] for col in insp.get_columns(table_name)}


def _add_col_if_missing(
    conn: sa.Connection, table_name: str, col: sa.Column[object]
) -> None:
    cols = _existing_columns(conn, table_name)
    if cols and col.name not in cols:
        op.add_column(table_name, col)


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)

    # 1. Personal GitLab PAT columns on github_credentials
    _add_col_if_missing(
        conn, "github_credentials", sa.Column("encrypted_gitlab_pat_token", sa.Text(), nullable=True)
    )
    _add_col_if_missing(
        conn, "github_credentials", sa.Column("gitlab_base_url", sa.String(length=500), nullable=True)
    )
    _add_col_if_missing(
        conn, "github_credentials", sa.Column("gitlab_username", sa.String(length=120), nullable=True)
    )

    # 2. Fallback LLM failover & retention policy on instance_configs
    _add_col_if_missing(
        conn,
        "instance_configs",
        sa.Column("fallback_llm_provider_preset", sa.String(length=48), nullable=True),
    )
    _add_col_if_missing(
        conn,
        "instance_configs",
        sa.Column("fallback_llm_base_url", sa.String(length=500), nullable=True),
    )
    _add_col_if_missing(
        conn,
        "instance_configs",
        sa.Column("encrypted_fallback_llm_api_key", sa.Text(), nullable=True),
    )
    _add_col_if_missing(
        conn,
        "instance_configs",
        sa.Column(
            "fallback_llm_tier",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'balanced'"),
        ),
    )
    _add_col_if_missing(
        conn,
        "instance_configs",
        sa.Column(
            "retention_days",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("90"),
        ),
    )

    # 3. Append-only AuditLog table
    if not insp.has_table("audit_logs"):
        op.create_table(
            "audit_logs",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "actor_user_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "actor_login",
                sa.String(length=120),
                nullable=False,
                server_default=sa.text("'system'"),
            ),
            sa.Column("action", sa.String(length=64), nullable=False),
            sa.Column(
                "resource_type",
                sa.String(length=48),
                nullable=False,
                server_default=sa.text("''"),
            ),
            sa.Column(
                "resource_id",
                sa.String(length=120),
                nullable=False,
                server_default=sa.text("''"),
            ),
            sa.Column(
                "summary",
                sa.String(length=500),
                nullable=False,
                server_default=sa.text("''"),
            ),
            sa.Column(
                "metadata_json",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'{}'"),
            ),
            sa.Column("ip_address", sa.String(length=64), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
        op.create_index("ix_audit_logs_actor_user_id", "audit_logs", ["actor_user_id"])
        op.create_index("ix_audit_logs_actor_login", "audit_logs", ["actor_login"])
        op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
        op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])
        op.create_index(
            "ix_audit_logs_created_action", "audit_logs", ["created_at", "action"]
        )


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)

    if insp.has_table("audit_logs"):
        op.drop_table("audit_logs")

    inst_cols = _existing_columns(conn, "instance_configs")
    for col_name in (
        "retention_days",
        "fallback_llm_tier",
        "encrypted_fallback_llm_api_key",
        "fallback_llm_base_url",
        "fallback_llm_provider_preset",
    ):
        if col_name in inst_cols:
            op.drop_column("instance_configs", col_name)

    cred_cols = _existing_columns(conn, "github_credentials")
    for col_name in ("gitlab_username", "gitlab_base_url", "encrypted_gitlab_pat_token"):
        if col_name in cred_cols:
            op.drop_column("github_credentials", col_name)
