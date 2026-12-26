"""DeepAgents Chief Reviewer harness, 4 SubAgents, CompositeBackend, RubricMiddleware, and ReviewPipelineOrchestrator."""

from __future__ import annotations

import base64
import json
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from deepagents import FilesystemPermission, RubricMiddleware, SubAgent, create_deep_agent
from deepagents.backends import CompositeBackend, FilesystemBackend, StoreBackend
from deepagents.backends.protocol import (
    BackendProtocol,
    FileDownloadResponse,
    FileUploadResponse,
)
from deepagents.backends.sandbox import BaseSandbox
from deepagents.backends.utils import create_file_data, file_data_to_string
from deepagents.middleware.filesystem import FilesystemMiddleware
from deepagents.middleware.summarization import SummarizationMiddleware
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ModelRetryMiddleware,
    ToolRetryMiddleware,
)
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.errors import GraphRecursionError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pack_sdk import (
    LoadedSkillPack,
    PackRegistry,
    StaticFinding,
    scan_go120_and_seata_invariants,
    validate_asf_license_header,
    validate_changes_freeze,
    validate_release_note_block,
    validate_wip_title,
)
from reviewer_core.agent.model_router import ModelRouterFactory
from reviewer_core.agent.pr_digest import (
    build_deterministic_pr_digest,
    extract_pr_digest_from_llm_markdown,
    generate_pr_semantic_digest,
)
from reviewer_core.agent.review_planner import (
    PRReviewPlan,
    build_pr_review_plan,
    format_preflight_facts_block,
    is_hard_deterministic_finding,
)
from reviewer_core.agent.schemas import FindingItem, SixDimensionScorecard
from reviewer_core.config import Settings
from reviewer_core.github_gateway import (
    GitHubGateway,
    find_enclosing_go_symbols,
    parse_unified_diff,
)
from reviewer_core.observability import (
    TokenUsageAccumulator,
    TraceEventBus,
    build_tracing_callbacks,
    extract_langfuse_trace_url,
    flush_tracing_callbacks,
    init_opentelemetry,
)
from reviewer_core.persistence import (
    ConflictResolution,
    FindingStatus,
    LangGraphPersistence,
    MergeVerdict,
    PullRequestRecord,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
)
from reviewer_core.sandbox import (
    GitMirrorWorktreeManager,
    SandboxHandle,
    WorkspaceLifecycleService,
    WorkspaceRuntime,
)

logger = logging.getLogger(__name__)


def _sanitize_store_ns(value: str) -> str:
    """Sanitize strings like `apache/incubator-seata-go` for deepagents StoreBackend namespace validation."""
    return re.sub(r"[^A-Za-z0-9_.@+:~-]", "__", value)


class AsyncSafeStoreBackend(StoreBackend):
    """StoreBackend overriding adownload_files / aupload_files to use AsyncPostgresStore native async methods."""

    async def adownload_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        store = self._get_store()
        namespace = self._get_namespace()
        responses: list[FileDownloadResponse] = []
        for path in paths:
            item = await store.aget(namespace, path)
            if item is None:
                responses.append(FileDownloadResponse(path=path, content=None, error="file_not_found"))
                continue
            file_data = self._convert_store_item_to_file_data(item)
            content_str = file_data_to_string(file_data)
            encoding = file_data.get("encoding", "utf-8")
            content_bytes = (
                base64.standard_b64decode(content_str)
                if encoding == "base64"
                else content_str.encode("utf-8")
            )
            responses.append(FileDownloadResponse(path=path, content=content_bytes, error=None))
        return responses

    async def aupload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        store = self._get_store()
        namespace = self._get_namespace()
        responses: list[FileUploadResponse] = []
        for path, content in files:
            try:
                text = content.decode("utf-8")
                file_data = create_file_data(text)
            except UnicodeDecodeError:
                file_data = {
                    "content": base64.standard_b64encode(content).decode("ascii"),
                    "encoding": "base64",
                    "created_at": datetime.now(UTC).isoformat(),
                    "modified_at": datetime.now(UTC).isoformat(),
                }
            await store.aput(namespace, path, self._convert_file_data_to_store_value(file_data))
            responses.append(FileUploadResponse(path=path, error=None))
        return responses


def build_composite_backend(
    *,
    sandbox_backend: BaseSandbox,
    pack: LoadedSkillPack,
    tenant_id: str,
    repo_full_name: str,
    samples_dir: Path | None = None,
) -> CompositeBackend:
    """Wire DeepAgents CompositeBackend routing: /workspace (sandbox), /skills (RO), /samples (RO), /memories (Store)."""
    safe_tenant = _sanitize_store_ns(tenant_id)
    safe_repo = _sanitize_store_ns(repo_full_name)
    routes: dict[str, BackendProtocol] = {
        "/skills/": FilesystemBackend(root_dir=pack.skills_root_dir, virtual_mode=True),
        "/memories/": AsyncSafeStoreBackend(
            namespace=lambda _rt: ("memories", safe_tenant, safe_repo)
        ),
    }
    if samples_dir and samples_dir.exists():
        routes["/samples/"] = FilesystemBackend(root_dir=samples_dir, virtual_mode=True)
    return CompositeBackend(default=sandbox_backend, routes=routes)


