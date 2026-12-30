"""DeepReviewer v1.12.0 tests: cookie-first session & logout, webhook SSRF guard & retry backoff, deepreviewer-ignore with security floor, and GitLab Solo 60s onboarding."""

from __future__ import annotations

import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import psycopg
import pytest
import respx
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.cli.local_review import LocalReviewOptions, run_local_review
from reviewer_core.config import Settings
from reviewer_core.github_gateway import parse_unified_diff
from reviewer_core.notifications import NotificationDispatcher
from reviewer_core.notifications.formatters import NotificationEvent
from reviewer_core.persistence import (
    DatabaseManager,
    InstanceConfig,
    NotificationChannel,
    NotificationDelivery,
    Repository,
    User,
    UserRole,
)
from reviewer_core.persistence.safe_migrate import run_safe_migrate
from reviewer_core.security import (
    SSRFBlockedError,
    create_session_token,
    hash_secret,
    validate_outbound_webhook_url,
)
from sqlalchemy import select

from pack_sdk import (
    StaticFinding,
    extract_inline_suppressions,
    filter_suppressed_findings,
    parse_inline_suppression_line,
)
from reviewer_core import __version__ as CORE_VERSION

PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_V112 = "deepreviewer_v112_test"
SA_V112 = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_V112}"


def _reset_db(name: str = DB_V112) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')


def test_version_and_ssrf_url_guard_rules() -> None:
    assert tuple(int(p) for p in CORE_VERSION.split(".")) >= (1, 12, 0)

    # Default strict mode blocks non-http(s), loopback, private, CGNAT, and metadata IPs/hosts
    blocked_default = [
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
        "http://127.0.0.1:8000/api/health",
        "http://localhost:5432/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://100.100.100.200/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://10.0.0.5/webhook",
        "http://192.168.1.20/hook",
        "http://172.16.0.9/hook",
    ]
    for bad_url in blocked_default:
        with pytest.raises(SSRFBlockedError):
            validate_outbound_webhook_url(bad_url, allow_private=False, resolve_dns=False)

    # Public HTTPS URL passes
    assert (
        validate_outbound_webhook_url(
            "https://hooks.slack.com/services/T00/B00/XXX",
            allow_private=False,
            resolve_dns=False,
        )
        == "https://hooks.slack.com/services/T00/B00/XXX"
    )

    # Explicit private VPC opt-in permits RFC1918 while STILL permanently blocking cloud metadata!
    assert (
        validate_outbound_webhook_url(
            "http://10.0.0.5:8080/hooks/deepreviewer",
            allow_private=True,
            resolve_dns=False,
        )
        == "http://10.0.0.5:8080/hooks/deepreviewer"
    )
    for always_blocked in (
        "http://169.254.169.254/latest/meta-data/",
        "http://100.100.100.200/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
    ):
        with pytest.raises(SSRFBlockedError):
            validate_outbound_webhook_url(always_blocked, allow_private=True, resolve_dns=False)


