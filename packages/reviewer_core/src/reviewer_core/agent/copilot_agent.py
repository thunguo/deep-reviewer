"""Agentic Multi-Turn Codebase-Grounded Streaming Copilot Engine (DeepReviewer v4.0).

Upgrades PR Q&A from single-turn 12KB-diff completion into a persistent multi-turn agent with:
- Tier 1 ($0 container cost): safe path-confined read-only worktree tools (`read_repo_file`,
  `grep_repo_symbol`, `git_blame_or_log`, `inspect_ci_check`), with automatic fallback to
  cached diff / CI summary when the 48h worktree is no longer on disk.
- Tier 2 (Opt-In via `allow_sandbox=True` or `/verify <cmd>`): read-only verification command
  execution (`go test`, `pytest`, `mypy`, `npm run typecheck`, etc.) guarded by a strict
  metacharacter-free allowlist and hard 45s timeout.
- Real SSE streaming (`copilot_meta`, `tool_start`, `tool_end`, `token`, `done`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import shlex
import shutil
import subprocess
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from reviewer_core.github_gateway import parse_unified_diff

logger = logging.getLogger(__name__)

MAX_TOOL_ITERATIONS = 5
MAX_HISTORY_MESSAGES = 10
MAX_HISTORY_CHARS = 16_000
MAX_SANDBOX_TIMEOUT_SECONDS = 45
MAX_TOOL_OUTPUT_CHARS = 8_000

_FORBIDDEN_SHELL_TOKENS = (
    ";",
    "&&",
    "||",
    "|",
    "`",
    "$(",
    "${",
    ">",
    "<",
    "\n",
    "\r",
)

_ALLOWED_VERIFY_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("go", "test"),
    ("go", "vet"),
    ("go", "build"),
    ("pytest",),
    ("python", "-m", "pytest"),
    ("python3", "-m", "pytest"),
    ("uv", "run", "pytest"),
    ("uv", "run", "ruff", "check"),
    ("uv", "run", "mypy"),
    ("ruff", "check"),
    ("mypy",),
    ("npm", "run", "typecheck"),
    ("npm", "run", "lint"),
    ("npm", "test"),
    ("pnpm", "run", "typecheck"),
    ("pnpm", "run", "lint"),
    ("pnpm", "test"),
    ("cargo", "check"),
    ("cargo", "test"),
    ("mvn", "test-compile"),
    ("./gradlew", "testClasses"),
)

_FORBIDDEN_SUBARGS = frozenset(
    {
        "-c",
        "-e",
        "--eval",
        "--exec",
        "rm",
        "curl",
        "wget",
        "push",
        "chmod",
        "chown",
        "sudo",
    }
)


def validate_sandbox_verify_command(command: str) -> tuple[bool, str]:
    """Validate a candidate sandbox verification command against the strict read-only allowlist."""
    raw = (command or "").strip()
    if not raw:
        return False, "Verification command cannot be empty."
    if len(raw) > 300:
        return False, "Verification command exceeds 300 character limit."
    for bad in _FORBIDDEN_SHELL_TOKENS:
        if bad in raw:
            return False, f"Shell chaining or redirection token `{bad}` is forbidden."
    try:
        tokens = shlex.split(raw)
    except ValueError as exc:
        return False, f"Malformed command quoting: {exc}"
    if not tokens:
        return False, "Verification command cannot be empty."
    for tok in tokens:
        if tok.lower() in _FORBIDDEN_SUBARGS:
            return False, f"Forbidden argument `{tok}` in verification command."
    matched = any(
        len(tokens) >= len(prefix) and tuple(tokens[: len(prefix)]) == prefix
        for prefix in _ALLOWED_VERIFY_PREFIXES
    )
    if not matched:
        allowed_sample = ", ".join(" ".join(p) for p in _ALLOWED_VERIFY_PREFIXES[:8])
        return (
            False,
            f"Command `{tokens[0]}` is not in the read-only verification allowlist (allowed: {allowed_sample}, ...).",
        )
    return True, "ok"


@dataclass(slots=True)
class CopilotToolRecord:
    """Audit record of a single tool invocation made by Copilot."""

    call_id: str
    tool: str
    summary: str
    status: str  # "ok" | "error" | "blocked"
    duration_ms: int
    output_preview: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "tool": self.tool,
            "summary": self.summary,
            "status": self.status,
            "duration_ms": self.duration_ms,
            "output_preview": self.output_preview,
        }


@dataclass(slots=True)
class CopilotTurnResult:
    """Final materialized result from a Copilot agent turn."""

    answer_markdown: str
    model_used: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    sandbox_used: bool = False


class _ReadFileArgs(BaseModel):
    path: str = Field(..., description="Repository-relative file path (e.g., pkg/auth/token.py)")
    start_line: int = Field(default=1, ge=1, description="1-indexed start line")
    end_line: int = Field(default=160, ge=1, description="1-indexed end line (max 220 lines per read)")


class _GrepSymbolArgs(BaseModel):
    query: str = Field(..., min_length=2, max_length=120, description="Symbol or literal pattern to search")
    file_glob: str | None = Field(default=None, description="Optional glob filter, e.g. '*.py' or '*.go'")
    max_matches: int = Field(default=25, ge=1, le=50)


class _GitHistoryArgs(BaseModel):
    path: str = Field(..., description="Repository-relative file path")
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    max_commits: int = Field(default=6, ge=1, le=15)


class _InspectCIArgs(BaseModel):
    check_name: str | None = Field(default=None, description="Optional CI check name filter")


class _SandboxVerifyArgs(BaseModel):
    command: str = Field(
        ...,
        description="Read-only compile/test verification command (e.g. 'pytest tests/test_auth.py -q' or 'go test ./pkg/...')",
    )


class CopilotWorktreeToolkit:
    """Path-confined read-only worktree & optional sandbox verification toolkit for Copilot."""

    def __init__(
        self,
        *,
        worktree_path: Path | None,
        raw_diff: str,
        ci_summary: dict[str, Any] | None = None,
        allow_sandbox: bool = False,
        sandbox_executor: Callable[[str, int], Awaitable[tuple[int, str]]] | None = None,
    ) -> None:
        self.worktree_path = worktree_path if (worktree_path and worktree_path.exists()) else None
        self.raw_diff = raw_diff or ""
        self.ci_summary = ci_summary or {}
        self.allow_sandbox = allow_sandbox
        self.sandbox_executor = sandbox_executor
        self.sandbox_used = False
        self._diff_by_path: dict[str, str] = {
            pf.path.lstrip("./"): pf.raw_patch
            for pf in parse_unified_diff(self.raw_diff)
            if pf.path
        }

    def _safe_resolve(self, rel_path: str) -> Path | None:
        if self.worktree_path is None:
            return None
        cleaned = (rel_path or "").strip().lstrip("/")
        if not cleaned or ".." in Path(cleaned).parts:
            return None
        parts = [p.lower() for p in Path(cleaned).parts]
        if ".git" in parts:
            return None
        root = self.worktree_path.resolve()
        try:
            target = (root / cleaned).resolve()
            if not target.is_relative_to(root):
                return None
            return target
        except Exception:
            return None

    def read_repo_file(self, path: str, start_line: int = 1, end_line: int = 160) -> tuple[str, str]:
        """Return `(status, text)` reading lines `[start_line, end_line]` safely."""
        raw = (path or "").strip()
        if not raw or ".." in Path(raw).parts:
            return "blocked", f"Path `{path}` is outside repository bounds or forbidden."
        norm = raw
        while norm.startswith("./"):
            norm = norm[2:]
        norm = norm.lstrip("/")
        if not norm or ".." in Path(norm).parts or ".git" in [p.lower() for p in Path(norm).parts]:
            return "blocked", f"Path `{path}` is outside repository bounds or forbidden."

        s_line = max(1, int(start_line or 1))
        e_line = max(s_line, min(s_line + 219, int(end_line or (s_line + 159))))

        target = self._safe_resolve(norm)
        if target is not None and target.is_file():
            try:
                lines = target.read_text(encoding="utf-8", errors="ignore").splitlines()
                total = len(lines)
                slice_lines = lines[s_line - 1 : e_line]
                numbered = "\n".join(f"{i}: {line}" for i, line in enumerate(slice_lines, start=s_line))
                header = f"# {norm} (lines {s_line}-{min(e_line, total)} of {total})\n"
                return "ok", (header + numbered)[:MAX_TOOL_OUTPUT_CHARS]
            except Exception as exc:
                return "error", f"Failed to read `{norm}`: {exc}"

        # Graceful fallback to cached PR diff hunk if worktree is unavailable/expired
        if norm in self._diff_by_path:
            return (
                "ok",
                f"# {norm} (worktree unavailable; showing PR diff patch)\n"
                + self._diff_by_path[norm][:MAX_TOOL_OUTPUT_CHARS],
            )
        return "error", f"File `{norm}` not found in worktree or PR diff cache."

    def grep_repo_symbol(
        self, query: str, file_glob: str | None = None, max_matches: int = 25
    ) -> tuple[str, str]:
        q = (query or "").strip()
        if len(q) < 2:
            return "error", "Search query must be at least 2 characters."
        limit = max(1, min(50, int(max_matches or 25)))

        if self.worktree_path is not None:
            rg_bin = shutil.which("rg")
            if rg_bin:
                cmd = [
                    rg_bin,
                    "-n",
                    "--no-heading",
                    "--fixed-strings",
                    "--max-count",
                    str(limit),
                    "--glob",
                    "!.git/**",
                    "--glob",
                    "!node_modules/**",
                ]
                if file_glob and file_glob.strip() and ".." not in file_glob:
                    cmd.extend(["--glob", file_glob.strip()])
                cmd.extend([q, "."])
                try:
                    proc = subprocess.run(
                        cmd,
                        cwd=str(self.worktree_path),
                        capture_output=True,
                        text=True,
                        timeout=12,
                        check=False,
                    )
                    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()][:limit]
                    if not lines:
                        return "ok", f"No matches for `{q}` in repository worktree."
                    return "ok", "\n".join(lines)[:MAX_TOOL_OUTPUT_CHARS]
                except Exception as exc:
                    return "error", f"ripgrep failed: {exc}"

            # Pure-Python bounded fallback
            matches: list[str] = []
            for p in self.worktree_path.rglob("*"):
                if len(matches) >= limit:
                    break
                if not p.is_file():
                    continue
                rel = p.relative_to(self.worktree_path).as_posix()
                if rel.startswith((".git/", "node_modules/", ".venv/")):
                    continue
                if file_glob and not p.match(file_glob):
                    continue
                try:
                    if p.stat().st_size > 512_000:
                        continue
                    for idx, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                        if q in line:
                            matches.append(f"{rel}:{idx}:{line.strip()[:180]}")
                            if len(matches) >= limit:
                                break
                except OSError as exc:
                    logger.debug("Skipping unreadable file %s during grep: %s", rel, exc)
                    continue
            if not matches:
                return "ok", f"No matches for `{q}` in repository worktree."
            return "ok", "\n".join(matches)[:MAX_TOOL_OUTPUT_CHARS]

        # Fallback: grep inside cached PR diff
        diff_hits: list[str] = []
        for idx, line in enumerate(self.raw_diff.splitlines(), 1):
            if q in line:
                diff_hits.append(f"diff:L{idx}: {line[:180]}")
                if len(diff_hits) >= limit:
                    break
        if not diff_hits:
            return "ok", f"Worktree unavailable; no matches for `{q}` in cached PR diff."
        return "ok", "(worktree unavailable; searched PR diff)\n" + "\n".join(diff_hits)

    def git_blame_or_log(
        self,
        path: str,
        line_start: int | None = None,
        line_end: int | None = None,
        max_commits: int = 6,
    ) -> tuple[str, str]:
        target = self._safe_resolve(path)
        if target is None or self.worktree_path is None:
            return "error", "Git history requires an active/suspended local worktree (currently unavailable)."
        norm = target.relative_to(self.worktree_path.resolve()).as_posix()
        n = max(1, min(15, int(max_commits or 6)))
        env = {"PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "0"}
        if line_start is not None:
            end_l = max(line_start, line_end or (line_start + 15))
            cmd = ["git", "log", f"-n{n}", "--no-patch", f"-L{line_start},{end_l}:{norm}"]
        else:
            cmd = [
                "git",
                "log",
                f"-n{n}",
                "--pretty=format:%h %ad %an: %s",
                "--date=short",
                "--",
                norm,
            ]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(self.worktree_path),
                env=env,
                capture_output=True,
                text=True,
                timeout=12,
                check=False,
            )
            out = (proc.stdout or proc.stderr or "").strip()
            if proc.returncode != 0 and line_start is not None:
                # Fallback to file-level log if -L fails on brand-new lines
                proc2 = subprocess.run(
                    ["git", "log", f"-n{n}", "--pretty=format:%h %ad %an: %s", "--date=short", "--", norm],
                    cwd=str(self.worktree_path),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=12,
                    check=False,
                )
                out = (proc2.stdout or "").strip()
            return "ok", (out or f"No prior git history for `{norm}` (possibly new file).")[:MAX_TOOL_OUTPUT_CHARS]
        except Exception as exc:
            return "error", f"git log failed: {exc}"

    def inspect_ci_check(self, check_name: str | None = None) -> tuple[str, str]:
        ci = self.ci_summary or {}
        failing = list(ci.get("failing") or [])
        pending = list(ci.get("pending") or [])
        passed = list(ci.get("passed") or [])
        q = (check_name or "").strip().lower()
        lines: list[str] = [f"CI overall: {ci.get('overall', 'unknown')}"]
        for fc in failing:
            if not isinstance(fc, dict):
                continue
            name = str(fc.get("name") or "")
            if q and q not in name.lower():
                continue
            lines.append(
                f"- [FAIL] {name} ({fc.get('conclusion') or 'failure'}): "
                f"{fc.get('title') or ''}\n  {str(fc.get('summary') or fc.get('output') or '')[:1200]}"
            )
        if not q:
            if pending:
                lines.append(f"- [PENDING] {', '.join(str(p) for p in pending[:10])}")
            if passed:
                lines.append(f"- [PASS] {len(passed)} check(s): {', '.join(str(p) for p in passed[:10])}")
        diag = ci.get("diagnosis")
        if isinstance(diag, dict) and diag.get("root_cause"):
            lines.append(f"\nCached CI Diagnosis:\n- Root cause: {diag.get('root_cause')}\n- Fix: {diag.get('suggested_fix') or ''}")
        return "ok", "\n".join(lines)[:MAX_TOOL_OUTPUT_CHARS]

    async def run_sandbox_verify(self, command: str) -> tuple[str, str]:
        if not self.allow_sandbox:
            return (
                "blocked",
                "Sandbox verification is disabled for this turn. Enable `Sandbox Verify` or use `/verify <command>`.",
            )
        ok, reason = validate_sandbox_verify_command(command)
        if not ok:
            return "blocked", reason
        self.sandbox_used = True
        if self.sandbox_executor is not None:
            try:
                rc, out = await self.sandbox_executor(command, MAX_SANDBOX_TIMEOUT_SECONDS)
                status = "ok" if rc == 0 else "error"
                return status, f"$ {command}\n(exit={rc})\n{(out or '').strip()}"[:MAX_TOOL_OUTPUT_CHARS]
            except Exception as exc:
                return "error", f"Sandbox execution error: {exc}"
        if self.worktree_path is None:
            return "error", "No local worktree or sandbox is available for this PR."
        try:
            tokens = shlex.split(command)
            proc = await asyncio.to_thread(
                subprocess.run,
                tokens,
                cwd=str(self.worktree_path),
                capture_output=True,
                text=True,
                timeout=MAX_SANDBOX_TIMEOUT_SECONDS,
                check=False,
            )
            combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            status = "ok" if proc.returncode == 0 else "error"
            return status, f"$ {command}\n(exit={proc.returncode})\n{combined}"[:MAX_TOOL_OUTPUT_CHARS]
        except subprocess.TimeoutExpired:
            return "error", f"Verification command timed out after {MAX_SANDBOX_TIMEOUT_SECONDS}s."
        except Exception as exc:
            return "error", f"Verification command failed: {exc}"


def _build_focused_diff_excerpt(raw_diff: str, focused_files: Sequence[str], max_chars: int = 14_000) -> str:
    """Prioritize hunks for `focused_files` instead of blind head truncation."""
    if not raw_diff:
        return ""
    if not focused_files:
        return raw_diff[:max_chars]
    parsed = parse_unified_diff(raw_diff)
    focus_set = {f.strip().lstrip("./") for f in focused_files if f.strip()}
    prioritized = [pf.raw_patch for pf in parsed if pf.path.lstrip("./") in focus_set]
    others = [pf.raw_patch for pf in parsed if pf.path.lstrip("./") not in focus_set]
    combined = "\n".join(prioritized + others)
    return combined[:max_chars]


def _extract_verify_command_from_question(question: str) -> str | None:
    q = (question or "").strip()
    if q.lower().startswith("/verify "):
        return q[len("/verify ") :].strip()
    return None


def _chunk_text_for_stream(text: str, chunk_size: int = 48) -> list[str]:
    if not text:
        return []
    return [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)]


class CopilotAgentService:
    """Multi-turn, codebase-grounded streaming Copilot agent with bounded tool loop."""

    async def stream_turn(
        self,
        *,
        question: str,
        repo_full_name: str,
        pr_number: int,
        pr_title: str,
        pack_name: str,
        asker_login: str,
        response_language: str,
        history_messages: Sequence[dict[str, Any]],
        findings: Sequence[Any],
        ci_summary: dict[str, Any],
        timeline: dict[str, Any],
        raw_diff: str,
        context_finding_ids: Sequence[str],
        context_files: Sequence[str],
        context_ci_checks: Sequence[str],
        toolkit: CopilotWorktreeToolkit,
        llm: Any | None = None,
        model_name: str = "deterministic-copilot",
        fallback_answer_fn: Callable[[], str] | None = None,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """Yield `(event_name, payload)` tuples for SSE streaming and final persistence."""
        explicit_verify_cmd = _extract_verify_command_from_question(question)
        effective_allow_sandbox = bool(toolkit.allow_sandbox or explicit_verify_cmd is not None)
        toolkit.allow_sandbox = effective_allow_sandbox

        yield (
            "copilot_meta",
            {
                "model": model_name,
                "sandbox_enabled": effective_allow_sandbox,
                "worktree_available": toolkit.worktree_path is not None,
                "response_language": response_language,
            },
        )

        tool_records: list[CopilotToolRecord] = []

        async def _run_tool_and_emit(
            tool_name: str,
            summary: str,
            fn: Callable[[], Awaitable[tuple[str, str]]],
        ) -> tuple[str, str, list[tuple[str, dict[str, Any]]]]:
            call_id = uuid.uuid4().hex[:10]
            events_out: list[tuple[str, dict[str, Any]]] = [
                ("tool_start", {"call_id": call_id, "tool": tool_name, "summary": summary})
            ]
            t0 = time.monotonic()
            st, out = await fn()
            dur_ms = int((time.monotonic() - t0) * 1000)
            preview = (out or "").strip()[:360]
            rec = CopilotToolRecord(
                call_id=call_id,
                tool=tool_name,
                summary=summary,
                status=st,
                duration_ms=dur_ms,
                output_preview=preview,
            )
            tool_records.append(rec)
            events_out.append(("tool_end", rec.to_dict()))
            return st, out, events_out

        # Fast-path explicit `/verify <cmd>` execution before LLM synthesis
        verify_preflight_output = ""
        if explicit_verify_cmd:
            st, out, evs = await _run_tool_and_emit(
                "run_sandbox_verify",
                f"Verify: {explicit_verify_cmd[:80]}",
                lambda: toolkit.run_sandbox_verify(explicit_verify_cmd),
            )
            for ev in evs:
                yield ev
            verify_preflight_output = f"Explicit `/verify` execution ({st}):\n```\n{out}\n```"

        # If live LLM is available, run bounded multi-turn tool-calling agent
        answer_md = ""
        used_model = model_name
        if llm is not None:
            try:
                answer_parts: list[str] = []
                async for ev_name, ev_data in self._run_live_llm_loop(
                    llm=llm,
                    question=question,
                    repo_full_name=repo_full_name,
                    pr_number=pr_number,
                    pr_title=pr_title,
                    pack_name=pack_name,
                    asker_login=asker_login,
                    response_language=response_language,
                    history_messages=history_messages,
                    findings=findings,
                    ci_summary=ci_summary,
                    timeline=timeline,
                    raw_diff=raw_diff,
                    context_finding_ids=context_finding_ids,
                    context_files=context_files,
                    context_ci_checks=context_ci_checks,
                    toolkit=toolkit,
                    verify_preflight_output=verify_preflight_output,
                    tool_records=tool_records,
                ):
                    if ev_name == "token":
                        delta = str(ev_data.get("delta") or "")
                        if delta:
                            answer_parts.append(delta)
                            yield ev_name, ev_data
                    else:
                        yield ev_name, ev_data
                answer_md = "".join(answer_parts).strip()
            except Exception as exc:
                logger.warning("Agentic Copilot live LLM fallback: %s", exc)
                used_model = "deterministic-copilot"

        # Grounded deterministic fallback (also enriches with real worktree reads when available!)
        if not answer_md:
            used_model = "deterministic-copilot"
            extra_notes: list[str] = []
            if verify_preflight_output:
                extra_notes.append(verify_preflight_output)

            # Inspect focused file(s) (or files referenced by focused findings) from real worktree
            fallback_files: list[str] = list(context_files)
            if not fallback_files and context_finding_ids:
                f_map = {str(getattr(f, "id", "")): f for f in findings}
                for fid in context_finding_ids:
                    fp_cand = getattr(f_map.get(fid), "file_path", None)
                    if fp_cand and fp_cand not in fallback_files:
                        fallback_files.append(str(fp_cand))
            for fp in fallback_files[:2]:
                async def _read_focused(target_fp: str = fp) -> tuple[str, str]:
                    return await asyncio.to_thread(toolkit.read_repo_file, target_fp, 1, 80)

                st, out, evs = await _run_tool_and_emit(
                    "read_repo_file",
                    f"Read {fp}",
                    _read_focused,
                )
                for ev in evs:
                    yield ev
                if st == "ok" and out:
                    extra_notes.append(
                        f"**Grounded Source Preview (`{fp}`)**:\n```text\n{out[:900]}\n```"
                    )

            if context_ci_checks:
                ci_target = context_ci_checks[0]

                async def _inspect_ci(target_ci: str = ci_target) -> tuple[str, str]:
                    return await asyncio.to_thread(toolkit.inspect_ci_check, target_ci)

                st, out, evs = await _run_tool_and_emit(
                    "inspect_ci_check",
                    f"Inspect CI: {ci_target}",
                    _inspect_ci,
                )
                for ev in evs:
                    yield ev
                if st == "ok" and out:
                    extra_notes.append(f"**CI Check Inspection**:\n```text\n{out[:800]}\n```")

            base_answer = fallback_answer_fn() if fallback_answer_fn is not None else ""
            if extra_notes:
                answer_md = (
                    (base_answer + "\n\n" + "\n\n".join(extra_notes)).strip()
                    if base_answer
                    else "\n\n".join(extra_notes)
                )
            else:
                answer_md = base_answer or (
                    "No additional details found."
                    if response_language == "en"
                    else "未发现更多上下文信息。"
                )

            for chunk in _chunk_text_for_stream(answer_md):
                yield "token", {"delta": chunk}

        yield (
            "done",
            {
                "answer_markdown": answer_md,
                "model": used_model,
                "tool_calls": [r.to_dict() for r in tool_records],
                "sandbox_used": toolkit.sandbox_used,
            },
        )

    async def _run_live_llm_loop(
        self,
        *,
        llm: Any,
        question: str,
        repo_full_name: str,
        pr_number: int,
        pr_title: str,
        pack_name: str,
        asker_login: str,
        response_language: str,
        history_messages: Sequence[dict[str, Any]],
        findings: Sequence[Any],
        ci_summary: dict[str, Any],
        timeline: dict[str, Any],
        raw_diff: str,
        context_finding_ids: Sequence[str],
        context_files: Sequence[str],
        context_ci_checks: Sequence[str],
        toolkit: CopilotWorktreeToolkit,
        verify_preflight_output: str,
        tool_records: list[CopilotToolRecord],
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        finding_by_id = {str(getattr(f, "id", "")): f for f in findings}
        focused_files_all = list(context_files)
        focused_blocks: list[str] = []
        if context_finding_ids:
            picked = []
            for fid in context_finding_ids:
                f_obj = finding_by_id.get(fid)
                if f_obj:
                    fp = getattr(f_obj, "file_path", None)
                    if fp and fp not in focused_files_all:
                        focused_files_all.append(fp)
                    picked.append(
                        f"- [{getattr(f_obj, 'severity', 'P1')}] {getattr(f_obj, 'rule_id', '')} "
                        f"({fp}:L{getattr(f_obj, 'line_start', '?')}): {getattr(f_obj, 'title', '')} | "
                        f"{str(getattr(f_obj, 'body_markdown', ''))[:500]}"
                    )
            if picked:
                focused_blocks.append("Focused Findings:\n" + "\n".join(picked))
        if context_files:
            focused_blocks.append("Focused Files:\n" + "\n".join(f"- {fp}" for fp in context_files))
        if context_ci_checks:
            focused_blocks.append("Focused CI Checks:\n" + "\n".join(f"- {cn}" for cn in context_ci_checks))

        findings_ctx = "\n".join(
            f"- [{getattr(f, 'severity', 'P1')}] {getattr(f, 'rule_id', '')} "
            f"({getattr(f, 'file_path', 'PR')}:L{getattr(f, 'line_start', '?')}): {getattr(f, 'title', '')}"
            for f in list(findings)[:25]
        )
        diff_excerpt = _build_focused_diff_excerpt(raw_diff, focused_files_all, max_chars=12_000)

        lang_instruction = (
            "Reply concisely in English Markdown with root-cause analysis and concrete `path/to/file:L123` references."
            if response_language == "en"
            else "请使用简洁专业的中文 Markdown 回答，给出根因分析与精确的 `path/to/file:L123` 代码定位和修复建议。"
        )
        system_prompt = (
            f"You are DeepReviewer Copilot, a principal software engineer reviewing `{repo_full_name}` "
            f"PR #{pr_number} ({pr_title}) with skill pack `{pack_name}`.\n"
            "You have read-only codebase inspection tools (`read_repo_file`, `grep_repo_symbol`, "
            "`git_blame_or_log`, `inspect_ci_check`)"
            + (
                " AND `run_sandbox_verify` for running read-only compile/test checks."
                if toolkit.allow_sandbox
                else "."
            )
            + "\nCall tools when you need unmodified code, cross-file callers, git history, or verification proof. "
            "Never fabricate file paths or line numbers.\n"
            f"{lang_instruction}\n\n"
            f"CI Overall: {ci_summary.get('overall', 'unknown')}\n"
            f"Findings Summary:\n{findings_ctx or 'None'}\n\n"
            + ("\n\n".join(focused_blocks) + "\n\n" if focused_blocks else "")
            + (f"{verify_preflight_output}\n\n" if verify_preflight_output else "")
            + f"PR Diff Excerpt:\n```diff\n{diff_excerpt}\n```"
        )

        # Build LangChain tools
        def _t_read(path: str, start_line: int = 1, end_line: int = 160) -> str:
            _, out = toolkit.read_repo_file(path, start_line, end_line)
            return out

        def _t_grep(query: str, file_glob: str | None = None, max_matches: int = 25) -> str:
            _, out = toolkit.grep_repo_symbol(query, file_glob, max_matches)
            return out

        def _t_git(
            path: str,
            line_start: int | None = None,
            line_end: int | None = None,
            max_commits: int = 6,
        ) -> str:
            _, out = toolkit.git_blame_or_log(path, line_start, line_end, max_commits)
            return out

        def _t_ci(check_name: str | None = None) -> str:
            _, out = toolkit.inspect_ci_check(check_name)
            return out

        lc_tools: list[StructuredTool] = [
            StructuredTool.from_function(
                func=_t_read,
                name="read_repo_file",
                description="Read numbered source lines from any file in the PR repository worktree.",
                args_schema=_ReadFileArgs,
            ),
            StructuredTool.from_function(
                func=_t_grep,
                name="grep_repo_symbol",
                description="Search across the PR repository worktree for callers, definitions, or references.",
                args_schema=_GrepSymbolArgs,
            ),
            StructuredTool.from_function(
                func=_t_git,
                name="git_blame_or_log",
                description="Inspect recent git commits or line-level history for a file in the repository.",
                args_schema=_GitHistoryArgs,
            ),
            StructuredTool.from_function(
                func=_t_ci,
                name="inspect_ci_check",
                description="Inspect failing, pending, or passed CI check details and cached diagnosis.",
                args_schema=_InspectCIArgs,
            ),
        ]
        if toolkit.allow_sandbox:
            async def _t_verify(command: str) -> str:
                _, out = await toolkit.run_sandbox_verify(command)
                return out

            lc_tools.append(
                StructuredTool.from_function(
                    coroutine=_t_verify,
                    name="run_sandbox_verify",
                    description="Run a read-only build/test verification command (e.g. pytest, go test, mypy) inside the PR sandbox.",
                    args_schema=_SandboxVerifyArgs,
                )
            )

        messages: list[BaseMessage] = [SystemMessage(content=system_prompt)]
        used_hist_chars = 0
        for h in list(history_messages)[-MAX_HISTORY_MESSAGES:]:
            content = str(h.get("content_markdown") or "").strip()
            if not content:
                continue
            if used_hist_chars + len(content) > MAX_HISTORY_CHARS:
                content = content[: max(200, MAX_HISTORY_CHARS - used_hist_chars)]
            used_hist_chars += len(content)
            if h.get("role") == "assistant":
                messages.append(AIMessage(content=content))
            else:
                messages.append(HumanMessage(content=content))
        messages.append(HumanMessage(content=f"@{asker_login} asks: {question}"))

        bound_llm = llm.bind_tools(lc_tools) if hasattr(llm, "bind_tools") else llm

        for _step in range(MAX_TOOL_ITERATIONS):
            ai_msg = await asyncio.wait_for(bound_llm.ainvoke(messages), timeout=60.0)
            tool_calls = getattr(ai_msg, "tool_calls", None) or []
            if not tool_calls:
                content_str = str(getattr(ai_msg, "content", "") or "").strip()
                for chunk in _chunk_text_for_stream(content_str):
                    yield "token", {"delta": chunk}
                return

            messages.append(ai_msg)
            for tc in tool_calls[:4]:
                t_name = str(tc.get("name") or "")
                t_args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                tc_id = str(tc.get("id") or uuid.uuid4().hex[:10])
                summary = self._summarize_tool_call(t_name, t_args)
                yield "tool_start", {"call_id": tc_id, "tool": t_name, "summary": summary}
                t0 = time.monotonic()
                st, out = await self._dispatch_tool(toolkit, t_name, t_args)
                dur_ms = int((time.monotonic() - t0) * 1000)
                rec = CopilotToolRecord(
                    call_id=tc_id,
                    tool=t_name,
                    summary=summary,
                    status=st,
                    duration_ms=dur_ms,
                    output_preview=(out or "").strip()[:360],
                )
                tool_records.append(rec)
                yield "tool_end", rec.to_dict()
                messages.append(ToolMessage(content=out[:MAX_TOOL_OUTPUT_CHARS], tool_call_id=tc_id))

        # Final synthesis turn after hitting max tool iterations — stream live tokens if supported
        if hasattr(llm, "astream"):
            async for chunk_msg in llm.astream(messages):
                delta = str(getattr(chunk_msg, "content", "") or "")
                if delta:
                    yield "token", {"delta": delta}
        else:
            final_msg = await asyncio.wait_for(llm.ainvoke(messages), timeout=60.0)
            final_str = str(getattr(final_msg, "content", "") or "").strip()
            for chunk in _chunk_text_for_stream(final_str):
                yield "token", {"delta": chunk}

    @staticmethod
    def _summarize_tool_call(name: str, args: dict[str, Any]) -> str:
        if name == "read_repo_file":
            p = str(args.get("path") or "")
            s = args.get("start_line", 1)
            e = args.get("end_line", 160)
            return f"Read {p}:{s}-{e}"
        if name == "grep_repo_symbol":
            return f"Grep `{str(args.get('query') or '')[:48]}`"
        if name == "git_blame_or_log":
            return f"Git log {str(args.get('path') or '')}"
        if name == "inspect_ci_check":
            cn = str(args.get("check_name") or "all checks")
            return f"Inspect CI ({cn})"
        if name == "run_sandbox_verify":
            return f"Sandbox: {str(args.get('command') or '')[:64]}"
        return f"{name}({json.dumps(args)[:60]})"

    @staticmethod
    async def _dispatch_tool(
        toolkit: CopilotWorktreeToolkit, name: str, args: dict[str, Any]
    ) -> tuple[str, str]:
        if name == "read_repo_file":
            return await asyncio.to_thread(
                toolkit.read_repo_file,
                str(args.get("path") or ""),
                int(args.get("start_line") or 1),
                int(args.get("end_line") or 160),
            )
        if name == "grep_repo_symbol":
            return await asyncio.to_thread(
                toolkit.grep_repo_symbol,
                str(args.get("query") or ""),
                args.get("file_glob"),
                int(args.get("max_matches") or 25),
            )
        if name == "git_blame_or_log":
            return await asyncio.to_thread(
                toolkit.git_blame_or_log,
                str(args.get("path") or ""),
                args.get("line_start"),
                args.get("line_end"),
                int(args.get("max_commits") or 6),
            )
        if name == "inspect_ci_check":
            return await asyncio.to_thread(toolkit.inspect_ci_check, args.get("check_name"))
        if name == "run_sandbox_verify":
            return await toolkit.run_sandbox_verify(str(args.get("command") or ""))
        return "error", f"Unknown tool `{name}`."


def format_sse_event(event_name: str, payload: dict[str, Any]) -> str:
    """Format a Server-Sent Events frame."""
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
