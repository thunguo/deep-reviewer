"""DeepReviewer v5.0 Slice 2 tests: 3-Stream Human Signal Capture, Structured Memory Approval, Token-Capped AGENTS.md & $0 checks.yaml Promotion."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.agent.team_learning import (
    draft_candidate_check_yaml,
    render_active_memories_to_agents_md,
)
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    DatabaseManager,
    FindingResolutionStatus,
    FindingStatus,
    PullRequestRecord,
    Repository,
    RepoSkillProfile,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    TeamMemoryEntry,
    User,
)

PG_URL = os.getenv(
    "DEEPREVIEWER_TEST_PG_URL",
    "postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/deepreviewer",
)


def test_draft_candidate_check_yaml_and_bounded_agents_md_render() -> None:
    yaml_str = draft_candidate_check_yaml(
        title="Ban `fmt.Println(` in production packages",
        rule_summary="Always use structured logger instead of `fmt.Println(`.",
        path_glob="pkg/tx/**",
        kind="team_convention",
        severity="P1",
    )
    assert "added_line_regex" in yaml_str
    assert "pkg/tx/**" in yaml_str

    entries = [
        TeamMemoryEntry(
            tenant_id="u1",
            repository_id="r1",
            kind="team_convention",
            title=f"Rule {i}",
            rule_summary="X" * 400,
            path_glob="pkg/tx/**",
            evidence_count=i,
            status="ACTIVE",
        )
        for i in range(1, 35)
    ]
    rendered = render_active_memories_to_agents_md(entries, max_chars=2500)
    assert len(rendered) <= 2500
    assert "omitted to stay within token cap" in rendered


@pytest.mark.asyncio
async def test_team_learning_full_loop_signal_dryrun_and_promote(tmp_path: Path) -> None:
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
                json={"github_login": "v5_learn_admin", "role": "admin", "seed_demo_data": False},
            )
            assert login.status_code == 200
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            db = DatabaseManager(PG_URL)
            try:
                async with db.session() as sess:
                    user = (
                        await sess.execute(
                            User.__table__.select().where(User.github_login == "v5_learn_admin")
                        )
                    ).first()
                    assert user is not None
                    uid = user.id
                    ts = int(datetime.now(UTC).timestamp())
                    repo = Repository(
                        tenant_id=uid,
                        owner="v5learn",
                        name=f"learnrepo-{ts}",
                        full_name=f"v5learn/learnrepo-{ts}",
                        default_branch="main",
                        pack_id="generic",
                        is_community_shared=True,
                    )
                    sess.add(repo)
                    await sess.flush()
                    pr = PullRequestRecord(
                        repository_id=repo.id,
                        pr_number=601,
                        title="Add payment handler",
                        author_login="v5_learn_admin",
                        state="open",
                        head_sha="601aaa",
                        base_branch="main",
                        raw_diff_cache=(
                            "diff --git a/pkg/pay/handler.py b/pkg/pay/handler.py\n"
                            "--- a/pkg/pay/handler.py\n"
                            "+++ b/pkg/pay/handler.py\n"
                            "@@ -1,1 +1,3 @@\n"
                            " def pay():\n"
                            "+    print('debug secret')\n"
                            "+    return True\n"
                        ),
                    )
                    sess.add(pr)
                    run = ReviewRun(
                        tenant_id=uid,
                        repository_id=repo.id,
                        pr_number=601,
                        pr_title=pr.title,
                        pr_author=pr.author_login,
                        head_sha="601aaa",
                        raw_diff=pr.raw_diff_cache,
                        status=ReviewStatus.COMPLETED.value,
                        completed_at=datetime.now(UTC),
                    )
                    sess.add(run)
                    await sess.flush()
                    ai_finding = ReviewFinding(
                        review_run_id=run.id,
                        tenant_id=uid,
                        rule_id="AI-REVIEW-701",
                        severity="P1",
                        title="Original AI phrasing",
                        body_markdown="Original AI body",
                        file_path="pkg/pay/handler.py",
                        line_start=2,
                        source_agent="chief_reviewer",
                        status=FindingStatus.PENDING.value,
                        resolution_status=FindingResolutionStatus.OPEN.value,
                    )
                    sess.add(ai_finding)
                    await sess.flush()
                    repo_id, pr_id, ai_finding_id = repo.id, pr.id, ai_finding.id

                # 1. Human pre-publish edit creates PROPOSED TeamMemoryEntry (Signal #2)
                edit_resp = await client.patch(
                    f"/api/prs/{pr_id}/findings/{ai_finding_id}",
                    headers=headers,
                    json={"title": "Avoid `print(` debug statements in payment handlers"},
                )
                assert edit_resp.status_code == 200

                # 2. Human manual finding creates PROPOSED TeamMemoryEntry with auto-drafted checks.yaml (Signal #3)
                man_resp = await client.post(
                    f"/api/prs/{pr_id}/findings",
                    headers=headers,
                    json={
                        "file_path": "pkg/pay/handler.py",
                        "line_start": 2,
                        "severity": "P1",
                        "title": "Ban `print(` in payment code",
                        "body_markdown": "Use `logger.info` instead of `print(`.",
                    },
                )
                assert man_resp.status_code == 201

                # 3. List proposed memory entries
                list_resp = await client.get(f"/api/repos/{repo_id}/memory/entries", headers=headers)
                assert list_resp.status_code == 200
                entries = list_resp.json()["entries"]
                assert len(entries) >= 2
                ban_entry = next(e for e in entries if "Ban `print(`" in e["title"])
                assert ban_entry["status"] == "PROPOSED"
                assert "added_line_regex" in ban_entry["candidate_check_yaml"]

                # 4. Approve entry -> transitions to ACTIVE & syncs AGENTS.md
                app_resp = await client.post(
                    f"/api/repos/{repo_id}/memory/entries/{ban_entry['id']}/review",
                    headers=headers,
                    json={"action": "approve"},
                )
                assert app_resp.status_code == 200
                assert app_resp.json()["entry"]["status"] == "ACTIVE"
                assert app_resp.json()["rendered_agents_md_chars"] > 40

                # 5. $0 Dry-Run Preview against recent PR diffs in DB -> MUST hit PR #601!
                prev_resp = await client.post(
                    f"/api/repos/{repo_id}/memory/entries/{ban_entry['id']}/preview-promotion",
                    headers=headers,
                    json={"max_prs": 10},
                )
                assert prev_resp.status_code == 200
                prev_data = prev_resp.json()
                assert prev_data["valid_yaml"] is True
                assert prev_data["prs_scanned"] >= 1
                assert prev_data["matched_prs_count"] >= 1

                # 6. Human-confirmed 1-click Promote to checks.yaml
                prom_resp = await client.post(
                    f"/api/repos/{repo_id}/memory/entries/{ban_entry['id']}/promote-check",
                    headers=headers,
                    json={},
                )
                assert prom_resp.status_code == 200
                assert prom_resp.json()["entry"]["status"] == "PROMOTED_TO_CHECK"
                assert prom_resp.json()["promoted_check_id"]

                async with db.session() as sess:
                    prof = (
                        await sess.execute(
                            RepoSkillProfile.__table__.select().where(
                                RepoSkillProfile.repository_id == repo_id
                            )
                        )
                    ).first()
                    assert prof is not None
                    assert prom_resp.json()["promoted_check_id"] in (prof.checks_yaml or "")

                # 7. Mine merged/reviewed PRs endpoint succeeds cleanly
                mine_resp = await client.post(
                    f"/api/repos/{repo_id}/memory/mine-prs", headers=headers
                )
                assert mine_resp.status_code == 200
                assert mine_resp.json()["ok"] is True
            finally:
                await db.close()