@pytest.mark.asyncio
async def test_m1_cookie_session_logout_and_no_url_jwt() -> None:
    _reset_db()
    run_safe_migrate(SA_V112, target_revision="head")

    settings = Settings(
        database_url=SA_V112,
        app_secret_key="test-v112-auth-secret-key-at-least-32-bytes",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        web_base_url="http://localhost:3000",
        github_oauth_client_id="gh-v112-client",
        github_oauth_client_secret="gh-v112-secret",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", follow_redirects=False
        ) as client:
            # 1. Unauthenticated /api/auth/session returns 200 {authenticated: false}
            s0 = await client.get("/api/auth/session")
            assert s0.status_code == 200
            assert s0.json() == {"authenticated": False, "user": None}

            # 2. Full GitHub OAuth login -> callback sets HttpOnly dr_session cookie WITHOUT ?token= in redirect URL
            login_resp = await client.get("/api/auth/github/login")
            assert login_resp.status_code == 307
            state = parse_qs(urlparse(login_resp.headers["location"]).query)["state"][0]

            with respx.mock(assert_all_called=True) as mock_gh:
                mock_gh.post("https://github.com/login/oauth/access_token").mock(
                    return_value=httpx.Response(
                        200, json={"access_token": "gho_live_v112", "scope": "public_repo,read:user"}
                    )
                )
                mock_gh.get("https://api.github.com/user").mock(
                    return_value=httpx.Response(
                        200, json={"id": 912001, "login": "cookie-user", "name": "Cookie User"}
                    )
                )
                cb = await client.get(f"/api/auth/github/callback?code=code123&state={state}")

            assert cb.status_code == 307
            loc = cb.headers["location"]
            assert "?token=" not in loc
            assert loc.endswith("/prs")
            assert "dr_session" in cb.cookies

            # 3. Session probe succeeds via cookie alone
            s1 = await client.get("/api/auth/session")
            assert s1.status_code == 200
            assert s1.json()["authenticated"] is True
            assert s1.json()["user"]["github_login"] == "cookie-user"

            # 4. POST /api/auth/logout clears dr_session cookie so session returns unauthenticated
            out = await client.post("/api/auth/logout")
            assert out.status_code == 200
            assert out.json() == {"ok": True}

            s2 = await client.get("/api/auth/session")
            assert s2.status_code == 200
            assert s2.json() == {"authenticated": False, "user": None}
            me_after = await client.get("/api/auth/me")
            assert me_after.status_code == 401


@pytest.mark.asyncio
async def test_m2_webhook_api_ssrf_block_and_dispatcher_retries() -> None:
    _reset_db()
    run_safe_migrate(SA_V112, target_revision="head")

    settings = Settings(
        database_url=SA_V112,
        app_secret_key="test-v112-webhook-secret-key-at-least-32-bytes",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)

    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        cipher = app.state.container.cipher
        async with db.session() as session:
            admin = User(
                id="u-wh-admin",
                github_id=912101,
                github_login="wh-admin",
                role=UserRole.ADMIN.value,
            )
            session.add(admin)
            await session.flush()

        jwt_tok = create_session_token(
            user_id="u-wh-admin",
            github_login="wh-admin",
            secret_key=settings.app_secret_key,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. API rejects SSRF URL on channel creation with 400
            bad = await client.post(
                "/api/notifications/channels",
                headers={"Authorization": f"Bearer {jwt_tok}"},
                json={
                    "name": "evil-imds",
                    "channel_type": "webhook",
                    "target_url": "http://169.254.169.254/latest/meta-data/",
                    "events": ["review_draft_ready"],
                },
            )
            assert bad.status_code == 400

            # 2. Valid HTTPS channel creates cleanly
            ok = await client.post(
                "/api/notifications/channels",
                headers={"Authorization": f"Bearer {jwt_tok}"},
                json={
                    "name": "ops-hook",
                    "channel_type": "webhook",
                    "target_url": "https://hooks.example.com/deepreviewer",
                    "events": ["review_draft_ready"],
                },
            )
            assert ok.status_code == 200
            ch_id = ok.json()["channel"]["id"]

        # 3. Dispatcher retries 503 -> 503 -> 200 to SENT, and skips subsequent duplicate SENT
        calls = 0

        def _flaky_handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls < 3:
                return httpx.Response(503, text="temporarily overloaded")
            return httpx.Response(200, json={"ok": True})

        mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_flaky_handler))
        try:
            dispatcher = NotificationDispatcher(
                cipher=cipher,
                max_attempts=3,
                backoff_seconds=(0.0, 0.0),
            )
            ev = NotificationEvent(
                event_type="review_draft_ready",
                title="PR #1 ready",
                summary="Draft ready",
            )
            async with db.session() as session:
                ch = await session.get(NotificationChannel, ch_id)
                assert ch is not None
                res1 = await dispatcher._deliver_to_channel(
                    session,
                    channel=ch,
                    event=ev,
                    idempotency_key="run-retry-1",
                    http_client=mock_client,
                )
                assert res1["status"] == "SENT"
                assert res1["attempts"] == 3

                # Second call with same idempotency_key is SKIPPED_DUPLICATE
                res2 = await dispatcher._deliver_to_channel(
                    session,
                    channel=ch,
                    event=ev,
                    idempotency_key="run-retry-1",
                    http_client=mock_client,
                )
                assert res2["status"] == "SKIPPED_DUPLICATE"
                assert calls == 3

                # Pre-existing FAILED delivery is allowed to retry and upgrade to SENT!
                failed_row = NotificationDelivery(
                    channel_id=ch.id,
                    event_type="review_draft_ready",
                    idempotency_key=f"{ch.id}:run-failed-before",
                    status="FAILED",
                    http_status=502,
                    error_message="HTTP 502",
                )
                session.add(failed_row)
                await session.flush()

                res3 = await dispatcher._deliver_to_channel(
                    session,
                    channel=ch,
                    event=ev,
                    idempotency_key="run-failed-before",
                    http_client=mock_client,
                )
                assert res3["status"] == "SENT"
                assert calls == 4
        finally:
            await mock_client.aclose()


