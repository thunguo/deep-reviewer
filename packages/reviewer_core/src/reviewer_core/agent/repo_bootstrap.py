"""AI Auto-Bootstrap workflow (`RepoBootstrapWorkflow`): inspect any repo and synthesize `.deepreviewer/` pack."""

from __future__ import annotations

import io
import json
import logging
import re
import subprocess
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pack_sdk.models import SkillPackManifest

from reviewer_core.agent.model_router import ModelRouterFactory
from reviewer_core.sandbox.toolchain import ToolchainFingerprint, detect_repo_toolchain

logger = logging.getLogger(__name__)

# Hard USD cost cap per repository bootstrap run (per Engineering Spec §4.3)
BOOTSTRAP_MAX_BUDGET_USD = 0.30


@dataclass(slots=True)
class RepoBootstrapResult:
    """Output of `RepoBootstrapWorkflow` ready to save to `RepoSkillProfile` or export as `.deepreviewer.zip`."""

    pack_yaml: str
    rubric_md: str
    skills_json: list[dict[str, Any]] = field(default_factory=list)
    detected_languages: list[str] = field(default_factory=list)
    detected_manifests: list[str] = field(default_factory=list)
    detected_ci_files: list[str] = field(default_factory=list)
    detected_linters: list[str] = field(default_factory=list)
    recommended_sandbox_image: str = "python:3.12-slim"
    source: str = "bootstrapped"
    used_llm: bool = False
    estimated_cost_usd: float = 0.0
    summary: str = ""


def _read_truncated(path: Path, limit: int = 3000) -> str:
    if not path.exists() or not path.is_file():
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore").strip()
        return text[:limit] + ("\n...(truncated)" if len(text) > limit else "")
    except OSError:
        return ""


