"""Dual-Mode Golden Eval Quality Regression Benchmark Engine (DeepReviewer v5.0).

Supports:
1. Auto-curating Golden PR benchmark cases from real PostgreSQL human triage ground truth
   (`PUBLISHED`/`ADDRESSED`/`human:*` = expected TP; `FALSE_POSITIVE` = expected FP).
2. Mode 1 (`policy_zero_cost`, `$0`, < 2s): Replays candidate `checks.yaml` + secret scanner +
   inline suppressions across all Golden PR diffs and computes Precision / Recall / F1 + Delta.
3. Mode 2 (`llm_replay`, budget-capped <= $0.50 default): Evaluates candidate model tier / rubric /
   active team memory against up to N pinned Golden PRs with cost tracking & baseline comparison.
4. Standalone `$0` local CLI evaluation (`deepreviewer eval --dataset ...`).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pack_sdk import (
    evaluate_policy_checks,
    extract_inline_suppressions,
    filter_suppressed_findings,
    parse_checks_yaml,
    scan_diff_added_lines_for_secrets,
)
from reviewer_core.agent.finding_dedup import (
    _lexical_overlap,
    _lines_close,
    _norm_path,
)
from reviewer_core.agent.team_learning import render_active_memories_to_agents_md
from reviewer_core.github_gateway import parse_unified_diff
from reviewer_core.persistence import (
    FindingResolutionStatus,
    FindingStatus,
    GoldenEvalCase,
    GoldenEvalRun,
    Repository,
    RepoSkillProfile,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    TeamMemoryEntry,
)

logger = logging.getLogger(__name__)

MAX_GOLDEN_DIFF_CHARS = 120_000
DEFAULT_LLM_EVAL_BUDGET_USD = 0.50
_JSON_ARRAY_RE = re.compile(r"```(?:json)?\s*(\[[\s\S]*?\])\s*```", re.IGNORECASE)


def _is_human_authored(source_agent: str | None) -> bool:
    src = (source_agent or "").strip().lower()
    return src == "human_reviewer" or src.startswith("human:")


def _finding_to_ground_truth(f: ReviewFinding) -> dict[str, Any]:
    return {
        "rule_id": f.rule_id,
        "severity": f.severity,
        "category": f.category,
        "file_path": _norm_path(f.file_path) or None,
        "line_start": f.line_start,
        "line_end": f.line_end,
        "title": f.title[:240],
    }


async def curate_golden_eval_cases(
    session: AsyncSession,
    *,
    repository: Repository,
    actor_login: str = "system",
    limit: int = 30,
) -> list[GoldenEvalCase]:
    """Curate Golden PR cases from completed reviews that have real human TP/FP labels."""
    runs = list(
        (
            await session.execute(
                select(ReviewRun)
                .where(
                    ReviewRun.repository_id == repository.id,
                    ReviewRun.status == ReviewStatus.COMPLETED.value,
                )
                .order_by(ReviewRun.completed_at.desc())
                .limit(limit * 3)
            )
        )
        .scalars()
        .all()
    )
    if not runs:
        return []

    existing_rows = list(
        (
            await session.execute(
                select(GoldenEvalCase).where(GoldenEvalCase.repository_id == repository.id)
            )
        )
        .scalars()
        .all()
    )
    existing_by_pr = {c.pr_number: c for c in existing_rows}

    seen_prs: set[int] = set()
    curated: list[GoldenEvalCase] = []

    for run in runs:
        if run.pr_number in seen_prs or not (run.raw_diff or "").strip():
            continue
        findings = list(
            (
                await session.execute(
                    select(ReviewFinding).where(ReviewFinding.review_run_id == run.id)
                )
            )
            .scalars()
            .all()
        )
        expected_tp: list[dict[str, Any]] = []
        expected_fp: list[dict[str, Any]] = []
        for f in findings:
            if f.resolution_status == FindingResolutionStatus.FALSE_POSITIVE.value or (
                f.status == FindingStatus.FALSE_POSITIVE.value
            ):
                expected_fp.append(_finding_to_ground_truth(f))
            elif (
                f.status == FindingStatus.PUBLISHED.value
                or f.resolution_status == FindingResolutionStatus.ADDRESSED.value
                or _is_human_authored(f.source_agent)
            ):
                expected_tp.append(_finding_to_ground_truth(f))

        if not expected_tp and not expected_fp:
            continue

        seen_prs.add(run.pr_number)
        existing = existing_by_pr.get(run.pr_number)
        if existing is not None:
            if not existing.is_pinned:
                existing.pr_title = run.pr_title or existing.pr_title
                existing.source_run_id = run.id
                existing.raw_diff = (run.raw_diff or "")[:MAX_GOLDEN_DIFF_CHARS]
                existing.expected_tp_json = expected_tp
                existing.expected_fp_json = expected_fp
            curated.append(existing)
        else:
            case = GoldenEvalCase(
                tenant_id=repository.tenant_id,
                repository_id=repository.id,
                pr_number=run.pr_number,
                pr_title=run.pr_title or f"PR #{run.pr_number}",
                source_run_id=run.id,
                raw_diff=(run.raw_diff or "")[:MAX_GOLDEN_DIFF_CHARS],
                expected_tp_json=expected_tp,
                expected_fp_json=expected_fp,
                is_pinned=False,
                created_by_login=actor_login,
            )
            session.add(case)
            curated.append(case)

        if len(curated) >= limit:
            break

    await session.flush()
    return curated


def _predictions_match_expected(pred: dict[str, Any], exp: dict[str, Any]) -> bool:
    p_path = _norm_path(pred.get("file_path"))
    e_path = _norm_path(exp.get("file_path"))
    if p_path != e_path:
        return False
    p_line = pred.get("line_start") or pred.get("line")
    e_line = exp.get("line_start") or exp.get("line")
    if not _lines_close(p_line, p_line, e_line, e_line, tolerance=4):
        return False
    p_rule = str(pred.get("rule_id") or "").strip().lower()
    e_rule = str(exp.get("rule_id") or "").strip().lower()
    if p_rule and e_rule and p_rule == e_rule:
        return True
    jaccard, shared = _lexical_overlap(
        f"{pred.get('title', '')} {pred.get('message', '')}",
        f"{exp.get('title', '')} {exp.get('category', '')}",
    )
    return jaccard >= 0.25 or shared >= 2


def score_predictions_against_case(
    predicted: Sequence[dict[str, Any]],
    expected_tp: Sequence[dict[str, Any]],
    expected_fp: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Score predicted findings against a single Golden PR's expected TP and known FP sets."""
    matched_tp_indices: set[int] = set()
    tp_hits = 0
    fp_hits = 0
    newly_flagged: list[dict[str, Any]] = []
    caught_fp: list[dict[str, Any]] = []

    for pred in predicted:
        # Check TP match first
        hit_tp = False
        for idx, exp in enumerate(expected_tp):
            if idx in matched_tp_indices:
                continue
            if _predictions_match_expected(pred, exp):
                matched_tp_indices.add(idx)
                tp_hits += 1
                hit_tp = True
                break
        if hit_tp:
            continue

        # Check known FP match
        hit_fp = any(_predictions_match_expected(pred, fp) for fp in expected_fp)
        if hit_fp:
            fp_hits += 1
            caught_fp.append(pred)
        else:
            # Unlabeled extra alert counts as potential FP if expected_tp was present
            newly_flagged.append(pred)
            if expected_tp or expected_fp:
                fp_hits += 1

    fn_misses = max(0, len(expected_tp) - len(matched_tp_indices))
    missed_tp = [expected_tp[i] for i in range(len(expected_tp)) if i not in matched_tp_indices]
    return {
        "tp_hits": tp_hits,
        "fp_hits": fp_hits,
        "fn_misses": fn_misses,
        "predicted_count": len(predicted),
        "expected_tp_count": len(expected_tp),
        "expected_fp_count": len(expected_fp),
        "caught_known_fp": caught_fp[:5],
        "newly_flagged": newly_flagged[:5],
        "missed_tp": missed_tp[:5],
    }


