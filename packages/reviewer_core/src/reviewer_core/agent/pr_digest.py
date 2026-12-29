"""Internal-only PR Semantic Digest generator (Intent + Semantic Changes Walkthrough).

Produces a concise, scannable Chinese summary of:
1. WHY the author opened this PR (`intent`)
2. WHAT changes were made semantically grouped by area/module (`changes`)
3. Optional concise `impact_note` & `scope_tag`

CRITICAL BOUNDARY:
This digest is stored strictly in `pr_digest_json` for internal platform comprehension ONLY.
It is NEVER concatenated into `ReviewRun.summary_markdown` and NEVER published to GitHub.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from reviewer_core.agent.language import normalize_ui_language
from reviewer_core.agent.model_router import ModelRouterFactory
from reviewer_core.config import Settings
from reviewer_core.github_gateway import parse_unified_diff
from reviewer_core.observability import build_tracing_callbacks, flush_tracing_callbacks
from reviewer_core.persistence import (
    DatabaseManager,
    PullRequestRecord,
    Repository,
    ReviewRun,
    TenantSetting,
)
from reviewer_core.security import TokenCipher

logger = logging.getLogger(__name__)

_PR_DIGEST_JSON_BLOCK_RE = re.compile(
    r"```(?:pr-digest-json)\s*(\{[\s\S]*?\})\s*```",
    re.IGNORECASE,
)

VALID_SCOPE_TAGS = {
    "bugfix",
    "feature",
    "refactor",
    "perf",
    "benchmark",
    "test",
    "docs",
    "ci",
    "chore",
}


def normalize_pr_digest(
    raw: dict[str, Any] | None,
    *,
    head_sha: str = "",
    model: str = "",
    allowed_files: list[str] | None = None,
    language: str = "zh-CN",
) -> dict[str, Any] | None:
    """Validate and normalize a structured PR semantic digest dict."""
    if not isinstance(raw, dict):
        return None
    intent = str(raw.get("intent") or "").strip()
    raw_changes = raw.get("changes")
    changes: list[dict[str, Any]] = []
    allowed_set = set(allowed_files or [])
    if isinstance(raw_changes, list):
        for item in raw_changes[:6]:
            if not isinstance(item, dict):
                continue
            summary = str(item.get("summary") or "").strip()
            if not summary:
                continue
            area = str(item.get("area") or "").strip()[:64] or "核心变更"
            raw_files_val = item.get("files")
            raw_files = raw_files_val if isinstance(raw_files_val, list) else []
            files: list[str] = []
            for fp in raw_files[:4]:
                if not isinstance(fp, str):
                    continue
                clean_fp = fp.strip().lstrip("./")
                if not clean_fp:
                    continue
                if allowed_set and clean_fp not in allowed_set:
                    matched = next((a for a in allowed_files or [] if a.endswith(clean_fp)), None)
                    if matched:
                        clean_fp = matched
                if clean_fp not in files:
                    files.append(clean_fp)
            changes.append({"area": area, "summary": summary[:280], "files": files})

    if not intent and not changes:
        return None

    scope_tag = str(raw.get("scope_tag") or "").strip().lower()
    if scope_tag not in VALID_SCOPE_TAGS:
        scope_tag = "chore"

    impact_note = str(raw.get("impact_note") or "").strip()[:220]
    return {
        "status": "COMPLETED",
        "head_sha": head_sha or str(raw.get("head_sha") or ""),
        "language": normalize_ui_language(str(raw.get("language") or language)),
        "scope_tag": scope_tag,
        "intent": intent[:360],
        "changes": changes,
        "impact_note": impact_note,
        "model": model or str(raw.get("model") or ""),
        "updated_at": datetime.now(UTC).isoformat(),
    }


def extract_pr_digest_from_llm_markdown(
    summary_markdown: str,
    *,
    head_sha: str = "",
    changed_paths: list[str] | None = None,
    model: str = "",
) -> tuple[str, dict[str, Any] | None]:
    """Strip any ```pr-digest-json``` block from LLM summary so it is NEVER published to GitHub."""
    if not summary_markdown:
        return summary_markdown, None

    match = _PR_DIGEST_JSON_BLOCK_RE.search(summary_markdown)
    if not match:
        return summary_markdown, None

    cleaned = (
        summary_markdown[: match.start()].rstrip()
        + "\n"
        + summary_markdown[match.end() :].lstrip()
    ).strip()

    try:
        parsed = json.loads(match.group(1))
        digest = normalize_pr_digest(
            parsed,
            head_sha=head_sha,
            model=model,
            allowed_files=changed_paths,
        )
        return cleaned, digest
    except Exception as exc:
        logger.debug("Failed to parse pr-digest-json block: %s", exc)
        return cleaned, None


def is_pr_digest_fresh(
    digest: dict[str, Any] | None,
    *,
    head_sha: str,
    language: str | None = None,
) -> bool:
    """Return True if `digest` is COMPLETED (or actively RUNNING) for the current `head_sha` and language."""
    if not isinstance(digest, dict) or not digest:
        return False
    status = str(digest.get("status") or "")
    if status not in {"COMPLETED", "RUNNING"}:
        return False
    if head_sha and digest.get("head_sha") and digest.get("head_sha") != head_sha:
        return False
    if (
        language
        and digest.get("language")
        and normalize_ui_language(str(digest.get("language"))) != normalize_ui_language(language)
    ):
        return False
    if status == "COMPLETED":
        return bool(digest.get("intent") or digest.get("changes"))
    # RUNNING expires after 90s so an interrupted task can recover
    raw_ts = digest.get("updated_at")
    if isinstance(raw_ts, str) and raw_ts:
        try:
            dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            if (datetime.now(UTC) - dt).total_seconds() > 90:
                return False
        except ValueError:
            return False
    return True


def build_deterministic_pr_digest(
    *,
    pr_title: str,
    pr_body: str,
    raw_diff: str,
    head_sha: str = "",
    affected_symbols: dict[str, list[str]] | None = None,
    digest_language: str = "zh-CN",
) -> dict[str, Any]:
    """Fast, zero-LLM fallback semantic digest grounded in PR title, body, diff paths, and AST symbols."""
    lang = normalize_ui_language(digest_language)
    is_en = lang == "en-US"
    title = (pr_title or "").strip()
    title_low = title.lower()
    if any(k in title_low for k in ("fix", "bug", "panic", "error", "修复")):
        scope_tag = "bugfix"
    elif any(k in title_low for k in ("bench", "benchmark", "压测", "基准")):
        scope_tag = "benchmark"
    elif any(k in title_low for k in ("feat", "feature", "add ", "support", "新增", "支持")):
        scope_tag = "feature"
    elif any(k in title_low for k in ("refactor", "clean", "optimize", "重构", "优化")):
        scope_tag = "refactor"
    elif any(k in title_low for k in ("test", "ut", "e2e", "测试")):
        scope_tag = "test"
    elif any(k in title_low for k in ("doc", "readme", "文档")):
        scope_tag = "docs"
    elif any(k in title_low for k in ("ci", "workflow", "github/actions")):
        scope_tag = "ci"
    else:
        scope_tag = "chore"

    # Extract concise first meaningful sentence from body if present
    body_hint = ""
    for line in (pr_body or "").splitlines():
        s = line.strip().lstrip("#-* ").strip()
        if not s or s.startswith(("<!--", "```", "###", "Which issue", "What this PR", "Fixes #")):
            continue
        if len(s) >= 12:
            body_hint = s[:180]
            break

    intent = title
    if body_hint and body_hint.lower() not in title_low:
        intent = f"{title}: {body_hint}" if is_en else (f"{title}：{body_hint}" if title else body_hint)
    if not intent:
        intent = (
            "No explicit PR description provided; summary derived from code diff."
            if is_en
            else "该 PR 未填写明确说明，以下基于代码 Diff 提取变更范围。"
        )

    parsed_files = parse_unified_diff(raw_diff or "")
    by_area: dict[str, list[Any]] = {}
    for pf in parsed_files:
        parts = Path(pf.path).parts
        area = "/".join(parts[:3]) if len(parts) >= 3 else (parts[0] if parts else "root")
        by_area.setdefault(area, []).append(pf)

    changes: list[dict[str, Any]] = []
    for area, files_in_area in list(by_area.items())[:5]:
        added = sum(len(f.added_lines) for f in files_in_area)
        removed = sum(len(f.removed_lines) for f in files_in_area)
        new_cnt = sum(1 for f in files_in_area if f.is_added)
        file_paths = [f.path for f in files_in_area[:3]]
        sym_notes: list[str] = []
        if affected_symbols:
            for fp in file_paths:
                sym_notes.extend(affected_symbols.get(fp, [])[:2])
        verb = ("Added" if new_cnt == len(files_in_area) else "Modified") if is_en else (
            "新增" if new_cnt == len(files_in_area) else "修改"
        )
        sym_suffix = (
            f" (touches {', '.join(sym_notes[:3])})"
            if (sym_notes and is_en)
            else (f"（涉及 {', '.join(sym_notes[:3])}）" if sym_notes else "")
        )
        summary_line = (
            f"{verb} {len(files_in_area)} file(s) (+{added}/-{removed} lines){sym_suffix}"
            if is_en
            else f"{verb} {len(files_in_area)} 个文件（+{added}/-{removed} 行）{sym_suffix}"
        )
        changes.append(
            {
                "area": area,
                "summary": summary_line,
                "files": file_paths,
            }
        )

    all_non_prod = bool(parsed_files) and all(
        f.path.startswith(("benchmark/", "docs/", ".github/")) or f.path.endswith(("_test.go", ".md"))
        for f in parsed_files
    )
    if is_en:
        impact_note = (
            "Changes touch tests, benchmarks, or docs/config only; core runtime paths unaffected."
            if all_non_prod
            else (
                f"Touches {len(parsed_files)} file(s); review core logic and concurrency boundaries carefully."
                if parsed_files
                else ""
            )
        )
    else:
        impact_note = (
            "变更仅涉及测试、基准或文档/配置，未改动生产核心执行路径。"
            if all_non_prod
            else (f"共改动 {len(parsed_files)} 个文件，建议重点关注核心逻辑与并发边界。" if parsed_files else "")
        )

    return {
        "status": "COMPLETED",
        "head_sha": head_sha,
        "language": lang,
        "scope_tag": scope_tag,
        "intent": intent[:360],
        "changes": changes,
        "impact_note": impact_note,
        "model": "deterministic-ast",
        "updated_at": datetime.now(UTC).isoformat(),
    }


async def generate_pr_semantic_digest(
    *,
    settings: Settings,
    repo_full_name: str,
    pr_number: int,
    pr_title: str,
    pr_body: str,
    raw_diff: str,
    head_sha: str = "",
    affected_symbols: dict[str, list[str]] | None = None,
    tenant_sub2api_url: str | None = None,
    tenant_sub2api_key: str | None = None,
    model_overrides: dict[str, str] | None = None,
    digest_language: str = "zh-CN",
) -> dict[str, Any]:
    """Generate a high-signal internal semantic digest in the viewer's UI language (`zh-CN` or `en-US`)."""
    lang = normalize_ui_language(digest_language)
    parsed_files = parse_unified_diff(raw_diff or "")
    changed_paths = [pf.path for pf in parsed_files]

    has_live_key = bool((tenant_sub2api_key or settings.sub2api_api_key).strip())
    if has_live_key and (raw_diff.strip() or pr_title.strip()):
        try:
            router_factory = ModelRouterFactory.from_settings(
                settings,
                tenant_base_url=tenant_sub2api_url,
                tenant_api_key=tenant_sub2api_key,
                role_overrides=model_overrides,
            )
            llm = router_factory.build_model("static_auditor", temperature=0.1)
            model_name = router_factory.spec_for_role("static_auditor")

            file_summary_lines = [
                f"- {pf.path} (+{len(pf.added_lines)}/-{len(pf.removed_lines)}{', NEW' if pf.is_added else ''})"
                for pf in parsed_files[:30]
            ]
            if lang == "en-US":
                prompt = (
                    f"You are an open-source maintainer assistant. Produce a 5-second internal reading digest "
                    f"for the following Pull Request (internal comprehension only — NEVER published to GitHub):\n\n"
                    f"Repository: {repo_full_name} PR #{pr_number}\n"
                    f"Title: {pr_title}\n"
                    f"Author description:\n{(pr_body or '(empty)')[:3000]}\n\n"
                    f"Changed files:\n" + ("\n".join(file_summary_lines) or "none") + "\n\n"
                    f"Diff (truncated to 18KB):\n{(raw_diff or '')[:18000]}\n\n"
                    f"Return ONLY valid JSON matching this schema (write all strings in concise English):\n"
                    f"{{\n"
                    f'  "scope_tag": "bugfix|feature|refactor|perf|benchmark|test|docs|ci|chore",\n'
                    f'  "intent": "1-2 concise English sentences explaining WHY this PR exists and what problem it solves",\n'
                    f'  "changes": [\n'
                    f'    {{"area": "module or subsystem name", "summary": "one clear English sentence describing the semantic change", "files": ["exact/file/path"]}}\n'
                    f"  ],\n"
                    f'  "impact_note": "optional one-line blast radius or risk note in English"\n'
                    f"}}\n"
                    f"Keep `changes` to 2-5 semantic groups."
                )
            else:
                prompt = (
                    f"你是一位资深的开源仓库维护者助手。请帮维护者「5 秒一眼看懂」以下 Pull Request（仅作为平台内部阅读导读，不会发布到 GitHub）：\n\n"
                    f"仓库：{repo_full_name} PR #{pr_number}\n"
                    f"标题：{pr_title}\n"
                    f"作者描述：\n{(pr_body or '（空）')[:3000]}\n\n"
                    f"变更文件列表：\n" + ("\n".join(file_summary_lines) or "无") + "\n\n"
                    f"代码 Diff（截断至 18KB）：\n{(raw_diff or '')[:18000]}\n\n"
                    f"请严格输出纯 JSON（不要输出其他多余文本或 Markdown 解释），Schema 如下：\n"
                    f"{{\n"
                    f'  "scope_tag": "bugfix|feature|refactor|perf|benchmark|test|docs|ci|chore",\n'
                    f'  "intent": "1-2句凝练中文，直击本质说清楚作者为什么要提这个PR、解决什么问题（避免照搬模板废话）",\n'
                    f'  "changes": [\n'
                    f'    {{"area": "所属模块/子系统简名（如 pkg/rm/tcc 或 Saga 压测）", "summary": "一句语义化中文说明为了达成意图在这里做了什么改动", "files": ["精确变更文件路径"]}}\n'
                    f"  ],\n"
                    f'  "impact_note": "可选的一句影响面提示（例如：仅改动基准测试与文档，不影响生产核心链路；或：触及 AT 回滚主链路，需关注并发与错误类型兼容）"\n'
                    f"}}\n"
                    f"要求：`changes` 限制在 2-5 条，按语义而非逐行罗列，让维护者无需先看代码也能立刻掌握全局。"
                )
            digest_callbacks = build_tracing_callbacks(
                settings,
                trace_name=f"pr-digest:{repo_full_name}#{pr_number}",
                session_id=f"{repo_full_name}#pr-{pr_number}",
                tags=[repo_full_name, "pr-digest"],
                metadata={"pr_number": pr_number, "head_sha": head_sha, "language": lang},
            )
            try:
                ai_msg = await llm.ainvoke(prompt, config={"callbacks": digest_callbacks} if digest_callbacks else None)
            finally:
                flush_tracing_callbacks(digest_callbacks)
            raw_text = str(ai_msg.content or "").strip()
            fence_match = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw_text, re.IGNORECASE)
            json_str = fence_match.group(1) if fence_match else raw_text
            brace_start = json_str.find("{")
            brace_end = json_str.rfind("}")
            if brace_start >= 0 and brace_end > brace_start:
                parsed = json.loads(json_str[brace_start : brace_end + 1])
                normalized = normalize_pr_digest(
                    parsed,
                    head_sha=head_sha,
                    model=model_name,
                    allowed_files=changed_paths,
                    language=lang,
                )
                if normalized is not None:
                    return normalized
        except Exception as exc:
            logger.warning(
                "LLM PR semantic digest failed for %s#%d, falling back to deterministic summary: %s",
                repo_full_name,
                pr_number,
                exc,
            )

    return build_deterministic_pr_digest(
        pr_title=pr_title,
        pr_body=pr_body,
        raw_diff=raw_diff,
        head_sha=head_sha,
        affected_symbols=affected_symbols,
        digest_language=lang,
    )


