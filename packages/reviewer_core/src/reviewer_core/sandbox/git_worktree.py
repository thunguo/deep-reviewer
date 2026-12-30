"""Shared bare Git mirror cache, per-PR git worktree isolation, zero-leak private repo auth, latest-base merge, and git apply patch verification."""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)


def _sanitize_key(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", raw).strip("_")


def build_ephemeral_git_auth_args(
    repo_url: str,
    access_token: str | None,
    *,
    forge_type: str = "github",
) -> list[str]:
    """Build ephemeral `-c http.extraHeader=...` flags for HTTPS private repos without EVER writing tokens to `.git/config`.

    Matches GitHub Actions `actions/checkout` zero-persistence auth discipline so read-only mirror mounts
    inside untrusted PR sandboxes never contain credentials.
    Uses `oauth2:<pat>` for GitLab and `x-access-token:<pat>` for GitHub/GHES.
    """
    tok = (access_token or "").strip()
    if not tok or tok.startswith("gho_demo_"):
        return []
    if not repo_url.strip().lower().startswith(("https://", "http://")):
        return []
    username = "oauth2" if (forge_type or "").strip().lower() == "gitlab" else "x-access-token"
    basic = base64.b64encode(f"{username}:{tok}".encode()).decode("ascii")
    return ["-c", f"http.extraHeader=AUTHORIZATION: basic {basic}"]


@dataclass(slots=True)
class MergePreparationResult:
    """Result of preparing a PR worktree merged against the latest base branch."""

    mirror_path: Path
    worktree_path: Path
    base_branch: str
    base_sha: str
    head_sha: str
    has_conflict: bool
    conflicted_files: list[str] = field(default_factory=list)
    diff_against_base: str = ""
    merge_output: str = ""


@dataclass(slots=True)
class ConflictPatchVerification:
    """Result of generating and validating a `git apply` patch against a clean checkout."""

    patch_text: str
    applies_cleanly: bool
    check_output: str


class GitMirrorWorktreeManager:
    """Manages host-level bare git mirrors and isolated per-PR git worktrees."""

    def __init__(self, mirror_root: Path | str, workspace_root: Path | str) -> None:
        self.mirror_root = Path(mirror_root)
        self.workspace_root = Path(workspace_root)
        self.mirror_root.mkdir(parents=True, exist_ok=True)
        self.workspace_root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _run_git(
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        auth_args: list[str] | None = None,
        ca_bundle: str | None = None,
        timeout: int = 180,
    ) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_HTTP_LOW_SPEED_LIMIT": "1000",
            "GIT_HTTP_LOW_SPEED_TIME": "45",
            "GIT_AUTHOR_NAME": "DeepReviewer",
            "GIT_AUTHOR_EMAIL": "deepreviewer@local.invalid",
            "GIT_COMMITTER_NAME": "DeepReviewer",
            "GIT_COMMITTER_EMAIL": "deepreviewer@local.invalid",
        }
        for proxy_key in (
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "NO_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
            "no_proxy",
        ):
            val = os.environ.get(proxy_key)
            if val:
                env[proxy_key] = val
        if ca_bundle and ca_bundle.strip():
            env["GIT_SSL_CAINFO"] = ca_bundle.strip()

        full_cmd = ["git", *(auth_args or []), *args]
        safe_cmd = [
            "http.extraHeader=AUTHORIZATION: basic <REDACTED>"
            if isinstance(part, str) and "AUTHORIZATION:" in part
            else part
            for part in full_cmd
        ]
        try:
            return subprocess.run(
                full_cmd,
                cwd=str(cwd) if cwd else None,
                env=env,
                capture_output=True,
                text=True,
                check=check,
                timeout=timeout,
            )
        except subprocess.CalledProcessError as exc:
            # Redact ephemeral auth header from CalledProcessError.cmd so PATs can NEVER appear in logs/errors
            raise subprocess.CalledProcessError(
                exc.returncode,
                safe_cmd,
                output=exc.output,
                stderr=exc.stderr,
            ) from None
        except subprocess.TimeoutExpired as exc:
            raise subprocess.TimeoutExpired(
                safe_cmd,
                exc.timeout,
                output=exc.output,
                stderr=exc.stderr,
            ) from None

    def ensure_mirror(
        self,
        repo_full_name: str,
        repo_url: str,
        *,
        access_token: str | None = None,
        ca_bundle: str | None = None,
        forge_type: str = "github",
    ) -> Path:
        """Clone or fetch the latest bare mirror for a repository (public, private HTTPS, GHES, GitLab, or local path)."""
        mirror_path = self.mirror_root / f"{_sanitize_key(repo_full_name)}.git"
        auth_args = build_ephemeral_git_auth_args(repo_url, access_token, forge_type=forge_type)
        if not mirror_path.exists():
            logger.info("Cloning bare mirror for %s from %s", repo_full_name, repo_url)
            self._run_git(
                ["clone", "--bare", repo_url, str(mirror_path)],
                auth_args=auth_args,
                ca_bundle=ca_bundle,
            )
        else:
            self._run_git(["remote", "set-url", "origin", repo_url], cwd=mirror_path)
            self._run_git(
                ["fetch", "--prune", "origin", "+refs/heads/*:refs/heads/*"],
                cwd=mirror_path,
                auth_args=auth_args,
                ca_bundle=ca_bundle,
            )
        return mirror_path

    def fetch_pr_ref(
        self,
        mirror_path: Path,
        pr_number: int,
        pr_ref: str | None = None,
        fallback_sha: str | None = None,
        *,
        repo_url: str = "",
        access_token: str | None = None,
        ca_bundle: str | None = None,
        forge_type: str = "github",
    ) -> str:
        """Fetch a GitHub/GHES PR ref or GitLab MR ref (or local branch ref) into the mirror and return its commit SHA."""
        target_local = f"refs/pr/{pr_number}"
        default_ref = (
            f"refs/merge-requests/{pr_number}/head"
            if (forge_type or "github").strip().lower() == "gitlab"
            else f"refs/pull/{pr_number}/head"
        )
        src_ref = pr_ref or default_ref
        auth_args = (
            build_ephemeral_git_auth_args(repo_url, access_token, forge_type=forge_type)
            if repo_url
            else []
        )
        proc = self._run_git(
            ["fetch", "origin", f"+{src_ref}:{target_local}"],
            cwd=mirror_path,
            check=False,
            auth_args=auth_args,
            ca_bundle=ca_bundle,
        )
        if proc.returncode == 0:
            rev = self._run_git(["rev-parse", "--verify", target_local], cwd=mirror_path)
            return rev.stdout.strip()
        if pr_ref:
            rev = self._run_git(["rev-parse", "--verify", pr_ref], cwd=mirror_path)
            return rev.stdout.strip()
        cached_rev = self._run_git(
            ["rev-parse", "--verify", target_local], cwd=mirror_path, check=False
        )
        if cached_rev.returncode == 0:
            return cached_rev.stdout.strip()
        if fallback_sha:
            logger.info(
                "PR ref %s not found in local mirror origin; using base fallback %s for diff-assisted workspace",
                src_ref,
                fallback_sha[:12],
            )
            return fallback_sha
        rev = self._run_git(["rev-parse", "--verify", target_local], cwd=mirror_path)
        return rev.stdout.strip()

    def prepare_pr_worktree(
        self,
        *,
        workspace_id: str,
        repo_full_name: str,
        repo_url: str,
        base_branch: str,
        pr_number: int,
        pr_ref: str | None = None,
        access_token: str | None = None,
        ca_bundle: str | None = None,
        forge_type: str = "github",
    ) -> MergePreparationResult:
        """Sync latest base branch, create isolated worktree, and trial-merge PR/MR onto latest base."""
        mirror_path = self.ensure_mirror(
            repo_full_name,
            repo_url,
            access_token=access_token,
            ca_bundle=ca_bundle,
            forge_type=forge_type,
        )
        base_sha = self._run_git(
            ["rev-parse", "--verify", f"refs/heads/{base_branch}"], cwd=mirror_path
        ).stdout.strip()
        head_sha = self.fetch_pr_ref(
            mirror_path,
            pr_number,
            pr_ref=pr_ref,
            fallback_sha=base_sha,
            repo_url=repo_url,
            access_token=access_token,
            ca_bundle=ca_bundle,
            forge_type=forge_type,
        )

        worktree_path = self.workspace_root / f"ws-{_sanitize_key(workspace_id)}" / "repo"
        if worktree_path.exists():
            self.remove_worktree(mirror_path, worktree_path)
        worktree_path.parent.mkdir(parents=True, exist_ok=True)

        self._run_git(
            ["worktree", "add", "--force", "--detach", str(worktree_path), base_sha],
            cwd=mirror_path,
        )

        merge_proc = self._run_git(
            ["merge", "--no-commit", "--no-ff", head_sha],
            cwd=worktree_path,
            check=False,
        )
        conflicted_proc = self._run_git(
            ["diff", "--name-only", "--diff-filter=U"],
            cwd=worktree_path,
            check=False,
        )
        conflicted_files = [ln.strip() for ln in conflicted_proc.stdout.splitlines() if ln.strip()]
        has_conflict = bool(conflicted_files) or merge_proc.returncode != 0

        if not has_conflict:
            diff_text = self._run_git(["diff", "HEAD"], cwd=worktree_path, check=False).stdout
        else:
            diff_text = self._run_git(
                ["diff", f"{base_sha}...{head_sha}"], cwd=mirror_path, check=False
            ).stdout

        return MergePreparationResult(
            mirror_path=mirror_path,
            worktree_path=worktree_path,
            base_branch=base_branch,
            base_sha=base_sha,
            head_sha=head_sha,
            has_conflict=has_conflict,
            conflicted_files=conflicted_files,
            diff_against_base=diff_text,
            merge_output=(merge_proc.stdout + "\n" + merge_proc.stderr).strip(),
        )

    def sync_existing_worktree(
        self,
        *,
        mirror_path: Path,
        worktree_path: Path,
        repo_url: str,
        base_branch: str,
        pr_number: int,
        pr_ref: str | None = None,
        access_token: str | None = None,
        ca_bundle: str | None = None,
        forge_type: str = "github",
    ) -> MergePreparationResult:
        """Refresh a reactivated worktree with latest base branch and PR/MR head while keeping build caches."""
        auth_args = build_ephemeral_git_auth_args(repo_url, access_token, forge_type=forge_type)
        self._run_git(["remote", "set-url", "origin", repo_url], cwd=mirror_path)
        self._run_git(
            ["fetch", "--prune", "origin", "+refs/heads/*:refs/heads/*"],
            cwd=mirror_path,
            auth_args=auth_args,
            ca_bundle=ca_bundle,
        )
        base_sha = self._run_git(
            ["rev-parse", "--verify", f"refs/heads/{base_branch}"], cwd=mirror_path
        ).stdout.strip()
        head_sha = self.fetch_pr_ref(
            mirror_path,
            pr_number,
            pr_ref=pr_ref,
            fallback_sha=base_sha,
            repo_url=repo_url,
            access_token=access_token,
            ca_bundle=ca_bundle,
            forge_type=forge_type,
        )

        self._run_git(["merge", "--abort"], cwd=worktree_path, check=False)
        self._run_git(["reset", "--hard"], cwd=worktree_path, check=False)
        self._run_git(["clean", "-fd", "-e", ".review-e2e"], cwd=worktree_path, check=False)
        self._run_git(["checkout", "--detach", base_sha], cwd=worktree_path)

        merge_proc = self._run_git(
            ["merge", "--no-commit", "--no-ff", head_sha], cwd=worktree_path, check=False
        )
        conflicted_proc = self._run_git(
            ["diff", "--name-only", "--diff-filter=U"], cwd=worktree_path, check=False
        )
        conflicted_files = [ln.strip() for ln in conflicted_proc.stdout.splitlines() if ln.strip()]
        has_conflict = bool(conflicted_files) or merge_proc.returncode != 0
        diff_text = (
            self._run_git(["diff", "HEAD"], cwd=worktree_path, check=False).stdout
            if not has_conflict
            else self._run_git(
                ["diff", f"{base_sha}...{head_sha}"], cwd=mirror_path, check=False
            ).stdout
        )
        return MergePreparationResult(
            mirror_path=mirror_path,
            worktree_path=worktree_path,
            base_branch=base_branch,
            base_sha=base_sha,
            head_sha=head_sha,
            has_conflict=has_conflict,
            conflicted_files=conflicted_files,
            diff_against_base=diff_text,
            merge_output=(merge_proc.stdout + "\n" + merge_proc.stderr).strip(),
        )

    def generate_and_verify_git_apply_patch(
        self,
        *,
        worktree_path: Path,
        mirror_path: Path,
        base_sha: str,
        conflicted_files: list[str],
    ) -> ConflictPatchVerification:
        """Generate a clean unified diff from resolved files and verify it with `git apply --check` on a clean base checkout."""
        patch_args = (
            ["diff", base_sha, "--", *conflicted_files] if conflicted_files else ["diff", base_sha]
        )
        patch_text = self._run_git(patch_args, cwd=worktree_path, check=False).stdout
        if not patch_text.strip():
            return ConflictPatchVerification(
                patch_text="", applies_cleanly=False, check_output="Empty patch generated"
            )

        verify_dir = worktree_path.parent / ".patch-verify"
        if verify_dir.exists():
            self.remove_worktree(mirror_path, verify_dir)
        try:
            self._run_git(
                ["worktree", "add", "--force", "--detach", str(verify_dir), base_sha],
                cwd=mirror_path,
            )
            proc = subprocess.run(
                ["git", "apply", "--check", "-"],
                cwd=str(verify_dir),
                input=patch_text,
                capture_output=True,
                text=True,
                check=False,
            )
            return ConflictPatchVerification(
                patch_text=patch_text,
                applies_cleanly=proc.returncode == 0,
                check_output=(proc.stdout + "\n" + proc.stderr).strip() or "git apply --check passed",
            )
        finally:
            self.remove_worktree(mirror_path, verify_dir)

    def remove_worktree(self, mirror_path: Path | None, worktree_path: Path) -> None:
        if mirror_path and mirror_path.exists():
            self._run_git(
                ["worktree", "remove", "--force", str(worktree_path)], cwd=mirror_path, check=False
            )
            self._run_git(["worktree", "prune"], cwd=mirror_path, check=False)
        if worktree_path.exists():
            shutil.rmtree(worktree_path, ignore_errors=True)
        parent = worktree_path.parent
        if parent.exists() and parent.name.startswith("ws-") and not any(parent.iterdir()):
            shutil.rmtree(parent, ignore_errors=True)

    async def aprepare_pr_worktree(self, **kwargs) -> MergePreparationResult:
        return await asyncio.to_thread(self.prepare_pr_worktree, **kwargs)

    async def async_existing_worktree(self, **kwargs) -> MergePreparationResult:
        return await asyncio.to_thread(self.sync_existing_worktree, **kwargs)

    async def aremove_worktree(self, mirror_path: Path | None, worktree_path: Path) -> None:
        await asyncio.to_thread(self.remove_worktree, mirror_path, worktree_path)