def compute_prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else (1.0 if fn == 0 else 0.0)
    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 1.0
    f1 = (
        round(2 * precision * recall / (precision + recall), 4)
        if (precision + recall) > 0
        else 0.0
    )
    return precision, recall, f1


def evaluate_policy_on_diff(raw_diff: str, checks_yaml: str = "") -> list[dict[str, Any]]:
    """Run `$0` deterministic policy checks + secret scanner + inline suppressions on a unified diff."""
    parsed_files = parse_unified_diff(raw_diff or "")
    if not parsed_files:
        return []

    raw_findings: list[Any] = []
    # Secret scanner ($0)
    for pf in parsed_files:
        raw_findings.extend(scan_diff_added_lines_for_secrets(pf.path, pf.added_lines))

    # Declarative checks.yaml ($0)
    if (checks_yaml or "").strip():
        cfg = parse_checks_yaml(checks_yaml)
        raw_findings.extend(evaluate_policy_checks(cfg, parsed_files=parsed_files))

    # Honor inline `deepreviewer-ignore` suppressions with hard security floor
    directives = extract_inline_suppressions(parsed_files)
    kept, _ = filter_suppressed_findings(raw_findings, directives)

    out: list[dict[str, Any]] = []
    for f in kept:
        out.append(
            {
                "rule_id": getattr(f, "rule_id", "POLICY"),
                "severity": getattr(f, "severity", "P1"),
                "category": getattr(f, "category", "policy"),
                "file_path": _norm_path(getattr(f, "file_path", None)) or None,
                "line_start": getattr(f, "line", None) or getattr(f, "line_start", None),
                "title": str(getattr(f, "title", "") or "")[:240],
                "message": str(getattr(f, "message", None) or getattr(f, "body_markdown", "") or "")[:300],
            }
        )
    return out


