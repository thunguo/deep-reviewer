"""v1.2 M2 tests: 5-language official tree-sitter AST extraction (Go, Python, TS/JS, Rust, Java) & multi-language $0 context bundle + cross-file callers."""

from __future__ import annotations

from pathlib import Path

from reviewer_core.agent.review_planner import build_pr_context_bundle
from reviewer_core.github_gateway import extract_code_symbols, find_enclosing_symbols


def test_five_language_tree_sitter_symbol_extraction() -> None:
    """Extract 1-indexed functions, methods, classes, and types accurately across Go, Python, TS/TSX, Rust, and Java."""
    # 1. Go
    go_src = "package auth\n\ntype Verifier struct{}\n\nfunc (v *Verifier) CheckToken(t string) bool {\n\treturn len(t) > 0\n}\n"
    go_syms = extract_code_symbols(go_src, "pkg/auth.go")
    assert any(s.name == "CheckToken" and s.kind == "method" and s.start_line == 5 for s in go_syms)
    assert any(s.name == "Verifier" and s.kind == "type" for s in go_syms)

    # 2. Python (decorated method + standalone async function)
    py_src = (
        "class AuthService:\n"
        "    @staticmethod\n"
        "    def verify_session(token: str) -> bool:\n"
        "        return bool(token)\n\n"
        "async def refresh_token(uid: str) -> str:\n"
        "    return uid\n"
    )
    py_syms = extract_code_symbols(py_src, "app/auth.py")
    assert any(s.name == "AuthService" and s.kind == "class" for s in py_syms)
    assert any(s.name == "verify_session" and s.kind == "method" and s.start_line == 2 for s in py_syms)
    assert any(s.name == "refresh_token" and s.kind == "function" and s.start_line == 6 for s in py_syms)

    # 3. TypeScript / TSX (arrow function + class method + interface)
    ts_src = (
        "export interface TokenClaims { sub: string; }\n"
        "export const verifyJwt = (raw: string): boolean => {\n"
        "  return raw.startsWith('eyJ');\n"
        "};\n"
        "export class SessionStore {\n"
        "  revokeSession(id: string) {\n"
        "    return id.length > 0;\n"
        "  }\n"
        "}\n"
    )
    ts_syms = extract_code_symbols(ts_src, "src/auth.ts")
    assert any(s.name == "TokenClaims" and s.kind == "type" for s in ts_syms)
    assert any(s.name == "verifyJwt" and s.kind == "function" for s in ts_syms)
    assert any(s.name == "revokeSession" and s.kind == "method" for s in ts_syms)

    # 4. Rust (struct + impl method + free fn)
    rs_src = (
        "pub struct RateLimiter { max: usize }\n"
        "impl RateLimiter {\n"
        "    pub fn allow_request(&self, count: usize) -> bool {\n"
        "        count < self.max\n"
        "    }\n"
        "}\n"
        "pub fn hash_key(k: &str) -> u64 { k.len() as u64 }\n"
    )
    rs_syms = extract_code_symbols(rs_src, "src/limit.rs")
    assert any(s.name == "RateLimiter" and s.kind == "type" for s in rs_syms)
    assert any(s.name == "allow_request" and s.kind == "method" for s in rs_syms)
    assert any(s.name == "hash_key" and s.kind == "function" for s in rs_syms)

    # 5. Java (class + method)
    java_src = (
        "public class OrderService {\n"
        "    public boolean confirmOrder(String orderId) {\n"
        "        return orderId != null;\n"
        "    }\n"
        "}\n"
    )
    java_syms = extract_code_symbols(java_src, "src/OrderService.java")
    assert any(s.name == "OrderService" and s.kind == "class" for s in java_syms)
    assert any(s.name == "confirmOrder" and s.kind == "method" for s in java_syms)
    enclosed = find_enclosing_symbols(java_src, "src/OrderService.java", [3])
    assert any(s.name == "confirmOrder" for s in enclosed)


def test_multilang_pr_context_bundle_extracts_enclosing_python_and_ts_and_callers(
    tmp_path: Path,
) -> None:
    """Verify $0 context bundle extracts full Python & TS enclosing functions plus cross-file callers."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "auth.py").write_text(
        "def verify_api_key(raw: str) -> bool:\n"
        "    cleaned = raw.strip()\n"
        "    return cleaned.startswith('sk_live_')\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "routes.py").write_text(
        "from src.auth import verify_api_key\n"
        "def handle_request(hdr: str) -> bool:\n"
        "    return verify_api_key(hdr)\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "token.ts").write_text(
        "export const parseBearerToken = (hdr: string): string => {\n"
        "  return hdr.replace(/^Bearer\\s+/i, '');\n"
        "};\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "middleware.ts").write_text(
        "import { parseBearerToken } from './token';\n"
        "export function checkAuth(h: string) { return parseBearerToken(h); }\n",
        encoding="utf-8",
    )

    diff = (
        "diff --git a/src/auth.py b/src/auth.py\n"
        "--- a/src/auth.py\n"
        "+++ b/src/auth.py\n"
        "@@ -1,2 +1,3 @@\n"
        " def verify_api_key(raw: str) -> bool:\n"
        "+    cleaned = raw.strip()\n"
        "     return cleaned.startswith('sk_live_')\n"
        "diff --git a/src/token.ts b/src/token.ts\n"
        "--- a/src/token.ts\n"
        "+++ b/src/token.ts\n"
        "@@ -1,2 +1,3 @@\n"
        " export const parseBearerToken = (hdr: string): string => {\n"
        "+  return hdr.replace(/^Bearer\\s+/i, '');\n"
        " };\n"
    )

    bundle = build_pr_context_bundle(
        worktree_path=tmp_path,
        raw_diff=diff,
        changed_paths=["src/auth.py", "src/token.ts"],
        affected_symbols={},
    )
    assert "Enclosing Modified Functions ($0 Multi-Language AST pre-extracted)" in bundle
    assert "```python" in bundle and "verify_api_key" in bundle
    assert "```typescript" in bundle and "parseBearerToken" in bundle
    assert "src/routes.py" in bundle
    assert "src/middleware.ts" in bundle
