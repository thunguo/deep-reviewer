"""Regression tests for diff capping and tolerant unified diff parsing (PR #1148 crash)."""

from __future__ import annotations

from io import StringIO

from reviewer_core.github_gateway import cap_unified_diff_cleanly, parse_unified_diff
from unidiff import PatchSet

_SAMPLE_TWO_FILE_DIFF = "\n".join(
    [
        "diff --git a/pkg/rm/xa/xa_conn.go b/pkg/rm/xa/xa_conn.go",
        "index 1111111..2222222 100644",
        "--- a/pkg/rm/xa/xa_conn.go",
        "+++ b/pkg/rm/xa/xa_conn.go",
        "@@ -10,5 +10,7 @@ func (c *XAConn) Commit() error {",
        " \tif c.closed {",
        " \t\treturn errClosed",
        " \t}",
        "+\tc.markPrepared()",
        "+\tc.retryState = RetryPending",
        " \treturn c.commitInternal()",
        " }",
        "diff --git a/pkg/rm/xa/xa_manager.go b/pkg/rm/xa/xa_manager.go",
        "index 3333333..4444444 100644",
        "--- a/pkg/rm/xa/xa_manager.go",
        "+++ b/pkg/rm/xa/xa_manager.go",
        "@@ -42,8 +42,7 @@ func (m *XAManager) cleanup() {",
        " \tsource.GetKeeper().Range(func(key, value any) bool {",
        " \t\tconn, ok := value.(*XAConn)",
        " \t\tif !ok {",
        " \t\t\treturn true",
        " \t\t}",
        "-\t\tif conn.prepareTime.IsZero() {",
        "-\t\t\treturn true",
        "-\t\t}",
        "+\t\tprepared, hold, _ := conn.phaseTwoTimeoutSnapshot()",
        "+\t\tif !prepared || hold {",
        "+\t\t\treturn true",
        "+\t\t}",
        " \t\treturn true",
        " \t})",
        " }",
        "",
    ]
)


def test_parse_unified_diff_recovers_from_mid_hunk_truncation() -> None:
    """Reproduces PR #1148: diff chopped mid-hunk must not raise UnidiffParseError."""
    truncated = _SAMPLE_TWO_FILE_DIFF[: len(_SAMPLE_TWO_FILE_DIFF) - 95]

    parsed = parse_unified_diff(truncated)
    assert len(parsed) == 2

    # File 1 must be parsed with 100% accuracy via unidiff
    f1 = parsed[0]
    assert f1.path == "pkg/rm/xa/xa_conn.go"
    assert (13, "\tc.markPrepared()") in f1.added_lines
    assert (14, "\tc.retryState = RetryPending") in f1.added_lines
    assert 13 in f1.valid_right_lines
    assert 14 in f1.valid_right_lines

    # File 2 (truncated mid-hunk) must degrade gracefully without raising
    f2 = parsed[1]
    assert f2.path == "pkg/rm/xa/xa_manager.go"
    assert f2.is_modified is True
    assert 42 in f2.valid_right_lines
    assert any("prepareTime.IsZero" in content for _, content in f2.removed_lines)


def test_cap_unified_diff_cleanly_truncates_on_file_boundary() -> None:
    """Capping a multi-file diff must never leave a broken trailing hunk."""
    first_file_len = _SAMPLE_TWO_FILE_DIFF.index("diff --git a/pkg/rm/xa/xa_manager.go")
    capped = cap_unified_diff_cleanly(_SAMPLE_TWO_FILE_DIFF, max_chars=first_file_len + 80)

    patch = PatchSet(StringIO(capped))
    assert len(patch) == 1
    assert patch[0].path == "pkg/rm/xa/xa_conn.go"

    parsed = parse_unified_diff(capped)
    assert [p.path for p in parsed] == ["pkg/rm/xa/xa_conn.go"]


def test_cap_unified_diff_cleanly_handles_single_huge_file_on_hunk_boundary() -> None:
    """When a single file exceeds max_chars, truncate strictly on @@ hunk boundaries."""
    single_file_two_hunks = """diff --git a/big.go b/big.go
index 1111111..2222222 100644
--- a/big.go
+++ b/big.go
@@ -1,3 +1,4 @@
 package main
+var a = 1
 func f1() {}
 func f2() {}
@@ -50,3 +51,4 @@
 func f3() {}
+var b = 2
 func f4() {}
 func f5() {}
"""
    second_hunk_idx = single_file_two_hunks.index("@@ -50,3")
    capped = cap_unified_diff_cleanly(single_file_two_hunks, max_chars=second_hunk_idx + 20)

    patch = PatchSet(StringIO(capped))
    assert len(patch) == 1
    assert len(patch[0]) == 1
    assert parse_unified_diff(capped)[0].added_lines == [(2, "var a = 1")]


def test_cap_unified_diff_cleanly_preserves_250kb_diff_intact() -> None:
    """Diffs like PR #1148 (~252 KB) must pass through completely untouched under default 2 MB cap."""
    large_valid_diff = _SAMPLE_TWO_FILE_DIFF * 320
    assert len(large_valid_diff) > 250_000
    capped = cap_unified_diff_cleanly(large_valid_diff)
    assert capped == large_valid_diff
