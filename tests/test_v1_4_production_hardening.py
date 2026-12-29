"""Tests for DeepReviewer v1.4 M1: Auth brute-force lockout, GitHub 422 inline fallback, English publish headings, GHES gateway base, and real DB health/readiness."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from deepreviewer_api.rate_limit import AUTH_RATE_LIMITER
from deepreviewer_api.routes import reviews as reviews_route
from reviewer_core.config import Settings
from reviewer_core.persistence import Repository
from reviewer_core.sandbox import LocalWorktreeRuntime

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
V14_DB = "deepreviewer_v1_4_hardening_test"
V14_PG_URI = f"postgresql://deepreviewer:deepreviewer@localhost:5432/{V14_DB}"
V14_PG_SQLALCHEMY_URI = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{V14_DB}"


def _reset_db() -> None:
    with psycopg.connect(PG_ADMIN_URI, autocommit=True) as conn:
        conn.execute(
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            f"WHERE datname = '{V14_DB}' AND pid <> pg_backend_pid()"
        )
        conn.execute(f"DROP DATABASE IF EXISTS {V14_DB}")
        conn.execute(f"CREATE DATABASE {V14_DB}")


@pytest.mark.asyncio
async def test_health_ready_solo_bruteforce_and_publish_422_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify real DB health/readiness, 5-failure 429 auth lockout, GHES api_base forwarding, and HTTP 422 inline fallback."""
    _reset_db()
    AUTH_RATE_LIMITER.reset()

    # 1. Verify brute-force lockout on a fresh Solo instance (enable_dev_auth=False)
    solo_settings = Settings(
        database_url=V14_PG_SQLALCHEMY_URI,
        langgraph_pg_uri=V14_PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "workspaces-solo",
        git_mirror_root_dir=tmp_path / "mirrors-solo",
        enable_dev_auth=False,
        github_oauth_client_id="",
        github_oauth_client_secret="",
        sub2api_api_key="",
    )
    solo_app = create_app(
        settings=solo_settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False
    )
    async with LifespanManager(solo_app):
        transport = httpx.ASGITransport(app=solo_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            h = await client.get("/api/health")
            assert h.status_code == 200
            h_data = h.json()
            assert h_data["status"] == "ok"
            assert h_data["db_ok"] is True
            assert h_data["db_latency_ms"] >= 0

            rdy = await client.get("/api/health/ready")
            assert rdy.status_code == 200
            assert rdy.json()["ready"] is True

            bad_payload = {
                "setup_token": "wrong_token_value",
                "admin_password": "StrongPassword123!",
                "github_pat": "ghp_1234567890abcdef",
                "llm_provider_preset": "ollama",
                "llm_api_key": "",
                "llm_tier": "balanced",
            }
            for _ in range(5):
                resp = await client.post("/api/setup/solo/init", json=bad_payload)
                assert resp.status_code == 403
            locked = await client.post("/api/setup/solo/init", json=bad_payload)
            assert locked.status_code == 429
            assert "Retry-After" in locked.headers

    AUTH_RATE_LIMITER.reset()
    _reset_db()

    # 2. Verify GHES api_base forwarding + English publish headings + HTTP 422 inline fallback
    settings = Settings(
        database_url=V14_PG_SQLALCHEMY_URI,
        langgraph_pg_uri=V14_PG_URI,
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
            # 3. Publish review: verify GHES api_base passed + English overflow heading + 422 fallback folds inline comments
            admin_tok = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "seata-admin", "seed_demo_data": True},
                )
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {admin_tok}"}

            prs = (await client.get("/api/prs", headers=headers)).json()["prs"]
            pr_1299 = next(p for p in prs if p["pr_number"] == 1299)
            repo_id = pr_1299["repository_id"]

            # Configure repo as GHES + English publish language
            patch_r = await client.patch(
                f"/api/repos/{repo_id}",
                headers=headers,
                json={
                    "forge_api_base_url": "https://git.corp.internal/api/v3",
                    "review_language": "en",
                },
            )
            assert patch_r.status_code == 200

            detail = (await client.get(f"/api/prs/{pr_1299['id']}", headers=headers)).json()
            run_id = detail["active_review"]["id"]
            finding_ids = [f["id"] for f in detail["active_review"]["findings"]]

            captured_api_bases: list[str | None] = []
            publish_calls: list[dict[str, Any]] = []

            class _Fake422Gateway:
                async def __aenter__(self) -> _Fake422Gateway:
                    return self

                async def __aexit__(self, *args: Any) -> None:
                    return None

                async def publish_review(
                    self,
                    owner: str,
                    repo: str,
                    pr_number: int,
                    *,
                    commit_id: str,
                    body: str,
                    comments: list[dict[str, Any]],
                    event: str,
                ) -> dict[str, Any]:
                    publish_calls.append({"body": body, "comments": comments, "event": event})
                    if comments:
                        req_obj = httpx.Request("POST", "https://git.corp.internal/api/v3/pulls/1299/reviews")
                        resp_obj = httpx.Response(
                            422,
                            request=req_obj,
                            text='{"message":"Unprocessable Entity","errors":["Line could not be resolved"]}',
                        )
                        raise httpx.HTTPStatusError("422", request=req_obj, response=resp_obj)
                    return {"id": 998877}

            async def _fake_get_gw(
                user: Any,
                container: Any,
                session: Any,
                *,
                prefer_pat: bool = False,
                api_base_url: str | None = None,
            ) -> _Fake422Gateway:
                captured_api_bases.append(api_base_url)
                return _Fake422Gateway()

            monkeypatch.setattr(reviews_route, "get_optional_github_gateway", _fake_get_gw)

            pub = await client.post(
                f"/api/reviews/{run_id}/publish",
                headers=headers,
                json={"finding_ids": finding_ids, "event": "COMMENT", "include_summary": False},
            )
            assert pub.status_code == 200, pub.text
            pub_data = pub.json()
            assert pub_data["ok"] is True
            assert pub_data["fallback_folded_inline"] is True
            assert pub_data["github_review_id"] == 998877
            # Verify GHES api_base_url was forwarded!
            assert captured_api_bases == ["https://git.corp.internal/api/v3"]
            # Verify 2 attempts (first with inline comments -> 422 -> retried folded with 0 inline comments)
            assert len(publish_calls) == 2
            assert len(publish_calls[0]["comments"]) > 0
            assert publish_calls[1]["comments"] == []
            # Verify English heading used (no Chinese wrapper!)
            assert "Inline Review Findings (folded into summary" in publish_calls[1]["body"]
            assert "行内评论汇总" not in publish_calls[1]["body"]

    # Keep Repository import used cleanly
    assert Repository.__tablename__ == "repositories"
