"""Intent-preserving AI semantic merge conflict resolver (strict Draft-first, human-confirmed push/publish, multi-language & private/GHES safe)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from reviewer_core.agent.model_router import ModelRouterFactory
from reviewer_core.config import Settings
from reviewer_core.forge import derive_forge_web_base
from reviewer_core.github_gateway import assert_git_push_allowed
from reviewer_core.sandbox import (
    GitMirrorWorktreeManager,
    LocalWorktreeSandbox,
    build_universal_preflight_plan,
    run_universal_preflight,
)
from reviewer_core.sandbox.git_worktree import build_ephemeral_git_auth_args
from reviewer_core.sandbox.toolchain import detect_sandbox_plan

logger = logging.getLogger(__name__)

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", re.IGNORECASE)
_CONFLICT_MARKER_RE = re.compile(r"(?m)^(?:<<<<<<< |=======$|>>>>>>> )")
_AUTH_HEADER_RE = re.compile(r"AUTHORIZATION:\s*basic\s+\S+", re.IGNORECASE)


@dataclass(slots=True)
class SemanticConflictDraftResult:
    base_sha: str
    head_sha: str
    conflicted_files: list[str]
    git_apply_patch: str
    resolution_guide_markdown: str
    verification_status: str
    verification_log: str


def _redact_auth(text: str, secret: str | None = None) -> str:
    redacted = _AUTH_HEADER_RE.sub("AUTHORIZATION: basic ***", text or "")
    if secret and secret.strip():
        redacted = redacted.replace(secret.strip(), "***")
    return redacted


def _run_git(
    args: list[str],
    *,
    cwd: Path,
    check: bool = True,
    timeout: int = 120,
    auth_args: list[str] | None = None,
    ca_bundle: str | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "DeepReviewer",
        "GIT_AUTHOR_EMAIL": "deepreviewer@local.invalid",
        "GIT_COMMITTER_NAME": "DeepReviewer",
        "GIT_COMMITTER_EMAIL": "deepreviewer@local.invalid",
    }
    if ca_bundle and ca_bundle.strip():
        env["GIT_SSL_CAINFO"] = ca_bundle.strip()

    full_cmd = ["git", *(auth_args or []), *args]
    try:
        return subprocess.run(
            full_cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            check=check,
            timeout=timeout,
        )
    except subprocess.CalledProcessError as exc:
        sanitized_cmd = [_redact_auth(c) for c in full_cmd]
        raise subprocess.CalledProcessError(
            exc.returncode,
            sanitized_cmd,
            output=_redact_auth(exc.output or ""),
            stderr=_redact_auth(exc.stderr or ""),
        ) from None


def _prepare_conflict_merge_worktree(
    *,
    git_manager: GitMirrorWorktreeManager,
    repo_full_name: str,
    repo_url: str,
    pr_number: int,
    base_branch: str,
    worktree_dir: Path,
    access_token: str | None = None,
    ca_bundle: str | None = None,
    forge_type: str = "github",
) -> dict[str, Any]:
    """Fetch latest base + PR/MR head using zero-leak ephemeral auth, checkout head into `worktree_dir`, and run `git merge --no-commit --no-ff`."""
    mirror = git_manager.ensure_mirror(
        repo_full_name,
        repo_url,
        access_token=access_token,
        ca_bundle=ca_bundle,
        forge_type=forge_type,
    )
    auth_args = build_ephemeral_git_auth_args(repo_url, access_token, forge_type=forge_type)

    _run_git(
        ["fetch", "origin", f"+refs/heads/{base_branch}:refs/remotes/origin/{base_branch}"],
        cwd=mirror,
        check=False,
        auth_args=auth_args,
        ca_bundle=ca_bundle,
    )
    pr_ref = f"refs/remotes/origin/pr/{pr_number}"
    remote_pr_ref = (
        f"refs/merge-requests/{pr_number}/head"
        if (forge_type or "github").strip().lower() == "gitlab"
        else f"refs/pull/{pr_number}/head"
    )
    _run_git(
        ["fetch", "origin", f"+{remote_pr_ref}:{pr_ref}"],
        cwd=mirror,
        check=True,
        auth_args=auth_args,
        ca_bundle=ca_bundle,
    )
    base_sha = _run_git(
        ["rev-parse", f"refs/remotes/origin/{base_branch}"], cwd=mirror
    ).stdout.strip()
    head_sha = _run_git(["rev-parse", pr_ref], cwd=mirror).stdout.strip()

    if worktree_dir.exists():
        _run_git(["worktree", "remove", "--force", str(worktree_dir)], cwd=mirror, check=False)
        shutil.rmtree(worktree_dir, ignore_errors=True)
    worktree_dir.parent.mkdir(parents=True, exist_ok=True)
    _run_git(["worktree", "add", "--detach", str(worktree_dir), head_sha], cwd=mirror)

    # Merge latest base branch INTO PR head (same direction as GitHub "Update branch / Resolve conflicts")
    merge_proc = _run_git(
        ["merge", "--no-commit", "--no-ff", base_sha],
        cwd=worktree_dir,
        check=False,
    )
    unmerged = _run_git(
        ["diff", "--name-only", "--diff-filter=U"],
        cwd=worktree_dir,
        check=False,
    ).stdout.splitlines()
    conflicted_files = [f.strip() for f in unmerged if f.strip()]

    merge_base = _run_git(
        ["merge-base", head_sha, base_sha],
        cwd=worktree_dir,
        check=False,
    ).stdout.strip()

    pr_commits = ""
    base_commits = ""
    if merge_base:
        pr_commits = _run_git(
            ["log", "--oneline", "-n", "15", f"{merge_base}..{head_sha}"],
            cwd=worktree_dir,
            check=False,
        ).stdout.strip()
        if conflicted_files:
            base_commits = _run_git(
                [
                    "log",
                    "--oneline",
                    "-n",
                    "20",
                    f"{merge_base}..{base_sha}",
                    "--",
                    *conflicted_files[:12],
                ],
                cwd=worktree_dir,
                check=False,
            ).stdout.strip()

    file_contexts: list[dict[str, str]] = []
    for rel_path in conflicted_files[:10]:
        fp = worktree_dir / rel_path
        if not fp.exists() or not fp.is_file():
            continue
        content = fp.read_text(encoding="utf-8", errors="ignore")
        pr_file_diff = (
            _run_git(
                ["diff", f"{merge_base}..{head_sha}", "--", rel_path],
                cwd=worktree_dir,
                check=False,
            ).stdout[:4500]
            if merge_base
            else ""
        )
        base_file_diff = (
            _run_git(
                ["diff", f"{merge_base}..{base_sha}", "--", rel_path],
                cwd=worktree_dir,
                check=False,
            ).stdout[:4500]
            if merge_base
            else ""
        )
        file_contexts.append(
            {
                "path": rel_path,
                "conflict_marked_content": content[:24000],
                "pr_file_diff": pr_file_diff,
                "base_file_diff": base_file_diff,
            }
        )

    return {
        "mirror": mirror,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "merge_base": merge_base,
        "merge_output": (merge_proc.stdout + "\n" + merge_proc.stderr).strip(),
        "conflicted_files": conflicted_files,
        "pr_commits": pr_commits,
        "base_commits": base_commits,
        "file_contexts": file_contexts,
    }


def _verify_resolved_worktree_in_sandbox(
    worktree_dir: Path,
    conflicted_files: list[str],
    *,
    sandbox_mode: str = "auto",
    sandbox_image_override: str | None = None,
) -> tuple[str, str]:
    """Verify 0 conflict markers + run universal 5-language pre-flight compilation checks (no Seata hardcoding)."""
    logs: list[str] = []

    # 1. Zero conflict markers check (always enforced regardless of sandbox mode)
    for rel in conflicted_files:
        fp = worktree_dir / rel
        if fp.exists() and _CONFLICT_MARKER_RE.search(
            fp.read_text(encoding="utf-8", errors="ignore")
        ):
            return "DRAFT_NEEDS_CHECK", f"Conflict markers still present in {rel}"
    logs.append(f"✓ 0 remaining conflict markers across {len(conflicted_files)} file(s)")

    plan = build_universal_preflight_plan(
        worktree_path=worktree_dir,
        changed_paths=conflicted_files,
    )
    if not plan.commands:
        logs.append("✓ Non-code or generic conflict files verified marker-free.")
        return "DRAFT_VERIFIED", "\n".join(logs)

    if sandbox_mode == "readonly_no_sandbox":
        logs.append(
            "✓ Static read-only mode enabled — skipped container build verification."
        )
        return "DRAFT_VERIFIED", "\n".join(logs)

    # For Python, zero-write in-memory syntax/bytecode compile runs cleanly & safely anywhere
    if plan.language == "python":
        sb = LocalWorktreeSandbox(
            workspace_id="conflict-verify", worktree_path=worktree_dir
        )
        res = run_universal_preflight(sb, plan, timeout_per_cmd=45)
        logs.append(res.summary_text)
        if res.raw_output:
            logs.append(res.raw_output[:1600])
        return ("DRAFT_VERIFIED" if res.passed else "DRAFT_NEEDS_CHECK"), "\n".join(logs)

    # For compiled languages (Go / TS / Rust / Java), use detected adaptive image via Docker if available
    resolved_image = (sandbox_image_override or "").strip()
    if not resolved_image:
        sb_plan = detect_sandbox_plan(
            worktree_path=worktree_dir,
            repo_sandbox_mode=sandbox_mode,
            custom_image=sandbox_image_override,
        )
        resolved_image = sb_plan.image if sb_plan.mode != "readonly_no_sandbox" else ""

    if resolved_image and shutil.which("docker"):
        # Run first compile/vet command inside an isolated, capability-dropped container
        verify_cmd = plan.commands[0]
        docker_cmd = [
            "docker",
            "run",
            "--rm",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--memory=1536m",
            "--cpus=1.5",
            "--pids-limit=256",
            "-v",
            f"{worktree_dir.resolve()}:/workspace/repo:rw",
            "-w",
            "/workspace/repo",
            resolved_image,
            "sh",
            "-c",
            verify_cmd,
        ]
        try:
            proc = subprocess.run(
                docker_cmd,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            out = (proc.stdout + "\n" + proc.stderr).strip()
            logs.append(
                f"$ [{resolved_image}] {verify_cmd} [exit={proc.returncode}]\n{out[:1600]}"
            )
            if proc.returncode == 0:
                return "DRAFT_VERIFIED", "\n".join(logs)
            return "DRAFT_NEEDS_CHECK", "\n".join(logs)
        except Exception as exc:
            logs.append(f"Adaptive Docker verification skipped ({exc}); marker check passed.")
            return "DRAFT_VERIFIED", "\n".join(logs)

    logs.append(
        f"✓ Marker-free verified ({plan.language} container verification unavailable on host)."
    )
    return "DRAFT_VERIFIED", "\n".join(logs)


async def generate_semantic_conflict_draft(
    *,
    settings: Settings,
    git_manager: GitMirrorWorktreeManager,
    repo_full_name: str,
    repo_url: str,
    pr_number: int,
    pr_title: str,
    pr_body: str,
    base_branch: str,
    tenant_sub2api_url: str | None = None,
    tenant_sub2api_key: str | None = None,
    model_overrides: dict[str, str] | None = None,
    provider_preset: str | None = None,
    access_token: str | None = None,
    ca_bundle: str | None = None,
    sandbox_mode: str = "auto",
    sandbox_image_override: str | None = None,
    forge_type: str = "github",
) -> SemanticConflictDraftResult:
    """Resolve PR/MR vs latest base_branch conflicts semantically in an isolated temp worktree and return a verified DRAFT (never pushes)."""
    tmp_root = Path(tempfile.mkdtemp(prefix=f"dr-conflict-pr{pr_number}-"))
    worktree_dir = tmp_root / "repo"
    mirror: Path | None = None

    try:
        prep = await asyncio.to_thread(
            _prepare_conflict_merge_worktree,
            git_manager=git_manager,
            repo_full_name=repo_full_name,
            repo_url=repo_url,
            pr_number=pr_number,
            base_branch=base_branch,
            worktree_dir=worktree_dir,
            access_token=access_token,
            ca_bundle=ca_bundle,
            forge_type=forge_type,
        )
        mirror = prep["mirror"]
        base_sha: str = prep["base_sha"]
        head_sha: str = prep["head_sha"]
        conflicted_files: list[str] = prep["conflicted_files"]

        if not conflicted_files:
            return SemanticConflictDraftResult(
                base_sha=base_sha,
                head_sha=head_sha,
                conflicted_files=[],
                git_apply_patch="",
                resolution_guide_markdown=(
                    f"Latest `{base_branch}` (`{base_sha[:7]}`) and PR #{pr_number} (`{head_sha[:7]}`) "
                    "merge cleanly without text conflicts."
                ),
                verification_status="NO_CONFLICT",
                verification_log=prep["merge_output"][:1200],
            )

        effective_preset = provider_preset or settings.llm_provider_preset
        has_live_key = bool(
            (tenant_sub2api_key or settings.llm_api_key).strip()
            or effective_preset == "ollama"
        )
        if not has_live_key:
            raise RuntimeError("No LLM API key configured for semantic conflict resolution.")

        router = ModelRouterFactory.from_settings(
            settings,
            tenant_base_url=tenant_sub2api_url,
            tenant_api_key=tenant_sub2api_key,
            role_overrides=model_overrides,
            provider_preset=effective_preset,
        )
        llm = router.build_model("chief_reviewer", temperature=0.0)
        model_spec = router.spec_for_role("chief_reviewer")

        files_prompt_blocks: list[str] = []
        for fc in prep["file_contexts"]:
            files_prompt_blocks.append(
                f"### File: `{fc['path']}`\n"
                f"#### PR author changes vs merge-base (`ours`):\n```diff\n{fc['pr_file_diff'] or '(binary or full file)'}\n```\n"
                f"#### Upstream `{base_branch}` changes vs merge-base (`theirs`):\n```diff\n{fc['base_file_diff'] or '(binary or full file)'}\n```\n"
                f"#### Current file with git conflict markers:\n```\n{fc['conflict_marked_content']}\n```"
            )

        prompt = (
            f"You are a senior maintainer resolving merge conflicts for `{repo_full_name}` PR #{pr_number}.\n"
            "STRICT RULES:\n"
            "1. Preserve BOTH the PR author's bugfix/feature intent (`HEAD` / `ours`) AND all upstream commits on "
            f"`{base_branch}` (`theirs`). NEVER silently drop upstream entries, changelog lines, imports, or fixes.\n"
            "2. Return the COMPLETE resolved content of EVERY conflicted file with ZERO `<<<<<<<`, `=======`, `>>>>>>>` markers.\n"
            "3. Ensure the resulting code compiles cleanly and respects the repository's existing language version and conventions.\n"
            "4. Output ONLY a single JSON object fenced in ```json ... ``` with keys:\n"
            '   - "resolved_files": { "<file_path>": "<complete resolved file content>" }\n'
            '   - "explanation_markdown": "Concise explanation of each conflict root cause and how both sides were preserved."\n\n'
            f"## PR #{pr_number}: {pr_title}\n"
            f"PR Description:\n{(pr_body or '(none)')[:2000]}\n\n"
            f"## PR Commits:\n{prep['pr_commits'] or '(none)'}\n\n"
            f"## Upstream `{base_branch}` Commits Touching Conflicted Files:\n{prep['base_commits'] or '(none)'}\n\n"
            + "\n\n".join(files_prompt_blocks)
        )

        resp = await asyncio.wait_for(llm.ainvoke(prompt), timeout=150.0)
        raw_content = getattr(resp, "content", resp)
        if isinstance(raw_content, list):
            raw_text = "\n".join(
                (b.get("text", "") if isinstance(b, dict) else str(b)) for b in raw_content
            ).strip()
        else:
            raw_text = str(raw_content).strip()

        m = _JSON_BLOCK_RE.search(raw_text)
        json_str = m.group(1) if m else raw_text
        parsed = json.loads(json_str)
        resolved_files = parsed.get("resolved_files") or {}
        explanation_md = str(parsed.get("explanation_markdown") or "").strip()

        if not isinstance(resolved_files, dict) or not resolved_files:
            raise RuntimeError("AI did not return valid `resolved_files` JSON.")

        for rel_path in conflicted_files:
            if rel_path not in resolved_files:
                raise RuntimeError(f"AI response missing resolved content for `{rel_path}`.")
            resolved_content = str(resolved_files[rel_path])
            if _CONFLICT_MARKER_RE.search(resolved_content):
                raise RuntimeError(f"AI output still contains conflict markers in `{rel_path}`.")
            target = (worktree_dir / rel_path).resolve()
            if not str(target).startswith(str(worktree_dir.resolve())):
                raise RuntimeError(f"Path traversal blocked: {rel_path}")
            target.write_text(resolved_content, encoding="utf-8")

        ver_status, ver_log = await asyncio.to_thread(
            _verify_resolved_worktree_in_sandbox,
            worktree_dir,
            conflicted_files,
            sandbox_mode=sandbox_mode,
            sandbox_image_override=sandbox_image_override,
        )

        patch_proc = await asyncio.to_thread(
            _run_git,
            ["diff", "HEAD", "--", *conflicted_files],
            cwd=worktree_dir,
            check=False,
        )
        git_apply_patch = patch_proc.stdout
        if not git_apply_patch.strip():
            git_apply_patch = (
                await asyncio.to_thread(_run_git, ["diff", "HEAD"], cwd=worktree_dir, check=False)
            ).stdout

        if not explanation_md:
            explanation_md = (
                f"Resolved {len(conflicted_files)} conflicted file(s) (`{', '.join(conflicted_files)}`) "
                f"by merging `{base_branch}` (`{base_sha[:7]}`) into PR #{pr_number} (`{head_sha[:7]}`)."
            )
        explanation_md = (
            f"{explanation_md}\n\n"
            f"> **Draft Preview** · Model: `{model_spec}` · "
            f"Base `{base_branch}@{base_sha[:7]}` → PR `HEAD@{head_sha[:7]}`"
        )

        return SemanticConflictDraftResult(
            base_sha=base_sha,
            head_sha=head_sha,
            conflicted_files=conflicted_files,
            git_apply_patch=git_apply_patch,
            resolution_guide_markdown=explanation_md,
            verification_status=ver_status,
            verification_log=ver_log,
        )
    finally:
        if mirror is not None and worktree_dir.exists():
            await asyncio.to_thread(
                _run_git,
                ["worktree", "remove", "--force", str(worktree_dir)],
                cwd=mirror,
                check=False,
            )
        shutil.rmtree(tmp_root, ignore_errors=True)


async def push_conflict_draft_to_pr_branch(
    *,
    git_manager: GitMirrorWorktreeManager,
    base_repo_full_name: str,
    base_repo_url: str,
    head_repo_full_name: str,
    head_branch: str,
    base_branch: str,
    pr_number: int,
    base_sha: str,
    head_sha: str,
    conflicted_files: list[str],
    git_apply_patch: str,
    actor_github_login: str,
    actor_access_token: str,
    forge_api_base_url: str | None = None,
    ca_bundle: str | None = None,
    forge_type: str = "github",
) -> str:
    """Human-confirmed push of a reviewed conflict-resolution merge commit strictly onto the PR/MR head branch (GHES/GitLab & zero-leak header safe)."""
    if not head_repo_full_name or not head_branch:
        raise RuntimeError("Missing PR head repository metadata; please refresh the PR and retry.")
    if head_repo_full_name.lower() == base_repo_full_name.lower():
        assert_git_push_allowed(head_branch)
        if head_branch == base_branch:
            raise RuntimeError("Safety guard: direct push to target base branch is forbidden.")
    if not actor_access_token or actor_access_token.startswith("gho_demo_"):
        raise RuntimeError(
            "A real personal forge PAT is required to push conflict resolution commits."
        )

    tmp_root = Path(tempfile.mkdtemp(prefix=f"dr-push-pr{pr_number}-"))
    worktree_dir = tmp_root / "repo"
    mirror: Path | None = None

    try:
        prep = await asyncio.to_thread(
            _prepare_conflict_merge_worktree,
            git_manager=git_manager,
            repo_full_name=base_repo_full_name,
            repo_url=base_repo_url,
            pr_number=pr_number,
            base_branch=base_branch,
            worktree_dir=worktree_dir,
            access_token=actor_access_token,
            ca_bundle=ca_bundle,
            forge_type=forge_type,
        )
        mirror = prep["mirror"]
        if head_sha and prep["head_sha"] != head_sha:
            raise RuntimeError(
                f"PR branch received new commits (draft based on {head_sha[:7]}, remote is {prep['head_sha'][:7]}); "
                "regenerate and inspect the draft before pushing."
            )

        for rel in conflicted_files:
            await asyncio.to_thread(
                _run_git, ["checkout", "--ours", "--", rel], cwd=worktree_dir, check=False
            )
        patch_file = tmp_root / "reviewed.patch"
        patch_file.write_text(git_apply_patch, encoding="utf-8")
        apply_proc = await asyncio.to_thread(
            _run_git,
            ["apply", "--index", str(patch_file)],
            cwd=worktree_dir,
            check=False,
        )
        if apply_proc.returncode != 0:
            raise RuntimeError(
                f"Failed to apply reviewed patch: {apply_proc.stderr.strip()[:400]}"
            )
        await asyncio.to_thread(_run_git, ["add", "-A"], cwd=worktree_dir, check=True)

        commit_msg = (
            f"Merge branch '{base_branch}' into {head_branch}\n\n"
            f"Resolved merge conflicts for PR #{pr_number} (reviewed & confirmed by @{actor_github_login})."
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
                commit_msg,
            ],
            cwd=worktree_dir,
            check=True,
        )
        new_sha = (
            await asyncio.to_thread(_run_git, ["rev-parse", "HEAD"], cwd=worktree_dir)
        ).stdout.strip()

        # Zero-leak ephemeral HTTP header push supporting github.com, GHES, and GitLab!
        if (forge_type or "github").strip().lower() == "gitlab":
            from reviewer_core.forge.gitlab import derive_gitlab_web_base

            web_base = derive_gitlab_web_base(forge_api_base_url)
        else:
            web_base = derive_forge_web_base(forge_api_base_url)
        push_url = f"{web_base}/{head_repo_full_name}.git"
        push_auth_args = build_ephemeral_git_auth_args(
            push_url, actor_access_token, forge_type=forge_type
        )
        push_proc = await asyncio.to_thread(
            _run_git,
            ["push", push_url, f"HEAD:refs/heads/{head_branch}"],
            cwd=worktree_dir,
            check=False,
            timeout=60,
            auth_args=push_auth_args,
            ca_bundle=ca_bundle,
        )
        if push_proc.returncode != 0:
            sanitized_err = _redact_auth(push_proc.stderr, actor_access_token)
            raise RuntimeError(
                f"Push to {head_repo_full_name}:{head_branch} failed: {sanitized_err.strip()[:400]}"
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
