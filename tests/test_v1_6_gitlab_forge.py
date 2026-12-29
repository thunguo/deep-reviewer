"""v1.6 Milestone 2 tests: GitLab Zero-Trust NoMergeGuardTransport, GitLabForgeProvider MR loop, and GitLab webhook."""

from __future__ import annotations

import base64
import json

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.config import Settings
from reviewer_core.forge import (
    GitLabForgeProvider,
    build_forge_provider,
    derive_gitlab_web_base,
    encode_gitlab_project,
    normalize_gitlab_api_base,
)
from reviewer_core.github_gateway.no_merge_transport import (
    MergeOperationForbiddenError,
    NoMergeGuardTransport,
)
from reviewer_core.persistence import DatabaseManager, Repository, User, UserRole
from reviewer_core.sandbox.git_worktree import build_ephemeral_git_auth_args
from reviewer_core.security import TokenCipher

PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_GL = "deepreviewer_v16_gitlab_test"
SA_GL = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_GL}"


def _reset_db(name: str = DB_GL) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f"DROP DATABASE IF EXISTS {name}")
        conn.execute(f"CREATE DATABASE {name}")


def test_gitlab_helpers_and_ephemeral_oauth2_git_auth() -> None:
    assert normalize_gitlab_api_base(None) == "https://gitlab.com/api/v4"
    assert normalize_gitlab_api_base("https://gitlab.corp.internal/") == "https://gitlab.corp.internal/api/v4"
    assert derive_gitlab_web_base("https://gitlab.corp.internal/api/v4") == "https://gitlab.corp.internal"
    assert encode_gitlab_project("org/subteam", "payments") == "org%2Fsubteam%2Fpayments"

    args = build_ephemeral_git_auth_args(
        "https://gitlab.corp.internal/org/subteam/payments.git",
        "glpat-secret-123",
        forge_type="gitlab",
    )
    assert len(args) == 2
    encoded = args[1].split("basic ", 1)[1]
    assert base64.b64decode(encoded).decode() == "oauth2:glpat-secret-123"

    prov = build_forge_provider("gitlab", "glpat-xyz", api_base_url="https://gitlab.corp.internal")
    assert isinstance(prov, GitLabForgeProvider)


@pytest.mark.asyncio
async def test_no_merge_guard_blocks_gitlab_merge_and_protected_commits() -> None:
    guard = NoMergeGuardTransport(wrapped=httpx.MockTransport(lambda req: httpx.Response(200)))
    async with httpx.AsyncClient(base_url="https://gitlab.corp.internal", transport=guard) as client:
        with pytest.raises(MergeOperationForbiddenError):
            await client.put("/api/v4/projects/acme%2Fcore/merge_requests/42/merge")

        with pytest.raises(MergeOperationForbiddenError):
            await client.post(
                "/api/v4/projects/acme%2Fcore/repository/commits",
                json={"branch": "main", "commit_message": "sneaky push"},
            )

        with pytest.raises(MergeOperationForbiddenError):
            await client.post(
                "/api/graphql",
                json={"query": "mutation { mergeRequestAccept(input: {projectPath: \"acme/core\"}) { errors } }"},
            )


