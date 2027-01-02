"""Dual-Mode Model Context Protocol (MCP) Server for DeepReviewer (`deepreviewer mcp`).

Mode 1 (Local-First, zero config):
  - `get_repo_rules`: Read `.deepreviewer/` pack/rubric/skills + `AGENTS.md`/`CLAUDE.md`.
  - `review_local_changes`: Run `$0` deterministic audit (or optional LLM audit) on local Git changes.
  - `dry_run_checks`: Validate & test `.deepreviewer/checks.yaml` (or candidate YAML) at `$0` cost.
  - `doctor_environment`: Diagnose Git, `.deepreviewer/`, hooks, LLM env, and optional remote server.

Mode 2 (Optional Remote-Connected via `DEEPREVIEWER_URL` + `DEEPREVIEWER_API_TOKEN`):
  - `list_remote_prs`: List open PRs/MRs and verdicts from a DeepReviewer workbench.
  - `get_pr_findings`: Retrieve exact file:line findings & suggested fixes for IDE remediation.
  - `trigger_remote_review`: Enqueue an async DeepReviewer review run.
  - `cancel_remote_review`: Cooperatively cancel an active/queued remote DeepReviewer run.
  - `submit_finding_feedback`: Mark a finding ADDRESSED / WONT_FIX / FALSE_POSITIVE / OPEN.

Zero-Trust invariant: MCP NEVER exposes forge merge, approve, or public comment publishing tools.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import httpx
from mcp.server.mcpserver import MCPServer
from pack_sdk.checks_engine import (
    evaluate_policy_checks,
    load_checks_from_dir,
    parse_checks_yaml,
)
from pack_sdk.inline_suppression import (
    extract_inline_suppressions,
    filter_suppressed_findings,
)
from pack_sdk.loader import discover_repo_instructions, load_pack_from_dir

from reviewer_core import __version__ as DEEPRV_VERSION
from reviewer_core.cli.init_and_doctor import run_doctor
from reviewer_core.cli.local_review import (
    LocalReviewOptions,
    collect_local_git_diff,
    run_local_review,
)
from reviewer_core.github_gateway import parse_unified_diff


def resolve_remote_connection(
    remote_url: str | None = None,
    api_token: str | None = None,
) -> tuple[str | None, str | None]:
    """Resolve `(base_url, api_token)` from explicit args or env vars."""
    url = (
        remote_url
        or os.getenv("DEEPREVIEWER_URL")
        or os.getenv("DEEPERVIEWER_URL")
        or ""
    ).strip().rstrip("/")
    tok = (
        api_token
        or os.getenv("DEEPREVIEWER_API_TOKEN")
        or os.getenv("DEEPERVIEWER_API_TOKEN")
        or ""
    ).strip()
    return (url or None), (tok or None)


def read_local_repo_rules(repo_path: Path) -> dict[str, Any]:
    """Read `.deepreviewer/` pack, rubric, skills, and repository `AGENTS.md`/`CLAUDE.md` rules."""
    root = repo_path.expanduser().resolve()
    if not root.exists():
        return {"ok": False, "error": f"Repository path does not exist: {root}"}

    instructions = discover_repo_instructions(root, max_chars=24_000)
    dr_dir = root / ".deepreviewer"
    pack_info: dict[str, Any] | None = None
    rubric_markdown = ""
    skills: list[dict[str, Any]] = []

    if dr_dir.is_dir():
        try:
            loaded = load_pack_from_dir(dr_dir, repo_full_name=root.name, source="repo_config")
            pack_info = {
                "id": loaded.pack_id,
                "name": loaded.manifest.name,
                "description": loaded.manifest.description,
                "default_base_branch": loaded.manifest.default_base_branch,
            }
            rubric_markdown = loaded.rubric_text
            skills = [
                {
                    "name": s.name,
                    "description": s.description,
                    "relative_path": s.relative_path,
                    "path_triggers": list(s.path_triggers),
                }
                for s in loaded.skills
            ]
        except Exception as exc:
            pack_info = {"error": f"Failed to parse .deepreviewer/: {exc}"}

    policy_checks: list[dict[str, Any]] = []
    checks_yaml_raw = ""
    try:
        parsed_checks, checks_yaml_raw = load_checks_from_dir(root)
        if parsed_checks is not None:
            policy_checks = [r.model_dump(mode="json") for r in parsed_checks.checks if r.enabled]
    except Exception as exc:
        policy_checks = [{"error": f"Failed to parse .deepreviewer/checks.yaml: {exc}"}]

    return {
        "ok": True,
        "repo_path": str(root),
        "has_deepreviewer_dir": dr_dir.is_dir(),
        "pack": pack_info,
        "rubric_markdown": rubric_markdown,
        "skills": skills,
        "policy_checks": policy_checks,
        "checks_yaml": checks_yaml_raw,
        "repo_instructions": instructions,
    }


def execute_local_changes_review(
    repo_path: Path,
    *,
    staged: bool = False,
    base_ref: str | None = None,
    no_llm: bool = True,
    preflight: bool = False,
    trust_local_config: bool = True,
    review_language: Literal["auto", "en", "zh"] = "auto",
) -> dict[str, Any]:
    """Run local deterministic (or LLM-assisted) review and return structured JSON findings."""
    opts = LocalReviewOptions(
        repo_path=repo_path.expanduser().resolve(),
        staged=staged,
        base_ref=base_ref,
        no_llm=no_llm,
        run_preflight=preflight,
        trust_local_config=trust_local_config,
        output_format="json",
        fail_on="p0",
        review_language=review_language,
    )
    res = run_local_review(opts)
    return {
        "ok": True,
        "repo_full_name": res.repo_full_name,
        "diff_mode": res.diff_mode,
        "base_ref": res.base_ref,
        "head_sha": res.head_sha,
        "pack_id": res.pack_id,
        "pack_source": res.pack_source,
        "verdict": res.verdict,
        "used_llm": res.used_llm,
        "llm_model": res.llm_model,
        "changed_files": res.changed_files,
        "preflight_summary": res.preflight_summary,
        "security_notices": res.security_notices,
        "findings": [f.model_dump(mode="json") for f in res.findings],
        "blocking_exit_code": res.exit_code,
    }


class RemoteDeepReviewerClient:
    """Thin async HTTP client authenticating with Personal API Token (`drv_...`)."""

    def __init__(
        self,
        base_url: str,
        api_token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.api_token}",
                "Accept": "application/json",
                "User-Agent": f"DeepReviewer-MCP/{DEEPRV_VERSION}",
            },
            timeout=30.0,
            transport=self._transport,
        )

    async def list_prs(
        self,
        *,
        repo_full_name: str | None = None,
        state: str = "open",
        limit: int = 20,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"state": state}
        async with self._client() as client:
            resp = await client.get("/api/prs", params=params)
            resp.raise_for_status()
            data = resp.json()
        prs = list(data.get("prs") or [])
        if repo_full_name:
            target = repo_full_name.strip().lower()
            prs = [p for p in prs if str(p.get("repo_full_name") or "").lower() == target]
        trimmed = prs[: max(1, min(limit, 100))]
        return {
            "ok": True,
            "count": len(trimmed),
            "prs": [
                {
                    "id": p.get("id"),
                    "repo_full_name": p.get("repo_full_name"),
                    "pr_number": p.get("pr_number"),
                    "title": p.get("title"),
                    "author_login": p.get("author_login"),
                    "state": p.get("state"),
                    "draft": p.get("draft"),
                    "ci_status": p.get("ci_status"),
                    "has_conflict": p.get("has_conflict"),
                    "latest_verdict": p.get("latest_verdict"),
                    "open_p0_count": p.get("open_p0_count"),
                    "open_p1_count": p.get("open_p1_count"),
                    "html_url": p.get("html_url"),
                }
                for p in trimmed
            ],
        }

    async def get_pr_findings(
        self,
        pr_id: str,
        *,
        severity: str | None = None,
        only_unresolved: bool = True,
    ) -> dict[str, Any]:
        async with self._client() as client:
            resp = await client.get(f"/api/prs/{pr_id}")
            resp.raise_for_status()
            data = resp.json()
        pr = data.get("pr") or {}
        active_review = data.get("active_review") or {}
        findings = list(active_review.get("findings") or [])
        if severity:
            sev = severity.strip().upper()
            findings = [f for f in findings if str(f.get("severity") or "").upper() == sev]
        if only_unresolved:
            findings = [
                f
                for f in findings
                if str(f.get("resolution_status") or "OPEN").upper() == "OPEN"
            ]
        return {
            "ok": True,
            "pr": {
                "id": pr.get("id"),
                "repo_full_name": pr.get("repo_full_name"),
                "pr_number": pr.get("pr_number"),
                "title": pr.get("title"),
                "head_branch": pr.get("head_branch"),
                "base_branch": pr.get("base_branch"),
                "html_url": pr.get("html_url"),
            },
            "review_run_id": active_review.get("id"),
            "verdict": active_review.get("merge_verdict"),
            "count": len(findings),
            "findings": [
                {
                    "id": f.get("id"),
                    "rule_id": f.get("rule_id"),
                    "severity": f.get("severity"),
                    "category": f.get("category"),
                    "file_path": f.get("file_path"),
                    "line_start": f.get("line_start"),
                    "line_end": f.get("line_end"),
                    "title": f.get("title"),
                    "description": f.get("description"),
                    "suggested_fix": f.get("suggested_fix"),
                    "resolution_status": f.get("resolution_status"),
                }
                for f in findings
            ],
        }

    async def trigger_review(self, pr_id: str) -> dict[str, Any]:
        async with self._client() as client:
            resp = await client.post(f"/api/prs/{pr_id}/review", params={"run_async": "true"})
            resp.raise_for_status()
            data = resp.json()
        active = data.get("active_review") or {}
        return {
            "ok": True,
            "pr_id": pr_id,
            "review_run_id": active.get("id"),
            "status": active.get("status", "RUNNING"),
        }

    async def get_round_verifications(
        self,
        pr_id: str,
        *,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        params = {"run_id": run_id} if run_id else None
        async with self._client() as client:
            resp = await client.get(f"/api/prs/{pr_id}", params=params)
            resp.raise_for_status()
            data = resp.json()
        active = data.get("active_review") or {}
        verifications = list(active.get("prior_verifications") or [])
        return {
            "ok": True,
            "pr_id": pr_id,
            "review_run_id": active.get("id"),
            "previous_run_id": active.get("previous_run_id"),
            "previous_head_sha": active.get("previous_head_sha"),
            "head_sha": active.get("head_sha"),
            "has_incremental_diff": bool(str(active.get("incremental_diff") or "").strip()),
            "count": len(verifications),
            "prior_verifications": verifications,
        }

    async def get_verified_patches(self, pr_id: str) -> dict[str, Any]:
        async with self._client() as client:
            resp = await client.get(f"/api/prs/{pr_id}/autofix")
            resp.raise_for_status()
            data = resp.json()
        patches = list(data.get("patches") or [])
        return {
            "ok": True,
            "pr_id": pr_id,
            "count": len(patches),
            "patches": patches,
        }

    async def get_pr_context_signals(self, pr_id: str) -> dict[str, Any]:
        async with self._client() as client:
            resp = await client.get(f"/api/prs/{pr_id}/context")
            resp.raise_for_status()
            data = resp.json()
        return {
            "ok": True,
            "pr_id": pr_id,
            "linked_issues": list(data.get("linked_issues") or []),
            "issue_compliance": list(data.get("issue_compliance") or []),
            "codeowners": list(data.get("codeowners") or []),
            "git_hotspots": list(data.get("git_hotspots") or []),
            "external_alerts": list(data.get("external_alerts") or []),
        }

    async def submit_finding_feedback(
        self,
        pr_id: str,
        finding_id: str,
        *,
        resolution_status: Literal["ADDRESSED", "WONT_FIX", "FALSE_POSITIVE", "OPEN"] = "ADDRESSED",
        note: str = "",
    ) -> dict[str, Any]:
        async with self._client() as client:
            resp = await client.post(
                f"/api/prs/{pr_id}/findings/{finding_id}/resolve",
                json={"resolution_status": resolution_status, "note": note},
            )
            resp.raise_for_status()
            data = resp.json()
        return {
            "ok": True,
            "pr_id": pr_id,
            "finding_id": finding_id,
            "resolution_status": resolution_status,
            "response": data,
        }

    async def cancel_review(self, run_id: str) -> dict[str, Any]:
        async with self._client() as client:
            resp = await client.post(f"/api/reviews/{run_id}/cancel")
            resp.raise_for_status()
            data = resp.json()
        return {
            "ok": True,
            "run_id": run_id,
            "status": str(data.get("status") or "CANCELLED"),
            "response": data,
        }


def execute_dry_run_checks(
    repo_path: Path,
    *,
    diff_text: str | None = None,
    checks_yaml: str | None = None,
    staged: bool = False,
    base_ref: str | None = None,
) -> dict[str, Any]:
    """Validate and execute `.deepreviewer/checks.yaml` (or candidate YAML) at $0 cost."""
    root = repo_path.expanduser().resolve()
    try:
        if checks_yaml is not None and checks_yaml.strip():
            policy = parse_checks_yaml(checks_yaml)
            checks_source = "inline_yaml"
        else:
            loaded_policy, _raw = load_checks_from_dir(root)
            checks_source = ".deepreviewer/checks.yaml"
            if loaded_policy is None:
                return {
                    "ok": False,
                    "valid_yaml": False,
                    "validation_error": f"No `.deepreviewer/checks.yaml` found under {root}",
                    "rules_count": 0,
                    "files_scanned": 0,
                    "findings": [],
                    "suppressed_count": 0,
                    "suppressed_findings": [],
                }
            policy = loaded_policy
    except Exception as exc:
        return {
            "ok": False,
            "valid_yaml": False,
            "validation_error": str(exc),
            "rules_count": 0,
            "files_scanned": 0,
            "findings": [],
            "suppressed_count": 0,
            "suppressed_findings": [],
        }

    raw_diff = ""
    diff_source = "inline_diff"
    if diff_text is not None and diff_text.strip():
        raw_diff = diff_text[:500_000]
    else:
        try:
            snap = collect_local_git_diff(root, staged=staged, base_ref=base_ref)
            raw_diff = snap.diff_text
            diff_source = snap.diff_mode
        except Exception as exc:
            return {
                "ok": False,
                "valid_yaml": True,
                "validation_error": str(exc),
                "rules_count": len([r for r in policy.checks if r.enabled]),
                "files_scanned": 0,
                "findings": [],
                "suppressed_count": 0,
                "suppressed_findings": [],
            }

    parsed_files = parse_unified_diff(raw_diff) if raw_diff.strip() else []
    raw_findings = (
        evaluate_policy_checks(policy, parsed_files=parsed_files) if parsed_files else []
    )
    directives = (
        extract_inline_suppressions(parsed_files, repo_root=root if root.is_dir() else None)
        if parsed_files
        else {}
    )
    kept_findings, suppressed_records = filter_suppressed_findings(raw_findings, directives)

    return {
        "ok": True,
        "valid_yaml": True,
        "validation_error": None,
        "checks_source": checks_source,
        "diff_source": diff_source,
        "rules_count": len([r for r in policy.checks if r.enabled]),
        "files_scanned": len(parsed_files),
        "findings": [
            {
                "rule_id": f.rule_id,
                "severity": f.severity,
                "category": f.category,
                "title": f.title,
                "message": f.message,
                "file_path": f.file_path,
                "line": f.line,
                "suggestion": f.suggestion,
            }
            for f in kept_findings
        ],
        "suppressed_count": len(suppressed_records),
        "suppressed_findings": suppressed_records,
    }


def execute_doctor_environment(
    repo_path: Path,
    *,
    remote_url: str | None = None,
    api_token: str | None = None,
) -> dict[str, Any]:
    """Run local + optional remote DeepReviewer diagnostics and return structured JSON."""
    url, tok = resolve_remote_connection(remote_url, api_token)
    report = run_doctor(repo_path.expanduser().resolve(), remote_url=url, api_token=tok)
    return report.to_dict()


def _unconfigured_remote_error() -> dict[str, Any]:
    return {
        "ok": False,
        "error": (
            "Remote DeepReviewer connection is not configured. Set DEEPREVIEWER_URL and "
            "DEEPREVIEWER_API_TOKEN (a drv_... token generated in Settings -> Sandboxes & Security) "
            "in your MCP client environment."
        ),
    }


def build_mcp_server(
    *,
    default_repo_path: str = ".",
    remote_url: str | None = None,
    api_token: str | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> MCPServer:
    """Construct the DeepReviewer dual-mode MCPServer (stdio-ready)."""
    resolved_url, resolved_token = resolve_remote_connection(remote_url, api_token)
    default_path = Path(default_repo_path).expanduser().resolve()

    server = MCPServer(
        name="deepreviewer",
        title="DeepReviewer Code Review & Rules Bridge",
        version=DEEPRV_VERSION,
        instructions=(
            "Use get_repo_rules before implementing changes to follow repository standards "
            "(.deepreviewer/ & AGENTS.md), use review_local_changes for fast $0 local audits, "
            "and use remote PR tools (when DEEPREVIEWER_URL + DEEPREVIEWER_API_TOKEN are set) "
            "to inspect and remediate cloud review findings inside the editor."
        ),
    )

    def _get_remote() -> RemoteDeepReviewerClient | None:
        url, tok = resolve_remote_connection(resolved_url, resolved_token)
        if not url or not tok:
            return None
        return RemoteDeepReviewerClient(url, tok, transport=http_transport)

    @server.tool(
        description=(
            "Read repository review rules (.deepreviewer/ pack, rubric, skills) and "
            "AGENTS.md / CLAUDE.md coding guidelines before writing code."
        )
    )
    def get_repo_rules(path: str | None = None) -> dict[str, Any]:
        target = Path(path).expanduser().resolve() if path else default_path
        return read_local_repo_rules(target)

    @server.tool(
        description=(
            "Audit local Git changes (working tree, staged, or vs base_ref) with DeepReviewer's "
            "$0 deterministic engine (secrets, AST, companion tests, pack norms) and optional LLM."
        )
    )
    def review_local_changes(
        path: str | None = None,
        staged: bool = False,
        base_ref: str | None = None,
        no_llm: bool = True,
        preflight: bool = False,
        review_language: Literal["auto", "en", "zh"] = "auto",
    ) -> dict[str, Any]:
        target = Path(path).expanduser().resolve() if path else default_path
        return execute_local_changes_review(
            target,
            staged=staged,
            base_ref=base_ref,
            no_llm=no_llm,
            preflight=preflight,
            review_language=review_language,
        )

    @server.tool(
        description=(
            "List PRs/MRs from the connected remote DeepReviewer instance "
            "(requires DEEPREVIEWER_URL and DEEPREVIEWER_API_TOKEN)."
        )
    )
    async def list_remote_prs(
        repo_full_name: str | None = None,
        state: str = "open",
        limit: int = 20,
    ) -> dict[str, Any]:
        client = _get_remote()
        if client is None:
            return _unconfigured_remote_error()
        return await client.list_prs(repo_full_name=repo_full_name, state=state, limit=limit)

    @server.tool(
        description=(
            "Fetch exact file:line DeepReviewer findings and suggested fixes for a remote PR/MR "
            "so you can remediate them directly in the local workspace."
        )
    )
    async def get_pr_findings(
        pr_id: str,
        severity: str | None = None,
        only_unresolved: bool = True,
    ) -> dict[str, Any]:
        client = _get_remote()
        if client is None:
            return _unconfigured_remote_error()
        return await client.get_pr_findings(
            pr_id, severity=severity, only_unresolved=only_unresolved
        )

    @server.tool(
        description=(
            "Enqueue an asynchronous DeepReviewer cloud review run for a remote PR/MR "
            "(never publishes to GitHub/GitLab or merges)."
        )
    )
    async def trigger_remote_review(pr_id: str) -> dict[str, Any]:
        client = _get_remote()
        if client is None:
            return _unconfigured_remote_error()
        return await client.trigger_review(pr_id)

    @server.tool(
        description=(
            "Update a finding's resolution status inside DeepReviewer (ADDRESSED, WONT_FIX, "
            "FALSE_POSITIVE, or OPEN) after fixing or triaging it locally."
        )
    )
    async def submit_finding_feedback(
        pr_id: str,
        finding_id: str,
        resolution_status: Literal["ADDRESSED", "WONT_FIX", "FALSE_POSITIVE", "OPEN"] = "ADDRESSED",
        note: str = "",
    ) -> dict[str, Any]:
        client = _get_remote()
        if client is None:
            return _unconfigured_remote_error()
        return await client.submit_finding_feedback(
            pr_id, finding_id, resolution_status=resolution_status, note=note
        )

    @server.tool(
        description=(
            "Fetch Round-over-Round incremental finding verifications (VERIFIED_FIXED, "
            "PARTIALLY_ADDRESSED, STILL_OPEN, OUTDATED_REMOVED) for a remote PR/MR."
        )
    )
    async def get_round_verifications(
        pr_id: str,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        client = _get_remote()
        if client is None:
            return _unconfigured_remote_error()
        return await client.get_round_verifications(pr_id, run_id=run_id)

    @server.tool(
        description=(
            "Retrieve sandbox-verified autofix patches (`git_apply_patch`, verification status, "
            "and test logs) for a remote PR/MR so you can inspect or apply proven fixes locally."
        )
    )
    async def get_verified_patches(pr_id: str) -> dict[str, Any]:
        client = _get_remote()
        if client is None:
            return _unconfigured_remote_error()
        return await client.get_verified_patches(pr_id)

    @server.tool(
        description=(
            "Retrieve engineering context signals for a remote PR/MR: linked Issue requirement "
            "checklists, CODEOWNERS matches, 90-day Git churn hotspots, and ingested external CI/SARIF alerts."
        )
    )
    async def get_pr_context_signals(pr_id: str) -> dict[str, Any]:
        client = _get_remote()
        if client is None:
            return _unconfigured_remote_error()
        return await client.get_pr_context_signals(pr_id)

    @server.tool(
        description=(
            "Cooperatively cancel a queued or running remote DeepReviewer review run "
            "(requires DEEPREVIEWER_URL and DEEPREVIEWER_API_TOKEN)."
        )
    )
    async def cancel_remote_review(run_id: str) -> dict[str, Any]:
        client = _get_remote()
        if client is None:
            return _unconfigured_remote_error()
        return await client.cancel_review(run_id)

    @server.tool(
        description=(
            "Validate and dry-run `.deepreviewer/checks.yaml` (or candidate YAML) at $0 cost "
            "against local Git changes or a provided unified diff, honoring `deepreviewer-ignore` "
            "directives and the hard security floor."
        )
    )
    def dry_run_checks(
        path: str | None = None,
        diff_text: str | None = None,
        checks_yaml: str | None = None,
        staged: bool = False,
        base_ref: str | None = None,
    ) -> dict[str, Any]:
        target = Path(path).expanduser().resolve() if path else default_path
        return execute_dry_run_checks(
            target,
            diff_text=diff_text,
            checks_yaml=checks_yaml,
            staged=staged,
            base_ref=base_ref,
        )

    @server.tool(
        description=(
            "Run zero-DB environment and repository diagnostics (Git, ripgrep, Docker, "
            "`.deepreviewer/` manifest & checks validity, Git hooks, LLM env, and optional remote health)."
        )
    )
    def doctor_environment(path: str | None = None) -> dict[str, Any]:
        target = Path(path).expanduser().resolve() if path else default_path
        return execute_doctor_environment(
            target,
            remote_url=resolved_url,
            api_token=resolved_token,
        )

    return server


def run_mcp_stdio_server(
    *,
    default_repo_path: str = ".",
    remote_url: str | None = None,
    api_token: str | None = None,
) -> int:
    server = build_mcp_server(
        default_repo_path=default_repo_path,
        remote_url=remote_url,
        api_token=api_token,
    )
    server.run(transport="stdio")
    return 0
