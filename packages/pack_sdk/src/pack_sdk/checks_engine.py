"""Pure-Python declarative `$0` static policy engine for `.deepreviewer/checks.yaml`.

Zero arbitrary shell execution (immune to RCE & Fork PR poisoning when loaded from trusted `base_sha`).
Shared identically across Cloud PR Reviews, Local CLI, Git Hooks, IDE MCP Server, and CI Actions.

Supported rule primitives:
  1. `added_line_regex`: Match regex against added (`+`) diff lines on scoped paths.
  2. `protected_paths`: Flag changes touching sensitive directories/files (migrations, auth, workflows).
  3. `required_companion`: Require accompanying changes (e.g., API changes must include test updates).
  4. `forbidden_files`: Block edits/additions to frozen or prohibited paths.
  5. `pr_size_limit`: Warn when PR exceeds configured changed-file or added-line thresholds.
"""

from __future__ import annotations

import fnmatch
import logging
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from pack_sdk.seata_norms import StaticFinding

logger = logging.getLogger(__name__)

MAX_SCANNED_LINE_CHARS = 4096
MAX_REGEX_LENGTH = 512

CheckRuleType = Literal[
    "added_line_regex",
    "protected_paths",
    "required_companion",
    "forbidden_files",
    "pr_size_limit",
]
CheckSeverity = Literal["P0", "P1", "P2"]

DEFAULT_CHECKS_YAML_TEMPLATE = """version: 1
checks:
  - id: no-debug-print
    type: added_line_regex
    severity: P1
    paths: ["src/**/*.py", "pkg/**/*.go", "apps/**/*.ts", "apps/**/*.tsx"]
    exclude_paths: ["tests/**", "**/*_test.go", "**/*.test.ts", "**/*.spec.ts"]
    pattern: "\\\\b(fmt\\\\.Println|console\\\\.log)\\\\("
    title: "Avoid debug stdout print statements in production code"
    message: "Use the structured logger instead of raw stdout debug prints."
    suggested_fix: "Replace with logger.info(...) or remove debug output before merge."

  - id: guard-migrations
    type: protected_paths
    severity: P1
    paths: ["**/migrations/**", "**/alembic/versions/**", ".github/workflows/**"]
    title: "High-risk infrastructure or database migration file modified"
    message: "Double-check backward compatibility, idempotency, and rollback safety."

  - id: api-requires-tests
    type: required_companion
    severity: P1
    when_paths: ["apps/api/**/routes/*.py"]
    require_paths: ["tests/**"]
    title: "API route modified without accompanying test changes"
    message: "Add or update automated test coverage under tests/ alongside route changes."

  - id: block-private-keys
    type: forbidden_files
    severity: P0
    paths: ["**/*.pem", "**/*.key", "**/.env.production"]
    title: "Forbidden secret or frozen file committed"
    message: "Never commit private key materials or production environment files."

  - id: pr-size-guard
    type: pr_size_limit
    severity: P2
    max_files: 40
    max_added_lines: 1200
    exclude_paths: ["**/uv.lock", "**/package-lock.json", "**/pnpm-lock.yaml", "**/*.pb.go"]
    title: "Large PR exceeds recommended review size"
    message: "Consider splitting this PR into smaller, independently verifiable changes."
"""


class PolicyCheckRule(BaseModel):
    """Single declarative `$0` static check rule inside `.deepreviewer/checks.yaml`."""

    id: str = Field(min_length=1, max_length=64)
    type: CheckRuleType
    severity: CheckSeverity = "P1"
    title: str = Field(min_length=1, max_length=200)
    message: str = Field(default="", max_length=2000)
    suggested_fix: str = Field(default="", max_length=1500)
    enabled: bool = True

    # Shared path matchers
    paths: list[str] = Field(default_factory=list)
    exclude_paths: list[str] = Field(default_factory=list)

    # `added_line_regex`
    pattern: str | None = None
    case_sensitive: bool = True

    # `required_companion`
    when_paths: list[str] = Field(default_factory=list)
    require_paths: list[str] = Field(default_factory=list)

    # `pr_size_limit`
    max_files: int | None = None
    max_added_lines: int | None = None

    @field_validator("id")
    @classmethod
    def _validate_id(cls, v: str) -> str:
        clean = v.strip()
        if not re.match(r"^[A-Za-z0-9._-]+$", clean):
            raise ValueError(f"Rule id '{v}' may only contain letters, digits, '.', '_', and '-'.")
        return clean

    @model_validator(mode="after")
    def _validate_by_type(self) -> PolicyCheckRule:
        if self.type == "added_line_regex":
            if not self.pattern or not self.pattern.strip():
                raise ValueError(f"Rule '{self.id}' (added_line_regex) requires a non-empty `pattern`.")
            if len(self.pattern) > MAX_REGEX_LENGTH:
                raise ValueError(
                    f"Rule '{self.id}' regex length exceeds safety cap ({MAX_REGEX_LENGTH} chars)."
                )
            flags = 0 if self.case_sensitive else re.IGNORECASE
            try:
                re.compile(self.pattern, flags)
            except re.error as exc:
                raise ValueError(f"Rule '{self.id}' has invalid regex `{self.pattern}`: {exc}") from exc
        elif self.type in {"protected_paths", "forbidden_files"}:
            if not self.paths:
                raise ValueError(f"Rule '{self.id}' ({self.type}) requires non-empty `paths`.")
        elif self.type == "required_companion":
            if not self.when_paths or not self.require_paths:
                raise ValueError(
                    f"Rule '{self.id}' (required_companion) requires both `when_paths` and `require_paths`."
                )
        elif (
            self.type == "pr_size_limit"
            and (self.max_files is None or self.max_files < 1)
            and (self.max_added_lines is None or self.max_added_lines < 1)
        ):
            raise ValueError(
                f"Rule '{self.id}' (pr_size_limit) requires positive `max_files` or `max_added_lines`."
            )
        return self


