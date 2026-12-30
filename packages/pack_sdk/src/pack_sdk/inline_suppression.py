"""Full-stack inline suppression parser (`deepreviewer-ignore`) with hard security floor.

Supports same-line (`line`) and preceding-line (`line - 1`) directives across common comment styles:
  - `// deepreviewer-ignore`
  - `# deepreviewer-ignore: no-fmt-println, AST-UNUSED -- intentional CLI stdout`
  - `/* deepreviewer-ignore: check-no-console-log */`
  - `-- deepreviewer-ignore: my-rule`
  - `<!-- deepreviewer-ignore -->`

Security Invariant:
  Hardcoded secret detections (`SEC-*`) and `forbidden_files` policy violations can NEVER be
  suppressed via inline code comments. Those remain strictly governed by repository-owner
  `pack.yaml` (`secret_allowlist_paths`) to prevent Fork PR or accidental security bypasses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Match comment prefix followed by `deepreviewer-ignore`, optional `: rule1, rule2`, optional reason.
_DIRECTIVE_RE = re.compile(
    r"""(?ix)
    (?: // | \# | /\* | -- | <!-- )
    \s*
    deepreviewer-ignore
    (?:
        \s* : \s*
        (?P<rules>[A-Za-z0-9_.,\-\s]+?)
    )?
    (?:
        \s* (?: -- | — | reason\s*: ) \s* (?P<reason>.*?)
    )?
    \s* (?: \*/ | --> )?
    \s* $
    """
)

_UNSUPPRESSIBLE_CATEGORIES: frozenset[str] = frozenset(
    {"forbidden_file", "secret", "secrets"}
)


@dataclass(frozen=True, slots=True)
class InlineSuppression:
    file_path: str
    line: int
    rule_ids: frozenset[str]  # Empty frozenset means blanket suppression (all suppressible rules)
    reason: str = ""


def _norm_path(path: str | None) -> str:
    return (path or "").strip().replace("\\", "/").lstrip("./")


def parse_inline_suppression_line(line_text: str) -> tuple[frozenset[str], str] | None:
    """Parse a single source line for a `deepreviewer-ignore` directive.

    Returns `(normalized_rule_ids, reason)` or `None` if no directive is present.
    An empty `frozenset()` indicates a blanket suppression for all suppressible rules.
    """
    if "deepreviewer-ignore" not in (line_text or "").lower():
        return None
    m = _DIRECTIVE_RE.search(line_text)
    if m is None:
        return None

    raw_rules = (m.group("rules") or "").strip()
    reason = (m.group("reason") or "").strip()
    if not raw_rules:
        return frozenset(), reason

    tokens = [tok.strip().upper() for tok in re.split(r"[,\s]+", raw_rules) if tok.strip()]
    return frozenset(tokens), reason


def extract_inline_suppressions(
    parsed_files: list[Any],
    *,
    repo_root: Path | None = None,
) -> dict[str, dict[int, InlineSuppression]]:
    """Collect `deepreviewer-ignore` directives from diff added lines (and `line - 1` on disk when available)."""
    suppressions: dict[str, dict[int, InlineSuppression]] = {}

    for pf in parsed_files:
        fpath = _norm_path(str(getattr(pf, "path", "")))
        if not fpath:
            continue
        file_map = suppressions.setdefault(fpath, {})
        added_lines: list[tuple[int, str]] = list(getattr(pf, "added_lines", []) or [])

        for line_no, text in added_lines:
            parsed = parse_inline_suppression_line(str(text))
            if parsed is not None:
                rules, reason = parsed
                file_map[int(line_no)] = InlineSuppression(
                    file_path=fpath,
                    line=int(line_no),
                    rule_ids=rules,
                    reason=reason,
                )

        # Also inspect existing lines right above modified lines (`line_no - 1`) on disk if available,
        # so an already-present `// deepreviewer-ignore` comment above a touched line still works.
        if repo_root is not None and added_lines:
            disk_path = (repo_root / fpath).resolve()
            try:
                disk_path.relative_to(repo_root.resolve())
                if disk_path.is_file() and disk_path.stat().st_size <= 2_000_000:
                    disk_lines = disk_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                    needed_prev = {int(ln) - 1 for ln, _ in added_lines if int(ln) > 1}
                    for prev_ln in needed_prev:
                        if prev_ln in file_map:
                            continue
                        if 1 <= prev_ln <= len(disk_lines):
                            parsed = parse_inline_suppression_line(disk_lines[prev_ln - 1])
                            if parsed is not None:
                                rules, reason = parsed
                                file_map[prev_ln] = InlineSuppression(
                                    file_path=fpath,
                                    line=prev_ln,
                                    rule_ids=rules,
                                    reason=reason,
                                )
            except (OSError, ValueError):
                pass

    return {k: v for k, v in suppressions.items() if v}


def is_unsuppressible_finding(finding: Any) -> bool:
    """Return True for hard security findings (`SEC-*` secrets & `forbidden_files`) that cannot be ignored inline."""
    rule_id = str(getattr(finding, "rule_id", "") or "").strip().upper()
    category = str(getattr(finding, "category", "") or "").strip().lower()
    if rule_id.startswith("SEC-"):
        return True
    return category in _UNSUPPRESSIBLE_CATEGORIES


def _rule_matches_directive(rule_id: str, directive_rules: frozenset[str]) -> bool:
    if not directive_rules:
        return True
    upper = rule_id.strip().upper()
    if upper in directive_rules:
        return True
    # Allow developers to write `deepreviewer-ignore: no-fmt-println` for `CHECK-NO-FMT-PRINTLN`
    if upper.startswith("CHECK-") and upper[len("CHECK-") :] in directive_rules:
        return True
    return any(f"CHECK-{r}" == upper for r in directive_rules)


def filter_suppressed_findings[T](
    findings: list[T],
    suppressions: dict[str, dict[int, InlineSuppression]],
) -> tuple[list[T], list[dict[str, Any]]]:
    """Filter out inline-suppressed findings while strictly preserving unsuppressible security findings."""
    if not findings or not suppressions:
        return list(findings), []

    kept: list[T] = []
    suppressed_records: list[dict[str, Any]] = []

    for item in findings:
        if is_unsuppressible_finding(item):
            kept.append(item)
            continue

        fpath = _norm_path(str(getattr(item, "file_path", "") or ""))
        line_no = getattr(item, "line_start", None)
        if line_no is None:
            line_no = getattr(item, "line", None)
        rule_id = str(getattr(item, "rule_id", "") or "")

        file_map = suppressions.get(fpath) if fpath else None
        matched_dir: InlineSuppression | None = None
        if file_map and isinstance(line_no, int) and line_no > 0:
            for candidate_ln in (line_no, line_no - 1):
                directive = file_map.get(candidate_ln)
                if directive is not None and _rule_matches_directive(rule_id, directive.rule_ids):
                    matched_dir = directive
                    break

        if matched_dir is not None:
            suppressed_records.append(
                {
                    "rule_id": rule_id,
                    "file_path": fpath,
                    "line_start": line_no,
                    "title": str(getattr(item, "title", "") or ""),
                    "suppression_line": matched_dir.line,
                    "reason": matched_dir.reason or "inline deepreviewer-ignore",
                }
            )
        else:
            kept.append(item)

    return kept, suppressed_records