async def _run_llm_replay_on_diff(
    *,
    llm: Any,
    pr_title: str,
    raw_diff: str,
    rubric_md: str,
    memory_md: str,
) -> tuple[list[dict[str, Any]], float]:
    """Run a single compact LLM replay turn on a Golden PR diff; returns `(findings, est_cost_usd)`."""
    prompt = (
        "You are evaluating a code review configuration against a Golden PR benchmark.\n"
        "Report ONLY genuine high-signal bugs, security flaws, or explicit convention violations.\n\n"
        + (f"## Rubric\n{rubric_md[:3000]}\n\n" if rubric_md.strip() else "")
        + (f"## Approved Team Memory\n{memory_md[:3000]}\n\n" if memory_md.strip() else "")
        + f"## PR: {pr_title}\n```diff\n{(raw_diff or '')[:12000]}\n```\n\n"
        "Respond ONLY with a JSON array:\n"
        '[{"rule_id": "AI-REVIEW", "severity": "P0|P1|P2", "file_path": "path/file", '
        '"line_start": 10, "title": "concise issue title", "message": "why"}]'
    )
    ai_msg = await asyncio.wait_for(llm.ainvoke(prompt), timeout=45.0)
    raw = ai_msg.content if isinstance(ai_msg.content, str) else str(ai_msg.content)

    # Estimate cost safely from usage metadata if available, else conservative token estimate
    est_cost = 0.015
    usage = getattr(ai_msg, "usage_metadata", None)
    if isinstance(usage, dict):
        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        est_cost = round((in_tok * 0.0000025) + (out_tok * 0.00001), 5)

    m = _JSON_ARRAY_RE.search(raw)
    cand = m.group(1) if m else raw
    s = cand.find("[")
    e = cand.rfind("]")
    if s == -1 or e == -1 or e <= s:
        return [], est_cost
    try:
        parsed = json.loads(cand[s : e + 1])
    except json.JSONDecodeError:
        return [], est_cost
    if not isinstance(parsed, list):
        return [], est_cost
    return [
        {
            "rule_id": str(item.get("rule_id") or "AI-REVIEW"),
            "severity": str(item.get("severity") or "P1"),
            "file_path": _norm_path(item.get("file_path")) or None,
            "line_start": item.get("line_start"),
            "title": str(item.get("title") or "")[:240],
            "message": str(item.get("message") or "")[:300],
        }
        for item in parsed
        if isinstance(item, dict)
    ], est_cost