class PolicyChecksFile(BaseModel):
    """Top-level schema for `.deepreviewer/checks.yaml`."""

    version: int = 1
    checks: list[PolicyCheckRule] = Field(default_factory=list)

    @field_validator("version")
    @classmethod
    def _validate_version(cls, v: int) -> int:
        if v != 1:
            raise ValueError(f"Unsupported checks.yaml version: {v} (expected 1).")
        return v


def _glob_matches(file_path: str, patterns: list[str]) -> bool:
    """Match a POSIX relative path against glob patterns (supporting `**/` zero-or-more segments)."""
    norm = file_path.strip().lstrip("./").replace("\\", "/")
    for raw_pat in patterns:
        pat = raw_pat.strip().lstrip("./").replace("\\", "/")
        if not pat:
            continue
        if fnmatch.fnmatch(norm, pat):
            return True
        # Handle `**/` matching root-level files too (e.g. `**/*.pem` matching `cert.pem`, `**/uv.lock` matching `uv.lock`)
        if pat.startswith("**/") and fnmatch.fnmatch(norm, pat[3:]):
            return True
        # Handle `dir/**` matching nested files at any depth
        if "/**/" in pat:
            collapsed = pat.replace("/**/", "/")
            if fnmatch.fnmatch(norm, collapsed):
                return True
        if pat.endswith("/**"):
            prefix = pat[:-3].rstrip("/")
            if norm == prefix or norm.startswith(prefix + "/"):
                return True
    return False


def _is_path_included(
    file_path: str,
    *,
    include_paths: list[str],
    exclude_paths: list[str],
) -> bool:
    if exclude_paths and _glob_matches(file_path, exclude_paths):
        return False
    if not include_paths:
        return True
    return _glob_matches(file_path, include_paths)


def parse_checks_yaml(raw_yaml: str) -> PolicyChecksFile:
    """Parse and strictly validate `.deepreviewer/checks.yaml` text."""
    text = (raw_yaml or "").strip()
    if not text:
        return PolicyChecksFile(version=1, checks=[])
    loaded = yaml.safe_load(text)
    if loaded is None:
        return PolicyChecksFile(version=1, checks=[])
    if not isinstance(loaded, dict):
        raise ValueError("checks.yaml root must be a YAML mapping containing `version: 1` and `checks: [...]`.")
    return PolicyChecksFile.model_validate(loaded)


def load_checks_from_dir(repo_or_trusted_dir: Path | None) -> tuple[PolicyChecksFile | None, str]:
    """Load `.deepreviewer/checks.yaml` from a trusted directory, returning `(parsed, raw_yaml)`."""
    if repo_or_trusted_dir is None or not repo_or_trusted_dir.exists():
        return None, ""
    candidate = repo_or_trusted_dir / ".deepreviewer" / "checks.yaml"
    if not candidate.exists() or not candidate.is_file():
        return None, ""
    raw = candidate.read_text(encoding="utf-8", errors="ignore")
    if not raw.strip():
        return None, ""
    return parse_checks_yaml(raw), raw


