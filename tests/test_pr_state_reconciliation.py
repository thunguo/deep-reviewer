"""Tests for GitHub PR merged/closed state reconciliation, PAT preference, and 401 public fallback."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from reviewer_core.agent.auto_reviewer import (
    apply_pr_terminal_state,
    reconcile_closed_or_merged_prs,
)
from reviewer_core.github_gateway import (
    PullRequestSnapshot,
    fetch_public_or_authed_open_pulls,
    fetch_single_pull_state_summary,
)


def _make_snap(
    *,
    number: int,
    state: str,
    merged: bool = False,
    merged_at: str = "",
    merged_by: str = "",
) -> PullRequestSnapshot:
    return PullRequestSnapshot(
        number=number,
        title=f"PR #{number}",
        body="",
        author="contributor1",
        html_url=f"https://github.com/apache/incubator-seata-go/pull/{number}",
        state=state,
        merged=merged,
        draft=False,
        base_branch="master",
        base_sha="base123",
        head_branch="feat",
        head_sha="head123",
        mergeable=None,
        mergeable_state="unknown",
        merged_at=merged_at,
        merged_by=merged_by,
    )


@pytest.mark.asyncio
async def test_apply_pr_terminal_state_marks_merged_and_destroys_workspaces() -> None:
    """PR merged directly on GitHub must update state, merged_by, merged_at, and destroy workspaces."""
    pr = SimpleNamespace(
        repository_id="repo-1",
        pr_number=1284,
        state="open",
        draft=False,
        has_conflict=True,
        auto_review_eligible_reason="auto_new_pr",
        merged_by_login=None,
        merged_at=None,
    )
    ws = SimpleNamespace(id="ws-1", repository_id="repo-1", pr_number=1284, status="SUSPENDED")

    fake_result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [ws]))
    fake_session = SimpleNamespace(execute=AsyncMock(return_value=fake_result))
    fake_lifecycle = SimpleNamespace(destroy_workspace=AsyncMock())

    snap = _make_snap(
        number=1284,
        state="closed",
        merged=True,
        merged_at="2026-12-28T09:27:06Z",
        merged_by="ssshr-66",
    )

    changed = await apply_pr_terminal_state(
        fake_session,
        pr=pr,
        snap=snap,
        repo_full_name="apache/incubator-seata-go",
        lifecycle=fake_lifecycle,
    )

    assert changed is True
    assert pr.state == "merged"
    assert pr.merged_by_login == "ssshr-66"
    assert pr.merged_at == datetime(2026, 12, 28, 9, 27, 6, tzinfo=UTC)
    assert pr.auto_review_eligible_reason is None
    assert pr.has_conflict is False
    fake_lifecycle.destroy_workspace.assert_awaited_once_with(
        fake_session, ws, reason="PR_MERGED", repo_full_name="apache/incubator-seata-go"
    )


@pytest.mark.asyncio
async def test_reconcile_closed_or_merged_prs_updates_missing_open_prs(monkeypatch) -> None:
    """Any locally-open PR missing from GitHub's live open list is fetched and reconciled."""
    repo = SimpleNamespace(
        id="repo-1",
        owner="apache",
        name="incubator-seata-go",
        full_name="apache/incubator-seata-go",
    )
    pr_merged = SimpleNamespace(
        repository_id="repo-1",
        pr_number=1284,
        state="open",
        draft=False,
        has_conflict=False,
        auto_review_eligible_reason="auto_new_pr",
        merged_by_login=None,
        merged_at=None,
    )
    pr_closed = SimpleNamespace(
        repository_id="repo-1",
        pr_number=1285,
        state="open",
        draft=False,
        has_conflict=False,
        auto_review_eligible_reason=None,
        merged_by_login=None,
        merged_at=None,
    )

    missing_res = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [pr_merged, pr_closed]))
    empty_ws_res = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
    fake_session = SimpleNamespace(execute=AsyncMock(side_effect=[missing_res, empty_ws_res, empty_ws_res]))
    fake_lifecycle = SimpleNamespace(destroy_workspace=AsyncMock())

    async def _fake_fetch(owner: str, name: str, pr_number: int, **kwargs):
        if pr_number == 1284:
            return _make_snap(
                number=1284,
                state="closed",
                merged=True,
                merged_at="2026-12-28T09:27:06Z",
                merged_by="ssshr-66",
            )
        return _make_snap(number=1285, state="closed", merged=False)

    monkeypatch.setattr(
        "reviewer_core.agent.auto_reviewer.fetch_single_pull_state_summary", _fake_fetch
    )

    stats = await reconcile_closed_or_merged_prs(
        fake_session,
        repo=repo,
        live_open_numbers={1282, 1280},
        access_token="ghp_test",
        lifecycle=fake_lifecycle,
        sync_complete=True,
    )

    assert stats == {"checked": 2, "merged": 1, "closed": 1}
    assert pr_merged.state == "merged"
    assert pr_merged.merged_by_login == "ssshr-66"
    assert pr_closed.state == "closed"
    assert pr_closed.merged_at is None


