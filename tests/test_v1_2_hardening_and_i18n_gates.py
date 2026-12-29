"""v1.2 M1 tests: universal conflict verifier (non-Seata/Python/readonly), live webhook PR sync & close state update, and bilingual backend merge gates."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from pathlib import Path

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.agent.conflict_resolver import (
    _redact_auth,
    _verify_resolved_worktree_in_sandbox,
)
from reviewer_core.config import Settings
from reviewer_core.persistence import PullRequestRecord, Repository, User
from reviewer_core.sandbox import LocalWorktreeRuntime
from sqlalchemy import select

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
M1_DB_NAME = "deepreviewer_v1_2_m1_test"
M1_PG_URI = f"postgresql://deepreviewer:deepreviewer@localhost:5432/{M1_DB_NAME}"
M1_SA_URI = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{M1_DB_NAME}"
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _reset_db(db_name: str = M1_DB_NAME) -> None:
    with psycopg.connect(PG_ADMIN_URI, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(f"DROP DATABASE IF EXISTS {db_name}")
        conn.execute(f"CREATE DATABASE {db_name}")


def test_universal_conflict_verifier_and_auth_redaction(tmp_path: Path) -> None:
    """Verify multi-language conflict verification without Seata/Docker hardcoding, plus secret redaction."""
    # Valid Python file verifies cleanly
    py_ok = tmp_path / "app.py"
    py_ok.write_text("def greet(name: str) -> str:\n    return f'hi {name}'\n", encoding="utf-8")
    st_ok, log_ok = _verify_resolved_worktree_in_sandbox(tmp_path, ["app.py"])
    assert st_ok == "DRAFT_VERIFIED", log_ok
    assert "0 remaining conflict markers" in log_ok

    # Syntax-broken Python file fails verification
    py_bad = tmp_path / "broken.py"
    py_bad.write_text("def bad(:\n    pass\n", encoding="utf-8")
    st_bad, _ = _verify_resolved_worktree_in_sandbox(tmp_path, ["broken.py"])
    assert st_bad == "DRAFT_NEEDS_CHECK"

    # Conflict markers always fail regardless of readonly_no_sandbox
    marker_file = tmp_path / "notes.md"
    marker_file.write_text("<<<<<<< HEAD\na\n=======\nb\n>>>>>>> main\n", encoding="utf-8")
    st_mark, _ = _verify_resolved_worktree_in_sandbox(
        tmp_path, ["notes.md"], sandbox_mode="readonly_no_sandbox"
    )
    assert st_mark == "DRAFT_NEEDS_CHECK"

    # Auth redaction strips basic header and raw PAT
    leaked = "fatal: http.extraHeader=AUTHORIZATION: basic dXNlcjpzZWNyZXQ= token ghp_SUPERSECRET"
    cleaned = _redact_auth(leaked, "ghp_SUPERSECRET")
    assert "dXNlcjpzZWNyZXQ=" not in cleaned
    assert "ghp_SUPERSECRET" not in cleaned


@pytest.mark.asyncio
async def test_live_webhook_pr_sync_close_and_bilingual_backend_gates(
    tmp_path: Path,
) -> None:
    """Verify per-repo webhook upserts & closes PRs cleanly and X-UI-Language renders 100% English backend gates."""
    _reset_db()
    settings = Settings(
        database_url=M1_SA_URI,
        langgraph_pg_uri=M1_PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "ws",
        git_mirror_root_dir=tmp_path / "mirrors",
        enable_dev_auth=True,
        admin_github_logins="v12-admin",
    )
    app = create_app(
        settings=settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False
    )

    async with LifespanManager(app):
        container = app.state.container
        secret = "whsec_v12_super_secret"
        async with container.db.session() as sess:
            u = User(
                github_id=91201,
                github_login="v12-admin",
                name="Admin",
                role="admin",
                github_repo_permissions_json={"acme/web-core": "write"},
            )
            sess.add(u)
            await sess.flush()
            repo = Repository(
                tenant_id=u.id,
                owner="acme",
                name="web-core",
                full_name="acme/web-core",
                clone_url="https://github.com/acme/web-core.git",
                webhook_enabled=True,
                encrypted_webhook_secret=container.cipher.encrypt(
                    secret, associated_data="repo:acme/web-core"
                ),
                auto_review_enabled=True,
                is_community_shared=True,
            )
            sess.add(repo)
            await sess.flush()
            repo_id = repo.id

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # 1. Webhook `pull_request: opened` upserts PR record into DB
            open_payload = {
                "action": "opened",
                "_skip_bg_review": True,
                "repository": {"full_name": "acme/web-core"},
                "pull_request": {
                    "number": 108,
                    "title": "Add rate limiter middleware",
                    "body": "Protects login endpoint.",
                    "draft": False,
                    "html_url": "https://github.com/acme/web-core/pull/108",
                    "user": {"login": "dev-alice"},
                    "base": {"ref": "main", "sha": "base1111"},
                    "head": {
                        "ref": "feat/rate-limit",
                        "sha": "head2222",
                        "repo": {"full_name": "dev-alice/web-core"},
                    },
                },
            }
            raw_open = json.dumps(open_payload).encode("utf-8")
            sig_open = "sha256=" + hmac.new(secret.encode(), raw_open, hashlib.sha256).hexdigest()
            r_open = await client.post(
                "/api/webhooks/github",
                content=raw_open,
                headers={
                    "Content-Type": "application/json",
                    "X-GitHub-Event": "pull_request",
                    "X-Hub-Signature-256": sig_open,
                },
            )
            assert r_open.status_code == 200, r_open.text
            assert r_open.json()["action"] == "pr_synced"

            # Verify PR record exists in DB
            async with container.db.session() as sess:
                pr_row = (
                    await sess.execute(
                        select(PullRequestRecord).where(
                            PullRequestRecord.repository_id == repo_id,
                            PullRequestRecord.pr_number == 108,
                        )
                    )
                ).scalar_one()
                assert pr_row.title == "Add rate limiter middleware"
                pr_id = pr_row.id

            # 2. Authenticate and fetch PR detail with `X-UI-Language: en-US` -> ZERO Chinese in gates/reasons!
            tok = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "v12-admin", "seed_demo_data": False},
                )
            ).json()["access_token"]

            r_en = await client.get(
                f"/api/prs/{pr_id}",
                headers={"Authorization": f"Bearer {tok}", "X-UI-Language": "en-US"},
            )
            assert r_en.status_code == 200, r_en.text
            pr_en = r_en.json()["pr"]
            assert not _CJK_RE.search(pr_en["re_review_gate_reason"]), pr_en["re_review_gate_reason"]
            assert not _CJK_RE.search(pr_en["merge_gate_reason"]), pr_en["merge_gate_reason"]
            assert not _CJK_RE.search(
                pr_en["approval_summary"]["viewer_approve_reason"]
            ), pr_en["approval_summary"]["viewer_approve_reason"]
            for chk in pr_en["merge_gate_checks"]:
                assert not _CJK_RE.search(chk["label"]), chk
                assert not _CJK_RE.search(chk["detail"]), chk

            # With `X-UI-Language: zh-CN`, Chinese strings are returned cleanly
            r_zh = await client.get(
                f"/api/prs/{pr_id}",
                headers={"Authorization": f"Bearer {tok}", "X-UI-Language": "zh-CN"},
            )
            assert r_zh.status_code == 200
            pr_zh = r_zh.json()["pr"]
            assert _CJK_RE.search(pr_zh["merge_gate_checks"][0]["label"])

            # 3. Webhook `pull_request: closed` (merged=True) immediately marks PR merged in DB
            close_payload = {
                "action": "closed",
                "repository": {"full_name": "acme/web-core"},
                "pull_request": {
                    "number": 108,
                    "merged": True,
                    "merged_by": {"login": "v12-admin"},
                },
            }
            raw_close = json.dumps(close_payload).encode("utf-8")
            sig_close = "sha256=" + hmac.new(secret.encode(), raw_close, hashlib.sha256).hexdigest()
            r_close = await client.post(
                "/api/webhooks/github",
                content=raw_close,
                headers={
                    "Content-Type": "application/json",
                    "X-GitHub-Event": "pull_request",
                    "X-Hub-Signature-256": sig_close,
                },
            )
            assert r_close.status_code == 200
            async with container.db.session() as sess:
                pr_after = await sess.get(PullRequestRecord, pr_id)
                assert pr_after is not None
                assert pr_after.state == "merged"
                assert pr_after.merged_by_login == "v12-admin"