def evaluate_policy_checks(
    policy: PolicyChecksFile,
    *,
    parsed_files: list[Any],
    max_matches_per_rule: int = 10,
) -> list[StaticFinding]:
    """Evaluate all enabled declarative checks against parsed diff files at `$0` cost.

    `parsed_files` accepts `ParsedDiffFile` items (`.path: str`, `.added_lines: list[tuple[int, str]]`).
    """
    findings: list[StaticFinding] = []
    all_paths = [str(getattr(pf, "path", "")) for pf in parsed_files if getattr(pf, "path", "")]
    if not all_paths:
        return findings

    for rule in policy.checks:
        if not rule.enabled:
            continue
        rule_id = f"CHECK-{rule.id.upper()}"
        detail_msg = rule.message or rule.title
        if rule.suggested_fix:
            detail_msg = f"{detail_msg}\n\n**Suggested fix**: {rule.suggested_fix}"

        if rule.type == "added_line_regex" and rule.pattern:
            flags = 0 if rule.case_sensitive else re.IGNORECASE
            compiled = re.compile(rule.pattern, flags)
            hit_count = 0
            for pf in parsed_files:
                fpath = str(getattr(pf, "path", ""))
                if not fpath or not _is_path_included(
                    fpath, include_paths=rule.paths, exclude_paths=rule.exclude_paths
                ):
                    continue
                for line_no, line_text in getattr(pf, "added_lines", []) or []:
                    if compiled.search(str(line_text)[:MAX_SCANNED_LINE_CHARS]):
                        findings.append(
                            StaticFinding(
                                rule_id=rule_id,
                                severity=rule.severity,
                                category="policy_check",
                                title=rule.title,
                                message=detail_msg,
                                file_path=fpath,
                                line=int(line_no),
                                suggestion=rule.suggested_fix or None,
                            )
                        )
                        hit_count += 1
                        if hit_count >= max_matches_per_rule:
                            break
                if hit_count >= max_matches_per_rule:
                    break

        elif rule.type in {"protected_paths", "forbidden_files"}:
            hit_count = 0
            for pf in parsed_files:
                fpath = str(getattr(pf, "path", ""))
                if not fpath or not _is_path_included(
                    fpath, include_paths=rule.paths, exclude_paths=rule.exclude_paths
                ):
                    continue
                added_lines = getattr(pf, "added_lines", []) or []
                first_line = int(added_lines[0][0]) if added_lines else 1
                findings.append(
                    StaticFinding(
                        rule_id=rule_id,
                        severity=rule.severity,
                        category="forbidden_file" if rule.type == "forbidden_files" else "policy_check",
                        title=rule.title,
                        message=detail_msg,
                        file_path=fpath,
                        line=first_line,
                        suggestion=rule.suggested_fix or None,
                    )
                )
                hit_count += 1
                if hit_count >= max_matches_per_rule:
                    break

        elif rule.type == "required_companion":
            triggered_files = [
                p
                for p in all_paths
                if _is_path_included(
                    p, include_paths=rule.when_paths, exclude_paths=rule.exclude_paths
                )
            ]
            if triggered_files:
                has_companion = any(
                    _glob_matches(p, rule.require_paths) for p in all_paths
                )
                if not has_companion:
                    anchor = triggered_files[0]
                    findings.append(
                        StaticFinding(
                            rule_id=rule_id,
                            severity=rule.severity,
                            category="policy_check",
                            title=rule.title,
                            message=(
                                f"{detail_msg}\n\n"
                                f"Modified: `{', '.join(triggered_files[:5])}` without matching companion "
                                f"in `{', '.join(rule.require_paths)}`."
                            ),
                            file_path=anchor,
                            line=1,
                            suggestion=rule.suggested_fix or None,
                        )
                    )

        elif rule.type == "pr_size_limit":
            counted_files = [
                pf
                for pf in parsed_files
                if getattr(pf, "path", "")
                and not (rule.exclude_paths and _glob_matches(str(pf.path), rule.exclude_paths))
            ]
            file_count = len(counted_files)
            added_count = sum(len(getattr(pf, "added_lines", []) or []) for pf in counted_files)
            exceeded_parts: list[str] = []
            if rule.max_files is not None and file_count > rule.max_files:
                exceeded_parts.append(f"{file_count} files > limit {rule.max_files}")
            if rule.max_added_lines is not None and added_count > rule.max_added_lines:
                exceeded_parts.append(f"{added_count} added lines > limit {rule.max_added_lines}")
            if exceeded_parts:
                anchor = str(counted_files[0].path) if counted_files else all_paths[0]
                findings.append(
                    StaticFinding(
                        rule_id=rule_id,
                        severity=rule.severity,
                        category="policy_check",
                        title=rule.title,
                        message=f"{detail_msg} ({'; '.join(exceeded_parts)}).",
                        file_path=anchor,
                        line=1,
                        suggestion=rule.suggested_fix or None,
                    )
                )

    return findings