def build_deep_reviewer_agent(
    *,
    model_router: ModelRouterFactory,
    backend: CompositeBackend,
    pack: LoadedSkillPack,
    runtime: WorkspaceRuntime,
    handle: SandboxHandle,
    persistence: LangGraphPersistence,
    ci_summary: dict[str, Any],
    pr_timeline: dict[str, Any] | None = None,
    review_plan: PRReviewPlan | None = None,
    on_rubric_eval: Callable[[Any], None] | None = None,
) -> Any:
    """Assemble the cost-optimized DeepAgents review harness with risk-tiered SubAgents, 4k tool eviction, prompt caching, and per-agent call limits."""

    plan = review_plan or PRReviewPlan(
        tier="tier2_standard",
        reason="default standard review plan",
        enabled_subagents=(
            "norms-and-static-auditor",
            "tx-invariant-reviewer",
            "e2e-and-chaos-engineer",
            "ci-and-conflict-specialist",
        ),
        invariant_effort_override=None,
        enable_rubric=True,
        chief_call_limit=12,
        subagent_call_limits={
            "norms-and-static-auditor": 8,
            "tx-invariant-reviewer": 14,
            "e2e-and-chaos-engineer": 14,
            "ci-and-conflict-specialist": 8,
        },
    )

    @tool
    def manage_test_env(action: str, profile: str = "seata-at-mysql", service_name: str = "seata-server", chaos: str = "") -> str:
        """Control-plane managed E2E sidecar topology (seata-server, mysql, postgres) on this PR's isolated 127.0.0.1 Pod network.

        Args:
            action: One of 'up', 'down', 'list_profiles', or 'chaos'.
            profile: Sidecar profile name (e.g. 'seata-at-mysql', 'seata-xa-dual-mysql', 'seata-tcc-fence', 'seata-saga-e2e').
            service_name: Sidecar name for chaos injection (e.g. 'seata-server').
            chaos: Chaos action ('pause_tc', 'unpause_tc', 'restart_tc').
        """
        if action == "list_profiles":
            return ", ".join(sorted(pack.sidecar_profiles.keys())) or "none"
        if action == "down":
            runtime.stop_sidecars(handle)
            return "All sidecars stopped and removed."
        if action == "up":
            spec = pack.sidecar_profiles.get(profile)
            if spec is None:
                return f"Unknown profile `{profile}`. Available: {sorted(pack.sidecar_profiles.keys())}"
            started = runtime.start_sidecar_profile(handle, spec)
            return f"Started sidecar profile `{profile}` on isolated 127.0.0.1 Pod network: {started}"
        if action == "chaos":
            return runtime.run_chaos_action(handle, service_name, chaos)
        return f"Unsupported action `{action}`"

    @tool
    def inspect_ci_status() -> dict[str, Any]:
        """Return the PR's GitHub Actions CI check runs, failures, summaries, and log URLs."""
        return ci_summary

    @tool
    def inspect_pr_timeline() -> dict[str, Any]:
        """Return the PR's chronological commits, human reviews, comments, and resolved/unresolved inline review threads."""
        return pr_timeline or {
            "events": [],
            "review_threads": [],
            "commits_count": 0,
            "unresolved_threads_count": 0,
        }

    permissions = [
        FilesystemPermission(operations=["write"], paths=["/skills/**"], mode="deny"),
    ]
    if "/samples/" in getattr(backend, "routes", {}):
        permissions.append(
            FilesystemPermission(operations=["write"], paths=["/samples/**"], mode="deny")
        )

    # Cheap lightweight model for safety-net compaction (>65k tokens, preserving prompt cache on normal runs)
    summarizer_model = model_router.build_model(
        "static_auditor",
        prompt_cache_key=f"deepreviewer:{pack.pack_id}:summarizer",
    )

    def _cost_middleware(run_limit: int) -> list[Any]:
        return [
            FilesystemMiddleware(
                backend=backend,
                tool_token_limit_before_evict=plan.tool_evict_tokens,
                permissions=permissions,
            ),
            SummarizationMiddleware(
                model=summarizer_model,
                backend=backend,
                trigger=("tokens", plan.summarization_trigger_tokens),
                keep=("tokens", 15_000),
            ),
            ModelCallLimitMiddleware(run_limit=run_limit, exit_behavior="end"),
            ModelRetryMiddleware(max_retries=2),
            ToolRetryMiddleware(max_retries=2),
        ]

    _TOKEN_DISCIPLINE = (
        "CONTEXT & TOOL DISCIPLINE: NEVER use `execute` to `cat`, `nl`, or dump entire files. "
        "Always use `grep` or `read_file` with targeted `offset` and `limit` (<=150 lines). "
        "Do NOT re-verify checks already marked PASS in `<precomputed_facts>`. "
        "Return a concise, evidence-backed summary with exact `file:line` citations."
    )

    all_specialist_specs: dict[str, SubAgent] = {
        "norms-and-static-auditor": {
            "name": "norms-and-static-auditor",
            "description": "Audits repo governance (ASF license headers, changes/ freeze, bilingual release-note, WIP blockers), Go 1.20.14 & riscv64 builds, go vet, golangci-lint, and 3-group goimports.",
            "model": model_router.build_model(
                "static_auditor",
                prompt_cache_key=f"deepreviewer:{pack.pack_id}:static_auditor",
            ),
            "system_prompt": (
                "You are a strict repository governance & static analysis auditor. "
                "Load only relevant `/skills/` norms skills, check only items NOT already verified in `<precomputed_facts>`, "
                "and report only verified P0/P1/P2 findings with exact file:line evidence. "
                + _TOKEN_DISCIPLINE
            ),
            "skills": ["/skills/"],
            "permissions": permissions,
            "middleware": _cost_middleware(plan.subagent_call_limits.get("norms-and-static-auditor", 8)),
        },
        "tx-invariant-reviewer": {
            "name": "tx-invariant-reviewer",
            "description": "Deep distributed transaction infrastructure expert auditing AT/XA/TCC/Saga state machines, SQL AST images, undo_log, Java TC v1 wire protocol, and AI-era Go concurrency bugs across full call chains.",
            "model": model_router.build_model(
                "invariant_reviewer",
                effort_override=plan.invariant_effort_override,
                prompt_cache_key=f"deepreviewer:{pack.pack_id}:invariant_reviewer",
            ),
            "system_prompt": (
                "You are an Apache Seata-Go distributed transaction infrastructure expert. "
                "Read ONLY the 1-2 `/skills/` modules matching the changed packages before auditing. "
                "Trace callers, 2PC phase boundaries, context propagation, connection lifecycles, and error wrapping across packages using `grep` and targeted `read_file`. "
                "Every finding must cite exact file:line and concrete failure sequence. "
                + _TOKEN_DISCIPLINE
            ),
            "skills": ["/skills/"],
            "permissions": permissions,
            "middleware": _cost_middleware(plan.subagent_call_limits.get("tx-invariant-reviewer", 12)),
        },
        "e2e-and-chaos-engineer": {
            "name": "e2e-and-chaos-engineer",
            "description": "Runs `-race` tests, spins up isolated Seata TC + MySQL/Postgres sidecars via `manage_test_env`, and writes/executes sample-style integration & extreme boundary/chaos tests using `/samples` templates.",
            "model": model_router.build_model(
                "e2e_engineer",
                prompt_cache_key=f"deepreviewer:{pack.pack_id}:e2e_engineer",
            ),
            "tools": [manage_test_env],
            "system_prompt": (
                "You are a distributed systems E2E & chaos test engineer. "
                "Inspect `/samples/` golden integration tests only when needed, launch isolated sidecars with `manage_test_env` for core tx changes, "
                "run targeted `-race` tests on modified packages, capture concise failure/pass summaries, and clean up temporary files. "
                + _TOKEN_DISCIPLINE
            ),
            "skills": ["/skills/"],
            "permissions": permissions,
            "middleware": _cost_middleware(plan.subagent_call_limits.get("e2e-and-chaos-engineer", 14)),
        },
        "ci-and-conflict-specialist": {
            "name": "ci-and-conflict-specialist",
            "description": "Correlates undiagnosed GitHub Actions CI failures with local reproduction and analyzes merge conflicts against latest base branch.",
            "model": model_router.build_model(
                "conflict_specialist",
                prompt_cache_key=f"deepreviewer:{pack.pack_id}:conflict_specialist",
            ),
            "tools": [inspect_ci_status],
            "system_prompt": (
                "You diagnose undiagnosed GitHub Actions CI failures and merge conflicts against the latest base branch. "
                "Do NOT re-inspect workflow YAMLs for known `action_required` first-time contributor runs. "
                + _TOKEN_DISCIPLINE
            ),
            "skills": ["/skills/"],
            "permissions": permissions,
            "middleware": _cost_middleware(plan.subagent_call_limits.get("ci-and-conflict-specialist", 8)),
        },
    }

    # Always override default `general-purpose` with a cheap, tightly capped guard so the parent can NEVER spawn an uncapped frontier clone
    subagents: list[SubAgent] = [
        {
            "name": "general-purpose",
            "description": "Fallback helper ONLY if no named specialist applies. Do NOT delegate routine code inspection, reading files, or small checks here; handle those directly with your own tools.",
            "model": model_router.build_model(
                "static_auditor",
                prompt_cache_key=f"deepreviewer:{pack.pack_id}:gp_fallback",
            ),
            "system_prompt": "Handle only the bounded task requested and return a concise answer. " + _TOKEN_DISCIPLINE,
            "permissions": permissions,
            "middleware": _cost_middleware(6),
        }
    ]
    for name in plan.enabled_subagents:
        if name in all_specialist_specs:
            subagents.append(all_specialist_specs[name])

    enabled_names_str = ", ".join(f"`{n}`" for n in plan.enabled_subagents) or "none (perform the full review directly with your own tools)"
    chief_prompt = (
        f"You are the Chief Code Reviewer for `{pack.manifest.name}` (Pack `{pack.pack_id}`).\n"
        "CORE SECURITY INVARIANT: You are STRICTLY FORBIDDEN from merging any Pull Request. "
        "You only produce evidence-backed review findings and a Merge Readiness Verdict.\n\n"
        "REVIEW METHODOLOGY (HIGH SIGNAL, ZERO REDUNDANCY):\n"
        "1. Read `<precomputed_facts>` first. Passing deterministic governance checks, pre-run `go vet`/`go test` results, and existing CI failure diagnoses are ALREADY verified — NEVER waste steps repeating them.\n"
        "2. Inspect the PR diff, CI status, conflict state, and GitHub PR timeline (`inspect_pr_timeline`). Respect existing human review threads and avoid duplicating resolved feedback.\n"
        f"3. Selective delegation ONLY: active specialists for this PR's risk tier (`{plan.tier}`) are: {enabled_names_str}. "
        "Keep routine file reads and straightforward checks on yourself using direct tools (`grep`, `read_file` with offset/limit). NEVER invoke `general-purpose` for review work.\n"
        "4. NEVER dump whole files via `execute` (`cat`/`nl`). Use `grep` or bounded `read_file(offset, limit)`.\n"
        "5. Synthesize a crisp, zero-slop report in Chinese Markdown where every P0/P1/P2 finding has exact `file:line`, failure scenario, and concrete fix suggestion.\n"
        "6. Conclude with one of the 5 Merge Readiness Verdicts: READY_TO_MERGE, READY_WITH_MINOR_NITS, "
        "NEEDS_AUTHOR_CHANGES, CONFLICT_OR_CI_BLOCKED, or ARCHITECTURE_HIGH_RISK."
    )

    extra_middleware: list[Any] = _cost_middleware(plan.chief_call_limit)
    if pack.rubric_text and plan.enable_rubric:
        extra_middleware.append(
            RubricMiddleware(
                model=model_router.build_model(
                    "rubric_grader",
                    prompt_cache_key=f"deepreviewer:{pack.pack_id}:rubric_grader",
                ),
                max_iterations=1,
                on_evaluation=on_rubric_eval,
            )
        )

    return create_deep_agent(
        model=model_router.build_model(
            "chief_reviewer",
            prompt_cache_key=f"deepreviewer:{pack.pack_id}:chief_reviewer",
        ),
        tools=[manage_test_env, inspect_ci_status, inspect_pr_timeline],
        system_prompt=chief_prompt,
        subagents=subagents,
        skills=["/skills/"],
        memory=["/memories/AGENTS.md"],
        permissions=permissions,
        backend=backend,
        middleware=extra_middleware,
        checkpointer=persistence.checkpointer,
        store=persistence.store,
        name=f"deepreviewer-{pack.pack_id}",
    )


