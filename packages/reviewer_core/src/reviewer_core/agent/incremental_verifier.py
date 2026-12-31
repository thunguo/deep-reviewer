"""Round-over-Round Incremental Finding Verification Engine (DeepReviewer v4.0).

Evaluates prior OPEN / PUBLISHED findings against new commits (`prev_head_sha..head_sha`)
using a two-stage strategy:
1. $0 deterministic verification (untouched files -> STILL_OPEN, removed files -> OUTDATED_REMOVED,
   resolved deterministic static/policy findings -> VERIFIED_FIXED, line-shift remapping).
2. Optional single batched LLM verification ONLY for findings whose files/hunks changed in the new commits.

Zero-Trust invariant: produces structured verification evidence ONLY; never silently mutates
human triage (`resolution_status`) or remote GitHub/GitLab review threads.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from reviewer_core.github_gateway import parse_unified_diff

logger = logging.getLogger(__name__)

VerificationStatus = Literal[
    "VERIFIED_FIXED",
    "PARTIALLY_ADDRESSED",
    "STILL_OPEN",
    "OUTDATED_REMOVED",
]

_JSON_ARRAY_RE = re.compile(r"```(?:json)?\s*(\[[\s\S]*?\])\s*```", re.IGNORECASE)
_MAX_INCREMENTAL_DIFF_CHARS = 250_000
_DETERMINISTIC_RULE_PREFIXES = (
    "SEC-SECRET-",
    "POLICY-",
    "GO120-",
    "ASF-",
    "SEATA-",
    "NORM-",
    "WIP-",
)


@dataclass(slots=True)
class PriorFindingVerification:
    """Structured Round-over-Round verification result for a single prior finding."""

    prior_finding_id: str
    prior_run_id: str
    rule_id: str
    severity: str
    title: str
    file_path: str | None
    line_start: int | None
    status: VerificationStatus
    confidence: float
    evidence_summary: str
    current_file_path: str | None = None
    current_line_start: int | None = None
    matched_thread_id: str | None = None
    matched_thread_resolved: bool = False
    prior_resolution_status: str = "OPEN"
    verification_method: str = "deterministic"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _norm_path(path: str | None) -> str:
    raw = (path or "").strip()
    while raw.startswith("./"):
        raw = raw[2:]
    return raw.lstrip("/")


def _is_deterministic_rule(rule_id: str | None) -> bool:
    rid = (rule_id or "").strip().upper()
    return any(rid.startswith(prefix) for prefix in _DETERMINISTIC_RULE_PREFIXES)


def compute_round_incremental_diff(
    worktree_path: Path | None,
    previous_head_sha: str | None,
    current_head_sha: str | None,
) -> str:
    """Compute bounded `previous_head_sha..current_head_sha` unified diff if both commits exist in git."""
    if (
        worktree_path is None
        or not previous_head_sha
        or not current_head_sha
        or previous_head_sha == current_head_sha
        or not worktree_path.exists()
    ):
        return ""
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(worktree_path),
                "diff",
                "--no-ext-diff",
                f"{previous_head_sha}..{current_head_sha}",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            return ""
        raw = proc.stdout or ""
        if len(raw) > _MAX_INCREMENTAL_DIFF_CHARS:
            return raw[:_MAX_INCREMENTAL_DIFF_CHARS] + "\n... (incremental diff truncated at 250KB)\n"
        return raw
    except Exception as exc:
        logger.debug("Incremental diff computation skipped: %s", exc)
        return ""


def _match_review_thread(
    finding: Any,
    review_threads: Sequence[dict[str, Any]] | None,
) -> tuple[str | None, bool]:
    """Match a published finding to its GitHub/GitLab inline thread ID if present in timeline."""
    if not review_threads:
        return None, False
    comment_id = getattr(finding, "github_comment_id", None)
    f_path = _norm_path(getattr(finding, "file_path", None))
    f_line = getattr(finding, "line_start", None)

    # Pass 1: exact comment ID match across all threads
    if comment_id is not None:
        for th in review_threads:
            if not isinstance(th, dict):
                continue
            tid = str(th.get("id") or "").strip()
            if not tid:
                continue
            for c in th.get("comments") or []:
                if not isinstance(c, dict):
                    continue
                cid = c.get("database_id") or c.get("id")
                if cid is not None and str(cid) == str(comment_id):
                    return tid, bool(th.get("is_resolved"))

    # Pass 2: fallback match by exact path + close line if finding was already published
    if getattr(finding, "status", "") == "PUBLISHED" and f_path:
        for th in review_threads:
            if not isinstance(th, dict):
                continue
            tid = str(th.get("id") or "").strip()
            if not tid:
                continue
            t_path = _norm_path(th.get("path"))
            t_line = th.get("line")
            if t_path == f_path and f_line is not None and t_line is not None:
                try:
                    if abs(int(t_line) - int(f_line)) <= 3:
                        return tid, bool(th.get("is_resolved"))
                except (TypeError, ValueError):
                    pass
    return None, False


_HUNK_HDR_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)


def _estimate_shifted_line(
    file_path: str,
    original_line: int | None,
    incremental_diff: str,
) -> tuple[int | None, bool]:
    """Return `(remapped_line, hunk_touched)` using incremental diff hunks for `file_path`."""
    if original_line is None or not incremental_diff.strip():
        return original_line, False

    parsed_files = parse_unified_diff(incremental_diff)
    target = next((pf for pf in parsed_files if _norm_path(pf.path) == _norm_path(file_path)), None)
    if target is None:
        return original_line, False

    delta = 0
    touched = False
    for m in _HUNK_HDR_RE.finditer(target.raw_patch or ""):
        old_start = int(m.group(1))
        old_count = int(m.group(2)) if m.group(2) is not None else 1
        new_count = int(m.group(4)) if m.group(4) is not None else 1
        old_end = old_start + max(old_count, 1) - 1
        if old_start - 3 <= original_line <= old_end + 3:
            touched = True
        if old_end < original_line:
            delta += new_count - old_count
    remapped = max(1, original_line + delta)
    return remapped, touched


def _extract_file_snippet(
    worktree_path: Path | None,
    file_path: str | None,
    center_line: int | None,
    radius: int = 18,
) -> str:
    if worktree_path is None or not file_path:
        return ""
    norm = _norm_path(file_path)
    try:
        full = (worktree_path / norm).resolve()
        if not full.is_relative_to(worktree_path.resolve()) or not full.is_file():
            return ""
        lines = full.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        return ""
    if not lines:
        return ""
    line_no = max(1, min(len(lines), center_line or 1))
    start = max(1, line_no - radius)
    end = min(len(lines), line_no + radius)
    return "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, end + 1))


def _parse_llm_verification_json(raw_text: str) -> list[dict[str, Any]]:
    text = (raw_text or "").strip()
    if not text:
        return []
    m = _JSON_ARRAY_RE.search(text)
    candidate = m.group(1) if m else text
    start = candidate.find("[")
    end = candidate.rfind("]")
    if start == -1 or end == -1 or end <= start:
        return []
    try:
        parsed = json.loads(candidate[start : end + 1])
        return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


async def verify_prior_findings_across_rounds(
    *,
    prior_run_id: str,
    prior_findings: Sequence[Any],
    current_findings: Sequence[Any],
    incremental_diff: str,
    current_full_diff: str,
    worktree_path: Path | None = None,
    review_threads: Sequence[dict[str, Any]] | None = None,
    llm: Any | None = None,
    review_language: str = "en",
) -> list[dict[str, Any]]:
    """Verify prior OPEN findings against the latest commit delta and return serialized verification rows."""
    open_prior = [
        f
        for f in prior_findings
        if str(getattr(f, "resolution_status", "OPEN") or "OPEN").upper() == "OPEN"
    ]
    if not open_prior:
        return []

    # Sort: PUBLISHED first, then P0 > P1 > P2
    sev_rank = {"P0": 0, "P1": 1, "P2": 2}
    open_prior.sort(
        key=lambda f: (
            0 if str(getattr(f, "status", "")) == "PUBLISHED" else 1,
            sev_rank.get(str(getattr(f, "severity", "P2")).upper(), 9),
        )
    )
    open_prior = open_prior[:25]

    inc_files = {
        _norm_path(pf.path): pf
        for pf in parse_unified_diff(incremental_diff or "")
        if pf.path
    }
    full_files = {
        _norm_path(pf.path): pf
        for pf in parse_unified_diff(current_full_diff or "")
        if pf.path
    }

    # Index current deterministic findings for $0 check
    current_det_keys: set[tuple[str, str]] = {
        (_norm_path(getattr(f, "file_path", None)), str(getattr(f, "rule_id", "") or "").upper())
        for f in current_findings
        if _is_deterministic_rule(getattr(f, "rule_id", None))
    }
    current_all_by_file: dict[str, list[Any]] = {}
    for cf in current_findings:
        fp = _norm_path(getattr(cf, "file_path", None))
        current_all_by_file.setdefault(fp, []).append(cf)

    results_by_id: dict[str, PriorFindingVerification] = {}
    llm_candidates: list[tuple[Any, int | None, str | None, bool]] = []
    is_zh = str(review_language or "en").lower().startswith("zh")

    for pf in open_prior:
        fid = str(getattr(pf, "id", ""))
        f_path = _norm_path(getattr(pf, "file_path", None)) or None
        f_line = getattr(pf, "line_start", None)
        f_rule = str(getattr(pf, "rule_id", "AGENT-REVIEW") or "AGENT-REVIEW")
        f_sev = str(getattr(pf, "severity", "P1") or "P1")
        f_title = str(getattr(pf, "title", "") or "")
        thread_id, thread_resolved = _match_review_thread(pf, review_threads)

        # Case 1: File completely removed from worktree & current diff
        if f_path:
            file_removed = False
            if worktree_path is not None and worktree_path.exists():  # noqa: ASYNC240
                file_removed = not (worktree_path / f_path).exists()  # noqa: ASYNC240
            elif f_path in inc_files and not inc_files[f_path].added_lines and f_path not in full_files:
                file_removed = True

            if file_removed:
                results_by_id[fid] = PriorFindingVerification(
                    prior_finding_id=fid,
                    prior_run_id=prior_run_id,
                    rule_id=f_rule,
                    severity=f_sev,
                    title=f_title,
                    file_path=f_path,
                    line_start=f_line,
                    status="OUTDATED_REMOVED",
                    confidence=0.98,
                    evidence_summary=(
                        f"文件 `{f_path}` 已在新提交中被删除或移出当前变更集。"
                        if is_zh
                        else f"File `{f_path}` was deleted or removed from the PR in the new commits."
                    ),
                    current_file_path=None,
                    current_line_start=None,
                    matched_thread_id=thread_id,
                    matched_thread_resolved=thread_resolved,
                    verification_method="deterministic",
                )
                continue

        # Case 2: Deterministic static/policy rule resolved ($0 proof)
        if _is_deterministic_rule(f_rule):
            key = (f_path or "", f_rule.upper())
            if key not in current_det_keys:
                remapped_line, _ = _estimate_shifted_line(f_path or "", f_line, incremental_diff)
                results_by_id[fid] = PriorFindingVerification(
                    prior_finding_id=fid,
                    prior_run_id=prior_run_id,
                    rule_id=f_rule,
                    severity=f_sev,
                    title=f_title,
                    file_path=f_path,
                    line_start=f_line,
                    status="VERIFIED_FIXED",
                    confidence=0.99,
                    evidence_summary=(
                        f"确定性规则 `{f_rule}` 在最新提交上已完全通过，未再触发告警。"
                        if is_zh
                        else f"Deterministic rule `{f_rule}` no longer triggers on the latest commit."
                    ),
                    current_file_path=f_path,
                    current_line_start=remapped_line,
                    matched_thread_id=thread_id,
                    matched_thread_resolved=thread_resolved,
                    verification_method="deterministic",
                )
                continue
            remapped_line, _ = _estimate_shifted_line(f_path or "", f_line, incremental_diff)
            results_by_id[fid] = PriorFindingVerification(
                prior_finding_id=fid,
                prior_run_id=prior_run_id,
                rule_id=f_rule,
                severity=f_sev,
                title=f_title,
                file_path=f_path,
                line_start=f_line,
                status="STILL_OPEN",
                confidence=0.99,
                evidence_summary=(
                    f"确定性规则 `{f_rule}` 在最新提交上依然触发，问题尚未修复。"
                    if is_zh
                    else f"Deterministic rule `{f_rule}` still triggers on the latest commit."
                ),
                current_file_path=f_path,
                current_line_start=remapped_line,
                matched_thread_id=thread_id,
                matched_thread_resolved=thread_resolved,
                verification_method="deterministic",
            )
            continue

        # Case 3: File was NOT touched at all in incremental_diff -> deterministic STILL_OPEN ($0)
        if f_path and incremental_diff.strip() and f_path not in inc_files:
            results_by_id[fid] = PriorFindingVerification(
                prior_finding_id=fid,
                prior_run_id=prior_run_id,
                rule_id=f_rule,
                severity=f_sev,
                title=f_title,
                file_path=f_path,
                line_start=f_line,
                status="STILL_OPEN",
                confidence=0.95,
                evidence_summary=(
                    f"最新增量提交未修改 `{f_path}`，原问题所在代码块保持未动。"
                    if is_zh
                    else f"File `{f_path}` was not modified in the new commits; original code remains unchanged."
                ),
                current_file_path=f_path,
                current_line_start=f_line,
                matched_thread_id=thread_id,
                matched_thread_resolved=thread_resolved,
                verification_method="deterministic",
            )
            continue

        remapped_line, hunk_touched = _estimate_shifted_line(f_path or "", f_line, incremental_diff)
        # If file was modified elsewhere far away from target lines and no current hunk touched it
        if f_path and incremental_diff.strip() and f_path in inc_files and f_line is not None and not hunk_touched:
            results_by_id[fid] = PriorFindingVerification(
                prior_finding_id=fid,
                prior_run_id=prior_run_id,
                rule_id=f_rule,
                severity=f_sev,
                title=f_title,
                file_path=f_path,
                line_start=f_line,
                status="STILL_OPEN",
                confidence=0.88,
                evidence_summary=(
                    f"`{f_path}` 有其他区域改动，但原问题附近（重映射至 L{remapped_line}）未被修改。"
                    if is_zh
                    else f"`{f_path}` changed elsewhere, but lines around the finding (now L{remapped_line}) were untouched."
                ),
                current_file_path=f_path,
                current_line_start=remapped_line,
                matched_thread_id=thread_id,
                matched_thread_resolved=thread_resolved,
                verification_method="deterministic",
            )
            continue

        llm_candidates.append((pf, remapped_line, thread_id, thread_resolved))

    # Stage 2: Single batched LLM check for touched findings
    if llm_candidates and llm is not None:
        items_desc: list[str] = []
        for pf, remapped_line, _, _ in llm_candidates:
            fid = str(getattr(pf, "id", ""))
            f_path = _norm_path(getattr(pf, "file_path", None))
            snippet = _extract_file_snippet(worktree_path, f_path, remapped_line or getattr(pf, "line_start", None))
            items_desc.append(
                f"### Finding ID: {fid}\n"
                f"- Rule/Severity: [{getattr(pf, 'severity', 'P1')}] {getattr(pf, 'rule_id', '')}\n"
                f"- Location: {f_path or 'PR'}:L{getattr(pf, 'line_start', '?')} (estimated current line: L{remapped_line or '?'})\n"
                f"- Title: {getattr(pf, 'title', '')}\n"
                f"- Details: {str(getattr(pf, 'body_markdown', ''))[:400]}\n"
                + (f"- Current code around line:\n```\n{snippet[:1200]}\n```\n" if snippet else "")
            )

        lang_hint = (
            "Write `evidence_summary` in concise Chinese (1-2 sentences citing exact lines/symbols)."
            if is_zh
            else "Write `evidence_summary` in concise English (1-2 sentences citing exact lines/symbols)."
        )
        prompt = (
            "You are verifying whether previous PR review findings were fixed in the latest commits.\n"
            "Inspect the incremental diff and current code snippets strictly. Do NOT assume a finding is fixed "
            "unless the code genuinely resolves the root cause.\n\n"
            f"## Incremental Diff (prev_head..current_head)\n```diff\n{(incremental_diff or current_full_diff)[:14000]}\n```\n\n"
            "## Prior Findings to Verify\n"
            + "\n".join(items_desc)
            + "\n\nRespond ONLY with a JSON array matching this exact schema:\n"
            '[{"prior_finding_id": "...", "status": "VERIFIED_FIXED|PARTIALLY_ADDRESSED|STILL_OPEN|OUTDATED_REMOVED", '
            '"confidence": 0.0, "evidence_summary": "...", "current_line_start": 123}]\n'
            f"{lang_hint}"
        )
        try:
            ai_msg = await llm.ainvoke(prompt)
            raw_content = ai_msg.content if isinstance(ai_msg.content, str) else str(ai_msg.content)
            parsed_rows = _parse_llm_verification_json(raw_content)
            parsed_map = {str(r.get("prior_finding_id") or ""): r for r in parsed_rows}
            for pf, remapped_line, thread_id, thread_resolved in llm_candidates:
                fid = str(getattr(pf, "id", ""))
                row = parsed_map.get(fid)
                if not row:
                    continue
                raw_st = str(row.get("status") or "").strip().upper()
                valid_status: VerificationStatus = (
                    raw_st  # type: ignore[assignment]
                    if raw_st in {"VERIFIED_FIXED", "PARTIALLY_ADDRESSED", "STILL_OPEN", "OUTDATED_REMOVED"}
                    else "PARTIALLY_ADDRESSED"
                )
                try:
                    conf = max(0.0, min(1.0, float(row.get("confidence", 0.8))))
                except (TypeError, ValueError):
                    conf = 0.8
                cur_line = row.get("current_line_start")
                resolved_line = int(cur_line) if isinstance(cur_line, int) and cur_line > 0 else remapped_line
                f_path = _norm_path(getattr(pf, "file_path", None)) or None
                results_by_id[fid] = PriorFindingVerification(
                    prior_finding_id=fid,
                    prior_run_id=prior_run_id,
                    rule_id=str(getattr(pf, "rule_id", "AGENT-REVIEW") or "AGENT-REVIEW"),
                    severity=str(getattr(pf, "severity", "P1") or "P1"),
                    title=str(getattr(pf, "title", "") or ""),
                    file_path=f_path,
                    line_start=getattr(pf, "line_start", None),
                    status=valid_status,
                    confidence=round(conf, 2),
                    evidence_summary=str(row.get("evidence_summary") or "").strip()[:400],
                    current_file_path=f_path,
                    current_line_start=resolved_line,
                    matched_thread_id=thread_id,
                    matched_thread_resolved=thread_resolved,
                    verification_method="llm_verified",
                )
        except Exception as exc:
            logger.warning("Batched LLM prior-finding verification fallback to heuristic: %s", exc)

    # Fallback heuristic for any remaining touched findings when LLM wasn't invoked or missed an ID
    for pf, remapped_line, thread_id, thread_resolved in llm_candidates:
        fid = str(getattr(pf, "id", ""))
        if fid in results_by_id:
            continue
        f_path = _norm_path(getattr(pf, "file_path", None)) or None
        f_line = getattr(pf, "line_start", None)
        # Check if current run still raised an overlapping finding on the same file/line
        still_flagged = False
        if f_path and f_path in current_all_by_file:
            for cf in current_all_by_file[f_path]:
                c_line = getattr(cf, "line_start", None)
                if remapped_line is not None and c_line is not None and abs(int(c_line) - int(remapped_line)) <= 5:
                    still_flagged = True
                    break
        if still_flagged:
            st: VerificationStatus = "PARTIALLY_ADDRESSED"
            summary = (
                f"`{f_path}` 目标代码块已在新提交中改动，但本轮审查在 L{remapped_line or f_line} 附近仍有相关告警。"
                if is_zh
                else f"Code around `{f_path}` was modified, but the latest review still flags a related issue near L{remapped_line or f_line}."
            )
            conf = 0.72
        elif f_path and f_path in inc_files:
            st = "VERIFIED_FIXED"
            summary = (
                f"`{f_path}` 原问题所在代码块已在新提交中修改，且本轮审查未再复现该问题。"
                if is_zh
                else f"Target hunk in `{f_path}` was updated in the new commits and the issue no longer recurs in the latest review."
            )
            conf = 0.78
        else:
            st = "STILL_OPEN"
            summary = (
                "未能确认新提交已解决该问题，建议人工复核。"
                if is_zh
                else "Could not confirm resolution from the latest commits; manual check recommended."
            )
            conf = 0.60

        results_by_id[fid] = PriorFindingVerification(
            prior_finding_id=fid,
            prior_run_id=prior_run_id,
            rule_id=str(getattr(pf, "rule_id", "AGENT-REVIEW") or "AGENT-REVIEW"),
            severity=str(getattr(pf, "severity", "P1") or "P1"),
            title=str(getattr(pf, "title", "") or ""),
            file_path=f_path,
            line_start=f_line,
            status=st,
            confidence=conf,
            evidence_summary=summary,
            current_file_path=f_path,
            current_line_start=remapped_line,
            matched_thread_id=thread_id,
            matched_thread_resolved=thread_resolved,
            verification_method="heuristic",
        )

    # Preserve sorted input order
    return [results_by_id[str(getattr(pf, "id", ""))].to_dict() for pf in open_prior if str(getattr(pf, "id", "")) in results_by_id]
