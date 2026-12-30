"""Pluggable Git Forge abstraction exports (GitHub.com, GHES, GitLab.com, and Self-Hosted GitLab CE/EE)."""

from reviewer_core.forge.base import ForgeProvider
from reviewer_core.forge.commit_status import (
    COMMIT_STATUS_CONTEXT,
    VALID_COMMIT_STATUS_MODES,
    normalize_commit_status_mode,
    report_commit_status_best_effort,
    resolve_commit_status_from_publish,
    resolve_commit_status_from_review,
)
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
from reviewer_core.forge.gitlab import (
    GITLAB_API_BASE,
    GitLabForgeProvider,
    derive_gitlab_web_base,
    encode_gitlab_project,
    normalize_gitlab_api_base,
)

__all__ = [
    "COMMIT_STATUS_CONTEXT",
    "GITLAB_API_BASE",
    "VALID_COMMIT_STATUS_MODES",
    "ForgeProvider",
    "GitHubForgeProvider",
    "GitLabForgeProvider",
    "build_forge_provider",
    "build_httpx_ssl_verify",
    "derive_forge_graphql_url",
    "derive_forge_oauth_urls",
    "derive_forge_web_base",
    "derive_gitlab_web_base",
    "encode_gitlab_project",
    "is_live_forge_pr_url",
    "normalize_commit_status_mode",
    "normalize_github_api_base",
    "normalize_gitlab_api_base",
    "report_commit_status_best_effort",
    "resolve_commit_status_from_publish",
    "resolve_commit_status_from_review",
]
