"""Phase 3 tests: i18n key symmetry gate, reading vs publishing language decoupling, 5 outbound notification channels + idempotency, and optional per-repo webhook HMAC."""

from __future__ import annotations

import hashlib
import hmac
import json
import subprocess
import sys
from pathlib import Path

import httpx
import psycopg
import pytest
import respx
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.agent.language import (
    build_publish_language_instruction,
    resolve_review_language,
)
from reviewer_core.agent.pr_digest import build_deterministic_pr_digest, is_pr_digest_fresh
from reviewer_core.config import Settings
from reviewer_core.notifications import (
    NotificationDispatcher,
    NotificationEvent,
    build_notification_request,
)
from reviewer_core.persistence import NotificationChannel
from reviewer_core.sandbox import LocalWorktreeRuntime
from reviewer_core.security import TokenCipher

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
P3_DB_NAME = "deepreviewer_v1_phase3_test"
P3_PG_URI = f"postgresql://deepreviewer:deepreviewer@localhost:5432/{P3_DB_NAME}"
P3_SA_URI = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{P3_DB_NAME}"


def _reset_db(db_name: str = P3_DB_NAME) -> None:
    with psycopg.connect(PG_ADMIN_URI, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(f"DROP DATABASE IF EXISTS {db_name}")
        conn.execute(f"CREATE DATABASE {db_name}")


def test_i18n_symmetry_script_passes() -> None:
    """scripts/check_i18n.py verifies 100% key and {placeholder} symmetry between zh-CN.ts and en-US.ts."""
    root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, str(root / "scripts" / "check_i18n.py")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"i18n gate failed:\n{proc.stdout}\n{proc.stderr}"
    assert "PASSED" in proc.stdout


def test_reading_digest_vs_publish_language_decoupling() -> None:
    """Verify Chinese UI viewer digest stays Chinese while repo review_language='en' enforces English GitHub publication."""
    # Explicit repo overrides
    assert resolve_review_language("en", pr_title="修复并发死锁", pr_body="详细说明") == "en"
    assert resolve_review_language("zh", pr_title="Fix deadlock", pr_body="Details") == "zh"

    # Auto detection
    assert resolve_review_language("auto", pr_title="Fix race condition in pool", pr_body="Adds mutex guard.") == "en"
    assert (
        resolve_review_language(
            "auto",
            pr_title="修复连接池并发竞争问题",
            pr_body="本 PR 修复了高并发下连接未归还导致的资源泄漏问题。",
        )
        == "zh"
    )

    assert "English" in build_publish_language_instruction("en")
    assert "简体中文" in build_publish_language_instruction("zh")

    # Digest respects viewer UI language independently and checks language freshness
    zh_digest = build_deterministic_pr_digest(
        pr_title="Fix retry backoff",
        pr_body="",
        raw_diff="diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-a\n+b\n",
        head_sha="sha111",
        digest_language="zh-CN",
    )
    en_digest = build_deterministic_pr_digest(
        pr_title="Fix retry backoff",
        pr_body="",
        raw_diff="diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-a\n+b\n",
        head_sha="sha111",
        digest_language="en-US",
    )
    assert zh_digest["language"] == "zh-CN"
    assert en_digest["language"] == "en-US"
    assert "文件" in zh_digest["changes"][0]["summary"]
    assert "file(s)" in en_digest["changes"][0]["summary"]
    assert is_pr_digest_fresh(zh_digest, head_sha="sha111", language="zh-CN") is True
    assert is_pr_digest_fresh(zh_digest, head_sha="sha111", language="en-US") is False


def test_five_notification_channel_formatters_and_hmac() -> None:
    """Verify Slack Block Kit, Discord Embed, Feishu signed card, Telegram MarkdownV2, and Generic JSON HMAC."""
    ev = NotificationEvent(
        event_type="review_draft_ready",
        title="PR #42 Review Draft Ready",
        summary="Found 1 P0 concurrency issue in pool.go (v1.0).",
        url="https://review.example.com/pr/42",
        repo_full_name="acme/core",
        severity="warning",
        fields={"Verdict": "NEEDS_AUTHOR_CHANGES", "Cost": "$0.042"},
    )

    slack_body, _ = build_notification_request("slack", ev)
    assert "blocks" in slack_body and slack_body["blocks"][0]["type"] == "header"

    discord_body, _ = build_notification_request("discord", ev)
    assert len(discord_body["embeds"]) == 1
    assert discord_body["embeds"][0]["color"] == 0xF59E0B

    feishu_body, _ = build_notification_request("feishu", ev, signing_secret="feishu-sec")
    assert feishu_body["msg_type"] == "interactive"
    assert feishu_body["sign"] and feishu_body["timestamp"]

    tg_body, _ = build_notification_request("telegram", ev)
    assert tg_body["parse_mode"] == "MarkdownV2"
    assert r"\." in tg_body["text"]  # dot escaped for MarkdownV2

    wh_body, wh_headers = build_notification_request("webhook", ev, signing_secret="wh-secret-123")
    assert wh_headers["X-DeepReviewer-Event"] == "review_draft_ready"
    raw = json.dumps(wh_body, separators=(",", ":"), sort_keys=True).encode("utf-8")
    expected_sig = "sha256=" + hmac.new(b"wh-secret-123", raw, hashlib.sha256).hexdigest()
    assert wh_headers["X-DeepReviewer-Signature-256"] == expected_sig


@pytest.mark.asyncio
async def test_notification_dispatcher_idempotency_and_api_crud_and_per_repo_webhook(
    tmp_path: Path,
) -> None:
    """Verify idempotent delivery, encrypted notification CRUD/test API, and optional per-repo webhook HMAC."""
    _reset_db()
    settings = Settings(
        database_url=P3_SA_URI,
        langgraph_pg_uri=P3_PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "ws",
        git_mirror_root_dir=tmp_path / "mirrors",
        enable_dev_auth=True,
        admin_github_logins="notify-admin",
        github_webhook_secret="",
    )
    app = create_app(
        settings=settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False
    )

    async with LifespanManager(app):
        container = app.state.container
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            tok = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "notify-admin", "seed_demo_data": False},
                )
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {tok}"}

            # 1. Create encrypted notification channel via API -> never returns plaintext URL/secret
            ch_resp = await client.post(
                "/api/notifications/channels",
                headers=headers,
                json={
                    "name": "Ops Webhook",
                    "channel_type": "webhook",
                    "target_url": "https://hooks.example.test/deepreviewer",
                    "signing_secret": "super-secret-hmac",
                    "events": ["review_draft_ready", "budget_alert"],
                },
            )
            assert ch_resp.status_code == 200, ch_resp.text
            ch_data = ch_resp.json()["channel"]
            assert ch_data["has_target_url"] is True
            assert ch_data["has_signing_secret"] is True
            assert "hooks.example.test" not in ch_resp.text
            assert "super-secret-hmac" not in ch_resp.text

            # 2. Idempotent dispatch: first delivery SENT, second identical idempotency_key SKIPPED_DUPLICATE
            with respx.mock(assert_all_called=True) as mock:
                route = mock.post("https://hooks.example.test/deepreviewer").mock(
                    return_value=httpx.Response(200, json={"received": True})
                )
                async with httpx.AsyncClient() as outbound:
                    dispatcher = NotificationDispatcher(cipher=TokenCipher(settings.token_encryption_key))
                    ev = NotificationEvent(
                        event_type="budget_alert",
                        title="Budget 80% Alert",
                        summary="Daily budget reached 80%.",
                        severity="warning",
                    )
                    async with container.db.session() as sess:
                        r1 = await dispatcher.dispatch_event(
                            sess,
                            event=ev,
                            idempotency_key="budget_80:2026-12-29",
                            http_client=outbound,
                        )
                        r2 = await dispatcher.dispatch_event(
                            sess,
                            event=ev,
                            idempotency_key="budget_80:2026-12-29",
                            http_client=outbound,
                        )
                assert route.call_count == 1
                assert r1[0]["status"] == "SENT"
                assert r2[0]["status"] == "SKIPPED_DUPLICATE"

                # Verify DB encrypted storage
                async with container.db.session() as sess:
                    ch_row = await sess.get(NotificationChannel, ch_data["id"])
                    assert ch_row is not None
                    assert "hooks.example.test" not in ch_row.encrypted_target_url

            # 3. Optional Per-Repo Webhook Toggle + Per-Repo HMAC-SHA256 Verification
            r_poll = await client.post(
                "/api/repos",
                headers=headers,
                json={"full_name": "acme/polling-default", "webhook_enabled": False},
            )
            assert r_poll.status_code in {200, 201}

            r_wh = await client.post(
                "/api/repos",
                headers=headers,
                json={
                    "full_name": "acme/webhook-optin",
                    "webhook_enabled": True,
                    "webhook_secret": "repo-wh-secret-99",
                },
            )
            assert r_wh.status_code in {200, 201}

            # Repo with webhook_enabled=False ignores webhook cleanly (polling remains default)
            poll_wh = await client.post(
                "/api/webhooks/github",
                headers={"X-GitHub-Event": "pull_request"},
                json={
                    "action": "opened",
                    "repository": {"full_name": "acme/polling-default"},
                    "pull_request": {"number": 1},
                },
            )
            assert poll_wh.status_code == 200
            assert poll_wh.json()["action"] == "ignored_webhook_disabled"

            # Repo with webhook_enabled=True rejects missing/bad HMAC signature with 401
            wh_payload = json.dumps(
                {
                    "action": "opened",
                    "repository": {"full_name": "acme/webhook-optin"},
                    "pull_request": {"number": 7},
                }
            ).encode("utf-8")
            bad_wh = await client.post(
                "/api/webhooks/github",
                headers={
                    "Content-Type": "application/json",
                    "X-GitHub-Event": "pull_request",
                    "X-Hub-Signature-256": "sha256=deadbeef",
                },
                content=wh_payload,
            )
            assert bad_wh.status_code == 401

            # Valid per-repo HMAC signature succeeds
            good_sig = "sha256=" + hmac.new(b"repo-wh-secret-99", wh_payload, hashlib.sha256).hexdigest()
            ok_wh = await client.post(
                "/api/webhooks/github",
                headers={
                    "Content-Type": "application/json",
                    "X-GitHub-Event": "pull_request",
                    "X-Hub-Signature-256": good_sig,
                },
                content=wh_payload,
            )
            assert ok_wh.status_code == 200
            assert ok_wh.json()["action"] in {"pr_synced", "pr_synced_and_queued"}