async def generate_pr_digest_and_persist(
    *,
    db: DatabaseManager,
    settings: Settings,
    cipher: TokenCipher,
    pr_id: str,
    run_id: str | None = None,
    force: bool = False,
    digest_language: str = "zh-CN",
) -> dict[str, Any] | None:
    """Generate and persist `pr_digest_json` on PullRequestRecord (and latest ReviewRun if present)."""
    lang = normalize_ui_language(digest_language)
    async with db.session() as session:
        pr = await session.get(PullRequestRecord, pr_id)
        if pr is None:
            return None
        repo = await session.get(Repository, pr.repository_id)
        if repo is None:
            return None
        if not force and is_pr_digest_fresh(
            pr.pr_digest_json, head_sha=pr.head_sha, language=lang
        ):
            return pr.pr_digest_json

        t_setting = (
            await session.execute(
                select(TenantSetting).where(TenantSetting.user_id == repo.tenant_id)
            )
        ).scalar_one_or_none()
        custom_key = (
            cipher.decrypt(t_setting.encrypted_sub2api_key, associated_data=repo.tenant_id)
            if t_setting and t_setting.encrypted_sub2api_key
            else None
        )
        raw_diff = pr.raw_diff_cache or ""
        if not raw_diff and run_id:
            r_row = await session.get(ReviewRun, run_id)
            if r_row and r_row.raw_diff:
                raw_diff = r_row.raw_diff

        repo_full_name = repo.full_name
        pr_number = pr.pr_number
        pr_title = pr.title
        pr_body = pr.body
        head_sha = pr.head_sha
        sub2api_url = t_setting.sub2api_base_url if t_setting else None
        model_overrides = t_setting.model_overrides_json if t_setting else None

    digest = await generate_pr_semantic_digest(
        settings=settings,
        repo_full_name=repo_full_name,
        pr_number=pr_number,
        pr_title=pr_title,
        pr_body=pr_body,
        raw_diff=raw_diff,
        head_sha=head_sha,
        tenant_sub2api_url=sub2api_url,
        tenant_sub2api_key=custom_key,
        model_overrides=model_overrides,
        digest_language=lang,
    )

    async with db.session() as up_sess:
        pr_row = await up_sess.get(PullRequestRecord, pr_id)
        if pr_row is not None:
            pr_row.pr_digest_json = digest
        if run_id:
            run_row = await up_sess.get(ReviewRun, run_id)
            if run_row is not None and not run_row.pr_digest_json:
                run_row.pr_digest_json = digest
        await up_sess.flush()

    return digest
