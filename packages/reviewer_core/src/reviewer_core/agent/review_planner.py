"""Cost-aware PR risk tiering, diff noise stripping, $0 context bundling, and incremental re-review planner.

Implements Strategies 2, 4, 6, 8, 9, and 11:
- Strips machine-generated diff noise (*.pb.go, *_mock.go, go.sum, vendor/, lockfiles)
- Pre-bundles enclosing Go AST functions + cross-file callers at $0 before any LLM call
- Recalibrates Tier 1 / Tier 2 / Tier 3 strictly on production code volume & distributed-tx primitives
- Automatically selects Incremental Commit Re-Review when safe (with transparent fallback to Full Review)
- Assigns per-tier USD budget ceilings for SoftBudgetGuardMiddleware
"""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from reviewer_core.github_gateway.ast_symbols import (
    detect_ast_language,
    extract_code_symbols,
    fence_lang_for_ast,
    is_caller_lookup_candidate,
    rg_globs_for_language,
)
from reviewer_core.github_gateway.diff_parser import parse_unified_diff

logger = logging.getLogger(__name__)

ReviewTier = Literal["tier1_light", "tier2_standard", "tier3_core_tx"]

# Seata-Go high-risk distributed transaction & protocol paths
_CORE_TX_PREFIXES = (
    "pkg/datasource/sql/undo/",
    "pkg/datasource/sql/exec/",
    "pkg/datasource/sql/xa/",
    "pkg/datasource/sql/at_",
    "pkg/rm/tcc/",
    "pkg/rm/xa/",
    "pkg/rm/two_phase",
    "pkg/tm/",
    "pkg/saga/statemachine/engine/",
    "pkg/saga/statemachine/process_ctrl/",
    "pkg/saga/statemachine/store/",
    "pkg/remoting/getty/",
    "pkg/remoting/grpc/",
    "pkg/remoting/processor/",
    "pkg/protocol/",
)

_NON_PROD_PREFIXES = (
    "docs/",
    "benchmark/",
    "changes/",
    ".github/",
    "testdata/",
    "samples/",
)

_NON_PROD_SUFFIXES = (
    "_test.go",
    ".md",
    ".txt",
    ".rst",
    ".png",
    ".jpg",
    ".svg",
    ".gitignore",
)

_NON_PROD_BASENAMES = {
    "license",
    "notice",
    "readme",
    "changelog",
    "makefile",
    ".golangci.yml",
    ".licenserc.yaml",
}

_GENERATED_SUFFIXES = (
    ".pb.go",
    "_pb.go",
    "_mock.go",
    ".gen.go",
    "_string.go",
    ".lock",
    ".sum",
    ".snap",
    ".min.js",
    ".min.css",
)

_GENERATED_BASENAMES = {
    "go.sum",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "uv.lock",
}

# Cross-language universal high-risk path tokens (security, auth, DB migrations, payments, concurrency, sandbox)
_UNIVERSAL_HIGH_RISK_PATH_TOKENS = (
    "auth",
    "security",
    "crypto",
    "oauth",
    "jwt",
    "rbac",
    "permission",
    "migration",
    "migrations/",
    "sql/",
    "payment",
    "billing",
    "sandbox",
    "webhook",
    "middleware",
    "concurrency",
    "lock",
)

# Semantic signals in production diffs that indicate real concurrency/2PC/protocol/security risk across languages
_HIGH_RISK_TX_PATTERNS = re.compile(
    r"\b("
    r"BranchCommit|BranchRollback|BranchRegister|BranchReport|"
    r"GlobalBegin|GlobalCommit|GlobalRollback|GlobalReport|"
    r"Undo|UndoLog|BeforeImage|AfterImage|LockKey|"
    r"XAConn|XAResource|ShouldBeHeld|ResetSession|XA_START|XA_END|XA_PREPARE|"
    r"RollbackFence|PrepareFence|CommitFence|tcc_fence_log|"
    r"Compensate|StateMachineEngine|ProcessRouter|"
    r"sync\.Mutex|sync\.RWMutex|atomic\.|chan\s|"
    r"NewOutgoingContext|SeataError|"
    r"asyncio\.Lock|threading\.Lock|RwLock|unsafe\s*\{|"
    r"subprocess\.|exec\(|eval\(|dangerouslySetInnerHTML|"
    r"hmac\.|scrypt|bcrypt|AESGCM|CREATE\s+TABLE|ALTER\s+TABLE|DROP\s+TABLE"
    r")\b|\bgo\s+func\s*\("
)


def _is_non_production_path(path: str) -> bool:
    norm = path.strip().lstrip("./").lower()
    if not norm:
        return True
    base = norm.rsplit("/", 1)[-1]
    if base in _NON_PROD_BASENAMES:
        return True
    if any(norm.startswith(p) for p in _NON_PROD_PREFIXES):
        return True
    if any(
        norm.endswith(s)
        for s in (
            *_NON_PROD_SUFFIXES,
            ".test.ts",
            ".test.tsx",
            ".spec.ts",
            ".spec.tsx",
            ".test.js",
            "_test.py",
        )
    ):
        return True
    return base.startswith("test_") and base.endswith(".py")


def _is_core_tx_path(path: str) -> bool:
    norm = path.strip().lstrip("./").lower()
    if _is_non_production_path(norm):
        return False
    if any(norm.startswith(p) for p in _CORE_TX_PREFIXES):
        return True
    return any(tok in norm for tok in _UNIVERSAL_HIGH_RISK_PATH_TOKENS)