@pytest.mark.asyncio
async def test_gitlab_provider_full_mr_sync_diff_ci_and_422_folded_publish() -> None:
    posted_notes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii", errors="ignore").split("?", 1)[0]
        if path == "/api/v4/user":
            return httpx.Response(200, json={"id": 77, "username": "gl-alice", "name": "Alice"})
        if path == "/api/v4/projects/org%2Fsub%2Fsvc":
            return httpx.Response(
                200,
                json={"permissions": {"project_access": {"access_level": 40}, "group_access": None}},
            )
        if path == "/api/v4/projects/org%2Fsub%2Fsvc/merge_requests":
            return httpx.Response(
                200,
                json=[
                    {
                        "iid": 15,
                        "title": "feat: add idempotent webhook handler",
                        "description": "Prevents duplicate delivery.",
                        "state": "opened",
                        "draft": False,
                        "has_conflicts": False,
                        "web_url": "https://gitlab.corp.internal/org/sub/svc/-/merge_requests/15",
                        "source_branch": "feat/webhook",
                        "target_branch": "main",
                        "sha": "head9999",
                        "diff_refs": {"base_sha": "base1111", "start_sha": "base1111", "head_sha": "head9999"},
                        "author": {"username": "dev-bob", "avatar_url": ""},
                        "head_pipeline": {"status": "success"},
                        "labels": ["backend"],
                    }
                ],
            )
        if path == "/api/v4/projects/org%2Fsub%2Fsvc/merge_requests/15":
            return httpx.Response(
                200,
                json={
                    "iid": 15,
                    "diff_refs": {"base_sha": "base1111", "start_sha": "base1111", "head_sha": "head9999"},
                },
            )
        if path == "/api/v4/projects/org%2Fsub%2Fsvc/merge_requests/15/diffs":
            return httpx.Response(
                200,
                json=[
                    {
                        "old_path": "app/main.py",
                        "new_path": "app/main.py",
                        "diff": "@@ -1,2 +1,3 @@\n def ok():\n+    return 1\n     pass",
                    }
                ],
            )
        if path == "/api/v4/projects/org%2Fsub%2Fsvc/pipelines":
            return httpx.Response(200, json=[{"id": 501, "status": "failed"}])
        if path == "/api/v4/projects/org%2Fsub%2Fsvc/pipelines/501/jobs":
            return httpx.Response(
                200,
                json=[
                    {"name": "unit-tests", "status": "success", "web_url": "https://gl/j/1"},
                    {"name": "lint", "status": "failed", "web_url": "https://gl/j/2"},
                ],
            )
        if path == "/api/v4/projects/org%2Fsub%2Fsvc/merge_requests/15/discussions":
            # Simulate shifted diff line 400 -> must fold cleanly into summary note
            return httpx.Response(400, json={"message": "line_code invalid"})
        if path == "/api/v4/projects/org%2Fsub%2Fsvc/merge_requests/15/notes":
            body = json.loads(request.content.decode())["body"]
            posted_notes.append(body)
            return httpx.Response(201, json={"id": 888, "body": body})
        if path == "/api/v4/projects/org%2Fsub%2Fsvc/merge_requests/15/approve":
            return httpx.Response(201, json={"id": 15, "approved": True})
        return httpx.Response(404, json={"path": path})

    mock_transport = httpx.MockTransport(handler)
    async with GitLabForgeProvider(
        "glpat-test-token",
        api_base_url="https://gitlab.corp.internal",
        transport=mock_transport,
    ) as gl:
        me = await gl.get_authenticated_user()
        assert me["login"] == "gl-alice"

        perm = await gl.get_repo_permission("org/sub", "svc")
        assert perm == "maintain"

        mrs = await gl.list_open_pulls("org/sub", "svc")
        assert len(mrs) == 1
        assert mrs[0].number == 15
        assert mrs[0].ci_status_hint == "success"

        diff = await gl.get_pull_diff("org/sub", "svc", 15)
        assert "diff --git a/app/main.py b/app/main.py" in diff
        assert "+    return 1" in diff

        ci = await gl.get_ci_summary("org/sub", "svc", "head9999")
        assert ci["overall"] == "failure"
        assert ci["passed_count"] == 1
        assert ci["failing_count"] == 1

        pub = await gl.publish_review(
            "org/sub",
            "svc",
            15,
            body="Summary review",
            comments=[{"path": "app/main.py", "line": 99, "body": "Watch out for edge case"}],
            commit_id="head9999",
        )
        assert pub["id"] == 888
        assert pub["fallback_folded_inline"] is True
        assert "Watch out for edge case" in posted_notes[0]

        app_res = await gl.approve_merge_request("org/sub", "svc", 15)
        assert app_res["approved"] is True

        # Human-only merge uses separate transport outside AI guard
        merge_res = await gl.human_merge_merge_request(
            "org/sub",
            "svc",
            15,
            squash=True,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"merge_commit_sha": "deadbeef1234"})
            ),
        )
        assert merge_res["merge_commit_sha"] == "deadbeef1234"


@pytest.mark.asyncio
async def test_gitlab_webhook_token_verification_and_mr_sync() -> None:
    _reset_db()
    settings = Settings(
        database_url=SA_GL,
        enable_dbos=False,
        sandbox_driver="local_worktree",
    )
    cipher = TokenCipher(settings.token_encryption_key)
    db = DatabaseManager(SA_GL)
    await db.create_tables()
    async with db.session() as s:
        u = User(github_id=77001, github_login="gl-owner", role=UserRole.ADMIN.value)
        s.add(u)
        await s.flush()
        repo = Repository(
            tenant_id=u.id,
            owner="acme/platform",
            name="billing",
            full_name="acme/platform/billing",
            default_branch="main",
            forge_type="gitlab",
            forge_api_base_url="https://gitlab.corp.internal/api/v4",
            webhook_enabled=True,
            encrypted_webhook_secret=cipher.encrypt(
                "gl-hook-secret-xyz", associated_data="repo:acme/platform/billing"
            ),
            auto_review_enabled=True,
        )
        s.add(repo)
    await db.close()

    app = create_app(settings=settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            payload = {
                "object_kind": "merge_request",
                "user": {"username": "dev-carol"},
                "project": {"path_with_namespace": "acme/platform/billing"},
                "object_attributes": {
                    "iid": 23,
                    "action": "open",
                    "state": "opened",
                    "title": "fix: reconcile invoice totals",
                    "description": "Fixes rounding bug.",
                    "source_branch": "fix/rounding",
                    "target_branch": "main",
                    "last_commit": {"id": "abcdef123456"},
                    "draft": False,
                },
                "_skip_bg_review": True,
            }
            bad = await client.post(
                "/api/webhooks/gitlab",
                json=payload,
                headers={"X-Gitlab-Event": "Merge Request Hook", "X-Gitlab-Token": "wrong"},
            )
            assert bad.status_code == 401

            ok = await client.post(
                "/api/webhooks/gitlab",
                json=payload,
                headers={
                    "X-Gitlab-Event": "Merge Request Hook",
                    "X-Gitlab-Token": "gl-hook-secret-xyz",
                },
            )
            assert ok.status_code == 200
            body = ok.json()
            assert body["ok"] is True
            assert body["action"] == "mr_synced"
            assert body["pr_number"] == 23
