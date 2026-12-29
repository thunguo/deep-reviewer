"""Three-layer deterministic finding deduplication and GitHub review-thread overlap detection."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]{3,}|[\u4e00-\u9fff]{2,}")
_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "when",
        "should",
        "could",
        "would",
        "must",
        "not",
        "are",
        "was",
        "were",
        "has",
        "have",
        "been",
        "will",
        "can",
        "may",
        "line",
        "code",
        "file",
        "error",
        "issue",
        "check",
        "please",
        "use",
        "using",
    }
)


def _norm_path(path: str | None) -> str:
    raw = (path or "").strip()
    while raw.startswith("./"):
        raw = raw[2:]
    return raw.lstrip("/")


def _extract_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for tok in _TOKEN_RE.findall((text or "").lower()):
        if tok in _STOPWORDS:
            continue
        tokens.add(tok)
    return tokens


def _lexical_overlap(text_a: str, text_b: str) -> tuple[float, int]:
    ta = _extract_tokens(text_a)
    tb = _extract_tokens(text_b)
    if not ta or not tb:
        return 0.0, 0
    inter = ta & tb
    union = ta | tb
    return len(inter) / len(union), len(inter)


def _lines_close(
    a_start: int | None,
    a_end: int | None,
    b_start: int | None,
    b_end: int | None,
    tolerance: int,
) -> bool:
    if a_start is None or b_start is None:
        return a_start is None and b_start is None
    ae = a_end if a_end is not None else a_start
    be = b_end if b_end is not None else b_start
    return not (ae + tolerance < b_start or be + tolerance < a_start)


def dedup_static_and_llm_findings[T](
    deterministic_findings: Sequence[T],
    llm_findings: Sequence[T],
) -> tuple[list[T], list[dict[str, Any]]]:
    """Layer 1: Keep deterministic findings and drop overlapping duplicate LLM findings on the same file (±2 lines)."""
    kept: list[T] = list(deterministic_findings)
    suppressed: list[dict[str, Any]] = []

    for cand in llm_findings:
        c_path = _norm_path(getattr(cand, "file_path", None))
        c_ls = getattr(cand, "line_start", None)
        c_le = getattr(cand, "line_end", None)
        c_cat = str(getattr(cand, "category", "") or "").lower()
        c_title = str(getattr(cand, "title", "") or "")
        c_body = str(getattr(cand, "body_markdown", "") or "")

        duplicate_of: str | None = None
        for existing in kept:
            e_path = _norm_path(getattr(existing, "file_path", None))
            if c_path != e_path:
                continue
            e_ls = getattr(existing, "line_start", None)
            e_le = getattr(existing, "line_end", None)
            if not _lines_close(c_ls, c_le, e_ls, e_le, tolerance=2):
                continue

            e_cat = str(getattr(existing, "category", "") or "").lower()
            e_title = str(getattr(existing, "title", "") or "")
            e_body = str(getattr(existing, "body_markdown", "") or "")

            if c_title.lower()[:60] == e_title.lower()[:60]:
                duplicate_of = str(getattr(existing, "rule_id", "") or e_title[:40])
                break
            jaccard, shared = _lexical_overlap(f"{c_title} {c_body}", f"{e_title} {e_body}")
            if (c_cat and c_cat == e_cat and (jaccard >= 0.25 or shared >= 2)) or jaccard >= 0.45:
                duplicate_of = str(getattr(existing, "rule_id", "") or e_title[:40])
                break

        if duplicate_of is not None:
            suppressed.append(
                {
                    "reason": "duplicate_of_existing_finding",
                    "duplicate_of": duplicate_of,
                    "file_path": c_path,
                    "line_start": c_ls,
                    "title": c_title[:120],
                }
            )
        else:
            kept.append(cand)

    return kept, suppressed


def suppress_waived_prior_findings[T](
    candidates: Sequence[T],
    prior_waived: Sequence[dict[str, Any]],
) -> tuple[list[T], list[dict[str, Any]]]:
    """Layer 2: On Re-Review, suppress findings previously marked FALSE_POSITIVE or WONT_FIX on this PR."""
    if not prior_waived:
        return list(candidates), []

    kept: list[T] = []
    suppressed: list[dict[str, Any]] = []

    for cand in candidates:
        c_path = _norm_path(getattr(cand, "file_path", None))
        c_ls = getattr(cand, "line_start", None)
        c_le = getattr(cand, "line_end", None)
        c_rule = str(getattr(cand, "rule_id", "") or "").strip()
        c_title = str(getattr(cand, "title", "") or "")
        c_body = str(getattr(cand, "body_markdown", "") or "")

        matched_prior: dict[str, Any] | None = None
        for prev in prior_waived:
            p_path = _norm_path(prev.get("file_path"))
            if c_path != p_path:
                continue
            p_rule = str(prev.get("rule_id") or "").strip()
            p_ls = prev.get("line_start")
            p_le = prev.get("line_end")
            p_title = str(prev.get("title") or "")
            p_body = str(prev.get("body_markdown") or "")

            # Never suppress a brand-new hardcoded secret leak silently
            if c_rule.startswith("SEC-SECRET-"):
                continue

            if not c_path and p_rule and c_rule == p_rule:
                matched_prior = prev
                break

            if _lines_close(c_ls, c_le, p_ls, p_le, tolerance=5):
                if p_rule and c_rule == p_rule and not c_rule.startswith("AI-REVIEW-"):
                    matched_prior = prev
                    break
                jaccard, shared = _lexical_overlap(f"{c_title} {c_body}", f"{p_title} {p_body}")
                if jaccard >= 0.30 or shared >= 3 or c_title.lower()[:50] == p_title.lower()[:50]:
                    matched_prior = prev
                    break

        if matched_prior is not None:
            suppressed.append(
                {
                    "reason": f"prior_{str(matched_prior.get('resolution_status') or 'waived').lower()}",
                    "file_path": c_path,
                    "line_start": c_ls,
                    "rule_id": c_rule,
                    "title": c_title[:120],
                }
            )
        else:
            kept.append(cand)

    return kept, suppressed


def finding_overlaps_github_thread(
    *,
    file_path: str | None,
    line_start: int | None,
    line_end: int | None,
    title: str,
    body_markdown: str,
    review_threads: Sequence[dict[str, Any]] | None,
) -> bool:
    """Layer 3: Return True if an existing GitHub inline review thread already discusses this file/line topic."""
    f_path = _norm_path(file_path)
    if not f_path or line_start is None or not review_threads:
        return False

    finding_text = f"{title} {body_markdown}"
    for th in review_threads:
        if not isinstance(th, dict):
            continue
        t_path = _norm_path(th.get("path"))
        if t_path != f_path:
            continue
        t_line = th.get("line")
        if t_line is not None and not _lines_close(line_start, line_end, int(t_line), int(t_line), tolerance=3):
            continue
        comments = th.get("comments") or []
        thread_text = " ".join(str(c.get("body") or "") for c in comments if isinstance(c, dict))
        if not thread_text.strip():
            continue
        jaccard, shared = _lexical_overlap(finding_text, thread_text)
        if jaccard >= 0.22 or shared >= 2:
            return True
    return False
