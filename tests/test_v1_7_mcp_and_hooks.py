"""DeepReviewer v1.7 M3 tests: Dual-Mode MCP Server (`deepreviewer mcp`) and Non-Destructive Git Hooks."""

from __future__ import annotations

import stat
import subprocess
from pathlib import Path

import httpx
import pytest
import respx
from reviewer_core.cli.git_hooks import (
    MARKER_END,
    MARKER_START,
    install_git_hook,
    uninstall_git_hook,
)
from reviewer_core.cli.main import main as cli_main
from reviewer_core.cli.mcp_server import (
    RemoteDeepReviewerClient,
    build_mcp_server,
    execute_local_changes_review,
    read_local_repo_rules,
)


def _init_temp_git_repo(repo_dir: Path) -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test Dev"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo_dir, check=True)
    (repo_dir / "AGENTS.md").write_text(
        "# Repo Rules\n- Never commit raw API keys.\n- Keep functions concise.\n",
        encoding="utf-8",
    )
    dr_dir = repo_dir / ".deepreviewer"
    dr_dir.mkdir()
    (dr_dir / "pack.yaml").write_text(
        "id: demo-app\nname: Demo App Pack\ndescription: Custom repo rules\n",
        encoding="utf-8",
    )
    (dr_dir / "rubric.md").write_text("## Rubric\n- Check error handling.\n", encoding="utf-8")
    (repo_dir / "app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo_dir, check=True, capture_output=True)
    return repo_dir


@pytest.mark.asyncio
async def test_mcp_server_registers_all_6_safe_tools_and_no_merge_or_publish(tmp_path: Path) -> None:
    repo = _init_temp_git_repo(tmp_path / "repo")
    server = build_mcp_server(default_repo_path=str(repo))
    tool_names = {t.name for t in await server.list_tools()}
    assert tool_names == {
        "get_repo_rules",
        "review_local_changes",
        "dry_run_checks",
        "doctor_environment",
        "list_remote_prs",
        "get_pr_findings",
        "get_round_verifications",
        "get_verified_patches",
        "get_pr_context_signals",
        "trigger_remote_review",
        "cancel_remote_review",
        "submit_finding_feedback",
    }
    # Zero-Trust invariant: never expose merge / publish / approve tools
    for forbidden in ("merge", "publish", "approve"):
        assert not any(forbidden in name for name in tool_names)


def test_mcp_local_rules_and_local_review_detect_secret_at_zero_cost(tmp_path: Path) -> None:
    repo = _init_temp_git_repo(tmp_path / "repo")
    rules = read_local_repo_rules(repo)
    assert rules["ok"] is True
    assert rules["has_deepreviewer_dir"] is True
    assert rules["pack"]["id"] == "demo-app"
    assert "Never commit raw API keys" in rules["repo_instructions"]
    assert "Check error handling" in rules["rubric_markdown"]

    # Stage a file with an intentional GitHub PAT-shaped secret to verify $0 deterministic detection
    fake_secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    (repo / "config.py").write_text(f'TOKEN = "{fake_secret}"\n', encoding="utf-8")
    subprocess.run(["git", "add", "config.py"], cwd=repo, check=True)

    review = execute_local_changes_review(repo, staged=True, no_llm=True)
    assert review["ok"] is True
    assert review["used_llm"] is False
    assert "config.py" in review["changed_files"]
    assert any(f["severity"] == "P0" for f in review["findings"])
    assert review["blocking_exit_code"] == 1


@pytest.mark.asyncio
async def test_mcp_remote_client_uses_drv_bearer_token_across_all_4_remote_ops() -> None:
    base = "https://review.example.com"
    tok = "drv_test_secret_123456"

    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"{base}/api/prs").mock(
            return_value=httpx.Response(
                200,
                json={
                    "prs": [
                        {
                            "id": "pr-1",
                            "repo_full_name": "acme/core",
                            "pr_number": 42,
                            "title": "feat: add cache",
                            "author_login": "alice",
                            "state": "open",
                            "draft": False,
                            "ci_status": "success",
                            "has_conflict": False,
                            "latest_verdict": "NEEDS_AUTHOR_CHANGES",
                            "open_p0_count": 1,
                            "open_p1_count": 0,
                            "html_url": "https://github.com/acme/core/pull/42",
                        }
                    ]
                },
            )
        )
        mock.get(f"{base}/api/prs/pr-1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "pr": {
                        "id": "pr-1",
                        "repo_full_name": "acme/core",
                        "pr_number": 42,
                        "title": "feat: add cache",
                        "head_branch": "feat/cache",
                        "base_branch": "main",
                        "html_url": "https://github.com/acme/core/pull/42",
                    },
                    "active_review": {
                        "id": "run-1",
                        "merge_verdict": "NEEDS_AUTHOR_CHANGES",
                        "findings": [
                            {
                                "id": "f-1",
                                "rule_id": "SEC-001",
                                "severity": "P0",
                                "category": "security",
                                "file_path": "cache.py",
                                "line_start": 12,
                                "line_end": 14,
                                "title": "Unbounded cache key",
                                "description": "Limit key length",
                                "suggested_fix": "key = key[:128]",
                                "resolution_status": "OPEN",
                            },
                            {
                                "id": "f-2",
                                "rule_id": "STYLE-001",
                                "severity": "P2",
                                "category": "style",
                                "file_path": "cache.py",
                                "line_start": 30,
                                "line_end": 30,
                                "title": "Already handled",
                                "description": "ok",
                                "suggested_fix": "",
                                "resolution_status": "ADDRESSED",
                            },
                        ],
                    },
                },
            )
        )
        mock.post(f"{base}/api/prs/pr-1/review", params={"run_async": "true"}).mock(
            return_value=httpx.Response(
                200,
                json={"active_review": {"id": "run-2", "status": "RUNNING"}},
            )
        )
        mock.post(f"{base}/api/prs/pr-1/findings/f-1/resolve").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )

        client = RemoteDeepReviewerClient(base, tok)
        listed = await client.list_prs(repo_full_name="acme/core")
        assert listed["count"] == 1
        assert listed["prs"][0]["pr_number"] == 42

        findings = await client.get_pr_findings("pr-1", only_unresolved=True)
        assert findings["count"] == 1
        assert findings["findings"][0]["id"] == "f-1"
        assert findings["findings"][0]["suggested_fix"] == "key = key[:128]"

        trig = await client.trigger_review("pr-1")
        assert trig["review_run_id"] == "run-2"

        fb = await client.submit_finding_feedback(
            "pr-1", "f-1", resolution_status="ADDRESSED", note="Fixed in commit abc"
        )
        assert fb["ok"] is True

        # Verify every single request carried the exact Bearer drv_... header
        for call in mock.calls:
            assert call.request.headers["Authorization"] == f"Bearer {tok}"