@pytest.mark.asyncio
async def test_reconcile_skips_when_sync_incomplete() -> None:
    """When pagination hit the cap, never falsely mark unpaginated open PRs as closed."""
    repo = SimpleNamespace(id="repo-1", owner="apache", name="incubator-seata-go", full_name="apache/incubator-seata-go")
    fake_session = SimpleNamespace(execute=AsyncMock())

    stats = await reconcile_closed_or_merged_prs(
        fake_session,
        repo=repo,
        live_open_numbers={1},
        access_token=None,
        sync_complete=False,
    )

    assert stats == {"checked": 0, "merged": 0, "closed": 0}
    fake_session.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_github_fetch_retries_unauthenticated_on_401() -> None:
    """Expired OAuth tokens returning 401 on public repos must fall back cleanly to unauthenticated REST."""
    sample_pr = {
        "number": 1284,
        "title": "fix(license): restore Go attribution",
        "body": "",
        "user": {"login": "alice"},
        "html_url": "https://github.com/apache/incubator-seata-go/pull/1284",
        "state": "closed",
        "merged": True,
        "merged_at": "2026-12-28T09:27:06Z",
        "merged_by": {"login": "ssshr-66"},
        "draft": False,
        "base": {"ref": "master", "sha": "base1"},
        "head": {"ref": "fix-lic", "sha": "head1"},
        "labels": [],
        "updated_at": "2026-12-28T09:27:06Z",
    }

    with respx.mock(assert_all_called=False) as router:
        router.post("https://api.github.com/graphql").mock(
            return_value=httpx.Response(401, json={"message": "Bad credentials"})
        )

        def _pulls_handler(request: httpx.Request) -> httpx.Response:
            if request.headers.get("Authorization"):
                return httpx.Response(401, json={"message": "Bad credentials"})
            return httpx.Response(200, json=[{**sample_pr, "number": 1299, "state": "open", "merged": False, "merged_at": None}])

        def _single_handler(request: httpx.Request) -> httpx.Response:
            if request.headers.get("Authorization"):
                return httpx.Response(401, json={"message": "Bad credentials"})
            return httpx.Response(200, json=sample_pr)

        router.get("https://api.github.com/repos/apache/incubator-seata-go/pulls").mock(
            side_effect=_pulls_handler
        )
        router.get("https://api.github.com/repos/apache/incubator-seata-go/pulls/1284").mock(
            side_effect=_single_handler
        )

        snaps = await fetch_public_or_authed_open_pulls(
            "apache", "incubator-seata-go", access_token="gho_expired_token"
        )
        assert [s.number for s in snaps] == [1299]

        single = await fetch_single_pull_state_summary(
            "apache", "incubator-seata-go", 1284, access_token="gho_expired_token"
        )
        assert single is not None
        assert single.merged is True
        assert single.merged_by == "ssshr-66"
        assert single.merged_at == "2026-12-28T09:27:06Z"