@dataclass(slots=True)
class LargeDiffBundle:
    """Priority-ranked primary unified diff plus structured overflow index for large PRs (> 24KB)."""

    primary_diff: str
    overflow_index_markdown: str
    total_files: int
    included_files: list[str] = field(default_factory=list)
    overflow_files: list[str] = field(default_factory=list)
    was_chunked: bool = False


def rank_and_chunk_large_diff(
    cleaned_diff: str,
    *,
    max_primary_chars: int = 24_000,
) -> LargeDiffBundle:
    """Prevent silent tail-truncation blind spots on large PRs.

    Scores every file section by engineering risk (security/auth/tx/core > normal production > tests > docs),
    packs full diffs for the highest-priority files up to `max_primary_chars`, and builds a concise
    structured overflow manifest (path, +/- counts, hunk headers) for remaining files so the reviewer
    knows every file touched and can inspect overflow paths on demand via `read_file`/`grep`.
    """
    if not cleaned_diff or len(cleaned_diff) <= max_primary_chars:
        sections_small = [s for s in re.split(r"(?m)^(?=diff --git )", cleaned_diff or "") if s.strip()]
        paths_small: list[str] = []
        for sec in sections_small:
            m = re.match(r"diff --git a/(.+?) b/(.+)", sec)
            if m:
                paths_small.append(m.group(2).strip())
        return LargeDiffBundle(
            primary_diff=cleaned_diff or "",
            overflow_index_markdown="",
            total_files=len(paths_small),
            included_files=paths_small,
            overflow_files=[],
            was_chunked=False,
        )

    raw_sections = [s for s in re.split(r"(?m)^(?=diff --git )", cleaned_diff) if s.strip()]
    scored: list[tuple[int, int, str, str, int, int, list[str]]] = []
    for idx, sec in enumerate(raw_sections):
        m = re.match(r"diff --git a/(.+?) b/(.+)", sec)
        path = m.group(2).strip() if m else f"file-{idx}"
        added = 0
        removed = 0
        hunks: list[str] = []
        for ln in sec.splitlines():
            if ln.startswith("@@"):
                hunks.append(ln[:110])
            elif ln.startswith("+") and not ln.startswith("+++"):
                added += 1
            elif ln.startswith("-") and not ln.startswith("---"):
                removed += 1

        score = 50
        if _is_non_production_path(path):
            score = 10
        elif _is_core_tx_path(path):
            score = 100
        if _HIGH_RISK_TX_PATTERNS.search(sec):
            score += 35
        # Favor medium/high-signal diffs over massive boilerplate
        if added + removed > 400:
            score -= 10
        scored.append((score, idx, path, sec, added, removed, hunks[:4]))

    # Highest risk first; preserve original order for ties
    scored.sort(key=lambda item: (-item[0], item[1]))

    primary_parts: list[str] = []
    included_files: list[str] = []
    overflow_lines: list[str] = []
    overflow_files: list[str] = []
    used = 0

    for score, _idx, path, sec, added, removed, hunks in scored:
        if used + len(sec) <= max_primary_chars or not primary_parts:
            chunk = sec if len(sec) <= max_primary_chars else (sec[:max_primary_chars] + "\n... [single file truncated; inspect with read_file]\n")
            primary_parts.append(chunk)
            included_files.append(path)
            used += len(chunk)
        else:
            overflow_files.append(path)
            hunk_hint = "; ".join(hunks[:2]) if hunks else "modified"
            risk_tag = "HIGH-RISK" if score >= 85 else ("PROD" if score >= 40 else "TEST/DOC")
            overflow_lines.append(
                f"- `{path}` (+{added}/-{removed}, `{risk_tag}`) — {hunk_hint}"
            )

    overflow_md = ""
    if overflow_lines:
        overflow_md = (
            f"### Large PR Overflow Manifest ({len(overflow_files)} additional files ranked below primary diff cap)\n"
            "All files below ARE part of this PR; use `read_file` or `grep` if any high-risk or cross-file dependency requires inspection:\n"
            + "\n".join(overflow_lines[:60])
        )

    return LargeDiffBundle(
        primary_diff="".join(primary_parts),
        overflow_index_markdown=overflow_md,
        total_files=len(scored),
        included_files=included_files,
        overflow_files=overflow_files,
        was_chunked=bool(overflow_files),
    )


def is_generated_or_noisy_path(path: str) -> bool:
    norm = path.strip().lstrip("./").lower()
    if not norm:
        return False
    base = norm.rsplit("/", 1)[-1]
    if base in _GENERATED_BASENAMES or base.startswith("mock_"):
        return True
    if norm.startswith(("vendor/", "third_party/", "testdata/snapshots/")):
        return True
    return any(norm.endswith(s) for s in _GENERATED_SUFFIXES)


