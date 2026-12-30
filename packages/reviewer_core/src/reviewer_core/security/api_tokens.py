"""Personal API Token (`drv_...`) generation and SHA-256 hashing helpers."""

from __future__ import annotations

import hashlib
import secrets

API_TOKEN_PREFIX = "drv_"
DEFAULT_API_TOKEN_SCOPES: tuple[str, ...] = ("read", "review", "triage")
ALLOWED_API_TOKEN_SCOPES: frozenset[str] = frozenset(DEFAULT_API_TOKEN_SCOPES)


def hash_api_token(raw_token: str) -> str:
    """Return hex SHA-256 digest of a raw `drv_...` token."""
    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


def generate_personal_api_token() -> tuple[str, str, str]:
    """Generate `(raw_token, display_prefix, sha256_hash)`.

    The caller MUST show `raw_token` to the user strictly once and NEVER persist it.
    """
    raw_token = f"{API_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    display_prefix = raw_token[:12]
    return raw_token, display_prefix, hash_api_token(raw_token)


def sanitize_api_token_scopes(scopes: list[str] | None) -> list[str]:
    """Filter requested scopes strictly to safe non-forge-write scopes."""
    if not scopes:
        return list(DEFAULT_API_TOKEN_SCOPES)
    cleaned = [s.strip().lower() for s in scopes if s.strip().lower() in ALLOWED_API_TOKEN_SCOPES]
    return cleaned or list(DEFAULT_API_TOKEN_SCOPES)
