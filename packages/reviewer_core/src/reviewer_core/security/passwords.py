"""Zero-dependency password & setup-token hashing using stdlib scrypt + constant-time verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

_SCHEME = "scrypt_v1"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_DKLEN = 32


def generate_setup_token() -> str:
    """Generate a URL-safe one-time setup token for solo instance onboarding."""
    return f"dr_setup_{secrets.token_urlsafe(24)}"


def hash_secret(plaintext: str) -> str:
    """Hash a password or setup token using salted scrypt."""
    if not plaintext:
        raise ValueError("Secret must not be empty")
    salt = os.urandom(16)
    dk = hashlib.scrypt(
        plaintext.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_DKLEN,
    )
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    dk_b64 = base64.urlsafe_b64encode(dk).decode("ascii")
    return f"{_SCHEME}${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${dk_b64}"


def verify_secret(plaintext: str, stored_hash: str | None) -> bool:
    """Constant-time verification against a stored scrypt hash."""
    if not plaintext or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != _SCHEME:
        return False
    try:
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = base64.urlsafe_b64decode(parts[4].encode("ascii"))
        expected = base64.urlsafe_b64decode(parts[5].encode("ascii"))
        actual = hashlib.scrypt(
            plaintext.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)
