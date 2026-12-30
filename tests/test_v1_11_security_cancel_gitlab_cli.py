"""DeepReviewer v1.11.0 tests: security closure, review cancellation, GitLab MR discussions parity, and CLI init/doctor."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import psycopg
import pytest
import respx
import yaml
from asgi_lifespan import LifespanManager
from deepreviewer_api.active_reviews import register_review_task
from deepreviewer_api.deps import is_https_web_origin
from deepreviewer_api.main import create_app
from pack_sdk.checks_engine import parse_checks_yaml
from pack_sdk.models import SkillPackManifest
from reviewer_core.cli.init_and_doctor import run_doctor, scaffold_repo_config
from reviewer_core.cli.main import main as cli_main
from reviewer_core.config import Settings
from reviewer_core.forge.dispatch import fetch_forge_pull_full_context
from reviewer_core.forge.gitlab import GitLabForgeProvider
from reviewer_core.persistence import (
    AuditLog,
    DatabaseManager,
    GitHubCredential,
    PullRequestRecord,
    Repository,
    ReviewRun,
    ReviewStatus,
    TraceEvent,
    User,
    UserRole,
)
from reviewer_core.persistence.safe_migrate import run_safe_migrate
from reviewer_core.security import create_session_token
from sqlalchemy import select

from reviewer_core import __version__ as CORE_VERSION

PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_V111 = "deepreviewer_v111_test"
SA_V111 = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_V111}"


def _reset_db(name: str = DB_V111) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')


def test_version_and_https_cookie_helper() -> None:
    assert tuple(int(p) for p in CORE_VERSION.split(".")) >= (1, 11, 0)
    assert is_https_web_origin(Settings(web_base_url="https://review.example.com")) is True
    assert is_https_web_origin(Settings(web_base_url="http://localhost:3000")) is False


@pytest.mark.asyncio
async def test_m1_security_oauth_csrf_headers_and_thread_zero_trust() -> None:
    _reset_db()
    run_safe_migrate(SA_V111, target_revision="head")

    settings = Settings(
        database_url=SA_V111,
        app_secret_key="test-v111-secret-key-at-least-32-bytes-long",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        web_base_url="https://review.example.com",
        github_oauth_client_id="gh-client-v111",
        github_oauth_client_secret="gh-secret-v111",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)
    assert app.version == CORE_VERSION

    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        async with db.session() as session:
            user = User(
                id="u-sec-1",
                github_id=888001,
                github_login="sec-owner",
                role=UserRole.ADMIN.value,
            )
            repo = Repository(
                id="repo-sec-1",
                tenant_id="u-sec-1",
                owner="acme",
                name="demo",
                full_name="acme/demo",
                forge_type="github",
                is_community_shared=True,
            )
            pr = PullRequestRecord(
                id="pr-sec-1",
                repository_id="repo-sec-1",
                pr_number=42,
                title="Security check",
                author_login="sec-owner",
                state="open",
                base_branch="main",
                head_branch="feat/sec",
                html_url="https://github.com/acme/demo/pull/42",
                timeline_json={
                    "review_threads": [
                        {
                            "id": "PRRT_test_1",
                            "path": "app.py",
                            "line": 10,
                            "is_resolved": False,
                            "comments": [],
                        }
                    ],
                    "unresolved_threads_count": 1,
                },
            )
            session.add(user)
            await session.flush()
            session.add(repo)
            await session.flush()
            session.add(pr)
            await session.flush()

        session_jwt = create_session_token(
            user_id="u-sec-1",
            github_login="sec-owner",
            secret_key=settings.app_secret_key,
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", follow_redirects=False
        ) as client:
            # 1. Security headers + dynamic OpenAPI version
            health_resp = await client.get("/api/health")
            assert health_resp.status_code == 200
            assert health_resp.headers["X-Content-Type-Options"] == "nosniff"
            assert health_resp.headers["X-Frame-Options"] == "DENY"
            assert health_resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
            assert health_resp.json()["version"] == CORE_VERSION

            # 2. GitHub OAuth login sets signed state cookie (Secure under https web_base_url) + state param
            login_resp = await client.get("/api/auth/github/login")
            assert login_resp.status_code == 307
            loc = login_resp.headers["location"]
            qs = parse_qs(urlparse(loc).query)
            assert "state" in qs and len(qs["state"][0]) >= 20
            set_cookie_hdr = login_resp.headers.get("set-cookie", "")
            assert "dr_oauth_state=" in set_cookie_hdr
            assert "Secure" in set_cookie_hdr

            # 3. GitHub OAuth callback rejects missing / tampered state with 400
            bad_cb1 = await client.get("/api/auth/github/callback?code=abc")
            assert bad_cb1.status_code == 400
            bad_cb2 = await client.get(
                "/api/auth/github/callback?code=abc&state=forged",
                cookies={"dr_oauth_state": login_resp.cookies["dr_oauth_state"]},
            )
            assert bad_cb2.status_code == 400

            # 4. Personal API Token (drv_...) must be blocked (403) from thread reply & resolve
            tok_resp = await client.post(
                "/api/auth/api-tokens",
                headers={"Authorization": f"Bearer {session_jwt}"},
                json={"name": "mcp-cli", "scopes": ["read", "review"]},
            )
            assert tok_resp.status_code == 200
            drv_token = tok_resp.json()["token"]
            assert drv_token.startswith("drv_")

            reply_denied = await client.post(
                "/api/prs/pr-sec-1/threads/PRRT_test_1/reply",
                headers={"Authorization": f"Bearer {drv_token}"},
                json={"body": "Should be denied"},
            )
            assert reply_denied.status_code == 403

            resolve_denied = await client.post(
                "/api/prs/pr-sec-1/threads/PRRT_test_1/resolve",
                headers={"Authorization": f"Bearer {drv_token}"},
                json={"resolved": True},
            )
            assert resolve_denied.status_code == 403


@pytest.mark.asyncio
async def test_m2_cancel_running_review_and_rereview_unlock() -> None:
    _reset_db()
    run_safe_migrate(SA_V111, target_revision="head")

    settings = Settings(
        database_url=SA_V111,
        app_secret_key="test-v111-cancel-key-at-least-32-bytes-long",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)

    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        async with db.session() as session:
            user = User(
                id="u-can-1",
                github_id=888101,
                github_login="cancel-owner",
                role=UserRole.ADMIN.value,
            )
            repo = Repository(
                id="repo-can-1",
                tenant_id="u-can-1",
                owner="acme",
                name="demo",
                full_name="acme/demo",
                forge_type="github",
                is_community_shared=True,
            )
            pr = PullRequestRecord(
                id="pr-can-1",
                repository_id="repo-can-1",
                pr_number=77,
                title="Long running review",
                author_login="cancel-owner",
                state="open",
                base_branch="main",
                head_branch="feat/long",
                head_sha="abcdef1234567",
                html_url="https://github.com/acme/demo/pull/77",
            )
            running = ReviewRun(
                id="run-can-active",
                tenant_id="u-can-1",
                repository_id="repo-can-1",
                pr_number=77,
                pr_title="Long running review",
                pr_author="cancel-owner",
                triggered_by_login="cancel-owner",
                base_branch="main",
                head_sha="abcdef1234567",
                status=ReviewStatus.RUNNING.value,
            )
            completed = ReviewRun(
                id="run-can-done",
                tenant_id="u-can-1",
                repository_id="repo-can-1",
                pr_number=76,
                pr_title="Already done",
                pr_author="cancel-owner",
                triggered_by_login="cancel-owner",
                base_branch="main",
                status=ReviewStatus.COMPLETED.value,
            )
            session.add(user)
            await session.flush()
            session.add(repo)
            await session.flush()
            session.add_all([pr, running, completed])
            await session.flush()

        # Register a live sleeping task simulating an in-flight review
        blocker = asyncio.create_task(asyncio.sleep(60))
        register_review_task("run-can-active", blocker)

        session_jwt = create_session_token(
            user_id="u-can-1",
            github_login="cancel-owner",
            secret_key=settings.app_secret_key,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Cancel active run
            resp = await client.post(
                "/api/reviews/run-can-active/cancel",
                headers={"Authorization": f"Bearer {session_jwt}"},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["ok"] is True
            assert data["status"] == "CANCELLED"
            assert data["task_cancelled"] is True
            assert data["already_cancelled"] is False

            # Let cancelled task settle
            with pytest.raises(asyncio.CancelledError):
                await blocker

            # Idempotent second cancel returns 200 with already_cancelled=True
            resp_again = await client.post(
                "/api/reviews/run-can-active/cancel",
                headers={"Authorization": f"Bearer {session_jwt}"},
            )
            assert resp_again.status_code == 200
            assert resp_again.json()["already_cancelled"] is True

            # Cancelling a COMPLETED run returns 409 Conflict
            resp_conflict = await client.post(
                "/api/reviews/run-can-done/cancel",
                headers={"Authorization": f"Bearer {session_jwt}"},
            )
            assert resp_conflict.status_code == 409

            # Verify PR detail immediately unlocks Re-Review after CANCELLED
            pr_detail = await client.get(
                "/api/prs/pr-can-1",
                headers={"Authorization": f"Bearer {session_jwt}"},
            )
            assert pr_detail.status_code == 200
            assert pr_detail.json()["pr"]["can_re_review"] is True

        # Verify persisted AuditLog & cancelled TraceEvent
        async with db.session() as verify_sess:
            run_row = await verify_sess.get(ReviewRun, "run-can-active")
            assert run_row is not None
            assert run_row.status == ReviewStatus.CANCELLED.value
            assert run_row.completed_at is not None

            audits = list(
                (
                    await verify_sess.execute(
                        select(AuditLog).where(AuditLog.action == "review.cancelled")
                    )
                )
                .scalars()
                .all()
            )
            assert len(audits) == 1

            traces = list(
                (
                    await verify_sess.execute(
                        select(TraceEvent).where(
                            TraceEvent.review_run_id == "run-can-active",
                            TraceEvent.event_type == "cancelled",
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(traces) == 1


@pytest.mark.asyncio
async def test_m3_gitlab_discussions_list_reply_resolve_and_route_dispatch() -> None:
    _reset_db()
    run_safe_migrate(SA_V111, target_revision="head")

    api_base = "https://gitlab.example.com/api/v4"
    proj = "acme%2Fsvc"

    # 1. Unit test GitLabForgeProvider discussion methods + fetch_forge_pull_full_context
    with respx.mock(assert_all_called=True) as mock_gl:
        mock_gl.get(f"{api_base}/projects/{proj}/merge_requests/19").mock(
            return_value=httpx.Response(
                200,
                json={
                    "iid": 19,
                    "title": "Fix race",
                    "description": "Body",
                    "state": "opened",
                    "draft": False,
                    "source_branch": "fix/race",
                    "target_branch": "main",
                    "sha": "111222333444",
                    "web_url": "https://gitlab.example.com/acme/svc/-/merge_requests/19",
                    "author": {"username": "alice"},
                    "labels": ["bug"],
                    "has_conflicts": False,
                    "detailed_merge_status": "mergeable",
                    "diff_refs": {"base_sha": "aaa", "head_sha": "111222333444"},
                },
            )
        )
        mock_gl.get(f"{api_base}/projects/{proj}/pipelines").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_gl.get(f"{api_base}/projects/{proj}/merge_requests/19/discussions").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "id": "disc-sys-only",
                        "notes": [
                            {"id": 100, "system": True, "body": "assigned to @alice"}
                        ],
                    },
                    {
                        "id": "disc-real-1",
                        "notes": [
                            {
                                "id": 201,
                                "system": False,
                                "resolvable": True,
                                "resolved": False,
                                "body": "Please guard nil pointer here.",
                                "created_at": "2026-12-30T00:00:00Z",
                                "author": {"username": "bob", "avatar_url": "https://img/bob.png"},
                                "position": {"new_path": "pkg/tx.go", "new_line": 88},
                            }
                        ],
                    },
                ],
            )
        )

        repo_stub = Repository(
            id="repo-gl-stub",
            tenant_id="u-1",
            owner="acme",
            name="svc",
            full_name="acme/svc",
            forge_type="gitlab",
            forge_api_base_url=api_base,
        )
        snap, _ci, tl, _diff = await fetch_forge_pull_full_context(
            repo_stub,
            19,
            access_token="glpat-test-token",
            include_diff=False,
        )
        assert snap.number == 19
        threads = tl["review_threads"]
        assert len(threads) == 1
        assert threads[0]["id"] == "disc-real-1"
        assert threads[0]["path"] == "pkg/tx.go"
        assert threads[0]["line"] == 88
        assert threads[0]["is_resolved"] is False
        assert tl["unresolved_threads_count"] == 1

    # 2. Direct reply & resolve provider methods
    with respx.mock(assert_all_called=True) as mock_gl2:
        mock_gl2.post(
            f"{api_base}/projects/{proj}/merge_requests/19/discussions/disc-real-1/notes"
        ).mock(
            return_value=httpx.Response(
                201,
                json={
                    "id": 202,
                    "body": "Fixed in latest commit",
                    "created_at": "2026-12-30T01:00:00Z",
                    "author": {"username": "alice"},
                },
            )
        )
        mock_gl2.put(
            f"{api_base}/projects/{proj}/merge_requests/19/discussions/disc-real-1"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "disc-real-1",
                    "notes": [{"id": 201, "resolvable": True, "resolved": True}],
                },
            )
        )
        async with GitLabForgeProvider("glpat-test-token", api_base_url=api_base) as gl:
            c = await gl.reply_to_discussion("acme", "svc", 19, "disc-real-1", "Fixed in latest commit")
            assert c["id"] == "202"
            assert c["author"] == "alice"
            assert "#note_202" in c["url"]

            r = await gl.resolve_discussion("acme", "svc", 19, "disc-real-1", resolved=True)
            assert r["is_resolved"] is True

    # 3. Full API route dispatch for GitLab repo
    settings = Settings(
        database_url=SA_V111,
        app_secret_key="test-v111-gl-route-key-at-least-32-bytes-ok",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)
    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        cipher = app.state.container.cipher
        async with db.session() as session:
            u = User(
                id="u-gl-1",
                github_id=-888201,
                github_login="gl-alice",
                auth_provider="gitlab",
                role=UserRole.ADMIN.value,
            )
            cred = GitHubCredential(
                user_id="u-gl-1",
                encrypted_access_token=cipher.encrypt("gho_demo_gl", associated_data="u-gl-1"),
                encrypted_gitlab_pat_token=cipher.encrypt(
                    "glpat-live-secret", associated_data="gitlab:u-gl-1"
                ),
                gitlab_base_url=api_base,
            )
            repo = Repository(
                id="repo-gl-live",
                tenant_id="u-gl-1",
                owner="acme",
                name="svc",
                full_name="acme/svc",
                forge_type="gitlab",
                forge_api_base_url=api_base,
                is_community_shared=True,
            )
            pr = PullRequestRecord(
                id="pr-gl-19",
                repository_id="repo-gl-live",
                pr_number=19,
                title="Fix race",
                author_login="gl-alice",
                state="open",
                base_branch="main",
                head_branch="fix/race",
                html_url="https://gitlab.example.com/acme/svc/-/merge_requests/19",
                timeline_json={
                    "review_threads": [
                        {
                            "id": "disc-real-1",
                            "path": "pkg/tx.go",
                            "line": 88,
                            "is_resolved": False,
                            "comments": [],
                        }
                    ],
                    "unresolved_threads_count": 1,
                },
            )
            session.add(u)
            await session.flush()
            session.add_all([cred, repo])
            await session.flush()
            session.add(pr)
            await session.flush()

        jwt_tok = create_session_token(
            user_id="u-gl-1", github_login="gl-alice", secret_key=settings.app_secret_key
        )
        transport = httpx.ASGITransport(app=app)
        with respx.mock(assert_all_called=True) as mock_api:
            mock_api.post(
                f"{api_base}/projects/{proj}/merge_requests/19/discussions/disc-real-1/notes"
            ).mock(
                return_value=httpx.Response(
                    201,
                    json={
                        "id": 301,
                        "body": "Done!",
                        "created_at": "2026-12-30T02:00:00Z",
                        "author": {"username": "gl-alice"},
                    },
                )
            )
            mock_api.put(
                f"{api_base}/projects/{proj}/merge_requests/19/discussions/disc-real-1"
            ).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "id": "disc-real-1",
                        "notes": [{"id": 201, "resolvable": True, "resolved": True}],
                    },
                )
            )
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                rep_resp = await client.post(
                    "/api/prs/pr-gl-19/threads/disc-real-1/reply",
                    headers={"Authorization": f"Bearer {jwt_tok}"},
                    json={"body": "Done!"},
                )
                assert rep_resp.status_code == 200
                assert rep_resp.json()["mode"] == "gitlab_live_as_@gl-alice"

                res_resp = await client.post(
                    "/api/prs/pr-gl-19/threads/disc-real-1/resolve",
                    headers={"Authorization": f"Bearer {jwt_tok}"},
                    json={"resolved": True},
                )
                assert res_resp.status_code == 200
                assert res_resp.json()["mode"] == "gitlab_live_as_@gl-alice"
                assert res_resp.json()["is_resolved"] is True


def test_m4_cli_init_and_doctor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # Create a miniature Go Git repository
    go_repo = tmp_path / "sample-go-svc"
    go_repo.mkdir()
    (go_repo / "go.mod").write_text("module example.com/sample\n\ngo 1.22\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=str(go_repo), check=True)

    # 1. `deepreviewer init` scaffolds valid pack.yaml, checks.yaml, rubric.md
    rc = cli_main(["init", "--path", str(go_repo)])
    assert rc == 0
    pack_raw = yaml.safe_load((go_repo / ".deepreviewer" / "pack.yaml").read_text(encoding="utf-8"))
    manifest = SkillPackManifest.model_validate(pack_raw)
    assert manifest.id == "sample-go-svc"
    assert "go" in manifest.languages

    checks = parse_checks_yaml((go_repo / ".deepreviewer" / "checks.yaml").read_text(encoding="utf-8"))
    assert any(r.id == "no-fmt-println" for r in checks.checks)
    assert (go_repo / ".deepreviewer" / "rubric.md").exists()

    # 2. Re-running without --force preserves custom edits; --force overwrites
    (go_repo / ".deepreviewer" / "rubric.md").write_text("# Custom Team Rubric\n", encoding="utf-8")
    res_skip = scaffold_repo_config(go_repo, force=False)
    assert len(res_skip.skipped_files) == 3
    assert "Custom Team Rubric" in (go_repo / ".deepreviewer" / "rubric.md").read_text(encoding="utf-8")

    res_force = scaffold_repo_config(go_repo, force=True)
    assert len(res_force.created_files) == 3

    # 3. Python repo tailored checks
    py_repo = tmp_path / "py-app"
    py_repo.mkdir()
    (py_repo / "pyproject.toml").write_text("[project]\nname = 'py-app'\n", encoding="utf-8")
    py_res = scaffold_repo_config(py_repo)
    assert py_res.primary_language == "python"
    py_checks = parse_checks_yaml((py_repo / ".deepreviewer" / "checks.yaml").read_text(encoding="utf-8"))
    assert any(r.id == "no-debug-breakpoint" for r in py_checks.checks)

    # 4. `deepreviewer doctor --json` passes and NEVER leaks secret values
    monkeypatch.setenv("OPENAI_API_KEY", "sk-super-secret-never-print-me")
    monkeypatch.delenv("DEEPREVIEWER_URL", raising=False)
    capsys.readouterr()
    doc_rc = cli_main(["doctor", "--path", str(go_repo), "--json"])
    assert doc_rc == 0
    out = capsys.readouterr().out
    assert "sk-super-secret-never-print-me" not in out
    doc_data = json.loads(out)
    assert doc_data["ok"] is True
    assert doc_data["version"] == CORE_VERSION
    cfg_check = next(c for c in doc_data["checks"] if c["id"] == "repo_config")
    assert cfg_check["status"] == "pass"

    # 5. Broken checks.yaml makes doctor fail with exit code 1
    (go_repo / ".deepreviewer" / "checks.yaml").write_text("not: [valid: yaml", encoding="utf-8")
    broken_report = run_doctor(go_repo)
    assert broken_report.ok is False
    bad_rc = cli_main(["doctor", "--path", str(go_repo), "--json"])
    assert bad_rc == 1
