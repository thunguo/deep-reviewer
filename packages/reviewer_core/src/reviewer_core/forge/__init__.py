"""Forge provider abstraction layer (GitHub.com + GitHub Enterprise Server in v1.0; ready for GitLab/Gitea in v2)."""

from reviewer_core.forge.base import ForgeProvider
from reviewer_core.forge.github import (
    GitHubForgeProvider,
    build_forge_provider,
    normalize_github_api_base,
)

__all__ = [
    "ForgeProvider",
    "GitHubForgeProvider",
    "build_forge_provider",
    "normalize_github_api_base",
]
