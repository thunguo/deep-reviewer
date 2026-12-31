"""DeepReviewer v4.0 Slice 1 tests: Alembic 0010, Round-over-Round Incremental Verification & Acceptance API."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.agent.incremental_verifier import verify_prior_findings_across_rounds
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    DatabaseManager,
    FindingResolutionStatus,
    FindingStatus,
    PullRequestRecord,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    User,
)
from reviewer_core.persistence.safe_migrate import run_safe_migrate

PG_URL = os.getenv(
    "DEEPREVIEWER_TEST_PG_URL",
    "postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/deepreviewer",
)


class _StubLLM:
    """Deterministic stub LLM returning structured JSON verification."""

    async def ainvoke(self, prompt: str) -> SimpleNamespace:
        import json

        # Extract Finding IDs from prompt and mark the first VERIFIED_FIXED, second PARTIALLY_ADDRESSED
        ids = []
        for line in prompt.splitlines():
            if line.startswith("### Finding ID: "):
                ids.append(line.replace("### Finding ID: ", "").strip())
        payload = []
        for idx, fid in enumerate(ids):
            payload.append(
                {
                    "prior_finding_id": fid,
                    "status": "VERIFIED_FIXED" if idx == 0 else "PARTIALLY_ADDRESSED",
                    "confidence": 0.93 if idx == 0 else 0.81,
                    "evidence_summary": (
                        "Added nil check and error return in handler.py:L24."
                        if idx == 0
                        else "Added guard on happy path, but retry branch still misses timeout."
                    ),
                    "current_line_start": 24 + idx,
                }
            )
        return SimpleNamespace(content=f"```json\n{json.dumps(payload)}\n```")


@pytest.mark.asyncio
async def test_round_over_round_verifier_deterministic_and_llm(tmp_path: Path) -> None:
    # Create a tiny worktree with one surviving file and one deleted file
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "handler.py").write_text(
        "def handle(x):\n    if x is None:\n        return None\n    return x + 1\n",
        encoding="utf-8",
    )
    (tmp_path / "pkg" / "untouched.py").write_text(
        "def untouched():\n    return 42\n",
        encoding="utf-8",
    )

    prior_findings = [
        SimpleNamespace(
            id="f-det-fixed",
            rule_id="SEC-SECRET-001",
            severity="P0",
            title="Hardcoded API key",
            body_markdown="Remove secret",
            file_path="pkg/handler.py",
            line_start=2,
            status="PUBLISHED",
            resolution_status="OPEN",
            github_comment_id=9001,
        ),
        SimpleNamespace(
            id="f-untouched",
            rule_id="AI-REVIEW-001",
            severity="P1",
            title="Missing docstring or validation",
            body_markdown="Add input guard",
            file_path="pkg/untouched.py",
            line_start=2,
            status="PENDING",
            resolution_status="OPEN",
            github_comment_id=None,
        ),
        SimpleNamespace(
            id="f-removed",
            rule_id="AI-REVIEW-002",
            severity="P2",
            title="Dead helper cleanup",
            body_markdown="Remove dead helper",
            file_path="pkg/deleted_legacy.py",
            line_start=5,
            status="PENDING",
            resolution_status="OPEN",
            github_comment_id=None,
        ),
        SimpleNamespace(
            id="f-llm-fixed",
            rule_id="AI-REVIEW-003",
            severity="P1",
            title="Missing None guard in handle()",
            body_markdown="handle() crashes on None",
            file_path="pkg/handler.py",
            line_start=2,
            status="PUBLISHED",
            resolution_status="OPEN",
            github_comment_id=9002,
        ),
    ]

    inc_diff = (
        "diff --git a/pkg/handler.py b/pkg/handler.py\n"
        "--- a/pkg/handler.py\n"
        "+++ b/pkg/handler.py\n"
        "@@ -1,2 +1,4 @@\n"
        " def handle(x):\n"
        "+    if x is None:\n"
        "+        return None\n"
        "     return x + 1\n"
    )
    review_threads = [
        {
            "id": "THREAD_9001",
            "path": "pkg/handler.py",
            "line": 2,
            "is_resolved": False,
            "comments": [{"database_id": 9001, "body": "Hardcoded key"}],
        },
        {
            "id": "THREAD_9002",
            "path": "pkg/handler.py",
            "line": 2,
            "is_resolved": False,
            "comments": [{"database_id": 9002, "body": "Missing None guard"}],
        },
    ]

    rows = await verify_prior_findings_across_rounds(
        prior_run_id="run-1",
        prior_findings=prior_findings,
        current_findings=[],
        incremental_diff=inc_diff,
        current_full_diff=inc_diff,
        worktree_path=tmp_path,
        review_threads=review_threads,
        llm=_StubLLM(),
        review_language="en",
    )
    by_id = {r["prior_finding_id"]: r for r in rows}

    assert by_id["f-det-fixed"]["status"] == "VERIFIED_FIXED"
    assert by_id["f-det-fixed"]["verification_method"] == "deterministic"
    assert by_id["f-det-fixed"]["matched_thread_id"] == "THREAD_9001"

    assert by_id["f-untouched"]["status"] == "STILL_OPEN"
    assert by_id["f-untouched"]["verification_method"] == "deterministic"

    assert by_id["f-removed"]["status"] == "OUTDATED_REMOVED"

    assert by_id["f-llm-fixed"]["status"] == "VERIFIED_FIXED"
    assert by_id["f-llm-fixed"]["verification_method"] == "llm_verified"
    assert by_id["f-llm-fixed"]["matched_thread_id"] == "THREAD_9002"
    assert by_id["f-llm-fixed"]["current_line_start"] == 24


@pytest.mark.asyncio
async def test_alembic_0010_and_accept_verifications_api(tmp_path: Path) -> None:
    # Verify Alembic 0010 safe migration is idempotent on live PostgreSQL
    res = run_safe_migrate(database_url=PG_URL)
    assert res.current_revision == "0010_v4_closed_loop_review"

    settings = Settings(
        database_url=PG_URL,
        workspace_root=str(tmp_path / "ws"),
        mirror_root=str(tmp_path / "mirrors"),
        enable_dev_auth=True,
        sub2api_api_key="",
    )
    app = create_app(settings=settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/auth/dev-login",
                json={"github_login": "v4_verifier_admin", "role": "admin", "seed_demo_data": False},
            )
            assert login.status_code == 200
            token = login.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            db = DatabaseManager(PG_URL)
            try:
                async with db.session() as sess:
                    user = (
                        await sess.execute(
                            User.__table__.select().where(User.github_login == "v4_verifier_admin")
                        )
                    ).first()
                    assert user is not None
                    uid = user.id
                    repo = Repository(
                        tenant_id=uid,
                        owner="v4org",
                        name=f"v4repo-{int(datetime.now(UTC).timestamp())}",
                        full_name=f"v4org/v4repo-{int(datetime.now(UTC).timestamp())}",
                        default_branch="main",
                        pack_id="generic",
                        is_community_shared=True,
                    )
                    sess.add(repo)
                    await sess.flush()

                    pr = PullRequestRecord(
                        repository_id=repo.id,
                        pr_number=401,
                        title="v4 round-over-round verification PR",
                        author_login="v4_verifier_admin",
                        state="open",
                        head_sha="bbbb2222",
                        base_branch="main",
                    )
                    sess.add(pr)
                    await sess.flush()

                    run1 = ReviewRun(
                        tenant_id=uid,
                        repository_id=repo.id,
                        pr_number=401,
                        pr_title=pr.title,
                        pr_author=pr.author_login,
                        head_sha="aaaa1111",
                        status=ReviewStatus.COMPLETED.value,
                        completed_at=datetime.now(UTC),
                    )
                    sess.add(run1)
                    await sess.flush()

                    f1 = ReviewFinding(
                        review_run_id=run1.id,
                        tenant_id=uid,
                        rule_id="AI-REVIEW-101",
                        severity="P1",
                        title="Null deref in parser",
                        body_markdown="Check null before deref",
                        file_path="src/parser.py",
                        line_start=12,
                        status=FindingStatus.PUBLISHED.value,
                        resolution_status=FindingResolutionStatus.OPEN.value,
                    )
                    sess.add(f1)
                    await sess.flush()

                    run2 = ReviewRun(
                        tenant_id=uid,
                        repository_id=repo.id,
                        pr_number=401,
                        pr_title=pr.title,
                        pr_author=pr.author_login,
                        head_sha="bbbb2222",
                        previous_run_id=run1.id,
                        previous_head_sha="aaaa1111",
                        incremental_diff="diff --git a/src/parser.py b/src/parser.py\n@@ -12,1 +12,2 @@\n+if val is None: return\n",
                        prior_verifications_json=[
                            {
                                "prior_finding_id": f1.id,
                                "prior_run_id": run1.id,
                                "rule_id": f1.rule_id,
                                "severity": "P1",
                                "title": f1.title,
                                "file_path": "src/parser.py",
                                "line_start": 12,
                                "status": "VERIFIED_FIXED",
                                "confidence": 0.96,
                                "evidence_summary": "Added None check on line 12.",
                                "prior_resolution_status": "OPEN",
                            }
                        ],
                        status=ReviewStatus.COMPLETED.value,
                        completed_at=datetime.now(UTC),
                    )
                    sess.add(run2)
                    await sess.flush()
                    pr_id, f1_id, run2_id = pr.id, f1.id, run2.id

                # Detail endpoint exposes incremental_diff & prior_verifications
                detail_resp = await client.get(f"/api/prs/{pr_id}", headers=headers)
                assert detail_resp.status_code == 200
                active_rev = detail_resp.json()["active_review"]
                assert active_rev["previous_head_sha"] == "aaaa1111"
                assert "src/parser.py" in active_rev["incremental_diff"]
                assert len(active_rev["prior_verifications"]) == 1
                assert active_rev["prior_verifications"][0]["status"] == "VERIFIED_FIXED"

                # Human-confirmed batch acceptance transitions prior finding to ADDRESSED
                acc_resp = await client.post(
                    f"/api/prs/{pr_id}/verifications/accept",
                    headers=headers,
                    json={"finding_ids": [f1_id], "run_id": run2_id},
                )
                assert acc_resp.status_code == 200
                body = acc_resp.json()
                assert body["accepted_count"] == 1
                assert body["prior_verifications"][0]["prior_resolution_status"] == "ADDRESSED"

                async with db.session() as sess:
                    refreshed = await sess.get(ReviewFinding, f1_id)
                    assert refreshed is not None
                    assert refreshed.resolution_status == FindingResolutionStatus.ADDRESSED.value
                    assert refreshed.resolved_by_login == "v4_verifier_admin"
            finally:
                await db.close()
