"""Zero-cost deterministic Secret & Credential Leak Scanner built on Yelp's `detect-secrets` (Apache-2.0).

Scans ONLY added (`+`) diff lines, disables noisy generic high-entropy/keyword detectors,
supplements modern AI provider prefixes (Anthropic, Google), skips test fixtures & allowlisted paths,
and STRICTLY redacts every matched secret so plaintext credentials never enter DB, Trace, or GitHub comments.
"""

from __future__ import annotations

import fnmatch
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from detect_secrets.plugins.aws import AWSKeyDetector
from detect_secrets.plugins.azure_storage_key import AzureStorageKeyDetector
from detect_secrets.plugins.basic_auth import BasicAuthDetector
from detect_secrets.plugins.discord import DiscordBotTokenDetector
from detect_secrets.plugins.github_token import GitHubTokenDetector
from detect_secrets.plugins.gitlab_token import GitLabTokenDetector
from detect_secrets.plugins.jwt import JwtTokenDetector
from detect_secrets.plugins.npm import NpmDetector
from detect_secrets.plugins.openai import OpenAIDetector
from detect_secrets.plugins.private_key import PrivateKeyDetector
from detect_secrets.plugins.pypi_token import PypiTokenDetector
from detect_secrets.plugins.sendgrid import SendGridDetector
from detect_secrets.plugins.slack import SlackDetector
from detect_secrets.plugins.stripe import StripeDetector
from detect_secrets.plugins.telegram_token import TelegramBotTokenDetector
from detect_secrets.plugins.twilio import TwilioKeyDetector

from pack_sdk.seata_norms import StaticFinding

logger = logging.getLogger(__name__)

# Supplemental high-precision modern credential patterns not yet covered by detect-secrets 1.5.0
_SUPPLEMENTAL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Anthropic API Key", re.compile(r"\bsk-ant-(?:api\d{2}-)?[A-Za-z0-9_-]{24,}\b")),
    ("Google API Key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    (
        "GitHub Fine-Grained PAT",
        re.compile(r"\bgithub_pat_[0-9A-Za-z_]{30,}\b"),
    ),
]

_DEFAULT_SKIP_GLOBS: tuple[str, ...] = (
    "*_test.go",
    "test_*.py",
    "*_test.py",
    "*.test.ts",
    "*.test.tsx",
    "*.spec.ts",
    "*.spec.tsx",
    "*.test.js",
    "*.spec.js",
    "*Test.java",
    "*Tests.java",
    "*.example",
    "*.sample",
    "*.template",
    "*.md",
    "*.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "Cargo.lock",
    "go.sum",
)

_SKIP_DIR_SEGMENTS: frozenset[str] = frozenset(
    {"tests", "test", "__tests__", "testdata", "fixtures", "mocks", "examples", "docs"}
)

_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "example",
    "dummy",
    "fake",
    "placeholder",
    "your_api_key",
    "your-api-key",
    "your_token",
    "your-token",
    "changeme",
    "replace_me",
    "replace-me",
    "redacted",
    "xxxx",
    "00000000",
    "12345678",
    "test_secret",
    "test-secret",
    "mock_token",
    "mock-token",
    "gho_demo_",
)

_LOCAL_BASIC_AUTH_RE = re.compile(
    r"://[^/\s:@]+:[^/\s@]+@(?:localhost|127\.0\.0\.1|postgres|mysql|redis|db|example\.com)\b",
    re.IGNORECASE,
)


@lru_cache(maxsize=1)
def _get_structured_detectors() -> tuple[Any, ...]:
    """Instantiate high-signal structured detect-secrets plugins once per process."""
    return (
        AWSKeyDetector(),
        AzureStorageKeyDetector(),
        BasicAuthDetector(),
        DiscordBotTokenDetector(),
        GitHubTokenDetector(),
        GitLabTokenDetector(),
        JwtTokenDetector(),
        NpmDetector(),
        OpenAIDetector(),
        PrivateKeyDetector(),
        PypiTokenDetector(),
        SendGridDetector(),
        SlackDetector(),
        StripeDetector(),
        TelegramBotTokenDetector(),
        TwilioKeyDetector(),
    )


