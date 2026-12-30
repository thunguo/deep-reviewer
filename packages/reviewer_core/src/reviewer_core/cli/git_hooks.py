"""Non-destructive Git hook installer (`deepreviewer install-hooks` / `uninstall-hooks`).

Injects an idempotent marker block into `.git/hooks/pre-commit` (default) or `.git/hooks/pre-push`
without overwriting existing husky / pre-commit / custom scripts. Works cleanly in linked worktrees
via `git rev-parse --git-path hooks`.
"""

from __future__ import annotations

import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

HookName = Literal["pre-commit", "pre-push"]
FailOnLevel = Literal["p0", "p1", "p2", "none"]

MARKER_START = "# >>> deepreviewer-hook >>>"
MARKER_END = "# <<< deepreviewer-hook <<<"
_MARKER_RE = re.compile(
    rf"{re.escape(MARKER_START)}.*?{re.escape(MARKER_END)}\n?",
    re.DOTALL,
)


@dataclass(slots=True)
class HookOperationResult:
    hook_name: str
    hook_path: Path
    action: Literal["installed", "updated", "removed", "not_found"]
    preserved_existing: bool = False


def resolve_git_hooks_dir(repo_path: Path) -> Path:
    """Resolve the active Git hooks directory (supports standard repos and linked worktrees)."""
    root = repo_path.expanduser().resolve()
    proc = subprocess.run(
        ["git", "rev-parse", "--git-path", "hooks"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"Not a Git repository: {root}")
    raw = Path(proc.stdout.strip())
    hooks_dir = raw if raw.is_absolute() else (root / raw).resolve()
    hooks_dir.mkdir(parents=True, exist_ok=True)
    return hooks_dir


def build_hook_block(
    hook_name: HookName,
    *,
    fail_on: FailOnLevel = "p0",
    preflight: bool = False,
) -> str:
    preflight_flag = " --preflight" if preflight else ""
    if hook_name == "pre-commit":
        cmd = f"deepreviewer review --local --staged --no-llm --fail-on {fail_on}{preflight_flag}"
    else:
        cmd = (
            'BASE_REF=$(git rev-parse --abbrev-ref --symbolic-full-name "@{upstream}" 2>/dev/null || echo "HEAD~1")\n'
            f'deepreviewer review --local --base "$BASE_REF" --no-llm --fail-on {fail_on}{preflight_flag}'
        )
    return (
        f"{MARKER_START}\n"
        'if command -v deepreviewer >/dev/null 2>&1; then\n'
        f"  {cmd.replace(chr(10), chr(10) + '  ')}\n"
        "else\n"
        '  echo "[deepreviewer] CLI not found in PATH; skipping local hook (install reviewer-core or add to PATH)." >&2\n'
        "fi\n"
        f"{MARKER_END}\n"
    )


def install_git_hook(
    repo_path: Path,
    *,
    hook_name: HookName = "pre-commit",
    fail_on: FailOnLevel = "p0",
    preflight: bool = False,
) -> HookOperationResult:
    """Install or update DeepReviewer's hook block non-destructively."""
    hooks_dir = resolve_git_hooks_dir(repo_path)
    hook_path = hooks_dir / hook_name
    block = build_hook_block(hook_name, fail_on=fail_on, preflight=preflight)

    existed = hook_path.exists()
    existing_text = hook_path.read_text(encoding="utf-8") if existed else ""
    preserved_existing = False

    if _MARKER_RE.search(existing_text):
        new_text = _MARKER_RE.sub(block, existing_text, count=1)
        action: Literal["installed", "updated", "removed", "not_found"] = "updated"
        preserved_existing = bool(_MARKER_RE.sub("", existing_text).replace("#!/usr/bin/env sh", "").strip())
    elif existed and existing_text.strip():
        sep = "" if existing_text.endswith("\n") else "\n"
        new_text = f"{existing_text}{sep}\n{block}"
        action = "installed"
        preserved_existing = True
    else:
        new_text = f"#!/usr/bin/env sh\nset -e\n\n{block}"
        action = "installed"

    hook_path.write_text(new_text, encoding="utf-8")
    current_mode = hook_path.stat().st_mode
    hook_path.chmod(current_mode | stat.S_IXUSR | stat.S_IXGRP)
    return HookOperationResult(
        hook_name=hook_name,
        hook_path=hook_path,
        action=action,
        preserved_existing=preserved_existing,
    )


def uninstall_git_hook(
    repo_path: Path,
    *,
    hook_name: Literal["pre-commit", "pre-push", "all"] = "all",
) -> list[HookOperationResult]:
    """Remove only DeepReviewer's marker block; delete hook file only if nothing else remains."""
    hooks_dir = resolve_git_hooks_dir(repo_path)
    targets: tuple[HookName, ...] = (
        ("pre-commit", "pre-push") if hook_name == "all" else (hook_name,)
    )
    results: list[HookOperationResult] = []
    for name in targets:
        hook_path = hooks_dir / name
        if not hook_path.exists():
            results.append(HookOperationResult(name, hook_path, "not_found", False))
            continue
        content = hook_path.read_text(encoding="utf-8")
        if not _MARKER_RE.search(content):
            results.append(HookOperationResult(name, hook_path, "not_found", True))
            continue
        stripped = _MARKER_RE.sub("", content).strip()
        # Check if anything substantive remains beyond boilerplate shebang / set -e
        remaining_lines = [
            ln.strip()
            for ln in stripped.splitlines()
            if ln.strip() and not ln.strip().startswith("#!") and ln.strip() != "set -e"
        ]
        if not remaining_lines:
            hook_path.unlink()
            results.append(HookOperationResult(name, hook_path, "removed", False))
        else:
            hook_path.write_text(stripped + "\n", encoding="utf-8")
            results.append(HookOperationResult(name, hook_path, "removed", True))
    return results
