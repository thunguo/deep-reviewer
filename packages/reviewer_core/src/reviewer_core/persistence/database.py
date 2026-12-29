"""Async SQLAlchemy engine/session management and LangGraph Postgres Checkpointer/Store."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.store.memory import InMemoryStore
from langgraph.store.postgres.aio import AsyncPostgresStore
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from reviewer_core.persistence.models import Base

logger = logging.getLogger(__name__)


def normalize_async_sqlalchemy_url(url: str) -> str:
    """Ensure SQLAlchemy async URL uses psycopg3 async driver when pointing to PostgreSQL."""
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    return url


class DatabaseManager:
    """Manages SQLAlchemy async engine and session factory."""

    def __init__(self, database_url: str, *, echo: bool = False) -> None:
        self.database_url = normalize_async_sqlalchemy_url(database_url)
        connect_args: dict[str, Any] = {}
        self.engine: AsyncEngine = create_async_engine(
            self.database_url,
            echo=echo,
            pool_pre_ping=True,
            connect_args=connect_args,
        )
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
            class_=AsyncSession,
        )

    async def create_tables(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            if self.database_url.startswith("postgresql"):
                # Pre-check information_schema so restarts never acquire unnecessary
                # AccessExclusiveLock DDL locks while long-running reviews hold row/read locks.
                existing_cols_rows = (
                    await conn.execute(
                        text(
                            "SELECT table_name, column_name, is_nullable "
                            "FROM information_schema.columns "
                            "WHERE table_schema = current_schema()"
                        )
                    )
                ).all()
                existing_cols = {(r[0], r[1]): r[2] for r in existing_cols_rows}

                column_migrations: list[tuple[str, str, str]] = [
                    ("users", "github_repo_permissions_json", "ALTER TABLE users ADD COLUMN IF NOT EXISTS github_repo_permissions_json JSON DEFAULT '{}'::json NOT NULL"),
                    ("repositories", "is_community_shared", "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS is_community_shared BOOLEAN DEFAULT FALSE NOT NULL"),
                    ("review_runs", "triggered_by_user_id", "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS triggered_by_user_id VARCHAR(36)"),
                    ("review_runs", "triggered_by_login", "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS triggered_by_login VARCHAR(120)"),
                    ("review_findings", "resolution_status", "ALTER TABLE review_findings ADD COLUMN IF NOT EXISTS resolution_status VARCHAR(32) DEFAULT 'OPEN' NOT NULL"),
                    ("review_findings", "resolution_note", "ALTER TABLE review_findings ADD COLUMN IF NOT EXISTS resolution_note TEXT"),
                    ("review_findings", "resolved_by_login", "ALTER TABLE review_findings ADD COLUMN IF NOT EXISTS resolved_by_login VARCHAR(120)"),
                    ("review_findings", "resolved_at", "ALTER TABLE review_findings ADD COLUMN IF NOT EXISTS resolved_at TIMESTAMPTZ"),
                    ("review_findings", "published_by_login", "ALTER TABLE review_findings ADD COLUMN IF NOT EXISTS published_by_login VARCHAR(120)"),
                    ("conflict_resolutions", "published_by_login", "ALTER TABLE conflict_resolutions ADD COLUMN IF NOT EXISTS published_by_login VARCHAR(120)"),
                    ("pull_requests", "ci_summary_json", "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS ci_summary_json JSON DEFAULT '{}'::json NOT NULL"),
                    ("pull_requests", "timeline_json", "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS timeline_json JSON DEFAULT '{}'::json NOT NULL"),
                    ("github_credentials", "encrypted_pat_token", "ALTER TABLE github_credentials ADD COLUMN IF NOT EXISTS encrypted_pat_token TEXT"),
                    ("github_credentials", "pat_scopes", "ALTER TABLE github_credentials ADD COLUMN IF NOT EXISTS pat_scopes VARCHAR(500) DEFAULT '' NOT NULL"),
                    ("review_runs", "published_review_id", "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS published_review_id BIGINT"),
                    ("review_runs", "published_by_login", "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS published_by_login VARCHAR(120)"),
                    ("review_runs", "published_at", "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ"),
                    ("pull_requests", "head_repo_full_name", "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS head_repo_full_name VARCHAR(255) DEFAULT '' NOT NULL"),
                    ("pull_requests", "maintainer_can_modify", "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS maintainer_can_modify BOOLEAN DEFAULT FALSE NOT NULL"),
                    ("conflict_resolutions", "repository_id", "ALTER TABLE conflict_resolutions ADD COLUMN IF NOT EXISTS repository_id VARCHAR(36)"),
                    ("conflict_resolutions", "pushed_commit_sha", "ALTER TABLE conflict_resolutions ADD COLUMN IF NOT EXISTS pushed_commit_sha VARCHAR(64)"),
                    ("conflict_resolutions", "pushed_by_login", "ALTER TABLE conflict_resolutions ADD COLUMN IF NOT EXISTS pushed_by_login VARCHAR(120)"),
                    ("conflict_resolutions", "pushed_at", "ALTER TABLE conflict_resolutions ADD COLUMN IF NOT EXISTS pushed_at TIMESTAMPTZ"),
                    ("pull_requests", "pr_digest_json", "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS pr_digest_json JSON DEFAULT '{}'::json NOT NULL"),
                    ("pull_requests", "auto_review_eligible_reason", "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS auto_review_eligible_reason VARCHAR(32)"),
                    ("review_runs", "pr_digest_json", "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS pr_digest_json JSON DEFAULT '{}'::json NOT NULL"),
                    ("users", "ui_language", "ALTER TABLE users ADD COLUMN IF NOT EXISTS ui_language VARCHAR(16) DEFAULT 'auto' NOT NULL"),
                    ("users", "is_local_solo_owner", "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_local_solo_owner BOOLEAN DEFAULT FALSE NOT NULL"),
                    ("users", "role_override", "ALTER TABLE users ADD COLUMN IF NOT EXISTS role_override VARCHAR(32)"),
                    ("users", "github_permissions_synced_at", "ALTER TABLE users ADD COLUMN IF NOT EXISTS github_permissions_synced_at TIMESTAMPTZ"),
                    ("repositories", "forge_type", "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS forge_type VARCHAR(24) DEFAULT 'github' NOT NULL"),
                    ("repositories", "forge_api_base_url", "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS forge_api_base_url VARCHAR(500)"),
                    ("repositories", "review_language", "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS review_language VARCHAR(16) DEFAULT 'auto' NOT NULL"),
                    ("repositories", "sandbox_mode", "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS sandbox_mode VARCHAR(32) DEFAULT 'auto' NOT NULL"),
                    ("repositories", "sandbox_network_mode", "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS sandbox_network_mode VARCHAR(16) DEFAULT 'bridge' NOT NULL"),
                    ("repositories", "sandbox_image_override", "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS sandbox_image_override VARCHAR(255)"),
                    ("repositories", "auto_review_enabled", "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS auto_review_enabled BOOLEAN DEFAULT TRUE NOT NULL"),
                    ("repositories", "webhook_enabled", "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS webhook_enabled BOOLEAN DEFAULT FALSE NOT NULL"),
                    ("repositories", "encrypted_webhook_secret", "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS encrypted_webhook_secret TEXT"),
                    ("repositories", "contributor_daily_limit", "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS contributor_daily_limit INTEGER"),
                    ("review_runs", "review_language_used", "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS review_language_used VARCHAR(16) DEFAULT 'en' NOT NULL"),
                    ("review_runs", "sandbox_mode_used", "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS sandbox_mode_used VARCHAR(32) DEFAULT 'docker_isolated_pod' NOT NULL"),
                    ("review_runs", "estimated_cost_usd", "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS estimated_cost_usd DOUBLE PRECISION DEFAULT 0.0 NOT NULL"),
                    ("github_credentials", "encrypted_gitlab_pat_token", "ALTER TABLE github_credentials ADD COLUMN IF NOT EXISTS encrypted_gitlab_pat_token TEXT"),
                    ("github_credentials", "gitlab_base_url", "ALTER TABLE github_credentials ADD COLUMN IF NOT EXISTS gitlab_base_url VARCHAR(500)"),
                    ("github_credentials", "gitlab_username", "ALTER TABLE github_credentials ADD COLUMN IF NOT EXISTS gitlab_username VARCHAR(120)"),
                    ("instance_configs", "fallback_llm_provider_preset", "ALTER TABLE instance_configs ADD COLUMN IF NOT EXISTS fallback_llm_provider_preset VARCHAR(48)"),
                    ("instance_configs", "fallback_llm_base_url", "ALTER TABLE instance_configs ADD COLUMN IF NOT EXISTS fallback_llm_base_url VARCHAR(500)"),
                    ("instance_configs", "encrypted_fallback_llm_api_key", "ALTER TABLE instance_configs ADD COLUMN IF NOT EXISTS encrypted_fallback_llm_api_key TEXT"),
                    ("instance_configs", "fallback_llm_tier", "ALTER TABLE instance_configs ADD COLUMN IF NOT EXISTS fallback_llm_tier VARCHAR(24) DEFAULT 'balanced' NOT NULL"),
                    ("instance_configs", "retention_days", "ALTER TABLE instance_configs ADD COLUMN IF NOT EXISTS retention_days INTEGER DEFAULT 90 NOT NULL"),
                ]
                for tbl, col, stmt in column_migrations:
                    if (tbl, col) not in existing_cols:
                        await conn.execute(text(stmt))

                if existing_cols.get(("conflict_resolutions", "review_run_id")) == "NO":
                    await conn.execute(
                        text("ALTER TABLE conflict_resolutions ALTER COLUMN review_run_id DROP NOT NULL")
                    )

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.session_factory() as sess:
            try:
                yield sess
                await sess.commit()
            except Exception:
                await sess.rollback()
                raise

    async def close(self) -> None:
        await self.engine.dispose()


class LangGraphPersistence:
    """Unified Postgres Checkpointer (`AsyncPostgresSaver`) and Memory Store (`AsyncPostgresStore`)."""

    def __init__(self, pg_uri: str | None = None) -> None:
        self.pg_uri = pg_uri
        self._pool: AsyncConnectionPool[Any] | None = None
        self.checkpointer: Any = None
        self.store: Any = None
        self._using_postgres: bool = False

    @property
    def is_postgres(self) -> bool:
        return self._using_postgres

    async def setup(self) -> None:
        """Connect to PostgreSQL and initialize LangGraph checkpoint/store tables; fallback to memory if unset."""
        if not self.pg_uri or not self.pg_uri.startswith(("postgres://", "postgresql://")):
            logger.info("Using InMemorySaver & InMemoryStore for LangGraph persistence (no PG URI configured)")
            self.checkpointer = InMemorySaver()
            self.store = InMemoryStore()
            self._using_postgres = False
            return

        pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
            conninfo=self.pg_uri,
            min_size=1,
            max_size=10,
            open=False,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        )
        await pool.open()
        self._pool = pool
        self.checkpointer = AsyncPostgresSaver(pool)
        self.store = AsyncPostgresStore(pool)
        await self.checkpointer.setup()
        await self.store.setup()
        self._using_postgres = True
        logger.info("Initialized LangGraph AsyncPostgresSaver and AsyncPostgresStore")

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
