"""DeepReviewer v1.10 M4 tests: deploy.yml safe migrate, Alembic 0008, GitLab OAuth2 auto-refresh, Prometheus /metrics, and PR/MR ChatOps."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import psycopg
import pytest
import respx
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from deepreviewer_api.routes.webhooks import _CHATOPS_LAST_TRIGGER_TS, parse_chatops_command
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    AuditLog,
    DatabaseManager,
    GitHubCredential,
    PullRequestRecord,
    Repository,
    ReviewRun,
    ReviewStatus,
    User,
    UserRole,
)
from reviewer_core.persistence.safe_migrate import resolve_alembic_ini, run_safe_migrate
from reviewer_core.security import TokenCipher, refresh_gitlab_oauth_token_if_needed
from sqlalchemy import select

from reviewer_core import __version__ as CORE_VERSION

REPO_ROOT = Path(__file__).resolve().parents[1]
PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_V110 = "deepreviewer_v110_ops_test"
SA_V110 = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_V110}"


def _reset_db(name: str = DB_V110) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        conn.execute(f'CREATE DATABASE "{name}"')


def test_version_deploy_workflow_and_chatops_parser() -> None:
    assert tuple(int(p) for p in CORE_VERSION.split(".")) >= (1, 10, 0)
    deploy_yml = (REPO_ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    assert "deepreviewer db-migrate" in deploy_yml
    assert ".venv/bin/alembic upgrade head" not in deploy_yml

    assert parse_chatops_command("/deepreviewer review") == "review"
    assert parse_chatops_command("LGTM\n/dr refresh please") == "refresh"
    assert parse_chatops_command("> /deepreviewer review\nquoted only") is None
    assert parse_chatops_command("```\n/deepreviewer review\n```") is None


def test_alembic_0008_upgrade_and_downgrade_roundtrip() -> None:
    _reset_db()
    res = run_safe_migrate(SA_V110, target_revision="0008_v1_10_gitlab_refresh")
    assert res.current_revision == "0008_v1_10_gitlab_refresh"

    ini_path = resolve_alembic_ini()
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", SA_V110)
    command.downgrade(cfg, "0007_v1_9_sso_identities")

    res_up = run_safe_migrate(SA_V110, target_revision="0008_v1_10_gitlab_refresh")
    assert res_up.previous_revision == "0007_v1_9_sso_identities"
    assert res_up.current_revision == "0008_v1_10_gitlab_refresh"


@pytest.mark.asyncio
async def test_gitlab_oauth2_auto_refresh_rotates_expired_token() -> None:
    cipher = TokenCipher("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
    cred = GitHubCredential(
        user_id="u-gl-rot",
        encrypted_access_token=cipher.encrypt("gho_demo_gl", associated_data="u-gl-rot"),
        encrypted_gitlab_pat_token=cipher.encrypt("old-gl-access", associated_data="gitlab:u-gl-rot"),
        encrypted_gitlab_refresh_token=cipher.encrypt(
            "old-gl-refresh", associated_data="gitlab_refresh:u-gl-rot"
        ),
        gitlab_token_expires_at=datetime.now(UTC) - timedelta(minutes=2),
        gitlab_base_url="https://gitlab.example.com/api/v4",
    )

    with respx.mock(assert_all_called=True) as mock:
        mock.post("https://gitlab.example.com/oauth/token").mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "fresh-gl-access-999",
                    "refresh_token": "fresh-gl-refresh-999",
                    "expires_in": 7200,
                },
            )
        )
        rotated = await refresh_gitlab_oauth_token_if_needed(
            cred=cred,
            user_id="u-gl-rot",
            cipher=cipher,
            gitlab_oauth_base_url="https://gitlab.example.com",
            gitlab_oauth_client_id="cid",
            gitlab_oauth_client_secret="csec",
            gitlab_oauth_redirect_uri="http://localhost:8000/api/auth/gitlab/callback",
        )

    assert rotated == "fresh-gl-access-999"
    assert (
        cipher.decrypt(cred.encrypted_gitlab_pat_token or "", associated_data="gitlab:u-gl-rot")
        == "fresh-gl-access-999"
    )
    assert (
        cipher.decrypt(
            cred.encrypted_gitlab_refresh_token or "", associated_data="gitlab_refresh:u-gl-rot"
        )
        == "fresh-gl-refresh-999"
    )
    assert cred.gitlab_token_expires_at is not None
    assert cred.gitlab_token_expires_at > datetime.now(UTC) + timedelta(minutes=90)


@pytest.mark.asyncio
async def test_prometheus_metrics_and_pr_comment_chatops_e2e() -> None:
    _reset_db()
    run_safe_migrate(SA_V110, target_revision="head")
    _CHATOPS_LAST_TRIGGER_TS.clear()

    gh_secret = "test-gh-wh-secret"
    gl_secret = "test-gl-wh-secret"
    metrics_tok = "prom-scrape-secret-v110"

    settings = Settings(
        database_url=SA_V110,
        app_secret_key="v110-test-secret-key-at-least-32-bytes",
        token_encryption_key="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        sandbox_driver="local_worktree",
        dbos_enabled=False,
        github_webhook_secret=gh_secret,
        metrics_bearer_token=metrics_tok,
    )
    app = create_app(settings=settings)

    async with LifespanManager(app):
        db: DatabaseManager = app.state.container.db
        cipher: TokenCipher = app.state.container.cipher
        async with db.session() as session:
            admin = User(
                id="u-ops-admin",
                github_id=99001,
                github_login="ops-maintainer",
                auth_provider="github",
                role=UserRole.ADMIN.value,
            )
            session.add(admin)
            await session.flush()

            gh_repo = Repository(
                id="repo-gh-chat",
                tenant_id=admin.id,
                owner="acme",
                name="core",
                full_name="acme/core",
                default_branch="main",
                forge_type="github",
                webhook_enabled=True,
                encrypted_webhook_secret=cipher.encrypt(gh_secret, associated_data="repo:acme/core"),
            )
            gl_repo = Repository(
                id="repo-gl-chat",
                tenant_id=admin.id,
                owner="acme",
                name="billing",
                full_name="acme/billing",
                default_branch="main",
                forge_type="gitlab",
                webhook_enabled=True,
                encrypted_webhook_secret=cipher.encrypt(
                    gl_secret, associated_data="repo:acme/billing"
                ),
            )
            session.add_all([gh_repo, gl_repo])
            await session.flush()

            pr_gh = PullRequestRecord(
                id="pr-gh-7",
                repository_id=gh_repo.id,
                pr_number=7,
                title="feat: add retries",
                author_login="pr-author",
                state="open",
                base_branch="main",
                head_branch="feat/retries",
                head_sha="111aaa",
                html_url="https://github.com/acme/core/pull/7",
            )
            pr_gl = PullRequestRecord(
                id="pr-gl-12",
                repository_id=gl_repo.id,
                pr_number=12,
                title="fix: invoice rounding",
                author_login="ops-maintainer",
                state="open",
                base_branch="main",
                head_branch="fix/inv",
                head_sha="222bbb",
                html_url="https://gitlab.com/acme/billing/-/merge_requests/12",
            )
            run_done = ReviewRun(
                tenant_id=admin.id,
                repository_id=gh_repo.id,
                pr_number=7,
                pr_title="feat: add retries",
                pr_author="pr-author",
                status=ReviewStatus.COMPLETED.value,
                merge_verdict="READY_TO_MERGE",
                estimated_cost_usd=0.042,
            )
            session.add_all([pr_gh, pr_gl, run_done])
            await session.flush()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Prometheus `/metrics`: unauthorized rejected with 401; valid Bearer returns 0.0.4 text metrics
            unauth_m = await client.get("/metrics")
            assert unauth_m.status_code == 401

            ok_m = await client.get(
                "/metrics", headers={"Authorization": f"Bearer {metrics_tok}"}
            )
            assert ok_m.status_code == 200
            assert "text/plain" in ok_m.headers["content-type"]
            body = ok_m.text
            assert f'deepreviewer_build_info{{version="{CORE_VERSION}"}} 1' in body
            assert 'deepreviewer_repositories_total{forge_type="github"} 1' in body
            assert 'deepreviewer_repositories_total{forge_type="gitlab"} 1' in body
            assert 'deepreviewer_review_runs_total{status="COMPLETED"} 1' in body
            assert 'deepreviewer_review_verdicts_total{verdict="READY_TO_MERGE"} 1' in body
            assert "deepreviewer_llm_spend_today_usd 0.042000" in body

            # Helper to sign GitHub webhook payload
            def _gh_sig(payload_obj: dict[str, object]) -> tuple[bytes, dict[str, str]]:
                raw = json.dumps(payload_obj).encode("utf-8")
                sig = "sha256=" + hmac.new(gh_secret.encode(), raw, hashlib.sha256).hexdigest()
                return raw, {
                    "X-GitHub-Event": "issue_comment",
                    "X-Hub-Signature-256": sig,
                    "Content-Type": "application/json",
                }

            # 2. Drive-by stranger (`NONE`) MUST be ignored
            raw_stranger, hdrs = _gh_sig(
                {
                    "action": "created",
                    "repository": {"full_name": "acme/core"},
                    "issue": {"number": 7, "pull_request": {}, "user": {"login": "pr-author"}},
                    "comment": {
                        "body": "/deepreviewer review",
                        "author_association": "NONE",
                        "user": {"login": "random-spammer"},
                    },
                    "sender": {"login": "random-spammer", "type": "User"},
                    "_skip_bg_review": True,
                }
            )
            resp_stranger = await client.post("/api/webhooks/github", content=raw_stranger, headers=hdrs)
            assert resp_stranger.status_code == 200
            assert resp_stranger.json()["action"] == "ignored_unauthorized_commenter"

            # 3. Trusted MEMBER triggers `/deepreviewer review` -> accepted (draft_only=True)
            raw_member, hdrs_m = _gh_sig(
                {
                    "action": "created",
                    "repository": {"full_name": "acme/core"},
                    "issue": {"number": 7, "pull_request": {}, "user": {"login": "pr-author"}},
                    "comment": {
                        "body": "/deepreviewer review",
                        "author_association": "MEMBER",
                        "user": {"login": "core-committer"},
                    },
                    "sender": {"login": "core-committer", "type": "User"},
                    "_skip_bg_review": True,
                }
            )
            resp_member = await client.post("/api/webhooks/github", content=raw_member, headers=hdrs_m)
            assert resp_member.status_code == 200
            assert resp_member.json()["action"] == "chatops_review_queued"
            assert resp_member.json()["draft_only"] is True

            # 4. Immediate repeat within 120s hits per-PR cooldown!
            resp_cool = await client.post("/api/webhooks/github", content=raw_member, headers=hdrs_m)
            assert resp_cool.status_code == 200
            assert resp_cool.json()["action"] == "ignored_cooldown"

            # 5. GitLab Note Hook `/dr refresh` by authorized maintainer succeeds
            gl_resp = await client.post(
                "/api/webhooks/gitlab",
                headers={"X-Gitlab-Event": "Note Hook", "X-Gitlab-Token": gl_secret},
                json={
                    "object_kind": "note",
                    "project": {"path_with_namespace": "acme/billing"},
                    "user": {"username": "ops-maintainer"},
                    "object_attributes": {
                        "noteable_type": "MergeRequest",
                        "note": "/dr refresh",
                    },
                    "merge_request": {"iid": 12, "author_username": "ops-maintainer"},
                    "_skip_bg_review": True,
                },
            )
            assert gl_resp.status_code == 200
            assert gl_resp.json()["action"] == "chatops_refresh_queued"

        # 6. Verify both accepted ChatOps commands are recorded in AuditLog
        async with db.session() as session:
            audits = list(
                (
                    await session.execute(
                        select(AuditLog).where(AuditLog.action == "webhook.chatops")
                    )
                )
                .scalars()
                .all()
            )
            assert len(audits) == 2
