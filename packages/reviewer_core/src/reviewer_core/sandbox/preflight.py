"""Universal 5-language ($0 deterministic) sandbox pre-flight engine (Go, Python, TypeScript/Node, Rust, Java + pack.yaml overrides)."""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from pathlib import Path

from deepagents.backends.sandbox import BaseSandbox


@dataclass(slots=True)
class PreflightPlan:
    """Deterministic compile/lint/test commands to execute before LLM review."""

    language: str
    commands: list[str] = field(default_factory=list)
    source: str = "auto"  # "pack_custom" | "auto" | "none"


@dataclass(slots=True)
class PreflightResult:
    """Structured outcome of universal deterministic sandbox pre-flight."""

    language: str
    executed_commands: list[str] = field(default_factory=list)
    passed: bool = True
    summary_text: str = ""
    raw_output: str = ""


def build_universal_preflight_plan(
    *,
    worktree_path: Path | None,
    changed_paths: list[str],
    custom_commands: list[str] | None = None,
) -> PreflightPlan:
    """Build safe, targeted deterministic pre-flight commands for any language stack."""
    explicit = [c.strip() for c in (custom_commands or []) if c and c.strip()]
    if explicit:
        return PreflightPlan(language="custom", commands=explicit[:4], source="pack_custom")

    if not changed_paths:
        return PreflightPlan(language="none", commands=[], source="none")

    def _exists(rel: str) -> bool:
        return worktree_path is not None and (worktree_path / rel).exists()

    go_files = [p for p in changed_paths if p.endswith(".go") and not p.endswith(".pb.go")]
    py_files = [p for p in changed_paths if p.endswith(".py")]
    ts_files = [p for p in changed_paths if p.endswith((".ts", ".tsx"))]
    rs_files = [p for p in changed_paths if p.endswith(".rs")]
    java_files = [p for p in changed_paths if p.endswith(".java")]

    # 1. Go
    if go_files and _exists("go.mod"):
        pkg_dirs = sorted(
            {
                f"./{str(Path(p).parent)}" if str(Path(p).parent) not in {"", "."} else "."
                for p in go_files
            }
        )[:8]
        pkgs = " ".join(shlex.quote(d) for d in pkg_dirs)
        return PreflightPlan(
            language="go",
            commands=[
                f"go vet {pkgs}",
                f"go test -race -count=1 -timeout=60s {pkgs}",
            ],
            source="auto",
        )

    # 2. Python
    if py_files:
        existing_py = [
            p for p in py_files[:20] if worktree_path is None or (worktree_path / p).is_file()
        ]
        if existing_py:
            quoted = " ".join(shlex.quote(p) for p in existing_py)
            return PreflightPlan(
                language="python",
                commands=[
                    f"python3 -B -c 'import sys; [compile(open(p, \"rb\").read(), p, \"exec\") for p in sys.argv[1:]]' {quoted}",
                    f"if command -v ruff >/dev/null 2>&1; then ruff check {quoted}; else echo 'SKIP ruff'; fi",
                ],
                source="auto",
            )

    # 3. TypeScript / Node
    if ts_files and _exists("tsconfig.json"):
        return PreflightPlan(
            language="typescript",
            commands=[
                "if [ -d node_modules ] && command -v npx >/dev/null 2>&1; then npx tsc --noEmit; else echo 'SKIP tsc (no node_modules)'; fi"
            ],
            source="auto",
        )

    # 4. Rust
    if rs_files and _exists("Cargo.toml"):
        return PreflightPlan(
            language="rust",
            commands=["if command -v cargo >/dev/null 2>&1; then cargo check --message-format=short; else echo 'SKIP cargo'; fi"],
            source="auto",
        )

    # 5. Java (Maven)
    if java_files and _exists("pom.xml"):
        return PreflightPlan(
            language="java",
            commands=["if command -v mvn >/dev/null 2>&1; then mvn -q -DskipTests test-compile; else echo 'SKIP mvn'; fi"],
            source="auto",
        )

    return PreflightPlan(language="generic", commands=[], source="none")


def run_universal_preflight(
    sandbox_backend: BaseSandbox,
    plan: PreflightPlan,
    *,
    timeout_per_cmd: int = 75,
) -> PreflightResult:
    """Execute deterministic pre-flight commands inside the active container sandbox."""
    if not plan.commands:
        return PreflightResult(
            language=plan.language,
            executed_commands=[],
            passed=True,
            summary_text="No deterministic language pre-flight commands applicable.",
            raw_output="",
        )

    all_passed = True
    sections: list[str] = []
    executed: list[str] = []
    for cmd in plan.commands:
        res = sandbox_backend.execute(cmd, timeout=timeout_per_cmd)
        executed.append(cmd)
        ok = res.exit_code == 0
        if not ok:
            all_passed = False
        snippet = (res.output or "").strip()[:1200]
        sections.append(
            f"$ {cmd}\nEXIT={res.exit_code}\n{snippet or '(no output)'}"
        )

    combined = "\n\n".join(sections)
    status_word = "PASSED" if all_passed else "FAILED"
    summary = (
        f"Universal `{plan.language}` pre-flight {status_word} "
        f"({len(executed)} command(s), source={plan.source})."
    )
    return PreflightResult(
        language=plan.language,
        executed_commands=executed,
        passed=all_passed,
        summary_text=summary,
        raw_output=combined[:3600],
    )
