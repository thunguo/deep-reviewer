"""Tests for:
1. Concurrent double-submit race arbitration (higher-permission user wins; zero duplicate GitHub submissions).
2. Proactive background draft-only auto-review (skips Drafts, reviews new PRs & new commits as unpublished drafts).
3. Internal-only PR Semantic Digest extraction & strict isolation from GitHub-submitted summary_markdown.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepreviewer_api.main import create_app
from deepreviewer_api.publish_arbiter import PublishPriorityArbiter, compute_actor_priority_rank
from reviewer_core.agent import (
    FindingItem,
    ModelRouterFactory,
    build_pr_review_plan,
    extract_pr_digest_from_llm_markdown,
    format_preflight_facts_block,
    is_hard_deterministic_finding,
    run_proactive_auto_review_batch,
)
from reviewer_core.config import Settings
from reviewer_core.observability import TokenUsageAccumulator
from reviewer_core.persistence import (
    MergeVerdict,
    PullRequestRecord,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
)
from reviewer_core.sandbox import LocalWorktreeRuntime
from sqlalchemy import select

from pack_sdk import scan_go120_and_seata_invariants

PG_ADMIN_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
TEST_PG_URI = "postgresql://deepreviewer:deepreviewer@localhost:5432/deepreviewer_auto_test"
TEST_PG_SQLALCHEMY_URI = (
    "postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/deepreviewer_auto_test"
)


def _reset_test_db() -> None:
    with psycopg.connect(PG_ADMIN_URI, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = 'deepreviewer_auto_test' AND pid <> pg_backend_pid()"
        )
        conn.execute("DROP DATABASE IF EXISTS deepreviewer_auto_test")
        conn.execute("CREATE DATABASE deepreviewer_auto_test")


def test_extract_pr_digest_strips_block_from_github_summary() -> None:
    """Internal-only pr-digest-json MUST be stripped from summary_markdown so it is never published to GitHub."""
    llm_raw = (
        "## PR #1275 审查报告\n\n"
        "未发现 P0/P1 阻断问题。\n\n"
        "```pr-digest-json\n"
        "{\n"
        '  "scope_tag": "benchmark",\n'
        '  "intent": "为 Saga 状态机新增并发压测与失败补偿路径基准测试，量化吞吐表现。",\n'
        '  "changes": [\n'
        '    {"area": "benchmark/saga", "summary": "新增并行和补偿路径基准测试与运行说明文档", "files": ["benchmark/saga/saga_benchmark_test.go"]}\n'
        "  ],\n"
        '  "impact_note": "仅涉及压测代码与文档，无生产核心路径变更。"\n'
        "}\n"
        "```\n"
    )
    cleaned, digest = extract_pr_digest_from_llm_markdown(
        llm_raw,
        head_sha="abc1234",
        changed_paths=["benchmark/saga/saga_benchmark_test.go"],
        model="gpt-6.2-sol",
    )
    assert "pr-digest-json" not in cleaned
    assert "量化吞吐表现" not in cleaned
    assert "未发现 P0/P1 阻断问题" in cleaned
    assert digest is not None
    assert digest["status"] == "COMPLETED"
    assert digest["scope_tag"] == "benchmark"
    assert "Saga 状态机" in digest["intent"]
    assert len(digest["changes"]) == 1
    assert digest["changes"][0]["files"] == ["benchmark/saga/saga_benchmark_test.go"]


def test_token_usage_accumulator_deduplicates_and_estimates_cost() -> None:
    """Verify exact token accumulation, message_id deduplication, cache hit rate, and per-model/agent cost."""
    acc = TokenUsageAccumulator(cost_multiplier=1.0, usd_to_cny=7.2)
    assert acc.record_usage(
        model_name="gpt-6.2-sol",
        agent_name="chief_reviewer",
        input_tokens=100_000,
        cached_input_tokens=80_000,
        output_tokens=2_000,
        reasoning_tokens=500,
        message_id="msg-1",
    )
    # Duplicate message_id ignored
    assert not acc.record_usage(
        model_name="gpt-6.2-sol",
        agent_name="chief_reviewer",
        input_tokens=100_000,
        cached_input_tokens=80_000,
        output_tokens=2_000,
        message_id="msg-1",
    )
    assert acc.record_usage(
        model_name="gpt-6-luna",
        agent_name="RubricMiddleware.after_agent",
        input_tokens=10_000,
        cached_input_tokens=0,
        output_tokens=1_000,
        reasoning_tokens=400,
        message_id="msg-2",
    )
    summary = acc.to_dict()
    assert summary["total_calls"] == 2
    assert summary["input_tokens"] == 110_000
    assert summary["cached_input_tokens"] == 80_000
    assert summary["uncached_input_tokens"] == 30_000
    assert summary["output_tokens"] == 3_000
    assert summary["reasoning_tokens"] == 900
    assert summary["total_tokens"] == 113_000
    assert summary["estimated_cost_usd"] > 0
    assert summary["estimated_cost_cny"] == round(summary["estimated_cost_usd"] * 7.2, 2)
    assert "gpt-6.2-sol" in summary["by_model"]
    assert "rubric_grader" in summary["by_agent"]


def test_pr_risk_tiering_planner_and_preflight_facts() -> None:
    """Verify 3-tier cost-aware PR routing, selective subagent mounting, and effort escalation."""
    # Tier 1: Benchmark/docs only, no conflict -> skips tx-invariant, e2e, rubric!
    p1 = build_pr_review_plan(
        pack_id="seata-go",
        changed_paths=["benchmark/saga/saga_benchmark_test.go", "benchmark/saga/README.md"],
        diff_chars=18_000,
        has_conflict=False,
        ci_summary={"failing_count": 0},
        static_findings_count=0,
    )
    assert p1.tier == "tier1_light"
    assert "tx-invariant-reviewer" not in p1.enabled_subagents
    assert "e2e-and-chaos-engineer" not in p1.enabled_subagents
    assert p1.enable_rubric is False
    assert p1.tool_evict_tokens == 1800

    # Tier 2: Multi-file non-core production change, CI already diagnosed -> no ci specialist, no high effort
    p2 = build_pr_review_plan(
        pack_id="seata-go",
        changed_paths=[
            "pkg/util/log/logging.go",
            "pkg/util/log/formatter.go",
            "pkg/util/log/logging_test.go",
        ],
        diff_chars=2_200,
        has_conflict=False,
        ci_summary={"failing_count": 1, "ai_diagnosis": {"status": "COMPLETED", "markdown": "root cause"}},
        static_findings_count=0,
    )
    assert p2.tier == "tier2_standard"
    assert "ci-and-conflict-specialist" not in p2.enabled_subagents
    assert p2.invariant_effort_override is None
    assert p2.enable_rubric is False

    # Tier 3: Multi-file core AT undo_log & RM surgery -> mounts tx-invariant + e2e + ci specialist
    heavy_tx_diff = (
        "diff --git a/pkg/datasource/sql/undo/builder/mysql_update_undo_log_builder.go "
        "b/pkg/datasource/sql/undo/builder/mysql_update_undo_log_builder.go\n"
        "--- a/pkg/datasource/sql/undo/builder/mysql_update_undo_log_builder.go\n"
        "+++ b/pkg/datasource/sql/undo/builder/mysql_update_undo_log_builder.go\n"
        "@@ -1,1 +1,270 @@\n"
        "+func lockAndRollback(mu sync.Mutex) { go func() { _ = mu }() }\n"
        + "".join(f"+var line{i} = {i}\n" for i in range(269))
    )
    p3 = build_pr_review_plan(
        pack_id="seata-go",
        changed_paths=[
            "pkg/datasource/sql/undo/builder/mysql_update_undo_log_builder.go",
            "pkg/rm/tcc/tcc_service.go",
            "pkg/rm/xa/xa_manager.go",
        ],
        diff_chars=len(heavy_tx_diff),
        has_conflict=True,
        ci_summary={"failing_count": 1},
        static_findings_count=1,
        raw_diff=heavy_tx_diff,
    )
    assert p3.tier == "tier3_core_tx"
    assert p3.invariant_effort_override == "high"
    assert "tx-invariant-reviewer" in p3.enabled_subagents
    assert "e2e-and-chaos-engineer" in p3.enabled_subagents
    assert "ci-and-conflict-specialist" in p3.enabled_subagents

    # Preflight facts block embeds CI diagnosis & vet/test output
    facts = format_preflight_facts_block(
        pack_id="seata-go",
        changed_paths=["pkg/util/log/logging.go"],
        static_findings=[],
        affected_symbols={"pkg/util/log/logging.go": ["func Init()"]},
        ci_summary={"ai_diagnosis": {"status": "COMPLETED", "markdown": "lint failed on goimports"}},
        go_vet_output="VET_EXIT=0",
        go_test_output="ok pkg/util/log 0.1s",
        plan=p2,
    )
    assert "<precomputed_facts>" in facts
    assert "lint failed on goimports" in facts
    assert "VET_EXIT=0" in facts

    # Verify prompt_cache_key (effort-isolated) & effort_override reach ChatOpenAI cleanly
    rf = ModelRouterFactory.from_settings(
        Settings(
            sub2api_base_url="https://api.example.com/v1",
            sub2api_api_key="sk-test",
            model_invariant_reviewer="openai:gpt-6.2-sol@medium",
        )
    )
    m_hi = rf.build_model("invariant_reviewer", effort_override="high", prompt_cache_key="deepreviewer:seata-go:inv")
    assert getattr(m_hi, "reasoning_effort", None) == "high"
    assert (getattr(m_hi, "extra_body", None) or {}).get("prompt_cache_key") == "deepreviewer:seata-go:inv:high"

    # Heuristic vs hard deterministic classification & _test.go exclusion for SEATA-TX-004
    assert (
        scan_go120_and_seata_invariants(
            "pkg/integration/grpc/grpc_transaction_interceptor_test.go",
            [(358, "ctx = metadata.NewOutgoingContext(ctx, md)")],
        )
        == []
    )
    prod_hits = scan_go120_and_seata_invariants(
        "pkg/integration/grpc/grpc_transaction_interceptor.go",
        [(41, "ctx = metadata.NewOutgoingContext(ctx, md)")],
    )
    assert len(prod_hits) == 1 and prod_hits[0].rule_id == "SEATA-TX-004"

    hard_item = FindingItem(
        rule_id="SEATA-GO120-001",
        severity="P0",
        category="go120_compatibility",
        title="Go 1.20 break",
        body_markdown="slices import",
    )
    suspect_item = FindingItem(
        rule_id="SEATA-TX-004",
        severity="P1",
        category="distributed_tx_invariant",
        title="NewOutgoingContext suspect",
        body_markdown="verify in context",
    )
    assert is_hard_deterministic_finding(hard_item) is True
    assert is_hard_deterministic_finding(suspect_item) is False


@pytest.mark.asyncio
async def test_publish_arbiter_orders_higher_permission_first() -> None:
    """When lower-permission arrives slightly earlier inside the coalescing window, higher-permission still enters first."""
    arbiter = PublishPriorityArbiter(coalesce_ms=120.0)
    order: list[str] = []

    async def worker(name: str, gh_perm: str, role: str, start_delay: float) -> None:
        if start_delay:
            await asyncio.sleep(start_delay)
        async with arbiter.hold("run:42", github_repo_perm=gh_perm, platform_role=role):
            order.append(name)
            await asyncio.sleep(0.02)

    assert compute_actor_priority_rank(
        github_repo_perm="write", platform_role="admin"
    ) > compute_actor_priority_rank(
        github_repo_perm="triage", platform_role="maintainer"
    )

    await asyncio.gather(
        worker("low-perm-maintainer", "triage", "maintainer", 0.0),
        worker("high-perm-admin", "write", "admin", 0.02),
    )
    assert order == ["high-perm-admin", "low-perm-maintainer"]


@pytest.mark.asyncio
async def test_concurrent_publish_race_higher_permission_wins_and_no_duplicates(
    tmp_path: Path,
) -> None:
    """Simultaneous POST /api/reviews/{run_id}/publish by @seata-admin (write/admin) and @seata-maintainer (triage/maintainer):
    - Exactly ONE succeeds (200), belonging to @seata-admin
    - The lower-permission caller gets 409 naming @seata-admin
    - PR list exposes has_unpublished_review_draft=True before publish and False + latest_published_by_login='seata-admin' after.
    """
    _reset_test_db()
    settings = Settings(
        database_url=TEST_PG_SQLALCHEMY_URI,
        langgraph_pg_uri=TEST_PG_URI,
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
        container = app.state.container
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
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
            admin_headers = {"Authorization": f"Bearer {admin_login['access_token']}"}
            maint_headers = {"Authorization": f"Bearer {maint_login['access_token']}"}

            # Create an unpublished auto-reviewed Draft Run on the seeded repository
            async with container.db.session() as sess:
                repo = (await sess.execute(select(Repository).limit(1))).scalar_one()
                pr = PullRequestRecord(
                    repository_id=repo.id,
                    pr_number=2999,
                    title="fix(tcc): guard typed-nil reflection panic",
                    body="Prevent panic on typed-nil pointers.",
                    author_login="contributor-ai",
                    state="open",
                    draft=False,
                    html_url="https://github.com/apache/incubator-seata-go/pull/2999",
                    base_branch="master",
                    base_sha="base0001",
                    head_branch="fix/tcc-nil",
                    head_sha="head0001",
                    raw_diff_cache=(
                        "diff --git a/pkg/rm/tcc/tcc_service.go b/pkg/rm/tcc/tcc_service.go\n"
                        "--- a/pkg/rm/tcc/tcc_service.go\n"
                        "+++ b/pkg/rm/tcc/tcc_service.go\n"
                        "@@ -10,2 +10,3 @@ package tcc\n"
                        " func check() {\n"
                        "+\treturn\n"
                        " }\n"
                    ),
                    pr_digest_json={
                        "status": "COMPLETED",
                        "head_sha": "head0001",
                        "scope_tag": "bugfix",
                        "intent": "修复 TCC 反射解析 typed-nil 引发的 panic。",
                        "changes": [
                            {
                                "area": "pkg/rm/tcc",
                                "summary": "补充指针类型与 nil 校验",
                                "files": ["pkg/rm/tcc/tcc_service.go"],
                            }
                        ],
                        "impact_note": "仅影响 TCC 服务注册反射入口。",
                    },
                )
                sess.add(pr)
                await sess.flush()

                run = ReviewRun(
                    tenant_id=repo.tenant_id,
                    repository_id=repo.id,
                    triggered_by_login="auto-reviewer",
                    pr_number=2999,
                    pr_title=pr.title,
                    pr_author=pr.author_login,
                    pr_body=pr.body,
                    pr_url=pr.html_url,
                    base_branch="master",
                    base_sha="base0001",
                    head_sha="head0001",
                    trigger_source="auto_new_pr",
                    status=ReviewStatus.COMPLETED.value,
                    merge_verdict=MergeVerdict.READY_WITH_MINOR_NITS.value,
                    summary_markdown="## PR #2999 审查总结\n\n逻辑清晰，仅有一条细节建议。",
                    pr_digest_json=pr.pr_digest_json,
                    completed_at=datetime.now(UTC),
                )
                sess.add(run)
                await sess.flush()
                finding = ReviewFinding(
                    review_run_id=run.id,
                    tenant_id=repo.tenant_id,
                    rule_id="SEATA-TCC-01",
                    severity="P2",
                    category="code_review",
                    title="建议补充 typed-nil 单元测试用例",
                    body_markdown="请在 `tcc_service_test.go` 增加边界用例。",
                    file_path="pkg/rm/tcc/tcc_service.go",
                    line_start=11,
                    line_end=11,
                )
                sess.add(finding)
                await sess.flush()
                pr_id = pr.id
                run_id = run.id
                finding_id = finding.id

            # Before publish: PR shows has_unpublished_review_draft=True and internal digest present
            before_list = (await client.get("/api/prs", headers=admin_headers)).json()["prs"]
            target_before = next(p for p in before_list if p["id"] == pr_id)
            assert target_before["has_unpublished_review_draft"] is True
            assert target_before["latest_trigger_source"] == "auto_new_pr"
            assert target_before["latest_published_by_login"] is None
            assert target_before["pr_digest"]["intent"].startswith("修复 TCC")

            # Launch concurrent publish calls (maintainer starts 15ms earlier, admin has higher permission)
            async def maint_click() -> httpx.Response:
                return await client.post(
                    f"/api/reviews/{run_id}/publish",
                    headers=maint_headers,
                    json={"finding_ids": [finding_id], "event": "COMMENT"},
                )

            async def admin_click() -> httpx.Response:
                await asyncio.sleep(0.015)
                return await client.post(
                    f"/api/reviews/{run_id}/publish",
                    headers=admin_headers,
                    json={"finding_ids": [finding_id], "event": "COMMENT"},
                )

            maint_resp, admin_resp = await asyncio.gather(maint_click(), admin_click())

            assert admin_resp.status_code == 200, admin_resp.text
            assert admin_resp.json()["acted_as_github_login"] == "seata-admin"
            assert maint_resp.status_code == 409, maint_resp.text
            assert "@seata-admin" in maint_resp.json()["detail"]

            # After publish: draft flag flips to False and submitter attribution is locked to @seata-admin
            after_list = (await client.get("/api/prs", headers=maint_headers)).json()["prs"]
            target_after = next(p for p in after_list if p["id"] == pr_id)
            assert target_after["has_unpublished_review_draft"] is False
            assert target_after["latest_published_by_login"] == "seata-admin"


@pytest.mark.asyncio
async def test_proactive_auto_review_skips_drafts_and_reviews_new_commits_as_draft_only(
    tmp_path: Path,
) -> None:
    """Verify proactive background auto-reviewer:
    1. Skips Draft PRs
    2. Reviews open non-Draft unreviewed PRs as unpublished Draft (`published_at is None`, `trigger_source == 'auto_new_pr'`)
    3. Skips already-reviewed unchanged commits on subsequent ticks
    4. Automatically reviews new commits (`head_sha` changed) as `auto_new_commit` Draft.
    """
    _reset_test_db()
    settings = Settings(
        database_url=TEST_PG_SQLALCHEMY_URI,
        langgraph_pg_uri=TEST_PG_URI,
        dbos_database_url="",
        sandbox_driver="local_worktree",
        workspace_root_dir=tmp_path / "workspaces",
        git_mirror_root_dir=tmp_path / "mirrors",
        admin_github_logins="seata-admin",
        enable_dev_auth=True,
        sub2api_api_key="",
        auto_review_enabled=True,
        auto_review_batch_size=5,
        auto_review_stagger_seconds=0.0,
    )
    app = create_app(
        settings=settings, runtime_override=LocalWorktreeRuntime(), launch_dbos=False
    )

    class _StubOrchestrator:
        def __init__(self) -> None:
            self.executed: list[tuple[int, str, str]] = []

        async def execute_review_run(
            self,
            session: Any,
            *,
            review_run: ReviewRun,
            repository: Repository,
            **kwargs: Any,
        ) -> ReviewRun:
            review_run.status = ReviewStatus.COMPLETED.value
            review_run.merge_verdict = MergeVerdict.READY_TO_MERGE.value
            review_run.summary_markdown = f"Auto draft review for PR #{review_run.pr_number}"
            review_run.completed_at = datetime.now(UTC)
            await session.flush()
            self.executed.append(
                (review_run.pr_number, review_run.trigger_source, review_run.head_sha or "")
            )
            return review_run

    async with LifespanManager(app):
        container = app.state.container
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            await client.post(
                "/api/auth/dev-login",
                json={"github_login": "seata-admin", "seed_demo_data": True},
            )

        async with container.db.session() as sess:
            repo = (await sess.execute(select(Repository).limit(1))).scalar_one()
            # Clear seeded PRs to test exact selection determinism
            existing_prs = list((await sess.execute(select(PullRequestRecord))).scalars().all())
            for p in existing_prs:
                await sess.delete(p)
            existing_runs = list((await sess.execute(select(ReviewRun))).scalars().all())
            for r in existing_runs:
                await sess.delete(r)
            await sess.flush()

            historical_pr = PullRequestRecord(
                repository_id=repo.id,
                pr_number=3100,
                title="feat(historical): old pre-existing PR should NOT be auto-backfilled",
                author_login="legacy",
                state="open",
                draft=False,
                head_sha="legacy_sha_1",
                auto_review_eligible_reason=None,
            )
            draft_pr = PullRequestRecord(
                repository_id=repo.id,
                pr_number=3101,
                title="[WIP] draft PR should be skipped",
                author_login="alice",
                state="open",
                draft=True,
                head_sha="draft_sha_1",
                auto_review_eligible_reason=None,
            )
            ready_pr = PullRequestRecord(
                repository_id=repo.id,
                pr_number=3102,
                title="fix(at): handle undo log cleanup",
                author_login="bob",
                state="open",
                draft=False,
                head_sha="sha_v1",
                auto_review_eligible_reason="auto_new_pr",
            )
            sess.add_all([historical_pr, draft_pr, ready_pr])
            await sess.flush()
            historical_pr_id = historical_pr.id
            ready_pr_id = ready_pr.id

        stub = _StubOrchestrator()

        # Tick 1: reviews newly opened #3102 (auto_new_pr), skips BOTH Draft #3101 AND historical pre-existing #3100!
        res1 = await run_proactive_auto_review_batch(
            db=container.db,
            settings=settings,
            cipher=container.cipher,
            orchestrator=stub,  # type: ignore[arg-type]
            max_prs=5,
            stagger_seconds=0.0,
        )
        assert [x["pr_number"] for x in res1["reviewed_prs"]] == [3102]
        assert stub.executed == [(3102, "auto_new_pr", "sha_v1")]

        # Verify strictly unpublished draft & flag cleared
        async with container.db.session() as sess:
            run1 = (
                await sess.execute(
                    select(ReviewRun).where(ReviewRun.pr_number == 3102)
                )
            ).scalar_one()
            assert run1.published_at is None
            assert run1.published_by_login is None
            assert run1.triggered_by_login == "auto-reviewer"
            p_ready = await sess.get(PullRequestRecord, ready_pr_id)
            assert p_ready is not None and p_ready.auto_review_eligible_reason is None

        # Tick 2 (no new commits): nothing reviewed (historical #3100 stays untouched!)
        res2 = await run_proactive_auto_review_batch(
            db=container.db,
            settings=settings,
            cipher=container.cipher,
            orchestrator=stub,  # type: ignore[arg-type]
            max_prs=5,
            stagger_seconds=0.0,
        )
        assert res2["reviewed_prs"] == []

        # Push new commit to #3102 AND push new commit to historical #3100 -> Tick 3 reviews BOTH as `auto_new_commit`
        async with container.db.session() as sess:
            p = await sess.get(PullRequestRecord, ready_pr_id)
            assert p is not None
            p.head_sha = "sha_v2"
            h = await sess.get(PullRequestRecord, historical_pr_id)
            assert h is not None
            h.head_sha = "legacy_sha_2"
            h.auto_review_eligible_reason = "auto_new_commit"
            await sess.flush()

        res3 = await run_proactive_auto_review_batch(
            db=container.db,
            settings=settings,
            cipher=container.cipher,
            orchestrator=stub,  # type: ignore[arg-type]
            max_prs=5,
            stagger_seconds=0.0,
        )
        assert sorted(x["pr_number"] for x in res3["reviewed_prs"]) == [3100, 3102]
        assert (3102, "auto_new_commit", "sha_v2") in stub.executed
        assert (3100, "auto_new_commit", "legacy_sha_2") in stub.executed
