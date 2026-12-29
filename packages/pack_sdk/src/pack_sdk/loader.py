"""Skill Pack registry and loader with Agent Skills YAML frontmatter parsing and repo-local discovery."""

from __future__ import annotations

import fnmatch
import hashlib
import logging
import re
import tempfile
from pathlib import Path
from typing import Any, Literal

import yaml

from pack_sdk.models import (
    LoadedSkillPack,
    SidecarProfileSpec,
    SkillEntry,
    SkillPackManifest,
)

logger = logging.getLogger(__name__)

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)

# Candidate repo-level instruction files discovered automatically from target worktrees
REPO_INSTRUCTION_FILES = (
    "AGENTS.md",
    "CLAUDE.md",
    ".github/copilot-instructions.md",
    ".deepreviewer/AGENTS.md",
)


def parse_skill_frontmatter(skill_md_path: Path, skills_root: Path) -> SkillEntry:
    """Parse Agent Skills SKILL.md YAML frontmatter."""
    content = skill_md_path.read_text(encoding="utf-8")
    match = _FRONTMATTER_RE.match(content)
    if not match:
        raise ValueError(f"Skill file missing YAML frontmatter: {skill_md_path}")
    meta: dict[str, Any] = yaml.safe_load(match.group(1)) or {}
    name = str(meta.get("name", "")).strip()
    description = str(meta.get("description", "")).strip()
    if not name or not description:
        raise ValueError(f"Skill frontmatter requires non-empty name and description: {skill_md_path}")
    metadata_block = meta.get("metadata") or {}
    triggers = metadata_block.get("path_triggers") or meta.get("path_triggers") or []
    if isinstance(triggers, str):
        triggers = [triggers]
    return SkillEntry(
        name=name,
        description=description,
        relative_path=skill_md_path.relative_to(skills_root).as_posix(),
        absolute_path=skill_md_path,
        path_triggers=[str(t) for t in triggers],
        license=meta.get("license"),
    )


def discover_repo_instructions(worktree_path: Path | None, *, max_chars: int = 16_000) -> str:
    """Read repository-native agent instructions (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`)."""
    if worktree_path is None or not worktree_path.exists():
        return ""
    sections: list[str] = []
    remaining = max_chars
    for rel in REPO_INSTRUCTION_FILES:
        candidate = worktree_path / rel
        if not candidate.exists() or not candidate.is_file():
            continue
        try:
            text = candidate.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            continue
        if not text:
            continue
        header = f"### Repository Guidelines (`{rel}`)\n"
        budget = remaining - len(header) - 4
        if budget <= 200:
            break
        if len(text) > budget:
            text = text[:budget].rstrip() + "\n...(truncated)"
        sections.append(header + text)
        remaining -= len(header) + len(text) + 4
    return "\n\n".join(sections)


def load_pack_from_dir(
    pack_dir: Path,
    *,
    repo_full_name: str = "",
    source: Literal["repo_config", "bootstrapped", "builtin_pack", "generic"] = "repo_config",
    extra_instructions: str = "",
) -> LoadedSkillPack:
    """Load a Skill Pack from any directory (built-in `packs/<id>` or repo `.deepreviewer/`)."""
    manifest_path = pack_dir / "pack.yaml"
    if manifest_path.exists():
        raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raw = {}
        # Fill sensible defaults for lightweight repo-local `.deepreviewer/pack.yaml`
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", repo_full_name.lower()).strip("-") or pack_dir.name
        raw.setdefault("id", slug)
        raw.setdefault("name", f"{repo_full_name or pack_dir.name} Reviewer Pack")
        raw.setdefault("description", f"Repository-local DeepReviewer configuration for {repo_full_name or pack_dir.name}")
        manifest = SkillPackManifest.model_validate(raw)
    else:
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", repo_full_name.lower()).strip("-") or "repo-local"
        manifest = SkillPackManifest(
            id=slug,
            name=f"{repo_full_name or slug} Local Pack",
            description="Auto-loaded from repository .deepreviewer/ directory.",
            repo_patterns=[repo_full_name] if repo_full_name else [],
        )

    skills_root = pack_dir / manifest.skills_dir
    skills: list[SkillEntry] = []
    if skills_root.exists():
        for skill_md in sorted(skills_root.glob("*/SKILL.md")):
            try:
                skills.append(parse_skill_frontmatter(skill_md, skills_root))
            except ValueError as exc:
                logger.warning("Skipping invalid SKILL.md %s: %s", skill_md, exc)

    rubric_path = pack_dir / manifest.rubric_file
    rubric_text = rubric_path.read_text(encoding="utf-8").strip() if rubric_path.exists() else ""

    profiles: dict[str, SidecarProfileSpec] = {}
    profiles_dir = pack_dir / manifest.sidecar_profiles_dir
    if profiles_dir.exists():
        for profile_file in sorted(profiles_dir.glob("*.yaml")):
            profile_raw = yaml.safe_load(profile_file.read_text(encoding="utf-8"))
            profile = SidecarProfileSpec.model_validate(profile_raw)
            profiles[profile.name] = profile

    return LoadedSkillPack(
        manifest=manifest,
        root_dir=pack_dir,
        skills=skills,
        rubric_text=rubric_text,
        sidecar_profiles=profiles,
        source=source,
        extra_instructions=extra_instructions,
    )


