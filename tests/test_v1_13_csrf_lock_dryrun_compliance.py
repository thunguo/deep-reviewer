"""DeepReviewer v1.13.0 tests: Cookie CSRF origin defense, single-flight per-PR lock, checks.yaml dry-run sandbox, AuditLog CSV/JSONL export, GitLab sync-permissions, and Analytics CANCELLED."""

from __future__ import annotations

import csv
import io
import json

import httpx
import psycopg
import pytest
import respx
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    DatabaseManager,
    GitHubCredential,
    PullRequestRecord,
    Repository,
    ReviewRun,
    ReviewStatus,
    User,
    UserRole,
    record_audit_event,
)
from reviewer_core.persistence.safe_migrate import run_safe_migrate
from reviewer_core.security import create_session_token

from reviewer_core import __version__ as CORE_VERSION

PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_V113 = "deepreviewer_v113_test"
SA_V113 = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_V113}"


def _reset_db(name: str = DB_V113) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')


def test_version_is_at_least_1_13() -> None:
    assert tuple(int(p) for p in CORE_VERSION.split(".")) >= (1, 13, 0)


@pytest.mark.asyncio
async def test_m1_cookie_csrf_origin_defense_and_single_flight_pr_lock() -> None:
    _reset_db()
    run_safe_migrate(SA_V113, target_revision="head")

    settings = Settings(
        database_url=SA_V113,
        app_secret_key="test-v113-csrf-secret-key-at-least-32-bytes",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        web_base_url="https://review.example.com",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)

    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        async with db.session() as session:
            admin = User(
                id="u-v113-1",
                github_id=913001,
                github_login="csrf-admin",
                role=UserRole.ADMIN.value,
            )
            session.add(admin)
            await session.flush()

            repo = Repository(
                id="repo-v113-1",
                tenant_id="u-v113-1",
                owner="acme",
                name="core",
                full_name="acme/core",
                forge_type="github",
                is_community_shared=True,
            )
            session.add(repo)
            await session.flush()

            pr = PullRequestRecord(
                id="pr-v113-lock",
                repository_id="repo-v113-1",
                pr_number=55,
                title="Concurrency test",
                author_login="csrf-admin",
                state="open",
                base_branch="main",
                head_branch="feat/lock",
                head_sha="1234567890ab",
                html_url="https://github.com/acme/core/pull/55",
            )
            active_run = ReviewRun(
                id="run-v113-active",
                tenant_id="u-v113-1",
                repository_id="repo-v113-1",
                pr_number=55,
                pr_title="Concurrency test",
                pr_author="csrf-admin",
                triggered_by_login="csrf-admin",
                base_branch="main",
                head_sha="1234567890ab",
                status=ReviewStatus.RUNNING.value,
            )
            session.add_all([pr, active_run])
            await session.flush()

        jwt_tok = create_session_token(
            user_id="u-v113-1",
            github_login="csrf-admin",
            secret_key=settings.app_secret_key,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="https://review.example.com",
            cookies={"dr_session": jwt_tok},
        ) as cookie_client:
            # 1. Cross-site Origin on cookie mutation -> 403
            r_bad_origin = await cookie_client.post(
                "/api/auth/logout",
                headers={"Origin": "https://evil.attacker.com"},
            )
            assert r_bad_origin.status_code == 403

            # 2. Cross-site Referer on cookie mutation -> 403
            r_bad_ref = await cookie_client.post(
                "/api/auth/logout",
                headers={"Referer": "https://evil.attacker.com/form.html"},
            )
            assert r_bad_ref.status_code == 403

            # 3. Sec-Fetch-Site: cross-site -> 403
            r_bad_sfs = await cookie_client.post(
                "/api/auth/logout",
                headers={"Sec-Fetch-Site": "cross-site"},
            )
            assert r_bad_sfs.status_code == 403

            # 4. Matching Origin -> 200 OK
            r_ok_origin = await cookie_client.post(
                "/api/auth/logout",
                headers={"Origin": "https://review.example.com"},
            )
            assert r_ok_origin.status_code == 200

        # 5. Bearer-authenticated request with arbitrary Origin is exempt from cookie CSRF guard
        async with httpx.AsyncClient(
            transport=transport, base_url="https://review.example.com"
        ) as bearer_client:
            # Duplicate review on PR with active RUNNING run returns 409 Conflict
            dup = await bearer_client.post(
                "/api/prs/pr-v113-lock/review?run_async=true",
                headers={
                    "Authorization": f"Bearer {jwt_tok}",
                    "Origin": "https://cli-client.local",
                },
            )
            assert dup.status_code == 409


