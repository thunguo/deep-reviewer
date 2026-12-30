"""DeepReviewer v1.9 additive migration: external SSO identity columns (`auth_provider`, `external_subject`) on `users`.

Revision ID: 0007_v1_9_sso_identities
Revises: 0006_v1_8_checks_yaml
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_v1_9_sso_identities"
down_revision = "0006_v1_8_checks_yaml"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("users"):
        cols = {c["name"] for c in insp.get_columns("users")}
        if "auth_provider" not in cols:
            op.add_column(
                "users",
                sa.Column(
                    "auth_provider",
                    sa.String(length=32),
                    nullable=False,
                    server_default=sa.text("'github'"),
                ),
            )
        if "external_subject" not in cols:
            op.add_column(
                "users",
                sa.Column("external_subject", sa.String(length=255), nullable=True),
            )
            op.create_index(
                "ix_users_external_subject",
                "users",
                ["external_subject"],
                unique=True,
            )


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("users"):
        cols = {c["name"] for c in insp.get_columns("users")}
        existing_indexes = {idx["name"] for idx in insp.get_indexes("users")}
        if "ix_users_external_subject" in existing_indexes:
            op.drop_index("ix_users_external_subject", table_name="users")
        if "external_subject" in cols:
            op.drop_column("users", "external_subject")
        if "auth_provider" in cols:
            op.drop_column("users", "auth_provider")
