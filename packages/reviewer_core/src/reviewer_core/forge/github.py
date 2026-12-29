"""GitHub.com and GitHub Enterprise Server (GHES) ForgeProvider adapter wrapping NoMergeGuardTransport."""

from __future__ import annotations

from typing import Any

from reviewer_core.github_gateway import (
    GitHubGateway,
    PullRequestSnapshot,
    check_user_github_repo_permission,
)
from reviewer_core.github_gateway.client import GITHUB_API_BASE


def normalize_github_api_base(api_base_url: str | None) -> str:
    """Normalize optional GHES base URL (e.g. https://github.corp.com -> https://github.corp.com/api/v3)."""
    raw = (api_base_url or "").strip().rstrip("/")
    if not raw:
        return GITHUB_API_BASE
    if raw == GITHUB_API_BASE or raw.endswith("/api/v3"):
        return raw
    if "api.github.com" in raw:
        return raw
    return f"{raw}/api/v3"


class GitHubForgeProvider:
    """ForgeProvider adapter backed by NoMergeGuardTransport-enforced GitHubGateway."""

    forge_type: str = "github"

    def __init__(self, access_token: str, *, api_base_url: str | None = None) -> None:
        self.api_base_url = normalize_github_api_base(api_base_url)
        self._access_token = access_token
        self._gateway = GitHubGateway(access_token, api_base=self.api_base_url)

    @property
    def gateway(self) -> GitHubGateway:
        return self._gateway

    async def __aenter__(self) -> GitHubForgeProvider:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._gateway.aclose()

    async def get_authenticated_user(self) -> dict[str, Any]:
        return await self._gateway.get_authenticated_user()

    async def get_repo_permission(self, owner: str, repo: str) -> str:
        return await check_user_github_repo_permission(
            owner, repo, access_token=self._access_token, api_base=self.api_base_url
        )

    async def list_open_pulls(
        self, owner: str, repo: str, *, per_page: int = 50
    ) -> list[PullRequestSnapshot]:
        return await self._gateway.list_open_pulls(owner, repo, per_page=per_page)

    async def get_pull_request(
        self, owner: str, repo: str, pr_number: int
    ) -> PullRequestSnapshot:
        return await self._gateway.get_pull_request(owner, repo, pr_number)

    async def get_pull_diff(self, owner: str, repo: str, pr_number: int) -> str:
        return await self._gateway.get_pull_diff(owner, repo, pr_number)

    async def get_ci_summary(
        self, owner: str, repo: str, head_sha: str
    ) -> dict[str, Any]:
        return await self._gateway.get_ci_summary(owner, repo, head_sha)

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
    ) -> dict[str, Any]:
        return await self._gateway.publish_review(
            owner,
            repo,
            pr_number,
            body=body,
            event=event,
            comments=comments,
            commit_id=commit_id,
        )


def build_forge_provider(
    forge_type: str | None,
    access_token: str,
    *,
    api_base_url: str | None = None,
) -> GitHubForgeProvider:
    kind = (forge_type or "github").strip().lower()
    if kind != "github":
        raise ValueError(f"Unsupported forge_type `{kind}` in v1.0 (only `github` is implemented)")
    return GitHubForgeProvider(access_token, api_base_url=api_base_url)