@pytest.mark.asyncio
async def test_m2_checks_yaml_dry_run_sandbox_pr_and_diff() -> None:
    _reset_db()
    run_safe_migrate(SA_V113, target_revision="head")

    settings = Settings(
        database_url=SA_V113,
        app_secret_key="test-v113-dryrun-secret-key-at-least-32-bytes",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)

    sample_diff = """diff --git a/pkg/order.go b/pkg/order.go
index 1111111..2222222 100644
--- a/pkg/order.go
+++ b/pkg/order.go
@@ -1,2 +1,5 @@
 package pkg
+import "fmt"
+func Run() {
+\tfmt.Println("bad debug")
+\tfmt.Println("ignored debug") // deepreviewer-ignore: no-fmt-println
+}
"""
    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        async with db.session() as session:
            admin = User(
                id="u-v113-dr",
                github_id=913101,
                github_login="dr-admin",
                role=UserRole.ADMIN.value,
            )
            session.add(admin)
            await session.flush()

            repo = Repository(
                id="repo-v113-dr",
                tenant_id="u-v113-dr",
                owner="acme",
                name="svc",
                full_name="acme/svc",
                forge_type="github",
                is_community_shared=True,
            )
            session.add(repo)
            await session.flush()

            pr = PullRequestRecord(
                id="pr-v113-dr-1",
                repository_id="repo-v113-dr",
                pr_number=88,
                title="Add order runner",
                author_login="dr-admin",
                state="open",
                base_branch="main",
                head_branch="feat/order",
                raw_diff_cache=sample_diff,
            )
            session.add(pr)
            await session.flush()

        jwt_tok = create_session_token(
            user_id="u-v113-dr",
            github_login="dr-admin",
            secret_key=settings.app_secret_key,
        )
        checks_yaml = """version: 1
checks:
  - id: no-fmt-println
    type: added_line_regex
    severity: P1
    paths: ["**/*.go"]
    pattern: "\\\\bfmt\\\\.Println\\\\("
    title: "Avoid fmt.Println"
    message: "Use structured logger"
"""
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Invalid YAML returns valid_yaml=False inline without 500
            bad_resp = await client.post(
                "/api/repos/repo-v113-dr/checks/dry-run",
                headers={"Authorization": f"Bearer {jwt_tok}"},
                json={"checks_yaml": "version: 1\nchecks: [broken", "diff_text": sample_diff},
            )
            assert bad_resp.status_code == 200
            assert bad_resp.json()["valid_yaml"] is False
            assert bad_resp.json()["validation_error"]

            # 2. Dry-run against synced PR evaluates cached diff + deepreviewer-ignore
            pr_resp = await client.post(
                "/api/repos/repo-v113-dr/checks/dry-run",
                headers={"Authorization": f"Bearer {jwt_tok}"},
                json={"checks_yaml": checks_yaml, "pr_id": "pr-v113-dr-1"},
            )
            assert pr_resp.status_code == 200
            pr_data = pr_resp.json()
            assert pr_data["ok"] is True
            assert pr_data["valid_yaml"] is True
            assert pr_data["files_scanned"] == 1
            assert len(pr_data["findings"]) == 1
            assert pr_data["findings"][0]["rule_id"] == "CHECK-NO-FMT-PRINTLN"
            assert pr_data["suppressed_count"] == 1
            assert "#88" in pr_data["source_label"]


