"""End-to-end tests for 3-tier Community RBAC, Contributor PR Isolation, Stateful Re-Review Lock/Unlock, and Strict Per-User GitHub Merge Permission."""

from __future__ import annotations

import subprocess
from pathlib import Path

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.config import Settings
from reviewer_core.sandbox import LocalWorktreeRuntime

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
RBAC_PG_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/deepreviewer_rbac_test"
RBAC_PG_SQLALCHEMY_URI = (
    "postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/deepreviewer_rbac_test"
)


def _reset_rbac_test_db() -> None:
    with psycopg.connect(PG_ADMIN_URI, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = 'deepreviewer_rbac_test' AND pid <> pg_backend_pid()"
        )
        conn.execute("DROP DATABASE IF EXISTS deepreviewer_rbac_test")
        conn.execute("CREATE DATABASE deepreviewer_rbac_test")


def _init_local_git_origin(repo_dir: Path) -> str:
    """Create a real local Git repository so mirror/worktree tests are 100% deterministic and offline-safe."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    git_env = {
        "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@local.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@local.invalid",
    }

    def _run(args: list[str]) -> None:
        subprocess.run(["git", *args], cwd=str(repo_dir), env=git_env, check=True, capture_output=True)

    _run(["init", "-b", "master"])
    (repo_dir / "go.mod").write_text("module seata.apache.org/seata-go\n\ngo 1.20\n", encoding="utf-8")
    (repo_dir / "README.md").write_text("# Local Test Origin\n", encoding="utf-8")
    _run(["add", "."])
    _run(["commit", "-m", "init master"])
    for branch in ("feat/tcc-fence-batch", "fix/at-undo-error-wrap"):
        _run(["checkout", "-b", branch])
        (repo_dir / f"{branch.replace('/', '_')}.txt").write_text("ok\n", encoding="utf-8")
        _run(["add", "."])
        _run(["commit", "-m", f"branch {branch}"])
        _run(["checkout", "master"])
    return str(repo_dir)


@pytest.mark.asyncio
async def test_three_role_rbac_contributor_pr_isolation_rereview_lock_and_per_user_github_merge(
    tmp_path: Path,
) -> None:
    """Verify full community workflow across @seata-admin, @seata-maintainer, and @contributor-ai."""
    _reset_rbac_test_db()
    local_origin = _init_local_git_origin(tmp_path / "local-seata-origin")

    settings = Settings(
        database_url=RBAC_PG_SQLALCHEMY_URI,
        langgraph_pg_uri=RBAC_PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "workspaces",
        git_mirror_root_dir=tmp_path / "mirrors",
        admin_github_logins="seata-admin",
        enable_dev_auth=True,
        sub2api_api_key="",
    )
    app = create_app(
        settings=settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False
    )

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            # 0. Verify /api/auth/config returns DB-backed auth config dynamically
            auth_cfg = (await client.get("/api/auth/config")).json()
            assert auth_cfg["enable_dev_auth"] is True
            assert len(auth_cfg["dev_accounts"]) >= 3

            # 1. Login all 3 community personas (with seeded ecosystem)
            admin_login = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "seata-admin", "seed_demo_data": True},
                )
            ).json()
            maint_login = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "seata-maintainer", "seed_demo_data": True},
                )
            ).json()
            contrib_login = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "contributor-ai", "seed_demo_data": True},
                )
            ).json()

            assert admin_login["user"]["role"] == "admin"
            assert admin_login["user"]["can_manage_platform"] is True
            assert maint_login["user"]["role"] == "maintainer"
            assert maint_login["user"]["can_manage_platform"] is False
            assert maint_login["user"]["can_review_all_prs"] is True
            assert contrib_login["user"]["role"] == "contributor"
            assert contrib_login["user"]["can_manage_platform"] is False
            assert contrib_login["user"]["can_review_all_prs"] is False

            h_admin = {"Authorization": f"Bearer {admin_login['access_token']}"}
            h_maint = {"Authorization": f"Bearer {maint_login['access_token']}"}
            h_contrib = {"Authorization": f"Bearer {contrib_login['access_token']}"}

            # 2. Enforce Admin-only visibility on System Settings, Skill Packs, Repo Onboarding & User Management
            for restricted_url in ("/api/settings", "/api/packs", "/api/admin/users"):
                assert (await client.get(restricted_url, headers=h_contrib)).status_code == 403
                assert (await client.get(restricted_url, headers=h_maint)).status_code == 403
                assert (await client.get(restricted_url, headers=h_admin)).status_code == 200

            assert (
                await client.post(
                    "/api/repos",
                    headers=h_maint,
                    json={"full_name": "apache/incubator-seata"},
                )
            ).status_code == 403

            # Maintainer CAN access patrol & workspace monitoring, Contributor CANNOT
            assert (await client.get("/api/workspaces", headers=h_contrib)).status_code == 403
            assert (await client.get("/api/patrol/reports", headers=h_contrib)).status_code == 403
            assert (await client.get("/api/workspaces", headers=h_maint)).status_code == 200
            assert (await client.get("/api/patrol/reports", headers=h_maint)).status_code == 200

            # 3. Admin User & Role Management + Last-Admin Self-Demotion Protection
            users_list = (await client.get("/api/admin/users", headers=h_admin)).json()["users"]
            assert len(users_list) >= 3
            admin_entry = next(u for u in users_list if u["github_login"] == "seata-admin")
            demote_last_admin = await client.patch(
                f"/api/admin/users/{admin_entry['id']}/role",
                headers=h_admin,
                json={"role": "maintainer"},
            )
            assert demote_last_admin.status_code == 400

            # Create a fresh OAuth-like visitor and let Admin assign `maintainer` -> back to `contributor`
            visitor = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "new-community-member", "seed_demo_data": True},
                )
            ).json()["user"]
            assert visitor["role"] == "contributor"
            promote_resp = await client.patch(
                f"/api/admin/users/{visitor['id']}/role",
                headers=h_admin,
                json={"role": "maintainer"},
            )
            assert promote_resp.status_code == 200
            assert promote_resp.json()["user"]["role"] == "maintainer"

            # 4. Contributor PR Isolation vs Maintainer/Admin Full PR Directory
            contrib_prs = (await client.get("/api/prs", headers=h_contrib)).json()["prs"]
            maint_prs = (await client.get("/api/prs", headers=h_maint)).json()["prs"]
            admin_prs = (await client.get("/api/prs", headers=h_admin)).json()["prs"]

            assert {p["pr_number"] for p in contrib_prs} == {1302, 1299}
            assert all(p["author_login"] == "contributor-ai" for p in contrib_prs)
            assert {p["pr_number"] for p in maint_prs} == {1302, 1299, 1261, 1258}
            assert {p["pr_number"] for p in admin_prs} == {1302, 1299, 1261, 1258}

            pr_1261 = next(p for p in maint_prs if p["pr_number"] == 1261)
            pr_1302 = next(p for p in contrib_prs if p["pr_number"] == 1302)
            pr_1299 = next(p for p in contrib_prs if p["pr_number"] == 1299)

            # Point seeded repository at our real local Git origin so mirror/worktree execution never flakes on external GitHub HTTPS
            with psycopg.connect(RBAC_PG_URI, autocommit=True) as conn:
                conn.execute(
                    "UPDATE repositories SET clone_url = %s WHERE id = %s",
                    (local_origin, pr_1302["repository_id"]),
                )

            # Contributor CANNOT view or trigger review on someone else's PR (#1261 by @xa-dev)
            assert (
                await client.get(f"/api/prs/{pr_1261['id']}", headers=h_contrib)
            ).status_code == 403
            assert (
                await client.post(f"/api/prs/{pr_1261['id']}/review", headers=h_contrib)
            ).status_code == 403

            # 5. Contributor CAN trigger initial AI self-review on their OWN unreviewed PR (#1302)
            assert pr_1302["review_stage"] == "UNREVIEWED"
            assert pr_1302["can_start_review"] is True
            self_rev_resp = await client.post(
                f"/api/prs/{pr_1302['id']}/review", headers=h_contrib
            )
            assert self_rev_resp.status_code == 200, self_rev_resp.text
            rev_1302 = self_rev_resp.json()
            assert rev_1302["pr"]["runs_count"] == 1
            assert rev_1302["active_review"]["triggered_by_login"] == "contributor-ai"

            # 6. Stateful Re-Review Lock & Unlock on Reviewed PR (#1299 with 3 OPEN P0 findings)
            detail_1299 = (
                await client.get(f"/api/prs/{pr_1299['id']}", headers=h_contrib)
            ).json()
            assert detail_1299["pr"]["open_findings_count"] == 3
            assert detail_1299["pr"]["can_re_review"] is False
            locked_rereview = await client.post(
                f"/api/prs/{pr_1299['id']}/review", headers=h_contrib
            )
            assert locked_rereview.status_code == 409

            findings_1299 = detail_1299["active_review"]["findings"]
            assert len(findings_1299) == 3

            # Contributor cannot mark FALSE_POSITIVE (reserved for Maintainer/Admin memory governance)
            fp_attempt = await client.post(
                f"/api/prs/{pr_1299['id']}/findings/{findings_1299[0]['id']}/resolve",
                headers=h_contrib,
                json={"resolution_status": "FALSE_POSITIVE", "note": "not a bug"},
            )
            assert fp_attempt.status_code == 403

            # Contributor marks first two findings ADDRESSED / WONT_FIX
            r1 = await client.post(
                f"/api/prs/{pr_1299['id']}/findings/{findings_1299[0]['id']}/resolve",
                headers=h_contrib,
                json={"resolution_status": "ADDRESSED", "note": "Replaced with errors.As"},
            )
            assert r1.status_code == 200
            assert r1.json()["finding"]["resolved_by_login"] == "contributor-ai"

            r2 = await client.post(
                f"/api/prs/{pr_1299['id']}/findings/{findings_1299[1]['id']}/resolve",
                headers=h_contrib,
                json={"resolution_status": "WONT_FIX", "note": "Removed slices import"},
            )
            assert r2.status_code == 200

            # Still 1 finding OPEN -> Re-Review MUST remain locked (409)!
            still_locked = await client.post(
                f"/api/prs/{pr_1299['id']}/review", headers=h_contrib
            )
            assert still_locked.status_code == 409

            # Maintainer marks 3rd finding FALSE_POSITIVE -> updates AGENTS.md & unlocks Re-Review!
            r3 = await client.post(
                f"/api/prs/{pr_1299['id']}/findings/{findings_1299[2]['id']}/resolve",
                headers=h_maint,
                json={"resolution_status": "FALSE_POSITIVE", "note": "Waived by maintainer"},
            )
            assert r3.status_code == 200
            assert r3.json()["memory_updated"] is True
            assert r3.json()["finding"]["resolved_by_login"] == "seata-maintainer"

            unlocked_1299 = (
                await client.get(f"/api/prs/{pr_1299['id']}", headers=h_maint)
            ).json()
            assert unlocked_1299["pr"]["open_findings_count"] == 0
            assert unlocked_1299["pr"]["can_re_review"] is True

            # Simulate pushing a clean fix commit -> runs Run #2 cleanly!
            pushed = await client.post(
                f"/api/prs/{pr_1299['id']}/simulate-push", headers=h_contrib
            )
            assert pushed.status_code == 200
            assert pushed.json()["pr"]["has_new_commits_since_review"] is True
            rerev_resp = await client.post(
                f"/api/prs/{pr_1299['id']}/review", headers=h_maint
            )
            assert rerev_resp.status_code == 200
            assert rerev_resp.json()["pr"]["runs_count"] == 2
            assert rerev_resp.json()["active_review"]["triggered_by_login"] == "seata-maintainer"

            # Publish comment attribution strictly uses current caller's own GitHub login
            run_1299_id = detail_1299["active_review"]["id"]
            pub_resp = await client.post(
                f"/api/reviews/{run_1299_id}/publish",
                headers=h_maint,
                json={"finding_ids": [findings_1299[0]["id"]], "event": "COMMENT"},
            )
            assert pub_resp.status_code == 200
            assert pub_resp.json()["acted_as_github_login"] == "seata-maintainer"

            # 7. Strict Per-User GitHub Repo Merge Permission (Zero Identity Mixing!)
            # On READY_TO_MERGE PR #1261:
            # - @seata-maintainer has platform role `maintainer`, but personal GitHub permission `triage` (NO write!) -> 403!
            maint_1261 = (
                await client.get(f"/api/prs/{pr_1261['id']}", headers=h_maint)
            ).json()["pr"]
            assert maint_1261["user_github_repo_permission"] == "triage"
            assert maint_1261["user_has_github_merge_permission"] is False
            assert maint_1261["can_merge"] is False

            maint_merge_attempt = await client.post(
                f"/api/prs/{pr_1261['id']}/merge",
                headers=h_maint,
                json={"merge_method": "squash"},
            )
            assert maint_merge_attempt.status_code == 403

            # - @seata-admin has personal GitHub permission `write` -> `can_merge == True` -> merges as `seata-admin` & destroys workspace!
            admin_1261 = (
                await client.get(f"/api/prs/{pr_1261['id']}", headers=h_admin)
            ).json()["pr"]
            assert admin_1261["user_github_repo_permission"] == "write"
            assert admin_1261["user_has_github_merge_permission"] is True
            assert admin_1261["can_merge"] is True

            admin_merge = await client.post(
                f"/api/prs/{pr_1261['id']}/merge",
                headers=h_admin,
                json={"merge_method": "squash"},
            )
            assert admin_merge.status_code == 200, admin_merge.text
            merge_data = admin_merge.json()
            assert merge_data["ok"] is True
            assert merge_data["merged_by_login"] == "seata-admin"
            assert len(merge_data["destroyed_workspace_ids"]) == 1

            after_merge = (
                await client.get(f"/api/prs/{pr_1261['id']}", headers=h_admin)
            ).json()["pr"]
            assert after_merge["state"] == "merged"
            assert after_merge["review_stage"] == "MERGED"
            assert after_merge["workspace"]["status"] == "DESTROYED"

            # 8. Real DeepAgents Q&A endpoint persists user_question & agent_reply TraceEvents in PostgreSQL
            ask_resp = await client.post(
                f"/api/prs/{pr_1299['id']}/ask",
                headers=h_maint,
                json={"question": "请分析 AT 分支回滚错误断言修复情况"},
            )
            assert ask_resp.status_code == 200, ask_resp.text
            ask_data = ask_resp.json()
            assert ask_data["ok"] is True
            assert "1299" in ask_data["answer_markdown"]
            assert ask_data["question_event"]["event_type"] == "user_question"
            assert ask_data["reply_event"]["event_type"] == "agent_reply"

            # 9. Real Patrol run scans real open PostgreSQL PullRequestRecords (excluding merged #1261!)
            patrol_run = await client.post(
                f"/api/patrol/run/{pr_1299['repository_id']}", headers=h_maint
            )
            assert patrol_run.status_code == 200, patrol_run.text
            patrol_numbers = {
                it["pr_number"] for it in patrol_run.json()["report"]["items"]
            }
            assert 1299 in patrol_numbers
            assert 1302 in patrol_numbers
            assert 1261 not in patrol_numbers  # merged PR excluded from real open DB scan!
