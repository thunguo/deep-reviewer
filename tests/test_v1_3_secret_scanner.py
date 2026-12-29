"""Tests for DeepReviewer v1.3 M2: $0 deterministic Secret Scanner built on detect-secrets."""

from __future__ import annotations

from pathlib import Path

from reviewer_core.agent.deep_reviewer import run_deterministic_pack_audit

from pack_sdk import (
    PackRegistry,
    redact_secret,
    scan_diff_added_lines_for_secrets,
)


def test_secret_scanner_catches_real_secrets_and_redacts_plaintext() -> None:
    """Real credentials in added lines must trigger P0 SEC-SECRET-001 with zero plaintext echoed."""
    # Construct realistic test tokens dynamically so static repo scanners don't flag test source
    aws_key = "AKIA" + "Z9X8C7V6B5N4M3K2"
    gh_pat = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    ant_key = "sk-ant-api03-" + "AbCdEfGhIjKlMnOpQrStUvWxYz9q8w7e6r5t"
    pem_hdr = "-----BEGIN RSA " + "PRIVATE KEY-----"

    added_lines = [
        (12, f'AWS_ACCESS_KEY_ID = "{aws_key}"'),
        (25, f'GITHUB_TOKEN = "{gh_pat}"'),
        (38, f'ANTHROPIC_KEY = "{ant_key}"'),
        (51, f'KEY = "{pem_hdr}"'),
    ]
    findings = scan_diff_added_lines_for_secrets("src/config/prod.py", added_lines)
    assert len(findings) >= 4
    assert all(f.rule_id == "SEC-SECRET-001" for f in findings)
    assert all(f.severity == "P0" for f in findings)
    assert all(f.category == "security" for f in findings)

    # CRITICAL: Plaintext credentials MUST NEVER appear in title, message, or evidence!
    for f in findings:
        blob = f"{f.title}\n{f.message}\n{f.evidence or ''}"
        assert aws_key not in blob
        assert gh_pat not in blob
        assert ant_key not in blob

    assert redact_secret(gh_pat).startswith("ghp_****")
    assert gh_pat not in redact_secret(gh_pat)


def test_secret_scanner_skips_test_fixtures_placeholders_and_allowlist() -> None:
    """Test files, obvious placeholders, localhost URIs, and pack allowlist paths must not trigger false positives."""
    gh_pat = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    placeholder_aws = "AKIA" + "IOSFODNN7EXAMPLE"

    # 1. Test files & fixtures skipped automatically
    assert scan_diff_added_lines_for_secrets("tests/test_auth.py", [(5, f'tok = "{gh_pat}"')]) == []
    assert scan_diff_added_lines_for_secrets("pkg/auth_test.go", [(5, f'tok := "{gh_pat}"')]) == []
    assert scan_diff_added_lines_for_secrets("src/auth.spec.ts", [(5, f'const tok = "{gh_pat}"')]) == []

    # 2. Placeholder & localhost DB URIs skipped
    assert (
        scan_diff_added_lines_for_secrets(
            "src/app.py",
            [
                (10, f'AWS_KEY = "{placeholder_aws}"'),
                (11, 'DB_URL = "postgresql://deepreviewer:deepreviewer@localhost:5432/db"'),
                (12, 'API_KEY = "your-api-key-placeholder-1234567890"'),
            ],
        )
        == []
    )

    # 3. Custom pack allowlist_paths honored
    assert (
        scan_diff_added_lines_for_secrets(
            "config/dev_seed.py",
            [(8, f'TOKEN = "{gh_pat}"')],
            allowlist_paths=["config/dev_*.py"],
        )
        == []
    )


def test_deterministic_pack_audit_runs_secret_scanner_on_generic_pack() -> None:
    """Even a generic non-Seata repo automatically gets $0 P0 secret leak detection."""
    gh_pat = "ghp_" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4J3i2"
    diff_text = (
        "diff --git a/app/client.py b/app/client.py\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/app/client.py\n"
        "@@ -0,0 +1,3 @@\n"
        "+def make_client():\n"
        f'+    return "{gh_pat}"\n'
        "+    # done\n"
    )
    registry = PackRegistry(Path("/Users/macbook/seata-go-reviewer/packs"))
    generic_pack = registry.resolve_effective_pack("acme/random-python-app")
    items, changed, _ = run_deterministic_pack_audit(
        pack=generic_pack,
        pr_title="feat: add client",
        pr_body="",
        pr_labels=[],
        diff_text=diff_text,
    )
    assert changed == ["app/client.py"]
    sec_items = [it for it in items if it.rule_id == "SEC-SECRET-001"]
    assert len(sec_items) == 1
    assert sec_items[0].severity == "P0"
    assert sec_items[0].line_start == 2
    assert gh_pat not in sec_items[0].body_markdown