def test_m3_inline_suppression_unit_and_local_cli_e2e(tmp_path: Path) -> None:
    # 1. Parser unit checks across comment styles
    r1 = parse_inline_suppression_line("fmt.Println(x) // deepreviewer-ignore: no-fmt-println -- CLI stdout")
    assert r1 is not None and r1[0] == frozenset({"NO-FMT-PRINTLN"}) and r1[1] == "CLI stdout"

    r2 = parse_inline_suppression_line("# deepreviewer-ignore")
    assert r2 is not None and r2[0] == frozenset()

    r3 = parse_inline_suppression_line("/* deepreviewer-ignore: check-no-console-log */")
    assert r3 is not None and r3[0] == frozenset({"CHECK-NO-CONSOLE-LOG"})

    # 2. Security floor: SEC-* and forbidden_file can NEVER be suppressed even with blanket ignore
    diff_text = """diff --git a/app.py b/app.py
index 1111111..2222222 100644
--- a/app.py
+++ b/app.py
@@ -1,2 +1,7 @@
 def run():
+    # deepreviewer-ignore: no-debug-print
+    print("ok")
+    debug()  # deepreviewer-ignore
+    secret = "AKIA1234567890ABCDEF"  # deepreviewer-ignore
+    key_path = "prod.pem"  # deepreviewer-ignore
     return True
"""
    suppressions = extract_inline_suppressions(parse_unified_diff(diff_text))
    candidates = [
        StaticFinding(
            rule_id="CHECK-NO-DEBUG-PRINT",
            severity="P1",
            category="policy_check",
            title="Avoid debug print",
            message="Use logger",
            file_path="app.py",
            line=3,
        ),
        StaticFinding(
            rule_id="LLM-STYLE-1",
            severity="P2",
            category="maintainability",
            title="Debug call",
            message="Remove debug()",
            file_path="app.py",
            line=4,
        ),
        StaticFinding(
            rule_id="SEC-AWS-KEY",
            severity="P0",
            category="security",
            title="Hardcoded AWS key",
            message="Revoke key",
            file_path="app.py",
            line=5,
        ),
        StaticFinding(
            rule_id="CHECK-BLOCK-KEYS",
            severity="P0",
            category="forbidden_file",
            title="Forbidden private key file",
            message="Never commit .pem",
            file_path="app.py",
            line=6,
        ),
    ]
    kept, suppressed = filter_suppressed_findings(candidates, suppressions)
    kept_ids = {f.rule_id for f in kept}
    sup_ids = {s["rule_id"] for s in suppressed}
    assert sup_ids == {"CHECK-NO-DEBUG-PRINT", "LLM-STYLE-1"}
    assert kept_ids == {"SEC-AWS-KEY", "CHECK-BLOCK-KEYS"}

    # 3. End-to-end `run_local_review` inside a real Git repo
    repo = tmp_path / "ignore-e2e-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True)
    cfg_dir = repo / ".deepreviewer"
    cfg_dir.mkdir()
    (cfg_dir / "checks.yaml").write_text(
        """version: 1
checks:
  - id: no-fmt-println
    type: added_line_regex
    severity: P0
    paths: ["**/*.go"]
    pattern: "\\\\bfmt\\\\.Println\\\\("
    title: "No fmt.Println"
    message: "Use structured logger"
""",
        encoding="utf-8",
    )
    (repo / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)

    # Add a suppressed fmt.Println line -> should be suppressed (0 findings, exit_code=0)
    (repo / "main.go").write_text(
        'package main\nimport "fmt"\nfunc main() {\n\tfmt.Println("cli") // deepreviewer-ignore: no-fmt-println\n}\n',
        encoding="utf-8",
    )
    res_clean = run_local_review(
        LocalReviewOptions(repo_path=repo, no_llm=True, fail_on="p0", trust_local_config=True)
    )
    assert res_clean.suppressed_count == 1
    assert len(res_clean.findings) == 0
    assert res_clean.exit_code == 0


