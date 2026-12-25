"""Intent-preserving AI semantic merge conflict resolver (strict Draft-first, human-confirmed push/publish)."""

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
from reviewer_core.github_gateway import assert_git_push_allowed
from reviewer_core.sandbox import GitMirrorWorktreeManager

logger = logging.getLogger(__name__)

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", re.IGNORECASE)
_CONFLICT_MARKER_RE = re.compile(r"(?m)^(?:<<<<<<< |=======$|>>>>>>> )")


@dataclass(slots=True)
class SemanticConflictDraftResult:
    base_sha: str
    head_sha: str
    conflicted_files: list[str]
    git_apply_patch: str
    resolution_guide_markdown: str
    verification_status: str
    verification_log: str


def _run_git(
    args: list[str],
    *,
    cwd: Path,
    check: bool = True,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env={
            "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "Seata-Go Review",
            "GIT_AUTHOR_EMAIL": "dev@seata.apache.org",
            "GIT_COMMITTER_NAME": "Seata-Go Review",
            "GIT_COMMITTER_EMAIL": "dev@seata.apache.org",
        },
        capture_output=True,
        text=True,
        check=check,
        timeout=timeout,
    )


def _prepare_conflict_merge_worktree(
    *,
    git_manager: GitMirrorWorktreeManager,
    repo_full_name: str,
    repo_url: str,
    pr_number: int,
    base_branch: str,
    worktree_dir: Path,
) -> dict[str, Any]:
    """Fetch latest base + PR head, checkout PR head into `worktree_dir`, and run `git merge --no-commit --no-ff origin/<base>`."""
    mirror = git_manager.ensure_mirror(repo_full_name, repo_url)
    # Fetch both base branch and PR head into mirror
    _run_git(
        ["fetch", "origin", f"+refs/heads/{base_branch}:refs/remotes/origin/{base_branch}"],
        cwd=mirror,
        check=False,
    )
    pr_ref = f"refs/remotes/origin/pr/{pr_number}"
    _run_git(
        ["fetch", "origin", f"+refs/pull/{pr_number}/head:{pr_ref}"],
        cwd=mirror,
        check=True,
    )
    base_sha = _run_git(["rev-parse", f"refs/remotes/origin/{base_branch}"], cwd=mirror).stdout.strip()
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
        # Also grab clean ours (PR) and theirs (base) diff vs merge-base for this file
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
    worktree_dir: Path, conflicted_files: list[str]
) -> tuple[str, str]:
    """Run real Go compile / vet checks inside `deepreviewer/sandbox-seata-go:go1.20-go1.25` (or host fallback)."""
    logs: list[str] = []

    # 1. Zero conflict markers check
    for rel in conflicted_files:
        fp = worktree_dir / rel
        if fp.exists() and _CONFLICT_MARKER_RE.search(fp.read_text(encoding="utf-8", errors="ignore")):
            return "DRAFT_NEEDS_CHECK", f"Conflict markers still present in {rel}"
    logs.append(f"✓ 0 remaining conflict markers across {len(conflicted_files)} file(s)")

    # 2. Check affected Go packages with Go 1.20 inside our isolated Docker sandbox
    go_pkgs = sorted(
        {
            "./" + str(Path(rel).parent)
            for rel in conflicted_files
            if rel.endswith(".go") and not rel.startswith("changes/")
        }
    )
    if not go_pkgs:
        return "DRAFT_VERIFIED", "\n".join(logs)

    pkg_args = " ".join(go_pkgs[:8])
    docker_cmd = [
        "docker",
        "run",
        "--rm",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--memory=2g",
        "-v",
        f"{worktree_dir.resolve()}:/workspace/repo:rw",
        "-v",
        "deepreviewer-gomodcache:/go/pkg/mod:rw",
        "-w",
        "/workspace/repo",
        "deepreviewer/sandbox-seata-go:go1.20-go1.25",
        "sh",
        "-c",
        f"go version && gofmt -w {' '.join(f for f in conflicted_files if f.endswith('.go'))} && go test -c -o /dev/null {pkg_args} 2>&1 || go vet {pkg_args} 2>&1",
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
        logs.append(f"$ go build/vet ({pkg_args}) [exit={proc.returncode}]\n{out[:1600]}")
        if proc.returncode == 0:
            return "DRAFT_VERIFIED", "\n".join(logs)
        return "DRAFT_NEEDS_CHECK", "\n".join(logs)
    except Exception as exc:
        logs.append(f"Sandbox Go verification skipped: {exc}")
        return "DRAFT_NEEDS_CHECK", "\n".join(logs)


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
) -> SemanticConflictDraftResult:
    """Resolve PR vs latest base_branch conflicts semantically in an isolated temp worktree and return a verified DRAFT (never pushes)."""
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
                    f"最新 `{base_branch}` (`{base_sha[:7]}`) 与 PR #{pr_number} (`{head_sha[:7]}`) "
                    "在本地模拟合并时已无文本冲突，可直接更新分支后合入。"
                ),
                verification_status="NO_CONFLICT",
                verification_log=prep["merge_output"][:1200],
            )

        # Call Chief Reviewer LLM to semantically resolve EVERY conflicted file preserving BOTH PR intent & master commits
        has_live_key = bool((tenant_sub2api_key or settings.sub2api_api_key).strip())
        if not has_live_key:
            raise RuntimeError("未配置 AI 模型网关（sub2api）Key，无法执行语义冲突消解。")

        router = ModelRouterFactory.from_settings(
            settings,
            tenant_base_url=tenant_sub2api_url,
            tenant_api_key=tenant_sub2api_key,
            role_overrides=model_overrides,
        )
        llm = router.build_model("chief_reviewer", temperature=0.0)
        model_spec = router.spec_for_role("chief_reviewer")

        files_prompt_blocks: list[str] = []
        for fc in prep["file_contexts"]:
            files_prompt_blocks.append(
                f"### File: `{fc['path']}`\n"
                f"#### What the PR changed (merge-base..PR_HEAD):\n```diff\n{fc['pr_file_diff']}\n```\n"
                f"#### What `{base_branch}` changed (merge-base..{base_branch}):\n```diff\n{fc['base_file_diff']}\n```\n"
                f"#### Current Conflict-Marked File Content (`HEAD` = PR branch, `{base_sha[:7]}` = `{base_branch}`):\n"
                f"```\n{fc['conflict_marked_content']}\n```"
            )

        prompt = (
            f"You are a Principal Apache Seata-Go Maintainer resolving a git merge conflict on `{repo_full_name}` PR #{pr_number}.\n"
            f"PR Title: {pr_title}\n"
            f"PR Description (Author's Intent):\n{pr_body[:3000]}\n\n"
            f"PR Commits:\n{prep['pr_commits'] or '(none)'}\n\n"
            f"Recent `{base_branch}` Commits touching conflicted files:\n{prep['base_commits'] or '(none)'}\n\n"
            + "\n\n".join(files_prompt_blocks)
            + "\n\n### STRICT NON-NEGOTIABLE INVARIANTS\n"
            "1. **Preserve PR Intent**: Every functional goal of this PR MUST remain intact.\n"
            f"2. **Never Drop `{base_branch}` Changes**: Every bugfix, refactor, import, or invariant landed on `{base_branch}` MUST be preserved unless explicitly superseded by the PR's stated purpose.\n"
            "3. **Go 1.20 & Seata-Go Compliance**: No Go 1.21+ stdlib packages (`slices`, `maps`, `min`/`max` builtins); preserve Apache-2.0 headers; remove ALL `<<<<<<<`, `=======`, `>>>>>>>` markers.\n"
            "4. Return ONLY a single JSON code block with this exact schema:\n"
            "```json\n"
            '{\n'
            '  "summary_markdown": "中文 Markdown：清晰说明 1) PR 的核心修改意图 2) 主分支为何产生冲突 3) 逐文件消解策略（如何同时保留主干改动与 PR 意图）",\n'
            '  "files": [\n'
            '    {\n'
            '      "path": "exact/file/path.go",\n'
            '      "reason": "该文件冲突原因与保留策略（中文）",\n'
            '      "resolved_content": "该文件完整且无冲突标记的最终内容"\n'
            '    }\n'
            '  ]\n'
            '}\n'
            "```\n"
        )

        ai_resp = await llm.ainvoke(prompt)
        raw_text = str(ai_resp.content).strip()
        m = _JSON_BLOCK_RE.search(raw_text)
        json_str = m.group(1) if m else raw_text
        parsed = json.loads(json_str)

        resolved_files = parsed.get("files") or []
        summary_md = str(parsed.get("summary_markdown") or "").strip()
        per_file_notes: list[str] = []

        for rf in resolved_files:
            if not isinstance(rf, dict):
                continue
            rel = str(rf.get("path") or "").lstrip("./")
            content = rf.get("resolved_content")
            if rel not in conflicted_files or not isinstance(content, str):
                continue
            if _CONFLICT_MARKER_RE.search(content):
                raise RuntimeError(f"AI 返回的 `{rel}` 中仍残留冲突标记，已拒绝生成草案。")
            target_file = worktree_dir / rel
            target_file.write_text(content, encoding="utf-8")
            reason = str(rf.get("reason") or "").strip()
            if reason:
                per_file_notes.append(f"- **`{rel}`**：{reason}")

        # Verify in sandbox (0 conflict markers + Go 1.20 gofmt/build/vet)
        verif_status, verif_log = await asyncio.to_thread(
            _verify_resolved_worktree_in_sandbox, worktree_dir, conflicted_files
        )

        # Stage resolved files and compute unified diff against PR HEAD (for DiffView preview + `git apply`)
        for rel in conflicted_files:
            await asyncio.to_thread(_run_git, ["add", rel], cwd=worktree_dir, check=False)

        # Diff between PR HEAD and resolved merge working tree (shows exact changes to apply on PR branch)
        diff_proc = await asyncio.to_thread(
            _run_git,
            ["diff", "--cached", head_sha, "--", *conflicted_files],
            cwd=worktree_dir,
            check=False,
        )
        patch_text = diff_proc.stdout.strip() + "\n" if diff_proc.stdout.strip() else ""

        # Also validate `git apply --check` on a clean copy of PR head!
        if patch_text:
            check_wt = tmp_root / "check_repo"
            await asyncio.to_thread(
                _run_git,
                ["worktree", "add", "--detach", str(check_wt), head_sha],
                cwd=mirror,
            )
            try:
                patch_file = tmp_root / "resolution.patch"
                patch_file.write_text(patch_text, encoding="utf-8")
                chk = await asyncio.to_thread(
                    _run_git,
                    ["apply", "--check", str(patch_file)],
                    cwd=check_wt,
                    check=False,
                )
                if chk.returncode == 0:
                    verif_log = f"✓ git apply --check passed against PR HEAD ({head_sha[:7]})\n" + verif_log
                else:
                    verif_log = f"⚠ git apply --check note: {chk.stderr.strip()[:300]}\n" + verif_log
            finally:
                await asyncio.to_thread(
                    _run_git,
                    ["worktree", "remove", "--force", str(check_wt)],
                    cwd=mirror,
                    check=False,
                )

        guide_parts = [
            f"> **冲突消解草案**（由 `{model_spec}` 基于最新 `{base_branch}@{base_sha[:7]}` 与 PR `@{head_sha[:7]}` 语义生成，**尚未提交到 GitHub**）",
        ]
        if summary_md:
            guide_parts.append(summary_md)
        if per_file_notes:
            guide_parts.append("### 逐文件消解策略\n" + "\n".join(per_file_notes))

        return SemanticConflictDraftResult(
            base_sha=base_sha,
            head_sha=head_sha,
            conflicted_files=conflicted_files,
            git_apply_patch=patch_text,
            resolution_guide_markdown="\n\n".join(guide_parts),
            verification_status=verif_status,
            verification_log=verif_log,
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
) -> str:
    """Human-confirmed push of a reviewed conflict-resolution merge commit strictly onto the PR's head branch (NEVER a protected base branch)."""
    if not head_repo_full_name or not head_branch:
        raise RuntimeError("PR 源分支仓库信息缺失，请先刷新 PR 后重试。")
    if head_repo_full_name.lower() == base_repo_full_name.lower():
        assert_git_push_allowed(head_branch)
        if head_branch == base_branch:
            raise RuntimeError("安全护栏：禁止向目标主分支直接推送。")
    if not actor_access_token or actor_access_token.startswith("gho_demo_"):
        raise RuntimeError("需要本人真实的 GitHub Classic PAT 才能推送消解提交至 PR 分支。")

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
        )
        mirror = prep["mirror"]
        if head_sha and prep["head_sha"] != head_sha:
            raise RuntimeError(
                f"PR 分支已有新提交（草案基于 {head_sha[:7]}，当前远端为 {prep['head_sha'][:7]}），"
                "请先重新生成消解草案并审阅后再推送。"
            )

        # Reset conflicted files to PR HEAD (`ours`) then apply the reviewed `git_apply_patch` cleanly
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
                f"应用已审阅补丁失败：{apply_proc.stderr.strip()[:400]}"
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

        # Push strictly to PR head branch on `head_repo_full_name` using actor's OWN PAT (never logged!)
        push_url = f"https://x-access-token:{actor_access_token}@github.com/{head_repo_full_name}.git"
        push_proc = await asyncio.to_thread(
            _run_git,
            ["push", push_url, f"HEAD:refs/heads/{head_branch}"],
            cwd=worktree_dir,
            check=False,
            timeout=60,
        )
        if push_proc.returncode != 0:
            sanitized_err = push_proc.stderr.replace(actor_access_token, "***")
            raise RuntimeError(
                f"推送到 {head_repo_full_name}:{head_branch} 失败：{sanitized_err.strip()[:400]}"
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
