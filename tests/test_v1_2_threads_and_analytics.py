"""v1.2 M3 tests: GitHub Review Thread reply/resolve/AI draft reply + Maintainer Quality & Cost Analytics API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    FindingResolutionStatus,
    FindingStatus,
    MergeVerdict,
    PullRequestRecord,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    User,
)
from reviewer_core.sandbox import LocalWorktreeRuntime

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
M3_DB_NAME = "deepreviewer_v1_2_m3_test"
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
async def test_review_thread_reply_resolve_draft_and_analytics_summary(
    tmp_path: Path,
) -> None:
    """Verify inline thread reply, resolve/unresolve, AI draft reply, and accurate Analytics aggregation + RBAC."""
    _reset_db()
    settings = Settings(
        database_url=M3_SA_URI,
        langgraph_pg_uri=M3_PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "ws",
        git_mirror_root_dir=tmp_path / "mirrors",
        enable_dev_auth=True,
        admin_github_logins="metrics-admin",
        sub2api_api_key="",
    )
    app = create_app(
        settings=settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False
    )

    async with LifespanManager(app):
        container = app.state.container
        now = datetime.now(UTC)
        async with container.db.session() as sess:
            admin = User(
                github_id=93001,
                github_login="metrics-admin",
                name="Metrics Admin",
                role="admin",
            )
            contrib = User(
                github_id=93002,
                github_login="ext-dev",
                name="External Dev",
                role="contributor",
            )
            sess.add_all([admin, contrib])
            await sess.flush()

            repo = Repository(
                tenant_id=admin.id,
                owner="acme",
                name="core-engine",
                full_name="acme/core-engine",
                clone_url="https://github.com/acme/core-engine.git",
                review_language="en",
                is_community_shared=True,
            )
            sess.add(repo)
            await sess.flush()

            pr = PullRequestRecord(
                repository_id=repo.id,
                pr_number=77,
                title="Refactor connection pool timeout",
                author_login="ext-dev",
                state="open",
                base_branch="main",
                head_branch="fix/pool",
                base_sha="1111aaaa",
                head_sha="2222bbbb",
                html_url="https://github.com/acme/core-engine/pull/77",
                timeline_json={
                    "unresolved_threads_count": 1,
                    "events": [],
                    "review_threads": [
                        {
                            "id": "PRRT_kwDO_test_thread_1",
                            "path": "pkg/pool.py",
                            "line": 42,
                            "is_resolved": False,
                            "is_outdated": False,
                            "comments": [
                                {
                                    "id": "PRRC_1",
                                    "author": "ext-dev",
                                    "body": "Is a 5s timeout safe here?",
                                    "created_at": now.isoformat(),
                                    "url": "https://github.com/acme/core-engine/pull/77#discussion_r1",
                                }
                            ],
                        }
                    ],
                },
            )
            sess.add(pr)
            await sess.flush()

            run1 = ReviewRun(
                tenant_id=admin.id,
                repository_id=repo.id,
                pr_number=77,
                pr_title=pr.title,
                pr_author="ext-dev",
                pr_url=pr.html_url,
                status=ReviewStatus.COMPLETED.value,
                merge_verdict=MergeVerdict.NEEDS_AUTHOR_CHANGES.value,
                estimated_cost_usd=0.125,
                token_usage_json={
                    "total_tokens": 18000,
                    "cache_hit_rate": 0.65,
                    "estimated_cost_usd": 0.125,
                },
                started_at=now - timedelta(seconds=45),
                completed_at=now,
                created_at=now,
            )
            run2 = ReviewRun(
                tenant_id=admin.id,
                repository_id=repo.id,
                pr_number=78,
                pr_title="Add health endpoint",
                pr_author="ext-dev",
                pr_url="https://github.com/acme/core-engine/pull/78",
                status=ReviewStatus.COMPLETED.value,
                merge_verdict=MergeVerdict.READY_TO_MERGE.value,
                estimated_cost_usd=0.045,
                token_usage_json={
                    "total_tokens": 6000,
                    "cache_hit_rate": 0.85,
                    "estimated_cost_usd": 0.045,
                },
                started_at=now - timedelta(seconds=25),
                completed_at=now,
                created_at=now,
            )
            sess.add_all([run1, run2])
            await sess.flush()

            f1 = ReviewFinding(
                review_run_id=run1.id,
                tenant_id=admin.id,
                rule_id="SEC-TIMEOUT",
                severity="P0",
                category="security",
                title="Missing upper bound on pool timeout",
                body_markdown="Clamp timeout <= 30s.",
                file_path="pkg/pool.py",
                line_start=42,
                status=FindingStatus.PUBLISHED.value,
                resolution_status=FindingResolutionStatus.ADDRESSED.value,
                source_agent="deep_reviewer",
            )
            f2 = ReviewFinding(
                review_run_id=run1.id,
                tenant_id=admin.id,
                rule_id="STYLE-NOISY",
                severity="P2",
                category="style",
                title="Nitpick variable name",
                body_markdown="Rename x.",
                file_path="pkg/pool.py",
                line_start=50,
                status=FindingStatus.FALSE_POSITIVE.value,
                resolution_status=FindingResolutionStatus.FALSE_POSITIVE.value,
                source_agent="deep_reviewer",
            )
            f3 = ReviewFinding(
                review_run_id=run1.id,
                tenant_id=admin.id,
                rule_id="HUMAN-REVIEW",
                severity="P1",
                category="human_review",
                title="Add metrics counter",
                body_markdown="Please expose timeout counter.",
                file_path="pkg/pool.py",
                line_start=55,
                status=FindingStatus.PUBLISHED.value,
                resolution_status=FindingResolutionStatus.OPEN.value,
                source_agent="human:@metrics-admin",
            )
            sess.add_all([f1, f2, f3])
            await sess.flush()
            pr_id, repo_id = pr.id, repo.id

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            admin_tok = (
                await client.post(
                    "/api/auth/dev-login",
                    json={"github_login": "metrics-admin", "seed_demo_data": False},
                )
            ).json()["access_token"]
            contrib_tok = (
                await client.post(
                    "/api/auth/dev-login",
                    json={
                        "github_login": "ext-dev",
                        "role": "contributor",
                        "seed_demo_data": False,
                    },
                )
            ).json()["access_token"]
            admin_h = {"Authorization": f"Bearer {admin_tok}"}
            contrib_h = {"Authorization": f"Bearer {contrib_tok}"}

            # 1. AI Draft Reply generates an English draft (matching repo review_language="en") without posting
            r_draft = await client.post(
                f"/api/prs/{pr_id}/threads/PRRT_kwDO_test_thread_1/draft-reply",
                headers=admin_h,
                json={"instruction": "Suggest 10s default"},
            )
            assert r_draft.status_code == 200, r_draft.text
            assert r_draft.json()["language"] == "en"
            assert len(r_draft.json()["draft_markdown"]) > 15

            # 2. Reply to thread appends comment to timeline_json
            r_reply = await client.post(
                f"/api/prs/{pr_id}/threads/PRRT_kwDO_test_thread_1/reply",
                headers=admin_h,
                json={"body": "10s default with 30s cap looks solid!"},
            )
            assert r_reply.status_code == 200, r_reply.text
            assert r_reply.json()["acted_as_github_login"] == "metrics-admin"

            # 3. Resolve thread updates is_resolved & unresolved_threads_count -> 0
            r_res = await client.post(
                f"/api/prs/{pr_id}/threads/PRRT_kwDO_test_thread_1/resolve",
                headers=admin_h,
                json={"resolved": True},
            )
            assert r_res.status_code == 200, r_res.text
            assert r_res.json()["is_resolved"] is True

            async with container.db.session() as sess:
                pr_after = await sess.get(PullRequestRecord, pr_id)
                assert pr_after is not None
                th = pr_after.timeline_json["review_threads"][0]
                assert th["is_resolved"] is True
                assert len(th["comments"]) == 2
                assert pr_after.timeline_json["unresolved_threads_count"] == 0

            # 4. Analytics RBAC: contributor gets 403
            r_an_forb = await client.get("/api/analytics/summary", headers=contrib_h)
            assert r_an_forb.status_code == 403

            # 5. Analytics summary math for admin
            r_an = await client.get(
                f"/api/analytics/summary?repository_id={repo_id}&days=30",
                headers=admin_h,
            )
            assert r_an.status_code == 200, r_an.text
            an = r_an.json()
            assert an["total_reviews"] == 2
            assert an["completed_reviews"] == 2
            assert an["avg_duration_seconds"] == 35.0
            assert an["total_cost_usd"] == pytest.approx(0.17, rel=1e-3)
            assert an["total_tokens"] == 24000
            assert an["avg_cache_hit_rate"] == pytest.approx(0.75, rel=1e-3)
            fs = an["findings_summary"]
            assert fs["total"] == 3
            assert fs["published"] == 2
            assert fs["false_positive"] == 1
            assert fs["human_manual"] == 1
            assert fs["ai_generated"] == 2
            assert fs["adoption_rate"] == pytest.approx(2 / 3, rel=1e-2)
            assert fs["false_positive_rate"] == pytest.approx(1 / 3, rel=1e-2)
            assert an["severity_counts"] == {"P0": 1, "P1": 1, "P2": 1}
            assert len(an["rule_leaderboard"]) == 3
            assert len(an["daily_series"]) == 30
