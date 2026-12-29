"""Pluggable Git Forge abstraction exports (GitHub.com, GHES, and future GitLab/Gitea providers)."""

from reviewer_core.forge.base import ForgeProvider
from reviewer_core.forge.github import (
    GitHubForgeProvider,
    build_forge_provider,
    build_httpx_ssl_verify,
    derive_forge_graphql_url,
    derive_forge_oauth_urls,
    derive_forge_web_base,
    is_live_forge_pr_url,
    normalize_github_api_base,
)

__all__ = [
    "ForgeProvider",
    "GitHubForgeProvider",
    "build_forge_provider",
    "build_httpx_ssl_verify",
    "derive_forge_graphql_url",
    "derive_forge_oauth_urls",
    "derive_forge_web_base",
    "is_live_forge_pr_url",
    "normalize_github_api_base",
]