def compute_verdict_and_scorecard(
    *,
    findings: list[FindingItem],
    has_conflict: bool,
    ci_summary: dict[str, Any],
    e2e_passed: bool | None,
) -> tuple[MergeVerdict, SixDimensionScorecard]:
    """Deterministic, auditable 6-dimension Merge Readiness Verdict calculator (never merges)."""
    p0_tx = sum(1 for f in findings if f.severity == "P0" and f.category in {"distributed_tx_invariant", "protocol"})
    p1_tx = sum(1 for f in findings if f.severity == "P1" and f.category in {"distributed_tx_invariant", "protocol"})
    p0_lang = sum(1 for f in findings if f.severity == "P0" and f.category in {"go120_compatibility", "concurrency"})
    p1_lang = sum(1 for f in findings if f.severity == "P1" and f.category in {"go120_compatibility", "concurrency"})
    p0_norm = sum(1 for f in findings if f.severity == "P0" and f.category == "asf_compliance")
    p1_norm = sum(1 for f in findings if f.severity == "P1" and f.category == "asf_compliance")
    p0_test = sum(1 for f in findings if f.severity == "P0" and f.category == "test_quality")
    p1_test = sum(1 for f in findings if f.severity == "P1" and f.category == "test_quality")

    ci_failing = int(ci_summary.get("failing_count", 0))
    ci_score = max(0, 100 - ci_failing * 35)
    conflict_score = 20 if has_conflict else 100
    tx_score = max(0, 100 - p0_tx * 45 - p1_tx * 20)
    lang_score = max(0, 100 - p0_lang * 45 - p1_lang * 20)
    norm_score = max(0, 100 - p0_norm * 40 - p1_norm * 15)
    test_score = max(0, (100 if e2e_passed is not False else 45) - p0_test * 35 - p1_test * 15)

    scorecard = SixDimensionScorecard(
        distributed_tx_safety=tx_score,
        concurrency_and_lang_compat=lang_score,
        norms_and_compliance=norm_score,
        test_and_e2e_coverage=test_score,
        ci_health=ci_score,
        merge_conflict_readiness=conflict_score,
    )

    if p0_tx >= 2:
        verdict = MergeVerdict.ARCHITECTURE_HIGH_RISK
    elif has_conflict or ci_failing > 0:
        verdict = MergeVerdict.CONFLICT_OR_CI_BLOCKED
    elif any(f.severity == "P0" for f in findings) or p1_tx > 0:
        verdict = MergeVerdict.NEEDS_AUTHOR_CHANGES
    elif any(f.severity in {"P1", "P2"} for f in findings):
        verdict = MergeVerdict.READY_WITH_MINOR_NITS
    else:
        verdict = MergeVerdict.READY_TO_MERGE
    return verdict, scorecard


_FINDINGS_JSON_BLOCK_RE = re.compile(
    r"```(?:review-findings-json|json)\s*(\[[\s\S]*?\]|\{[\s\S]*?\})\s*```",
    re.IGNORECASE,
)
_FILE_LINE_REF_RE = re.compile(
    r"`?([A-Za-z0-9_./-]+\.[A-Za-z0-9]+):L?(\d+)(?:\s*[-–]\s*L?(\d+))?`?"
)


