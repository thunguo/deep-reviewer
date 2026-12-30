"""DeepReviewer v1.7 M1 tests: 100% GitLab E2E parity + safe_migrate entrypoint closure."""

from __future__ import annotations

import base64
import subprocess
from pathlib import Path

import httpx
import psycopg
import pytest
import respx
from deepreviewer_worker.workflows import PatrolService, StaggeredPRMergePoller
from reviewer_core.agent.auto_reviewer import resolve_best_repo_github_token
from reviewer_core.forge.dispatch import (
    fetch_forge_pull_full_context,
    resolve_repo_api_base,
    resolve_repo_web_base,
)
from reviewer_core.forge.github import is_live_forge_pr_url
from reviewer_core.forge.gitlab import GitLabForgeProvider
from reviewer_core.persistence.database import DatabaseManager
from reviewer_core.persistence.models import (
    GitHubCredential,
    PullRequestRecord,
    Repository,
    User,
    Workspace,
    WorkspaceStatus,
)
from reviewer_core.sandbox.git_worktree import (
    GitMirrorWorktreeManager,
    build_ephemeral_git_auth_args,
)
from reviewer_core.sandbox.lifecycle import WorkspaceLifecycleService
from reviewer_core.sandbox.runtime import LocalWorktreeRuntime
from reviewer_core.security.crypto import TokenCipher

from pack_sdk import PackRegistry
from reviewer_core import __version__ as CORE_VERSION

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_version_and_entrypoints_use_safe_migrate() -> None:
    assert tuple(int(p) for p in CORE_VERSION.split(".")) >= (1, 7, 0)
    entrypoint = (REPO_ROOT / "infra" / "entrypoint-api.sh").read_text(encoding="utf-8")
    deploy = (REPO_ROOT / "infra" / "deploy.sh").read_text(encoding="utf-8")
    assert ("deepreviewer db-migrate" in entrypoint) or ("scripts/safe_migrate.py" in entrypoint)
    assert "alembic upgrade head" not in entrypoint
    assert "scripts/safe_migrate.py" in deploy
    assert "alembic upgrade head" not in deploy


def test_is_live_forge_pr_url_recognizes_gitlab_and_self_hosted() -> None:
    assert is_live_forge_pr_url(
        "https://gitlab.com/acme/platform/core/-/merge_requests/42",
        api_base_url="https://gitlab.com/api/v4",
        forge_type="gitlab",
    )
    assert is_live_forge_pr_url(
        "https://git.corp.internal/acme/core/-/merge_requests/7",
        api_base_url="https://git.corp.internal/api/v4",
        forge_type="gitlab",
    )
    assert not is_live_forge_pr_url("", forge_type="gitlab")


def test_gitlab_worktree_fetches_merge_request_ref_and_oauth2_auth(tmp_path: Path) -> None:
    # Verify auth header format for GitLab HTTPS clone
    gl_args = build_ephemeral_git_auth_args(
        "https://gitlab.com/acme/core.git", "glpat-secret-123", forge_type="gitlab"
    )
    expected_b64 = base64.b64encode(b"oauth2:glpat-secret-123").decode("ascii")
    assert gl_args == ["-c", f"http.extraHeader=AUTHORIZATION: basic {expected_b64}"]

    # Create a real local git repository with a GitLab-style refs/merge-requests/17/head ref
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True)
    subprocess.run(["git", "clone", str(origin), str(work)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=work, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=work, check=True)
    (work / "README.md").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=work, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=work, check=True)
    subprocess.run(["git", "branch", "-M", "main"], cwd=work, check=True)
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=work, check=True, capture_output=True)

    # Create MR commit and push strictly to refs/merge-requests/17/head
    subprocess.run(["git", "checkout", "-b", "feat/gitlab-mr"], cwd=work, check=True, capture_output=True)
    (work / "hello.py").write_text("print('from gitlab mr')\n", encoding="utf-8")
    subprocess.run(["git", "add", "hello.py"], cwd=work, check=True)
    subprocess.run(["git", "commit", "-m", "feat: mr 17"], cwd=work, check=True)
    mr_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work, check=True, capture_output=True, text=True
    ).stdout.strip()
    subprocess.run(
        ["git", "push", "origin", "HEAD:refs/merge-requests/17/head"],
        cwd=work,
        check=True,
        capture_output=True,
    )

    mgr = GitMirrorWorktreeManager(
        mirror_root=tmp_path / "mirrors",
        workspace_root=tmp_path / "workspaces",
    )
    res = mgr.prepare_pr_worktree(
        workspace_id="ws-gl-17",
        repo_full_name="acme/core",
        repo_url=str(origin),
        base_branch="main",
        pr_number=17,
        forge_type="gitlab",
    )
    assert res.head_sha == mr_sha
    assert not res.has_conflict
    assert "from gitlab mr" in res.diff_against_base
    assert (res.worktree_path / "hello.py").exists()


PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_GL = "deepreviewer_v17_gl_test"
SA_GL = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_GL}"


def _reset_gl_db() -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (DB_GL,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{DB_GL}"')
        conn.execute(f'CREATE DATABASE "{DB_GL}"')


@pytest.mark.asyncio
async def test_gitlab_token_resolver_context_patrol_and_merge_poller(tmp_path: Path) -> None:
    _reset_gl_db()
    db = DatabaseManager(SA_GL)
    await db.create_tables()
    cipher = TokenCipher("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")

    try:
        async with db.session() as session:
            user = User(
                id="u-gl-1",
                github_id=100100,
                github_login="gitlab-owner",
                role="admin",
            )
            session.add(user)
            await session.flush()
            cred = GitHubCredential(
                user_id=user.id,
                encrypted_access_token=cipher.encrypt("gho_demo_placeholder", associated_data=user.id),
                encrypted_gitlab_pat_token=cipher.encrypt(
                    "glpat-live-token-xyz", associated_data=f"gitlab:{user.id}"
                ),
                gitlab_base_url="https://gitlab.example.com/api/v4",
                gitlab_username="gitlab-owner",
            )
            session.add(cred)
            repo = Repository(
                id="repo-gl-1",
                tenant_id=user.id,
                owner="acme/platform",
                name="core",
                full_name="acme/platform/core",
                default_branch="main",
                forge_type="gitlab",
                forge_api_base_url="https://gitlab.example.com/api/v4",
                patrol_enabled=True,
            )
            session.add(repo)
            await session.flush()
            pr_rec = PullRequestRecord(
                id="pr-gl-9",
                repository_id=repo.id,
                pr_number=9,
                title="feat: gitlab pipeline support",
                author_login="alice",
                state="open",
                base_branch="main",
                head_branch="feat/gl",
                head_sha="abc123def",
                html_url="https://gitlab.example.com/acme/platform/core/-/merge_requests/9",
            )
            session.add(pr_rec)
            ws = Workspace(
                id="ws-gl-9",
                tenant_id=user.id,
                repository_id=repo.id,
                pr_number=9,
                base_branch="main",
                status=WorkspaceStatus.SUSPENDED.value,
                driver="local_process",
            )
            session.add(ws)
            await session.flush()

            resolved_tok = await resolve_best_repo_github_token(session, cipher, repo)
            assert resolved_tok == "glpat-live-token-xyz"
            assert resolve_repo_api_base(repo) == "https://gitlab.example.com/api/v4"
            assert resolve_repo_web_base(repo) == "https://gitlab.example.com"

            with respx.mock(assert_all_called=False) as mock:
                enc_proj = "acme%2Fplatform%2Fcore"
                base = "https://gitlab.example.com/api/v4"
                mock.get(f"{base}/projects/{enc_proj}/merge_requests/9").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "iid": 9,
                            "title": "feat: gitlab pipeline support",
                            "description": "body",
                            "state": "opened",
                            "draft": False,
                            "web_url": pr_rec.html_url,
                            "target_branch": "main",
                            "source_branch": "feat/gl",
                            "sha": "abc123def",
                            "has_conflicts": False,
                            "detailed_merge_status": "mergeable",
                            "author": {"username": "alice"},
                            "diff_refs": {"base_sha": "base111", "head_sha": "abc123def"},
                        },
                    )
                )
                mock.get(f"{base}/projects/{enc_proj}/pipelines").mock(
                    return_value=httpx.Response(
                        200, json=[{"id": 55, "status": "success", "web_url": "https://gitlab.example.com/p/55"}]
                    )
                )
                mock.get(f"{base}/projects/{enc_proj}/pipelines/55/jobs").mock(
                    return_value=httpx.Response(
                        200, json=[{"name": "unit-tests", "status": "success", "web_url": "https://gitlab.example.com/j/1"}]
                    )
                )
                mock.get(f"{base}/projects/{enc_proj}/merge_requests/9/diffs").mock(
                    return_value=httpx.Response(
                        200,
                        json=[
                            {
                                "old_path": "app.py",
                                "new_path": "app.py",
                                "diff": "@@ -1,1 +1,2 @@\n x = 1\n+y = 2\n",
                            }
                        ],
                    )
                )
                mock.get(f"{base}/projects/{enc_proj}/merge_requests").mock(
                    return_value=httpx.Response(
                        200,
                        json=[
                            {
                                "iid": 9,
                                "title": "WIP: gitlab pipeline support",
                                "description": "",
                                "state": "opened",
                                "draft": True,
                                "web_url": pr_rec.html_url,
                                "target_branch": "main",
                                "source_branch": "feat/gl",
                                "sha": "abc123def",
                                "has_conflicts": True,
                                "detailed_merge_status": "conflict",
                                "author": {"username": "alice"},
                            }
                        ],
                    )
                )

                # 1. Full context dispatch
                snap, ci_sum, tl, diff_txt = await fetch_forge_pull_full_context(
                    repo, 9, access_token=resolved_tok, include_diff=True
                )
                assert snap.number == 9
                assert ci_sum["overall"] == "success"
                assert tl["merge_gate"]["forge_type"] == "gitlab"
                assert "+y = 2" in diff_txt

                # 2. PatrolService dispatch with GitLabForgeProvider
                patrol = PatrolService(
                    pack_registry=PackRegistry(REPO_ROOT / "packs"),
                    cipher=cipher,
                )
                async with GitLabForgeProvider(
                    resolved_tok, api_base_url=repo.forge_api_base_url
                ) as gl:
                    report = await patrol.run_patrol_for_repo(
                        session, repository=repo, github_gateway=gl
                    )
                assert report.total_open_prs == 1
                assert report.conflicted_prs_count == 1

            # 3. Merge poller destroys GitLab workspace when MR transitions to merged
            with respx.mock(assert_all_called=False) as mock:
                enc_proj = "acme%2Fplatform%2Fcore"
                base = "https://gitlab.example.com/api/v4"
                mock.get(f"{base}/projects/{enc_proj}/merge_requests/9").mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "iid": 9,
                            "title": "feat: gitlab pipeline support",
                            "state": "merged",
                            "merged_at": "2026-12-30T10:00:00Z",
                            "merged_by": {"username": "maintainer1"},
                            "target_branch": "main",
                            "source_branch": "feat/gl",
                            "sha": "abc123def",
                            "author": {"username": "alice"},
                        },
                    )
                )
                lifecycle = WorkspaceLifecycleService(
                    git_manager=GitMirrorWorktreeManager(
                        mirror_root=tmp_path / "m2", workspace_root=tmp_path / "w2"
                    ),
                    runtime=LocalWorktreeRuntime(),
                )
                poller = StaggeredPRMergePoller(cipher=cipher, stagger_seconds=0.0)
                summary = await poller.poll_active_workspaces(
                    session, lifecycle=lifecycle, stagger_override_seconds=0.0
                )
                assert summary["merged_prs"] == ["acme/platform/core#9"]
                assert ws.id in summary["destroyed_workspace_ids"]
    finally:
        await db.close()