async def run_golden_eval_suite(
    session: AsyncSession,
    *,
    repository: Repository,
    mode: Literal["policy_zero_cost", "llm_replay"] = "policy_zero_cost",
    candidate_label: str = "Current Policy",
    checks_yaml_override: str | None = None,
    rubric_md_override: str | None = None,
    llm: Any | None = None,
    llm_tier: str = "balanced",
    max_budget_usd: float = DEFAULT_LLM_EVAL_BUDGET_USD,
    max_cases: int = 5,
    actor_login: str = "system",
) -> GoldenEvalRun:
    """Execute a persisted Golden Eval Run against repository GoldenEvalCases with baseline Delta."""
    cases = list(
        (
            await session.execute(
                select(GoldenEvalCase)
                .where(GoldenEvalCase.repository_id == repository.id)
                .order_by(GoldenEvalCase.is_pinned.desc(), GoldenEvalCase.pr_number.desc())
            )
        )
        .scalars()
        .all()
    )
    if not cases:
        cases = await curate_golden_eval_cases(
            session, repository=repository, actor_login=actor_login
        )
    if not cases:
        raise ValueError(
            "No Golden Eval cases available yet. Triage at least 1 PR (publish or mark false positive) and curate first."
        )

    profile = (
        await session.execute(
            select(RepoSkillProfile)
            .where(RepoSkillProfile.repository_id == repository.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    effective_checks_yaml = (
        checks_yaml_override
        if checks_yaml_override is not None
        else ((profile.checks_yaml if profile else "") or "")
    )
    effective_rubric_md = (
        rubric_md_override
        if rubric_md_override is not None
        else ((profile.rubric_markdown if profile else "") or "")
    )

    # Validate candidate checks.yaml upfront
    if effective_checks_yaml.strip():
        parse_checks_yaml(effective_checks_yaml)

    active_memories = list(
        (
            await session.execute(
                select(TeamMemoryEntry).where(
                    TeamMemoryEntry.repository_id == repository.id,
                    TeamMemoryEntry.status == "ACTIVE",
                )
            )
        )
        .scalars()
        .all()
    )
    memory_md = render_active_memories_to_agents_md(active_memories)

    # Find most recent prior run of same mode for baseline Delta comparison
    prev_run = (
        await session.execute(
            select(GoldenEvalRun)
            .where(
                GoldenEvalRun.repository_id == repository.id,
                GoldenEvalRun.mode == mode,
            )
            .order_by(GoldenEvalRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    target_cases = cases[: max(1, min(max_cases, 10))] if mode == "llm_replay" else cases[:30]
    total_tp = 0
    total_fp = 0
    total_fn = 0
    spent_usd = 0.0
    budget_stopped = False
    case_results: list[dict[str, Any]] = []

    for case in target_cases:
        preds = evaluate_policy_on_diff(case.raw_diff or "", effective_checks_yaml)
        if mode == "llm_replay" and llm is not None:
            if spent_usd >= max_budget_usd:
                budget_stopped = True
                break
            try:
                llm_preds, call_cost = await _run_llm_replay_on_diff(
                    llm=llm,
                    pr_title=case.pr_title,
                    raw_diff=case.raw_diff or "",
                    rubric_md=effective_rubric_md,
                    memory_md=memory_md,
                )
                spent_usd = round(spent_usd + call_cost, 5)
                preds.extend(llm_preds)
            except Exception as exc:
                logger.warning("Golden LLM replay skipped on PR #%d: %s", case.pr_number, exc)

        scored = score_predictions_against_case(
            preds,
            list(case.expected_tp_json or []),
            list(case.expected_fp_json or []),
        )
        total_tp += int(scored["tp_hits"])
        total_fp += int(scored["fp_hits"])
        total_fn += int(scored["fn_misses"])
        case_results.append(
            {
                "case_id": case.id,
                "pr_number": case.pr_number,
                "pr_title": case.pr_title,
                "is_pinned": case.is_pinned,
                **scored,
            }
        )

    precision, recall, f1 = compute_prf(total_tp, total_fp, total_fn)
    checks_hash = hashlib.sha256(effective_checks_yaml.encode("utf-8")).hexdigest()[:12]

    eval_run = GoldenEvalRun(
        tenant_id=repository.tenant_id,
        repository_id=repository.id,
        mode=mode,
        candidate_label=candidate_label[:160],
        config_snapshot_json={
            "checks_yaml_sha": checks_hash,
            "llm_tier": llm_tier,
            "max_budget_usd": max_budget_usd,
            "budget_stopped": budget_stopped,
            "active_memory_count": len(active_memories),
        },
        case_count=len(case_results),
        tp_hits=total_tp,
        fp_hits=total_fp,
        fn_misses=total_fn,
        precision=precision,
        recall=recall,
        f1_score=f1,
        baseline_precision=prev_run.precision if prev_run is not None else None,
        baseline_recall=prev_run.recall if prev_run is not None else None,
        baseline_f1=prev_run.f1_score if prev_run is not None else None,
        estimated_cost_usd=round(spent_usd, 4),
        case_results_json=case_results,
        created_by_login=actor_login,
    )
    session.add(eval_run)
    await session.flush()
    return eval_run


def run_local_golden_eval_file(
    dataset_path: Path,
    *,
    checks_yaml_path: Path | None = None,
) -> dict[str, Any]:
    """Run `$0` policy evaluation locally against a Golden JSON dataset file (`deepreviewer eval --dataset`)."""
    raw_json = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases = raw_json.get("cases") if isinstance(raw_json, dict) else raw_json
    if not isinstance(cases, list):
        raise ValueError("Dataset JSON must be a list of cases or {\"cases\": [...]}.")

    checks_yaml = ""
    if checks_yaml_path is not None and checks_yaml_path.is_file():
        checks_yaml = checks_yaml_path.read_text(encoding="utf-8")

    total_tp = 0
    total_fp = 0
    total_fn = 0
    results: list[dict[str, Any]] = []
    for idx, c in enumerate(cases, start=1):
        if not isinstance(c, dict):
            continue
        preds = evaluate_policy_on_diff(str(c.get("raw_diff") or ""), checks_yaml)
        scored = score_predictions_against_case(
            preds,
            list(c.get("expected_tp") or []),
            list(c.get("expected_fp") or []),
        )
        total_tp += int(scored["tp_hits"])
        total_fp += int(scored["fp_hits"])
        total_fn += int(scored["fn_misses"])
        results.append(
            {
                "pr_number": c.get("pr_number", idx),
                "pr_title": str(c.get("pr_title") or f"Case #{idx}"),
                **scored,
            }
        )

    precision, recall, f1 = compute_prf(total_tp, total_fp, total_fn)
    return {
        "ok": True,
        "mode": "policy_zero_cost",
        "case_count": len(results),
        "tp_hits": total_tp,
        "fp_hits": total_fp,
        "fn_misses": total_fn,
        "precision": precision,
        "recall": recall,
        "f1_score": f1,
        "estimated_cost_usd": 0.0,
        "case_results": results,
    }


def format_eval_report(summary: dict[str, Any], output_format: str = "terminal") -> str:
    if output_format == "json":
        return json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    p = float(summary.get("precision") or 0.0) * 100
    r = float(summary.get("recall") or 0.0) * 100
    f1 = float(summary.get("f1_score") or 0.0) * 100
    if output_format == "markdown":
        lines = [
            f"## DeepReviewer Golden Eval Report (`{summary.get('mode', 'policy_zero_cost')}`)",
            f"- **Cases**: {summary.get('case_count', 0)}",
            f"- **Precision**: {p:.1f}% | **Recall**: {r:.1f}% | **F1**: {f1:.1f}%",
            f"- **Counts**: TP={summary.get('tp_hits', 0)}, FP={summary.get('fp_hits', 0)}, FN={summary.get('fn_misses', 0)}",
            f"- **Cost**: ${float(summary.get('estimated_cost_usd') or 0.0):.4f}",
        ]
        return "\n".join(lines) + "\n"
    return (
        f"DeepReviewer Golden Eval ({summary.get('mode', 'policy_zero_cost')})\n"
        f"  Cases:     {summary.get('case_count', 0)}\n"
        f"  Precision: {p:.1f}%  Recall: {r:.1f}%  F1: {f1:.1f}%\n"
        f"  TP/FP/FN:  {summary.get('tp_hits', 0)} / {summary.get('fp_hits', 0)} / {summary.get('fn_misses', 0)}\n"
        f"  Cost USD:  ${float(summary.get('estimated_cost_usd') or 0.0):.4f}\n"
    )
