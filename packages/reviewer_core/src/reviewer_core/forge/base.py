"""Minimal ForgeProvider Protocol covering all real repository & PR interactions."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from reviewer_core.github_gateway import PullRequestSnapshot


@runtime_checkable
class ForgeProvider(Protocol):
    """Protocol implemented by code hosting forge adapters (GitHub, future GitLab/Gitea)."""

    forge_type: str
    api_base_url: str

    async def get_authenticated_user(self) -> dict[str, Any]: ...

    async def get_repo_permission(self, owner: str, repo: str) -> str: ...

    async def list_open_pulls(
        self, owner: str, repo: str, *, per_page: int = 50
    ) -> list[PullRequestSnapshot]: ...

    async def get_pull_request(
        self, owner: str, repo: str, pr_number: int
    ) -> PullRequestSnapshot: ...

    async def get_pull_diff(self, owner: str, repo: str, pr_number: int) -> str: ...

    async def get_ci_summary(
        self, owner: str, repo: str, head_sha: str
    ) -> dict[str, Any]: ...

    async def publish_review(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        body: str,
        event: str = "COMMENT",
        comments: list[dict[str, Any]] | None = None,
        commit_id: str = "",
    ) -> dict[str, Any]: ...

    async def create_commit_status(
        self,
        owner: str,
        repo: str,
        sha: str,
        *,
        state: str,
        context: str = "deepreviewer/review",
        description: str = "",
        target_url: str = "",
    ) -> dict[str, Any]: ...

    async def aclose(self) -> None: ...
