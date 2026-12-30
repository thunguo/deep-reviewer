"""DeepReviewer v1.8 additive migration: declarative `.deepreviewer/checks.yaml` on `repo_skill_profiles`.

Revision ID: 0006_v1_8_checks_yaml
Revises: 0005_v1_7_api_tokens
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_v1_8_checks_yaml"
down_revision = "0005_v1_7_api_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("repo_skill_profiles"):
        cols = {c["name"] for c in insp.get_columns("repo_skill_profiles")}
        if "checks_yaml" not in cols:
            op.add_column(
                "repo_skill_profiles",
                sa.Column("checks_yaml", sa.Text(), nullable=False, server_default=sa.text("''")),
            )


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("repo_skill_profiles"):
        cols = {c["name"] for c in insp.get_columns("repo_skill_profiles")}
        if "checks_yaml" in cols:
            op.drop_column("repo_skill_profiles", "checks_yaml")
