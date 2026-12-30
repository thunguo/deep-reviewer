"""Security primitives: AES-256-GCM token encryption, JWT sessions, and scrypt secret hashing."""

from reviewer_core.security.api_tokens import (
    API_TOKEN_PREFIX,
    DEFAULT_API_TOKEN_SCOPES,
    generate_personal_api_token,
    hash_api_token,
    sanitize_api_token_scopes,
)
from reviewer_core.security.crypto import TokenCipher
from reviewer_core.security.jwt_auth import create_session_token, decode_session_token
from reviewer_core.security.oidc import (
    OAUTH_STATE_COOKIE_NAME,
    decode_and_verify_oauth_state_cookie,
    encode_oauth_state_cookie,
    extract_oidc_groups,
    fetch_oidc_discovery,
    generate_pkce_pair,
    refresh_gitlab_oauth_token_if_needed,
    resolve_sso_role,
    synthesize_external_github_id,
    verify_oidc_id_token,
)
from reviewer_core.security.passwords import generate_setup_token, hash_secret, verify_secret
from reviewer_core.security.url_guard import SSRFBlockedError, validate_outbound_webhook_url

__all__ = [
    "API_TOKEN_PREFIX",
    "DEFAULT_API_TOKEN_SCOPES",
    "OAUTH_STATE_COOKIE_NAME",
    "SSRFBlockedError",
    "TokenCipher",
    "create_session_token",
    "decode_and_verify_oauth_state_cookie",
    "decode_session_token",
    "encode_oauth_state_cookie",
    "extract_oidc_groups",
    "fetch_oidc_discovery",
    "generate_personal_api_token",
    "generate_pkce_pair",
    "generate_setup_token",
    "hash_api_token",
    "hash_secret",
    "refresh_gitlab_oauth_token_if_needed",
    "resolve_sso_role",
    "sanitize_api_token_scopes",
    "synthesize_external_github_id",
    "validate_outbound_webhook_url",
    "verify_oidc_id_token",
    "verify_secret",
]
