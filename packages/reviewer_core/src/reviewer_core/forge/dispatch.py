"""Unified GitHub / GitLab Forge dispatch helpers for API, Auto-Reviewer, and Worker.

Centralizes `repo.forge_type` branching so PR/MR listing, single-PR full context + CI + diff
fetching, web base derivation, and client instantiation work identically across GitHub.com,
GitHub Enterprise Server, GitLab.com, and self-hosted GitLab.
"""

from __future__ import annotations

import logging
from typing import Any

from reviewer_core.forge.github import (
    derive_forge_web_base,
    normalize_github_api_base,
)
from reviewer_core.forge.gitlab import (
    GitLabForgeProvider,
    derive_gitlab_web_base,
    normalize_gitlab_api_base,
)
from reviewer_core.github_gateway import (
    GitHubGateway,
    PullRequestSnapshot,
    fetch_public_or_authed_open_pulls,
    fetch_pull_request_full_context,
)
from reviewer_core.persistence.models import Repository

logger = logging.getLogger(__name__)


def normalize_forge_type(repo_or_forge_type: Repository | str | None) -> str:
    """Return normalized forge type: `'gitlab'` or `'github'`."""
    raw = (
        getattr(repo_or_forge_type, "forge_type", None)
        if not isinstance(repo_or_forge_type, str)
        else repo_or_forge_type
    )
    return "gitlab" if (raw or "github").strip().lower() == "gitlab" else "github"


def is_gitlab_repo(repo_or_forge_type: Repository | str | None) -> bool:
    return normalize_forge_type(repo_or_forge_type) == "gitlab"


def resolve_repo_api_base(
    repo: Repository,
    *,
    default_github_api_base: str | None = None,
) -> str:
    if is_gitlab_repo(repo):
        return normalize_gitlab_api_base(repo.forge_api_base_url)
    return normalize_github_api_base(repo.forge_api_base_url or default_github_api_base)


def resolve_repo_web_base(
    repo: Repository,
    *,
    default_github_api_base: str | None = None,
) -> str:
    api_base = resolve_repo_api_base(repo, default_github_api_base=default_github_api_base)
    if is_gitlab_repo(repo):
        return derive_gitlab_web_base(api_base)
    return derive_forge_web_base(api_base)


def build_forge_client(
    repo: Repository,
    *,
    access_token: str | None,
    default_github_api_base: str | None = None,
    ca_bundle: str | None = None,
) -> GitHubGateway | GitLabForgeProvider | None:
    """Instantiate the appropriate async forge client for `repo`, or None if no valid token."""
    tok = (access_token or "").strip()
    if is_gitlab_repo(repo):
        if not tok:
            return None
        return GitLabForgeProvider(
            tok,
            api_base_url=resolve_repo_api_base(repo),
            ca_bundle=ca_bundle,
        )
    if not tok or tok.startswith("gho_demo_"):
        return None
    return GitHubGateway(
        tok,
        api_base=resolve_repo_api_base(repo, default_github_api_base=default_github_api_base),
        ca_bundle=ca_bundle,
    )


async def fetch_forge_open_pulls(
    repo: Repository,
    *,
    access_token: str | None,
    default_github_api_base: str | None = None,
    ca_bundle: str | None = None,
    per_page: int = 100,
    max_pages: int = 5,
    request_timeout: float = 15.0,
) -> list[PullRequestSnapshot]:
    """Fetch open PRs (GitHub/GHES) or MRs (GitLab) uniformly."""
    if is_gitlab_repo(repo):
        async with GitLabForgeProvider(
            access_token or "",
            api_base_url=resolve_repo_api_base(repo),
            ca_bundle=ca_bundle,
        ) as gl:
            return await gl.list_open_pulls(repo.owner, repo.name, per_page=min(per_page, 100))
    return await fetch_public_or_authed_open_pulls(
        repo.owner,
        repo.name,
        access_token=access_token,
        per_page=per_page,
        max_pages=max_pages,
        request_timeout=request_timeout,
        api_base=resolve_repo_api_base(repo, default_github_api_base=default_github_api_base),
        ca_bundle=ca_bundle,
    )