def _collect_recent_fix_commits(repo_path: Path, *, limit: int = 20) -> list[str]:
    """Read up to 20 recent fix/bug commits from local git repo or bare mirror (read-only)."""
    if not repo_path.exists():
        return []
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(repo_path),
                "log",
                f"-n{limit}",
                "--grep=fix",
                "-i",
                "--pretty=format:%h %s",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        if lines:
            return lines[:limit]
        # Fallback to latest commits if no explicit 'fix' commits found
        proc2 = subprocess.run(
            ["git", "-C", str(repo_path), "log", f"-n{min(limit, 12)}", "--pretty=format:%h %s"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return [ln.strip() for ln in proc2.stdout.splitlines() if ln.strip()][:limit]
    except Exception as exc:
        logger.debug("Git log scan skipped for %s: %s", repo_path, exc)
        return []


def _list_top_level_dirs(repo_path: Path) -> list[str]:
    if not repo_path.exists() or not repo_path.is_dir():
        return []
    return sorted(
        p.name
        for p in repo_path.iterdir()
        if p.is_dir() and not p.name.startswith(".") and p.name not in {"node_modules", "vendor", "target", "dist"}
    )[:25]


def _default_skills_for_fingerprint(
    repo_full_name: str,
    fp: ToolchainFingerprint,
    top_dirs: list[str],
    recent_fixes: list[str],
) -> list[dict[str, Any]]:
    """Build deterministic high-signal starter skills tailored to the repository's detected stack."""
    skills: list[dict[str, Any]] = []
    primary = fp.primary_language

    if "go" in fp.languages:
        skills.append(
            {
                "name": "go-correctness-and-concurrency",
                "description": f"Go error handling, context propagation, goroutine lifecycle, and race-safety checks for {repo_full_name}.",
                "path_triggers": ["**/*.go", "go.mod"],
                "content": (
                    "---\n"
                    "name: go-correctness-and-concurrency\n"
                    f"description: Go correctness, concurrency, and resource-safety audit for {repo_full_name}.\n"
                    "metadata:\n"
                    "  path_triggers:\n"
                    '    - "**/*.go"\n'
                    '    - "go.mod"\n'
                    "---\n\n"
                    "# Go Correctness & Concurrency Checklist\n\n"
                    "- Verify `context.Context` propagation and cancellation in I/O and background goroutines.\n"
                    "- Check mutex/channel locking discipline and avoid unsynchronized map writes.\n"
                    "- Always close `http.Response.Body`, `sql.Rows`, and file descriptors (`defer ...Close()`), checking `rows.Err()`.\n"
                    "- Never silently discard returned errors or wrap errors in ways that break `errors.Is`/`errors.As` callers.\n"
                ),
            }
        )
    if "python" in fp.languages:
        skills.append(
            {
                "name": "python-reliability-and-typing",
                "description": f"Python async safety, typing, exception handling, and dependency hygiene for {repo_full_name}.",
                "path_triggers": ["**/*.py", "pyproject.toml"],
                "content": (
                    "---\n"
                    "name: python-reliability-and-typing\n"
                    f"description: Python reliability, typing, and async safety review for {repo_full_name}.\n"
                    "metadata:\n"
                    "  path_triggers:\n"
                    '    - "**/*.py"\n'
                    '    - "pyproject.toml"\n'
                    "---\n\n"
                    "# Python Reliability & Async Safety Checklist\n\n"
                    "- Avoid blocking I/O inside `async def` handlers; offload CPU/blocking calls via `asyncio.to_thread`.\n"
                    "- Ensure database sessions, HTTP clients, and file handles are closed via context managers.\n"
                    "- Validate external input with Pydantic/explicit schemas; avoid bare `except:` swallowing errors.\n"
                    "- Enforce Ruff/Mypy compatibility and prevent mutable default arguments.\n"
                ),
            }
        )
    if "typescript" in fp.languages or "node" in fp.languages:
        skills.append(
            {
                "name": "typescript-web-safety",
                "description": f"TypeScript strictness, React state/effect safety, and XSS/API contract checks for {repo_full_name}.",
                "path_triggers": ["**/*.ts", "**/*.tsx", "package.json"],
                "content": (
                    "---\n"
                    "name: typescript-web-safety\n"
                    f"description: TypeScript/Node safety, API contract integrity, and UI hygiene for {repo_full_name}.\n"
                    "metadata:\n"
                    "  path_triggers:\n"
                    '    - "**/*.ts"\n'
                    '    - "**/*.tsx"\n'
                    '    - "package.json"\n'
                    "---\n\n"
                    "# TypeScript & Frontend Safety Checklist\n\n"
                    "- Keep strict TypeScript types aligned with backend API responses; avoid unsafe `any` casts.\n"
                    "- Audit `useEffect` dependencies, stale closures, and race conditions in async data fetching.\n"
                    "- Avoid raw HTML injection (`dangerouslySetInnerHTML`) with unsanitized user or external content.\n"
                    "- Ensure graceful error and empty states without crashing client components.\n"
                ),
            }
        )
    if "rust" in fp.languages:
        skills.append(
            {
                "name": "rust-safety-and-lifetimes",
                "description": f"Rust unsafe blocks, panic prevention, and concurrency invariants for {repo_full_name}.",
                "path_triggers": ["**/*.rs", "Cargo.toml"],
                "content": (
                    "---\n"
                    "name: rust-safety-and-lifetimes\n"
                    f"description: Rust panic safety, unsafe audit, and async send bounds for {repo_full_name}.\n"
                    "metadata:\n"
                    "  path_triggers:\n"
                    '    - "**/*.rs"\n'
                    '    - "Cargo.toml"\n'
                    "---\n\n"
                    "# Rust Safety & Concurrency Checklist\n\n"
                    "- Flag `.unwrap()` / `.expect()` on untrusted or runtime-fallible paths; prefer `?` error propagation.\n"
                    "- Audit every `unsafe` block for documented soundness invariants.\n"
                    "- Avoid holding `std::sync::MutexGuard` across `.await` points.\n"
                ),
            }
        )
    if "java" in fp.languages:
        skills.append(
            {
                "name": "java-concurrency-and-resources",
                "description": f"Java null safety, resource management, and concurrency checks for {repo_full_name}.",
                "path_triggers": ["**/*.java", "pom.xml", "build.gradle*"],
                "content": (
                    "---\n"
                    "name: java-concurrency-and-resources\n"
                    f"description: Java resource safety, thread safety, and API compatibility for {repo_full_name}.\n"
                    "metadata:\n"
                    "  path_triggers:\n"
                    '    - "**/*.java"\n'
                    '    - "pom.xml"\n'
                    "---\n\n"
                    "# Java Reliability & Compatibility Checklist\n\n"
                    "- Use try-with-resources for all streams, JDBC connections, and readers.\n"
                    "- Guard shared mutable state and verify thread-pool/executor shutdown semantics.\n"
                    "- Preserve binary & serialization compatibility for public APIs.\n"
                ),
            }
        )

    # Always add a repository-specific CI & governance skill
    ci_note = ", ".join(fp.ci_workflows[:8]) if fp.ci_workflows else "standard build/test checks"
    linter_note = ", ".join(fp.linters[:8]) if fp.linters else "repository linter rules"
    dirs_note = ", ".join(top_dirs[:10]) if top_dirs else "root modules"
    fix_bullets = "\n".join(f"- {c}" for c in recent_fixes[:8]) or "- Keep regression tests paired with bug fixes."
    skills.append(
        {
            "name": "repo-ci-and-regression-guard",
            "description": f"CI parity ({ci_note}), linter compliance, and regression checks for {repo_full_name}.",
            "path_triggers": ["**/*"],
            "content": (
                "---\n"
                "name: repo-ci-and-regression-guard\n"
                f"description: CI workflow parity and regression prevention for {repo_full_name}.\n"
                "metadata:\n"
                "  path_triggers:\n"
                '    - "**/*"\n'
                "---\n\n"
                f"# {repo_full_name} CI & Regression Guard\n\n"
                f"- **Primary Stack**: {primary} ({', '.join(fp.manifests) or 'detected automatically'})\n"
                f"- **Key Directories**: {dirs_note}\n"
                f"- **CI Workflows**: {ci_note}\n"
                f"- **Linters**: {linter_note}\n\n"
                "## Recent Fix Patterns to Watch\n"
                f"{fix_bullets}\n\n"
                "## Review Rules\n"
                "- Require focused unit/integration test coverage for behavioral fixes.\n"
                "- Flag secrets, hardcoded credentials, or unintended config drift.\n"
                "- Verify changes stay compatible with CI workflow gates.\n"
            ),
        }
    )

    return skills[:4]


def _build_pack_yaml(
    repo_full_name: str,
    fp: ToolchainFingerprint,
    recommended_image: str,
    default_branch: str = "main",
) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", repo_full_name.lower()).strip("-") or "custom-repo"
    manifest = {
        "id": slug,
        "name": f"{repo_full_name} DeepReviewer Pack",
        "version": "1.0.0",
        "description": (
            f"Auto-bootstrapped review specification for {repo_full_name} "
            f"(languages: {', '.join(fp.languages) or 'generic'})."
        ),
        "repo_patterns": [repo_full_name],
        "languages": fp.languages or ["generic"],
        "default_base_branch": default_branch,
        "sandbox": {
            "image_tag": recommended_image,
            "primary_toolchain": fp.primary_language,
            "default_timeout_seconds": 300,
        },
        "skills_dir": "skills",
        "rubric_file": "rubric.md",
        "norm_rules": [
            {
                "id": "REPO-NORM-001",
                "name": "WIP Title Blocker",
                "description": "Flag draft/WIP titles or labels before merge.",
                "severity": "P1",
                "rule_type": "wip_title_block",
            }
        ],
    }
    return yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True)


def _build_rubric_md(
    repo_full_name: str,
    fp: ToolchainFingerprint,
    recent_fixes: list[str],
) -> str:
    fixes_section = (
        "\n".join(f"- `{line}`" for line in recent_fixes[:6])
        if recent_fixes
        else "- Prioritize correctness, backwards compatibility, and test coverage."
    )
    return (
        f"# Review Rubric — {repo_full_name}\n\n"
        "## Scoring Dimensions (1-5)\n"
        "1. **Correctness & Edge Cases**: Are boundary conditions, error paths, and concurrency invariants sound?\n"
        "2. **Security & Data Integrity**: Zero credential leaks, injection vectors, or unsafe permission bypasses.\n"
        "3. **Architecture & Maintainability**: Clean boundaries consistent with existing modules.\n"
        f"4. **CI & Toolchain Parity**: Compatible with detected manifests ({', '.join(fp.manifests) or 'repo defaults'}) "
        f"and CI workflows ({', '.join(fp.ci_workflows[:5]) or 'default CI'}).\n"
        "5. **Verification & Tests**: Meaningful tests accompanying behavior changes and bug fixes.\n\n"
        "## Historical Hotspots & Fix Signals\n"
        f"{fixes_section}\n\n"
        "## Signal-to-Noise Discipline\n"
        "- Only emit `P0` for merge-blocking correctness, security, data-loss, or breaking regressions.\n"
        "- Avoid nitpicking formatting already enforced by automated linters.\n"
    )


def build_deepreviewer_zip(
    *,
    pack_yaml: str,
    rubric_md: str,
    skills_json: list[dict[str, Any]],
    checks_yaml: str = "",
) -> bytes:
    """Package a repository's review profile into a `.deepreviewer.zip` archive ready to commit."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(".deepreviewer/pack.yaml", pack_yaml.strip() + "\n")
        zf.writestr(".deepreviewer/rubric.md", rubric_md.strip() + "\n")
        if checks_yaml.strip():
            zf.writestr(".deepreviewer/checks.yaml", checks_yaml.strip() + "\n")
        for idx, item in enumerate(skills_json or []):
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("name") or f"skill-{idx + 1}").strip()
            slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw_name.lower()).strip("-") or f"skill-{idx + 1}"
            content = str(item.get("content") or item.get("markdown") or "").strip()
            if not content.startswith("---"):
                desc = str(item.get("description") or f"Skill for {raw_name}")
                triggers = item.get("path_triggers") or ["**/*"]
                fm = yaml.safe_dump(
                    {"name": raw_name, "description": desc, "metadata": {"path_triggers": triggers}},
                    sort_keys=False,
                    allow_unicode=True,
                ).strip()
                content = f"---\n{fm}\n---\n\n{content or f'# {raw_name}'}"
            zf.writestr(f".deepreviewer/skills/{slug}/SKILL.md", content + "\n")
    return buf.getvalue()


class RepoBootstrapWorkflow:
    """Inspects a repository (read-only) and generates an editable `.deepreviewer/` Skill Pack within <= $0.30."""

    def __init__(self, *, max_budget_usd: float = BOOTSTRAP_MAX_BUDGET_USD) -> None:
        self.max_budget_usd = min(max_budget_usd, BOOTSTRAP_MAX_BUDGET_USD)

    async def run(
        self,
        *,
        repo_full_name: str,
        repo_path: Path | None,
        default_branch: str = "main",
        model_router: ModelRouterFactory | None = None,
        use_live_llm: bool = True,
    ) -> RepoBootstrapResult:
        from reviewer_core.sandbox.toolchain import detect_sandbox_plan

        fp = detect_repo_toolchain(repo_path)
        plan = detect_sandbox_plan(repo_path, repo_sandbox_mode="auto", docker_available=True)
        top_dirs = _list_top_level_dirs(repo_path) if repo_path else []
        recent_fixes = _collect_recent_fix_commits(repo_path, limit=20) if repo_path else []

        pack_yaml = _build_pack_yaml(
            repo_full_name=repo_full_name,
            fp=fp,
            recommended_image=plan.image,
            default_branch=default_branch,
        )
        rubric_md = _build_rubric_md(repo_full_name=repo_full_name, fp=fp, recent_fixes=recent_fixes)
        skills_json = _default_skills_for_fingerprint(
            repo_full_name=repo_full_name,
            fp=fp,
            top_dirs=top_dirs,
            recent_fixes=recent_fixes,
        )

        used_llm = False
        estimated_cost_usd = 0.0

        # Optional 1-shot LLM refinement strictly capped under <= $0.30
        if use_live_llm and model_router is not None and bool(model_router.config.sub2api_api_key):
            try:
                readme_excerpt = _read_truncated(repo_path / "README.md", 2200) if repo_path else ""
                agents_excerpt = _read_truncated(repo_path / "AGENTS.md", 2200) if repo_path else ""
                prompt = (
                    f"You are configuring DeepReviewer (an AI PR review workbench) for `{repo_full_name}`.\n"
                    f"Detected languages: {fp.languages}\n"
                    f"Manifests: {fp.manifests}\n"
                    f"Top directories: {top_dirs}\n"
                    f"CI workflows: {fp.ci_workflows}\n"
                    f"Linters: {fp.linters}\n"
                    f"Recent fix commits:\n" + "\n".join(recent_fixes[:15]) + "\n\n"
                    f"README excerpt:\n{readme_excerpt}\n\n"
                    f"AGENTS.md excerpt:\n{agents_excerpt}\n\n"
                    "Return ONLY valid JSON with keys:\n"
                    '- "rubric_md": concise Markdown review rubric tailored to this repo (<= 450 words)\n'
                    '- "skills": array of 2 to 4 objects, each with {"name": slug, "description": one-line, '
                    '"path_triggers": [globs], "content": markdown body with YAML frontmatter}\n'
                )
                llm = model_router.build_model(
                    "static_auditor",
                    max_tokens=2200,
                )
                response = await llm.ainvoke(prompt)
                raw_text = str(getattr(response, "content", "") or "").strip()
                # Estimate conservative upper bound cost (clamped to <= max_budget_usd)
                usage = getattr(response, "usage_metadata", None) or {}
                in_toks = int(usage.get("input_tokens") or max(len(prompt) // 4, 500))
                out_toks = int(usage.get("output_tokens") or max(len(raw_text) // 4, 300))
                estimated_cost_usd = round(
                    min(self.max_budget_usd, (in_toks * 1.5 + out_toks * 6.0) / 1_000_000),
                    4,
                )

                # Extract JSON block cleanly
                json_match = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
                if json_match:
                    parsed = json.loads(json_match.group(0))
                    if isinstance(parsed, dict):
                        if isinstance(parsed.get("rubric_md"), str) and parsed["rubric_md"].strip():
                            rubric_md = parsed["rubric_md"].strip()
                        if isinstance(parsed.get("skills"), list) and parsed["skills"]:
                            validated_skills: list[dict[str, Any]] = []
                            for sk in parsed["skills"][:4]:
                                if isinstance(sk, dict) and sk.get("name") and sk.get("content"):
                                    validated_skills.append(
                                        {
                                            "name": str(sk["name"]).strip(),
                                            "description": str(sk.get("description") or "").strip()
                                            or f"Domain skill for {repo_full_name}",
                                            "path_triggers": sk.get("path_triggers") or ["**/*"],
                                            "content": str(sk["content"]).strip(),
                                        }
                                    )
                            if validated_skills:
                                skills_json = validated_skills
                        used_llm = True
            except Exception as exc:
                logger.warning("RepoBootstrapWorkflow LLM refinement fell back to deterministic profile: %s", exc)

        # Always validate generated pack.yaml against SkillPackManifest schema
        SkillPackManifest.model_validate(yaml.safe_load(pack_yaml))

        summary = (
            f"Bootstrapped `{repo_full_name}`: stack={fp.primary_language}, "
            f"skills={len(skills_json)}, sandbox={plan.image}, "
            f"mode={'AI+static' if used_llm else 'static-deterministic'} (${estimated_cost_usd:.4f})"
        )
        return RepoBootstrapResult(
            pack_yaml=pack_yaml,
            rubric_md=rubric_md,
            skills_json=skills_json,
            detected_languages=fp.languages or ["generic"],
            detected_manifests=fp.manifests,
            detected_ci_files=fp.ci_workflows,
            detected_linters=fp.linters,
            recommended_sandbox_image=plan.image,
            source="bootstrapped",
            used_llm=used_llm,
            estimated_cost_usd=estimated_cost_usd,
            summary=summary,
        )
