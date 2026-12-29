"""DeepReviewer v1.3 additive migration: per-repo sandbox_network_mode (bridge | none).

Revision ID: 0003_v1_3_sandbox_network_mode
Revises: 0002_oss_v1_generalization
Create Date: 2026-12-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_v1_3_sandbox_network_mode"
down_revision = "0002_oss_v1_generalization"
branch_labels = None
depends_on = None


def _existing_columns(conn: sa.Connection, table_name: str) -> set[str]:
    insp = sa.inspect(conn)
    if not insp.has_table(table_name):
        return set()
    return {col["name"] for col in insp.get_columns(table_name)}


def upgrade() -> None:
    conn = op.get_bind()
    repo_cols = _existing_columns(conn, "repositories")
    if repo_cols and "sandbox_network_mode" not in repo_cols:
        op.add_column(
            "repositories",
            sa.Column(
                "sandbox_network_mode",
                sa.String(length=16),
                nullable=False,
                server_default=sa.text("'bridge'"),
            ),
        )


def downgrade() -> None:
    conn = op.get_bind()
    repo_cols = _existing_columns(conn, "repositories")
    if "sandbox_network_mode" in repo_cols:
        op.drop_column("repositories", "sandbox_network_mode")