async def fetch_forge_single_pull(
    repo: Repository,
    pr_number: int,
    *,
    access_token: str | None,
    default_github_api_base: str | None = None,
    ca_bundle: str | None = None,
    request_timeout: float = 15.0,
) -> PullRequestSnapshot:
    """Fetch a single PR/MR snapshot regardless of forge type."""
    if is_gitlab_repo(repo):
        async with GitLabForgeProvider(
            access_token or "",
            api_base_url=resolve_repo_api_base(repo),
            ca_bundle=ca_bundle,
        ) as gl:
            return await gl.get_pull_request(repo.owner, repo.name, pr_number)
    snap, _ci, _tl, _diff = await fetch_pull_request_full_context(
        repo.owner,
        repo.name,
        pr_number,
        access_token=access_token,
        include_diff=False,
        request_timeout=request_timeout,
        api_base=resolve_repo_api_base(repo, default_github_api_base=default_github_api_base),
        ca_bundle=ca_bundle,
    )
    return snap


async def fetch_forge_pull_full_context(
    repo: Repository,
    pr_number: int,
    *,
    access_token: str | None,
    include_diff: bool = True,
    default_github_api_base: str | None = None,
    ca_bundle: str | None = None,
    request_timeout: float = 15.0,
) -> tuple[PullRequestSnapshot, dict[str, Any], dict[str, Any], str]:
    """Fetch `(snapshot, ci_summary, timeline_data, unified_diff)` for GitHub or GitLab."""
    if is_gitlab_repo(repo):
        async with GitLabForgeProvider(
            access_token or "",
            api_base_url=resolve_repo_api_base(repo),
            ca_bundle=ca_bundle,
        ) as gl:
            snap = await gl.get_pull_request(repo.owner, repo.name, pr_number)
            ci_summary: dict[str, Any] = snap.ci_summary_hint or {}
            if snap.head_sha:
                try:
                    ci_summary = await gl.get_ci_summary(repo.owner, repo.name, snap.head_sha)
                except Exception as exc:
                    logger.debug(
                        "GitLab CI summary fetch skipped for %s!%d: %s",
                        repo.full_name,
                        pr_number,
                        exc,
                    )
            diff_text = ""
            if include_diff:
                try:
                    diff_text = await gl.get_pull_diff(repo.owner, repo.name, pr_number)
                except Exception as exc:
                    logger.debug(
                        "GitLab diff fetch skipped for %s!%d: %s",
                        repo.full_name,
                        pr_number,
                        exc,
                    )
            review_threads: list[dict[str, Any]] = []
            try:
                review_threads = await gl.list_merge_request_discussions(
                    repo.owner, repo.name, pr_number
                )
            except Exception as exc:
                logger.debug(
                    "GitLab discussions fetch skipped for %s!%d: %s",
                    repo.full_name,
                    pr_number,
                    exc,
                )
            unresolved_threads_count = sum(
                1 for th in review_threads if not bool(th.get("is_resolved"))
            )
            timeline_data: dict[str, Any] = {
                "merge_gate": {
                    "mergeable": snap.mergeable,
                    "mergeable_state": snap.mergeable_state,
                    "forge_type": "gitlab",
                },
                "reviews": [],
                "comments": [],
                "review_threads": review_threads,
                "unresolved_threads_count": unresolved_threads_count,
            }
            return snap, ci_summary, timeline_data, diff_text

    return await fetch_pull_request_full_context(
        repo.owner,
        repo.name,
        pr_number,
        access_token=access_token,
        include_diff=include_diff,
        request_timeout=request_timeout,
        api_base=resolve_repo_api_base(repo, default_github_api_base=default_github_api_base),
        ca_bundle=ca_bundle,
    )
