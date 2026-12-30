"""Idempotent Alembic migration runner that safely auto-stamps legacy `create_tables()` PostgreSQL databases."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class SafeMigrateResult:
    database_url: str
    stamped_baseline: str | None
    previous_revision: str | None
    current_revision: str | None


def _sync_sqlalchemy_url(database_url: str) -> str:
    url = database_url.strip()
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def _detect_legacy_revision(conn: sa.Connection) -> str | None:
    """Inspect existing schema tables/columns when `alembic_version` is absent or empty."""
    insp = sa.inspect(conn)
    if not insp.has_table("users"):
        return None  # Fresh empty DB; let Alembic run from 0001 -> head

    # Determine highest revision already materialized by SQLAlchemy `create_tables()`
    user_cols = {c["name"] for c in insp.get_columns("users")}
    cred_cols_top = (
        {c["name"] for c in insp.get_columns("github_credentials")}
        if insp.has_table("github_credentials")
        else set()
    )
    prof_cols_top = (
        {c["name"] for c in insp.get_columns("repo_skill_profiles")}
        if insp.has_table("repo_skill_profiles")
        else set()
    )
    has_0004 = insp.has_table("audit_logs") and "encrypted_gitlab_pat_token" in cred_cols_top
    if (
        has_0004
        and insp.has_table("api_tokens")
        and "checks_yaml" in prof_cols_top
        and "external_subject" in user_cols
        and "encrypted_gitlab_refresh_token" in cred_cols_top
    ):
        return "0008_v1_10_gitlab_refresh"
    if (
        has_0004
        and insp.has_table("api_tokens")
        and "checks_yaml" in prof_cols_top
        and "external_subject" in user_cols
    ):
        return "0007_v1_9_sso_identities"
    if has_0004 and insp.has_table("api_tokens") and "checks_yaml" in prof_cols_top:
        return "0006_v1_8_checks_yaml"
    if has_0004 and insp.has_table("api_tokens"):
        return "0005_v1_7_api_tokens"
    if has_0004:
        inst_cols = (
            {c["name"] for c in insp.get_columns("instance_configs")}
            if insp.has_table("instance_configs")
            else set()
        )
        if "retention_days" in inst_cols:
            return "0004_v1_6_gitlab_resilience"

    repo_cols = (
        {c["name"] for c in insp.get_columns("repositories")}
        if insp.has_table("repositories")
        else set()
    )
    if "sandbox_network_mode" in repo_cols and insp.has_table("instance_configs"):
        return "0003_v1_3_sandbox_network_mode"
    if insp.has_table("instance_configs") and insp.has_table("notification_channels"):
        return "0002_oss_v1_generalization"
    return "0001_initial_schema"


def _read_current_alembic_revision(conn: sa.Connection) -> str | None:
    insp = sa.inspect(conn)
    if not insp.has_table("alembic_version"):
        return None
    row = conn.execute(sa.text("SELECT version_num FROM alembic_version LIMIT 1")).first()
    return str(row[0]) if row and row[0] else None


def resolve_alembic_ini(repo_root: Path | None = None) -> Path:
    if repo_root is not None:
        candidate = repo_root / "alembic.ini"
        if candidate.exists():
            return candidate
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "alembic.ini"
        if candidate.exists():
            return candidate
    raise FileNotFoundError("Could not locate alembic.ini in project hierarchy.")


def run_safe_migrate(
    database_url: str,
    *,
    alembic_ini_path: Path | None = None,
    target_revision: str = "head",
) -> SafeMigrateResult:
    """Safely migrate any fresh or legacy pre-Alembic database to `target_revision` without DuplicateTable errors."""
    sync_url = _sync_sqlalchemy_url(database_url)
    ini_path = alembic_ini_path or resolve_alembic_ini()

    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", sync_url)
    # Ensure script_location resolves relative to alembic.ini even if cwd differs
    script_loc = cfg.get_main_option("script_location")
    if script_loc and not Path(script_loc).is_absolute():
        cfg.set_main_option("script_location", str((ini_path.parent / script_loc).resolve()))

    stamped_baseline: str | None = None
    engine = sa.create_engine(sync_url)
    try:
        with engine.connect() as conn:
            prev_rev = _read_current_alembic_revision(conn)
            if prev_rev is None:
                detected = _detect_legacy_revision(conn)
                if detected is not None:
                    stamped_baseline = detected
                    logger.info(
                        "Detected pre-Alembic schema at %s; stamping baseline before upgrade.",
                        detected,
                    )
    finally:
        engine.dispose()

    if stamped_baseline is not None:
        command.stamp(cfg, stamped_baseline)

    command.upgrade(cfg, target_revision)

    engine = sa.create_engine(sync_url)
    try:
        with engine.connect() as conn:
            curr_rev = _read_current_alembic_revision(conn)
    finally:
        engine.dispose()

    return SafeMigrateResult(
        database_url=sync_url,
        stamped_baseline=stamped_baseline,
        previous_revision=prev_rev,
        current_revision=curr_rev,
    )
