"""SARIF 2.1.0 serializer for GitHub Code Scanning and CI security integrations."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

SARIF_SCHEMA_URL = (
    "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/main/sarif-2.1/schema/sarif-schema-2.1.0.json"
)


def _severity_to_sarif_level(severity: str) -> str:
    sev = (severity or "").upper()
    if sev == "P0":
        return "error"
    if sev == "P1":
        return "warning"
    return "note"


def _severity_to_security_score(severity: str) -> str:
    sev = (severity or "").upper()
    if sev == "P0":
        return "9.0"
    if sev == "P1":
        return "6.5"
    if sev == "P2":
        return "3.5"
    return "1.0"


def render_sarif_2_1_0(
    findings: Sequence[Any],
    *,
    tool_version: str = "1.4.0",
    repo_name: str = "",
) -> dict[str, Any]:
    """Convert DeepReviewer findings into a standards-compliant SARIF 2.1.0 log object."""
    rules_by_id: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []

    for f in findings:
        rule_id = str(getattr(f, "rule_id", None) or "DEEPREVIEWER-001").strip()
        severity = str(getattr(f, "severity", None) or "P2").upper()
        category = str(getattr(f, "category", None) or "code_review").strip()
        title = str(getattr(f, "title", None) or rule_id).strip()
        body = str(getattr(f, "body_markdown", None) or title).strip()
        file_path = getattr(f, "file_path", None)
        line_start = getattr(f, "line_start", None)
        line_end = getattr(f, "line_end", None)
        suggested_code = getattr(f, "suggested_code", None)

        level = _severity_to_sarif_level(severity)

        if rule_id not in rules_by_id:
            rules_by_id[rule_id] = {
                "id": rule_id,
                "name": rule_id.replace("-", "_"),
                "shortDescription": {"text": title[:200]},
                "fullDescription": {"text": f"[{severity}] {category}: {title}"},
                "defaultConfiguration": {"level": level},
                "properties": {
                    "tags": [category, severity.lower(), "deepreviewer"],
                    "precision": "high" if rule_id.startswith("SEC-SECRET-") else "medium",
                    "security-severity": _severity_to_security_score(severity),
                },
            }

        msg_text = f"[{severity}] {title}\n\n{body}"
        if suggested_code:
            msg_text += f"\n\nSuggested fix:\n```\n{suggested_code}\n```"

        result_obj: dict[str, Any] = {
            "ruleId": rule_id,
            "level": level,
            "message": {"text": msg_text},
            "properties": {
                "severity": severity,
                "category": category,
                "source_agent": str(getattr(f, "source_agent", None) or "deepreviewer"),
            },
        }

        if file_path:
            clean_uri = str(file_path).strip().lstrip("/")
            while clean_uri.startswith("./"):
                clean_uri = clean_uri[2:]
            region: dict[str, Any] = {}
            if isinstance(line_start, int) and line_start >= 1:
                region["startLine"] = line_start
                if isinstance(line_end, int) and line_end >= line_start:
                    region["endLine"] = line_end
            phys_loc: dict[str, Any] = {
                "artifactLocation": {"uri": clean_uri},
            }
            if region:
                phys_loc["region"] = region
            result_obj["locations"] = [{"physicalLocation": phys_loc}]

        results.append(result_obj)

    run_obj: dict[str, Any] = {
        "tool": {
            "driver": {
                "name": "DeepReviewer",
                "version": tool_version,
                "informationUri": "https://github.com/thunguo/deep-reviewer",
                "rules": list(rules_by_id.values()),
            }
        },
        "results": results,
    }
    if repo_name:
        run_obj["properties"] = {"repository": repo_name}

    return {
        "$schema": SARIF_SCHEMA_URL,
        "version": "2.1.0",
        "runs": [run_obj],
    }
