"""AES-256-GCM envelope encryption for GitHub OAuth tokens and tenant BYOK API keys."""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_VERSION_PREFIX = "v1:"
_NONCE_BYTES = 12


def _derive_32byte_key(raw_key: str) -> bytes:
    """Accept a urlsafe base64 32-byte key or deterministically derive 32 bytes via SHA-256."""
    stripped = raw_key.strip()
    try:
        decoded = base64.urlsafe_b64decode(stripped.encode("ascii"))
        if len(decoded) == 32:
            return decoded
    except (ValueError, UnicodeEncodeError):
        return hashlib.sha256(stripped.encode("utf-8")).digest()
    return hashlib.sha256(stripped.encode("utf-8")).digest()


class TokenCipher:
    """Authenticated AES-256-GCM cipher with per-encryption random 96-bit nonce and optional AAD."""

    def __init__(self, key_material: str) -> None:
        if not key_material:
            raise ValueError("Encryption key material must not be empty")
        self._key = _derive_32byte_key(key_material)
        self._aesgcm = AESGCM(self._key)

    def encrypt(self, plaintext: str, *, associated_data: str | None = None) -> str:
        """Encrypt plaintext into a versioned base64url envelope string."""
        nonce = os.urandom(_NONCE_BYTES)
        aad = associated_data.encode("utf-8") if associated_data else None
        ciphertext = self._aesgcm.encrypt(nonce, plaintext.encode("utf-8"), aad)
        packed = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
        return f"{_VERSION_PREFIX}{packed}"

    def decrypt(self, envelope: str, *, associated_data: str | None = None) -> str:
        """Decrypt a versioned envelope string; fails loudly on tampering or AAD mismatch."""
        if not envelope.startswith(_VERSION_PREFIX):
            raise ValueError("Unsupported ciphertext envelope version")
        raw = base64.urlsafe_b64decode(envelope[len(_VERSION_PREFIX) :].encode("ascii"))
        if len(raw) <= _NONCE_BYTES:
            raise ValueError("Malformed ciphertext envelope")
        nonce, ciphertext = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
        aad = associated_data.encode("utf-8") if associated_data else None
        plaintext = self._aesgcm.decrypt(nonce, ciphertext, aad)
        return plaintext.decode("utf-8")
