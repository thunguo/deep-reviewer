"""Official 5-language tree-sitter AST symbol extraction (Go, Python, TypeScript/JS, Rust, Java)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tree_sitter_go as tsgo
import tree_sitter_java as tsjava
import tree_sitter_python as tspython
import tree_sitter_rust as tsrust
import tree_sitter_typescript as tsts
from tree_sitter import Language, Parser

_LANGUAGES: dict[str, Language] = {
    "go": Language(tsgo.language()),
    "python": Language(tspython.language()),
    "typescript": Language(tsts.language_typescript()),
    "tsx": Language(tsts.language_tsx()),
    "rust": Language(tsrust.language()),
    "java": Language(tsjava.language()),
}

_EXT_TO_LANG: dict[str, str] = {
    ".go": "go",
    ".py": "python",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".js": "typescript",
    ".mjs": "typescript",
    ".cjs": "typescript",
    ".tsx": "tsx",
    ".jsx": "tsx",
    ".rs": "rust",
    ".java": "java",
}

_FENCE_LANG: dict[str, str] = {
    "go": "go",
    "python": "python",
    "typescript": "typescript",
    "tsx": "tsx",
    "rust": "rust",
    "java": "java",
}


@dataclass(slots=True)
class CodeSymbol:
    """A 1-indexed AST symbol (function, method, class, or type) extracted via tree-sitter."""

    kind: str  # "function" | "method" | "class" | "type"
    name: str
    start_line: int
    end_line: int
    language: str = "go"


def detect_ast_language(file_path: str) -> str | None:
    """Map a repository file path to its supported tree-sitter language key."""
    ext = Path(file_path).suffix.lower()
    return _EXT_TO_LANG.get(ext)


def fence_lang_for_ast(lang: str) -> str:
    return _FENCE_LANG.get(lang, "text")


def rg_globs_for_language(lang: str) -> list[str]:
    """Return ripgrep `--glob` patterns targeting production source files for `lang`."""
    if lang == "go":
        return ["*.go", "!*_test.go"]
    if lang == "python":
        return ["*.py", "!test_*.py", "!*_test.py"]
    if lang in {"typescript", "tsx"}:
        return [
            "*.ts",
            "*.tsx",
            "*.js",
            "*.jsx",
            "!*.test.*",
            "!*.spec.*",
            "!__tests__/*",
        ]
    if lang == "rust":
        return ["*.rs"]
    if lang == "java":
        return ["*.java", "!*Test.java"]
    return []


def _node_text(source_bytes: bytes, node: Any | None) -> str:
    if node is None:
        return ""
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="ignore").strip()


def extract_code_symbols(source_code: str, file_path: str) -> list[CodeSymbol]:
    """Extract 1-indexed function, method, class, and type symbols for Go/Python/TS-JS/Rust/Java."""
    lang = detect_ast_language(file_path)
    if lang is None:
        return []
    ts_lang = _LANGUAGES.get(lang)
    if ts_lang is None:
        return []

    parser = Parser(ts_lang)
    source_bytes = source_code.encode("utf-8")
    tree = parser.parse(source_bytes)
    symbols: list[CodeSymbol] = []

    def _add(kind: str, name: str, node: Any) -> None:
        if not name:
            return
        symbols.append(
            CodeSymbol(
                kind=kind,
                name=name,
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                language=lang,
            )
        )

    def _walk(node: Any, *, in_class_or_impl: bool = False) -> None:
        ntype = node.type

        if lang == "go":
            if ntype in {"function_declaration", "method_declaration"}:
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                _add("method" if ntype == "method_declaration" else "function", name, node)
            elif ntype == "type_spec":
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                _add("type", name, node)

        elif lang == "python":
            if ntype == "function_definition":
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                span_node = (
                    node.parent
                    if node.parent is not None and node.parent.type == "decorated_definition"
                    else node
                )
                _add("method" if in_class_or_impl else "function", name, span_node)
            elif ntype == "class_definition":
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                span_node = (
                    node.parent
                    if node.parent is not None and node.parent.type == "decorated_definition"
                    else node
                )
                _add("class", name, span_node)
                for child in node.children:
                    _walk(child, in_class_or_impl=True)
                return

        elif lang in {"typescript", "tsx"}:
            if ntype == "function_declaration":
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                _add("function", name, node)
            elif ntype == "method_definition":
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                _add("method", name, node)
            elif ntype == "variable_declarator":
                val = node.child_by_field_name("value")
                if val is not None and val.type in {"arrow_function", "function_expression", "function"}:
                    name = _node_text(source_bytes, node.child_by_field_name("name"))
                    _add("function", name, node)
            elif ntype in {"class_declaration", "abstract_class_declaration"}:
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                _add("class", name, node)
                for child in node.children:
                    _walk(child, in_class_or_impl=True)
                return
            elif ntype in {"interface_declaration", "type_alias_declaration"}:
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                _add("type", name, node)

        elif lang == "rust":
            if ntype == "function_item":
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                _add("method" if in_class_or_impl else "function", name, node)
            elif ntype in {"struct_item", "enum_item", "trait_item"}:
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                _add("type", name, node)
                if ntype == "trait_item":
                    for child in node.children:
                        _walk(child, in_class_or_impl=True)
                    return
            elif ntype == "impl_item":
                for child in node.children:
                    _walk(child, in_class_or_impl=True)
                return

        elif lang == "java":
            if ntype in {"method_declaration", "constructor_declaration"}:
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                _add("method", name, node)
            elif ntype in {"class_declaration", "interface_declaration", "record_declaration"}:
                name = _node_text(source_bytes, node.child_by_field_name("name"))
                _add("class" if ntype != "interface_declaration" else "type", name, node)
                for child in node.children:
                    _walk(child, in_class_or_impl=True)
                return

        for child in node.children:
            _walk(child, in_class_or_impl=in_class_or_impl)

    _walk(tree.root_node)
    return symbols


def find_enclosing_symbols(
    source_code: str, file_path: str, target_lines: list[int]
) -> list[CodeSymbol]:
    """Return AST symbols enclosing any of the modified 1-indexed line numbers."""
    symbols = extract_code_symbols(source_code, file_path)
    matched: list[CodeSymbol] = []
    seen: set[tuple[str, int]] = set()
    for sym in symbols:
        if any(sym.start_line <= ln <= sym.end_line for ln in target_lines):
            key = (sym.name, sym.start_line)
            if key not in seen:
                seen.add(key)
                matched.append(sym)
    return matched


def is_caller_lookup_candidate(sym: CodeSymbol) -> bool:
    """Return True if a symbol is meaningful for cross-file ripgrep caller lookup."""
    name = (sym.name or "").strip()
    if len(name) < 4:
        return False
    if sym.language == "go":
        return name[0].isupper()
    if sym.language == "python":
        return not name.startswith("_")
    return name not in {"main", "init", "constructor", "render", "toString", "equals", "hashCode"}