@pytest.mark.asyncio
async def test_m4_gitlab_solo_60s_onboarding_and_pr_forge_type() -> None:
    _reset_db()
    run_safe_migrate(SA_V112, target_revision="head")

    settings = Settings(
        database_url=SA_V112,
        app_secret_key="test-v112-gl-solo-secret-key-at-least-32-bytes",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)
    setup_tok = "dr_setup_v112_gitlab_token"
    gl_api = "https://gitlab.corp.example/api/v4"

    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        async with db.session() as session:
            inst = await session.get(InstanceConfig, "default")
            assert inst is not None
            inst.deployment_mode = "solo"
            inst.onboarding_completed = False
            inst.setup_token_hash = hash_secret(setup_tok)
            await session.flush()

        transport = httpx.ASGITransport(app=app)
        with respx.mock(assert_all_called=True) as mock_gl:
            mock_gl.get(f"{gl_api}/user").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "id": 4421,
                        "username": "gl-solo-owner",
                        "name": "GitLab Solo Owner",
                        "email": "solo@corp.example",
                    },
                )
            )
            mock_gl.get(f"{gl_api}/projects/corp%2Fpayments/merge_requests").mock(
                return_value=httpx.Response(
                    200,
                    json=[
                        {
                            "iid": 19,
                            "title": "feat: idempotent ledger",
                            "description": "Adds idempotency keys",
                            "state": "opened",
                            "draft": False,
                            "source_branch": "feat/ledger",
                            "target_branch": "main",
                            "sha": "aaabbbccc111",
                            "web_url": "https://gitlab.corp.example/corp/payments/-/merge_requests/19",
                            "author": {"username": "gl-solo-owner"},
                            "labels": [],
                        }
                    ],
                )
            )

            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                init_resp = await client.post(
                    "/api/setup/solo/init",
                    json={
                        "setup_token": setup_tok,
                        "admin_password": "StrongPassword123!",
                        "forge_type": "gitlab",
                        "github_pat": "glpat-valid-v112-secret-token",
                        "forge_api_base_url": gl_api,
                        "llm_provider_preset": "ollama",
                        "llm_api_key": "",
                        "llm_tier": "balanced",
                        "first_repo_full_name": "corp/payments",
                        "default_ui_language": "en-US",
                    },
                )
                assert init_resp.status_code == 200, init_resp.text
                body = init_resp.json()
                assert body["ok"] is True
                assert body["github_login"] == "gl-solo-owner"
                assert body["first_repo"]["forge_type"] == "gitlab"
                assert "dr_session" in init_resp.cookies

                # Verify synced GitLab MR carries `forge_type: "gitlab"` on /api/prs via cookie alone!
                prs_resp = await client.get("/api/prs")
                assert prs_resp.status_code == 200
                prs = prs_resp.json()["prs"]
                assert len(prs) == 1
                assert prs[0]["pr_number"] == 19
                assert prs[0]["forge_type"] == "gitlab"

        async with db.session() as verify_sess:
            repo_row = (
                await verify_sess.execute(
                    select(Repository).where(Repository.full_name == "corp/payments")
                )
            ).scalar_one()
            assert repo_row.forge_type == "gitlab"
            assert repo_row.forge_api_base_url == gl_api
