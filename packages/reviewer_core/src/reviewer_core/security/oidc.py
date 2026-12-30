"""Enterprise OAuth2 (GitLab) and Generic OIDC SSO cryptographic helpers built on PyJWT + httpx.

Provides:
  - PKCE (S256) verifier/challenge generation
  - Stateless HMAC-signed `dr_oauth_state` cookie encoding/decoding (CSRF + nonce + PKCE binding)
  - OIDC Discovery (`/.well-known/openid-configuration`) respecting `FORGE_CA_BUNDLE`
  - Strict PyJWT JWKS verification (RS256/RS384/RS512/ES256/ES384/ES512; rejects `alg=none`)
  - Deterministic negative 63-bit synthetic `github_id` for non-GitHub SSO users
  - RBAC role resolution from OIDC groups / admin emails / admin logins
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from reviewer_core.forge.github import build_httpx_ssl_verify

OAUTH_STATE_COOKIE_NAME = "dr_oauth_state"
ALLOWED_OIDC_ALGS: tuple[str, ...] = ("RS256", "RS384", "RS512", "ES256", "ES384", "ES512")


def generate_pkce_pair() -> tuple[str, str]:
    """Return `(code_verifier, code_challenge_s256)` per RFC 7636."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def encode_oauth_state_cookie(
    *,
    provider: str,
    state: str,
    code_verifier: str,
    secret_key: str,
    nonce: str = "",
    ttl_seconds: int = 600,
) -> str:
    """Create a short-lived HS256-signed stateless cookie binding `provider`, `state`, `nonce`, and PKCE."""
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "typ": "oauth_state",
        "prv": provider,
        "st": state,
        "cv": code_verifier,
        "nc": nonce,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
    }
    return str(jwt.encode(payload, secret_key, algorithm="HS256"))


def decode_and_verify_oauth_state_cookie(
    cookie_token: str | None,
    *,
    expected_provider: str,
    received_state: str | None,
    secret_key: str,
) -> dict[str, str]:
    """Verify the signed state cookie against the callback `state` parameter and expected provider."""
    if not cookie_token or not received_state:
        raise ValueError("Missing OAuth state cookie or callback state parameter.")
    try:
        payload = jwt.decode(cookie_token, secret_key, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise ValueError(f"Invalid or expired OAuth state cookie: {exc}") from exc

    if payload.get("typ") != "oauth_state" or payload.get("prv") != expected_provider:
        raise ValueError("OAuth state provider mismatch.")
    expected_state = str(payload.get("st") or "")
    if not expected_state or not hmac.compare_digest(expected_state, received_state):
        raise ValueError("OAuth CSRF state mismatch.")
    return {
        "state": expected_state,
        "code_verifier": str(payload.get("cv") or ""),
        "nonce": str(payload.get("nc") or ""),
    }


def synthesize_external_github_id(external_subject: str) -> int:
    """Derive a collision-resistant negative 63-bit integer ID for non-GitHub SSO users.

    Keeps the legacy `users.github_id BIGINT NOT NULL UNIQUE` column strictly disjoint from
    positive GitHub numeric user IDs without destructive schema alterations.
    """
    digest = hashlib.sha256(external_subject.encode("utf-8")).hexdigest()[:15]
    val = int(digest, 16)
    return -(val if val > 0 else 1)


async def fetch_oidc_discovery(
    issuer_url: str,
    *,
    ca_bundle: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Fetch `/.well-known/openid-configuration` from an OIDC issuer."""
    base = issuer_url.strip().rstrip("/")
    url = (
        base
        if base.endswith("/.well-known/openid-configuration")
        else f"{base}/.well-known/openid-configuration"
    )
    async with httpx.AsyncClient(
        verify=build_httpx_ssl_verify(ca_bundle),
        timeout=15.0,
        transport=transport,
    ) as client:
        resp = await client.get(url, headers={"Accept": "application/json"})
        resp.raise_for_status()
        doc = resp.json()
    for required_key in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not doc.get(required_key):
            raise ValueError(f"OIDC discovery document missing required `{required_key}`.")
    return dict(doc)


def _select_jwk_key(jwks: dict[str, Any], header: dict[str, Any]) -> Any:
    keys = list(jwks.get("keys") or [])
    if not keys:
        raise ValueError("OIDC JWKS endpoint returned no keys.")
    kid = header.get("kid")
    candidates = [k for k in keys if kid and k.get("kid") == kid] if kid else keys
    if not candidates:
        candidates = keys
    jwk = candidates[0]
    kty = str(jwk.get("kty") or "").upper()
    if kty == "RSA":
        return RSAAlgorithm.from_jwk(json.dumps(jwk))
    if kty == "EC":
        return ECAlgorithm.from_jwk(json.dumps(jwk))
    raise ValueError(f"Unsupported OIDC JWK key type: {kty}")


def verify_oidc_id_token(
    id_token: str,
    *,
    jwks: dict[str, Any],
    issuer: str,
    audience: str,
    expected_nonce: str | None = None,
) -> dict[str, Any]:
    """Cryptographically verify an OIDC ID token (RS*/ES*, `iss`, `aud`, `exp`, and `nonce`)."""
    header = jwt.get_unverified_header(id_token)
    alg = str(header.get("alg") or "")
    if alg not in ALLOWED_OIDC_ALGS:
        raise ValueError(f"Disallowed OIDC ID token algorithm: {alg or 'none'}")
    pub_key = _select_jwk_key(jwks, header)
    claims: dict[str, Any] = jwt.decode(
        id_token,
        key=pub_key,
        algorithms=[alg],
        audience=audience,
        issuer=issuer,
        options={"verify_exp": True, "verify_iss": True, "verify_aud": True},
    )
    if expected_nonce:
        token_nonce = str(claims.get("nonce") or "")
        if not token_nonce or not hmac.compare_digest(token_nonce, expected_nonce):
            raise ValueError("OIDC ID token nonce mismatch.")
    if not claims.get("sub"):
        raise ValueError("OIDC ID token missing `sub` claim.")
    return claims


def extract_oidc_groups(claims: dict[str, Any], *, groups_claim: str = "groups") -> set[str]:
    """Extract normalized lowercase group names from OIDC ID token / userinfo claims."""
    raw = claims.get(groups_claim)
    if isinstance(raw, list):
        return {str(g).strip().lower() for g in raw if str(g).strip()}
    if isinstance(raw, str):
        return {g.strip().lower() for g in raw.split(",") if g.strip()}
    return set()


def resolve_sso_role(
    *,
    login: str,
    email: str | None,
    groups: set[str],
    admin_logins: set[str],
    admin_emails: set[str],
    admin_groups: set[str],
    maintainer_groups: set[str],
    is_first_admin_bootstrap: bool = False,
) -> str:
    """Resolve platform RBAC role (`admin` | `maintainer` | `contributor`) for SSO login."""
    norm_login = login.strip().lower()
    norm_email = (email or "").strip().lower()
    if (
        norm_login in admin_logins
        or (norm_email and norm_email in admin_emails)
        or bool(groups & admin_groups)
        or is_first_admin_bootstrap
    ):
        return "admin"
    if groups & maintainer_groups:
        return "maintainer"
    return "contributor"
