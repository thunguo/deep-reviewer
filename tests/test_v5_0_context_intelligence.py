"""DeepReviewer v5.0 Slice 1 tests: Alembic 0011, Linked Issue Compliance, CODEOWNERS, Git 90d Hotspots, SARIF 2.1.0 Ingestion & MCP Context Signals."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.agent.context_intelligence import (
    compute_git_hotspots,
    evaluate_issue_compliance,
    extract_linked_issue_refs,
    match_codeowners_for_paths,
    parse_sarif_2_1_0_alerts,
    user_matches_codeowners,
)
from reviewer_core.cli.mcp_server import RemoteDeepReviewerClient
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    DatabaseManager,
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


def test_linked_issue_extraction_and_codeowners_last_match_wins() -> None:
    refs = extract_linked_issue_refs(
        "feat(auth): harden OAuth",
        "Fixes #123 and closes acme/security#456. Also refs #123.",
        default_repo_full_name="acme/core",
    )
    assert refs == [
        {"repo_full_name": "acme/core", "number": 123},
        {"repo_full_name": "acme/security", "number": 456},
    ]

    co_text = (
        "# Global fallback\n"
        "* @org-leads\n"
        "pkg/auth/ @alice @acme/sec-team\n"
        "*.go @golang-reviewers\n"
        "/pkg/auth/oauth.go @bob\n"
    )
    matched = match_codeowners_for_paths(
        changed_paths=["pkg/auth/oauth.go", "pkg/auth/token.py", "README.md"],
        codeowners_text=co_text,
    )
    by_owner = {m["owner"]: m["matched_files"] for m in matched}
    assert by_owner["@bob"] == ["pkg/auth/oauth.go"]
    assert by_owner["@alice"] == ["pkg/auth/token.py"]
    assert by_owner["@org-leads"] == ["README.md"]
    assert user_matches_codeowners(matched, "bob") is True
    assert user_matches_codeowners(matched, "charlie") is False


def test_git_90d_hotspots_and_sarif_2_1_0_parser(tmp_path: Path) -> None:
    repo = tmp_path / "git_hotspot_repo"
    repo.mkdir()
    env = {
        "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
        "GIT_AUTHOR_NAME": "Dev",
        "GIT_AUTHOR_EMAIL": "dev@example.com",
        "GIT_COMMITTER_NAME": "Dev",
        "GIT_COMMITTER_EMAIL": "dev@example.com",
    }
    subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)
    target = repo / "src" / "tx_engine.py"
    target.parent.mkdir(parents=True)
    for idx, msg in enumerate(
        ["feat: initial tx", "fix: race condition", "revert: rollback tx", "hotfix: lock leak"],
        start=1,
    ):
        target.write_text(f"VERSION = {idx}\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=repo, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", msg], cwd=repo, env=env, check=True)

    hotspots = compute_git_hotspots(worktree_path=repo, changed_paths=["src/tx_engine.py"])
    assert len(hotspots) == 1
    assert hotspots[0]["file_path"] == "src/tx_engine.py"
    assert hotspots[0]["commits_90d"] == 4
    assert hotspots[0]["revert_commits_90d"] == 1
    assert hotspots[0]["level"] == "high"

    sarif_doc = {
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "Semgrep",
                        "rules": [
                            {
                                "id": "python.lang.security.audit.exec-detected",
                                "shortDescription": {"text": "Avoid dynamic exec() call"},
                                "defaultConfiguration": {"level": "error"},
                            }
                        ],
                    }
                },
                "results": [
                    {
                        "ruleId": "python.lang.security.audit.exec-detected",
                        "level": "error",
                        "message": {"text": "Detected dynamic exec() on untrusted input"},
                        "locations": [
                            {
                                "physicalLocation": {
                                    "artifactLocation": {"uri": "src/tx_engine.py"},
                                    "region": {"startLine": 12, "endLine": 14},
                                }
                            }
                        ],
                    }
                ],
            }
        ],
    }
    alerts = parse_sarif_2_1_0_alerts(sarif_doc)
    assert len(alerts) == 1
    assert alerts[0]["source_agent"] == "external:semgrep"
    assert alerts[0]["severity"] == "P0"
    assert alerts[0]["file_path"] == "src/tx_engine.py"
    assert alerts[0]["line_start"] == 12


@pytest.mark.asyncio
async def test_issue_compliance_deterministic_checklist() -> None:
    issues = [
        {
            "number": 77,
            "title": "Add rate limiting and Prometheus metrics",
            "html_url": "https://github.com/acme/core/issues/77",
            "body": (
                "- [ ] Add sliding window rate limiter for login endpoint\n"
                "- [ ] Export Prometheus counter metric for throttled requests\n"
            ),
        }
    ]
    diff = (
        "diff --git a/app/rate_limit.py b/app/rate_limit.py\n"
        "+++ b/app/rate_limit.py\n"
        "+def sliding_window_rate_limiter(login_key: str) -> bool:\n"
        "+    return True\n"
    )
    checklist, missing_findings = await evaluate_issue_compliance(
        linked_issues=issues,
        pr_title="Add sliding window rate limiter for login",
        raw_diff=diff,
        changed_paths=["app/rate_limit.py"],
        llm=None,
        review_language="en",
    )
    assert len(checklist) == 2
    assert checklist[0]["status"] == "MET"
    assert checklist[1]["status"] == "MISSING"
    assert len(missing_findings) == 1
    assert missing_findings[0].rule_id == "ISSUE-REQ-MISSING-77"
    assert missing_findings[0].severity == "P1"


@pytest.mark.asyncio
async def test_alembic_0011_sarif_ingestion_owned_by_me_and_mcp_context(tmp_path: Path) -> None:
    mig = run_safe_migrate(database_url=PG_URL)
    assert mig.current_revision == "0011_v5_self_evolving_context"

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
                json={"github_login": "v5_ctx_owner", "role": "admin", "seed_demo_data": False},
            )
            assert login.status_code == 200
            jwt_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            tok_resp = await client.post(
                "/api/auth/api-tokens",
                headers=jwt_headers,
                json={"name": "v5-sarif-ci", "scopes": ["read", "review", "triage"]},
            )
            assert tok_resp.status_code == 200
            drv_token = tok_resp.json()["token"]

            db = DatabaseManager(PG_URL)
            try:
                async with db.session() as sess:
                    user = (
                        await sess.execute(
                            User.__table__.select().where(User.github_login == "v5_ctx_owner")
                        )
                    ).first()
                    assert user is not None
                    uid = user.id
                    ts = int(datetime.now(UTC).timestamp())
                    repo = Repository(
                        tenant_id=uid,
                        owner="v5ctx",
                        name=f"ctxrepo-{ts}",
                        full_name=f"v5ctx/ctxrepo-{ts}",
                        default_branch="main",
                        pack_id="generic",
                        is_community_shared=True,
                    )
                    sess.add(repo)
                    await sess.flush()
                    pr_owned = PullRequestRecord(
                        repository_id=repo.id,
                        pr_number=501,
                        title="Fixes #99: auth guard",
                        author_login="v5_ctx_owner",
                        state="open",
                        head_sha="501aaa",
                        base_branch="main",
                        codeowners_json=[{"owner": "@v5_ctx_owner", "matched_files": ["pkg/auth.py"], "matched_count": 1}],
                        git_hotspots_json=[{"file_path": "pkg/auth.py", "commits_90d": 6, "revert_commits_90d": 1, "level": "high"}],
                    )
                    pr_other = PullRequestRecord(
                        repository_id=repo.id,
                        pr_number=502,
                        title="Docs typo",
                        author_login="v5_ctx_owner",
                        state="open",
                        head_sha="502bbb",
                        base_branch="main",
                        codeowners_json=[{"owner": "@someone_else", "matched_files": ["README.md"], "matched_count": 1}],
                    )
                    sess.add_all([pr_owned, pr_other])
                    await sess.flush()
                    run = ReviewRun(
                        tenant_id=uid,
                        repository_id=repo.id,
                        pr_number=501,
                        pr_title=pr_owned.title,
                        pr_author=pr_owned.author_login,
                        head_sha="501aaa",
                        status=ReviewStatus.COMPLETED.value,
                        completed_at=datetime.now(UTC),
                    )
                    sess.add(run)
                    await sess.flush()
                    repo_id, pr_owned_id, run_id = repo.id, pr_owned.id, run.id

                # 1. Verify `owned_by_me=true` filter in GET /api/prs
                owned_resp = await client.get(
                    "/api/prs",
                    headers=jwt_headers,
                    params={"repository_id": repo_id, "owned_by_me": "true"},
                )
                assert owned_resp.status_code == 200
                prs_list = owned_resp.json()["prs"]
                assert len(prs_list) == 1
                assert prs_list[0]["id"] == pr_owned_id
                assert prs_list[0]["owned_by_viewer"] is True

                # 2. Ingest SARIF 2.1.0 using scoped Personal API Token (`drv_...`)
                sarif_resp = await client.post(
                    f"/api/prs/{pr_owned_id}/external-alerts/sarif",
                    headers={"Authorization": f"Bearer {drv_token}"},
                    json={
                        "sarif": {
                            "version": "2.1.0",
                            "runs": [
                                {
                                    "tool": {"driver": {"name": "golangci-lint"}},
                                    "results": [
                                        {
                                            "ruleId": "errcheck",
                                            "level": "warning",
                                            "message": {"text": "Error return value is not checked"},
                                            "locations": [
                                                {
                                                    "physicalLocation": {
                                                        "artifactLocation": {"uri": "pkg/auth.py"},
                                                        "region": {"startLine": 18},
                                                    }
                                                }
                                            ],
                                        }
                                    ],
                                }
                            ],
                        }
                    },
                )
                assert sarif_resp.status_code == 200
                assert sarif_resp.json()["ingested_count"] == 1
                assert sarif_resp.json()["materialized_findings"] == 1

                async with db.session() as sess:
                    ext_findings = list(
                        (
                            await sess.execute(
                                ReviewFinding.__table__.select().where(
                                    ReviewFinding.review_run_id == run_id
                                )
                            )
                        ).all()
                    )
                    assert len(ext_findings) == 1
                    assert ext_findings[0].source_agent == "external:golangci-lint"

                # 3. Verify MCP Client `get_pr_context_signals` works with `drv_...` token
                mcp_client = RemoteDeepReviewerClient(
                    base_url="http://test", api_token=drv_token, transport=transport
                )
                ctx_data = await mcp_client.get_pr_context_signals(pr_owned_id)
                assert ctx_data["ok"] is True
                assert len(ctx_data["codeowners"]) == 1
                assert len(ctx_data["git_hotspots"]) == 1
                assert len(ctx_data["external_alerts"]) == 1
            finally:
                await db.close()