@pytest.mark.asyncio
async def test_m3_audit_export_multi_forge_sync_permissions_and_analytics_cancelled() -> None:
    _reset_db()
    run_safe_migrate(SA_V113, target_revision="head")

    settings = Settings(
        database_url=SA_V113,
        app_secret_key="test-v113-ops-secret-key-at-least-32-bytes",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
    )
    app = create_app(settings=settings)
    gl_api = "https://gitlab.corp.example/api/v4"

    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        cipher = app.state.container.cipher
        async with db.session() as session:
            admin = User(
                id="u-v113-adm",
                github_id=913201,
                github_login="ops-admin",
                role=UserRole.ADMIN.value,
            )
            member = User(
                id="u-v113-mem",
                github_id=913202,
                github_login="multi-dev",
                role=UserRole.CONTRIBUTOR.value,
            )
            session.add_all([admin, member])
            await session.flush()

            cred = GitHubCredential(
                user_id="u-v113-mem",
                encrypted_access_token=cipher.encrypt("gho_real_v113", associated_data="u-v113-mem"),
                encrypted_gitlab_pat_token=cipher.encrypt(
                    "glpat-real-v113", associated_data="gitlab:u-v113-mem"
                ),
                gitlab_base_url=gl_api,
            )
            gh_repo = Repository(
                id="repo-v113-gh",
                tenant_id="u-v113-adm",
                owner="acme",
                name="gh-app",
                full_name="acme/gh-app",
                forge_type="github",
                is_community_shared=True,
            )
            gl_repo = Repository(
                id="repo-v113-gl",
                tenant_id="u-v113-adm",
                owner="corp",
                name="gl-pay",
                full_name="corp/gl-pay",
                forge_type="gitlab",
                forge_api_base_url=gl_api,
                is_community_shared=True,
            )
            session.add_all([cred, gh_repo, gl_repo])
            await session.flush()

            # Seed audit logs including a formula-injection payload in summary!
            await record_audit_event(
                session,
                action="REPO_ADDED",
                actor=admin,
                resource_type="repository",
                resource_id="corp/gl-pay",
                summary="=CMD|' /C calc'!A0 added repo",
            )
            await record_audit_event(
                session,
                action="review.cancelled",
                actor=admin,
                resource_type="review_run",
                resource_id="run-x",
                summary="Cancelled review run",
            )

            # Seed 1 COMPLETED + 1 CANCELLED run for analytics verification
            session.add_all(
                [
                    ReviewRun(
                        tenant_id="u-v113-adm",
                        repository_id="repo-v113-gh",
                        pr_number=1,
                        pr_title="Done",
                        pr_author="ops-admin",
                        status=ReviewStatus.COMPLETED.value,
                    ),
                    ReviewRun(
                        tenant_id="u-v113-adm",
                        repository_id="repo-v113-gh",
                        pr_number=2,
                        pr_title="Aborted",
                        pr_author="ops-admin",
                        status=ReviewStatus.CANCELLED.value,
                    ),
                ]
            )
            await session.flush()

        jwt_tok = create_session_token(
            user_id="u-v113-adm",
            github_login="ops-admin",
            secret_key=settings.app_secret_key,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. CSV export neutralizes spreadsheet formula injection
            csv_resp = await client.get(
                "/api/admin/audit-logs/export?format=csv",
                headers={"Authorization": f"Bearer {jwt_tok}"},
            )
            assert csv_resp.status_code == 200
            assert "text/csv" in csv_resp.headers["content-type"]
            assert "deepreviewer-audit-logs.csv" in csv_resp.headers["content-disposition"]
            rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
            repo_row = next(r for r in rows if r["action"] == "REPO_ADDED")
            assert repo_row["summary"].startswith("'=CMD")

            # 2. JSONL export with action filter
            jsonl_resp = await client.get(
                "/api/admin/audit-logs/export?format=jsonl&action=review.cancelled",
                headers={"Authorization": f"Bearer {jwt_tok}"},
            )
            assert jsonl_resp.status_code == 200
            lines = [json.loads(line) for line in jsonl_resp.text.strip().splitlines()]
            assert len(lines) == 1
            assert lines[0]["action"] == "review.cancelled"

            # 3. Multi-forge sync-permissions queries BOTH GitHub & GitLab and auto-promotes maintainer!
            with respx.mock(assert_all_called=True) as mock_forges:
                mock_forges.get("https://api.github.com/repos/acme/gh-app").mock(
                    return_value=httpx.Response(
                        200, json={"permissions": {"admin": False, "maintain": False, "push": False, "pull": True}}
                    )
                )
                mock_forges.get(f"{gl_api}/projects/corp%2Fgl-pay").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "permissions": {
                                "project_access": {"access_level": 40},
                                "group_access": None,
                            }
                        },
                    )
                )
                sync_resp = await client.post(
                    "/api/admin/users/u-v113-mem/sync-permissions",
                    headers={"Authorization": f"Bearer {jwt_tok}"},
                )
            assert sync_resp.status_code == 200
            sync_data = sync_resp.json()
            assert sync_data["source"] == "multi_forge_live"
            assert sync_data["user"]["github_repo_permissions"]["acme/gh-app"] == "read"
            assert sync_data["user"]["github_repo_permissions"]["corp/gl-pay"] == "maintain"
            assert sync_data["user"]["role"] == "maintainer"

            # 4. Analytics summary counts cancelled_reviews accurately
            an_resp = await client.get(
                "/api/analytics/summary",
                headers={"Authorization": f"Bearer {jwt_tok}"},
            )
            assert an_resp.status_code == 200
            an = an_resp.json()
            assert an["total_reviews"] == 2
            assert an["completed_reviews"] == 1
            assert an["cancelled_reviews"] == 1
