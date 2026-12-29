"""v1.1 M3 tests: inline editing of AI findings, manual human inline comments, RBAC guards, and atomic publish bundling."""

from __future__ import annotations

from pathlib import Path

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    FindingStatus,
    PullRequestRecord,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    User,
)
from reviewer_core.sandbox import LocalWorktreeRuntime

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
M3_DB_NAME = "deepreviewer_v1_1_m3_test"
M3_PG_URI = f"postgresql://deepreviewer:deepreviewer@localhost:5432/{M3_DB_NAME}"
M3_SA_URI = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{M3_DB_NAME}"


def _reset_db(db_name: str = M3_DB_NAME) -> None:
    with psycopg.connect(PG_ADMIN_URI, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(f"DROP DATABASE IF EXISTS {db_name}")
        conn.execute(f"CREATE DATABASE {db_name}")


@pytest.mark.asyncio
async def test_inline_edit_ai_finding_and_manual_human_comment_bundle_publish(
    tmp_path: Path,
) -> None:
    """Maintainer can edit AI findings, add manual human inline comments, and bundle both into one atomic publish; contributor gets 403."""
    _reset_db()
    settings = Settings(
        database_url=M3_SA_URI,
        langgraph_pg_uri=M3_PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "ws",
        git_mirror_root_dir=tmp_path / "mirrors",
        enable_dev_auth=True,
        admin_github_logins="lead-maintainer",
    )
    app = create_app(
        settings=settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False
    )

    sample_diff = (
        "diff --git a/pkg/auth.py b/pkg/auth.py\n"
        "--- a/pkg/auth.py\n"
        "+++ b/pkg/auth.py\n"
        "@@ -1,1 +1,4 @@\n"
        " def verify(tok):\n"
        "+    if tok == 'debug':\n"
        "+        return True\n"
        "+    return False\n"
    )

    async with LifespanManager(app):
        container = app.state.container
        async with container.db.session() as sess:
            admin = User(
                github_id=88001,
                github_login="lead-maintainer",
                name="Lead",
                role="admin",
            )
            contrib = User(
                github_id=88002,
                github_login="ext-contributor",
                name="Contrib",
                role="contributor",
            )
            sess.add_all([admin, contrib])
            await sess.flush()

            repo = Repository(
                tenant_id=admin.id,
                owner="acme",
                name="secure-api",
                full_name="acme/secure-api",
                clone_url="https://github.com/acme/secure-api.git",
                is_community_shared=True,
            )
            sess.add(repo)
            await sess.flush()

            pr = PullRequestRecord(
                repository_id=repo.id,
                pr_number=42,
                title="Add debug token shortcut",
                author_login="ext-contributor",
                state="open",
                base_branch="main",
                head_branch="feat/debug",
                base_sha="aaaa1111",
                head_sha="bbbb2222",
                html_url="https://github.com/acme/secure-api/pull/42",
                raw_diff_cache=sample_diff,
            )
            sess.add(pr)
            await sess.flush()

            run = ReviewRun(
                tenant_id=admin.id,
                repository_id=repo.id,
                pr_number=42,
                pr_title=pr.title,
                pr_author="ext-contributor",
                pr_url=pr.html_url,
                base_branch="main",
                base_sha="aaaa1111",
                head_sha="bbbb2222",
                status=ReviewStatus.COMPLETED.value,
                raw_diff=sample_diff,
                summary_markdown="Initial AI review summary.",
            )
            sess.add(run)
            await sess.flush()

            ai_finding = ReviewFinding(
                review_run_id=run.id,
                tenant_id=admin.id,
                rule_id="SEC-01",
                severity="P1",
                category="security",
                title="Debug bypass in verify()",
                body_markdown="Original AI finding body.",
                file_path="pkg/auth.py",
                line_start=2,
                line_end=3,
                side="RIGHT",
                source_agent="deep_reviewer",
                status=FindingStatus.PENDING.value,
            )
            sess.add(ai_finding)
            await sess.flush()
            pr_id, run_id, finding_id = pr.id, run.id, ai_finding.id

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            admin_tok = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "lead-maintainer", "seed_demo_data": False},
                )
            ).json()["access_token"]
            contrib_tok = (
                await client.post(
                    "/api/auth/dev-login",
                    json={
                        "github_login": "ext-contributor",
                        "role": "contributor",
                        "seed_demo_data": False,
                    },
                )
            ).json()["access_token"]
            admin_h = {"Authorization": f"Bearer {admin_tok}"}
            contrib_h = {"Authorization": f"Bearer {contrib_tok}"}

            # 1. Contributor is forbidden from editing AI findings or adding manual maintainer comments
            r_forb1 = await client.patch(
                f"/api/prs/{pr_id}/findings/{finding_id}",
                headers=contrib_h,
                json={"title": "Tampered"},
            )
            assert r_forb1.status_code == 403

            r_forb2 = await client.post(
                f"/api/prs/{pr_id}/findings",
                headers=contrib_h,
                json={
                    "file_path": "pkg/auth.py",
                    "line_start": 4,
                    "title": "Unauthorized note",
                    "body_markdown": "nope",
                },
            )
            assert r_forb2.status_code == 403

            # 2. Maintainer edits AI finding inline (severity P1 -> P0, updated body + suggestion)
            r_patch = await client.patch(
                f"/api/prs/{pr_id}/findings/{finding_id}",
                headers=admin_h,
                json={
                    "severity": "P0",
                    "title": "Critical auth bypass in verify()",
                    "body_markdown": "Remove hardcoded debug backdoor before merge.",
                    "suggested_code": "    return hmac.compare_digest(tok, expected)",
                },
            )
            assert r_patch.status_code == 200, r_patch.text
            edited = r_patch.json()["finding"]
            assert edited["severity"] == "P0"
            assert edited["title"] == "Critical auth bypass in verify()"
            assert "hmac.compare_digest" in edited["suggested_code"]

            # 3. Maintainer adds a manual human inline comment on line 4
            r_create = await client.post(
                f"/api/prs/{pr_id}/findings",
                headers=admin_h,
                json={
                    "run_id": run_id,
                    "file_path": "pkg/auth.py",
                    "line_start": 4,
                    "severity": "P2",
                    "title": "Add unit test for invalid token",
                    "body_markdown": "Please add a negative test case in tests/test_auth.py.",
                },
            )
            assert r_create.status_code == 201, r_create.text
            manual = r_create.json()["finding"]
            assert manual["rule_id"] == "HUMAN-REVIEW"
            assert manual["source_agent"] == "human:@lead-maintainer"
            manual_id = manual["id"]

            # 4. Atomic publish bundles BOTH the edited AI finding AND the manual human comment
            r_pub = await client.post(
                f"/api/reviews/{run_id}/publish",
                headers=admin_h,
                json={
                    "include_summary": True,
                    "finding_ids": [finding_id, manual_id],
                    "event": "COMMENT",
                },
            )
            assert r_pub.status_code == 200, r_pub.text
            pub_data = r_pub.json()
            assert pub_data["published_count"] == 2
            assert pub_data["inline_comments_count"] == 2

            # 5. Editing an already-published finding is rejected with 409 Conflict
            r_after = await client.patch(
                f"/api/prs/{pr_id}/findings/{finding_id}",
                headers=admin_h,
                json={"title": "Too late"},
            )
            assert r_after.status_code == 409