def redact_secret(raw_value: str) -> str:
    """Mask a matched credential cleanly so plaintext secrets never leak into DB, traces, or comments."""
    val = (raw_value or "").strip()
    if not val:
        return "****"
    if "BEGIN " in val and "PRIVATE KEY" in val:
        return "-----BEGIN [REDACTED] PRIVATE KEY-----"
    if len(val) <= 8:
        return "****"
    prefix_len = min(4, max(2, len(val) // 6))
    suffix_len = min(4, max(2, len(val) // 8))
    return f"{val[:prefix_len]}****{val[-suffix_len:]}"


def _is_skipped_path(file_path: str, allowlist_paths: list[str] | None = None) -> bool:
    norm = file_path.strip().lstrip("/")
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm:
        return True
    p = Path(norm)
    parts_lower = {part.lower() for part in p.parts[:-1]}
    if parts_lower & _SKIP_DIR_SEGMENTS:
        return True
    name = p.name
    for pat in _DEFAULT_SKIP_GLOBS:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(norm, pat):
            return True
    for custom in allowlist_paths or []:
        c = custom.strip()
        if c and (fnmatch.fnmatch(norm, c) or fnmatch.fnmatch(name, c)):
            return True
    return False


def _is_placeholder_line(line_text: str, matched_value: str = "") -> bool:
    combined = f"{line_text} {matched_value}".lower()
    if any(marker in combined for marker in _PLACEHOLDER_MARKERS):
        return True
    # Local docker-compose / dev DB URIs like postgresql://postgres:postgres@localhost:5432
    if _LOCAL_BASIC_AUTH_RE.search(line_text):
        return True
    # Ignore obvious comment lines unless they contain a PEM private key header
    stripped = line_text.strip()
    return bool(stripped.startswith(("#", "//", "/*", "*")) and "BEGIN " not in stripped)


def scan_diff_added_lines_for_secrets(
    file_path: str,
    added_lines: list[tuple[int, str]],
    *,
    allowlist_paths: list[str] | None = None,
) -> list[StaticFinding]:
    """Scan added (`+`) unified diff lines for hardcoded secrets/credentials ($0 deterministic P0 audit)."""
    if not added_lines or _is_skipped_path(file_path, allowlist_paths=allowlist_paths):
        return []

    detectors = _get_structured_detectors()
    findings: list[StaticFinding] = []
    seen_line_types: set[tuple[int, str]] = set()

    for line_no, raw_line in added_lines:
        if not raw_line or len(raw_line) > 4096:
            continue

        matched_hits: list[tuple[str, str]] = []

        # 1. Battle-tested detect-secrets structured plugins
        for detector in detectors:
            try:
                secrets = list(detector.analyze_line(file_path, raw_line, line_no))
            except Exception as exc:
                logger.debug("detect-secrets plugin %s skipped line: %s", type(detector).__name__, exc)
                continue
            for sec in secrets:
                sec_type = str(getattr(sec, "type", "") or detector.secret_type)
                sec_val = str(getattr(sec, "secret_value", "") or "")
                if _is_placeholder_line(raw_line, sec_val):
                    continue
                matched_hits.append((sec_type, sec_val))

        # 2. Supplemental modern AI / fine-grained token detectors
        for sup_type, sup_re in _SUPPLEMENTAL_PATTERNS:
            m = sup_re.search(raw_line)
            if m:
                sec_val = m.group(0)
                if _is_placeholder_line(raw_line, sec_val):
                    continue
                matched_hits.append((sup_type, sec_val))

        for sec_type, sec_val in matched_hits:
            dedup_key = (line_no, sec_type.lower())
            if dedup_key in seen_line_types:
                continue
            seen_line_types.add(dedup_key)
            masked = redact_secret(sec_val or raw_line.strip())
            findings.append(
                StaticFinding(
                    rule_id="SEC-SECRET-001",
                    severity="P0",
                    category="security",
                    title=f"Potential hardcoded secret detected ({sec_type})",
                    message=(
                        f"Detected a potential **{sec_type}** (`{masked}`) committed in `{file_path}:{line_no}`.\n\n"
                        "- **Action required**: Immediately remove the credential from source code, load it from "
                        "environment variables or a secret manager, and **rotate/revoke** the exposed credential "
                        "if it has already been pushed to a remote Git branch.\n"
                        "- If this is an intentional non-secret test fixture, add its path glob to "
                        "`.deepreviewer/pack.yaml` → `secret_allowlist_paths`."
                    ),
                    file_path=file_path,
                    line=line_no,
                    evidence=f"detector=detect-secrets:{sec_type} masked={masked}",
                    tags=["security", "secret-leak", "deterministic"],
                )
            )

    return findings