def _materialize_skill_markdown(entry: dict[str, Any]) -> tuple[str, str]:
    """Ensure a stored skill dict renders as valid SKILL.md with YAML frontmatter."""
    raw_name = str(entry.get("name") or "repo-skill").strip()
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw_name.lower()).strip("-") or "repo-skill"
    content = str(entry.get("content") or entry.get("markdown") or "").strip()
    if content and _FRONTMATTER_RE.match(content):
        return slug, content + "\n"

    description = str(entry.get("description") or f"Review guidelines for {raw_name}").strip()
    triggers = entry.get("path_triggers") or []
    if isinstance(triggers, str):
        triggers = [triggers]
    frontmatter = {
        "name": raw_name,
        "description": description,
        "metadata": {"path_triggers": [str(t) for t in triggers]},
    }
    fm_yaml = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).strip()
    body = content or f"# {raw_name}\n\n{description}\n"
    return slug, f"---\n{fm_yaml}\n---\n\n{body}\n"


def load_pack_from_profile_dict(
    *,
    repo_full_name: str,
    pack_yaml: str = "",
    rubric_md: str = "",
    skills_json: list[dict[str, Any]] | None = None,
    cache_dir: Path | None = None,
    extra_instructions: str = "",
) -> LoadedSkillPack:
    """Materialize a DB-stored `RepoSkillProfile` to disk and load it as a `LoadedSkillPack`."""
    digest = hashlib.sha256(
        f"{repo_full_name}|{pack_yaml}|{rubric_md}|{len(skills_json or [])}".encode()
    ).hexdigest()[:12]
    base_dir = cache_dir or (Path(tempfile.gettempdir()) / "deepreviewer_profiles")
    safe_repo = re.sub(r"[^a-zA-Z0-9_.-]+", "_", repo_full_name)
    pack_dir = base_dir / f"{safe_repo}_{digest}"
    skills_dir = pack_dir / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)

    if pack_yaml.strip():
        (pack_dir / "pack.yaml").write_text(pack_yaml, encoding="utf-8")
    if rubric_md.strip():
        (pack_dir / "rubric.md").write_text(rubric_md, encoding="utf-8")

    for entry in skills_json or []:
        if not isinstance(entry, dict):
            continue
        slug, md_text = _materialize_skill_markdown(entry)
        skill_folder = skills_dir / slug
        skill_folder.mkdir(parents=True, exist_ok=True)
        (skill_folder / "SKILL.md").write_text(md_text, encoding="utf-8")

    return load_pack_from_dir(
        pack_dir,
        repo_full_name=repo_full_name,
        source="bootstrapped",
        extra_instructions=extra_instructions,
    )


