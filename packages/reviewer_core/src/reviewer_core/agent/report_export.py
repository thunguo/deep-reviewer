"""Review Run report export formatters: Markdown, SARIF 2.1.0, and structured JSON."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from reviewer_core.cli.sarif import render_sarif_2_1_0
from reviewer_core.persistence import (
    FindingResolutionStatus,
    FindingStatus,
    Repository,
    ReviewFinding,
    ReviewRun,
)

_SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_SEV_ORDER = {"P0": 0, "P1": 1, "P2": 2}


def filter_exportable_findings(
    findings: Sequence[ReviewFinding],
    *,
    include_dismissed: bool = False,
) -> list[ReviewFinding]:
    """Filter findings for report export, dropping FALSE_POSITIVE / DISMISSED unless requested."""
    kept: list[ReviewFinding] = []
    for f in findings:
        if not include_dismissed:
            if (f.status or "").upper() in {
                FindingStatus.FALSE_POSITIVE.value,
                FindingStatus.DISMISSED.value,
            }:
                continue
            if (f.resolution_status or "").upper() == FindingResolutionStatus.FALSE_POSITIVE.value:
                continue
        kept.append(f)
    kept.sort(
        key=lambda item: (
            _SEV_ORDER.get((item.severity or "P2").upper(), 3),
            item.file_path or "",
            item.line_start or 0,
        )
    )
    return kept


def build_export_filename(
    repo: Repository,
    run: ReviewRun,
    fmt: str,
) -> str:
    safe_repo = _SAFE_SLUG_RE.sub("-", (repo.full_name or "repo").replace("/", "-")).strip("-")
    prefix = "mr" if (repo.forge_type or "").lower() == "gitlab" else "pr"
    ext = {"markdown": "md", "sarif": "sarif.json", "json": "json"}.get(fmt, "txt")
    return f"deepreviewer-{safe_repo}-{prefix}{run.pr_number}-{run.id[:8]}.{ext}"


def render_review_markdown(
    run: ReviewRun,
    repo: Repository,
    findings: Sequence[ReviewFinding],
    *,
    include_dismissed: bool = False,
    version: str = "1.16.0",
) -> str:
    """Render a clean, portable Markdown review report suitable for compliance or issue trackers."""
    sym = "!" if (repo.forge_type or "").lower() == "gitlab" else "#"
    kind = "Merge Request" if sym == "!" else "Pull Request"
    exported = filter_exportable_findings(findings, include_dismissed=include_dismissed)
    p0 = sum(1 for f in exported if (f.severity or "").upper() == "P0")
    p1 = sum(1 for f in exported if (f.severity or "").upper() == "P1")
    p2 = sum(1 for f in exported if (f.severity or "").upper() == "P2")

    lines: list[str] = [
        f"# DeepReviewer Report — `{repo.full_name}` {sym}{run.pr_number}",
        "",
        f"- **{kind}**: {run.pr_title or f'{kind} {sym}{run.pr_number}'}",
        f"- **Author**: `@{run.pr_author or 'unknown'}`",
        f"- **Status / Verdict**: `{run.status}` / `{run.merge_verdict or 'N/A'}`",
        f"- **Commit SHA**: `{(run.head_sha or '')[:12] or 'N/A'}` (base: `{run.base_branch}`)",
        f"- **Findings Included**: {len(exported)} (`P0`: {p0}, `P1`: {p1}, `P2`: {p2})",
        f"- **Exported At**: {datetime.now(UTC).isoformat()} (DeepReviewer v{version})",
        "",
    ]

    scorecard = run.scorecard_json or {}
    if isinstance(scorecard, dict) and scorecard:
        lines.extend(
            [
                "## Scorecard",
                "",
                "| Dimension | Score |",
                "| :--- | :---: |",
            ]
        )
        for dim, val in scorecard.items():
            if isinstance(val, (int, float)):
                label = dim.replace("_", " ").title()
                lines.append(f"| {label} | {val}/100 |")
        lines.append("")

    if run.summary_markdown and run.summary_markdown.strip():
        lines.extend(
            [
                "## Executive Summary",
                "",
                run.summary_markdown.strip(),
                "",
            ]
        )

    lines.append("## Findings")
    lines.append("")
    if not exported:
        lines.append("_No active findings in this export._")
        lines.append("")
        return "\n".join(lines)

    for idx, f in enumerate(exported, start=1):
        loc = f.file_path or "(repository-level)"
        if f.line_start:
            loc = (
                f"{loc}:L{f.line_start}-L{f.line_end}"
                if f.line_end and f.line_end != f.line_start
                else f"{loc}:L{f.line_start}"
            )
        status_note = f" · `{f.resolution_status}`" if f.resolution_status else ""
        lines.extend(
            [
                f"### {idx}. [{f.severity}] {f.title}",
                "",
                f"- **Rule**: `{f.rule_id}` · **Category**: `{f.category}` · **Location**: `{loc}`{status_note}",
                "",
                (f.body_markdown or "").strip(),
                "",
            ]
        )
        if f.suggested_code and f.suggested_code.strip():
            lines.extend(
                [
                    "**Suggested Fix**:",
                    "```",
                    f.suggested_code.strip(),
                    "```",
                    "",
                ]
            )

    return "\n".join(lines)


def render_review_json_payload(
    run: ReviewRun,
    repo: Repository,
    findings: Sequence[ReviewFinding],
    *,
    include_dismissed: bool = False,
    version: str = "1.16.0",
) -> dict[str, Any]:
    """Render structured machine-readable JSON export of a ReviewRun and its findings."""
    exported = filter_exportable_findings(findings, include_dismissed=include_dismissed)
    return {
        "schema_version": "deepreviewer.review_export.v1",
        "exported_at": datetime.now(UTC).isoformat(),
        "tool_version": version,
        "include_dismissed": include_dismissed,
        "repository": {
            "id": repo.id,
            "full_name": repo.full_name,
            "forge_type": repo.forge_type or "github",
            "pack_id": repo.pack_id,
        },
        "review": {
            "id": run.id,
            "pr_number": run.pr_number,
            "pr_title": run.pr_title,
            "pr_author": run.pr_author,
            "pr_url": run.pr_url,
            "base_branch": run.base_branch,
            "base_sha": run.base_sha,
            "head_sha": run.head_sha,
            "status": run.status,
            "merge_verdict": run.merge_verdict,
            "estimated_cost_usd": float(run.estimated_cost_usd or 0.0),
            "scorecard": run.scorecard_json or {},
            "summary_markdown": run.summary_markdown or "",
            "created_at": run.created_at.isoformat() if run.created_at else None,
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        },
        "findings_count": len(exported),
        "findings": [
            {
                "id": f.id,
                "rule_id": f.rule_id,
                "severity": f.severity,
                "category": f.category,
                "source_agent": f.source_agent,
                "title": f.title,
                "body_markdown": f.body_markdown,
                "file_path": f.file_path,
                "line_start": f.line_start,
                "line_end": f.line_end,
                "suggested_code": f.suggested_code,
                "status": f.status,
                "resolution_status": f.resolution_status,
            }
            for f in exported
        ],
    }


def render_review_sarif_payload(
    run: ReviewRun,
    repo: Repository,
    findings: Sequence[ReviewFinding],
    *,
    include_dismissed: bool = False,
    version: str = "1.16.0",
) -> dict[str, Any]:
    """Render standards-compliant SARIF 2.1.0 log reusing `reviewer_core.cli.sarif`."""
    exported = filter_exportable_findings(findings, include_dismissed=include_dismissed)
    return render_sarif_2_1_0(
        exported,
        tool_version=version,
        repo_name=repo.full_name,
    )
