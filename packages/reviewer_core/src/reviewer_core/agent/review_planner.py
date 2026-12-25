"""Cost-aware PR risk tiering & selective subagent routing planner.

Classifies every PR into one of 3 risk tiers BEFORE invoking any LLM so frontier reasoning
capacity (`gpt-6.2-sol@high/@medium` + specialist subagents) is concentrated on high-risk
distributed-transaction / production code, while light docs/test/benchmark PRs run lean
with zero unnecessary subagent fan-out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ReviewTier = Literal["tier1_light", "tier2_standard", "tier3_core_tx"]

# Seata-Go high-risk distributed transaction & protocol paths
_CORE_TX_PREFIXES = (
    "pkg/datasource/sql/undo/",
    "pkg/datasource/sql/exec/",
    "pkg/datasource/sql/xa/",
    "pkg/datasource/sql/at_",
    "pkg/rm/tcc/",
    "pkg/rm/xa/",
    "pkg/rm/two_phase",
    "pkg/tm/",
    "pkg/saga/statemachine/engine/",
    "pkg/saga/statemachine/process_ctrl/",
    "pkg/saga/statemachine/store/",
    "pkg/remoting/getty/",
    "pkg/remoting/grpc/",
    "pkg/remoting/processor/",
    "pkg/protocol/",
)

_NON_PROD_PREFIXES = (
    "docs/",
    "benchmark/",
    "changes/",
    ".github/",
    "testdata/",
    "samples/",
)

_NON_PROD_SUFFIXES = (
    "_test.go",
    ".md",
    ".txt",
    ".rst",
    ".png",
    ".jpg",
    ".svg",
    ".gitignore",
)

_NON_PROD_BASENAMES = {
    "license",
    "notice",
    "readme",
    "changelog",
    "makefile",
    ".golangci.yml",
    ".licenserc.yaml",
}


def _is_non_production_path(path: str) -> bool:
    norm = path.strip().lstrip("./").lower()
    if not norm:
        return True
    base = norm.rsplit("/", 1)[-1]
    if base in _NON_PROD_BASENAMES:
        return True
    if any(norm.startswith(p) for p in _NON_PROD_PREFIXES):
        return True
    return any(norm.endswith(s) for s in _NON_PROD_SUFFIXES)


def _is_core_tx_path(path: str) -> bool:
    norm = path.strip().lstrip("./").lower()
    if _is_non_production_path(norm):
        return False
    return any(norm.startswith(p) for p in _CORE_TX_PREFIXES)


@dataclass(frozen=True, slots=True)
class PRReviewPlan:
    """Concrete execution budget, subagent roster, and model-effort policy for one PR."""

    tier: ReviewTier
    reason: str
    enabled_subagents: tuple[str, ...]
    invariant_effort_override: str | None  # "high" for tier3_core_tx, None = use configured default
    enable_rubric: bool
    chief_call_limit: int
    subagent_call_limits: dict[str, int] = field(default_factory=dict)
    tool_evict_tokens: int = 4000
    summarization_trigger_tokens: int = 65000
    prod_files_count: int = 0
    core_tx_files_count: int = 0

    def to_metadata(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "reason": self.reason,
            "enabled_subagents": list(self.enabled_subagents),
            "invariant_effort_override": self.invariant_effort_override,
            "enable_rubric": self.enable_rubric,
            "chief_call_limit": self.chief_call_limit,
            "subagent_call_limits": dict(self.subagent_call_limits),
            "tool_evict_tokens": self.tool_evict_tokens,
            "prod_files_count": self.prod_files_count,
            "core_tx_files_count": self.core_tx_files_count,
        }


def build_pr_review_plan(
    *,
    pack_id: str,
    changed_paths: list[str],
    diff_chars: int,
    has_conflict: bool,
    ci_summary: dict[str, Any] | None,
    static_findings_count: int,
) -> PRReviewPlan:
    """Deterministically classify PR risk tier and select minimal high-ROI subagent roster."""
    ci = ci_summary or {}
    ci_failing = int(ci.get("failing_count") or 0)
    ci_diag = ci.get("ai_diagnosis") if isinstance(ci.get("ai_diagnosis"), dict) else None
    has_completed_ci_diag = bool(
        ci_diag and ci_diag.get("status") == "COMPLETED" and ci_diag.get("markdown")
    )
    needs_ci_conflict_specialist = bool(
        has_conflict or (ci_failing > 0 and not has_completed_ci_diag)
    )

    prod_files = [p for p in changed_paths if not _is_non_production_path(p)]
    core_tx_files = [p for p in changed_paths if _is_core_tx_path(p)]

    # Tier 1: Non-production only (docs, benchmarks, pure unit tests, GitHub configs) with no conflict
    if not prod_files and not has_conflict and diff_chars < 65_000:
        subs: list[str] = []
        if needs_ci_conflict_specialist:
            subs.append("ci-and-conflict-specialist")
        if len(changed_paths) > 3 or static_findings_count > 0:
            subs.append("norms-and-static-auditor")
        return PRReviewPlan(
            tier="tier1_light",
            reason=f"仅涉及非生产文件（{len(changed_paths)} 个测试/基准/文档文件），跳过高成本事务与 E2E 子代理，由主控直接精准审查。",
            enabled_subagents=tuple(subs),
            invariant_effort_override=None,
            enable_rubric=False,
            chief_call_limit=12,
            subagent_call_limits={
                "norms-and-static-auditor": 6,
                "ci-and-conflict-specialist": 8,
            },
            prod_files_count=0,
            core_tx_files_count=0,
        )

    # Tier 3: High-risk core distributed transaction / protocol surgery or large multi-file prod PR
    is_tier3 = bool(
        (pack_id == "seata-go" and core_tx_files and (len(core_tx_files) >= 2 or diff_chars >= 3_500))
        or len(prod_files) >= 8
        or diff_chars >= 45_000
    )
    if is_tier3:
        subs = ["tx-invariant-reviewer", "e2e-and-chaos-engineer"]
        if len(changed_paths) > 3 or static_findings_count > 0:
            subs.append("norms-and-static-auditor")
        if needs_ci_conflict_specialist:
            subs.append("ci-and-conflict-specialist")
        return PRReviewPlan(
            tier="tier3_core_tx",
            reason=f"触及 {len(core_tx_files)} 个核心分布式事务/协议文件（共 {len(prod_files)} 个生产文件，Diff {diff_chars // 1024}KB），启用全套专家子代理与高阶推理。",
            enabled_subagents=tuple(subs),
            invariant_effort_override="high",
            enable_rubric=True,
            chief_call_limit=18,
            subagent_call_limits={
                "tx-invariant-reviewer": 16,
                "e2e-and-chaos-engineer": 14,
                "norms-and-static-auditor": 8,
                "ci-and-conflict-specialist": 10,
            },
            prod_files_count=len(prod_files),
            core_tx_files_count=len(core_tx_files),
        )

    # Tier 2: Standard production PR (focused, lean specialist set)
    subs = []
    if prod_files:
        subs.append("tx-invariant-reviewer")
    if len(changed_paths) > 4 or static_findings_count > 0:
        subs.append("norms-and-static-auditor")
    if needs_ci_conflict_specialist:
        subs.append("ci-and-conflict-specialist")

    return PRReviewPlan(
        tier="tier2_standard",
        reason=f"常规生产代码改动（{len(prod_files)} 个生产文件，{len(core_tx_files)} 个核心事务文件），按需挂载精简专家子代理。",
        enabled_subagents=tuple(subs),
        invariant_effort_override=None,
        enable_rubric=True,
        chief_call_limit=14,
        subagent_call_limits={
            "tx-invariant-reviewer": 12,
            "norms-and-static-auditor": 8,
            "ci-and-conflict-specialist": 8,
        },
        prod_files_count=len(prod_files),
        core_tx_files_count=len(core_tx_files),
    )


HARD_STATIC_CATEGORIES = frozenset({"asf_compliance", "go120_compatibility", "test_quality"})
HARD_STATIC_RULE_PREFIXES = ("SEATA-NORM-", "SEATA-GO120-", "SEATA-TEST-")


def is_hard_deterministic_finding(item: Any) -> bool:
    """Return True for zero-ambiguity governance/compiler facts; False for heuristic regex suspects (e.g. SEATA-TX-*)."""
    cat = str(getattr(item, "category", "") or "")
    rule_id = str(getattr(item, "rule_id", "") or "")
    return cat in HARD_STATIC_CATEGORIES or rule_id.startswith(HARD_STATIC_RULE_PREFIXES)


def format_preflight_facts_block(
    *,
    pack_id: str,
    changed_paths: list[str],
    static_findings: list[Any],
    affected_symbols: dict[str, list[str]],
    ci_summary: dict[str, Any] | None,
    go_vet_output: str | None = None,
    go_test_output: str | None = None,
    plan: PRReviewPlan | None = None,
) -> str:
    """Build compact `<precomputed_facts>` injected into prompt so LLMs never repeat $0 deterministic checks."""
    lines: list[str] = ["<precomputed_facts>"]
    if plan is not None:
        lines.append(
            f"- Review Tier: `{plan.tier}` ({plan.reason}) | Active SubAgents: {list(plan.enabled_subagents) or 'none (handle directly with tools)'}"
        )

    hard_findings = [f for f in static_findings if is_hard_deterministic_finding(f)]
    heuristic_suspects = [f for f in static_findings if not is_hard_deterministic_finding(f)]

    if pack_id == "seata-go":
        rule_ids = {getattr(f, "rule_id", "") for f in static_findings}
        checks = [
            ("changes/ freeze", "PASS" if "SEATA-NORM-001" not in rule_ids else "FAIL"),
            ("bilingual release-note", "PASS" if "SEATA-NORM-002" not in rule_ids else "FAIL"),
            ("WIP title/label check", "PASS" if "SEATA-NORM-003" not in rule_ids else "FAIL"),
            ("ASF license headers (new files)", "PASS" if "SEATA-NORM-004" not in rule_ids else "FAIL"),
            ("Go 1.20 stdlib compatibility", "PASS" if not any(r.startswith("SEATA-GO120") for r in rule_ids) else "FAIL"),
        ]
        lines.append("- Deterministic Governance & Compiler Checks ($0 pre-verified):")
        for cname, cstat in checks:
            lines.append(f"  - {cname}: {cstat}")

    if hard_findings:
        lines.append(f"- Confirmed Hard Static Findings ({len(hard_findings)}, automatically included):")
        for sf in hard_findings[:12]:
            lines.append(
                f"  - [{sf.severity}] {sf.rule_id} `{sf.file_path or 'PR'}:{sf.line_start or 0}`: {sf.title}"
            )
    else:
        lines.append("- Confirmed Hard Static Findings: 0 (do NOT re-check passing ASF license / release-note / changes/ rules).")

    if heuristic_suspects:
        lines.append(
            f"- Heuristic Code Suspects to VERIFY OR DISMISS ({len(heuristic_suspects)} — NOT auto-published; "
            "inspect surrounding source code: include in `review-findings-json` ONLY if confirmed genuine, "
            "or OMIT from `review-findings-json` and note briefly in summary if disproved as a false positive):"
        )
        for sf in heuristic_suspects[:12]:
            lines.append(
                f"  - [SUSPECT {sf.severity}] {sf.rule_id} `{sf.file_path or 'PR'}:{sf.line_start or 0}`: {sf.title}"
            )

    if affected_symbols:
        lines.append("- Affected Go AST Symbols:")
        for fp, syms in list(affected_symbols.items())[:10]:
            lines.append(f"  - `{fp}`: {', '.join(syms[:6])}")

    if go_vet_output is not None:
        lines.append(f"- Pre-run `go vet` on modified packages:\n```\n{go_vet_output[:1500]}\n```")
    if go_test_output is not None:
        lines.append(f"- Pre-run `go test -count=1` on modified packages:\n```\n{go_test_output[:2000]}\n```")

    ci = ci_summary or {}
    ci_diag = ci.get("ai_diagnosis") if isinstance(ci.get("ai_diagnosis"), dict) else None
    if ci_diag and ci_diag.get("status") == "COMPLETED" and ci_diag.get("markdown"):
        lines.append(
            "- Pre-computed CI Failure Diagnosis (already analyzed from GitHub Actions logs; reuse directly without re-reading workflow YAMLs):\n"
            + str(ci_diag["markdown"])[:2000]
        )

    lines.append("</precomputed_facts>")
    return "\n".join(lines)
