"""Comprehensive tests for Phases 1-3 Cost Optimization Architecture (11 strategies)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from reviewer_core.agent.cost_middleware import (
    ChunkedObservationMaskingMiddleware,
    FinalTurnSynthesisMiddleware,
    SandboxOutputSlimmerMiddleware,
    SoftBudgetGuardMiddleware,
    SubAgentGuardAndQuotaMiddleware,
)
from reviewer_core.agent.model_router import ModelRouterConfig, ModelRouterFactory
from reviewer_core.agent.review_planner import (
    build_pr_context_bundle,
    build_pr_review_plan,
    compute_incremental_review_scope,
    strip_generated_diff_noise,
)
from reviewer_core.observability import TokenUsageAccumulator


def test_model_router_effort_isolated_24h_cache_key() -> None:
    factory = ModelRouterFactory(
        ModelRouterConfig(
            sub2api_base_url="https://api.example.com/v1",
            sub2api_api_key="sk-test",
            role_models={
                "chief_reviewer": "openai:gpt-6-luna@high",
                "invariant_reviewer": "openai:gpt-6.2-sol@medium",
            },
        )
    )
    m_med = factory.build_model(
        "invariant_reviewer",
        prompt_cache_key="deepreviewer:seata-go:invariant_reviewer",
        prompt_cache_retention="24h",
        max_tokens=2800,
    )
    m_high = factory.build_model(
        "invariant_reviewer",
        effort_override="high",
        prompt_cache_key="deepreviewer:seata-go:invariant_reviewer",
        prompt_cache_retention="24h",
        max_tokens=2800,
    )
    eb_med = getattr(m_med, "extra_body", {}) or {}
    eb_high = getattr(m_high, "extra_body", {}) or {}
    assert eb_med["prompt_cache_retention"] == "24h"
    assert eb_med["prompt_cache_key"] == "deepreviewer:seata-go:invariant_reviewer:medium"
    assert eb_high["prompt_cache_key"] == "deepreviewer:seata-go:invariant_reviewer:high"
    assert eb_med["prompt_cache_key"] != eb_high["prompt_cache_key"]


def test_strip_generated_diff_noise_omits_pb_mock_and_sum() -> None:
    raw = (
        "diff --git a/pkg/remoting/grpc/pb/msg.pb.go b/pkg/remoting/grpc/pb/msg.pb.go\n"
        "--- a/pkg/remoting/grpc/pb/msg.pb.go\n"
        "+++ b/pkg/remoting/grpc/pb/msg.pb.go\n"
        "@@ -1,2 +1,2 @@\n-old\n+new\n"
        "diff --git a/go.sum b/go.sum\n"
        "--- a/go.sum\n+++ b/go.sum\n@@ -1 +1 @@\n+mod v1.0.0\n"
        "diff --git a/pkg/rm/tcc/tcc_service.go b/pkg/rm/tcc/tcc_service.go\n"
        "--- a/pkg/rm/tcc/tcc_service.go\n+++ b/pkg/rm/tcc/tcc_service.go\n"
        "@@ -10,2 +10,3 @@\n+func Fix() {}\n"
    )
    cleaned, omitted = strip_generated_diff_noise(raw)
    assert "tcc_service.go" in cleaned
    assert "msg.pb.go" not in cleaned
    assert "go.sum" not in cleaned
    assert len(omitted) == 2


def test_recalibrated_risk_tiering_avoids_over_escalating_small_core_fixes() -> None:
    small_core_diff = (
        "diff --git a/pkg/saga/statemachine/engine/expr/cel_expression_factory.go b/pkg/saga/statemachine/engine/expr/cel_expression_factory.go\n"
        "--- a/pkg/saga/statemachine/engine/expr/cel_expression_factory.go\n"
        "+++ b/pkg/saga/statemachine/engine/expr/cel_expression_factory.go\n"
        "@@ -10,3 +10,8 @@\n"
        "+if err != nil {\n+  return nil, err\n+}\n"
    )
    plan_small = build_pr_review_plan(
        pack_id="seata-go",
        changed_paths=[
            "pkg/saga/statemachine/engine/expr/cel_expression_factory.go",
            "pkg/saga/statemachine/engine/expr/cel_expression_factory_test.go",
        ],
        diff_chars=5200,
        has_conflict=False,
        ci_summary={"failing_count": 0},
        static_findings_count=0,
        raw_diff=small_core_diff,
        preflight_passed=True,
    )
    # Previously escalated to tier3_core_tx ($0.596)! Now stays lean in tier2_standard!
    assert plan_small.tier == "tier2_standard"
    assert plan_small.enabled_subagents == ("tx-invariant-reviewer",)
    assert plan_small.invariant_effort_override is None
    assert plan_small.budget_usd <= 0.25

    # Genuine multi-file core tx surgery -> tier3_core_tx
    heavy_diff = (
        "diff --git a/pkg/datasource/sql/undo/manager.go b/pkg/datasource/sql/undo/manager.go\n"
        "--- a/pkg/datasource/sql/undo/manager.go\n+++ b/pkg/datasource/sql/undo/manager.go\n"
        "@@ -1,2 +1,10 @@\n"
        + "\n".join(f"+// BranchRollback Undo line {i}" for i in range(130))
        + "\n"
    )
    plan_heavy = build_pr_review_plan(
        pack_id="seata-go",
        changed_paths=[
            "pkg/datasource/sql/undo/manager.go",
            "pkg/datasource/sql/exec/at_executor.go",
            "pkg/datasource/sql/at_resource_manager.go",
        ],
        diff_chars=12000,
        has_conflict=False,
        ci_summary={"failing_count": 0},
        static_findings_count=0,
        raw_diff=heavy_diff,
        preflight_passed=True,
    )
    assert plan_heavy.tier == "tier3_core_tx"
    assert "tx-invariant-reviewer" in plan_heavy.enabled_subagents


def test_subagent_guard_and_quota_middleware_enforces_allowlist_and_max_1() -> None:
    mw = SubAgentGuardAndQuotaMiddleware(
        allowed_subagents=("tx-invariant-reviewer",),
        max_calls_per_subagent=1,
    )
    called: list[str] = []

    def fake_handler(req: Any) -> ToolMessage:
        sub = req.tool_call["args"]["subagent_type"]
        called.append(sub)
        return ToolMessage(content=f"ok:{sub}", tool_call_id=req.tool_call["id"], name="task")

    def make_req(sub: str, cid: str) -> Any:
        return SimpleNamespace(
            tool_call={"name": "task", "id": cid, "args": {"subagent_type": sub, "description": "audit"}}
        )

    # 1. general-purpose blocked
    r0 = mw.wrap_tool_call(make_req("general-purpose", "c0"), fake_handler)
    assert "disabled" in r0.content.lower()

    # 2. inactive specialist blocked
    r1 = mw.wrap_tool_call(make_req("e2e-and-chaos-engineer", "c1"), fake_handler)
    assert "not active" in r1.content.lower()

    # 3. active specialist allowed once, blocked on duplicate second call!
    r2 = mw.wrap_tool_call(make_req("tx-invariant-reviewer", "c2"), fake_handler)
    assert r2.content == "ok:tx-invariant-reviewer"
    r3 = mw.wrap_tool_call(make_req("tx-invariant-reviewer", "c3"), fake_handler)
    assert "quota reached" in r3.content.lower()
    assert called == ["tx-invariant-reviewer"]


def test_sandbox_output_slimmer_clamps_huge_diff_and_trims_stdout() -> None:
    mw = SandboxOutputSlimmerMiddleware(max_output_chars=1600)
    seen_cmds: list[str] = []

    class FakeReq:
        def __init__(self, tc: dict[str, Any]) -> None:
            self.tool_call = tc

        def override(self, **kwargs: Any) -> FakeReq:
            return FakeReq(kwargs.get("tool_call", self.tool_call))

    def fake_handler(req: Any) -> ToolMessage:
        seen_cmds.append(req.tool_call["args"]["command"])
        huge = "\n".join([f"=== RUN Test{i}\n--- PASS: Test{i}" for i in range(250)] + ["--- FAIL: TestRaceBug\nWARNING: DATA RACE"])
        return ToolMessage(content=huge, tool_call_id="e1", name="execute")

    res = mw.wrap_tool_call(
        FakeReq({"name": "execute", "id": "e1", "args": {"command": "git diff --unified=80 a b"}}),
        fake_handler,
    )
    assert seen_cmds == ["git diff --unified=6 a b"]
    assert len(res.content) <= 1700
    assert "WARNING: DATA RACE" in res.content

    # Repeated pure git status short-circuits on 2nd call
    _ = mw.wrap_tool_call(FakeReq({"name": "execute", "id": "e2", "args": {"command": "git status --short"}}), fake_handler)
    r_skip = mw.wrap_tool_call(FakeReq({"name": "execute", "id": "e3", "args": {"command": "git status --short"}}), fake_handler)
    assert "Skipped redundant" in r_skip.content


def test_chunked_observation_masking_freezes_watermark() -> None:
    mw = ChunkedObservationMaskingMiddleware(
        keep_recent_messages=4,
        min_mask_chars=400,
        chunk_char_threshold=6_000,
    )
    # Build 12 messages with bulky ToolMessages in indices 1..8 (>8000 chars > 6000 threshold)
    msgs: list[Any] = [HumanMessage(content="review pr")]
    for i in range(6):
        msgs.append(AIMessage(content=f"step {i}"))
        msgs.append(ToolMessage(content=(f"line {i} " + "x" * 2000), tool_call_id=f"t{i}", name="read_file"))

    captured: list[list[Any]] = []

    class FakeModelReq:
        def __init__(self, m: list[Any]) -> None:
            self.messages = m

        def override(self, **kwargs: Any) -> FakeModelReq:
            return FakeModelReq(kwargs.get("messages", self.messages))

    mw.wrap_model_call(FakeModelReq(msgs), lambda r: captured.append(list(r.messages)))  # type: ignore[arg-type]
    assert len(captured) == 1
    # Older bulky ToolMessages were masked while recent 4 messages remain intact
    assert "[Observation masked" in captured[0][2].content
    assert "xxx" in captured[0][-1].content
    watermark_after_turn1 = mw._masked_up_to_idx

    # Next turn adds 2 small messages (< threshold): watermark MUST stay frozen to protect KV-cache!
    msgs2 = msgs + [AIMessage(content="next"), ToolMessage(content="small ok", tool_call_id="t99", name="grep")]
    mw.wrap_model_call(FakeModelReq(msgs2), lambda r: captured.append(list(r.messages)))  # type: ignore[arg-type]
    assert mw._masked_up_to_idx == watermark_after_turn1


def test_soft_budget_guard_warns_and_stops_tools() -> None:
    tracker = TokenUsageAccumulator()
    mw = SoftBudgetGuardMiddleware(usage_tracker=tracker, budget_usd=0.20)

    class FakeModelReq:
        def __init__(self, m: list[Any], tc: Any = "auto") -> None:
            self.messages = m
            self.tool_choice = tc

        def override(self, **kwargs: Any) -> FakeModelReq:
            return FakeModelReq(
                kwargs.get("messages", self.messages),
                kwargs.get("tool_choice", self.tool_choice),
            )

    # Spend $0.16 (80% of $0.20) -> soft warning, tools still enabled
    tracker.record_usage(model_name="gpt-6.2-sol", agent_name="subagents", input_tokens=92_000, output_tokens=0)
    seen: list[FakeModelReq] = []
    mw.wrap_model_call(FakeModelReq([HumanMessage(content="hi")]), lambda r: seen.append(r))  # type: ignore[arg-type]
    assert "BUDGET NOTICE" in seen[-1].messages[-1].content
    assert seen[-1].tool_choice == "auto"

    # Spend another $0.08 -> >100% -> tool_choice="none"
    tracker.record_usage(model_name="gpt-6.2-sol", agent_name="subagents", input_tokens=50_000, output_tokens=0)
    mw.wrap_model_call(FakeModelReq([HumanMessage(content="hi")]), lambda r: seen.append(r))  # type: ignore[arg-type]
    assert seen[-1].tool_choice == "none"
    assert "BUDGET CEILING REACHED" in seen[-1].messages[-1].content


def test_incremental_review_scope_and_context_bundle(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "master"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)

    f1 = repo / "pkg" / "rm" / "sample.go"
    f1.parent.mkdir(parents=True)
    f1.write_text("package rm\n\nfunc BranchRollback(xid string) error {\n\treturn nil\n}\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)
    sha_a = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    # Fast-forward incremental fix commit B
    f1.write_text("package rm\n\nfunc BranchRollback(xid string) error {\n\tif xid == \"\" {\n\t\treturn nil\n\t}\n\treturn nil\n}\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "fix empty xid"], cwd=repo, check=True, capture_output=True)
    sha_b = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    scope = compute_incremental_review_scope(
        worktree_path=repo,
        current_head_sha=sha_b,
        full_changed_paths=["pkg/rm/sample.go", "pkg/rm/other.go", "pkg/rm/a.go"],
        previous_run_id="run-prev",
        previous_run_status="COMPLETED",
        previous_head_sha=sha_a,
        previous_open_findings=[
            SimpleNamespace(severity="P1", rule_id="SEATA-TX-001", file_path="pkg/rm/sample.go", line_start=3, title="Handle empty xid", resolution_status="OPEN")
        ],
        has_conflict=False,
    )
    assert scope.is_incremental is True
    assert scope.incremental_changed_paths == ("pkg/rm/sample.go",)
    assert len(scope.unresolved_findings_summary) == 1

    # Context bundle extracts full enclosing Go function
    bundle = build_pr_context_bundle(
        worktree_path=repo,
        raw_diff=scope.incremental_diff,
        changed_paths=["pkg/rm/sample.go"],
        affected_symbols={"pkg/rm/sample.go": ["BranchRollback"]},
    )
    assert "func BranchRollback" in bundle
    assert "<pr_context_bundle>" in bundle

    # Diverged force-push commit (not descendant of sha_b) -> transparently falls back to Full Review!
    subprocess.run(["git", "checkout", "--orphan", "rewritten"], cwd=repo, check=True, capture_output=True)
    f1.write_text("package rm\n\nfunc BranchRollback(xid string) error { return nil }\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "rewritten"], cwd=repo, check=True, capture_output=True)
    sha_c = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    fallback_scope = compute_incremental_review_scope(
        worktree_path=repo,
        current_head_sha=sha_c,
        full_changed_paths=["pkg/rm/sample.go"],
        previous_run_id="run-prev",
        previous_run_status="COMPLETED",
        previous_head_sha=sha_b,
        previous_open_findings=[],
        has_conflict=False,
    )
    assert fallback_scope.is_incremental is False
    assert "force-push" in fallback_scope.reason


def test_final_turn_synthesis_middleware_forces_clean_output_on_final_turn() -> None:
    mw = FinalTurnSynthesisMiddleware(synthesis_turn=3, is_chief=False)

    class FakeModelReq:
        def __init__(self, m: list[Any], tc: Any = "auto") -> None:
            self.messages = m
            self.tool_choice = tc

        def override(self, **kwargs: Any) -> FakeModelReq:
            return FakeModelReq(
                kwargs.get("messages", self.messages),
                kwargs.get("tool_choice", self.tool_choice),
            )

    seen: list[FakeModelReq] = []
    for _ in range(3):
        mw.wrap_model_call(FakeModelReq([HumanMessage(content="audit")]), lambda r: seen.append(r))  # type: ignore[arg-type]

    assert seen[0].tool_choice == "auto"
    assert "1 TOOL TURN LEFT" in seen[1].messages[-1].content
    assert seen[1].tool_choice == "auto"
    assert seen[2].tool_choice == "none"
    assert "FINAL TURN" in seen[2].messages[-1].content

