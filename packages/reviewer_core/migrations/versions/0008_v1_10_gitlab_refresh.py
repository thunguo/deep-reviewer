"""DeepReviewer v1.10 additive migration: GitLab OAuth2 refresh token & expiry on `github_credentials`.

Revision ID: 0008_v1_10_gitlab_refresh
Revises: 0007_v1_9_sso_identities
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008_v1_10_gitlab_refresh"
down_revision = "0007_v1_9_sso_identities"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("github_credentials"):
        cols = {c["name"] for c in insp.get_columns("github_credentials")}
        if "encrypted_gitlab_refresh_token" not in cols:
            op.add_column(
                "github_credentials",
                sa.Column("encrypted_gitlab_refresh_token", sa.Text(), nullable=True),
            )
        if "gitlab_token_expires_at" not in cols:
            op.add_column(
                "github_credentials",
                sa.Column("gitlab_token_expires_at", sa.DateTime(timezone=True), nullable=True),
            )


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("github_credentials"):
        cols = {c["name"] for c in insp.get_columns("github_credentials")}
        if "gitlab_token_expires_at" in cols:
            op.drop_column("github_credentials", "gitlab_token_expires_at")
        if "encrypted_gitlab_refresh_token" in cols:
            op.drop_column("github_credentials", "encrypted_gitlab_refresh_token")
