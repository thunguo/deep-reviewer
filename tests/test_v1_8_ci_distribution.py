"""DeepReviewer v1.8 M3 tests: GitHub Action `action.yml`, GitLab CI template, and `--format gitlab-codequality`."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import yaml
from reviewer_core.cli.main import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_github_action_yaml_schema_and_safety() -> None:
    action_path = REPO_ROOT / "action.yml"
    assert action_path.exists()
    data = yaml.safe_load(action_path.read_text(encoding="utf-8"))
    assert data["name"] == "DeepReviewer Code Audit"
    assert data["runs"]["using"] == "composite"
    inputs = data["inputs"]
    assert inputs["mode"]["default"] == "deterministic"
    assert inputs["fail-on"]["default"] == "p0"
    assert inputs["sarif-file"]["default"] == "deepreviewer.sarif"
    assert {"sarif-file", "verdict", "exit-code"} <= set(data["outputs"].keys())
    steps = data["runs"]["steps"]
    assert any("astral-sh/setup-uv" in str(s.get("uses", "")) for s in steps)


def test_gitlab_ci_template_yaml_schema() -> None:
    tpl_path = REPO_ROOT / "templates" / "gitlab-ci-deepreviewer.yml"
    assert tpl_path.exists()
    data = yaml.safe_load(tpl_path.read_text(encoding="utf-8"))
    job = data["deepreviewer_audit"]
    assert job["artifacts"]["reports"]["codequality"] == "gl-code-quality-report.json"
    script_joined = "\n".join(job["script"])
    assert "--format gitlab-codequality" in script_joined
    assert "--no-llm" in script_joined


def test_cli_gitlab_codequality_format_emits_valid_codeclimate_json(tmp_path: Path) -> None:
    repo = tmp_path / "gl-repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    dr = repo / ".deepreviewer"
    dr.mkdir()
    (dr / "checks.yaml").write_text(
        """version: 1
checks:
  - id: no-todo-prod
    type: added_line_regex
    severity: P0
    paths: ["src/**/*.py"]
    pattern: "TODO_BLOCKER"
    title: "Unresolved TODO_BLOCKER marker"
    message: "Resolve blocker TODO before merge."
""",
        encoding="utf-8",
    )
    (repo / "src").mkdir()
    (repo / "src" / "service.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    (repo / "src" / "service.py").write_text(
        "def ok():\n    # TODO_BLOCKER fix payment retry\n    return 1\n", encoding="utf-8"
    )
    out_file = tmp_path / "gl-code-quality-report.json"
    rc = cli_main(
        [
            "review",
            "--local",
            "--path",
            str(repo),
            "--no-llm",
            "--fail-on",
            "p0",
            "--format",
            "gitlab-codequality",
            "--output",
            str(out_file),
        ]
    )
    assert rc == 1
    report = json.loads(out_file.read_text(encoding="utf-8"))
    assert isinstance(report, list) and len(report) >= 1
    entry = next(item for item in report if item["check_name"] == "CHECK-NO-TODO-PROD")
    assert entry["severity"] == "blocker"
    assert entry["location"]["path"] == "src/service.py"
    assert entry["location"]["lines"]["begin"] == 2
    assert len(entry["fingerprint"]) == 64