class PackRegistry:
    """Discovers, validates, and resolves pluggable Domain Skill Packs."""

    def __init__(self, packs_dir: Path | str) -> None:
        self.packs_dir = Path(packs_dir)
        self._packs: dict[str, LoadedSkillPack] = {}
        self.reload()

    def reload(self) -> None:
        self._packs.clear()
        if not self.packs_dir.exists():
            return
        for manifest_path in sorted(self.packs_dir.glob("*/pack.yaml")):
            pack_dir = manifest_path.parent
            source: Literal["builtin_pack", "generic"] = (
                "generic" if pack_dir.name == "generic" else "builtin_pack"
            )
            pack = load_pack_from_dir(pack_dir, source=source)
            self._packs[pack.pack_id] = pack

    def _load_pack(self, pack_dir: Path) -> LoadedSkillPack:
        source: Literal["builtin_pack", "generic"] = (
            "generic" if pack_dir.name == "generic" else "builtin_pack"
        )
        return load_pack_from_dir(pack_dir, source=source)

    def list_packs(self) -> list[LoadedSkillPack]:
        return list(self._packs.values())

    def get(self, pack_id: str) -> LoadedSkillPack | None:
        return self._packs.get(pack_id)

    def resolve_for_repo(self, repo_full_name: str, preferred_pack_id: str | None = None) -> LoadedSkillPack:
        """Resolve the best built-in Skill Pack for owner/repo, falling back to generic."""
        if preferred_pack_id and preferred_pack_id in self._packs:
            return self._packs[preferred_pack_id]

        normalized = repo_full_name.strip().lower()
        for pack in self._packs.values():
            if pack.pack_id == "generic":
                continue
            for pattern in pack.manifest.repo_patterns:
                if fnmatch.fnmatch(normalized, pattern.lower()):
                    return pack

        if "generic" in self._packs:
            return self._packs["generic"]
        raise KeyError(f"No matching skill pack found for {repo_full_name} and no generic fallback exists")

    def resolve_effective_pack(
        self,
        repo_full_name: str,
        *,
        preferred_pack_id: str | None = None,
        worktree_path: Path | None = None,
        bootstrapped_profile: dict[str, Any] | None = None,
        profile_cache_dir: Path | None = None,
    ) -> LoadedSkillPack:
        """Resolve Skill Pack using v1.0 strict priority:

        1. `repo_config`: target repo's `.deepreviewer/` directory
        2. `bootstrapped`: DB-stored `RepoSkillProfile` (AI auto-bootstrapped or user-edited)
        3. `builtin_pack`: matching built-in pack (e.g. `packs/seata-go`)
        4. `generic`: universal fallback pack

        In ALL tiers, repository-level `AGENTS.md` / `CLAUDE.md` instructions are discovered and attached.
        """
        extra_instructions = discover_repo_instructions(worktree_path)

        # Tier 1: Repository `.deepreviewer/` directory
        if worktree_path is not None:
            repo_cfg_dir = worktree_path / ".deepreviewer"
            has_repo_pack = repo_cfg_dir.is_dir() and (
                (repo_cfg_dir / "pack.yaml").exists()
                or (repo_cfg_dir / "rubric.md").exists()
                or any((repo_cfg_dir / "skills").glob("*/SKILL.md"))
            )
            if has_repo_pack:
                try:
                    return load_pack_from_dir(
                        repo_cfg_dir,
                        repo_full_name=repo_full_name,
                        source="repo_config",
                        extra_instructions=extra_instructions,
                    )
                except Exception as exc:
                    logger.warning(
                        "Failed to load repo .deepreviewer/ for %s; falling back: %s",
                        repo_full_name,
                        exc,
                    )

        # Tier 2: Bootstrapped / UI-edited RepoSkillProfile
        if bootstrapped_profile:
            p_yaml = str(bootstrapped_profile.get("pack_yaml") or "").strip()
            r_md = str(bootstrapped_profile.get("rubric_md") or "").strip()
            s_json = bootstrapped_profile.get("skills_json") or []
            if p_yaml or r_md or s_json:
                try:
                    return load_pack_from_profile_dict(
                        repo_full_name=repo_full_name,
                        pack_yaml=p_yaml,
                        rubric_md=r_md,
                        skills_json=s_json if isinstance(s_json, list) else [],
                        cache_dir=profile_cache_dir,
                        extra_instructions=extra_instructions,
                    )
                except Exception as exc:
                    logger.warning(
                        "Failed to load bootstrapped profile for %s; falling back: %s",
                        repo_full_name,
                        exc,
                    )

        # Tier 3 & 4: Built-in Pack -> Generic Fallback
        resolved = self.resolve_for_repo(repo_full_name, preferred_pack_id=preferred_pack_id)
        if extra_instructions and extra_instructions != resolved.extra_instructions:
            return resolved.model_copy(update={"extra_instructions": extra_instructions})
        return resolved

    def suggest_skills_for_files(self, pack: LoadedSkillPack, changed_files: list[str]) -> list[SkillEntry]:
        """Return skills whose path_triggers match any changed file in the PR."""
        matched: list[SkillEntry] = []
        for skill in pack.skills:
            if not skill.path_triggers:
                matched.append(skill)
                continue
            for file_path in changed_files:
                if any(fnmatch.fnmatch(file_path, pat) for pat in skill.path_triggers):
                    matched.append(skill)
                    break
        return matched
