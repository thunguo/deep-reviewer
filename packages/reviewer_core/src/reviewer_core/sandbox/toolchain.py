"""Three-tier adaptive sandbox toolchain detector (custom/devcontainer -> auto official image -> readonly fallback)."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

logger = logging.getLogger(__name__)

SandboxEffectiveMode = Literal[
    "custom_image",
    "auto_detected",
    "readonly_no_sandbox",
    "local_worktree",
]

# Lightweight official Docker images for Tier 2 auto-detection
LANGUAGE_SANDBOX_IMAGES: dict[str, str] = {
    "go": "golang:1.22-alpine",
    "rust": "rust:1.82-slim",
    "python": "python:3.12-slim",
    "node": "node:22-slim",
    "typescript": "node:22-slim",
    "java": "maven:3.9-eclipse-temurin-21-alpine",
    "generic": "python:3.12-slim",
}

DEFAULT_TIER2_MEM_LIMIT = "1536m"
DEFAULT_TIER2_NANO_CPUS = 1_500_000_000  # 1.5 vCPU
DEFAULT_TIER2_PIDS_LIMIT = 256


@dataclass(slots=True)
class ToolchainFingerprint:
    """Static signals extracted from a repository worktree."""

    primary_language: str = "generic"
    languages: list[str] = field(default_factory=list)
    manifests: list[str] = field(default_factory=list)
    ci_workflows: list[str] = field(default_factory=list)
    linters: list[str] = field(default_factory=list)
    devcontainer_image: str | None = None
    has_dockerfile: bool = False
    instruction_files: list[str] = field(default_factory=list)


@dataclass(slots=True)
class SandboxPlan:
    """Resolved execution plan for a PR sandbox container or read-only fallback."""

    mode: SandboxEffectiveMode
    image: str
    detected_language: str
    reason: str
    mem_limit: str = DEFAULT_TIER2_MEM_LIMIT
    nano_cpus: int = DEFAULT_TIER2_NANO_CPUS
    pids_limit: int = DEFAULT_TIER2_PIDS_LIMIT


def _parse_devcontainer_image(worktree_path: Path) -> str | None:
    """Extract `image` from `.devcontainer/devcontainer.json` (tolerating JSONC comments)."""
    candidates = [
        worktree_path / ".devcontainer" / "devcontainer.json",
        worktree_path / ".devcontainer.json",
    ]
    for path in candidates:
        if not path.exists() or not path.is_file():
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")
            # Strip // and /* */ comments commonly present in devcontainer.json
            cleaned = re.sub(r"/\*.*?\*/", "", raw, flags=re.DOTALL)
            cleaned = re.sub(r"(^|[^:])//.*$", r"\1", cleaned, flags=re.MULTILINE)
            data = json.loads(cleaned)
            if isinstance(data, dict):
                img = str(data.get("image") or "").strip()
                if img:
                    return img
        except Exception as exc:
            logger.debug("Could not parse devcontainer.json %s: %s", path, exc)
    return None


def detect_repo_toolchain(worktree_path: Path | None) -> ToolchainFingerprint:
    """Inspect a repository worktree for language manifests, CI workflows, linters, and devcontainer."""
    fp = ToolchainFingerprint()
    if worktree_path is None or not worktree_path.exists():
        return fp

    checks: list[tuple[str, str]] = [
        ("go.mod", "go"),
        ("Cargo.toml", "rust"),
        ("pyproject.toml", "python"),
        ("requirements.txt", "python"),
        ("setup.py", "python"),
        ("tsconfig.json", "typescript"),
        ("package.json", "node"),
        ("pom.xml", "java"),
        ("build.gradle", "java"),
        ("build.gradle.kts", "java"),
    ]
    for filename, lang in checks:
        if (worktree_path / filename).exists():
            fp.manifests.append(filename)
            if lang not in fp.languages:
                fp.languages.append(lang)

    if fp.languages:
        fp.primary_language = fp.languages[0]

    wf_dir = worktree_path / ".github" / "workflows"
    if wf_dir.is_dir():
        fp.ci_workflows = sorted(
            p.name for p in wf_dir.iterdir() if p.is_file() and p.suffix in {".yml", ".yaml"}
        )[:20]

    linter_candidates = (
        ".golangci.yml",
        ".golangci.yaml",
        "ruff.toml",
        ".flake8",
        "mypy.ini",
        ".eslintrc.json",
        ".eslintrc.js",
        "eslint.config.mjs",
        "eslint.config.js",
        "biome.json",
        "clippy.toml",
        "rustfmt.toml",
        "checkstyle.xml",
    )
    for name in linter_candidates:
        if (worktree_path / name).exists():
            fp.linters.append(name)

    fp.devcontainer_image = _parse_devcontainer_image(worktree_path)
    fp.has_dockerfile = (worktree_path / "Dockerfile").exists()

    for doc in ("AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", ".github/copilot-instructions.md"):
        if (worktree_path / doc).exists():
            fp.instruction_files.append(doc)

    return fp


def detect_sandbox_plan(
    worktree_path: Path | None,
    *,
    repo_sandbox_mode: str = "auto",
    custom_image: str | None = None,
    pack_image: str | None = None,
    docker_available: bool = True,
) -> SandboxPlan:
    """Resolve the 3-tier adaptive sandbox plan for a PR review run.

    Priority:
    - Tier 3 (`readonly_no_sandbox`): explicitly requested OR Docker unavailable.
    - Tier 1 (`custom_image`): repository `default_sandbox_image`, non-generic pack image, or `.devcontainer/devcontainer.json` image.
    - Tier 2 (`auto_detected`): lightweight official language image with memory/CPU/PID resource quotas.
    """
    fp = detect_repo_toolchain(worktree_path)
    normalized_mode = (repo_sandbox_mode or "auto").strip().lower()

    if normalized_mode == "readonly_no_sandbox":
        return SandboxPlan(
            mode="readonly_no_sandbox",
            image="none",
            detected_language=fp.primary_language,
            reason="Repository configured for readonly_no_sandbox static analysis mode.",
        )

    if not docker_available:
        return SandboxPlan(
            mode="readonly_no_sandbox",
            image="none",
            detected_language=fp.primary_language,
            reason="Docker daemon unavailable; downgraded cleanly to readonly_no_sandbox static mode.",
        )

    # Tier 1: Explicit custom image / specialized pack image / devcontainer
    explicit_custom = (custom_image or "").strip()
    if explicit_custom:
        return SandboxPlan(
            mode="custom_image",
            image=explicit_custom,
            detected_language=fp.primary_language,
            reason=f"Using repository custom sandbox image `{explicit_custom}`.",
            mem_limit="2g",
            nano_cpus=2_000_000_000,
            pids_limit=512,
        )

    normalized_pack_img = (pack_image or "").strip()
    is_generic_placeholder = normalized_pack_img in {
        "",
        "deepreviewer/sandbox-generic:latest",
    }
    if normalized_pack_img and not is_generic_placeholder:
        return SandboxPlan(
            mode="custom_image",
            image=normalized_pack_img,
            detected_language=fp.primary_language,
            reason=f"Using pack-declared sandbox image `{normalized_pack_img}`.",
            mem_limit="2g",
            nano_cpus=2_000_000_000,
            pids_limit=512,
        )

    if fp.devcontainer_image:
        return SandboxPlan(
            mode="custom_image",
            image=fp.devcontainer_image,
            detected_language=fp.primary_language,
            reason=f"Using `.devcontainer/devcontainer.json` image `{fp.devcontainer_image}`.",
            mem_limit="2g",
            nano_cpus=2_000_000_000,
            pids_limit=512,
        )

    # Tier 2: Auto-detected lightweight official image with strict quotas
    chosen_image = LANGUAGE_SANDBOX_IMAGES.get(fp.primary_language, "python:3.12-slim")
    return SandboxPlan(
        mode="auto_detected",
        image=chosen_image,
        detected_language=fp.primary_language,
        reason=(
            f"Auto-detected `{fp.primary_language}` stack ({', '.join(fp.manifests) or 'fallback'}); "
            f"using `{chosen_image}` with {DEFAULT_TIER2_MEM_LIMIT} RAM / 1.5 CPU / {DEFAULT_TIER2_PIDS_LIMIT} PIDs quota."
        ),
        mem_limit=DEFAULT_TIER2_MEM_LIMIT,
        nano_cpus=DEFAULT_TIER2_NANO_CPUS,
        pids_limit=DEFAULT_TIER2_PIDS_LIMIT,
    )
