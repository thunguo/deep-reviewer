"""GitHub.com and GitHub Enterprise Server (GHES) ForgeProvider adapter wrapping NoMergeGuardTransport."""

from __future__ import annotations

import ssl
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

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


def derive_forge_web_base(api_base_url: str | None) -> str:
    """Derive web/git host origin (e.g. https://github.com or https://github.corp.com) from an API base URL."""
    norm = normalize_github_api_base(api_base_url)
    if norm == GITHUB_API_BASE or "api.github.com" in norm:
        return "https://github.com"
    if norm.endswith("/api/v3"):
        return norm[: -len("/api/v3")]
    parsed = urlparse(norm)
    return f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else "https://github.com"


def derive_forge_graphql_url(api_base_url: str | None) -> str:
    """Derive GraphQL endpoint (`https://api.github.com/graphql` or `https://ghes.corp.com/api/graphql`)."""
    norm = normalize_github_api_base(api_base_url)
    if norm.endswith("/api/v3"):
        return f"{norm[:-3]}/graphql"
    return f"{norm}/graphql"


def derive_forge_oauth_urls(api_base_url: str | None) -> tuple[str, str]:
    """Derive `(authorize_url, access_token_url)` for GitHub.com or GHES OAuth Apps."""
    web = derive_forge_web_base(api_base_url).rstrip("/")
    return (
        f"{web}/login/oauth/authorize",
        f"{web}/login/oauth/access_token",
    )


def build_httpx_ssl_verify(ca_bundle: str | None) -> ssl.SSLContext | bool:
    """Return an SSLContext loaded with `ca_bundle` when configured, otherwise True."""
    raw = (ca_bundle or "").strip()
    if not raw:
        return True
    p = Path(raw)
    if not p.exists():
        raise FileNotFoundError(f"FORGE_CA_BUNDLE file not found: {raw}")
    return ssl.create_default_context(cafile=str(p))


def is_live_forge_pr_url(
    html_url: str | None,
    *,
    api_base_url: str | None = None,
    forge_type: str | None = None,
) -> bool:
    """Return True if `html_url` points to a real GitHub/GHES PR or GitLab MR (not demo/empty)."""
    url = (html_url or "").strip()
    if not url or not url.startswith(("https://", "http://")):
        return False
    if (forge_type or "").strip().lower() == "gitlab" or "/-/merge_requests/" in url:
        from reviewer_core.forge.gitlab import derive_gitlab_web_base

        gl_base = derive_gitlab_web_base(api_base_url).rstrip("/")
        return url.startswith("https://gitlab.com/") or url.startswith(f"{gl_base}/")
    web_base = derive_forge_web_base(api_base_url).rstrip("/")
    return url.startswith("https://github.com/") or url.startswith(f"{web_base}/")


class GitHubForgeProvider:
    """ForgeProvider adapter backed by NoMergeGuardTransport-enforced GitHubGateway."""

    forge_type: str = "github"

    def __init__(
        self,
        access_token: str,
        *,
        api_base_url: str | None = None,
        ca_bundle: str | None = None,
    ) -> None:
        self.api_base_url = normalize_github_api_base(api_base_url)
        self.ca_bundle = (ca_bundle or "").strip() or None
        self._access_token = access_token
        self._gateway = GitHubGateway(
            access_token, api_base=self.api_base_url, ca_bundle=self.ca_bundle
        )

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
            owner,
            repo,
            access_token=self._access_token,
            api_base=self.api_base_url,
            ca_bundle=self.ca_bundle,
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
    ) -> dict[str, Any]:
        return await self._gateway.create_commit_status(
            owner,
            repo,
            sha,
            state=state,
            context=context,
            description=description,
            target_url=target_url,
        )


def build_forge_provider(
    forge_type: str | None,
    access_token: str,
    *,
    api_base_url: str | None = None,
    ca_bundle: str | None = None,
) -> Any:
    kind = (forge_type or "github").strip().lower()
    if kind == "gitlab":
        from reviewer_core.forge.gitlab import GitLabForgeProvider

        return GitLabForgeProvider(
            access_token, api_base_url=api_base_url, ca_bundle=ca_bundle
        )
    if kind != "github":
        raise ValueError(f"Unsupported forge_type `{kind}` (supported: `github`, `gitlab`)")
    return GitHubForgeProvider(access_token, api_base_url=api_base_url, ca_bundle=ca_bundle)
