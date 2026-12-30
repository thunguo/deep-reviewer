"""v1.6 Milestone 1 tests: Alembic 0004 upgrade/downgrade and legacy pre-Alembic safe_migrate."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from reviewer_core.persistence import DatabaseManager
from reviewer_core.persistence.safe_migrate import run_safe_migrate

PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
REPO_ROOT = Path(__file__).resolve().parent.parent
DB_FRESH = "deepreviewer_v16_mig_fresh"
DB_LEGACY = "deepreviewer_v16_mig_legacy"


def _reset_db(name: str) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f"DROP DATABASE IF EXISTS {name}")
        conn.execute(f"CREATE DATABASE {name}")


def test_alembic_0004_fresh_upgrade_and_downgrade_roundtrip() -> None:
    _reset_db(DB_FRESH)
    url = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_FRESH}"
    res = run_safe_migrate(
        url,
        alembic_ini_path=REPO_ROOT / "alembic.ini",
        target_revision="0004_v1_6_gitlab_resilience",
    )
    assert res.stamped_baseline is None
    assert res.current_revision == "0004_v1_6_gitlab_resilience"

    engine = sa.create_engine(url)
    try:
        insp = sa.inspect(engine)
        assert insp.has_table("audit_logs")
        inst_cols = {c["name"] for c in insp.get_columns("instance_configs")}
        assert {"fallback_llm_provider_preset", "encrypted_fallback_llm_api_key", "retention_days"} <= inst_cols
        cred_cols = {c["name"] for c in insp.get_columns("github_credentials")}
        assert {"encrypted_gitlab_pat_token", "gitlab_base_url", "gitlab_username"} <= cred_cols
    finally:
        engine.dispose()

    # Downgrade to 0003 and upgrade back to head cleanly
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.downgrade(cfg, "0003_v1_3_sandbox_network_mode")
    engine = sa.create_engine(url)
    try:
        assert not sa.inspect(engine).has_table("audit_logs")
    finally:
        engine.dispose()

    res2 = run_safe_migrate(
        url,
        alembic_ini_path=REPO_ROOT / "alembic.ini",
        target_revision="0004_v1_6_gitlab_resilience",
    )
    assert res2.current_revision == "0004_v1_6_gitlab_resilience"


@pytest.mark.asyncio
async def test_safe_migrate_handles_legacy_create_tables_db_without_duplicate_table() -> None:
    """Simulate a legacy DB bootstrapped via create_tables() (no alembic_version) upgrading safely to 0004."""
    _reset_db(DB_LEGACY)
    url = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_LEGACY}"

    # Bootstrap legacy schema via create_tables() then drop v1.6 additions to mimic pre-v1.6 prod DB
    db = DatabaseManager(url)
    await db.create_tables()
    await db.close()

    with psycopg.connect(url.replace("postgresql+psycopg://", "postgresql://"), autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS api_tokens")
        conn.execute("DROP TABLE IF EXISTS audit_logs")
        conn.execute("ALTER TABLE instance_configs DROP COLUMN IF EXISTS retention_days")
        conn.execute("ALTER TABLE github_credentials DROP COLUMN IF EXISTS encrypted_gitlab_pat_token")

    res = run_safe_migrate(
        url,
        alembic_ini_path=REPO_ROOT / "alembic.ini",
        target_revision="0004_v1_6_gitlab_resilience",
    )
    assert res.stamped_baseline == "0003_v1_3_sandbox_network_mode"
    assert res.current_revision == "0004_v1_6_gitlab_resilience"

    # Re-running is completely idempotent
    res_again = run_safe_migrate(
        url,
        alembic_ini_path=REPO_ROOT / "alembic.ini",
        target_revision="0004_v1_6_gitlab_resilience",
    )
    assert res_again.stamped_baseline is None
    assert res_again.current_revision == "0004_v1_6_gitlab_resilience"
