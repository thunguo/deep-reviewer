"""Tests for DeepReviewer v1.3 M3: 5-language companion test discovery & 3-layer deterministic finding dedup."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from reviewer_core.agent.finding_dedup import (
    dedup_static_and_llm_findings,
    finding_overlaps_github_thread,
    suppress_waived_prior_findings,
)
from reviewer_core.agent.review_planner import (
    build_pr_context_bundle,
    discover_companion_tests,
)


@dataclass
class _StubFinding:
    rule_id: str
    severity: str
    category: str
    title: str
    body_markdown: str
    file_path: str | None = None
    line_start: int | None = None
    line_end: int | None = None


def test_five_language_companion_test_discovery_and_context_bundle(tmp_path: Path) -> None:
    """Verify $0 companion test discovery across Go, Python, TypeScript, Rust, and Java."""
    # Go
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "tx.go").write_text("package pkg\n\nfunc Commit() error { return nil }\n", encoding="utf-8")
    (tmp_path / "pkg" / "tx_test.go").write_text(
        "package pkg\n\nimport \"testing\"\n\nfunc TestCommitIdempotent(t *testing.T) {}\n",
        encoding="utf-8",
    )
    # Python
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "auth.py").write_text("def verify(tok: str) -> bool:\n    return bool(tok)\n", encoding="utf-8")
    (tmp_path / "tests" / "test_auth.py").write_text("def test_verify_valid_token():\n    assert True\n", encoding="utf-8")
    # TypeScript
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "cart.ts").write_text("export function total(n: number) { return n; }\n", encoding="utf-8")
    (tmp_path / "web" / "cart.test.ts").write_text('it("calculates cart total", () => {});\n', encoding="utf-8")
    # Rust inline #[cfg(test)]
    (tmp_path / "crates").mkdir()
    (tmp_path / "crates" / "wal.rs").write_text(
        "pub fn append() -> usize { 1 }\n\n#[cfg(test)]\nmod tests {\n  #[test]\n  fn test_append_entry() {}\n}\n",
        encoding="utf-8",
    )
    # Java
    java_main = tmp_path / "src" / "main" / "java" / "com" / "acme"
    java_test = tmp_path / "src" / "test" / "java" / "com" / "acme"
    java_main.mkdir(parents=True)
    java_test.mkdir(parents=True)
    (java_main / "Ledger.java").write_text("package com.acme;\nclass Ledger { int balance() { return 0; } }\n", encoding="utf-8")
    (java_test / "LedgerTest.java").write_text(
        "package com.acme;\nclass LedgerTest { @Test public void shouldReturnZeroBalance() {} }\n",
        encoding="utf-8",
    )
    # Uncovered production file
    (tmp_path / "src" / "untested.py").write_text("def danger():\n    return 42\n", encoding="utf-8")

    changed = [
        "pkg/tx.go",
        "pkg/tx_test.go",
        "src/auth.py",
        "web/cart.ts",
        "crates/wal.rs",
        "src/main/java/com/acme/Ledger.java",
        "src/untested.py",
    ]
    lines = discover_companion_tests(worktree_path=tmp_path, changed_paths=changed)
    joined = "\n".join(lines)

    assert "pkg/tx_test.go" in joined and "updated in PR" in joined and "TestCommitIdempotent" in joined
    assert "tests/test_auth.py" in joined and "NOT updated in PR" in joined and "test_verify_valid_token" in joined
    assert "web/cart.test.ts" in joined and "calculates cart total" in joined
    assert "crates/wal.rs" in joined and "inline `#[cfg(test)]`" in joined and "test_append_entry" in joined
    assert "LedgerTest.java" in joined and "shouldReturnZeroBalance" in joined
    assert "src/untested.py" in joined and "NO companion test file found" in joined

    diff = (
        "diff --git a/src/auth.py b/src/auth.py\n"
        "--- a/src/auth.py\n+++ b/src/auth.py\n@@ -1,2 +1,2 @@\n+def verify(tok: str) -> bool:\n"
    )
    bundle = build_pr_context_bundle(
        worktree_path=tmp_path,
        raw_diff=diff,
        changed_paths=changed,
        affected_symbols={},
    )
    assert "Companion Test Coverage Map" in bundle
    assert "test_verify_valid_token" in bundle


def test_three_layer_finding_dedup_and_github_thread_overlap() -> None:
    """Verify static-vs-LLM dedup, prior FALSE_POSITIVE/WONT_FIX suppression, and GitHub thread overlap."""
    det = [
        _StubFinding(
            rule_id="SEC-SECRET-001",
            severity="P0",
            category="security",
            title="Potential hardcoded secret detected (GitHub Token)",
            body_markdown="Remove hardcoded GitHub token credential from prod.py.",
            file_path="src/prod.py",
            line_start=20,
            line_end=20,
        )
    ]
    llm = [
        # Duplicate of deterministic secret finding on line 21
        _StubFinding(
            rule_id="AI-REVIEW-001",
            severity="P0",
            category="security",
            title="Hardcoded GitHub token secret committed",
            body_markdown="Never commit a hardcoded GitHub token in prod.py.",
            file_path="src/prod.py",
            line_start=21,
            line_end=21,
        ),
        # Genuine separate correctness finding
        _StubFinding(
            rule_id="AI-REVIEW-002",
            severity="P1",
            category="correctness",
            title="Nil pointer dereference on empty rollback context",
            body_markdown="Guard `undoLogMgr` against nil before calling `Undo`.",
            file_path="pkg/at_manager.go",
            line_start=162,
            line_end=165,
        ),
    ]

    kept_l1, suppressed_l1 = dedup_static_and_llm_findings(det, llm)
    assert len(kept_l1) == 2
    assert len(suppressed_l1) == 1
    assert suppressed_l1[0]["duplicate_of"] == "SEC-SECRET-001"

    # Layer 2: prior FALSE_POSITIVE on pkg/at_manager.go:163 suppresses AI-REVIEW-002,
    # while SEC-SECRET-001 is NEVER silently suppressed!
    prior_waived = [
        {
            "file_path": "pkg/at_manager.go",
            "line_start": 163,
            "line_end": 164,
            "rule_id": "AI-REVIEW-099",
            "title": "Nil pointer dereference on rollback context",
            "body_markdown": "Guard undoLogMgr against nil before Undo.",
            "resolution_status": "FALSE_POSITIVE",
        },
        {
            "file_path": "src/prod.py",
            "line_start": 20,
            "line_end": 20,
            "rule_id": "SEC-SECRET-001",
            "title": "Potential hardcoded secret detected",
            "body_markdown": "Secret",
            "resolution_status": "WONT_FIX",
        },
    ]
    kept_l2, suppressed_l2 = suppress_waived_prior_findings(kept_l1, prior_waived)
    assert len(kept_l2) == 1
    assert kept_l2[0].rule_id == "SEC-SECRET-001"
    assert len(suppressed_l2) == 1
    assert suppressed_l2[0]["reason"] == "prior_false_positive"

    # Layer 3: dynamic GitHub inline review thread overlap
    threads = [
        {
            "id": "PRRT_1",
            "path": "pkg/at_manager.go",
            "line": 162,
            "is_resolved": False,
            "comments": [
                {
                    "author": "seata-maintainer",
                    "body": "Please switch bare `SeataError` type assertion to `errors.As` so rollback errors are not swallowed.",
                }
            ],
        }
    ]
    assert finding_overlaps_github_thread(
        file_path="pkg/at_manager.go",
        line_start=162,
        line_end=163,
        title="Bare SeataError type assertion swallows rollback error",
        body_markdown="Use `errors.As` instead of bare type assertion.",
        review_threads=threads,
    ) is True
    assert finding_overlaps_github_thread(
        file_path="pkg/at_manager.go",
        line_start=18,
        line_end=18,
        title="Go 1.21 slices import breaks Go 1.20",
        body_markdown="Remove slices package.",
        review_threads=threads,
    ) is False
