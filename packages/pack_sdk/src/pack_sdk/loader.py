"""Skill Pack registry and loader with Agent Skills YAML frontmatter parsing."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any

import yaml

from pack_sdk.models import (
    LoadedSkillPack,
    SidecarProfileSpec,
    SkillEntry,
    SkillPackManifest,
)

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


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
            pack = self._load_pack(manifest_path.parent)
            self._packs[pack.pack_id] = pack

    def _load_pack(self, pack_dir: Path) -> LoadedSkillPack:
        raw = yaml.safe_load((pack_dir / "pack.yaml").read_text(encoding="utf-8"))
        manifest = SkillPackManifest.model_validate(raw)

        skills_root = pack_dir / manifest.skills_dir
        skills: list[SkillEntry] = []
        if skills_root.exists():
            for skill_md in sorted(skills_root.glob("*/SKILL.md")):
                skills.append(parse_skill_frontmatter(skill_md, skills_root))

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
        )

    def list_packs(self) -> list[LoadedSkillPack]:
        return list(self._packs.values())

    def get(self, pack_id: str) -> LoadedSkillPack | None:
        return self._packs.get(pack_id)

    def resolve_for_repo(self, repo_full_name: str, preferred_pack_id: str | None = None) -> LoadedSkillPack:
        """Resolve the best Skill Pack for owner/repo, falling back to generic."""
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
