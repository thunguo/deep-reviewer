"""Unified diff parsing (unidiff) and Go AST symbol extraction (tree-sitter-go)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from io import StringIO

import tree_sitter_go
from tree_sitter import Language, Parser
from unidiff import PatchSet
from unidiff.errors import UnidiffParseError

logger = logging.getLogger(__name__)

_GO_LANGUAGE = Language(tree_sitter_go.language())

# Generous upper bound for cached unified diffs (2 MB covers >99.9% of PRs without truncation).
# When exceeded, `cap_unified_diff_cleanly` truncates strictly on `diff --git` file or `@@` hunk
# boundaries so a hunk is NEVER sliced mid-way.
MAX_CACHED_DIFF_CHARS = 2_000_000

_FILE_SPLIT_RE = re.compile(r"(?m)^(?=diff --git )")
_HUNK_SPLIT_RE = re.compile(r"(?m)^(?=@@ -\d+)")
_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_DIFF_GIT_PATH_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")


def cap_unified_diff_cleanly(diff_text: str, max_chars: int = MAX_CACHED_DIFF_CHARS) -> str:
    """Cap a unified git diff at `max_chars` without ever slicing inside a hunk.

    - If `diff_text` is within `max_chars`, returns it unchanged.
    - Otherwise keeps as many complete `diff --git` file sections as fit.
    - If the very first file alone exceeds `max_chars`, keeps its header plus as many
      complete `@@ ... @@` hunks as fit so the output remains valid unified diff syntax.
    """
    if not diff_text or max_chars <= 0 or len(diff_text) <= max_chars:
        return diff_text

    sections = [s for s in _FILE_SPLIT_RE.split(diff_text) if s]
    if len(sections) <= 1:
        return _cap_single_file_on_hunk_boundary(diff_text, max_chars)

    kept: list[str] = []
    total = 0
    for sec in sections:
        if total + len(sec) <= max_chars:
            kept.append(sec)
            total += len(sec)
        elif not kept:
            # First file alone exceeds max_chars; truncate on complete hunk boundary.
            trimmed = _cap_single_file_on_hunk_boundary(sec, max_chars)
            if trimmed:
                kept.append(trimmed)
            break
        else:
            break
    return "".join(kept)


def _cap_single_file_on_hunk_boundary(file_section: str, max_chars: int) -> str:
    """Truncate a single file's unified diff on complete `@@` hunk boundaries."""
    parts = _HUNK_SPLIT_RE.split(file_section)
    if len(parts) <= 1:
        return file_section if len(file_section) <= max_chars else ""

    header = parts[0]
    if len(header) > max_chars:
        return ""

    kept = [header]
    total = len(header)
    for hunk in parts[1:]:
        if total + len(hunk) <= max_chars:
            kept.append(hunk)
            total += len(hunk)
        else:
            break
    return "".join(kept)


@dataclass(slots=True)
class ParsedFileDiff:
    """Structured diff information for a single changed file."""

    path: str
    is_added: bool
    is_removed: bool
    is_modified: bool
    added_lines: list[tuple[int, str]] = field(default_factory=list)
    removed_lines: list[tuple[int, str]] = field(default_factory=list)
    valid_right_lines: set[int] = field(default_factory=set)
    raw_patch: str = ""


def _patched_file_to_model(patched_file) -> ParsedFileDiff:
    added: list[tuple[int, str]] = []
    removed: list[tuple[int, str]] = []
    valid_right: set[int] = set()
    for hunk in patched_file:
        for line in hunk:
            if line.target_line_no is not None:
                valid_right.add(line.target_line_no)
            if line.is_added and line.target_line_no is not None:
                added.append((line.target_line_no, line.value.rstrip("\r\n")))
            elif line.is_removed and line.source_line_no is not None:
                removed.append((line.source_line_no, line.value.rstrip("\r\n")))
    return ParsedFileDiff(
        path=patched_file.path,
        is_added=patched_file.is_added_file,
        is_removed=patched_file.is_removed_file,
        is_modified=patched_file.is_modified_file,
        added_lines=added,
        removed_lines=removed,
        valid_right_lines=valid_right,
        raw_patch=str(patched_file),
    )


