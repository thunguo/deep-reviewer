"""Zero-DB repository scaffolding (`deepreviewer init`) and environment diagnostics (`deepreviewer doctor`)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pack_sdk.checks_engine import DEFAULT_CHECKS_YAML_TEMPLATE, parse_checks_yaml
from pack_sdk.models import SkillPackManifest

from reviewer_core import __version__ as DEEPRV_VERSION
from reviewer_core.cli.git_hooks import MARKER_START, resolve_git_hooks_dir
from reviewer_core.sandbox.toolchain import (
    LANGUAGE_SANDBOX_IMAGES,
    ToolchainFingerprint,
    detect_repo_toolchain,
)

DoctorStatus = Literal["pass", "warn", "fail"]

LLM_ENV_KEYS: tuple[str, ...] = (
    "LLM_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENROUTER_API_KEY",
    "SUB2API_API_KEY",
)


@dataclass(slots=True)
class InitScaffoldResult:
    repo_root: Path
    config_dir: Path
    primary_language: str
    languages: list[str]
    sandbox_image: str
    created_files: list[str] = field(default_factory=list)
    skipped_files: list[str] = field(default_factory=list)


@dataclass(slots=True)
class DoctorCheckItem:
    id: str
    status: DoctorStatus
    label: str
    detail: str
    hint: str = ""


@dataclass(slots=True)
class DoctorReport:
    version: str
    repo_path: str
    ok: bool
    checks: list[DoctorCheckItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "repo_path": self.repo_path,
            "ok": self.ok,
            "checks": [asdict(c) for c in self.checks],
        }


def _slugify_pack_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", name.strip().lower()).strip("-")
    return slug[:48] or "repo-pack"


def _build_pack_yaml(repo_name: str, fp: ToolchainFingerprint) -> str:
    pack_id = _slugify_pack_id(repo_name)
    languages = fp.languages or ["generic"]
    sandbox_image = (
        fp.devcontainer_image
        or LANGUAGE_SANDBOX_IMAGES.get(fp.primary_language)
        or LANGUAGE_SANDBOX_IMAGES["generic"]
    )
    payload: dict[str, Any] = {
        "id": pack_id,
        "name": f"{repo_name} Review Pack",
        "version": "1.0.0",
        "description": (
            f"Repository-owned DeepReviewer policy and review rubric for {repo_name} "
            f"({', '.join(languages)})."
        ),
        "languages": languages,
        "default_base_branch": "main",
        "rubric_file": "rubric.md",
        "sandbox": {
            "image": sandbox_image,
        },
        "protected_branches": ["main", "master"],
    }
    return yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)


def _build_checks_yaml(fp: ToolchainFingerprint) -> str:
    """Build a language-tailored `$0` deterministic `.deepreviewer/checks.yaml` starter."""
    lang = fp.primary_language
    if lang == "go":
        return """version: 1
checks:
  - id: no-fmt-println
    type: added_line_regex
    severity: P1
    paths: ["**/*.go"]
    exclude_paths: ["**/*_test.go", "cmd/**"]
    pattern: "\\\\bfmt\\\\.Print(ln|f)?\\\\("
    title: "Avoid raw fmt.Print* debug output in library packages"
    message: "Use the project's structured logger instead of stdout prints."

  - id: block-private-keys
    type: forbidden_files
    severity: P0
    paths: ["**/*.pem", "**/*.key", "**/.env.production"]
    title: "Forbidden secret or private key file committed"
    message: "Never commit private key materials or production environment files."

  - id: pr-size-guard
    type: pr_size_limit
    severity: P2
    max_files: 40
    max_added_lines: 1200
    exclude_paths: ["go.sum", "**/*.pb.go"]
    title: "Large PR exceeds recommended review size"
    message: "Consider splitting large changes into focused, reviewable PRs."
"""
    if lang == "python":
        return """version: 1
checks:
  - id: no-debug-breakpoint
    type: added_line_regex
    severity: P0
    paths: ["**/*.py"]
    exclude_paths: ["tests/**"]
    pattern: "\\\\b(breakpoint|pdb\\\\.set_trace)\\\\("
    title: "Debug breakpoint left in production Python code"
    message: "Remove interactive debugger breakpoints before committing."

  - id: guard-migrations
    type: protected_paths
    severity: P1
    paths: ["**/migrations/**", "**/alembic/versions/**", ".github/workflows/**"]
    title: "High-risk database migration or CI workflow modified"
    message: "Double-check backward compatibility, idempotency, and rollback safety."

  - id: block-private-keys
    type: forbidden_files
    severity: P0
    paths: ["**/*.pem", "**/*.key", "**/.env.production"]
    title: "Forbidden secret or private key file committed"
    message: "Never commit private key materials or production environment files."
"""
    if lang in {"typescript", "node"}:
        return """version: 1
