"""DeepReviewer v1.15.0 full-stack closure tests:
- Tiered LLM sliding-window rate limiter & HTTP 429 + Retry-After
- Worker startup secret fail-fast parity
- Opt-in GitHub & GitLab Commit Status (`deepreviewer/review`) + Alembic 0009 + Repo API
- Expanded IDE MCP tools (`cancel_remote_review`, `dry_run_checks`, `doctor_environment`)
- Generic `infra/deploy.sh` de-hardcoding & syntax check
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import psycopg
import pytest
import respx
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from deepreviewer_api.rate_limit import LLM_RATE_LIMITER, RequestRateLimiter
from deepreviewer_worker.main import run_worker
from reviewer_core.cli.mcp_server import (
    RemoteDeepReviewerClient,
    build_mcp_server,
    execute_doctor_environment,
    execute_dry_run_checks,
)
from reviewer_core.config import (
    DEFAULT_INSECURE_APP_SECRET,
    DEFAULT_INSECURE_ENC_KEY,
    Settings,
)
from reviewer_core.forge.commit_status import (
    COMMIT_STATUS_CONTEXT,
    report_commit_status_best_effort,
    resolve_commit_status_from_publish,
    resolve_commit_status_from_review,
)
from reviewer_core.forge.gitlab import GitLabForgeProvider
from reviewer_core.github_gateway.client import GitHubGateway
from reviewer_core.persistence import DatabaseManager, User, UserRole
from reviewer_core.persistence.safe_migrate import run_safe_migrate
from reviewer_core.security import create_session_token

from reviewer_core import __version__ as CORE_VERSION

REPO_ROOT = Path(__file__).resolve().parents[1]
PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_V115 = "deepreviewer_v115_test"
SA_V115 = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_V115}"


def _reset_db(name: str = DB_V115) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')


def test_v1_15_version_and_request_rate_limiter_sliding_window() -> None:
    assert tuple(int(p) for p in CORE_VERSION.split(".")) >= (1, 15, 0)

    limiter = RequestRateLimiter(default_max_requests=2, window_seconds=60, max_buckets=64)
    assert limiter.consume("u1", now=100.0) == (True, 0)
    assert limiter.consume("u1", now=110.0) == (True, 0)
    allowed, retry_after = limiter.consume("u1", now=120.0)
    assert allowed is False
    assert retry_after >= 40

    # After the 60s sliding window passes, requests are allowed again
    assert limiter.consume("u1", now=161.0) == (True, 0)

    # Disabling via max_requests=0 always allows
    assert limiter.consume("u1", max_requests=0, now=161.0) == (True, 0)


@pytest.mark.asyncio
async def test_v1_15_worker_startup_enforces_production_secrets() -> None:
    insecure_prod = Settings(
        app_env="production",
        app_secret_key=DEFAULT_INSECURE_APP_SECRET,
        token_encryption_key=DEFAULT_INSECURE_ENC_KEY,
    )
    with patch("deepreviewer_worker.main.get_settings", return_value=insecure_prod):
        with pytest.raises(RuntimeError, match="APP_ENV=production"):
            await run_worker()


@pytest.mark.asyncio
async def test_v1_15_github_and_gitlab_commit_status_adapters_and_best_effort() -> None:
    # 1. Pure status mapping helpers
    assert resolve_commit_status_from_publish(event="APPROVE", unresolved_blockers=0)[0] == "success"
    assert resolve_commit_status_from_publish(event="COMMENT", unresolved_blockers=0)[0] == "success"
    assert (
        resolve_commit_status_from_publish(event="COMMENT", unresolved_blockers=2)[0]
        == "failure"
    )
    assert (
        resolve_commit_status_from_publish(event="REQUEST_CHANGES", unresolved_blockers=0)[0]
        == "failure"
    )
    assert (
        resolve_commit_status_from_review(verdict="READY_TO_MERGE", blocker_count=0)[0]
        == "success"
    )
    assert (
        resolve_commit_status_from_review(verdict="NEEDS_MINOR_FIX", blocker_count=0)[0]
        == "success"
    )
    assert resolve_commit_status_from_review(verdict="BLOCKER", blocker_count=1)[0] == "failure"

    # 2. GitHub commit status passes through NoMergeGuardTransport cleanly
    captured_gh: list[dict[str, Any]] = []

    def gh_handler(request: httpx.Request) -> httpx.Response:
        captured_gh.append(
            {
                "method": request.method,
                "path": request.url.path,
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(201, json={"id": 9001, "state": "success"})

    async with GitHubGateway(
        "ghp_test_token",
        transport=httpx.MockTransport(gh_handler),
    ) as gw:
        resp = await gw.create_commit_status(
            "acme",
            "rocket",
            "deadbeef1234",
            state="success",
            description="Approved by maintainer",
            target_url="https://review.acme.dev/?run=r1",
        )
        assert resp["id"] == 9001

    assert len(captured_gh) == 1
    assert captured_gh[0]["method"] == "POST"
    assert captured_gh[0]["path"] == "/repos/acme/rocket/statuses/deadbeef1234"
    assert captured_gh[0]["body"]["context"] == COMMIT_STATUS_CONTEXT
    assert captured_gh[0]["body"]["state"] == "success"
    assert captured_gh[0]["body"]["target_url"] == "https://review.acme.dev/?run=r1"

    # 3. GitLab commit status maps pending->running & failure->failed
    captured_gl: list[dict[str, Any]] = []

    def gl_handler(request: httpx.Request) -> httpx.Response:
        captured_gl.append(
            {
                "method": request.method,
                "raw_path": request.url.raw_path.decode("ascii"),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(201, json={"id": 42, "status": "running"})

    async with GitLabForgeProvider(
        "glpat-test",
        transport=httpx.MockTransport(gl_handler),
    ) as gl:
        await gl.create_commit_status(
            "acme/platform",
            "engine",
            "cafebabe5678",
            state="pending",
            description="Review running",
        )
        await gl.create_commit_status(
            "acme/platform",
            "engine",
            "cafebabe5678",
            state="failure",
            description="2 blockers found",
        )

    assert captured_gl[0]["raw_path"] == "/api/v4/projects/acme%2Fplatform%2Fengine/statuses/cafebabe5678"
    assert captured_gl[0]["body"]["state"] == "running"
    assert captured_gl[0]["body"]["name"] == COMMIT_STATUS_CONTEXT
    assert captured_gl[1]["body"]["state"] == "failed"

    # 4. Best-effort wrapper never raises on missing token or remote failure
    skipped = await report_commit_status_best_effort(
        forge_type="github",
        access_token="",
        owner="acme",
        repo="rocket",
        sha="deadbeef",
        state="success",
        description="ok",
    )
    assert skipped["attempted"] is False
    assert skipped["ok"] is False


@pytest.mark.asyncio
async def test_v1_15_alembic_0009_repo_commit_status_mode_and_llm_rate_limit_api() -> None:
    _reset_db(DB_V115)
    LLM_RATE_LIMITER.reset()

    mig = run_safe_migrate(SA_V115)
    assert mig.current_revision == "0011_v5_self_evolving_context"

    settings = Settings(
        database_url=SA_V115,
        llm_interactive_rpm=2,
        llm_heavy_rpm=2,
    )
    db = DatabaseManager(SA_V115)
    async with db.session() as session:
        owner = User(
            github_id=9915001,
            github_login="owner_v115",
            role=UserRole.ADMIN.value,
            is_local_solo_owner=True,
        )
        session.add(owner)
        await session.flush()
        owner_id = owner.id
    await db.close()

    token = create_session_token(
        user_id=owner_id,
        github_login="owner_v115",
        secret_key=settings.app_secret_key,
    )
    headers = {"Authorization": f"Bearer {token}"}

    app = create_app(settings=settings)
    async with LifespanManager(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1. Create repo with default commit_status_mode='off', then PATCH to on_publish / on_review
            c_resp = await client.post(
                "/api/repos",
                headers=headers,
                json={"full_name": "acme/v115-demo", "forge_type": "github"},
            )
            assert c_resp.status_code == 201
            repo_data = c_resp.json()["repository"]
            assert repo_data["commit_status_mode"] == "off"
            repo_id = repo_data["id"]

            for mode in ("on_publish", "on_review", "off"):
                p_resp = await client.patch(
                    f"/api/repos/{repo_id}",
                    headers=headers,
                    json={"commit_status_mode": mode},
                )
                assert p_resp.status_code == 200
                assert p_resp.json()["repository"]["commit_status_mode"] == mode

            bad_resp = await client.patch(
                f"/api/repos/{repo_id}",
                headers=headers,
                json={"commit_status_mode": "auto_merge"},
            )
            assert bad_resp.status_code == 422

            # 2. LLM interactive endpoint enforces 2 RPM cap with 429 + Retry-After
            r1 = await client.post(
                "/api/llm/test",
                json={"provider_preset": "openai", "api_key": ""},
            )
            assert r1.status_code == 200
            r2 = await client.post(
                "/api/llm/test",
                json={"provider_preset": "openai", "api_key": ""},
            )
            assert r2.status_code == 200
            r3 = await client.post(
                "/api/llm/test",
                json={"provider_preset": "openai", "api_key": ""},
            )
            assert r3.status_code == 429
            assert int(r3.headers["retry-after"]) >= 1

    LLM_RATE_LIMITER.reset()


@pytest.mark.asyncio
async def test_v1_15_mcp_new_tools_cancel_dry_run_and_doctor(tmp_path: Path) -> None:
    repo = tmp_path / "demo_repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    dr = repo / ".deepreviewer"
    dr.mkdir()
    (dr / "pack.yaml").write_text("id: demo\nname: Demo\n", encoding="utf-8")

    # 1. Server exposes all 9 tools (including 3 new v1.15 tools) and still zero merge/publish
    server = build_mcp_server(default_repo_path=str(repo))
    tools = {t.name for t in await server.list_tools()}
    assert {"cancel_remote_review", "dry_run_checks", "doctor_environment"}.issubset(tools)
    assert len(tools) == 12
    for forbidden in ("merge", "publish", "approve"):
        assert not any(forbidden in name for name in tools)

    # 2. dry_run_checks evaluates inline checks_yaml + diff_text, honors deepreviewer-ignore,
    #    and blocks suppression of forbidden_files (hard security floor)
    checks_yaml = """version: 1