def test_git_hooks_install_preserve_existing_idempotent_and_uninstall(tmp_path: Path) -> None:
    repo = _init_temp_git_repo(tmp_path / "hook-repo")
    hook_file = repo / ".git" / "hooks" / "pre-commit"
    hook_file.write_text("#!/usr/bin/env sh\necho 'custom-husky-hook'\n", encoding="utf-8")

    # 1. Install preserves existing hook content & sets +x
    res1 = install_git_hook(repo, hook_name="pre-commit", fail_on="p0")
    assert res1.action == "installed"
    assert res1.preserved_existing is True
    assert bool(hook_file.stat().st_mode & stat.S_IXUSR)
    body = hook_file.read_text(encoding="utf-8")
    assert "custom-husky-hook" in body
    assert MARKER_START in body and MARKER_END in body
    assert "--staged --no-llm --fail-on p0" in body

    # 2. Re-install updates in place without duplicating markers
    res2 = install_git_hook(repo, hook_name="pre-commit", fail_on="p1", preflight=True)
    assert res2.action == "updated"
    body2 = hook_file.read_text(encoding="utf-8")
    assert body2.count(MARKER_START) == 1
    assert "--fail-on p1 --preflight" in body2
    assert "custom-husky-hook" in body2

    # 3. Uninstall removes ONLY the marker block and keeps existing custom hook intact
    removed = uninstall_git_hook(repo, hook_name="pre-commit")
    assert removed[0].action == "removed"
    assert removed[0].preserved_existing is True
    assert hook_file.exists()
    remaining = hook_file.read_text(encoding="utf-8")
    assert "custom-husky-hook" in remaining
    assert MARKER_START not in remaining

    # 4. Fresh pre-push hook via CLI entrypoint is deleted cleanly on uninstall
    assert cli_main(["install-hooks", "--path", str(repo), "--hook", "pre-push"]) == 0
    pre_push = repo / ".git" / "hooks" / "pre-push"
    assert pre_push.exists()
    assert cli_main(["uninstall-hooks", "--path", str(repo), "--hook", "pre-push"]) == 0
    assert not pre_push.exists()