def strip_generated_diff_noise(raw_diff: str) -> tuple[str, list[str]]:
    """Remove generated/lockfile/vendor diff bodies while keeping a compact manifest of omitted files."""
    if not raw_diff:
        return "", []
    sections = re.split(r"(?m)^(?=diff --git )", raw_diff)
    kept: list[str] = []
    omitted: list[str] = []
    for sec in sections:
        if not sec.strip():
            continue
        m = re.match(r"diff --git a/(.+?) b/(.+)", sec)
        path = m.group(2).strip() if m else ""
        if path and is_generated_or_noisy_path(path):
            added = sum(1 for ln in sec.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
            removed = sum(1 for ln in sec.splitlines() if ln.startswith("-") and not ln.startswith("---"))
            omitted.append(f"`{path}` (+{added}/-{removed} lines, generated/lockfile omitted)")
            continue
        kept.append(sec)
    return "".join(kept), omitted


def _count_prod_diff_metrics(raw_diff: str) -> tuple[int, int, bool]:
    """Return `(prod_net_changed_lines, core_tx_net_changed_lines, has_high_risk_primitives)` safely even on truncated diffs."""
    if not raw_diff:
        return 0, 0, False
    prod_lines = 0
    core_tx_lines = 0
    has_risk = False
    try:
        parsed_files = parse_unified_diff(raw_diff)
    except Exception:
        # Fallback section-by-section scan for truncated/partial unified diffs
        for sec in re.split(r"(?m)^(?=diff --git )", raw_diff):
            m = re.match(r"diff --git a/(.+?) b/(.+)", sec)
            path = m.group(2).strip() if m else ""
            if not path or _is_non_production_path(path) or is_generated_or_noisy_path(path):
                continue
            added_lines = [
                ln[1:]
                for ln in sec.splitlines()
                if ln.startswith("+") and not ln.startswith("+++")
            ]
            removed_cnt = sum(
                1 for ln in sec.splitlines() if ln.startswith("-") and not ln.startswith("---")
            )
            delta = len(added_lines) + removed_cnt
            prod_lines += delta
            if _is_core_tx_path(path):
                core_tx_lines += delta
            if not has_risk and _HIGH_RISK_TX_PATTERNS.search("\n".join(added_lines)):
                has_risk = True
        return prod_lines, core_tx_lines, has_risk

    for pf in parsed_files:
        if _is_non_production_path(pf.path) or is_generated_or_noisy_path(pf.path):
            continue
        delta = len(pf.added_lines) + len(pf.removed_lines)
        prod_lines += delta
        if _is_core_tx_path(pf.path):
            core_tx_lines += delta
        if not has_risk:
            added_text = "\n".join(txt for _ln, txt in pf.added_lines)
            if _HIGH_RISK_TX_PATTERNS.search(added_text):
                has_risk = True
    return prod_lines, core_tx_lines, has_risk


def build_pr_context_bundle(
    *,
    worktree_path: Path | None,
    raw_diff: str,
    changed_paths: list[str],
    affected_symbols: dict[str, list[str]],
    max_chars: int = 11_000,
) -> str:
    """Zero-cost deterministic 5-language context bundle: full enclosing AST functions + cross-file callers.

    Supports Go, Python, TypeScript/JavaScript, Rust, and Java via official tree-sitter grammars,
    eliminating 15-40 redundant `read_file`/`grep`/`git diff` turns across parent and subagents.
    """
    if worktree_path is None or not worktree_path.exists():
        return ""

    parts: list[str] = [
        "<pr_context_bundle>",
        "WORKSPACE STATE: Already merged onto latest base branch. Do NOT run `pwd`, `git status`, `git rev-parse`, or `git diff`.",
    ]
    used_chars = sum(len(p) for p in parts)

    try:
        parsed_files = parse_unified_diff(raw_diff or "")
    except Exception as exc:
        logger.debug("Context bundle diff parse fallback: %s", exc)
        parsed_files = []
    changed_lines_by_file: dict[str, set[int]] = {}
    for pf in parsed_files:
        if pf.added_lines:
            changed_lines_by_file[pf.path] = {ln for ln, _txt in pf.added_lines}

    # 1. Extract complete enclosing function/method bodies across Go, Python, TS/JS, Rust, and Java
    caller_candidates: list[tuple[str, str, str]] = []  # (rel_path, sym_name, lang)
    supported_files = [
        p
        for p in changed_paths
        if detect_ast_language(p) is not None and not is_generated_or_noisy_path(p)
    ]
    # Prioritize production & high-risk files over test files
    supported_files.sort(
        key=lambda p: (_is_non_production_path(p), not _is_core_tx_path(p), p)
    )

    fn_budget = int(max_chars * 0.72)
    fn_blocks: list[str] = []
    fn_chars = 0
    for rel_path in supported_files[:10]:
        full_path = worktree_path / rel_path
        if not full_path.exists() or not full_path.is_file():
            continue
        lang = detect_ast_language(rel_path)
        if lang is None:
            continue
        try:
            src_text = full_path.read_text(encoding="utf-8", errors="ignore")
            src_lines = src_text.splitlines()
        except Exception as exc:
            logger.debug("Context bundle skipped file %s: %s", rel_path, exc)
            continue
        symbols = extract_code_symbols(src_text, rel_path)
        touched_lines = changed_lines_by_file.get(rel_path, set())
        if not symbols or not touched_lines:
            continue
        fence = fence_lang_for_ast(lang)
        for sym in symbols:
            if sym.kind not in {"function", "method"}:
                continue
            if not any(sym.start_line <= ln <= sym.end_line for ln in touched_lines):
                continue
            if is_caller_lookup_candidate(sym) and not _is_non_production_path(rel_path):
                caller_candidates.append((rel_path, sym.name, lang))
            # Cap single huge function to 110 lines
            s_idx = max(0, sym.start_line - 1)
            e_idx = min(len(src_lines), sym.end_line)
            if e_idx - s_idx > 110:
                first_touch = min(
                    ln for ln in touched_lines if sym.start_line <= ln <= sym.end_line
                )
                s_idx = max(sym.start_line - 1, first_touch - 40)
                e_idx = min(e_idx, s_idx + 110)
            numbered = "\n".join(f"{i + 1:4d}: {src_lines[i]}" for i in range(s_idx, e_idx))
            block = f"### `{rel_path}:{s_idx + 1}-{e_idx}` (`{sym.name}`)\n```{fence}\n{numbered}\n```"
            if fn_chars + len(block) > fn_budget:
                break
            fn_blocks.append(block)
            fn_chars += len(block)

    if fn_blocks:
        parts.append("\n## Enclosing Modified Functions ($0 Multi-Language AST pre-extracted)")
        parts.extend(fn_blocks)
        used_chars += fn_chars

    # 2. Extract cross-file callers via fast local `rg` across the symbol's language ecosystem
    caller_budget = max_chars - used_chars - 200
    if caller_budget > 400 and caller_candidates:
        caller_lines: list[str] = []
        seen_sym: set[str] = set()
        for src_file, sym_name, lang in caller_candidates[:6]:
            if sym_name in seen_sym:
                continue
            seen_sym.add(sym_name)
            globs = rg_globs_for_language(lang)
            cmd = ["rg", "-n", "--no-heading"]
            for g in globs:
                cmd.extend(["--glob", g])
            cmd.extend(["-w", sym_name, str(worktree_path)])
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                hits = []
                prefix = str(worktree_path).rstrip("/") + "/"
                for raw_ln in (proc.stdout or "").splitlines():
                    rel = raw_ln.removeprefix(prefix)
                    if rel.startswith(src_file + ":"):
                        continue
                    hits.append(rel[:160])
                    if len(hits) >= 4:
                        break
                if hits:
                    caller_lines.append(
                        f"- `{sym_name}` external callers:\n  " + "\n  ".join(hits)
                    )
            except Exception as exc:
                logger.debug("Caller ripgrep lookup skipped for %s: %s", sym_name, exc)
                continue
        if caller_lines:
            joined = "\n".join(caller_lines)[:caller_budget]
            parts.append("\n## Cross-File Callers ($0 ripgrep pre-extracted)\n" + joined)

    # 3. Companion test file discovery ($0 coverage map across Go, Python, TS/JS, Rust, Java)
    test_budget = max_chars - used_chars - 120
    if test_budget > 260:
        test_map_lines = discover_companion_tests(
            worktree_path=worktree_path,
            changed_paths=changed_paths,
            max_files=8,
        )
        if test_map_lines:
            joined_tests = "\n".join(test_map_lines)[:test_budget]
            parts.append("\n## Companion Test Coverage Map ($0 pre-extracted)\n" + joined_tests)

    parts.append("</pr_context_bundle>")
    return "\n".join(parts)


_GO_TEST_FN_RE = re.compile(r"^func\s+(Test[A-Za-z0-9_]+)\s*\(", re.MULTILINE)
_PY_TEST_FN_RE = re.compile(r"^\s*(?:async\s+)?def\s+(test_[A-Za-z0-9_]+)\s*\(", re.MULTILINE)
_TS_TEST_FN_RE = re.compile(r"""\b(?:it|test|describe)\s*\(\s*["'`]([^"'`\n]{2,64})["'`]""")
_RS_TEST_FN_RE = re.compile(r"#\[(?:tokio::)?test\]\s*(?:async\s+)?fn\s+([A-Za-z0-9_]+)\s*\(")
_JAVA_TEST_FN_RE = re.compile(r"@Test(?:\([^)]*\))?\s+(?:public\s+|protected\s+)?void\s+([A-Za-z0-9_]+)\s*\(")


def _extract_test_case_names(test_file: Path, lang: str, *, limit: int = 6) -> list[str]:
    try:
        src = test_file.read_text(encoding="utf-8", errors="ignore")[:32_000]
    except OSError:
        return []
    if lang == "go":
        matches = _GO_TEST_FN_RE.findall(src)
    elif lang == "python":
        matches = _PY_TEST_FN_RE.findall(src)
    elif lang == "typescript":
        matches = _TS_TEST_FN_RE.findall(src)
    elif lang == "rust":
        matches = _RS_TEST_FN_RE.findall(src)
    elif lang == "java":
        matches = _JAVA_TEST_FN_RE.findall(src)
    else:
        matches = []
    return list(dict.fromkeys(matches))[:limit]


def _find_companion_test_paths(worktree_path: Path, rel_path: str, lang: str) -> list[Path]:
    p = Path(rel_path)
    stem = p.stem
    parent = p.parent
    candidates: list[Path] = []

    if lang == "go":
        candidates.append(worktree_path / parent / f"{stem}_test.go")
    elif lang == "python":
        candidates.extend(
            [
                worktree_path / parent / f"test_{stem}.py",
                worktree_path / parent / f"{stem}_test.py",
                worktree_path / "tests" / f"test_{stem}.py",
            ]
        )
        tests_root = worktree_path / "tests"
        if tests_root.is_dir():
            candidates.extend(sorted(tests_root.rglob(f"test_{stem}.py"))[:2])
    elif lang == "typescript":
        for ext in (p.suffix, ".ts", ".tsx", ".js"):
            candidates.extend(
                [
                    worktree_path / parent / f"{stem}.test{ext}",
                    worktree_path / parent / f"{stem}.spec{ext}",
                    worktree_path / parent / "__tests__" / f"{stem}.test{ext}",
                    worktree_path / parent / "__tests__" / f"{stem}.spec{ext}",
                ]
            )
    elif lang == "rust":
        src_self = worktree_path / rel_path
        if src_self.is_file():
            try:
                if "#[cfg(test)]" in src_self.read_text(encoding="utf-8", errors="ignore"):
                    candidates.append(src_self)
            except OSError:
                pass
        tests_dir = worktree_path / "tests"
        if tests_dir.is_dir():
            candidates.extend(sorted(tests_dir.glob(f"*{stem}*.rs"))[:2])
    elif lang == "java":
        norm_s = rel_path.replace("\\", "/")
        if "/src/main/" in norm_s or norm_s.startswith("src/main/"):
            test_rel_base = norm_s.replace("src/main/", "src/test/", 1)
            tp = Path(test_rel_base)
            candidates.extend(
                [
                    worktree_path / tp.parent / f"{stem}Test.java",
                    worktree_path / tp.parent / f"{stem}Tests.java",
                ]
            )

    seen: set[Path] = set()
    found: list[Path] = []
    for c in candidates:
        if c.is_file() and c not in seen:
            seen.add(c)
            found.append(c)
    return found


def discover_companion_tests(
    *,
    worktree_path: Path | None,
    changed_paths: list[str],
    max_files: int = 8,
) -> list[str]:
    """Locate companion test files for modified production files across Go, Python, TS/JS, Rust, and Java."""
    if worktree_path is None or not worktree_path.exists():
        return []

    changed_set = {p.strip().lstrip("./") for p in changed_paths}
    prod_files = [
        p
        for p in changed_paths
        if not _is_non_production_path(p)
        and not is_generated_or_noisy_path(p)
        and detect_ast_language(p) is not None
    ]
    lines: list[str] = []
    for rel_path in prod_files[:max_files]:
        lang = detect_ast_language(rel_path)
        if lang is None:
            continue
        companions = _find_companion_test_paths(worktree_path, rel_path, lang)
        if not companions:
            lines.append(f"- `{rel_path}` -> **NO companion test file found** (verify if new unit tests are needed)")
            continue
        entries: list[str] = []
        for comp in companions[:2]:
            comp_rel = comp.relative_to(worktree_path).as_posix()
            is_inline_rust = comp_rel == rel_path and lang == "rust"
            updated_flag = "inline `#[cfg(test)]`" if is_inline_rust else (
                "updated in PR" if comp_rel in changed_set else "exists, NOT updated in PR"
            )
            cases = _extract_test_case_names(comp, lang)
            case_note = f"; tests: {', '.join(cases)}" if cases else ""
            entries.append(f"`{comp_rel}` ({updated_flag}{case_note})")
        lines.append(f"- `{rel_path}` -> " + "; ".join(entries))
    return lines


@dataclass(frozen=True, slots=True)
class IncrementalReviewScope:
    """Decision on whether a Re-Review runs in cheap Incremental Commit mode or Full Review mode."""

    is_incremental: bool
    reason: str
    prev_run_id: str = ""
    prev_head_sha: str = ""
    incremental_diff: str = ""
    incremental_changed_paths: tuple[str, ...] = ()
    unresolved_findings_summary: tuple[str, ...] = ()


def compute_incremental_review_scope(
    *,
    worktree_path: Path | None,
    current_head_sha: str,
    full_changed_paths: list[str],
    previous_run_id: str | None,
    previous_run_status: str | None,
    previous_head_sha: str | None,
    previous_open_findings: list[Any] | None,
    has_conflict: bool,
) -> IncrementalReviewScope:
    """Automatically choose Incremental Re-Review when safe; transparently fall back to Full Review on rebase/pivot."""
    if not previous_run_id or previous_run_status != "COMPLETED":
        return IncrementalReviewScope(
            is_incremental=False,
            reason="首次审查或上一轮审查未成功完成，执行全量审查。",
        )
    if not previous_head_sha or not current_head_sha or previous_head_sha == current_head_sha:
        return IncrementalReviewScope(
            is_incremental=False,
            reason="未检测到新提交 SHA 变更，执行标准审查。",
        )
    if has_conflict:
        return IncrementalReviewScope(
            is_incremental=False,
            reason="当前存在主干合并冲突，自动升级为全量审查以确保消解上下文完整。",
        )
    if worktree_path is None or not worktree_path.exists():
        return IncrementalReviewScope(
            is_incremental=False,
            reason="工作区不可用，回退全量审查。",
        )

    # Check if previous_head_sha is an ancestor of current_head_sha (detects force-push / rebase!)
    try:
        anc = subprocess.run(
            ["git", "-C", str(worktree_path), "merge-base", "--is-ancestor", previous_head_sha, current_head_sha],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if anc.returncode != 0:
            return IncrementalReviewScope(
                is_incremental=False,
                reason=f"检测到历史改写（force-push / rebase，{previous_head_sha[:7]} 非 {current_head_sha[:7]} 祖先），自动回退全量审查。",
            )

        diff_proc = subprocess.run(
            ["git", "-C", str(worktree_path), "diff", "--no-ext-diff", f"{previous_head_sha}..{current_head_sha}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        inc_diff = diff_proc.stdout or ""
    except Exception:
        return IncrementalReviewScope(
            is_incremental=False,
            reason="计算增量提交 Diff 失败，自动回退全量审查。",
        )

    if not inc_diff.strip():
        return IncrementalReviewScope(
            is_incremental=False,
            reason="增量提交无代码文本差异，回退全量审查。",
        )

    inc_files = [pf.path for pf in parse_unified_diff(inc_diff) if pf.path]
    if not inc_files:
        return IncrementalReviewScope(
            is_incremental=False,
            reason="增量 Diff 未解析到变更文件，回退全量审查。",
        )

    # If the new commits rewrote >60% of a multi-file PR (>4 files), fall back to Full Review
    total_files = max(1, len(full_changed_paths))
    if len(inc_files) > 4 and (len(inc_files) / total_files) > 0.60:
        return IncrementalReviewScope(
            is_incremental=False,
            reason=f"本次增量提交改动了 {len(inc_files)}/{total_files} 个文件（>60% 重写），自动升级为全量审查。",
        )

    unresolved_lines: list[str] = []
    for f in (previous_open_findings or [])[:15]:
        res_st = str(getattr(f, "resolution_status", "OPEN") or "OPEN")
        if res_st == "OPEN":
            unresolved_lines.append(
                f"- [{getattr(f, 'severity', 'P1')}] {getattr(f, 'rule_id', '')} "
                f"`{getattr(f, 'file_path', 'PR')}:{getattr(f, 'line_start', 0)}`: "
                f"{getattr(f, 'title', '')}"
            )

    return IncrementalReviewScope(
        is_incremental=True,
        reason=(
            f"增量复审模式（{previous_head_sha[:7]}..{current_head_sha[:7]}）："
            f"仅复审本次新增改动的 {len(inc_files)} 个文件并核验 {len(unresolved_lines)} 条历史未解决意见。"
        ),
        prev_run_id=previous_run_id,
        prev_head_sha=previous_head_sha,
        incremental_diff=inc_diff,
        incremental_changed_paths=tuple(inc_files),
        unresolved_findings_summary=tuple(unresolved_lines),
    )


@dataclass(frozen=True, slots=True)
class PRReviewPlan:
    """Concrete execution budget, subagent roster, and model-effort policy for one PR."""

    tier: ReviewTier
    reason: str
    enabled_subagents: tuple[str, ...]
    invariant_effort_override: str | None  # "high" ONLY for very large concurrent/2PC surgery; None = medium
    enable_rubric: bool
    chief_call_limit: int
    subagent_call_limits: dict[str, int] = field(default_factory=dict)
    tool_evict_tokens: int = 1800
    summarization_trigger_tokens: int = 55_000
    budget_usd: float = 0.25
    prod_files_count: int = 0
    core_tx_files_count: int = 0
    prod_changed_lines: int = 0
    is_incremental: bool = False

    def to_metadata(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "reason": self.reason,
            "enabled_subagents": list(self.enabled_subagents),
            "invariant_effort_override": self.invariant_effort_override,
            "enable_rubric": self.enable_rubric,
            "chief_call_limit": self.chief_call_limit,
            "subagent_call_limits": dict(self.subagent_call_limits),
            "tool_evict_tokens": self.tool_evict_tokens,
            "budget_usd": self.budget_usd,
            "prod_files_count": self.prod_files_count,
            "core_tx_files_count": self.core_tx_files_count,
            "prod_changed_lines": self.prod_changed_lines,
            "is_incremental": self.is_incremental,
        }


def build_pr_review_plan(
    *,
    pack_id: str,
    changed_paths: list[str],
    diff_chars: int,
    has_conflict: bool,
    ci_summary: dict[str, Any] | None,
    static_findings_count: int,
    raw_diff: str = "",
    preflight_passed: bool = True,
    incremental_scope: IncrementalReviewScope | None = None,
) -> PRReviewPlan:
    """Deterministically classify PR risk tier using production-code metrics, semantic tx risk, and $0 preflight results."""
    ci = ci_summary or {}
    ci_failing = int(ci.get("failing_count") or 0)
    ci_diag = ci.get("ai_diagnosis") if isinstance(ci.get("ai_diagnosis"), dict) else None
    has_completed_ci_diag = bool(
        ci_diag and ci_diag.get("status") == "COMPLETED" and ci_diag.get("markdown")
    )
    needs_ci_conflict_specialist = bool(
        has_conflict or (ci_failing > 0 and not has_completed_ci_diag)
    )

    active_paths = (
        list(incremental_scope.incremental_changed_paths)
        if incremental_scope and incremental_scope.is_incremental
        else changed_paths
    )
    active_diff = (
        incremental_scope.incremental_diff
        if incremental_scope and incremental_scope.is_incremental
        else raw_diff
    )

    prod_files = [
        p for p in active_paths if not _is_non_production_path(p) and not is_generated_or_noisy_path(p)
    ]
    core_tx_files = [p for p in prod_files if _is_core_tx_path(p)]
    prod_lines, core_tx_lines, has_high_risk_primitives = _count_prod_diff_metrics(active_diff)

    # Incremental Re-Review fast lane (60-80% cheaper than full re-review!)
    if incremental_scope and incremental_scope.is_incremental:
        subs: list[str] = []
        if core_tx_files and (core_tx_lines >= 40 or has_high_risk_primitives):
            subs.append("tx-invariant-reviewer")
        if needs_ci_conflict_specialist:
            subs.append("ci-and-conflict-specialist")
        return PRReviewPlan(
            tier="tier1_light" if not subs else "tier2_standard",
            reason=incremental_scope.reason,
            enabled_subagents=tuple(subs),
            invariant_effort_override=None,
            enable_rubric=False,
            chief_call_limit=8,
            subagent_call_limits={
                "tx-invariant-reviewer": 6,
                "ci-and-conflict-specialist": 6,
            },
            tool_evict_tokens=1800,
            budget_usd=0.14,
            prod_files_count=len(prod_files),
            core_tx_files_count=len(core_tx_files),
            prod_changed_lines=prod_lines,
            is_incremental=True,
        )

    # Tier 1: Non-production only OR tiny localized non-core prod fix (<=1 file, <=35 net lines, no tx primitives)
    is_tiny_safe_prod = bool(
        len(prod_files) <= 1
        and not core_tx_files
        and prod_lines <= 35
        and not has_high_risk_primitives
        and preflight_passed
    )
    if (not prod_files or is_tiny_safe_prod) and not has_conflict and diff_chars < 65_000:
        subs = []
        if needs_ci_conflict_specialist:
            subs.append("ci-and-conflict-specialist")
        if not preflight_passed or static_findings_count > 0:
            subs.append("norms-and-static-auditor")
        return PRReviewPlan(
            tier="tier1_light",
            reason=(
                f"轻量变更（{len(prod_files)} 个生产文件，净改动 {prod_lines} 行），"
                "由主控模型直接完成精准审查，免除子代理开销。"
            ),
            enabled_subagents=tuple(subs),
            invariant_effort_override=None,
            enable_rubric=False,
            chief_call_limit=10,
            subagent_call_limits={
                "norms-and-static-auditor": 6,
                "ci-and-conflict-specialist": 6,
            },
            tool_evict_tokens=1800,
            budget_usd=0.08,
            prod_files_count=len(prod_files),
            core_tx_files_count=len(core_tx_files),
            prod_changed_lines=prod_lines,
        )

    # Tier 3: ONLY genuine multi-file core distributed-tx surgery or large production architecture PR
    is_tier3 = bool(
        (
            pack_id == "seata-go"
            and core_tx_files
            and (
                len(core_tx_files) >= 3
                or (core_tx_lines >= 180 and has_high_risk_primitives)
                or (len(core_tx_files) >= 2 and core_tx_lines >= 120 and has_high_risk_primitives)
            )
        )
        or len(prod_files) >= 10
        or prod_lines >= 450
    )
    if is_tier3:
        subs = ["tx-invariant-reviewer"]
        # Only summon e2e-and-chaos-engineer when preflight failed OR genuine large core-tx change warrants E2E/chaos
        if (not preflight_passed) or (len(core_tx_files) >= 2 and core_tx_lines >= 150):
            subs.append("e2e-and-chaos-engineer")
        if (not preflight_passed) or static_findings_count > 0:
            subs.append("norms-and-static-auditor")
        if needs_ci_conflict_specialist:
            subs.append("ci-and-conflict-specialist")
        # Keep `medium` by default for cache consistency; escalate to `high` ONLY for very heavy core-tx concurrency surgery
        use_high_effort = bool(core_tx_lines >= 260 and has_high_risk_primitives)
        return PRReviewPlan(
            tier="tier3_core_tx",
            reason=(
                f"核心高危分布式事务/架构变更（{len(core_tx_files)} 个核心事务文件，生产净改动 {prod_lines} 行），"
                "启用旗舰事务不变量专家与按需专项子代理。"
            ),
            enabled_subagents=tuple(subs),
            invariant_effort_override="high" if use_high_effort else None,
            enable_rubric=True,
            chief_call_limit=12,
            subagent_call_limits={
                "tx-invariant-reviewer": 12,
                "e2e-and-chaos-engineer": 8,
                "norms-and-static-auditor": 6,
                "ci-and-conflict-specialist": 6,
            },
            tool_evict_tokens=1800,
            budget_usd=0.50,
            prod_files_count=len(prod_files),
            core_tx_files_count=len(core_tx_files),
            prod_changed_lines=prod_lines,
        )

    # Tier 2: Standard production PR — lean single-pass flagship invariant audit (no redundant norms/e2e when $0 preflight passed!)
    subs = []
    if prod_files:
        subs.append("tx-invariant-reviewer")
    if (not preflight_passed) or static_findings_count > 0:
        subs.append("norms-and-static-auditor")
    if needs_ci_conflict_specialist:
        subs.append("ci-and-conflict-specialist")

    return PRReviewPlan(
        tier="tier2_standard",
        reason=(
            f"常规生产代码改动（{len(prod_files)} 个生产文件，{len(core_tx_files)} 个核心事务文件，净改动 {prod_lines} 行），"
            "仅挂载精简专家子代理，$0 预检已通过项不重复调用。"
        ),
        enabled_subagents=tuple(subs),
        invariant_effort_override=None,
        enable_rubric=False,
        chief_call_limit=11,
        subagent_call_limits={
            "tx-invariant-reviewer": 10,
            "norms-and-static-auditor": 6,
            "ci-and-conflict-specialist": 6,
        },
        tool_evict_tokens=1800,
        budget_usd=0.22,
        prod_files_count=len(prod_files),
        core_tx_files_count=len(core_tx_files),
        prod_changed_lines=prod_lines,
    )


HARD_STATIC_CATEGORIES = frozenset({"asf_compliance", "go120_compatibility", "test_quality"})
HARD_STATIC_RULE_PREFIXES = ("SEATA-NORM-", "SEATA-GO120-", "SEATA-TEST-", "SEC-SECRET-")


def is_hard_deterministic_finding(item: Any) -> bool:
    """Return True for zero-ambiguity governance/compiler facts; False for heuristic regex suspects (e.g. SEATA-TX-*)."""
    cat = str(getattr(item, "category", "") or "")
    rule_id = str(getattr(item, "rule_id", "") or "")
    return cat in HARD_STATIC_CATEGORIES or rule_id.startswith(HARD_STATIC_RULE_PREFIXES)


def format_preflight_facts_block(
    *,
    pack_id: str,
    changed_paths: list[str],
    static_findings: list[Any],
    affected_symbols: dict[str, list[str]],
    ci_summary: dict[str, Any] | None,
    go_build_output: str | None = None,
    go_vet_output: str | None = None,
    go_test_output: str | None = None,
    goimports_output: str | None = None,
    omitted_generated_files: list[str] | None = None,
    plan: PRReviewPlan | None = None,
    incremental_scope: IncrementalReviewScope | None = None,
) -> str:
    """Build compact `<precomputed_facts>` injected into the dynamic User Message so LLMs never repeat $0 checks."""
    lines: list[str] = ["<precomputed_facts>"]
    if plan is not None:
        lines.append(
            f"- Review Mode & Tier: `{'INCREMENTAL' if plan.is_incremental else 'FULL'}` / `{plan.tier}` "
            f"(Budget ceiling: `${plan.budget_usd:.2f}`)\n"
            f"- Active Specialists (MAX 1 call each; others are masked): {list(plan.enabled_subagents) or 'NONE — handle directly without calling `task`'}"
        )

    if incremental_scope and incremental_scope.is_incremental:
        lines.append(f"- Incremental Scope: {incremental_scope.reason}")
        if incremental_scope.unresolved_findings_summary:
            lines.append("- Previous Round Unresolved Findings to VERIFY FIXED/UNFIXED:")
            lines.extend(f"  {item}" for item in incremental_scope.unresolved_findings_summary)
        else:
            lines.append("- Previous Round Unresolved Findings: 0 (audit only newly introduced lines for regressions).")

    hard_findings = [f for f in static_findings if is_hard_deterministic_finding(f)]
    heuristic_suspects = [f for f in static_findings if not is_hard_deterministic_finding(f)]

    if pack_id == "seata-go":
        rule_ids = {getattr(f, "rule_id", "") for f in static_findings}
        checks = [
            ("changes/ freeze", "PASS" if "SEATA-NORM-001" not in rule_ids else "FAIL"),
            ("bilingual release-note", "PASS" if "SEATA-NORM-002" not in rule_ids else "FAIL"),
            ("WIP title/label check", "PASS" if "SEATA-NORM-003" not in rule_ids else "FAIL"),
            ("ASF license headers (new files)", "PASS" if "SEATA-NORM-004" not in rule_ids else "FAIL"),
            ("Go 1.20 stdlib compatibility", "PASS" if not any(r.startswith("SEATA-GO120") for r in rule_ids) else "FAIL"),
        ]
        lines.append("- Deterministic Governance & Compiler Checks ($0 pre-verified):")
        for cname, cstat in checks:
            lines.append(f"  - {cname}: {cstat}")

    if hard_findings:
        lines.append(f"- Confirmed Hard Static Findings ({len(hard_findings)}, automatically included):")
        for sf in hard_findings[:12]:
            lines.append(
                f"  - [{sf.severity}] {sf.rule_id} `{sf.file_path or 'PR'}:{sf.line_start or 0}`: {sf.title}"
            )
    else:
        lines.append("- Confirmed Hard Static Findings: 0 (do NOT re-check passing ASF license / release-note / changes/ rules).")

    if heuristic_suspects:
        lines.append(
            f"- Heuristic Code Suspects to VERIFY OR DISMISS ({len(heuristic_suspects)} — NOT auto-published; "
            "include in `review-findings-json` ONLY if confirmed genuine, otherwise OMIT from JSON):"
        )
        for sf in heuristic_suspects[:12]:
            lines.append(
                f"  - [SUSPECT {sf.severity}] {sf.rule_id} `{sf.file_path or 'PR'}:{sf.line_start or 0}`: {sf.title}"
            )

    if omitted_generated_files:
        lines.append(f"- Generated/Lockfile Diffs Omitted ({len(omitted_generated_files)}):")
        for item in omitted_generated_files[:10]:
            lines.append(f"  - {item}")

    if affected_symbols:
        lines.append("- Affected Go AST Symbols:")
        for fp, syms in list(affected_symbols.items())[:10]:
            lines.append(f"  - `{fp}`: {', '.join(syms[:6])}")

    if go_build_output is not None:
        lines.append(f"- Pre-run Go 1.20 `go build` ($0):\n```\n{go_build_output[:900]}\n```")
    if go_vet_output is not None:
        lines.append(f"- Pre-run `go vet` ($0):\n```\n{go_vet_output[:900]}\n```")
    if go_test_output is not None:
        lines.append(f"- Pre-run `go test -race -count=1` ($0):\n```\n{go_test_output[:1400]}\n```")
    if goimports_output is not None:
        lines.append(f"- Pre-run `goimports` ($0): {goimports_output[:400]}")

    ci = ci_summary or {}
    ci_diag = ci.get("ai_diagnosis") if isinstance(ci.get("ai_diagnosis"), dict) else None
    if ci_diag and ci_diag.get("status") == "COMPLETED" and ci_diag.get("markdown"):
        lines.append(
            "- Pre-computed CI Failure Diagnosis (reuse directly; do NOT re-inspect workflow YAMLs):\n"
            + str(ci_diag["markdown"])[:1500]
        )

    lines.append("</precomputed_facts>")
    return "\n".join(lines)
