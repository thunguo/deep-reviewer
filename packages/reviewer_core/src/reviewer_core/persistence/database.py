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
                alter_stmts = [
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS github_repo_permissions_json JSON DEFAULT '{}'::json NOT NULL",
                    "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS is_community_shared BOOLEAN DEFAULT FALSE NOT NULL",
                    "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS triggered_by_user_id VARCHAR(36)",
                    "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS triggered_by_login VARCHAR(120)",
                    "ALTER TABLE review_findings ADD COLUMN IF NOT EXISTS resolution_status VARCHAR(32) DEFAULT 'OPEN' NOT NULL",
                    "ALTER TABLE review_findings ADD COLUMN IF NOT EXISTS resolution_note TEXT",
                    "ALTER TABLE review_findings ADD COLUMN IF NOT EXISTS resolved_by_login VARCHAR(120)",
                    "ALTER TABLE review_findings ADD COLUMN IF NOT EXISTS resolved_at TIMESTAMPTZ",
                    "ALTER TABLE review_findings ADD COLUMN IF NOT EXISTS published_by_login VARCHAR(120)",
                    "ALTER TABLE conflict_resolutions ADD COLUMN IF NOT EXISTS published_by_login VARCHAR(120)",
                    "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS ci_summary_json JSON DEFAULT '{}'::json NOT NULL",
                    "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS timeline_json JSON DEFAULT '{}'::json NOT NULL",
                    "ALTER TABLE github_credentials ADD COLUMN IF NOT EXISTS encrypted_pat_token TEXT",
                    "ALTER TABLE github_credentials ADD COLUMN IF NOT EXISTS pat_scopes VARCHAR(500) DEFAULT '' NOT NULL",
                    "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS published_review_id BIGINT",
                    "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS published_by_login VARCHAR(120)",
                    "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ",
                    "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS head_repo_full_name VARCHAR(255) DEFAULT '' NOT NULL",
                    "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS maintainer_can_modify BOOLEAN DEFAULT FALSE NOT NULL",
                    "ALTER TABLE conflict_resolutions ADD COLUMN IF NOT EXISTS repository_id VARCHAR(36)",
                    "ALTER TABLE conflict_resolutions ALTER COLUMN review_run_id DROP NOT NULL",
                    "ALTER TABLE conflict_resolutions ADD COLUMN IF NOT EXISTS pushed_commit_sha VARCHAR(64)",
                    "ALTER TABLE conflict_resolutions ADD COLUMN IF NOT EXISTS pushed_by_login VARCHAR(120)",
                    "ALTER TABLE conflict_resolutions ADD COLUMN IF NOT EXISTS pushed_at TIMESTAMPTZ",
                    "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS pr_digest_json JSON DEFAULT '{}'::json NOT NULL",
                    "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS auto_review_eligible_reason VARCHAR(32)",
                    "ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS pr_digest_json JSON DEFAULT '{}'::json NOT NULL",
                ]
                for stmt in alter_stmts:
                    await conn.execute(text(stmt))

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
