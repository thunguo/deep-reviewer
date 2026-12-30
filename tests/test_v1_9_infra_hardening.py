"""DeepReviewer v1.9 M1 tests: Dockerfile.backend ripgrep/scripts closure, entrypoint safe migrate, and CI YAML coverage."""

from __future__ import annotations

from pathlib import Path

from reviewer_core import __version__ as CORE_VERSION

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_v19_version_and_dockerfile_hardening() -> None:
    assert tuple(int(p) for p in CORE_VERSION.split(".")) >= (1, 9, 0)
    dockerfile = (REPO_ROOT / "infra" / "Dockerfile.backend").read_text(encoding="utf-8")
    assert "ripgrep" in dockerfile
    assert "COPY scripts ./scripts" in dockerfile

    entrypoint = (REPO_ROOT / "infra" / "entrypoint-api.sh").read_text(encoding="utf-8")
    assert "deepreviewer db-migrate" in entrypoint
    assert "alembic upgrade head" not in entrypoint

    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "action.yml" in ci_yml
    assert "templates/*.yml" in ci_yml
    assert "sh -n infra/entrypoint-api.sh" in ci_yml
