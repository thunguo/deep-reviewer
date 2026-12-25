"""Unified diff parsing (unidiff) and Go AST symbol extraction (tree-sitter-go)."""

from __future__ import annotations

from dataclasses import dataclass, field
from io import StringIO

import tree_sitter_go
from tree_sitter import Language, Parser
from unidiff import PatchSet

_GO_LANGUAGE = Language(tree_sitter_go.language())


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


def parse_unified_diff(diff_text: str) -> list[ParsedFileDiff]:
    """Parse a raw unified git diff into per-file line-accurate structures using unidiff."""
    if not diff_text or not diff_text.strip():
        return []
    patch = PatchSet(StringIO(diff_text))
    results: list[ParsedFileDiff] = []
    for patched_file in patch:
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
        results.append(
            ParsedFileDiff(
                path=patched_file.path,
                is_added=patched_file.is_added_file,
                is_removed=patched_file.is_removed_file,
                is_modified=patched_file.is_modified_file,
                added_lines=added,
                removed_lines=removed,
                valid_right_lines=valid_right,
                raw_patch=str(patched_file),
            )
        )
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
