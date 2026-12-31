"""DeepReviewer v4.0 Slice 3 tests: Sandbox-Verified Autofix Engine, Zero-Trust Push Guard & MCP Parity."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.agent.autofix_engine import synthesize_and_verify_autofix
from reviewer_core.cli.mcp_server import RemoteDeepReviewerClient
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
    Workspace,
    WorkspaceStatus,
)

PG_URL = os.getenv(
    "DEEPREVIEWER_TEST_PG_URL",
    "postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/deepreviewer",
)


@pytest.mark.asyncio
async def test_autofix_deterministic_splice_and_sandbox_compile_pass(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    (wt / "pkg").mkdir(parents=True)
    (wt / "pkg" / "calc.py").write_text(
        "def safe_div(a: int, b: int) -> float:\n    return a / b\n",
        encoding="utf-8",
    )
    finding = SimpleNamespace(
        id="find-div0",
        severity="P0",
        title="Division by zero when b == 0",
        body_markdown="Guard against b == 0 before dividing.",
        file_path="pkg/calc.py",
        line_start=2,
        line_end=2,
        suggested_code="    if b == 0:\n        return 0.0\n    return a / b",
    )

    res = await synthesize_and_verify_autofix(
        findings=[finding],
        worktree_path=wt,
        head_sha="deadbeef",
        sandbox_mode="auto",
        allow_sandbox=True,
    )
    assert res.verification_status == "VERIFIED_PASSED"
    assert res.repair_attempts == 0
    assert "+    if b == 0:" in res.git_apply_patch
    assert "find-div0" in res.per_finding_suggestions
    # Original worktree MUST remain untouched (isolated execution invariant)
    assert "if b == 0" not in (wt / "pkg" / "calc.py").read_text(encoding="utf-8")


class _SelfRepairLLM:
    """Stub LLM that repairs a syntax error on attempt 1."""

    async def ainvoke(self, prompt: str) -> SimpleNamespace:
        assert "Self-Repair Attempt 1/2" in prompt
        fixed_file = "def greet(name: str) -> str:\n    return f'hello {name}'\n"
        payload = {
            "explanation_markdown": "Fixed missing closing parenthesis in greet().",
            "files": [{"path": "pkg/greet.py", "content": fixed_file}],
            "per_finding_suggestions": {
                "find-syntax": {
                    "file_path": "pkg/greet.py",
                    "line_start": 2,
                    "line_end": 2,
                    "suggested_code": "    return f'hello {name}'",
                }
            },
        }
        return SimpleNamespace(content=f"```json\n{json.dumps(payload)}\n```")


@pytest.mark.asyncio
async def test_autofix_bounded_self_repair_recovers_compile_error(tmp_path: Path) -> None:
    wt = tmp_path / "wt_repair"
    (wt / "pkg").mkdir(parents=True)
    (wt / "pkg" / "greet.py").write_text(
        "def greet(name: str) -> str:\n    return name\n",
        encoding="utf-8",
    )
    # Initial suggested_code has an intentional syntax error to trigger self-repair!
    finding = SimpleNamespace(
        id="find-syntax",
        severity="P1",
        title="Include greeting prefix",
        body_markdown="Return hello prefix.",
        file_path="pkg/greet.py",
        line_start=2,
        line_end=2,
        suggested_code="    return f'hello {name'  # broken quote",
    )

    res = await synthesize_and_verify_autofix(
        findings=[finding],
        worktree_path=wt,
        head_sha="beefcafe",
        sandbox_mode="auto",
        allow_sandbox=True,
        llm=_SelfRepairLLM(),
    )
    assert res.verification_status == "VERIFIED_PASSED"
    assert res.repair_attempts == 1
    assert "hello {name}" in res.git_apply_patch


@pytest.mark.asyncio
async def test_autofix_api_zero_trust_and_mcp_tools(tmp_path: Path) -> None:
    wt = tmp_path / "api_wt"
    (wt / "app").mkdir(parents=True)
    (wt / "app" / "math_ops.py").write_text(
        "def divide(x: int, y: int) -> float:\n    return x / y\n",
        encoding="utf-8",
    )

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
                json={"github_login": "v4_autofix_admin", "role": "admin", "seed_demo_data": False},
            )
            assert login.status_code == 200
            jwt_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            # Create a scoped Personal API Token (`drv_...`) to verify MCP read access + push-branch block
            tok_resp = await client.post(
                "/api/auth/api-tokens",
                headers=jwt_headers,
                json={"name": "v4-mcp-test", "scopes": ["read", "review", "triage"]},
            )
            assert tok_resp.status_code == 200
            drv_token = tok_resp.json()["token"]

            db = DatabaseManager(PG_URL)
            try:
                async with db.session() as sess:
                    user = (
                        await sess.execute(
                            User.__table__.select().where(User.github_login == "v4_autofix_admin")
                        )
                    ).first()
                    assert user is not None
                    uid = user.id
                    ts = int(datetime.now(UTC).timestamp())
                    repo = Repository(
                        tenant_id=uid,
                        owner="v4fix",
                        name=f"fixrepo-{ts}",
                        full_name=f"v4fix/fixrepo-{ts}",
                        default_branch="main",
                        pack_id="generic",
                        is_community_shared=True,
                    )
                    sess.add(repo)
                    await sess.flush()
                    pr = PullRequestRecord(
                        repository_id=repo.id,
                        pr_number=88,
                        title="Safe divide",
                        author_login="v4_autofix_admin",
                        state="open",
                        head_sha="11223344",
                        head_branch="feat/safe-div",
                        base_branch="main",
                        maintainer_can_modify=True,
                    )
                    sess.add(pr)
                    ws = Workspace(
                        tenant_id=uid,
                        repository_id=repo.id,
                        pr_number=88,
                        status=WorkspaceStatus.SUSPENDED.value,
                        worktree_path=str(wt),
                    )
                    sess.add(ws)
                    run = ReviewRun(
                        tenant_id=uid,
                        repository_id=repo.id,
                        pr_number=88,
                        pr_title=pr.title,
                        pr_author=pr.author_login,
                        head_sha="11223344",
                        previous_head_sha="00112233",
                        incremental_diff="diff --git a/app/math_ops.py b/app/math_ops.py\n",
                        prior_verifications_json=[
                            {
                                "prior_finding_id": "prev-1",
                                "status": "VERIFIED_FIXED",
                                "evidence_summary": "Fixed guard.",
                            }
                        ],
                        status=ReviewStatus.COMPLETED.value,
                        completed_at=datetime.now(UTC),
                    )
                    sess.add(run)
                    await sess.flush()
                    finding = ReviewFinding(
                        review_run_id=run.id,
                        tenant_id=uid,
                        rule_id="AI-REVIEW-501",
                        severity="P0",
                        title="Zero division risk",
                        body_markdown="Check y == 0",
                        file_path="app/math_ops.py",
                        line_start=2,
                        line_end=2,
                        suggested_code="    if y == 0:\n        return 0.0\n    return x / y",
                        status=FindingStatus.PENDING.value,
                        resolution_status=FindingResolutionStatus.OPEN.value,
                    )
                    sess.add(finding)
                    await sess.flush()
                    pr_id, run_id, finding_id = pr.id, run.id, finding.id

                # 1. Verify autofix patch via API
                ver_resp = await client.post(
                    f"/api/prs/{pr_id}/autofix/verify",
                    headers=jwt_headers,
                    json={"finding_ids": [finding_id], "run_id": run_id, "allow_sandbox": True},
                )
                assert ver_resp.status_code == 200
                patch = ver_resp.json()["patch"]
                assert patch["verification_status"] == "VERIFIED_PASSED"
                assert "+    if y == 0:" in patch["git_apply_patch"]
                patch_id = patch["id"]

                # 2. Apply verified suggestion back to finding
                apply_resp = await client.post(
                    f"/api/prs/{pr_id}/autofix/{patch_id}/apply-suggestions",
                    headers=jwt_headers,
                )
                assert apply_resp.status_code == 200
                assert apply_resp.json()["suggestion_verified"] is True

                async with db.session() as sess:
                    refreshed = await sess.get(ReviewFinding, finding_id)
                    assert refreshed is not None
                    assert refreshed.suggestion_verified is True
                    assert refreshed.suggestion_verified_patch_id == patch_id

                # 3. Zero-Trust guard: Personal API Token (`drv_...`) MUST be rejected on push-branch!
                blocked_push = await client.post(
                    f"/api/prs/{pr_id}/autofix/{patch_id}/push-branch",
                    headers={"Authorization": f"Bearer {drv_token}"},
                    json={"confirm_push": True},
                )
                assert blocked_push.status_code == 403

                # 4. MCP Client read tools (`get_round_verifications` & `get_verified_patches`) work with `drv_...` token!
                mcp_client = RemoteDeepReviewerClient(
                    base_url="http://test",
                    api_token=drv_token,
                    transport=transport,
                )
                rv = await mcp_client.get_round_verifications(pr_id)
                assert rv["ok"] is True
                assert rv["count"] == 1
                assert rv["has_incremental_diff"] is True

                vp = await mcp_client.get_verified_patches(pr_id)
                assert vp["ok"] is True
                assert vp["count"] == 1
                assert vp["patches"][0]["verification_status"] == "VERIFIED_PASSED"
            finally:
                await db.close()