TRUSTED_CONFIG_PATHSPECS: tuple[str, ...] = (
    ".deepreviewer",
    "AGENTS.md",
    "CLAUDE.md",
    ".github/copilot-instructions.md",
)


def detect_untrusted_config_modifications(changed_paths: list[str]) -> list[str]:
    """Return any PR-modified paths that touch reviewer configuration or agent instructions."""
    hits: list[str] = []
    for raw in changed_paths:
        norm = raw.strip()
        while norm.startswith("./"):
            norm = norm[2:]
        norm = norm.lstrip("/")
        if not norm:
            continue
        if (
            norm == ".deepreviewer"
            or norm.startswith(".deepreviewer/")
            or norm in {"AGENTS.md", "CLAUDE.md", ".github/copilot-instructions.md"}
        ):
            hits.append(norm)
    return sorted(set(hits))


def export_trusted_base_config(
    git_dir: Path | None,
    base_sha: str | None,
    dest_dir: Path,
    *,
    max_file_bytes: int = 256_000,
) -> Path | None:
    """Materialize ONLY trusted reviewer config & instruction files from `base_sha` into `dest_dir`.

    Prevents untrusted Fork PRs from injecting malicious `.deepreviewer/pack.yaml` (`preflight_commands`)
    or indirect Prompt Injection via modified `AGENTS.md` / `CLAUDE.md` / `SKILL.md` files.
    Rejects symlinks (`120000`) and path traversal cleanly.
    """
    if git_dir is None or not git_dir.exists() or not base_sha or not base_sha.strip():
        return None
    sha = base_sha.strip()
    git_env = {
        "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
        "GIT_TERMINAL_PROMPT": "0",
    }
    proc = subprocess.run(
        ["git", "ls-tree", "-r", sha, "--", *TRUSTED_CONFIG_PATHSPECS],
        cwd=str(git_dir),
        env=git_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None

    dest_dir.mkdir(parents=True, exist_ok=True)
    root_resolved = dest_dir.resolve()
    exported_any = False

    for line in proc.stdout.splitlines():
        if "\t" not in line:
            continue
        meta, rel_path = line.split("\t", 1)
        parts = meta.split()
        if len(parts) < 3:
            continue
        mode, obj_type, blob_oid = parts[0], parts[1], parts[2]
        # Strictly allow regular files only (never symlinks 120000 or submodules 160000)
        if obj_type != "blob" or mode not in {"100644", "100755"}:
            continue
        rel_clean = rel_path.strip().lstrip("/")
        if not rel_clean or ".." in Path(rel_clean).parts:
            continue
        target = (dest_dir / rel_clean).resolve()
        if target != root_resolved and root_resolved not in target.parents:
            continue

        blob = subprocess.run(
            ["git", "cat-file", "-p", blob_oid],
            cwd=str(git_dir),
            env=git_env,
            capture_output=True,
            check=False,
            timeout=15,
        )
        if blob.returncode != 0:
            continue
        content = blob.stdout[:max_file_bytes]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        exported_any = True

    return dest_dir if exported_any else None
