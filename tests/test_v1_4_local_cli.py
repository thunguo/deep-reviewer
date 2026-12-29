"""Tests for DeepReviewer v1.4 M2: Zero-DB local CLI (`deepreviewer review`), SARIF 2.1.0, --staged/--base, and --fail-on exit codes."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from reviewer_core.cli.main import main as cli_main


def _git(args: list[str], cwd: Path) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env={
            "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@local.invalid",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@local.invalid",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def test_local_cli_staged_secret_fails_p0_and_outputs_valid_sarif(tmp_path: Path) -> None:
    """Staged hardcoded secret triggers exit code 1 under default --fail-on p0 and emits valid redacted SARIF 2.1.0."""
    repo = tmp_path / "sample-app"
    repo.mkdir()
    _git(["init", "-b", "main"], repo)
    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "src" / "client.py").write_text("def connect():\n    return True\n", encoding="utf-8")
    (repo / "tests" / "test_client.py").write_text("def test_connect():\n    assert True\n", encoding="utf-8")
    _git(["add", "."], repo)
    _git(["commit", "-m", "init"], repo)

    # Clean repo -> exit code 0
    clean_json = tmp_path / "clean.json"
    rc_clean = cli_main(
        ["review", "--path", str(repo), "--no-llm", "--format", "json", "--output", str(clean_json)]
    )
    assert rc_clean == 0
    assert json.loads(clean_json.read_text(encoding="utf-8"))["findings"] == []

    # Stage a real-looking GitHub PAT in src/client.py
    leaked_pat = "ghp_" + "M9n8B7v6C5x4Z3a2S1d0F9g8H7j6K5l4Q3w2"
    (repo / "src" / "client.py").write_text(
        f'def connect():\n    token = "{leaked_pat}"\n    return token\n',
        encoding="utf-8",
    )
    _git(["add", "src/client.py"], repo)

    sarif_out = tmp_path / "report.sarif"
    rc_fail = cli_main(
        [
            "review",
            "--path",
            str(repo),
            "--staged",
            "--no-llm",
            "--format",
            "sarif",
            "--output",
            str(sarif_out),
        ]
    )
    assert rc_fail == 1
    raw_sarif = sarif_out.read_text(encoding="utf-8")
    assert leaked_pat not in raw_sarif  # Strictly redacted!

    sarif = json.loads(raw_sarif)
    assert sarif["version"] == "2.1.0"
    run = sarif["runs"][0]
    assert run["tool"]["driver"]["name"] == "DeepReviewer"
    assert len(run["results"]) == 1
    res = run["results"][0]
    assert res["ruleId"] == "SEC-SECRET-001"
    assert res["level"] == "error"
    loc = res["locations"][0]["physicalLocation"]
    assert loc["artifactLocation"]["uri"] == "src/client.py"
    assert loc["region"]["startLine"] == 2

    # Same staged leak with --fail-on none returns exit code 0 and includes companion test map in Markdown
    md_out = tmp_path / "report.md"
    rc_none = cli_main(
        [
            "review",
            "--path",
            str(repo),
            "--staged",
            "--no-llm",
            "--fail-on",
            "none",
            "--format",
            "markdown",
            "--output",
            str(md_out),
        ]
    )
    assert rc_none == 0
    md_text = md_out.read_text(encoding="utf-8")
    assert "SEC-SECRET-001" in md_text
    assert "tests/test_client.py" in md_text
    assert "test_connect" in md_text


def test_local_cli_base_ref_and_trusted_base_config(tmp_path: Path) -> None:
    """`--base main` compares branch commits and blocks untrusted branch `.deepreviewer/` unless `--trust-local-config` is set."""
    repo = tmp_path / "branch-app"
    repo.mkdir()
    _git(["init", "-b", "main"], repo)
    (repo / "app.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    _git(["add", "."], repo)
    _git(["commit", "-m", "base"], repo)

    _git(["checkout", "-b", "feat/x"], repo)
    (repo / ".deepreviewer").mkdir()
    (repo / ".deepreviewer" / "pack.yaml").write_text(
        "id: poisoned\nname: Poisoned\n", encoding="utf-8"
    )
    (repo / "app.py").write_text("def ok():\n    return 2\n", encoding="utf-8")
    _git(["add", "."], repo)
    _git(["commit", "-m", "modify app and config"], repo)

    out_json = tmp_path / "base_report.json"
    rc = cli_main(
        [
            "review",
            "--path",
            str(repo),
            "--base",
            "main",
            "--no-llm",
            "--format",
            "json",
            "--output",
            str(out_json),
        ]
    )
    assert rc == 0
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["pack_id"] == "generic"  # Untrusted branch `.deepreviewer/` ignored!
    assert any(".deepreviewer/pack.yaml" in n for n in data["security_notices"])
