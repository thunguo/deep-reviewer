"""v1.5 unit & integration tests: version truth, deep-link formatting, and /api/health + /api/setup/status payloads."""

from __future__ import annotations

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.config import Settings
from reviewer_core.notifications import build_web_deep_link

from reviewer_core import __version__ as DEEPRV_VERSION

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
V15_DB_NAME = "deepreviewer_v15_test"
V15_SA_URI = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{V15_DB_NAME}"


def _reset_db(db_name: str = V15_DB_NAME) -> None:
    with psycopg.connect(PG_ADMIN_URI, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(f"DROP DATABASE IF EXISTS {db_name}")
        conn.execute(f"CREATE DATABASE {db_name}")


def test_build_web_deep_link_normalization() -> None:
    assert (
        build_web_deep_link("https://review.example.com/", "/prs/abc-123")
        == "https://review.example.com/prs/abc-123"
    )
    assert (
        build_web_deep_link("https://review.example.com", "patrol")
        == "https://review.example.com/patrol"
    )
    assert (
        build_web_deep_link("http://localhost:3000///", "/settings/ai")
        == "http://localhost:3000/settings/ai"
    )
    assert (
        build_web_deep_link("", "/settings/notifications")
        == "http://localhost:3000/settings/notifications"
    )


@pytest.mark.asyncio
async def test_health_and_setup_status_report_dynamic_version() -> None:
    _reset_db()
    settings = Settings(
        database_url=V15_SA_URI,
        enable_dbos=False,
        sandbox_driver="local_worktree",
        web_base_url="https://review.example.com",
    )
    app = create_app(settings=settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            health_resp = await client.get("/api/health")
            assert health_resp.status_code == 200
            health = health_resp.json()
            assert health["status"] == "ok"
            assert health["db_ok"] is True
            assert health["version"] == DEEPRV_VERSION
            assert health["zero_trust_no_merge"] is True

            setup_resp = await client.get("/api/setup/status")
            assert setup_resp.status_code == 200
            setup = setup_resp.json()
            assert setup["version"] == DEEPRV_VERSION
