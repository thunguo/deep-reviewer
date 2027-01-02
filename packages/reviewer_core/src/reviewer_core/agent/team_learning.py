"""Team Self-Evolution, Structured Memory Distillation & $0 checks.yaml Promotion Engine (DeepReviewer v5.0).

Captures 3 human signal streams (FP/WONT_FIX triage, pre-publish human edits, human manual findings,
plus on-demand historical merged-PR review mining), distills them into human-reviewed `TeamMemoryEntry`
proposals (`PROPOSED` -> `ACTIVE` / `PROMOTED_TO_CHECK` / `ARCHIVED`), renders a bounded deduplicated
`/memories/AGENTS.md` (<= 8KB), and provides `$0` Dry-Run preview before 1-click promotion into `checks.yaml`.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pack_sdk.checks_engine import (
    evaluate_policy_checks,
    parse_checks_yaml,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewer_core.github_gateway import parse_unified_diff
from reviewer_core.persistence import (
    FindingResolutionStatus,
    FindingStatus,
    LangGraphPersistence,
    PullRequestRecord,
    Repository,
    RepoSkillProfile,
    ReviewFinding,
    ReviewRun,
    TeamMemoryEntry,
)

logger = logging.getLogger(__name__)

MAX_RENDERED_MEMORY_CHARS = 8_000
_SLUG_RE = re.compile(r"[^a-z0-9-]+")
_BACKTICK_CODE_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_.\(\)]{2,48})`")


def _sanitize_store_ns(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.@+:~-]", "__", value)


def derive_path_glob(file_path: str | None) -> str:
    """Convert a concrete file path like `pkg/auth/token.py` into a scoped directory glob `pkg/auth/**`."""
    raw = (file_path or "").strip().lstrip("./").lstrip("/")
    if not raw:
        return "**"
    parent = Path(raw).parent.as_posix()
    if not parent or parent == ".":
        ext = Path(raw).suffix
        return f"*{ext}" if ext else "**"
    return f"{parent}/**"


def _slugify_rule_id(title: str, prefix: str = "team") -> str:
    base = _SLUG_RE.sub("-", (title or "").lower()).strip("-")
    base = re.sub(r"-{2,}", "-", base)[:42].strip("-")
    return f"{prefix}-{base or 'rule'}"


def draft_candidate_check_yaml(
    *,
    title: str,
    rule_summary: str,
    path_glob: str,
    kind: str,
    severity: str = "P1",
) -> str:
    """Draft a valid, immediately dry-runnable `$0 checks.yaml` rule candidate when deterministically feasible."""
    if kind == "suppress_fp":
        return ""
    rule_id = _slugify_rule_id(title, prefix="team")
    sev = severity if severity in {"P0", "P1", "P2"} else "P1"
    paths = [path_glob or "**"]

    # If the title/summary cites a concrete code symbol/call like `fmt.Println(` or `eval(`, draft added_line_regex
    code_hits = _BACKTICK_CODE_RE.findall(f"{title} {rule_summary}")
    pattern_token = next(
        (tok for tok in code_hits if "(" in tok or "." in tok or tok.isupper()),
        None,
    )
    if pattern_token:
        escaped = re.escape(pattern_token)
        rule_obj: dict[str, Any] = {
            "id": rule_id,
            "type": "added_line_regex",
            "severity": sev,
            "paths": paths,
            "exclude_paths": ["tests/**", "**/*_test.go", "**/*.test.ts", "**/*.spec.ts"],
            "pattern": escaped,
            "title": title[:180],
            "message": rule_summary[:500] or title[:180],
        }
    else:
        rule_obj = {
            "id": rule_id,
            "type": "protected_paths",
            "severity": sev,
            "paths": paths,
            "title": title[:180],
            "message": rule_summary[:500] or title[:180],
        }

    return yaml.safe_dump({"version": 1, "checks": [rule_obj]}, sort_keys=False, allow_unicode=True)


async def propose_memory_entry(
    session: AsyncSession,
    *,
    tenant_id: str,
    repository_id: str,
    kind: str,
    title: str,
    rule_summary: str,
    path_glob: str = "**",
    source_kind: str = "fp_feedback",
    evidence_item: dict[str, Any] | None = None,
    candidate_check_yaml: str = "",
) -> TeamMemoryEntry:
    """Upsert or increment a `TeamMemoryEntry` proposal, consolidating repeated signals on the same scope."""
    clean_title = (title or "").strip()[:240]
    clean_glob = (path_glob or "**").strip()[:240]
    clean_summary = (rule_summary or clean_title).strip()[:2000]

    existing_rows = list(
        (
            await session.execute(
                select(TeamMemoryEntry)
                .where(
                    TeamMemoryEntry.repository_id == repository_id,
                    TeamMemoryEntry.kind == kind,
                    TeamMemoryEntry.path_glob == clean_glob,
                    TeamMemoryEntry.status.in_(["PROPOSED", "ACTIVE"]),
                )
                .order_by(TeamMemoryEntry.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )

    norm_title = clean_title.lower()[:80]
    matched: TeamMemoryEntry | None = None
    for row in existing_rows:
        if row.title.lower()[:80] == norm_title:
            matched = row
            break

    if matched is not None:
        matched.evidence_count = (matched.evidence_count or 1) + 1
        ev_list = list(matched.evidence_json or [])
        if evidence_item:
            ev_list.append(evidence_item)
        matched.evidence_json = ev_list[-12:]
        if clean_summary and len(clean_summary) > len(matched.rule_summary or ""):
            matched.rule_summary = clean_summary
        if candidate_check_yaml and not matched.candidate_check_yaml:
            matched.candidate_check_yaml = candidate_check_yaml
        matched.updated_at = datetime.now(UTC)
        await session.flush()
        return matched

    auto_yaml = candidate_check_yaml or draft_candidate_check_yaml(
        title=clean_title,
        rule_summary=clean_summary,
        path_glob=clean_glob,
        kind=kind,
    )
    entry = TeamMemoryEntry(
        tenant_id=tenant_id,
        repository_id=repository_id,
        kind=kind,
        title=clean_title,
        rule_summary=clean_summary,
        path_glob=clean_glob,
        source_kind=source_kind,
        evidence_count=1,
        evidence_json=[evidence_item] if evidence_item else [],
        candidate_check_yaml=auto_yaml,
        status="PROPOSED",
    )
    session.add(entry)
    await session.flush()
    return entry


def render_active_memories_to_agents_md(
    entries: list[TeamMemoryEntry],
    *,
    max_chars: int = MAX_RENDERED_MEMORY_CHARS,
) -> str:
    """Render approved `ACTIVE` `TeamMemoryEntry` rows into a clean, deduplicated, token-capped `AGENTS.md`."""
    active = [e for e in entries if e.status == "ACTIVE"]
    if not active:
        return ""
    active.sort(key=lambda e: (-int(e.evidence_count or 1), e.path_glob, e.title))

    grouped: dict[str, list[TeamMemoryEntry]] = {}
    for e in active:
        grouped.setdefault(e.path_glob or "**", []).append(e)

    lines: list[str] = [
        "# Team Review Memory (Human-Approved, Scoped)",
        "",
        "Follow these human-approved repository conventions and false-positive boundaries strictly.",
        "",
    ]
    for glob_key, items in grouped.items():
        lines.append(f"## Scope: `{glob_key}`")
        for item in items:
            tag = {
                "suppress_fp": "AVOID FALSE POSITIVE",
                "security_invariant": "SECURITY INVARIANT",
                "team_convention": "TEAM CONVENTION",
            }.get(item.kind, "CONVENTION")
            line = (
                f"- **[{tag}] {item.title}** (evidence×{item.evidence_count}): "
                f"{item.rule_summary.strip()}"
            )
            candidate_text = "\n".join(lines + [line])
            if len(candidate_text) + 40 > max_chars:
                lines.append("- *(additional lower-priority memory entries omitted to stay within token cap)*")
                return "\n".join(lines).strip() + "\n"
            lines.append(line)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


async def sync_active_memories_to_store(
    session: AsyncSession,
    *,
    persistence: LangGraphPersistence,
    tenant_id: str,
    repository_id: str,
    repo_full_name: str,
) -> str:
    """Render all `ACTIVE` entries for `repository_id` and persist to `/memories/AGENTS.md` in LangGraph Store."""
    rows = list(
        (
            await session.execute(
                select(TeamMemoryEntry).where(
                    TeamMemoryEntry.repository_id == repository_id,
                    TeamMemoryEntry.status == "ACTIVE",
                )
            )
        )
        .scalars()
        .all()
    )
    rendered = render_active_memories_to_agents_md(rows)
    if persistence.store is not None:
        ns = (
            "memories",
            _sanitize_store_ns(tenant_id),
            _sanitize_store_ns(repo_full_name),
        )
        await persistence.store.aput(
            ns,
            "AGENTS.md",
            {
                "content": rendered,
                "encoding": "utf-8",
                "modified_at": datetime.now(UTC).isoformat(),
            },
        )
    return rendered


def _normalize_single_check_yaml(candidate_yaml: str) -> tuple[dict[str, Any], str]:
    """Validate candidate YAML (either full checks.yaml doc or single rule dict) and return `(rule_dict, canonical_doc_yaml)`."""
    raw = (candidate_yaml or "").strip()
    if not raw:
        raise ValueError("Candidate checks.yaml snippet is empty.")
    loaded = yaml.safe_load(raw)
    if isinstance(loaded, dict) and "checks" in loaded:
        doc_yaml = raw
    elif isinstance(loaded, dict) and "id" in loaded and "type" in loaded:
        doc_yaml = yaml.safe_dump({"version": 1, "checks": [loaded]}, sort_keys=False, allow_unicode=True)
    elif isinstance(loaded, list) and loaded and isinstance(loaded[0], dict):
        doc_yaml = yaml.safe_dump({"version": 1, "checks": loaded[:1]}, sort_keys=False, allow_unicode=True)
    else:
        raise ValueError("YAML must define a `checks:` list or a single rule object with `id` and `type`.")

    parsed = parse_checks_yaml(doc_yaml)
    if not parsed.checks:
        raise ValueError("Parsed checks.yaml contains no rules.")
    rule_dict = parsed.checks[0].model_dump(mode="json", exclude_none=True)
    canonical = yaml.safe_dump({"version": 1, "checks": [rule_dict]}, sort_keys=False, allow_unicode=True)
    return rule_dict, canonical


async def preview_check_promotion_dry_run(
    session: AsyncSession,
    *,
    repository_id: str,
    candidate_check_yaml: str,
    max_prs: int = 25,
) -> dict[str, Any]:
    """Run `$0` Dry-Run of `candidate_check_yaml` across up to `max_prs` recent PR diffs in PostgreSQL."""
    try:
        rule_dict, canonical_yaml = _normalize_single_check_yaml(candidate_check_yaml)
        parsed_cfg = parse_checks_yaml(canonical_yaml)
    except Exception as exc:
        return {
            "ok": False,
            "valid_yaml": False,
            "validation_error": str(exc),
            "parsed_rule_id": None,
            "normalized_rule_yaml": candidate_check_yaml,
            "prs_scanned": 0,
            "matched_prs_count": 0,
            "total_matches": 0,
            "sample_matches": [],
        }

    prs = list(
        (
            await session.execute(
                select(PullRequestRecord)
                .where(PullRequestRecord.repository_id == repository_id)
                .order_by(PullRequestRecord.pr_number.desc())
                .limit(max_prs)
            )
        )
        .scalars()
        .all()
    )

    prs_scanned = 0
    matched_prs_count = 0
    total_matches = 0
    sample_matches: list[dict[str, Any]] = []

    for pr in prs:
        diff_text = pr.raw_diff_cache or ""
        if not diff_text.strip():
            latest_run = (
                await session.execute(
                    select(ReviewRun)
                    .where(
                        ReviewRun.repository_id == repository_id,
                        ReviewRun.pr_number == pr.pr_number,
                    )
                    .order_by(ReviewRun.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if latest_run is not None:
                diff_text = latest_run.raw_diff or ""
        if not diff_text.strip():
            continue

        prs_scanned += 1
        parsed_files = parse_unified_diff(diff_text)
        findings = evaluate_policy_checks(parsed_cfg, parsed_files=parsed_files)
        if findings:
            matched_prs_count += 1
            total_matches += len(findings)
            for f in findings[:2]:
                if len(sample_matches) < 12:
                    sample_matches.append(
                        {
                            "pr_number": pr.pr_number,
                            "pr_title": pr.title[:120],
                            "rule_id": f.rule_id,
                            "severity": f.severity,
                            "file_path": f.file_path,
                            "line": f.line,
                            "title": f.title,
                        }
                    )

    return {
        "ok": True,
        "valid_yaml": True,
        "validation_error": None,
        "parsed_rule_id": str(rule_dict.get("id") or ""),
        "normalized_rule_yaml": canonical_yaml,
        "prs_scanned": prs_scanned,
        "matched_prs_count": matched_prs_count,
        "total_matches": total_matches,
        "sample_matches": sample_matches,
    }


async def promote_entry_to_checks_yaml(
    session: AsyncSession,
    *,
    repository: Repository,
    entry: TeamMemoryEntry,
    candidate_check_yaml: str,
    actor_login: str,
) -> tuple[str, str]:
    """Validate and merge a single rule into `RepoSkillProfile.checks_yaml`, marking `entry` as `PROMOTED_TO_CHECK`."""
    rule_dict, _ = _normalize_single_check_yaml(candidate_check_yaml)
    rule_id = str(rule_dict["id"])

    profile = (
        await session.execute(
            select(RepoSkillProfile)
            .where(RepoSkillProfile.repository_id == repository.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if profile is None:
        profile = RepoSkillProfile(
            repository_id=repository.id,
            source="manual",
            checks_yaml="",
        )
        session.add(profile)
        await session.flush()

    existing_checks: list[dict[str, Any]] = []
    if (profile.checks_yaml or "").strip():
        try:
            loaded = yaml.safe_load(profile.checks_yaml)
            if isinstance(loaded, dict) and isinstance(loaded.get("checks"), list):
                existing_checks = [c for c in loaded["checks"] if isinstance(c, dict)]
        except yaml.YAMLError as exc:
            raise ValueError(f"Existing repository checks.yaml is invalid YAML: {exc}") from exc

    # Replace rule if same ID already exists, else append
    replaced = False
    for idx, existing in enumerate(existing_checks):
        if str(existing.get("id") or "").strip() == rule_id:
            existing_checks[idx] = rule_dict
            replaced = True
            break
    if not replaced:
        existing_checks.append(rule_dict)

    merged_yaml = yaml.safe_dump(
        {"version": 1, "checks": existing_checks},
        sort_keys=False,
        allow_unicode=True,
    )
    # Final validation gate via pack_sdk before persisting
    parse_checks_yaml(merged_yaml)

    profile.checks_yaml = merged_yaml
    entry.candidate_check_yaml = yaml.safe_dump(
        {"version": 1, "checks": [rule_dict]}, sort_keys=False, allow_unicode=True
    )
    entry.promoted_check_id = rule_id
    entry.status = "PROMOTED_TO_CHECK"
    entry.reviewed_by_login = actor_login
    entry.reviewed_at = datetime.now(UTC)
    await session.flush()
    return rule_id, merged_yaml


async def mine_merged_prs_for_team_memories(
    session: AsyncSession,
    *,
    repository: Repository,
    max_prs: int = 30,
) -> list[TeamMemoryEntry]:
    """Mine recurring human conventions from historical merged/reviewed PRs & human-published findings."""
    prs = list(
        (
            await session.execute(
                select(PullRequestRecord)
                .where(PullRequestRecord.repository_id == repository.id)
                .order_by(PullRequestRecord.updated_at.desc())
                .limit(max_prs)
            )
        )
        .scalars()
        .all()
    )
    if not prs:
        return []

    pr_numbers = [p.pr_number for p in prs]
    runs = list(
        (
            await session.execute(
                select(ReviewRun).where(
                    ReviewRun.repository_id == repository.id,
                    ReviewRun.pr_number.in_(pr_numbers),
                )
            )
        )
        .scalars()
        .all()
    )
    run_ids = [r.id for r in runs]
    findings: list[ReviewFinding] = []
    if run_ids:
        findings = list(
            (
                await session.execute(
                    select(ReviewFinding).where(ReviewFinding.review_run_id.in_(run_ids))
                )
            )
            .scalars()
            .all()
        )

    # Cluster high-signal patterns:
    # 1. Frequently published or human-authored findings -> team_convention
    # 2. Frequently marked FALSE_POSITIVE findings -> suppress_fp
    fp_buckets: dict[tuple[str, str], list[ReviewFinding]] = {}
    conv_buckets: dict[tuple[str, str], list[ReviewFinding]] = {}

    for f in findings:
        glob = derive_path_glob(f.file_path)
        key = (f.rule_id or "REVIEW", glob)
        if f.resolution_status == FindingResolutionStatus.FALSE_POSITIVE.value:
            fp_buckets.setdefault(key, []).append(f)
        elif f.status == FindingStatus.PUBLISHED.value or (
            f.source_agent == "human_reviewer" or (f.source_agent or "").startswith("human:")
        ):
            conv_buckets.setdefault(key, []).append(f)

    # Also mine human inline review threads stored in PR timelines
    thread_comments_by_glob: dict[str, list[tuple[int, str, str]]] = {}
    for pr in prs:
        threads = (pr.timeline_json or {}).get("review_threads") or []
        for th in threads:
            if not isinstance(th, dict):
                continue
            glob = derive_path_glob(th.get("path"))
            for c in (th.get("comments") or [])[:2]:
                if not isinstance(c, dict):
                    continue
                author = str(c.get("author") or "")
                body = str(c.get("body") or "").strip()
                if not body or len(body) < 16 or author.endswith("[bot]"):
                    continue
                thread_comments_by_glob.setdefault(glob, []).append((pr.pr_number, author, body[:300]))

    created_or_updated: list[TeamMemoryEntry] = []

    for (rule_id, glob), items in fp_buckets.items():
        top_title = Counter(f.title for f in items).most_common(1)[0][0]
        notes = [f.resolution_note for f in items if f.resolution_note]
        summary = (
            f"Historical reviews marked `{rule_id}` ({top_title}) as false positive {len(items)} time(s) under `{glob}`."
            + (f" Maintainer note: {notes[0][:240]}" if notes else "")
        )
        entry = await propose_memory_entry(
            session,
            tenant_id=repository.tenant_id,
            repository_id=repository.id,
            kind="suppress_fp",
            title=f"Avoid false positive: {top_title[:160]}",
            rule_summary=summary,
            path_glob=glob,
            source_kind="merged_pr_mining",
            evidence_item={"rule_id": rule_id, "occurrences": len(items)},
        )
        entry.evidence_count = max(entry.evidence_count, len(items))
        created_or_updated.append(entry)

    for (rule_id, glob), items in conv_buckets.items():
        if len(items) < 1:
            continue
        top_title = Counter(f.title for f in items).most_common(1)[0][0]
        sample = items[0]
        entry = await propose_memory_entry(
            session,
            tenant_id=repository.tenant_id,
            repository_id=repository.id,
            kind="security_invariant" if sample.category == "security" else "team_convention",
            title=top_title[:200],
            rule_summary=(sample.body_markdown or top_title)[:500],
            path_glob=glob,
            source_kind="merged_pr_mining",
            evidence_item={"rule_id": rule_id, "occurrences": len(items)},
        )
        entry.evidence_count = max(entry.evidence_count, len(items))
        created_or_updated.append(entry)

    for glob, comments in list(thread_comments_by_glob.items())[:8]:
        pr_num, author, sample_body = comments[0]
        first_sentence = sample_body.splitlines()[0][:180]
        entry = await propose_memory_entry(
            session,
            tenant_id=repository.tenant_id,
            repository_id=repository.id,
            kind="team_convention",
            title=f"Reviewer preference ({glob}): {first_sentence[:120]}",
            rule_summary=f"Observed in PR #{pr_num} from @{author}: {sample_body}",
            path_glob=glob,
            source_kind="merged_pr_mining",
            evidence_item={"pr_number": pr_num, "author": author},
        )
        entry.evidence_count = max(entry.evidence_count, len(comments))
        created_or_updated.append(entry)

    await session.flush()
    return created_or_updated
