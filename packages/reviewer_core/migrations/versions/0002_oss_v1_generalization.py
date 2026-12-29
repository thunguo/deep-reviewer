"""DeepReviewer v1.0 open-source generalization schema migration.

Revision ID: 0002_oss_v1_generalization
Revises: 0001_initial_schema
Create Date: 2026-12-29
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0002_oss_v1_generalization"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def _existing_columns(conn: sa.Connection, table_name: str) -> set[str]:
    insp = sa.inspect(conn)
    if not insp.has_table(table_name):
        return set()
    return {c["name"] for c in insp.get_columns(table_name)}


def _add_column_if_missing(conn: sa.Connection, table_name: str, column: sa.Column) -> None:
    if column.name not in _existing_columns(conn, table_name):
        op.add_column(table_name, column)


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)

    # Ensure pre-existing drift columns (added via runtime create_tables in v0.2) exist on 0001 databases
    _add_column_if_missing(
        conn,
        "users",
        sa.Column("github_repo_permissions_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )
    _add_column_if_missing(
        conn, "users", sa.Column("ui_language", sa.String(16), nullable=False, server_default="auto")
    )
    _add_column_if_missing(
        conn,
        "users",
        sa.Column("is_local_solo_owner", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    _add_column_if_missing(conn, "users", sa.Column("role_override", sa.String(32), nullable=True))
    _add_column_if_missing(
        conn, "users", sa.Column("github_permissions_synced_at", sa.DateTime(timezone=True), nullable=True)
    )

    _add_column_if_missing(
        conn,
        "repositories",
        sa.Column("is_community_shared", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    _add_column_if_missing(
        conn, "repositories", sa.Column("forge_type", sa.String(24), nullable=False, server_default="github")
    )
    _add_column_if_missing(
        conn, "repositories", sa.Column("forge_api_base_url", sa.String(500), nullable=True)
    )
    _add_column_if_missing(
        conn, "repositories", sa.Column("review_language", sa.String(16), nullable=False, server_default="auto")
    )
    _add_column_if_missing(
        conn, "repositories", sa.Column("sandbox_mode", sa.String(32), nullable=False, server_default="auto")
    )
    _add_column_if_missing(
        conn, "repositories", sa.Column("sandbox_image_override", sa.String(255), nullable=True)
    )
    _add_column_if_missing(
        conn,
        "repositories",
        sa.Column("auto_review_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    _add_column_if_missing(
        conn,
        "repositories",
        sa.Column("webhook_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    _add_column_if_missing(
        conn, "repositories", sa.Column("encrypted_webhook_secret", sa.Text(), nullable=True)
    )
    _add_column_if_missing(
        conn, "repositories", sa.Column("contributor_daily_limit", sa.Integer(), nullable=True)
    )

    _add_column_if_missing(
        conn,
        "review_runs",
        sa.Column("review_language_used", sa.String(16), nullable=False, server_default="en"),
    )
    _add_column_if_missing(
        conn,
        "review_runs",
        sa.Column("sandbox_mode_used", sa.String(32), nullable=False, server_default="docker_isolated_pod"),
    )
    _add_column_if_missing(
        conn,
        "review_runs",
        sa.Column("estimated_cost_usd", sa.Float(), nullable=False, server_default="0.0"),
    )

    if not insp.has_table("instance_configs"):
        op.create_table(
            "instance_configs",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("deployment_mode", sa.String(24), nullable=False, server_default="solo"),
            sa.Column("onboarding_completed", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("solo_password_hash", sa.Text(), nullable=True),
            sa.Column("setup_token_hash", sa.String(256), nullable=True),
            sa.Column("llm_provider_preset", sa.String(48), nullable=False, server_default="custom"),
            sa.Column("llm_base_url", sa.String(500), nullable=True),
            sa.Column("encrypted_llm_api_key", sa.Text(), nullable=True),
            sa.Column("llm_tier", sa.String(24), nullable=False, server_default="balanced"),
            sa.Column("model_overrides_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("daily_budget_usd", sa.Float(), nullable=True),
            sa.Column("monthly_budget_usd", sa.Float(), nullable=True),
            sa.Column("budget_alert_ratio", sa.Float(), nullable=False, server_default="0.8"),
            sa.Column("contributor_daily_review_limit", sa.Integer(), nullable=False, server_default="3"),
            sa.Column("default_ui_language", sa.String(16), nullable=False, server_default="auto"),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if not insp.has_table("repo_skill_profiles"):
        op.create_table(
            "repo_skill_profiles",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "repository_id",
                sa.String(36),
                sa.ForeignKey("repositories.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("source", sa.String(32), nullable=False, server_default="builtin_pack"),
            sa.Column("repo_config_sha", sa.String(64), nullable=True),
            sa.Column("pack_yaml", sa.Text(), nullable=False, server_default=""),
            sa.Column("rubric_markdown", sa.Text(), nullable=False, server_default=""),
            sa.Column("skills_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("detected_languages_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("bootstrap_status", sa.String(24), nullable=False, server_default="IDLE"),
            sa.Column("bootstrap_error", sa.Text(), nullable=True),
            sa.Column("bootstrap_cost_usd", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("bootstrapped_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_repo_skill_profiles_repository_id", "repo_skill_profiles", ["repository_id"])

    if not insp.has_table("notification_channels"):
        op.create_table(
            "notification_channels",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "repository_id",
                sa.String(36),
                sa.ForeignKey("repositories.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("channel_type", sa.String(32), nullable=False),
            sa.Column("encrypted_target_url", sa.Text(), nullable=False),
            sa.Column("encrypted_signing_secret", sa.Text(), nullable=True),
            sa.Column("events_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_notification_channels_repository_id", "notification_channels", ["repository_id"])

    if not insp.has_table("notification_deliveries"):
        op.create_table(
            "notification_deliveries",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "channel_id",
                sa.String(36),
                sa.ForeignKey("notification_channels.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("idempotency_key", sa.String(160), nullable=False, unique=True),
            sa.Column("event_type", sa.String(48), nullable=False),
            sa.Column("status", sa.String(24), nullable=False, server_default="PENDING"),
            sa.Column("http_status", sa.Integer(), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("payload_preview_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_notification_deliveries_channel_id", "notification_deliveries", ["channel_id"])

    # Smart zero-downtime upgrade backfill for existing production instances (e.g. seata.thunguo.space)
    existing_cfg = conn.execute(sa.text("SELECT id FROM instance_configs WHERE id = 'default'")).first()
    if existing_cfg is None:
        user_count = conn.execute(sa.text("SELECT COUNT(*) FROM users")).scalar() or 0
        repo_count = conn.execute(sa.text("SELECT COUNT(*) FROM repositories")).scalar() or 0
        oauth_configured = bool(os.environ.get("GITHUB_OAUTH_CLIENT_ID", "").strip())
        is_existing_prod = (user_count > 0) or (repo_count > 0) or oauth_configured
        conn.execute(
            sa.text(
                "INSERT INTO instance_configs "
                "(id, deployment_mode, onboarding_completed, llm_provider_preset, llm_tier, "
                "model_overrides_json, budget_alert_ratio, contributor_daily_review_limit, "
                "default_ui_language, updated_at) "
                "VALUES (:id, :mode, :done, :preset, :tier, :overrides, :ratio, :limit, :lang, :now)"
            ),
            {
                "id": "default",
                "mode": "community" if is_existing_prod else "solo",
                "done": bool(is_existing_prod),
                "preset": "custom",
                "tier": "balanced",
                "overrides": "{}",
                "ratio": 0.8,
                "limit": 3,
                "lang": "auto",
                "now": datetime.now(UTC),
            },
        )


def downgrade() -> None:
    op.drop_index("ix_notification_deliveries_channel_id", table_name="notification_deliveries")
    op.drop_table("notification_deliveries")
    op.drop_index("ix_notification_channels_repository_id", table_name="notification_channels")
    op.drop_table("notification_channels")
    op.drop_index("ix_repo_skill_profiles_repository_id", table_name="repo_skill_profiles")
    op.drop_table("repo_skill_profiles")
    op.drop_table("instance_configs")

    for col in ("estimated_cost_usd", "sandbox_mode_used", "review_language_used"):
        op.drop_column("review_runs", col)
    for col in (
        "contributor_daily_limit",
        "encrypted_webhook_secret",
        "webhook_enabled",
        "auto_review_enabled",
        "sandbox_image_override",
        "sandbox_mode",
        "review_language",
        "forge_api_base_url",
        "forge_type",
    ):
        op.drop_column("repositories", col)
    for col in ("github_permissions_synced_at", "role_override", "is_local_solo_owner", "ui_language"):
        op.drop_column("users", col)
