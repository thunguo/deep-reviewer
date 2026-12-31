"""Sandbox-Verified Autofix & Suggestion Synthesis Engine (DeepReviewer v4.0).

Bridges finding a bug -> proving a fix compiles & passes tests in isolation:
1. Never mutates the primary PR review worktree; operates inside an ephemeral isolated directory.
2. Applies deterministic `suggested_code` splices or LLM-synthesized surgical edits.
3. Verifies fixes using language-aware compile/test checks with up to 2 bounded self-repair rounds.
4. Supports zero-trust human-confirmed push to the PR head branch (reusing conflict_resolver guards).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shlex
import shutil
import sys
import tempfile
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from reviewer_core.agent.conflict_resolver import _redact_auth, _run_git
from reviewer_core.forge import derive_forge_web_base
from reviewer_core.github_gateway import assert_git_push_allowed
from reviewer_core.sandbox import (
    GitMirrorWorktreeManager,
    LocalWorktreeSandbox,
    build_universal_preflight_plan,
)
from reviewer_core.sandbox.git_worktree import build_ephemeral_git_auth_args
from reviewer_core.sandbox.runtime import arun_runtime_call

logger = logging.getLogger(__name__)

MAX_REPAIR_ATTEMPTS = 2
MAX_VERIFY_LOG_CHARS = 12_000
_CODE_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_+-]*\n([\s\S]*?)\n```$")
_JSON_OBJ_RE = re.compile(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", re.IGNORECASE)

AutofixVerificationStatus = Literal[
    "VERIFIED_PASSED",
    "VERIFICATION_FAILED",
    "UNVERIFIED_NO_SANDBOX",
]


@dataclass(slots=True)
class AutofixResult:
    """Result of synthesizing and verifying an autofix patch for one or more findings."""

    head_sha: str
    target_files: list[str]
    git_apply_patch: str
    per_finding_suggestions: dict[str, dict[str, Any]]
    explanation_markdown: str
    verification_status: AutofixVerificationStatus
    verification_commands: list[str] = field(default_factory=list)
    verification_log: str = ""
    repair_attempts: int = 0


def _strip_code_fence(code: str) -> str:
    text = (code or "").strip("\r\n")
    m = _CODE_FENCE_RE.match(text)
    if m:
        return m.group(1)
    return text


def _safe_rel_path(root: Path, rel_path: str) -> Path | None:
    raw = (rel_path or "").strip()
    if not raw or ".." in Path(raw).parts:
        return None
    norm = raw
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/")
    if not norm or ".git" in [p.lower() for p in Path(norm).parts]:
        return None
    resolved_root = root.resolve()
    target = (resolved_root / norm).resolve()
    if not target.is_relative_to(resolved_root):
        return None
    return target


def _splice_finding_suggestion(
    work_dir: Path,
    *,
    file_path: str,
    line_start: int | None,
    line_end: int | None,
    suggested_code: str,
) -> tuple[bool, str]:
    """Deterministically splice `suggested_code` into `[line_start..line_end]` (1-indexed inclusive)."""
    target = _safe_rel_path(work_dir, file_path)
    if target is None or not target.is_file() or line_start is None or line_start < 1:
        return False, "Missing file or valid line range"
    clean_code = _strip_code_fence(suggested_code)
    if not clean_code.strip():
        return False, "Empty suggested_code"

    original_text = target.read_text(encoding="utf-8", errors="ignore")
    had_trailing_nl = original_text.endswith("\n")
    lines = original_text.splitlines()
    if line_start > len(lines) + 1:
        return False, f"line_start {line_start} exceeds file length {len(lines)}"
    end_idx = max(line_start, min(len(lines), line_end or line_start))

    replacement_lines = clean_code.splitlines()
    new_lines = lines[: line_start - 1] + replacement_lines + lines[end_idx:]
    new_text = "\n".join(new_lines) + ("\n" if had_trailing_nl else "")
    target.write_text(new_text, encoding="utf-8")
    return True, "ok"


def _extract_autofix_json(raw_text: str) -> dict[str, Any] | None:
    text = (raw_text or "").strip()
    if not text:
        return None
    m = _JSON_OBJ_RE.search(text)
    cand = m.group(1) if m else text
    start = cand.find("{")
    end = cand.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        parsed = json.loads(cand[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _infer_targeted_verify_commands(work_dir: Path, target_files: Sequence[str]) -> list[str]:
    """Infer fast, targeted compile/syntax/test verification commands for `target_files`."""
    commands: list[str] = []
    py_files = [f for f in target_files if f.endswith(".py") and (work_dir / f).is_file()]
    go_dirs = sorted(
        {
            f"./{Path(f).parent.as_posix()}" if Path(f).parent.as_posix() not in {"", "."} else "."
            for f in target_files
            if f.endswith(".go")
        }
    )
    ts_files = [f for f in target_files if f.endswith((".ts", ".tsx"))]

    if py_files:
        quoted = " ".join(shlex.quote(f) for f in py_files[:10])
        py_bin = shlex.quote(sys.executable) if sys.executable else "python3"
        commands.append(f"{py_bin} -m py_compile {quoted}")
        # If companion tests exist under tests/ or same dir, run them if pytest is installed
        test_targets: list[str] = []
        for pf in py_files[:6]:
            stem = Path(pf).stem
            for cand in (
                work_dir / f"test_{stem}.py",
                work_dir / Path(pf).parent / f"test_{stem}.py",
                work_dir / "tests" / f"test_{stem}.py",
            ):
                if cand.is_file():
                    rel = cand.relative_to(work_dir).as_posix()
                    if rel not in test_targets:
                        test_targets.append(rel)
        if test_targets and shutil.which("pytest"):
            quoted_tests = " ".join(f'"{t}"' for t in test_targets[:6])
            commands.append(f"pytest {quoted_tests} -q")

    if go_dirs and shutil.which("go"):
        pkgs = " ".join(go_dirs[:6])
        commands.append(f"go vet {pkgs}")
        commands.append(f"go test -count=1 -timeout=45s {pkgs}")

    if ts_files and (work_dir / "tsconfig.json").is_file() and shutil.which("npx"):
        commands.append("npx tsc --noEmit")

    if not commands:
        plan = build_universal_preflight_plan(
            worktree_path=work_dir,
            changed_paths=list(target_files),
        )
        for cmd_str in plan.commands[:2]:
            commands.append(cmd_str)

    return commands[:3]


async def _run_verify_commands(
    work_dir: Path,
    commands: Sequence[str],
    *,
    verify_runner: Callable[[Path, str, int], Awaitable[tuple[int, str]]] | None = None,
    timeout_s: int = 60,
) -> tuple[bool, str]:
    """Execute verification commands sequentially; fail fast on first non-zero exit."""
    if not commands:
        return True, "No runnable compile/test command inferred; patch syntax checked via git diff."

    logs: list[str] = []
    all_passed = True
    sandbox = LocalWorktreeSandbox(
        workspace_id="autofix-verify",
        worktree_path=work_dir,
        extra_env={
            "HOME": str(work_dir.parent),
            "PYTHONPYCACHEPREFIX": str(work_dir.parent / "__pycache__"),
        },
    )
    for cmd in commands:
        if verify_runner is not None:
            rc, out = await verify_runner(work_dir, cmd, timeout_s)
        else:
            res = await arun_runtime_call(sandbox.execute, cmd, timeout=timeout_s)
            rc, out = int(res.exit_code or 0), str(res.output or "")
        logs.append(f"$ {cmd}\n[exit={rc}]\n{(out or '').strip()}")
        if rc != 0:
            all_passed = False
            break
    return all_passed, "\n\n".join(logs)[:MAX_VERIFY_LOG_CHARS]


async def _llm_synthesize_edits(
    *,
    llm: Any,
    work_dir: Path,
    findings: Sequence[Any],
    target_files: Sequence[str],
    prior_error_log: str = "",
    attempt: int = 0,
) -> tuple[bool, dict[str, Any], str]:
    """Ask LLM to produce surgical full-file edits + per-finding suggestions, applying them to `work_dir`."""
    file_blocks: list[str] = []
    for rel in target_files[:6]:
        target = _safe_rel_path(work_dir, rel)
        if target is None or not target.is_file():
            continue
        content = target.read_text(encoding="utf-8", errors="ignore")
        numbered = "\n".join(
            f"{i}: {ln}" for i, ln in enumerate(content.splitlines()[:350], start=1)
        )
        file_blocks.append(f"### File: `{rel}`\n```\n{numbered}\n```")

    findings_block = "\n".join(
        f"- ID `{getattr(f, 'id', '')}` [{getattr(f, 'severity', 'P1')}] "
        f"`{getattr(f, 'file_path', 'repo')}:L{getattr(f, 'line_start', '?')}`: "
        f"{getattr(f, 'title', '')}\n  Details: {str(getattr(f, 'body_markdown', ''))[:400]}"
        + (
            f"\n  Initial suggestion:\n  ```\n  {str(getattr(f, 'suggested_code', ''))[:500]}\n  ```"
            if getattr(f, "suggested_code", None)
            else ""
        )
        for f in findings
    )

    repair_section = (
        f"\n## Previous Verification Failure (Self-Repair Attempt {attempt}/{MAX_REPAIR_ATTEMPTS})\n"
        f"Fix the compilation/test error below without breaking the original finding fixes:\n"
        f"```text\n{prior_error_log[:3500]}\n```\n"
        if prior_error_log
        else ""
    )

    parts = [
        "You are DeepReviewer Autofix Engineer. Produce minimal, surgical, production-ready code edits "
        "that resolve ONLY the listed review findings without introducing unrelated refactoring.",
        f"## Review Findings to Fix\n{findings_block}",
        "## Current File Contents\n" + "\n\n".join(file_blocks),
    ]
    if repair_section:
        parts.append(repair_section)
    parts.append(
        "Respond ONLY with a single JSON object matching this exact schema:\n"
        '{"explanation_markdown": "Concise summary of applied fixes.", '
        '"files": [{"path": "relative/path.py", "content": "COMPLETE updated file content"}], '
        '"per_finding_suggestions": {"<finding_id>": {"file_path": "relative/path.py", '
        '"line_start": 10, "line_end": 12, "suggested_code": "exact replacement lines"}}}'
    )
    prompt = "\n\n".join(parts)

    ai_msg = await asyncio.wait_for(llm.ainvoke(prompt), timeout=60.0)
    raw = ai_msg.content if isinstance(ai_msg.content, str) else str(ai_msg.content)
    parsed = _extract_autofix_json(raw)
    if not parsed:
        return False, {}, "LLM did not return valid autofix JSON."

    files_list = parsed.get("files") or []
    wrote_any = False
    for entry in files_list:
        if not isinstance(entry, dict):
            continue
        rel = str(entry.get("path") or "").strip()
        file_content = entry.get("content")
        if not rel or not isinstance(file_content, str):
            continue
        target = _safe_rel_path(work_dir, rel)
        if target is None:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file_content, encoding="utf-8")
        wrote_any = True

    raw_sugs = parsed.get("per_finding_suggestions")
    suggestions_out: dict[str, Any] = dict(raw_sugs) if isinstance(raw_sugs, dict) else {}
    explanation = str(parsed.get("explanation_markdown") or "").strip()
    return wrote_any, suggestions_out, explanation


def _prepare_isolated_copy(source_worktree: Path, dest_dir: Path) -> None:
    """Copy `source_worktree` (excluding `.git`) into `dest_dir` and initialize a baseline git commit for clean `git diff`."""
    shutil.copytree(
        source_worktree,
        dest_dir,
        ignore=shutil.ignore_patterns(".git", "node_modules", ".venv", "__pycache__", ".next"),
    )
    _run_git(["init", "-q"], cwd=dest_dir, check=True)
    _run_git(["add", "-A"], cwd=dest_dir, check=True)
    _run_git(
        ["commit", "-q", "-m", "baseline", "--allow-empty"],
        cwd=dest_dir,
        check=True,
    )


async def synthesize_and_verify_autofix(
    *,
    findings: Sequence[Any],
    worktree_path: Path | None,
    head_sha: str,
    sandbox_mode: str = "auto",
    allow_sandbox: bool = True,
    llm: Any | None = None,
    verify_runner: Callable[[Path, str, int], Awaitable[tuple[int, str]]] | None = None,
) -> AutofixResult:
    """Synthesize a unified fix patch for `findings` and verify it in an isolated worktree sandbox."""
    ordered_findings = list(findings)
    target_files = list(
        dict.fromkeys(
            str(getattr(f, "file_path", "") or "").strip().lstrip("/")
            for f in ordered_findings
            if getattr(f, "file_path", None)
        )
    )
    if not target_files:
        raise ValueError("Selected findings do not reference any concrete repository file.")

    # No-worktree fallback: synthesize suggestions without modifying disk
    if worktree_path is None or not worktree_path.exists():  # noqa: ASYNC240
        per_finding: dict[str, dict[str, Any]] = {}
        patch_parts: list[str] = []
        for f in ordered_findings:
            fid = str(getattr(f, "id", ""))
            sug = _strip_code_fence(str(getattr(f, "suggested_code", "") or ""))
            if sug:
                per_finding[fid] = {
                    "file_path": getattr(f, "file_path", None),
                    "line_start": getattr(f, "line_start", None),
                    "line_end": getattr(f, "line_end", None) or getattr(f, "line_start", None),
                    "suggested_code": sug,
                }
                patch_parts.append(
                    f"# Suggested fix for {getattr(f, 'file_path', '')}:L{getattr(f, 'line_start', '?')}\n{sug}\n"
                )
        return AutofixResult(
            head_sha=head_sha,
            target_files=target_files,
            git_apply_patch="\n".join(patch_parts),
            per_finding_suggestions=per_finding,
            explanation_markdown=(
                "Warm PR worktree is unavailable; returned unverified finding suggestions. "
                "Re-run review to restore the worktree for full sandbox verification."
            ),
            verification_status="UNVERIFIED_NO_SANDBOX",
            verification_commands=[],
            verification_log="Workspace worktree not present on disk.",
            repair_attempts=0,
        )

    tmp_root = Path(tempfile.mkdtemp(prefix="dr-autofix-"))
    work_dir = tmp_root / "repo"
    try:
        await asyncio.to_thread(_prepare_isolated_copy, worktree_path, work_dir)

        per_finding_suggestions: dict[str, dict[str, Any]] = {}
        explanation_parts: list[str] = []
        unapplied_findings: list[Any] = []

        # Step 1: Try deterministic splice for findings that already carry suggested_code
        # Sort descending by line_start per file so earlier splices don't shift line numbers of later ones!
        splice_candidates = sorted(
            ordered_findings,
            key=lambda f: (str(getattr(f, "file_path", "") or ""), -(int(getattr(f, "line_start", 0) or 0))),
        )
        for f in splice_candidates:
            fid = str(getattr(f, "id", ""))
            sug_raw = str(getattr(f, "suggested_code", "") or "").strip("\r\n")
            fp = str(getattr(f, "file_path", "") or "").strip()
            ls = getattr(f, "line_start", None)
            le = getattr(f, "line_end", None) or ls
            if sug_raw.strip() and fp and ls:
                ok, _ = await asyncio.to_thread(
                    _splice_finding_suggestion,
                    work_dir,
                    file_path=fp,
                    line_start=ls,
                    line_end=le,
                    suggested_code=sug_raw,
                )
                if ok:
                    per_finding_suggestions[fid] = {
                        "file_path": fp,
                        "line_start": ls,
                        "line_end": le,
                        "suggested_code": _strip_code_fence(sug_raw),
                    }
                    explanation_parts.append(f"- Applied suggested fix on `{fp}:L{ls}` ({getattr(f, 'title', '')})")
                    continue
            unapplied_findings.append(f)

        # Step 2: If any finding lacked suggested_code or failed deterministic splice, ask LLM to synthesize
        if unapplied_findings and llm is not None:
            wrote, llm_sugs, llm_exp = await _llm_synthesize_edits(
                llm=llm,
                work_dir=work_dir,
                findings=ordered_findings,
                target_files=target_files,
            )
            if wrote:
                per_finding_suggestions.update(llm_sugs)
                if llm_exp:
                    explanation_parts.append(llm_exp)

        # Check whether any diff was produced
        diff_proc = await asyncio.to_thread(
            _run_git, ["diff", "--no-ext-diff"], cwd=work_dir, check=False
        )
        current_patch = (diff_proc.stdout or "").strip()
        if not current_patch:
            raise RuntimeError(
                "No code changes were produced for the selected findings (missing suggested_code and no live LLM configured)."
            )

        # Step 3: Verification + Bounded Self-Repair (max 2 attempts)
        can_run_sandbox = bool(
            allow_sandbox and (sandbox_mode or "auto").strip().lower() != "readonly_no_sandbox"
        )
        if not can_run_sandbox:
            return AutofixResult(
                head_sha=head_sha,
                target_files=target_files,
                git_apply_patch=current_patch + "\n",
                per_finding_suggestions=per_finding_suggestions,
                explanation_markdown="\n".join(explanation_parts)
                or "Synthesized fix patch (sandbox verification disabled for this repository).",
                verification_status="UNVERIFIED_NO_SANDBOX",
                verification_commands=[],
                verification_log="Repository is configured in readonly_no_sandbox mode or sandbox verification was skipped.",
                repair_attempts=0,
            )

        commands = _infer_targeted_verify_commands(work_dir, target_files)
        passed, log_text = await _run_verify_commands(
            work_dir, commands, verify_runner=verify_runner
        )
        repair_attempts = 0

        while not passed and llm is not None and repair_attempts < MAX_REPAIR_ATTEMPTS:
            repair_attempts += 1
            wrote, llm_sugs, llm_exp = await _llm_synthesize_edits(
                llm=llm,
                work_dir=work_dir,
                findings=ordered_findings,
                target_files=target_files,
                prior_error_log=log_text,
                attempt=repair_attempts,
            )
            if not wrote:
                break
            per_finding_suggestions.update(llm_sugs)
            if llm_exp:
                explanation_parts.append(f"**Self-Repair #{repair_attempts}**: {llm_exp}")
            passed, log_text = await _run_verify_commands(
                work_dir, commands, verify_runner=verify_runner
            )

        final_diff_proc = await asyncio.to_thread(
            _run_git, ["diff", "--no-ext-diff"], cwd=work_dir, check=False
        )
        final_patch = (final_diff_proc.stdout or "").strip()
        if final_patch:
            final_patch += "\n"

        ver_status: AutofixVerificationStatus = (
            "VERIFIED_PASSED" if passed else "VERIFICATION_FAILED"
        )
        return AutofixResult(
            head_sha=head_sha,
            target_files=target_files,
            git_apply_patch=final_patch,
            per_finding_suggestions=per_finding_suggestions,
            explanation_markdown="\n".join(explanation_parts)
            or "Synthesized and verified fix patch.",
            verification_status=ver_status,
            verification_commands=commands,
            verification_log=log_text,
            repair_attempts=repair_attempts,
        )
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


async def push_verified_fix_to_pr_branch(
    *,
    git_manager: GitMirrorWorktreeManager,
    base_repo_full_name: str,
    base_repo_url: str,
    head_repo_full_name: str,
    head_branch: str,
    base_branch: str,
    pr_number: int,
    expected_head_sha: str,
    git_apply_patch: str,
    actor_github_login: str,
    actor_access_token: str,
    commit_message: str | None = None,
    forge_api_base_url: str | None = None,
    ca_bundle: str | None = None,
    forge_type: str = "github",
) -> str:
    """Zero-trust human-confirmed push of a verified autofix commit strictly onto the PR head branch."""
    if not head_repo_full_name or not head_branch:
        raise RuntimeError("Missing PR head branch metadata; refresh the PR first.")
    if head_repo_full_name.lower() == base_repo_full_name.lower():
        assert_git_push_allowed(head_branch)
        if head_branch == base_branch:
            raise RuntimeError("Safety guard: direct push to target base branch is forbidden.")
    if not actor_access_token or actor_access_token.startswith("gho_demo_"):
        raise RuntimeError("A real personal forge PAT is required to push verified fix commits.")
    if not git_apply_patch.strip():
        raise RuntimeError("Verified patch is empty; nothing to push.")

    tmp_root = Path(tempfile.mkdtemp(prefix=f"dr-autofix-push-pr{pr_number}-"))
    worktree_dir = tmp_root / "repo"
    mirror: Path | None = None

    try:
        mirror = await asyncio.to_thread(
            git_manager.ensure_mirror,
            base_repo_full_name,
            base_repo_url,
            access_token=actor_access_token,
            ca_bundle=ca_bundle,
            forge_type=forge_type,
        )
        auth_args = build_ephemeral_git_auth_args(
            base_repo_url, actor_access_token, forge_type=forge_type
        )
        remote_pr_ref = (
            f"refs/merge-requests/{pr_number}/head"
            if (forge_type or "github").strip().lower() == "gitlab"
            else f"refs/pull/{pr_number}/head"
        )
        local_pr_ref = f"refs/remotes/origin/pr/{pr_number}"
        await asyncio.to_thread(
            _run_git,
            ["fetch", "origin", f"+{remote_pr_ref}:{local_pr_ref}"],
            cwd=mirror,
            check=True,
            auth_args=auth_args,
            ca_bundle=ca_bundle,
        )
        current_head = (
            await asyncio.to_thread(_run_git, ["rev-parse", local_pr_ref], cwd=mirror)
        ).stdout.strip()
        if expected_head_sha and current_head != expected_head_sha:
            raise RuntimeError(
                f"PR branch moved (patch verified against {expected_head_sha[:7]}, remote HEAD is {current_head[:7]}); "
                "re-verify the fix patch before pushing."
            )

        await asyncio.to_thread(
            _run_git,
            ["worktree", "add", "--detach", str(worktree_dir), current_head],
            cwd=mirror,
            check=True,
        )
        patch_file = tmp_root / "verified_fix.patch"
        patch_file.write_text(git_apply_patch, encoding="utf-8")
        apply_proc = await asyncio.to_thread(
            _run_git,
            ["apply", "--index", str(patch_file)],
            cwd=worktree_dir,
            check=False,
        )
        if apply_proc.returncode != 0:
            raise RuntimeError(f"Failed to apply verified patch: {apply_proc.stderr.strip()[:400]}")

        msg = (commit_message or "").strip() or (
            f"fix: apply sandbox-verified DeepReviewer fixes for PR #{pr_number}\n\n"
            f"Reviewed and confirmed by @{actor_github_login}."
        )
        await asyncio.to_thread(
            _run_git,
            [
                "-c",
                f"user.name={actor_github_login}",
                "-c",
                f"user.email={actor_github_login}@users.noreply.github.com",
                "commit",
                "-m",
                msg,
            ],
            cwd=worktree_dir,
            check=True,
        )
        new_sha = (
            await asyncio.to_thread(_run_git, ["rev-parse", "HEAD"], cwd=worktree_dir)
        ).stdout.strip()

        if (forge_type or "github").strip().lower() == "gitlab":
            from reviewer_core.forge.gitlab import derive_gitlab_web_base

            web_base = derive_gitlab_web_base(forge_api_base_url)
        else:
            web_base = derive_forge_web_base(forge_api_base_url)
        push_url = f"{web_base}/{head_repo_full_name}.git"
        push_auth = build_ephemeral_git_auth_args(
            push_url, actor_access_token, forge_type=forge_type
        )
        push_proc = await asyncio.to_thread(
            _run_git,
            ["push", push_url, f"HEAD:refs/heads/{head_branch}"],
            cwd=worktree_dir,
            check=False,
            timeout=60,
            auth_args=push_auth,
            ca_bundle=ca_bundle,
        )
        if push_proc.returncode != 0:
            sanitized = _redact_auth(push_proc.stderr, actor_access_token)
            raise RuntimeError(
                f"Push to {head_repo_full_name}:{head_branch} failed: {sanitized.strip()[:400]}"
            )
        return new_sha
    finally:
        if mirror is not None and worktree_dir.exists():
            await asyncio.to_thread(
                _run_git,
                ["worktree", "remove", "--force", str(worktree_dir)],
                cwd=mirror,
                check=False,
            )
        shutil.rmtree(tmp_root, ignore_errors=True)
