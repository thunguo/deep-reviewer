"""DeepReviewer v1.8 M1 tests: Pure declarative `.deepreviewer/checks.yaml` $0 policy engine across Cloud, CLI, and MCP."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from pack_sdk.checks_engine import (
    DEFAULT_CHECKS_YAML_TEMPLATE,
    evaluate_policy_checks,
    parse_checks_yaml,
)
from reviewer_core.cli.local_review import LocalReviewOptions, run_local_review
from reviewer_core.cli.mcp_server import execute_local_changes_review, read_local_repo_rules
from reviewer_core.github_gateway import parse_unified_diff

from reviewer_core import __version__ as CORE_VERSION

SAMPLE_CHECKS_YAML = """version: 1
checks:
  - id: no-println
    type: added_line_regex
    severity: P1
    paths: ["src/**/*.py", "pkg/**/*.go"]
    exclude_paths: ["tests/**", "**/*_test.go"]
    pattern: "\\\\b(print\\\\(|fmt\\\\.Println)"
    title: "Avoid stdout debug print"
    message: "Use structured logger instead."
    suggested_fix: "logger.info(...)"

  - id: guard-migrations
    type: protected_paths
    severity: P1
    paths: ["migrations/**"]
    title: "Migration modified"
    message: "Verify zero-downtime compatibility."

  - id: api-tests
    type: required_companion
    severity: P1
    when_paths: ["src/api/**"]
    require_paths: ["tests/**"]
    title: "API changed without tests"
    message: "Update tests/ alongside src/api/ changes."

  - id: block-pem
    type: forbidden_files
    severity: P0
    paths: ["**/*.pem", "changes/dev.md"]
    title: "Forbidden file touched"
    message: "Never edit frozen/secret files."

  - id: size-guard
    type: pr_size_limit
    severity: P2
    max_files: 2
    max_added_lines: 3
    exclude_paths: ["**/uv.lock"]
    title: "PR too large"
    message: "Split into smaller PRs."
"""


def test_version_and_default_template_validates() -> None:
    assert tuple(int(p) for p in CORE_VERSION.split(".")) >= (1, 8, 0)
    parsed = parse_checks_yaml(DEFAULT_CHECKS_YAML_TEMPLATE)
    assert parsed.version == 1
    assert len(parsed.checks) == 5


def test_all_5_declarative_primitives_and_exclusions() -> None:
    policy = parse_checks_yaml(SAMPLE_CHECKS_YAML)
    diff = """diff --git a/src/api/users.py b/src/api/users.py
--- a/src/api/users.py
+++ b/src/api/users.py
@@ -1,1 +1,3 @@
 def get_user():
+    print("debug user")
+    return 1
diff --git a/migrations/0009.sql b/migrations/0009.sql
--- /dev/null
+++ b/migrations/0009.sql
@@ -0,0 +1,2 @@
+ALTER TABLE users ADD COLUMN x INT;
+SELECT 1;
diff --git a/certs/prod.pem b/certs/prod.pem
--- /dev/null
+++ b/certs/prod.pem
@@ -0,0 +1,1 @@
+secret-cert
diff --git a/uv.lock b/uv.lock
--- a/uv.lock
+++ b/uv.lock
@@ -1,1 +1,2 @@
 a
+b
"""
    parsed_files = parse_unified_diff(diff)
    findings = evaluate_policy_checks(policy, parsed_files=parsed_files)
    rule_ids = {f.rule_id for f in findings}
    assert rule_ids == {
        "CHECK-NO-PRINTLN",
        "CHECK-GUARD-MIGRATIONS",
        "CHECK-API-TESTS",
        "CHECK-BLOCK-PEM",
        "CHECK-SIZE-GUARD",
    }
    by_id = {f.rule_id: f for f in findings}
    assert by_id["CHECK-NO-PRINTLN"].file_path == "src/api/users.py"
    assert by_id["CHECK-NO-PRINTLN"].line == 2
    assert by_id["CHECK-BLOCK-PEM"].severity == "P0"

    # Excluded test file should NOT trigger added_line_regex, and companion test satisfies required_companion
    diff_with_test = """diff --git a/src/api/users.py b/src/api/users.py
--- a/src/api/users.py
+++ b/src/api/users.py
@@ -1,1 +1,2 @@
 def get_user():
+    return 2
diff --git a/tests/test_users.py b/tests/test_users.py
--- a/tests/test_users.py
+++ b/tests/test_users.py
@@ -1,1 +1,2 @@
 def test_u():
+    print("ok in test")
"""
    findings2 = evaluate_policy_checks(policy, parsed_files=parse_unified_diff(diff_with_test))
    assert findings2 == []


def test_invalid_checks_yaml_raises_clear_error() -> None:
    with pytest.raises(ValueError, match="invalid regex"):
        parse_checks_yaml(
            "version: 1\nchecks:\n  - id: bad\n    type: added_line_regex\n    title: bad\n    pattern: '[unclosed'\n"
        )
    with pytest.raises(ValueError, match="Unsupported checks.yaml version"):
        parse_checks_yaml("version: 2\nchecks: []\n")


def test_local_cli_fork_trust_isolation_and_mcp_integration(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    dr = repo / ".deepreviewer"
    dr.mkdir()
    (dr / "checks.yaml").write_text(
        """version: 1
checks:
  - id: no-eval
    type: added_line_regex
    severity: P0
    paths: ["**/*.py"]
    pattern: "\\\\beval\\\\("
    title: "Forbidden eval() call"
    message: "Never call eval() on untrusted input."
""",
        encoding="utf-8",
    )
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)

    # Untrusted PR tries to weaken checks.yaml AND introduce eval()!
    (dr / "checks.yaml").write_text("version: 1\nchecks: []\n", encoding="utf-8")
    (repo / "app.py").write_text("x = eval('1+1')\n", encoding="utf-8")

    # With default trust_local_config=False, checks.yaml MUST load from trusted HEAD (base), catching eval()!
    res = run_local_review(
        LocalReviewOptions(
            repo_path=repo,
            no_llm=True,
            trust_local_config=False,
            fail_on="p0",
        )
    )
    assert any(f.rule_id == "CHECK-NO-EVAL" and f.severity == "P0" for f in res.findings)
    assert res.exit_code == 1
    assert any("checks.yaml" in n for n in res.security_notices)

    # Restore checks.yaml and verify MCP get_repo_rules + review_local_changes
    subprocess.run(["git", "checkout", "--", ".deepreviewer/checks.yaml"], cwd=repo, check=True)
    rules = read_local_repo_rules(repo)
    assert len(rules["policy_checks"]) == 1
    assert rules["policy_checks"][0]["id"] == "no-eval"

    mcp_rev = execute_local_changes_review(repo, no_llm=True)
    assert any(f["rule_id"] == "CHECK-NO-EVAL" for f in mcp_rev["findings"])
