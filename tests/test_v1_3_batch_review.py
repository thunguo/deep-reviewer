"""Tests for DeepReviewer v1.3 M4: Batch Review API (RBAC, 5-PR cap, budget guardrail, per-PR gate handling)."""

from __future__ import annotations

from pathlib import Path

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.config import Settings
from reviewer_core.sandbox import LocalWorktreeRuntime

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
BATCH_DB = "deepreviewer_v1_3_batch_test"
BATCH_PG_URI = f"postgresql://deepreviewer:deepreviewer@localhost:5432/{BATCH_DB}"
BATCH_PG_SQLALCHEMY_URI = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{BATCH_DB}"


def _reset_db() -> None:
    with psycopg.connect(PG_ADMIN_URI, autocommit=True) as conn:
        conn.execute(
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            f"WHERE datname = '{BATCH_DB}' AND pid <> pg_backend_pid()"
        )
        conn.execute(f"DROP DATABASE IF EXISTS {BATCH_DB}")
        conn.execute(f"CREATE DATABASE {BATCH_DB}")


@pytest.mark.asyncio
async def test_batch_review_rbac_cap_and_partial_skip(tmp_path: Path) -> None:
    """Verify Contributor 403, >5 cap 422, per-PR gate skip, and clean queued batch result."""
    _reset_db()
    settings = Settings(
        database_url=BATCH_PG_SQLALCHEMY_URI,
        langgraph_pg_uri=BATCH_PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "workspaces",
        git_mirror_root_dir=tmp_path / "mirrors",
        admin_github_logins="seata-admin",
        enable_dev_auth=True,
        sub2api_api_key="",
    )
    app = create_app(settings=settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False)

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            admin_tok = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "seata-admin", "seed_demo_data": True},
                )
            ).json()["access_token"]
            contrib_tok = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "contributor-ai", "seed_demo_data": True},
                )
            ).json()["access_token"]

            h_admin = {"Authorization": f"Bearer {admin_tok}", "X-UI-Language": "en-US"}
            h_contrib = {"Authorization": f"Bearer {contrib_tok}", "X-UI-Language": "en-US"}

            prs = (await client.get("/api/prs", headers=h_admin)).json()["prs"]
            pr_1299 = next(p for p in prs if p["pr_number"] == 1299)  # locked (3 open findings)
            pr_1258 = next(p for p in prs if p["pr_number"] == 1258)  # draft PR

            # 1. Contributor forbidden
            r_forbid = await client.post(
                "/api/prs/batch-review",
                headers=h_contrib,
                json={"pr_ids": [pr_1299["id"]]},
            )
            assert r_forbid.status_code == 403

            # 2. Hard cap > 5 rejected with 422
            r_cap = await client.post(
                "/api/prs/batch-review",
                headers=h_admin,
                json={"pr_ids": ["1", "2", "3", "4", "5", "6"]},
            )
            assert r_cap.status_code == 422

            # 3. Partial skip cleanly reports gate reasons without crashing
            r_batch = await client.post(
                "/api/prs/batch-review",
                headers=h_admin,
                json={"pr_ids": [pr_1299["id"], pr_1258["id"]]},
            )
            assert r_batch.status_code == 200, r_batch.text
            data = r_batch.json()
            assert data["ok"] is True
            assert data["skipped_count"] == 2
            assert len(data["results"]) == 2
            assert all(item["status"] == "skipped" for item in data["results"])

            # 4. Also verify PR #1299 seeded detail computes `has_existing_github_thread` on findings!
            detail = (await client.get(f"/api/prs/{pr_1299['id']}", headers=h_admin)).json()
            findings = detail["active_review"]["findings"]
            # Seeded finding on at_resource_manager.go:162 overlaps seeded thread PRRT_demo_1299_1!
            f_tx = next(f for f in findings if f["rule_id"] == "SEATA-TX-010")
            f_go120 = next(f for f in findings if f["rule_id"] == "SEATA-GO120-001")
            assert f_tx["has_existing_github_thread"] is True
            assert f_go120["has_existing_github_thread"] is False

            # 5. Also verify repo PATCH supports `sandbox_network_mode` ("none" / "bridge")
            repo_id = pr_1299["repository_id"]
            r_net = await client.patch(
                f"/api/repos/{repo_id}",
                headers=h_admin,
                json={"sandbox_network_mode": "none"},
            )
            assert r_net.status_code == 200
            assert r_net.json()["repository"]["sandbox_network_mode"] == "none"