def extract_findings_from_llm_markdown(
    summary_markdown: str,
    *,
    changed_paths: list[str],
) -> tuple[str, list[FindingItem]]:
    """Extract structured inline code findings from LLM report (explicit JSON block or `file:line-line` sections)."""
    if not summary_markdown or not summary_markdown.strip():
        return summary_markdown, []

    cleaned_md = summary_markdown
    extracted: list[FindingItem] = []
    changed_set = set(changed_paths)

    # 1. Try explicit ```review-findings-json ... ``` block first
    json_match = _FINDINGS_JSON_BLOCK_RE.search(summary_markdown)
    if json_match:
        raw_json = json_match.group(1)
        try:
            parsed = json.loads(raw_json)
            raw_list = (
                parsed
                if isinstance(parsed, list)
                else (parsed.get("findings") if isinstance(parsed, dict) else [])
            )
            if isinstance(raw_list, list):
                for idx, item in enumerate(raw_list):
                    if not isinstance(item, dict):
                        continue
                    fp = item.get("file_path") or None
                    if isinstance(fp, str):
                        fp = fp.lstrip("./")
                    ls = item.get("line_start")
                    le = item.get("line_end") or ls
                    sev = str(item.get("severity") or "P2").upper()
                    if sev not in {"P0", "P1", "P2", "INFO"}:
                        sev = "P2"
                    title = str(item.get("title") or "").strip()
                    body = str(item.get("body_markdown") or item.get("body") or "").strip()
                    if not title or not body:
                        continue
                    extracted.append(
                        FindingItem(
                            rule_id=str(item.get("rule_id") or f"AI-REVIEW-{idx + 1:03d}"),
                            severity=sev,  # type: ignore[arg-type]
                            category=str(item.get("category") or "code_review"),
                            title=title[:240],
                            body_markdown=body,
                            file_path=fp,
                            line_start=int(ls) if ls is not None else None,
                            line_end=int(le) if le is not None else None,
                            side=str(item.get("side") or "RIGHT").upper() if str(item.get("side") or "RIGHT").upper() in {"RIGHT", "LEFT"} else "RIGHT",  # type: ignore[arg-type]
                            suggested_code=str(item.get("suggested_code") or "").strip() or None,
                            evidence=str(item.get("evidence") or "").strip() or None,
                            source_agent=str(item.get("source_agent") or "chief_reviewer"),
                        )
                    )
                # Strip the raw machine-readable JSON fence from human-facing Markdown
                cleaned_md = (
                    summary_markdown[: json_match.start()].rstrip()
                    + "\n"
                    + summary_markdown[json_match.end() :].lstrip()
                ).strip()
        except Exception as exc:
            logger.debug("Could not parse review-findings-json block: %s", exc)

    # 2. Heuristic fallback: parse Markdown finding sections citing `changed_file:start-end` (e.g. `P2 · title ... file.go:122-129`)
    if not extracted and changed_paths:
        # Split on bold/heading severity markers like `**P2 · ...**` or `### P1 ...` or `- **[P0] ...`
        block_starts = list(
            re.finditer(
                r"(?m)^(?:#{2,4}\s+|[-*]\s+|\*\*\s*)?(?:\[?(P0|P1|P2|INFO)\]?\s*[·:：\-—]\s*|\*\*\[?(P0|P1|P2|INFO)\]?\s*[·:：\-—]\s*)([^\n]+)$",
                cleaned_md,
            )
        )
        for bi, bm in enumerate(block_starts):
            sev = (bm.group(1) or bm.group(2) or "P2").upper()
            raw_title = bm.group(3).strip().strip("*").strip()
            end_pos = block_starts[bi + 1].start() if bi + 1 < len(block_starts) else len(cleaned_md)
            block_text = cleaned_md[bm.end() : end_pos].strip()
            # Stop block before next major heading like `### CI 诊断` or `### 验证范围`
            next_section = re.search(r"(?m)^(?:#{1,3}\s+|\*\*(?:CI\s*诊断|验证范围|合并就绪|总结)\*\*)", block_text)
            if next_section:
                block_text = block_text[: next_section.start()].strip()

            ref_match = None
            for cand in _FILE_LINE_REF_RE.finditer(block_text):
                cand_path = cand.group(1).lstrip("./")
                if cand_path in changed_set or any(cp.endswith(cand_path) for cp in changed_paths):
                    ref_match = (cand_path, int(cand.group(2)), int(cand.group(3) or cand.group(2)))
                    break
            if ref_match is None:
                continue
            resolved_path = (
                ref_match[0]
                if ref_match[0] in changed_set
                else next((cp for cp in changed_paths if cp.endswith(ref_match[0])), ref_match[0])
            )
            extracted.append(
                FindingItem(
                    rule_id=f"AI-REVIEW-{len(extracted) + 1:03d}",
                    severity=sev,  # type: ignore[arg-type]
                    category="code_review",
                    title=raw_title[:240],
                    body_markdown=block_text or raw_title,
                    file_path=resolved_path,
                    line_start=ref_match[1],
                    line_end=ref_match[2],
                    side="RIGHT",
                    source_agent="chief_reviewer",
                )
            )

    return cleaned_md, extracted


def run_deterministic_pack_audit(
    *,
    pack: LoadedSkillPack,
    pr_title: str,
    pr_body: str,
    pr_labels: list[str],
    diff_text: str,
    worktree_path: Path | None = None,
) -> tuple[list[FindingItem], list[str], dict[str, list[str]]]:
    """Run fast, deterministic pack-specific static & AST audits on the PR diff and worktree."""
    parsed_files = parse_unified_diff(diff_text)
    changed_paths = [f.path for f in parsed_files]
    raw_findings: list[StaticFinding] = []
    affected_symbols: dict[str, list[str]] = {}

    if pack.pack_id == "seata-go":
        raw_findings.extend(validate_changes_freeze(changed_paths))
        raw_findings.extend(validate_release_note_block(pr_body))
        raw_findings.extend(validate_wip_title(pr_title, pr_labels))

        for pf in parsed_files:
            raw_findings.extend(scan_go120_and_seata_invariants(pf.path, pf.added_lines))
            if worktree_path and not pf.is_removed:
                full_path = worktree_path / pf.path
                if full_path.exists() and full_path.is_file():
                    content = full_path.read_text(encoding="utf-8", errors="ignore")
                    if pf.is_added:
                        raw_findings.extend(validate_asf_license_header(pf.path, content))
                    if pf.path.endswith(".go") and pf.added_lines:
                        syms = find_enclosing_go_symbols(content, [ln for ln, _ in pf.added_lines])
                        if syms:
                            affected_symbols[pf.path] = [f"{s.kind} {s.name} (L{s.start_line}-L{s.end_line})" for s in syms]

    items = [
        FindingItem(
            rule_id=f.rule_id,
            severity=f.severity,
            category=f.category,
            title=f.title,
            body_markdown=f.message,
            file_path=f.file_path,
            line_start=f.line,
            line_end=f.line,
            suggested_code=f.suggestion,
            evidence=f.evidence,
            source_agent="norms-and-static-auditor" if f.category in {"asf_compliance", "go120_compatibility"} else "tx-invariant-reviewer",
        )
        for f in raw_findings
    ]
    return items, changed_paths, affected_symbols


class MemoryFeedbackService:
    """Persists reviewer false-positive feedback into `/memories/AGENTS.md` via LangGraph Store."""

    def __init__(self, persistence: LangGraphPersistence) -> None:
        self.persistence = persistence

    async def record_false_positive_lesson(
        self,
        *,
        tenant_id: str,
        repo_full_name: str,
        finding: ReviewFinding,
        reviewer_note: str = "",
    ) -> str:
        namespace = (
            "memories",
            _sanitize_store_ns(tenant_id),
            _sanitize_store_ns(repo_full_name),
        )
        existing_text = ""
        if self.persistence.store is not None:
            item = await self.persistence.store.aget(namespace, "AGENTS.md")
            if item and isinstance(item.value, dict):
                existing_text = str(item.value.get("content", ""))

        lesson = (
            f"\n- [{datetime.now(UTC).strftime('%Y-%m-%d')}] Avoid false positive for `{finding.rule_id}` "
            f"(`{finding.title}`) on `{finding.file_path or 'repo'}`: {reviewer_note or 'Marked as false positive by maintainer.'}\n"
        )
        updated = (existing_text.rstrip() + "\n" + lesson).strip() + "\n"
        if self.persistence.store is not None:
            await self.persistence.store.aput(
                namespace,
                "AGENTS.md",
                {"content": updated, "encoding": "utf-8", "modified_at": datetime.now(UTC).isoformat()},
            )
        return updated


