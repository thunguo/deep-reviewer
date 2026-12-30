"""DeepReviewer v1.15 additive migration: opt-in repository `commit_status_mode` (`off` | `on_publish` | `on_review`).

Revision ID: 0009_v1_15_commit_status_mode
Revises: 0008_v1_10_gitlab_refresh
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009_v1_15_commit_status_mode"
down_revision = "0008_v1_10_gitlab_refresh"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("repositories"):
        cols = {c["name"] for c in insp.get_columns("repositories")}
        if "commit_status_mode" not in cols:
            op.add_column(
                "repositories",
                sa.Column(
                    "commit_status_mode",
                    sa.String(length=24),
                    nullable=False,
                    server_default="off",
                ),
            )


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("repositories"):
        cols = {c["name"] for c in insp.get_columns("repositories")}
        if "commit_status_mode" in cols:
            op.drop_column("repositories", "commit_status_mode")