checks:
  - id: no-print
    type: added_line_regex
    severity: P1
    paths: ["**/*.py"]
    pattern: "\\\\bprint\\\\("
    title: "Avoid raw print()"
    message: "Use logger instead of print()"
  - id: no-env-files
    type: forbidden_files
    severity: P0
    paths: [".env", "**/.env"]
    title: "Forbidden .env file"
    message: "Never commit .env files"
"""
    diff_text = """diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1,1 +1,4 @@
 def run():
+    print("debug1")  # deepreviewer-ignore: no-print -- intentional
+    value = 42
+    print("debug2")
diff --git a/.env b/.env
new file mode 100644
--- /dev/null
+++ b/.env
@@ -0,0 +1,2 @@
+# deepreviewer-ignore: no-env-files
+SECRET=123
"""
    dry = execute_dry_run_checks(repo, diff_text=diff_text, checks_yaml=checks_yaml)
    assert dry["ok"] is True
    assert dry["valid_yaml"] is True
    assert dry["suppressed_count"] == 1
    rule_ids = [f["rule_id"] for f in dry["findings"]]
    assert "CHECK-NO-PRINT" in rule_ids
    assert "CHECK-NO-ENV-FILES" in rule_ids  # hard security floor cannot be suppressed

    # 3. doctor_environment returns structured report with v1.15 version
    doc = execute_doctor_environment(repo)
    assert doc["version"] == CORE_VERSION
    assert isinstance(doc["checks"], list) and len(doc["checks"]) >= 4

    # 4. cancel_remote_review calls POST /api/reviews/{run_id}/cancel with Bearer token
    with respx.mock(base_url="https://dr.example.com") as mock_router:
        route = mock_router.post("/api/reviews/run-99/cancel").mock(
            return_value=httpx.Response(200, json={"ok": True, "status": "CANCELLED"})
        )
        remote = RemoteDeepReviewerClient("https://dr.example.com", "drv_test_tok")
        res = await remote.cancel_review("run-99")
        assert res["ok"] is True
        assert res["status"] == "CANCELLED"
        assert route.called
        assert route.calls.last.request.headers["authorization"] == "Bearer drv_test_tok"


def test_v1_15_generic_deploy_script_contract() -> None:
    deploy_sh = REPO_ROOT / "infra" / "deploy.sh"
    text = deploy_sh.read_text(encoding="utf-8")
    proc = subprocess.run(["bash", "-n", str(deploy_sh)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert "--with-seata-sandbox" in text
    assert "NEXT_PUBLIC_API_BASE_URL=" not in text
