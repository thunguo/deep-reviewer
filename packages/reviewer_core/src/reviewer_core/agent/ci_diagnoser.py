"""Proactive CI failure log extraction and persisted AI root-cause diagnosis."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select

from pack_sdk import PackRegistry
from reviewer_core.agent.model_router import ModelRouterFactory
from reviewer_core.config import Settings
from reviewer_core.forge import build_httpx_ssl_verify, normalize_github_api_base
from reviewer_core.github_gateway import NoMergeGuardTransport, parse_unified_diff
from reviewer_core.github_gateway.client import GITHUB_API_BASE
from reviewer_core.persistence import (
    DatabaseManager,
    PullRequestRecord,
    Repository,
    TenantSetting,
)
from reviewer_core.security import TokenCipher

logger = logging.getLogger(__name__)

_JOB_ID_RE = re.compile(r"/job/(\d+)")


def compute_ci_failure_fingerprint(ci_summary: dict[str, Any] | None) -> str:
    """Stable fingerprint of currently failing CI checks for cache/invalidation."""
    if not isinstance(ci_summary, dict):
        return ""
    failing = ci_summary.get("failing") or []
    parts = sorted(
        f"{str(f.get('name') or '')}:{str(f.get('conclusion') or '')}"
        for f in failing
        if isinstance(f, dict)
    )
    return "|".join(parts)


def is_ci_diagnosis_fresh(
    ci_summary: dict[str, Any] | None, *, head_sha: str
) -> bool:
    """Return True if persisted `ai_diagnosis` is up-to-date (COMPLETED or RUNNING) for current commit & failures."""
    if not isinstance(ci_summary, dict):
        return False
    diag = ci_summary.get("ai_diagnosis")
    if not isinstance(diag, dict):
        return False
    if diag.get("status") not in {"COMPLETED", "RUNNING"}:
        return False
    fp = compute_ci_failure_fingerprint(ci_summary)
    if not fp:
        return True
    if diag.get("failing_fingerprint") != fp:
        return False
    return not (head_sha and diag.get("head_sha") and diag.get("head_sha") != head_sha)


def preserve_fresh_diagnosis(
    new_ci: dict[str, Any], old_ci: dict[str, Any] | None, *, head_sha: str
) -> dict[str, Any]:
    """Carry over existing `ai_diagnosis` onto refreshed `new_ci` when commit & failing checks did not change."""
    if not isinstance(old_ci, dict):
        return new_ci
    old_diag = old_ci.get("ai_diagnosis")
    if not isinstance(old_diag, dict):
        return new_ci
    new_fp = compute_ci_failure_fingerprint(new_ci)
    if (
        new_fp
        and old_diag.get("failing_fingerprint") == new_fp
        and (not head_sha or not old_diag.get("head_sha") or old_diag.get("head_sha") == head_sha)
        and old_diag.get("status") in {"COMPLETED", "RUNNING"}
    ):
        merged = dict(new_ci)
        merged["ai_diagnosis"] = old_diag
        return merged
    return new_ci


def _extract_error_snippet_from_log(log_text: str, max_chars: int = 2400) -> str:
    """Extract the highest-signal error/failure lines from a raw GitHub Actions job log."""
    lines = log_text.splitlines()
    hit_indices = [
        i
        for i, ln in enumerate(lines)
        if any(
            kw in ln
            for kw in (
                "--- FAIL:",
                "FAIL\t",
                "panic:",
                "Error:",
                "##[error]",
                "compilation failed",
                "cannot use ",
                "undefined:",
                "race detected",
            )
        )
    ]
    if hit_indices:
        start = max(0, hit_indices[0] - 8)
        end = min(len(lines), hit_indices[-1] + 25)
        snippet = "\n".join(lines[start:end])
        return snippet[-max_chars:]
    return "\n".join(lines[-60:])[-max_chars:]


async def fetch_failing_actions_log_excerpts(
    owner: str,
    repo: str,
    failing_checks: list[dict[str, Any]],
    *,
    access_token: str | None,
    max_checks: int = 3,
    api_base: str = GITHUB_API_BASE,
    ca_bundle: str | None = None,
) -> dict[str, str]:
    """Best-effort fetch of real GitHub/GHES Actions job logs for failing checks (requires OAuth/PAT token)."""
    if not access_token or access_token.startswith("gho_demo_") or not failing_checks:
        return {}
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DeepReviewer-Cloud/1.0",
    }
    excerpts: dict[str, str] = {}
    guard = NoMergeGuardTransport()
    async with httpx.AsyncClient(
        base_url=normalize_github_api_base(api_base),
        transport=guard,
        verify=build_httpx_ssl_verify(ca_bundle),
        headers=headers,
        timeout=12.0,
        follow_redirects=True,
    ) as client:
        for fc in failing_checks[:max_checks]:
            name = str(fc.get("name") or "")
            url = str(fc.get("html_url") or "")
            m = _JOB_ID_RE.search(url)
            if not m:
                continue
            job_id = m.group(1)
            try:
                # Try job log endpoint (GitHub redirects 302 to Azure Blob log URL)
                log_resp = await client.get(f"/repos/{owner}/{repo}/actions/jobs/{job_id}/logs")
                if log_resp.status_code == 200 and log_resp.text.strip():
                    excerpts[name] = _extract_error_snippet_from_log(log_resp.text)
            except Exception as exc:
                logger.debug("Actions job log fetch skipped for %s (job %s): %s", name, job_id, exc)
    return excerpts


async def diagnose_pr_ci_and_persist(
    *,
    db: DatabaseManager,
    settings: Settings,
    cipher: TokenCipher,
    pack_registry: PackRegistry,
    pr_id: str,
    access_token: str | None,
    force: bool = False,
) -> dict[str, Any] | None:
    """Proactively diagnose failing CI checks for `pr_id` and persist `ci_summary_json['ai_diagnosis']` in PostgreSQL."""
    async with db.session() as session:
        pr = await session.get(PullRequestRecord, pr_id)
        if pr is None or pr.state != "open":
            return None
        repo = await session.get(Repository, pr.repository_id)
        if repo is None:
            return None

        ci_data = dict(pr.ci_summary_json or {})
        failing = list(ci_data.get("failing") or [])
        if not failing:
            return None

        fp = compute_ci_failure_fingerprint(ci_data)
        if not force and is_ci_diagnosis_fresh(ci_data, head_sha=pr.head_sha):
            existing = ci_data.get("ai_diagnosis")
            return existing if isinstance(existing, dict) else None

        # Mark RUNNING immediately and commit so UI shows live analyzing state right away
        ci_data["ai_diagnosis"] = {
            "status": "RUNNING",
            "head_sha": pr.head_sha,
            "failing_fingerprint": fp,
            "markdown": "",
            "model": "",
            "updated_at": datetime.now(UTC).isoformat(),
        }
        pr.ci_summary_json = ci_data
        await session.flush()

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
        tenant_base_url = t_setting.sub2api_base_url if t_setting else None
        model_overrides = t_setting.model_overrides_json if t_setting else None
        repo_full_name = repo.full_name
        repo_owner = repo.owner
        repo_name = repo.name
        repo_api_base = normalize_github_api_base(
            repo.forge_api_base_url or settings.forge_api_base_url
        )
        repo_pack_id = repo.pack_id
        pr_number = pr.pr_number
        pr_title = pr.title
        pr_head_sha = pr.head_sha
        raw_diff = pr.raw_diff_cache or ""
        timeline_data = dict(pr.timeline_json or {})

    # Outside DB transaction: fetch real GitHub/GHES Actions failure log excerpts + call economical LLM
    log_excerpts = await fetch_failing_actions_log_excerpts(
        repo_owner,
        repo_name,
        failing,
        access_token=access_token,
        api_base=repo_api_base,
        ca_bundle=settings.forge_ca_bundle or None,
    )
    enriched_failing = []
    for fc in failing:
        fc_copy = dict(fc)
        name = str(fc_copy.get("name") or "")
        if name in log_excerpts and not fc_copy.get("summary"):
            fc_copy["summary"] = log_excerpts[name][:1400]
        enriched_failing.append(fc_copy)

    has_live_key = bool(custom_key or settings.has_live_llm_key)
    answer_md = ""
    model_used = "deterministic-ci-analyzer"

    if has_live_key:
        try:
            router_factory = ModelRouterFactory.from_settings(
                settings,
                tenant_base_url=tenant_base_url,
                tenant_api_key=custom_key,
                role_overrides=model_overrides,
            )
            # Use economical fast tier (`conflict_specialist` / gpt-6-luna@medium) for automatic CI triage
            llm = router_factory.build_model("conflict_specialist", temperature=0.1)
            model_used = router_factory.spec_for_role("conflict_specialist")
            fail_blocks = []
            for fc in enriched_failing[:6]:
                name = fc.get("name", "check")
                conc = fc.get("conclusion", "failure")
                title = fc.get("title") or ""
                excerpt = log_excerpts.get(str(name)) or fc.get("summary") or "(GitHub 未返回详细日志)"
                fail_blocks.append(
                    f"#### Failing Check: `{name}` (`{conc}`)\n"
                    f"- Title: {title}\n"
                    f"- Log / Output Excerpt:\n```\n{str(excerpt)[:2000]}\n```"
                )
            diff_files = [df.path for df in parse_unified_diff(raw_diff)][:20]
            prompt = (
                f"You are an Apache Seata-Go CI & Distributed Transaction Engineer.\n"
                f"Analyze the failing GitHub Actions CI check(s) on `{repo_full_name}` PR #{pr_number} ({pr_title}).\n"
                f"Changed files: {diff_files}\n\n"
                + "\n\n".join(fail_blocks)
                + f"\n\n### PR Diff (truncated to 10KB)\n{raw_diff[:10000]}\n\n"
                f"### Output Requirements (Concise Chinese Markdown)\n"
                f"1. **根因判断**：明确指出失败点（具体测试用例 / 文件与行号 / 是否与本 PR 改动直接相关，若日志不足则明确说明）。\n"
                f"2. **代码或配置调整建议**：给出可直接执行的修复代码片段或本地复现命令（如 `go test -race ...`）。\n"
                f"3. 简明扼要，不要废话，直接给结论与可操作建议。"
            )
            ai_msg = await llm.ainvoke(prompt)
            answer_md = str(ai_msg.content).strip()
        except Exception as exc:
            logger.warning("Proactive CI LLM diagnosis fallback for %s#%d: %s", repo_full_name, pr_number, exc)

    if not answer_md:
        pack = pack_registry.resolve_for_repo(repo_full_name, preferred_pack_id=repo_pack_id)
        lines = [f"检测到 **{len(enriched_failing)} 项** CI 失败（提交 `{(pr_head_sha or '')[:7]}`）："]
        for fc in enriched_failing[:6]:
            lines.append(f"- **`{fc.get('name')}`** (`{fc.get('conclusion')}`)：{fc.get('title') or '执行失败'}")
            if fc.get("summary"):
                lines.append(f"  ```text\n  {str(fc['summary'])[:600]}\n  ```")
        if pack.skills:
            lines.append(f"\n请结合 `{pack.manifest.name}` 规范检查本地 `go test -race` / `golangci-lint` / `license-eye`。")
        answer_md = "\n".join(lines)

    diag_record = {
        "status": "COMPLETED",
        "head_sha": pr_head_sha,
        "failing_fingerprint": fp,
        "markdown": answer_md,
        "model": model_used,
        "updated_at": datetime.now(UTC).isoformat(),
    }

    async with db.session() as save_session:
        pr_row = await save_session.get(PullRequestRecord, pr_id)
        if pr_row is not None:
            latest_ci = dict(pr_row.ci_summary_json or {})
            latest_ci["failing"] = enriched_failing
            latest_ci["ai_diagnosis"] = diag_record
            pr_row.ci_summary_json = latest_ci
            await save_session.flush()

    _ = timeline_data
    return diag_record