def _parse_single_file_diff_fallback(section: str) -> ParsedFileDiff | None:
    """Tolerant line-accurate unified diff scanner for malformed or truncated file patches."""
    lines = section.splitlines()
    if not lines:
        return None

    path = ""
    src_header = ""
    tgt_header = ""
    is_added = False
    is_removed = False

    for raw in lines[:12]:
        m_git = _DIFF_GIT_PATH_RE.match(raw)
        if m_git and not path:
            path = m_git.group(2).strip().strip('"')
        elif raw.startswith("--- "):
            src_header = raw[4:].strip()
            if src_header == "/dev/null":
                is_added = True
        elif raw.startswith("+++ "):
            tgt_header = raw[4:].strip()
            if tgt_header == "/dev/null":
                is_removed = True
            else:
                cleaned = tgt_header[2:] if tgt_header.startswith("b/") else tgt_header
                path = cleaned.split("\t", 1)[0].strip().strip('"')
        elif raw.startswith("new file mode"):
            is_added = True
        elif raw.startswith("deleted file mode"):
            is_removed = True

    if not path and src_header and src_header != "/dev/null":
        cleaned = src_header[2:] if src_header.startswith("a/") else src_header
        path = cleaned.split("\t", 1)[0].strip().strip('"')
    if not path:
        return None

    added: list[tuple[int, str]] = []
    removed: list[tuple[int, str]] = []
    valid_right: set[int] = set()
    in_hunk = False
    src_line = 0
    tgt_line = 0

    for raw in lines:
        m_hunk = _HUNK_HEADER_RE.match(raw)
        if m_hunk:
            src_line = int(m_hunk.group(1))
            tgt_line = int(m_hunk.group(2))
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if raw.startswith("\\"):
            # "\ No newline at end of file"
            continue
        if raw.startswith("+"):
            valid_right.add(tgt_line)
            added.append((tgt_line, raw[1:]))
            tgt_line += 1
        elif raw.startswith("-"):
            removed.append((src_line, raw[1:]))
            src_line += 1
        elif raw.startswith(" ") or raw == "":
            valid_right.add(tgt_line)
            src_line += 1
            tgt_line += 1

    return ParsedFileDiff(
        path=path,
        is_added=is_added,
        is_removed=is_removed,
        is_modified=not is_added and not is_removed,
        added_lines=added,
        removed_lines=removed,
        valid_right_lines=valid_right,
        raw_patch=section,
    )


def parse_unified_diff(diff_text: str) -> list[ParsedFileDiff]:
    """Parse a raw unified git diff into per-file line-accurate structures using unidiff.

    Falls back to per-file parsing and a tolerant line scanner when a patch contains
    truncated or malformed hunks so a single broken hunk never crashes a PR review.
    """
    if not diff_text or not diff_text.strip():
        return []
    try:
        patch = PatchSet(StringIO(diff_text))
        return [_patched_file_to_model(patched_file) for patched_file in patch]
    except UnidiffParseError as exc:
        logger.warning(
            "Strict unidiff parse failed (%s); falling back to per-file tolerant parser",
            exc,
        )

    results: list[ParsedFileDiff] = []
    sections = [s for s in _FILE_SPLIT_RE.split(diff_text) if s.strip()]
    if not sections:
        sections = [diff_text]

    for section in sections:
        try:
            sub_patch = PatchSet(StringIO(section))
            for patched_file in sub_patch:
                results.append(_patched_file_to_model(patched_file))
        except UnidiffParseError:
            fallback = _parse_single_file_diff_fallback(section)
            if fallback is not None:
                results.append(fallback)
    return results


@dataclass(slots=True)
class GoSymbol:
    """A top-level Go function, method, or type declaration located via tree-sitter-go."""

    kind: str
    name: str
    start_line: int
    end_line: int


def extract_go_symbols(source_code: str) -> list[GoSymbol]:
    """Extract Go function, method, and type symbols with 1-indexed line ranges via tree-sitter-go."""
    parser = Parser(_GO_LANGUAGE)
    source_bytes = source_code.encode("utf-8")
    tree = parser.parse(source_bytes)
    symbols: list[GoSymbol] = []

    def _walk(node) -> None:
        if node.type in {"function_declaration", "method_declaration"}:
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                symbols.append(
                    GoSymbol(
                        kind="method" if node.type == "method_declaration" else "function",
                        name=source_bytes[name_node.start_byte : name_node.end_byte].decode("utf-8", errors="ignore"),
                        start_line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                    )
                )
        elif node.type == "type_spec":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                symbols.append(
                    GoSymbol(
                        kind="type",
                        name=source_bytes[name_node.start_byte : name_node.end_byte].decode("utf-8", errors="ignore"),
                        start_line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                    )
                )
        for child in node.children:
            _walk(child)

    _walk(tree.root_node)
    return symbols


def find_enclosing_go_symbols(source_code: str, target_lines: list[int]) -> list[GoSymbol]:
    """Return Go symbols enclosing any of the modified 1-indexed line numbers."""
    symbols = extract_go_symbols(source_code)
    matched: list[GoSymbol] = []
    seen: set[tuple[str, int]] = set()
    for sym in symbols:
        if any(sym.start_line <= ln <= sym.end_line for ln in target_lines):
            key = (sym.name, sym.start_line)
            if key not in seen:
                seen.add(key)
                matched.append(sym)
    return matched