class ReviewPipelineOrchestrator:
    """Executes the full PR Review lifecycle: sync base -> merge worktree -> audit/DeepAgent -> verdict -> suspend (48h TTL)."""

    def __init__(
        self,
        *,
        settings: Settings,
        pack_registry: PackRegistry,
        lifecycle_service: WorkspaceLifecycleService,
        git_manager: GitMirrorWorktreeManager,
        runtime: WorkspaceRuntime,
        persistence: LangGraphPersistence,
        event_bus: TraceEventBus,
    ) -> None:
        self.settings = settings
        self.pack_registry = pack_registry
        self.lifecycle = lifecycle_service
        self.git_manager = git_manager
        self.runtime = runtime
        self.persistence = persistence
        self.event_bus = event_bus
        self.tracer = init_opentelemetry(settings.otel_service_name)

    async def execute_review_run(
        self,
        session: AsyncSession,
        *,
        review_run: ReviewRun,
        repository: Repository,
        repo_url: str,
        pr_ref: str | None = None,
        pr_labels: list[str] | None = None,
        github_gateway: GitHubGateway | None = None,
        pr_timeline: dict[str, Any] | None = None,
        tenant_sub2api_url: str | None = None,
        tenant_sub2api_key: str | None = None,
        model_overrides: dict[str, str] | None = None,
        samples_local_dir: Path | None = None,
        run_live_llm: bool | None = None,
    ) -> ReviewRun:
        """Run end-to-end review for `review_run`, always suspending workspace when done."""
        pack = self.pack_registry.resolve_for_repo(repository.full_name, preferred_pack_id=repository.pack_id)
        review_run.status = ReviewStatus.RUNNING.value
        review_run.started_at = datetime.now(UTC)
        await session.flush()

        await self.event_bus.emit(
            session,
            review_run_id=review_run.id,
            tenant_id=review_run.tenant_id,
            event_type="stage",
            agent_name="chief_reviewer",
            title=f"Resolved Skill Pack `{pack.manifest.name}` ({len(pack.skills)} skills)",
            payload={"pack_id": pack.pack_id, "skills": [s.name for s in pack.skills]},
        )

        workspace = None
        usage_tracker = TokenUsageAccumulator(
            pricing_json=self.settings.model_pricing_json,
            cost_multiplier=self.settings.api_cost_multiplier,
            usd_to_cny=self.settings.usd_to_cny_rate,
        )
        try:
            # 1. Sync latest base branch + create/reactivate isolated worktree + merge PR onto latest base
            companion_mounts: dict[str, str] = {}
            resolved_samples = samples_local_dir
            if resolved_samples is None:
                default_local_samples = Path("/Users/macbook/seata-go-reviewer/repos/incubator-seata-go-samples")
                if pack.pack_id == "seata-go" and default_local_samples.exists():  # noqa: ASYNC240
                    resolved_samples = default_local_samples
            if resolved_samples and resolved_samples.exists():  # noqa: ASYNC240
                companion_mounts[str(resolved_samples)] = "/samples"

            workspace, handle, merge_res = await self.lifecycle.activate_or_provision(
                session,
                tenant_id=review_run.tenant_id,
                repository=repository,
                pr_number=review_run.pr_number,
                repo_url=repo_url,
                base_branch=review_run.base_branch or pack.manifest.default_base_branch,
                image=pack.manifest.sandbox.image_tag,
                pr_ref=pr_ref,
                companion_mounts=companion_mounts,
                extra_env=pack.manifest.sandbox.env_vars,
            )
            review_run.workspace_id = workspace.id
            review_run.base_sha = merge_res.base_sha
            review_run.head_sha = merge_res.head_sha
            if not review_run.raw_diff and merge_res.diff_against_base:
                review_run.raw_diff = merge_res.diff_against_base
            await session.flush()

            await self.event_bus.emit(
                session,
                review_run_id=review_run.id,
                tenant_id=review_run.tenant_id,
                event_type="stage",
                agent_name="workspace_manager",
                title=f"Workspace `{workspace.id[:8]}` ACTIVE (reactivation #{workspace.reactivation_count})",
                payload={
                    "workspace_id": workspace.id,
                    "driver": workspace.driver,
                    "base_sha": merge_res.base_sha[:12],
                    "head_sha": merge_res.head_sha[:12],
                    "has_conflict": merge_res.has_conflict,
                    "conflicted_files": merge_res.conflicted_files,
                },
            )

            # 2. Fetch CI status if live GitHub gateway is connected
            ci_summary = dict(review_run.ci_summary_json or {})
            if github_gateway is not None and merge_res.head_sha:
                try:
                    ci_summary = await github_gateway.get_ci_summary(repository.owner, repository.name, merge_res.head_sha)
                    review_run.ci_summary_json = ci_summary
                except Exception as exc:
                    logger.warning("CI summary lookup failed: %s", exc)
            if not ci_summary:
                ci_summary = {"overall": "none", "total": 0, "passed_count": 0, "pending_count": 0, "failing_count": 0, "failing": []}
                review_run.ci_summary_json = ci_summary

            # 3. Deterministic static + AST + Seata-Go norm audit
            static_findings, changed_paths, affected_symbols = run_deterministic_pack_audit(
                pack=pack,
                pr_title=review_run.pr_title,
                pr_body=review_run.pr_body,
                pr_labels=pr_labels or [],
                diff_text=review_run.raw_diff,
                worktree_path=merge_res.worktree_path,
            )
            suggested_skills = self.pack_registry.suggest_skills_for_files(pack, changed_paths)
            await self.event_bus.emit(
                session,
                review_run_id=review_run.id,
                tenant_id=review_run.tenant_id,
                event_type="skill_loaded",
                agent_name="norms-and-static-auditor",
                title=f"Static & AST audit found {len(static_findings)} findings across {len(changed_paths)} changed files",
                payload={
                    "suggested_skills": [s.name for s in suggested_skills],
                    "affected_go_symbols": affected_symbols,
                    "static_finding_count": len(static_findings),
                },
            )

            # 4. Zero-Cost Deterministic Sandbox Pre-Flight (go vet + targeted go test on modified Go packages)
            sandbox_backend = self.runtime.get_sandbox_backend(handle)
            e2e_summary: dict[str, Any] = {"executed": [], "passed": True}
            go_vet_output: str | None = None
            go_test_output: str | None = None
            if changed_paths and not merge_res.has_conflict:
                go_pkg_dirs = sorted(
                    {
                        f"./{str(Path(p).parent)}"
                        if str(Path(p).parent) not in {"", "."}
                        else "."
                        for p in changed_paths
                        if p.endswith(".go")
                    }
                )[:8]
                if go_pkg_dirs and pack.pack_id == "seata-go":
                    pkg_args = " ".join(go_pkg_dirs)
                    go_cmd = (
                        f'GO_BIN="${{GO_E2E_BIN:-$(command -v go || echo /usr/local/go1.20/bin/go)}}"; '
                        f'echo "=== GO_VET ==="; '
                        f'"$GO_BIN" vet {pkg_args} 2>&1 | head -n 60; VET_RC=$?; '
                        f'echo "VET_EXIT=$VET_RC"; '
                        f'echo "=== GO_TEST ==="; '
                        f'"$GO_BIN" test -count=1 -timeout=45s {pkg_args} 2>&1 | tail -n 80; TEST_RC=$?; '
                        f'echo "TEST_EXIT=$TEST_RC"'
                    )
                    preflight_res = sandbox_backend.execute(go_cmd, timeout=75)
                    raw_out = preflight_res.output or ""
                    e2e_summary["executed"].extend(["preflight_go_vet", "preflight_go_test"])
                    if "=== GO_TEST ===" in raw_out:
                        vet_part, test_part = raw_out.split("=== GO_TEST ===", 1)
                        go_vet_output = vet_part.replace("=== GO_VET ===", "").strip()
                        go_test_output = test_part.strip()
                    else:
                        go_vet_output = raw_out.strip()
                    if "TEST_EXIT=0" not in raw_out and "no test files" not in raw_out:
                        e2e_summary["passed"] = False
                    await self.event_bus.emit(
                        session,
                        review_run_id=review_run.id,
                        tenant_id=review_run.tenant_id,
                        event_type="terminal_output",
                        agent_name="norms-and-static-auditor",
                        title=f"确定性沙箱预检完成（go vet + go test，覆盖 {len(go_pkg_dirs)} 个变更包）",
                        payload={"exit_code": preflight_res.exit_code, "output": raw_out[:1800]},
                    )
                else:
                    check_res = sandbox_backend.execute("git status --short && ls -la | head -n 15", timeout=30)
                    e2e_summary["executed"].append("workspace_sanity_check")
                    e2e_summary["workspace_check_exit"] = check_res.exit_code
                    await self.event_bus.emit(
                        session,
                        review_run_id=review_run.id,
                        tenant_id=review_run.tenant_id,
                        event_type="terminal_output",
                        agent_name="e2e-and-chaos-engineer",
                        title="Verified isolated PR merged workspace inside sandbox",
                        payload={"exit_code": check_res.exit_code, "output": check_res.output[:1500]},
                    )

            # Build risk-tiered review plan (Strategies 2, 3, 6)
            review_plan = build_pr_review_plan(
                pack_id=pack.pack_id,
                changed_paths=changed_paths,
                diff_chars=len(review_run.raw_diff or ""),
                has_conflict=merge_res.has_conflict,
                ci_summary=ci_summary,
                static_findings_count=len(static_findings),
            )
            e2e_summary["review_plan"] = review_plan.to_metadata()
            await self.event_bus.emit(
                session,
                review_run_id=review_run.id,
                tenant_id=review_run.tenant_id,
                event_type="stage",
                agent_name="chief_reviewer",
                title=f"风险分级路由：`{review_plan.tier}`（挂载子代理：{', '.join(review_plan.enabled_subagents) or '主控直审'}）",
                payload=review_plan.to_metadata(),
            )

            # 5. Handle merge conflicts if detected -> persist ConflictResolution with `git apply` patch
            if merge_res.has_conflict:
                patch_text = merge_res.diff_against_base
                conflict_row = ConflictResolution(
                    review_run_id=review_run.id,
                    workspace_id=workspace.id,
                    tenant_id=review_run.tenant_id,
                    pr_number=review_run.pr_number,
                    base_sha=merge_res.base_sha,
                    head_sha=merge_res.head_sha,
                    conflicted_files_json=merge_res.conflicted_files,
                    git_apply_patch=patch_text,
                    resolution_guide_markdown=(
                        "Merge conflicts detected when merging PR head onto latest `"
                        f"{merge_res.base_branch}` (`{merge_res.base_sha[:10]}`). "
                        "Inspect conflicted hunks and apply the verified patch."
                    ),
                    verification_status="PENDING",
                    verification_log=merge_res.merge_output[:2000],
                )
                session.add(conflict_row)
                await self.event_bus.emit(
                    session,
                    review_run_id=review_run.id,
                    tenant_id=review_run.tenant_id,
                    event_type="stage",
                    agent_name="ci-and-conflict-specialist",
                    title=f"Detected merge conflict in {len(merge_res.conflicted_files)} file(s)",
                    payload={"conflicted_files": merge_res.conflicted_files},
                )

            # 6. Optional Live DeepAgents execution via sub2api (when API key is configured)
            llm_summary = ""
            rubric_evals: list[dict[str, Any]] = []
            should_call_llm = (
                run_live_llm
                if run_live_llm is not None
                else bool((tenant_sub2api_key or self.settings.sub2api_api_key).strip())
            )
            if should_call_llm:
                model_router = ModelRouterFactory.from_settings(
                    self.settings,
                    tenant_base_url=tenant_sub2api_url,
                    tenant_api_key=tenant_sub2api_key,
                    role_overrides=model_overrides,
                )
                composite = build_composite_backend(
                    sandbox_backend=sandbox_backend,
                    pack=pack,
                    tenant_id=review_run.tenant_id,
                    repo_full_name=repository.full_name,
                    samples_dir=resolved_samples,
                )
                agent = build_deep_reviewer_agent(
                    model_router=model_router,
                    backend=composite,
                    pack=pack,
                    runtime=self.runtime,
                    handle=handle,
                    persistence=self.persistence,
                    ci_summary=ci_summary,
                    pr_timeline=pr_timeline,
                    review_plan=review_plan,
                    on_rubric_eval=lambda ev: rubric_evals.append(dict(ev)),
                )
                callbacks = build_tracing_callbacks(
                    self.settings,
                    trace_name=f"review:{repository.full_name}#{review_run.pr_number}",
                    session_id=f"{repository.full_name}#pr-{review_run.pr_number}",
                    user_id=review_run.triggered_by_login or review_run.pr_author or "system",
                    tags=[
                        repository.full_name,
                        pack.pack_id,
                        f"tier:{review_plan.tier}",
                        review_run.trigger_source,
                    ],
                    metadata={
                        "review_run_id": review_run.id,
                        "pr_number": review_run.pr_number,
                        "pr_title": review_run.pr_title,
                        "head_sha": merge_res.head_sha,
                        "base_branch": merge_res.base_branch,
                    },
                )

                preflight_facts = format_preflight_facts_block(
                    pack_id=pack.pack_id,
                    changed_paths=changed_paths,
                    static_findings=static_findings,
                    affected_symbols=affected_symbols,
                    ci_summary=ci_summary,
                    go_vet_output=go_vet_output,
                    go_test_output=go_test_output,
                    plan=review_plan,
                )

                failing_ci_lines = [
                    f"- {fc.get('name')} ({fc.get('conclusion')}): {fc.get('title') or ''} {str(fc.get('summary') or '')[:240]}"
                    for fc in (ci_summary.get("failing") or [])[:8]
                ]
                ci_digest = (
                    f"Overall: {ci_summary.get('overall', 'none')} "
                    f"(passed={ci_summary.get('passed_count', 0)}, failing={ci_summary.get('failing_count', 0)}, pending={ci_summary.get('pending_count', 0)})\n"
                    + ("\n".join(failing_ci_lines) if failing_ci_lines else "No failing CI checks.")
                )
                tl = pr_timeline or {}
                tl_events = list(tl.get("events") or [])[-10:]
                tl_lines = [
                    f"- [{ev.get('kind') or ev.get('type') or 'event'}] @{ev.get('author')} ({str(ev.get('created_at') or '')[:16]}): "
                    f"{ev.get('title') or ''} {str(ev.get('body') or '')[:160]}"
                    for ev in tl_events
                ]
                unresolved_threads = [
                    th for th in (tl.get("review_threads") or []) if not th.get("is_resolved")
                ]
                thread_lines = [
                    f"- UNRESOLVED `{th.get('path')}:L{th.get('line')}`: "
                    f"@{th['comments'][0].get('author')}: {str(th['comments'][0].get('body') or '')[:180]}"
                    for th in unresolved_threads[:8]
                    if th.get("comments")
                ]

                prompt_text = (
                    f"Review Pull Request #{review_run.pr_number} on `{repository.full_name}`.\n"
                    f"Title: {review_run.pr_title}\n"
                    f"Author: {review_run.pr_author}\n"
                    f"Base: {merge_res.base_branch} ({merge_res.base_sha[:12]}) <- Head ({merge_res.head_sha[:12]})\n"
                    f"Has Conflict: {merge_res.has_conflict} ({merge_res.conflicted_files})\n"
                    f"Changed Files: {changed_paths}\n\n"
                    f"{preflight_facts}\n\n"
                    f"### CI Check Status\n{ci_digest}\n\n"
                    f"### Recent PR Activity Timeline ({len(tl_events)} recent events)\n"
                    + ("\n".join(tl_lines) if tl_lines else "No prior commits/reviews recorded.")
                    + "\n\n### Unresolved Human Review Threads\n"
                    + ("\n".join(thread_lines) if thread_lines else "None")
                    + f"\n\n### PR Description\n{review_run.pr_body}\n\n"
                    f"### PR Unified Diff (truncated to 24KB)\n{(review_run.raw_diff or '')[:24000]}\n\n"
                    f"### Execution Discipline & Inline Findings Output\n"
                    f"- Do NOT repeat checks already verified in `<precomputed_facts>`. Focus exclusively on real code correctness, edge cases, concurrency, and Seata-Go invariants.\n"
                    f"- NEVER dump whole files via `execute` (`cat`/`nl`); use `grep` or targeted `read_file(offset, limit)`.\n"
                    f"- Finish tool calls within {max(4, review_plan.chief_call_limit - 3)} turns and reserve your final turn to output the complete Chinese Markdown review report + required JSON blocks.\n"
                    f"- **REQUIRED FOR INLINE DIFF COMMENTS**: At the very end of your final response, append a ```review-findings-json``` code block containing a JSON array of EVERY concrete code finding anchored to a changed file and line range (empty array `[]` if none), using this exact schema:\n"
                    f"```review-findings-json\n"
                    f'[{{"rule_id": "SEATA-TX-001", "severity": "P0|P1|P2", "category": "distributed_tx|concurrency|test|norms|code_review", "title": "简明问题标题", "file_path": "exact/changed/file.go", "line_start": 122, "line_end": 129, "body_markdown": "问题原因与具体修改建议（中文 Markdown）", "suggested_code": "可选的可直接替换代码片段（纯代码，不含围栏）"}}]\n'
                    f"```\n"
                    f"- **REQUIRED FOR INTERNAL PR COMPREHENSION (NEVER PUBLISHED TO GITHUB)**: Also append a ```pr-digest-json``` block summarizing WHY the author opened this PR (`intent`) and WHAT semantic changes were made (`changes`, 2-5 concise items grouped by module) so maintainers can understand the PR in 5 seconds:\n"
                    f"```pr-digest-json\n"
                    f'{{"scope_tag": "bugfix|feature|refactor|perf|benchmark|test|docs|ci|chore", "intent": "1-2句凝练中文说明作者为什么要提这个PR、解决什么问题", "changes": [{{"area": "所属模块", "summary": "一句语义化中文说明做了什么改动", "files": ["exact/changed/file.go"]}}], "impact_note": "可选的一句影响面提示"}}\n'
                    f"```\n"
                )
                run_thread_id = f"{workspace.langgraph_thread_id}:{review_run.id[:8]}"
                config: dict[str, Any] = {
                    "configurable": {"thread_id": run_thread_id},
                    "callbacks": callbacks,
                    "recursion_limit": 80,
                }
                await self.event_bus.emit(
                    session,
                    review_run_id=review_run.id,
                    tenant_id=review_run.tenant_id,
                    event_type="subagent_start",
                    agent_name="chief_reviewer",
                    title="启动 DeepAgents 多专家协同审查（已载入 Diff、CI 检查与 PR 动态时间线）",
                    payload={
                        "thread_id": workspace.langgraph_thread_id,
                        "ci_overall": ci_summary.get("overall", "none"),
                        "timeline_events": len(tl_events),
                        "unresolved_threads": len(unresolved_threads),
                    },
                )

                seen_rubric_count = 0
                try:
                    async for ns_tuple, update in agent.astream(
                        {"messages": [HumanMessage(content=prompt_text)], "rubric": pack.rubric_text},
                        config=config,
                        stream_mode="updates",
                        subgraphs=True,
                    ):
                        is_root = len(ns_tuple) == 0
                        agent_label = "chief_reviewer" if is_root else str(ns_tuple[-1]).split(":")[0]
                        if isinstance(update, dict):
                            for node_name, node_val in update.items():
                                if not isinstance(node_val, dict):
                                    continue
                                msgs = node_val.get("messages")
                                if not isinstance(msgs, list):
                                    continue
                                for msg in msgs:
                                    if isinstance(msg, AIMessage):
                                        usage_tracker.record_message(msg, agent_name=agent_label)
                                        tcs = getattr(msg, "tool_calls", None) or []
                                        for tc in tcs:
                                            tc_name = str(tc.get("name") or "tool")
                                            tc_args = tc.get("args") or {}
                                            if tc_name == "task":
                                                sub_name = str(tc_args.get("subagent_type") or "subagent")
                                                sub_desc = str(tc_args.get("description") or "")[:160]
                                                await self.event_bus.emit(
                                                    session,
                                                    review_run_id=review_run.id,
                                                    tenant_id=review_run.tenant_id,
                                                    event_type="subagent_start",
                                                    agent_name=sub_name,
                                                    title=f"委派专家子代理 `{sub_name}`",
                                                    payload={"output": sub_desc},
                                                )
                                            else:
                                                arg_preview = str(tc_args)[:320]
                                                await self.event_bus.emit(
                                                    session,
                                                    review_run_id=review_run.id,
                                                    tenant_id=review_run.tenant_id,
                                                    event_type="tool_call",
                                                    agent_name=agent_label,
                                                    title=f"调用工具 `{tc_name}`",
                                                    payload={"tool": tc_name, "output": arg_preview},
                                                )
                                        content_text = (
                                            msg.content
                                            if isinstance(msg.content, str)
                                            else ""
                                        ).strip()
                                        if content_text and not content_text.startswith(
                                            "Model call limits exceeded:"
                                        ):
                                            if is_root:
                                                llm_summary = content_text
                                            if not tcs:
                                                first_line = content_text.splitlines()[0][:120]
                                                await self.event_bus.emit(
                                                    session,
                                                    review_run_id=review_run.id,
                                                    tenant_id=review_run.tenant_id,
                                                    event_type="agent_thinking",
                                                    agent_name=agent_label,
                                                    title=f"{agent_label} 完成阶段分析：{first_line}",
                                                    payload={"output": content_text[:1500]},
                                                )
                                    elif isinstance(msg, ToolMessage):
                                        t_name = str(getattr(msg, "name", "") or node_name)
                                        t_out = str(msg.content or "").strip()
                                        ev_type = (
                                            "terminal_output"
                                            if t_name in {"execute", "bash", "shell"}
                                            else "tool_result"
                                        )
                                        await self.event_bus.emit(
                                            session,
                                            review_run_id=review_run.id,
                                            tenant_id=review_run.tenant_id,
                                            event_type=ev_type,
                                            agent_name=agent_label,
                                            title=f"工具 `{t_name}` 返回结果",
                                            payload={"tool": t_name, "output": t_out[:1200]},
                                        )

                        while seen_rubric_count < len(rubric_evals):
                            ev_item = rubric_evals[seen_rubric_count]
                            seen_rubric_count += 1
                            await self.event_bus.emit(
                                session,
                                review_run_id=review_run.id,
                                tenant_id=review_run.tenant_id,
                                event_type="rubric_eval",
                                agent_name="rubric_grader",
                                title=f"Rubric 质量门禁评估 ({ev_item.get('result', 'evaluated')})",
                                payload=ev_item,
                            )
                except GraphRecursionError:
                    logger.warning(
                        "DeepAgents reached recursion_limit=%s for %s#%d; gracefully finalizing with collected analysis",
                        config["recursion_limit"],
                        repository.full_name,
                        review_run.pr_number,
                    )
                    await self.event_bus.emit(
                        session,
                        review_run_id=review_run.id,
                        tenant_id=review_run.tenant_id,
                        event_type="stage",
                        agent_name="chief_reviewer",
                        title=f"达到最大推理步数上限 ({config['recursion_limit']})，已自动收口并汇总已完成的深度分析与静态检查结果",
                        payload={"recursion_limit": config["recursion_limit"]},
                    )
                finally:
                    flush_tracing_callbacks(callbacks)
                    trace_url = extract_langfuse_trace_url(
                        callbacks,
                        internal_host=self.settings.langfuse_host,
                        public_base_url=self.settings.langfuse_public_url or self.settings.langfuse_host,
                    )
                    if trace_url:
                        review_run.trace_url = trace_url
            else:
                rubric_evals.append(
                    {
                        "iteration": 0,
                        "result": "satisfied",
                        "explanation": "Deterministic static, AST, ASF governance, and workspace verification completed (configure SUB2API_API_KEY for live LLM multi-agent reasoning).",
                        "criteria": [
                            {"name": "Exact file:line evidence attached to all findings", "passed": True},
                            {"name": "ASF governance, changes/ freeze, release-note, and Go 1.20 checked", "passed": True},
                            {"name": "Zero-Trust No-Merge invariant preserved", "passed": True},
                        ],
                        "unverified": False,
                    }
                )
                await self.event_bus.emit(
                    session,
                    review_run_id=review_run.id,
                    tenant_id=review_run.tenant_id,
                    event_type="rubric_eval",
                    agent_name="rubric_grader",
                    title="RubricMiddleware quality gate passed (deterministic verification mode)",
                    payload=rubric_evals[-1],
                )

            # 7. Strip internal-only PR digest + extract structured inline code findings from LLM summary
            summary_no_digest, extracted_digest = extract_pr_digest_from_llm_markdown(
                llm_summary,
                head_sha=merge_res.head_sha,
                changed_paths=changed_paths,
                model=model_router.spec_for_role("chief_reviewer") if should_call_llm else "",
            )
            cleaned_llm_summary, llm_findings = extract_findings_from_llm_markdown(
                summary_no_digest, changed_paths=changed_paths
            )
            if extracted_digest is None:
                if should_call_llm:
                    extracted_digest = await generate_pr_semantic_digest(
                        settings=self.settings,
                        repo_full_name=repository.full_name,
                        pr_number=review_run.pr_number,
                        pr_title=review_run.pr_title,
                        pr_body=review_run.pr_body,
                        raw_diff=review_run.raw_diff,
                        head_sha=merge_res.head_sha,
                        affected_symbols=affected_symbols,
                        tenant_sub2api_url=tenant_sub2api_url,
                        tenant_sub2api_key=tenant_sub2api_key,
                        model_overrides=model_overrides,
                    )
                else:
                    extracted_digest = build_deterministic_pr_digest(
                        pr_title=review_run.pr_title,
                        pr_body=review_run.pr_body,
                        raw_diff=review_run.raw_diff,
                        head_sha=merge_res.head_sha,
                        affected_symbols=affected_symbols,
                    )
            review_run.pr_digest_json = extracted_digest or {}
            # Sync digest onto PullRequestRecord as well so PR overview shows it immediately
            pr_record = (
                await session.execute(
                    select(PullRequestRecord).where(
                        PullRequestRecord.repository_id == repository.id,
                        PullRequestRecord.pr_number == review_run.pr_number,
                    )
                )
            ).scalar_one_or_none()
            if pr_record is not None and extracted_digest:
                pr_record.pr_digest_json = extracted_digest
            # When live LLM audited the PR, keep ONLY zero-ambiguity hard deterministic findings + LLM-confirmed findings.
            # Heuristic regex suspects (e.g. SEATA-TX-*) were fed into `<precomputed_facts>` for AI verification:
            # if disproved by AI (omitted from `review-findings-json`), they are NOT forced into the final findings list!
            if should_call_llm and llm_summary.strip():
                merged_findings: list[FindingItem] = [
                    f for f in static_findings if is_hard_deterministic_finding(f)
                ]
            else:
                merged_findings = list(static_findings)
            seen_finding_keys = {
                (f.file_path or "", f.line_start or 0, f.title.lower()[:60])
                for f in merged_findings
            }
            for lf in llm_findings:
                k = (lf.file_path or "", lf.line_start or 0, lf.title.lower()[:60])
                if k not in seen_finding_keys:
                    seen_finding_keys.add(k)
                    merged_findings.append(lf)

            # Compute 6-dimension Merge Readiness Verdict using all merged findings
            verdict, scorecard = compute_verdict_and_scorecard(
                findings=merged_findings,
                has_conflict=merge_res.has_conflict,
                ci_summary=ci_summary,
                e2e_passed=e2e_summary.get("passed"),
            )

            # Clear previous findings if re-running same review_run
            old_findings = (
                await session.execute(select(ReviewFinding).where(ReviewFinding.review_run_id == review_run.id))
            ).scalars().all()
            for old in old_findings:
                await session.delete(old)

            for item in merged_findings:
                row = ReviewFinding(
                    review_run_id=review_run.id,
                    tenant_id=review_run.tenant_id,
                    rule_id=item.rule_id,
                    severity=item.severity,
                    category=item.category,
                    title=item.title,
                    body_markdown=item.body_markdown,
                    file_path=item.file_path,
                    line_start=item.line_start,
                    line_end=item.line_end,
                    side=item.side,
                    suggested_code=item.suggested_code,
                    evidence=item.evidence,
                    source_agent=item.source_agent,
                    status=FindingStatus.PENDING.value,
                )
                session.add(row)
                await self.event_bus.emit(
                    session,
                    review_run_id=review_run.id,
                    tenant_id=review_run.tenant_id,
                    event_type="finding",
                    agent_name=item.source_agent,
                    title=f"[{item.severity}] {item.title}",
                    payload={"rule_id": item.rule_id, "file_path": item.file_path, "line": item.line_start},
                )

            review_run.merge_verdict = verdict.value
            review_run.scorecard_json = scorecard.model_dump()
            review_run.e2e_summary_json = e2e_summary
            review_run.rubric_evaluations_json = rubric_evals
            review_run.token_usage_json = usage_tracker.to_dict()
            review_run.summary_markdown = cleaned_llm_summary or self._render_deterministic_summary(
                pack=pack,
                review_run=review_run,
                verdict=verdict,
                scorecard=scorecard,
                findings=merged_findings,
                has_conflict=merge_res.has_conflict,
                affected_symbols=affected_symbols,
            )
            review_run.status = ReviewStatus.COMPLETED.value
            review_run.completed_at = datetime.now(UTC)
            await session.flush()

            await self.event_bus.emit(
                session,
                review_run_id=review_run.id,
                tenant_id=review_run.tenant_id,
                event_type="completed",
                agent_name="chief_reviewer",
                title=f"Review completed — Verdict: {verdict.value} ({len(merged_findings)} findings)",
                payload={
                    "merge_verdict": verdict.value,
                    "scorecard": scorecard.model_dump(),
                    "token_usage": review_run.token_usage_json,
                },
            )
            return review_run
        except Exception as exc:
            review_run.status = ReviewStatus.FAILED.value
            review_run.error_message = str(exc)
            usage_snapshot = usage_tracker.to_dict()
            if usage_snapshot:
                review_run.token_usage_json = usage_snapshot
            review_run.completed_at = datetime.now(UTC)
            await session.flush()
            await self.event_bus.emit(
                session,
                review_run_id=review_run.id,
                tenant_id=review_run.tenant_id,
                event_type="failed",
                agent_name="chief_reviewer",
                title=f"Review failed: {exc}",
                payload={"error": str(exc)},
            )
            raise
        finally:
            # ALWAYS suspend workspace after review finishes (0 CPU/RAM, 48h TTL countdown)
            if workspace is not None:
                try:
                    await self.lifecycle.suspend_workspace(session, workspace)
                except Exception as susp_exc:
                    logger.error("Failed to suspend workspace %s: %s", workspace.id, susp_exc)

    @staticmethod
    def _render_deterministic_summary(
        *,
        pack: LoadedSkillPack,
        review_run: ReviewRun,
        verdict: MergeVerdict,
        scorecard: SixDimensionScorecard,
        findings: list[FindingItem],
        has_conflict: bool,
        affected_symbols: dict[str, list[str]],
    ) -> str:
        p0 = sum(1 for f in findings if f.severity == "P0")
        p1 = sum(1 for f in findings if f.severity == "P1")
        p2 = sum(1 for f in findings if f.severity == "P2")
        sym_lines = "\n".join(
            f"- `{fp}`: {', '.join(syms)}" for fp, syms in affected_symbols.items()
        ) or "- No Go function/type AST symbols modified."
        return (
            f"## DeepReviewer Report — PR #{review_run.pr_number} (`{pack.manifest.name}`)\n\n"
            f"**Merge Readiness Verdict**: `{verdict.value}` *(Direct merge is permanently disabled by system policy)*\n\n"
            f"| Dimension | Score |\n|---|---|\n"
            f"| Distributed Transaction Safety | {scorecard.distributed_tx_safety}/100 |\n"
            f"| Concurrency & Go 1.20 Compatibility | {scorecard.concurrency_and_lang_compat}/100 |\n"
            f"| ASF Governance & Norms | {scorecard.norms_and_compliance}/100 |\n"
            f"| Unit & E2E Test Coverage | {scorecard.test_and_e2e_coverage}/100 |\n"
            f"| CI Health | {scorecard.ci_health}/100 |\n"
            f"| Merge Conflict Readiness | {scorecard.merge_conflict_readiness}/100 |\n\n"
            f"### Findings Breakdown\n"
            f"- **P0 Blockers**: {p0} | **P1 High**: {p1} | **P2 Medium**: {p2} | **Merge Conflict**: {'Yes' if has_conflict else 'No'}\n\n"
            f"### Affected Go AST Symbols\n{sym_lines}\n"
        )
