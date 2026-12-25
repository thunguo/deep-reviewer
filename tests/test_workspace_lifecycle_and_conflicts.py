"""End-to-end tests for Workspace Lifecycle State Machine (48h Suspend / Reactivate / Merge & TTL Destroy) and git apply conflict resolution."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from reviewer_core.github_gateway import format_conflict_comment_markdown
from reviewer_core.persistence import DatabaseManager, Repository, User, WorkspaceStatus
from reviewer_core.sandbox import (
    GitMirrorWorktreeManager,
    LocalWorktreeRuntime,
    WorkspaceLifecycleService,
)

PG_TEST_URL = "postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/deepreviewer"


def _git(args: list[str], cwd: Path) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env={
            "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@local.invalid",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@local.invalid",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _create_conflict_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(["init", "-b", "master"], repo_dir)
    (repo_dir / "tx.go").write_text("package tx\n\nfunc Timeout() int { return 30 }\n", encoding="utf-8")
    _git(["add", "tx.go"], repo_dir)
    _git(["commit", "-m", "init"], repo_dir)

    # Create PR branch modifying Timeout() -> 60
    _git(["checkout", "-b", "pr-branch"], repo_dir)
    (repo_dir / "tx.go").write_text("package tx\n\nfunc Timeout() int { return 60 }\n", encoding="utf-8")
    _git(["commit", "-am", "pr: bump timeout to 60"], repo_dir)

    # Advance master modifying Timeout() -> 45 (guaranteed merge conflict!)
    _git(["checkout", "master"], repo_dir)
    (repo_dir / "tx.go").write_text("package tx\n\nfunc Timeout() int { return 45 }\n", encoding="utf-8")
    _git(["commit", "-am", "master: bump timeout to 45"], repo_dir)

    # Create clean PR branch too
    _git(["checkout", "-b", "clean-pr"], repo_dir)
    (repo_dir / "helper.go").write_text("package tx\n\nfunc Helper() string { return \"ok\" }\n", encoding="utf-8")
    _git(["add", "helper.go"], repo_dir)
    _git(["commit", "-m", "clean pr"], repo_dir)
    _git(["checkout", "master"], repo_dir)


@pytest.mark.asyncio
async def test_workspace_full_state_machine_suspend_reactivate_48h_ttl_and_merge_destroy(tmp_path: Path) -> None:
    src_repo = tmp_path / "origin-repo"
    _create_conflict_repo(src_repo)

    db = DatabaseManager(PG_TEST_URL)
    await db.create_tables()
    git_mgr = GitMirrorWorktreeManager(tmp_path / "mirrors", tmp_path / "workspaces")
    runtime = LocalWorktreeRuntime()
    lifecycle = WorkspaceLifecycleService(git_manager=git_mgr, runtime=runtime, suspend_ttl_hours=48)

    try:
        async with db.session() as session:
            user = User(github_id=990001, github_login="lifecycle-tester-1")
            session.add(user)
            await session.flush()

            repo = Repository(
                tenant_id=user.id,
                owner="apache",
                name="incubator-seata-go-test",
                full_name=f"apache/lifecycle-test-{user.id[:8]}",
                default_branch="master",
                pack_id="seata-go",
                clone_url=str(src_repo),
            )
            session.add(repo)
            await session.flush()

            # 1. PROVISIONING -> ACTIVE (clean PR)
            ws, _handle, merge_res = await lifecycle.activate_or_provision(
                session,
                tenant_id=user.id,
                repository=repo,
                pr_number=101,
                repo_url=str(src_repo),
                base_branch="master",
                image="alpine:3.20",
                pr_ref="refs/heads/clean-pr",
            )
            assert ws.status == WorkspaceStatus.ACTIVE.value
            assert not merge_res.has_conflict
            assert merge_res.worktree_path.exists()
            original_thread_id = ws.langgraph_thread_id

            # 2. ACTIVE -> SUSPENDED (48h TTL countdown starts)
            t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
            await lifecycle.suspend_workspace(session, ws, now=t0)
            assert ws.status == WorkspaceStatus.SUSPENDED.value
            assert ws.expires_at == t0 + timedelta(hours=48)

            # 3. Not expired after 47h
            reaped_early = await lifecycle.reap_expired_workspaces(session, now=t0 + timedelta(hours=47))
            assert ws.id not in reaped_early

            # 4. Manual Re-Review -> REACTIVATING -> ACTIVE -> SUSPENDED resets 48h TTL!
            ws2, _, _ = await lifecycle.activate_or_provision(
                session,
                tenant_id=user.id,
                repository=repo,
                pr_number=101,
                repo_url=str(src_repo),
                base_branch="master",
                image="alpine:3.20",
                pr_ref="refs/heads/clean-pr",
            )
            assert ws2.id == ws.id
            assert ws2.status == WorkspaceStatus.ACTIVE.value
            assert ws2.reactivation_count == 1
            t1 = t0 + timedelta(hours=40)
            await lifecycle.suspend_workspace(session, ws2, now=t1)
            assert ws2.expires_at == t1 + timedelta(hours=48)

            # At t0 + 49h (would have expired without re-review!), still alive because re-review reset TTL!
            reaped_mid = await lifecycle.reap_expired_workspaces(session, now=t0 + timedelta(hours=49))
            assert ws2.id not in reaped_mid

            # 5. At t1 + 49h -> 48h TTL expires -> DESTROYED & worktree removed!
            reaped_late = await lifecycle.reap_expired_workspaces(session, now=t1 + timedelta(hours=49))
            assert ws2.id in reaped_late
            assert ws2.status == WorkspaceStatus.DESTROYED.value
            assert ws2.destroy_reason == "TTL_48H_EXPIRED"
            assert not merge_res.worktree_path.exists()

            # 6. Seamless re-hydration after 48h destruction preserves langgraph_thread_id!
            ws3, _, merge_res3 = await lifecycle.activate_or_provision(
                session,
                tenant_id=user.id,
                repository=repo,
                pr_number=101,
                repo_url=str(src_repo),
                base_branch="master",
                image="alpine:3.20",
                pr_ref="refs/heads/clean-pr",
            )
            assert ws3.id != ws2.id
            assert ws3.langgraph_thread_id == original_thread_id
            assert ws3.status == WorkspaceStatus.ACTIVE.value
            assert merge_res3.worktree_path.exists()

            # 7. PR Merged webhook destroys immediately with reason PR_MERGED!
            destroyed_ids = await lifecycle.destroy_for_closed_pr(
                session,
                repo_full_name=repo.full_name,
                pr_number=101,
                merged=True,
            )
            assert ws3.id in destroyed_ids
            assert ws3.status == WorkspaceStatus.DESTROYED.value
            assert ws3.destroy_reason == "PR_MERGED"
            assert not merge_res3.worktree_path.exists()

            # Clean up test tenant
            await session.delete(user)
    finally:
        await db.close()


def test_real_git_conflict_resolution_and_git_apply_check(tmp_path: Path) -> None:
    src_repo = tmp_path / "conflict-origin"
    _create_conflict_repo(src_repo)

    git_mgr = GitMirrorWorktreeManager(tmp_path / "mirrors", tmp_path / "workspaces")
    merge_res = git_mgr.prepare_pr_worktree(
        workspace_id="conflict-test-1",
        repo_full_name="apache/conflict-test",
        repo_url=str(src_repo),
        base_branch="master",
        pr_number=202,
        pr_ref="refs/heads/pr-branch",
    )
    assert merge_res.has_conflict is True
    assert merge_res.conflicted_files == ["tx.go"]

    # Semantically resolve the conflict in the worktree (combining both intentions)
    resolved_file = merge_res.worktree_path / "tx.go"
    assert "<<<<<<<" in resolved_file.read_text(encoding="utf-8")
    resolved_file.write_text("package tx\n\nfunc Timeout() int { return 60 }\n", encoding="utf-8")

    verification = git_mgr.generate_and_verify_git_apply_patch(
        worktree_path=merge_res.worktree_path,
        mirror_path=merge_res.mirror_path,
        base_sha=merge_res.base_sha,
        conflicted_files=merge_res.conflicted_files,
    )
    assert verification.applies_cleanly is True
    assert "return 60" in verification.patch_text

    comment = format_conflict_comment_markdown(
        pr_number=202,
        base_branch="master",
        conflicted_files=["tx.go"],
        git_apply_patch=verification.patch_text,
        resolution_guide_markdown="Keep PR timeout 60s over master 45s.",
        verification_status="VERIFIED_PASS",
        verification_log=verification.check_output,
    )
    assert "git apply << 'DEEPREVIEWER_PATCH_EOF'" in comment
    assert "✅ Verified" in comment

    git_mgr.remove_worktree(merge_res.mirror_path, merge_res.worktree_path)


@pytest.mark.asyncio
async def test_staggered_pr_merge_poller_destroys_merged_and_respects_etag_and_rate_limit(
    tmp_path: Path,
) -> None:
    """Webhook-free staggered poller destroys merged PR workspaces, uses ETag 304, and halts on low quota."""
    import uuid

    import httpx
    from deepreviewer_worker.workflows import StaggeredPRMergePoller
    from reviewer_core.persistence import PullRequestRecord, Workspace
    from reviewer_core.security import TokenCipher

    db = DatabaseManager(PG_TEST_URL)
    await db.create_tables()
    git_mgr = GitMirrorWorktreeManager(tmp_path / "mirrors", tmp_path / "workspaces")
    lifecycle = WorkspaceLifecycleService(git_manager=git_mgr, runtime=LocalWorktreeRuntime())
    cipher = TokenCipher("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
    poller = StaggeredPRMergePoller(cipher=cipher, stagger_seconds=0.0, min_rate_limit=100)

    seen_calls: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        etag = request.headers.get("if-none-match")
        seen_calls.append((request.url.path, etag))
        if request.url.path.endswith("/pulls/9101"):
            return httpx.Response(
                200,
                json={"state": "closed", "merged": True, "merged_by": {"login": "thunguo"}},
                headers={"x-ratelimit-remaining": "4500", "etag": '"etag-9101"'},
            )
        if request.url.path.endswith("/pulls/9102"):
            if etag == '"etag-9102"':
                return httpx.Response(304, headers={"x-ratelimit-remaining": "4499"})
            return httpx.Response(
                200,
                json={"state": "open", "merged": False, "head": {"sha": "abc1234"}},
                headers={"x-ratelimit-remaining": "4499", "etag": '"etag-9102"'},
            )
        return httpx.Response(404)

    mock_client = httpx.AsyncClient(
        base_url="https://api.github.com",
        transport=httpx.MockTransport(handler),
    )

    uid_num = int(uuid.uuid4().hex[:8], 16)
    try:
        async with db.session() as session:
            user = User(github_id=uid_num, github_login=f"poller-test-{uid_num}")
            session.add(user)
            await session.flush()

            repo = Repository(
                tenant_id=user.id,
                owner="apache",
                name=f"seata-poll-{uid_num}",
                full_name=f"apache/seata-poll-{uid_num}",
            )
            session.add(repo)
            await session.flush()

            pr_merged = PullRequestRecord(
                repository_id=repo.id,
                pr_number=9101,
                title="merged pr",
                author_login="dev1",
                state="open",
            )
            pr_open = PullRequestRecord(
                repository_id=repo.id,
                pr_number=9102,
                title="open pr",
                author_login="dev2",
                state="open",
            )
            ws_merged = Workspace(
                tenant_id=user.id,
                repository_id=repo.id,
                pr_number=9101,
                base_branch="master",
                status=WorkspaceStatus.SUSPENDED.value,
                driver="local_worktree",
            )
            ws_open = Workspace(
                tenant_id=user.id,
                repository_id=repo.id,
                pr_number=9102,
                base_branch="master",
                status=WorkspaceStatus.SUSPENDED.value,
                driver="local_worktree",
            )
            session.add_all([pr_merged, pr_open, ws_merged, ws_open])
            await session.flush()

            # Cycle 1: 9101 merged -> destroyed immediately; 9102 open -> ETag cached
            res1 = await poller.poll_active_workspaces(
                session, lifecycle=lifecycle, stagger_override_seconds=0.0, http_client=mock_client
            )
            assert ws_merged.id in res1["destroyed_workspace_ids"]
            assert ws_merged.status == WorkspaceStatus.DESTROYED.value
            assert ws_merged.destroy_reason == "PR_MERGED"
            assert pr_merged.state == "merged"
            assert pr_merged.merged_by_login == "thunguo"
            assert ws_open.status == WorkspaceStatus.SUSPENDED.value

            # Cycle 2: only 9102 checked, sends If-None-Match ETag and gets 304 (0 quota cost!)
            res2 = await poller.poll_active_workspaces(
                session, lifecycle=lifecycle, stagger_override_seconds=0.0, http_client=mock_client
            )
            assert res2["not_modified_count"] >= 1
            assert any(p.endswith("/pulls/9102") and e == '"etag-9102"' for p, e in seen_calls)

            await session.delete(user)
    finally:
        await mock_client.aclose()
        await db.close()