checks:
  - id: no-console-log
    type: added_line_regex
    severity: P1
    paths: ["src/**/*.ts", "src/**/*.tsx", "apps/**/*.ts", "apps/**/*.tsx"]
    exclude_paths: ["**/*.test.ts", "**/*.spec.ts", "**/*.test.tsx"]
    pattern: "\\\\bconsole\\\\.(log|debug)\\\\("
    title: "Avoid raw console.log/debug in production UI or service code"
    message: "Remove temporary console debugging statements or use structured logging."

  - id: block-private-keys
    type: forbidden_files
    severity: P0
    paths: ["**/*.pem", "**/*.key", "**/.env.production"]
    title: "Forbidden secret or private key file committed"
    message: "Never commit private key materials or production environment files."

  - id: pr-size-guard
    type: pr_size_limit
    severity: P2
    max_files: 40
    max_added_lines: 1200
    exclude_paths: ["**/package-lock.json", "**/pnpm-lock.yaml", "**/yarn.lock"]
    title: "Large PR exceeds recommended review size"
    message: "Consider splitting large changes into smaller, focused PRs."
"""
    return DEFAULT_CHECKS_YAML_TEMPLATE


def _build_rubric_md(repo_name: str, fp: ToolchainFingerprint) -> str:
    langs = ", ".join(fp.languages) if fp.languages else "general"
    manifests = ", ".join(fp.manifests) if fp.manifests else "none detected"
    return (
        f"# {repo_name} — DeepReviewer Review Rubric\n\n"
        f"- **Detected languages**: {langs}\n"
        f"- **Detected manifests**: {manifests}\n\n"
        "## Priority Checklist\n\n"
        "1. **Correctness & Edge Cases (P0/P1)**: Verify error handling, nil/null safety, concurrency, and resource cleanup.\n"
        "2. **Security & Secrets (P0)**: Reject hardcoded credentials, unvalidated auth checks, injection vectors, and unsafe defaults.\n"
        "3. **Tests & Backward Compatibility (P1)**: Require unit/integration coverage for behavioral changes and check API/schema compatibility.\n"
        "4. **Maintainability (P2)**: Flag unnecessary complexity, dead code, or silent error swallowing.\n"
    )


def scaffold_repo_config(repo_path: Path, *, force: bool = False) -> InitScaffoldResult:
    """Non-destructively scaffold `.deepreviewer/` (`pack.yaml`, `checks.yaml`, `rubric.md`)."""
    root = repo_path.expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise RuntimeError(f"Repository directory does not exist: {root}")

    fp = detect_repo_toolchain(root)
    repo_name = root.name or "repository"
    cfg_dir = root / ".deepreviewer"
    cfg_dir.mkdir(parents=True, exist_ok=True)

    sandbox_image = (
        fp.devcontainer_image
        or LANGUAGE_SANDBOX_IMAGES.get(fp.primary_language)
        or LANGUAGE_SANDBOX_IMAGES["generic"]
    )
    files: list[tuple[str, str]] = [
        ("pack.yaml", _build_pack_yaml(repo_name, fp)),
        ("checks.yaml", _build_checks_yaml(fp)),
        ("rubric.md", _build_rubric_md(repo_name, fp)),
    ]

    created: list[str] = []
    skipped: list[str] = []
    for filename, content in files:
        target = cfg_dir / filename
        if target.exists() and not force:
            skipped.append(f".deepreviewer/{filename}")
            continue
        target.write_text(content, encoding="utf-8")
        created.append(f".deepreviewer/{filename}")

    return InitScaffoldResult(
        repo_root=root,
        config_dir=cfg_dir,
        primary_language=fp.primary_language,
        languages=fp.languages or ["generic"],
        sandbox_image=sandbox_image,
        created_files=created,
        skipped_files=skipped,
    )


def _run_quick_cmd(args: list[str], *, cwd: Path | None = None, timeout: float = 5.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return proc.returncode, out.splitlines()[0] if out else ""
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)


def run_doctor(
    repo_path: Path,
    *,
    remote_url: str | None = None,
    api_token: str | None = None,
) -> DoctorReport:
    """Run fast local environment, repository policy, and optional remote server diagnostics."""
    root = repo_path.expanduser().resolve()
    checks: list[DoctorCheckItem] = []

    # 1. Python & CLI runtime
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    checks.append(
        DoctorCheckItem(
            id="runtime",
            status="pass",
            label="DeepReviewer CLI & Python",
            detail=f"deepreviewer {DEEPRV_VERSION} on Python {py_ver}",
        )
    )

    # 2. Git binary & repository check
    git_bin = shutil.which("git")
    is_git_repo = False
    if not git_bin:
        checks.append(
            DoctorCheckItem(
                id="git",
                status="fail",
                label="Git CLI",
                detail="git executable not found in PATH",
                hint="Install Git and ensure `git` is available in PATH.",
            )
        )
    else:
        rc, git_ver = _run_quick_cmd(["git", "--version"])
        repo_rc, repo_top = _run_quick_cmd(["git", "rev-parse", "--show-toplevel"], cwd=root)
        is_git_repo = repo_rc == 0 and bool(repo_top)
        if is_git_repo:
            checks.append(
                DoctorCheckItem(
                    id="git",
                    status="pass",
                    label="Git repository",
                    detail=f"{git_ver} · root={repo_top}",
                )
            )
        else:
            checks.append(
                DoctorCheckItem(
                    id="git",
                    status="warn",
                    label="Git repository",
                    detail=f"{git_ver} · {root} is not inside a Git repository",
                    hint="Run inside a Git repository or pass `--path /path/to/repo`.",
                )
            )

    # 3. Ripgrep (optional speedup)
    rg_bin = shutil.which("rg")
    if rg_bin:
        _, rg_ver = _run_quick_cmd(["rg", "--version"])
        checks.append(
            DoctorCheckItem(
                id="ripgrep",
                status="pass",
                label="ripgrep (rg)",
                detail=rg_ver or rg_bin,
            )
        )
    else:
        checks.append(
            DoctorCheckItem(
                id="ripgrep",
                status="warn",
                label="ripgrep (rg)",
                detail="Not installed (optional; accelerates codebase search)",
                hint="Install ripgrep (`brew install ripgrep` or `apt install ripgrep`).",
            )
        )

    # 4. Docker daemon (optional sandbox)
    docker_bin = shutil.which("docker")
    if docker_bin:
        d_rc, d_out = _run_quick_cmd(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=4.0)
        if d_rc == 0 and d_out:
            checks.append(
                DoctorCheckItem(
                    id="docker",
                    status="pass",
                    label="Docker sandbox",
                    detail=f"Docker Engine {d_out} reachable",
                )
            )
        else:
            checks.append(
                DoctorCheckItem(
                    id="docker",
                    status="warn",
                    label="Docker sandbox",
                    detail="docker CLI installed but daemon not reachable (read-only mode still works)",
                    hint="Start Docker Desktop / dockerd to enable isolated sandbox verification.",
                )
            )
    else:
        checks.append(
            DoctorCheckItem(
                id="docker",
                status="warn",
                label="Docker sandbox",
                detail="Not installed (optional; CLI & read-only reviews work without Docker)",
            )
        )

    # 5. `.deepreviewer/` pack.yaml & checks.yaml validation
    cfg_dir = root / ".deepreviewer"
    pack_file = cfg_dir / "pack.yaml"
    checks_file = cfg_dir / "checks.yaml"
    if not cfg_dir.exists():
        checks.append(
            DoctorCheckItem(
                id="repo_config",
                status="warn",
                label="Repository config (.deepreviewer/)",
                detail="No .deepreviewer/ directory found",
                hint="Run `deepreviewer init` to scaffold pack.yaml, checks.yaml, and rubric.md.",
            )
        )
    else:
        config_errors: list[str] = []
        config_parts: list[str] = []
        if pack_file.exists():
            try:
                raw_pack = yaml.safe_load(pack_file.read_text(encoding="utf-8"))
                manifest = SkillPackManifest.model_validate(raw_pack)
                config_parts.append(f"pack={manifest.id}")
            except Exception as exc:
                config_errors.append(f"pack.yaml invalid: {exc}")
        if checks_file.exists():
            try:
                parsed_checks = parse_checks_yaml(checks_file.read_text(encoding="utf-8"))
                config_parts.append(f"checks={len(parsed_checks.checks)} rule(s)")
            except Exception as exc:
                config_errors.append(f"checks.yaml invalid: {exc}")
        if config_errors:
            checks.append(
                DoctorCheckItem(
                    id="repo_config",
                    status="fail",
                    label="Repository config (.deepreviewer/)",
                    detail="; ".join(config_errors),
                    hint="Fix YAML syntax or schema errors in `.deepreviewer/`.",
                )
            )
        else:
            checks.append(
                DoctorCheckItem(
                    id="repo_config",
                    status="pass",
                    label="Repository config (.deepreviewer/)",
                    detail=", ".join(config_parts) if config_parts else "Present",
                )
            )

    # 6. Git hooks status
    if is_git_repo:
        try:
            hooks_dir = resolve_git_hooks_dir(root)
            installed_hooks: list[str] = []
            for hname in ("pre-commit", "pre-push"):
                hp = hooks_dir / hname
                if hp.exists() and MARKER_START in hp.read_text(encoding="utf-8", errors="ignore"):
                    installed_hooks.append(hname)
            if installed_hooks:
                checks.append(
                    DoctorCheckItem(
                        id="git_hooks",
                        status="pass",
                        label="Git hooks",
                        detail=f"Installed: {', '.join(installed_hooks)}",
                    )
                )
            else:
                checks.append(
                    DoctorCheckItem(
                        id="git_hooks",
                        status="warn",
                        label="Git hooks",
                        detail="Not installed",
                        hint="Run `deepreviewer install-hooks` to enable $0 pre-commit policy checks.",
                    )
                )
        except Exception as exc:
            checks.append(
                DoctorCheckItem(
                    id="git_hooks",
                    status="warn",
                    label="Git hooks",
                    detail=f"Could not inspect hooks: {exc}",
                )
            )

    # 7. LLM API key presence (names only — NEVER expose secret values)
    present_keys = [k for k in LLM_ENV_KEYS if (os.getenv(k) or "").strip()]
    if present_keys:
        checks.append(
            DoctorCheckItem(
                id="llm_env",
                status="pass",
                label="LLM API environment",
                detail=f"Configured key env var(s): {', '.join(present_keys)}",
            )
        )
    else:
        checks.append(
            DoctorCheckItem(
                id="llm_env",
                status="warn",
                label="LLM API environment",
                detail="No LLM API key env var detected ($0 --no-llm reviews still work)",
                hint="Set OPENAI_API_KEY / ANTHROPIC_API_KEY / GEMINI_API_KEY / LLM_API_KEY for AI reviews.",
            )
        )

    # 8. Optional remote DeepReviewer server connectivity & token verification
    eff_url = (remote_url or os.getenv("DEEPREVIEWER_URL") or "").strip().rstrip("/")
    eff_token = (api_token or os.getenv("DEEPREVIEWER_API_TOKEN") or "").strip()
    if eff_url:
        try:
            with httpx.Client(base_url=eff_url, timeout=8.0) as client:
                h_resp = client.get("/api/health")
                if h_resp.status_code == 200:
                    h_data = h_resp.json()
                    srv_ver = str(h_data.get("version") or "unknown")
                    db_ok = bool(h_data.get("db_ok", True))
                    checks.append(
                        DoctorCheckItem(
                            id="remote_health",
                            status="pass" if db_ok else "fail",
                            label="Remote DeepReviewer API",
                            detail=f"{eff_url} reachable (v{srv_ver}, db_ok={db_ok})",
                        )
                    )
                else:
                    checks.append(
                        DoctorCheckItem(
                            id="remote_health",
                            status="fail",
                            label="Remote DeepReviewer API",
                            detail=f"{eff_url}/api/health returned HTTP {h_resp.status_code}",
                            hint="Verify DEEPREVIEWER_URL points to a running DeepReviewer API instance.",
                        )
                    )

                if eff_token:
                    me_resp = client.get(
                        "/api/auth/me",
                        headers={"Authorization": f"Bearer {eff_token}"},
                    )
                    if me_resp.status_code == 200:
                        me_data = me_resp.json()
                        login = str(me_data.get("github_login") or "unknown")
                        role = str(me_data.get("role") or "unknown")
                        checks.append(
                            DoctorCheckItem(
                                id="remote_auth",
                                status="pass",
                                label="Remote Personal API Token",
                                detail=f"Authenticated as @{login} (role={role})",
                            )
                        )
                    else:
                        checks.append(
                            DoctorCheckItem(
                                id="remote_auth",
                                status="fail",
                                label="Remote Personal API Token",
                                detail=f"/api/auth/me rejected token with HTTP {me_resp.status_code}",
                                hint="Generate a fresh drv_... token in Settings -> IDE & MCP Access.",
                            )
                        )
        except Exception as exc:
            checks.append(
                DoctorCheckItem(
                    id="remote_health",
                    status="fail",
                    label="Remote DeepReviewer API",
                    detail=f"Failed to reach {eff_url}: {exc}",
                    hint="Check network connectivity and DEEPREVIEWER_URL.",
                )
            )

    overall_ok = all(item.status != "fail" for item in checks)
    return DoctorReport(
        version=DEEPRV_VERSION,
        repo_path=str(root),
        ok=overall_ok,
        checks=checks,
    )


def format_doctor_report(report: DoctorReport, *, as_json: bool = False) -> str:
    if as_json:
        return json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n"

    icon_map: dict[DoctorStatus, str] = {
        "pass": "[PASS]",
        "warn": "[WARN]",
        "fail": "[FAIL]",
    }
    lines = [
        f"DeepReviewer Doctor (v{report.version})",
        f"Target path: {report.repo_path}",
        "",
    ]
    for item in report.checks:
        lines.append(f"  {icon_map[item.status]} {item.label}: {item.detail}")
        if item.hint:
            lines.append(f"         Hint: {item.hint}")
    lines.append("")
    lines.append(
        "Result: READY" if report.ok else "Result: ISSUES FOUND (see [FAIL] items above)"
    )
    return "\n".join(lines) + "\n"
