"""Zero-Trust GitHub Gateway built on httpx + NoMergeGuardTransport with ETag caching and CI log fetching."""

from __future__ import annotations

import logging
import ssl
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

from reviewer_core.github_gateway.diff_parser import cap_unified_diff_cleanly
from reviewer_core.github_gateway.no_merge_transport import (
    DEFAULT_PROTECTED_BRANCHES,
    NoMergeGuardTransport,
)

logger = logging.getLogger(__name__)

GITHUB_API_BASE = "https://api.github.com"
GITHUB_OAUTH_ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"


def _resolve_ssl_verify(ca_bundle: str | None) -> ssl.SSLContext | bool:
    raw = (ca_bundle or "").strip()
    if not raw:
        return True
    p = Path(raw)
    if not p.exists():
        raise FileNotFoundError(f"FORGE_CA_BUNDLE file not found: {raw}")
    return ssl.create_default_context(cafile=str(p))


def _resolve_graphql_path_or_url(api_base: str) -> str:
    """Return `/graphql` for GitHub.com (`https://api.github.com`) or full `https://<ghes>/api/graphql` for GHES `/api/v3`."""
    norm = api_base.rstrip("/")
    if norm.endswith("/api/v3"):
        return f"{norm[:-3]}/graphql"
    return "/graphql"


@dataclass(slots=True)
class RateLimitState:
    remaining: int = 5000
    reset_at: datetime | None = None


@dataclass(slots=True)
class CachedResponse:
    etag: str
    data: Any


@dataclass(slots=True)
class PullRequestSnapshot:
    number: int
    title: str
    body: str
    author: str
    html_url: str
    state: str
    merged: bool
    draft: bool
    base_branch: str
    base_sha: str
    head_branch: str
    head_sha: str
    mergeable: bool | None
    mergeable_state: str
    labels: list[str] = field(default_factory=list)
    updated_at: str = ""
    additions: int = 0
    deletions: int = 0
    changed_files: int = 0
    author_avatar_url: str = ""
    head_repo_full_name: str = ""
    maintainer_can_modify: bool = False
    ci_status_hint: str = ""
    ci_summary_hint: dict[str, Any] | None = None
    merge_state_status: str = ""
    review_decision: str = ""
    merge_gate_hint: dict[str, Any] | None = None
    merged_at: str = ""
    merged_by: str = ""


_BRANCH_POLICY_CACHE: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}
_BRANCH_POLICY_TTL_SECONDS = 600.0


def parse_asf_yaml_branch_policy(yaml_text: str, base_branch: str) -> dict[str, Any] | None:
    """Parse Apache `.asf.yaml` branch protection & merge button rules for `base_branch`."""
    try:
        doc = yaml.safe_load(yaml_text)
    except Exception:
        return None
    if not isinstance(doc, dict):
        return None
    gh = doc.get("github")
    if not isinstance(gh, dict):
        return None

    allowed_methods: list[str] = []
    merge_btns = gh.get("enabled_merge_buttons")
    if isinstance(merge_btns, dict):
        if merge_btns.get("squash") is True:
            allowed_methods.append("squash")
        if merge_btns.get("merge") is True:
            allowed_methods.append("merge")
        if merge_btns.get("rebase") is True:
            allowed_methods.append("rebase")

    protected = gh.get("protected_branches")
    branch_cfg = protected.get(base_branch) if isinstance(protected, dict) else None
    if not isinstance(branch_cfg, dict) and not allowed_methods:
        return None

    req_reviews = (
        branch_cfg.get("required_pull_request_reviews")
        if isinstance(branch_cfg, dict)
        else None
    )
    req_checks = (
        branch_cfg.get("required_status_checks")
        if isinstance(branch_cfg, dict)
        else None
    )

    required_approvals = 0
    dismiss_stale = False
    require_code_owners = False
    if isinstance(req_reviews, dict):
        raw_cnt = req_reviews.get("required_approving_review_count")
        if isinstance(raw_cnt, int) and raw_cnt >= 0:
            required_approvals = raw_cnt
        dismiss_stale = bool(req_reviews.get("dismiss_stale_reviews", False))
        require_code_owners = bool(req_reviews.get("require_code_owner_reviews", False))

    strict_checks = False
    required_contexts: list[str] = []
    if isinstance(req_checks, dict):
        strict_checks = bool(req_checks.get("strict", False))
        for item in req_checks.get("checks") or []:
            if isinstance(item, dict) and item.get("context"):
                required_contexts.append(str(item["context"]))
            elif isinstance(item, str) and item.strip():
                required_contexts.append(item.strip())
        for ctx in req_checks.get("contexts") or []:
            if isinstance(ctx, str) and ctx.strip() and ctx.strip() not in required_contexts:
                required_contexts.append(ctx.strip())

    return {
        "required_approving_review_count": required_approvals,
        "dismiss_stale_reviews": dismiss_stale,
        "require_code_owner_reviews": require_code_owners,
        "strict_status_checks": strict_checks,
        "required_status_checks": required_contexts,
        "requires_conversation_resolution": bool(
            isinstance(branch_cfg, dict) and branch_cfg.get("required_conversation_resolution", False)
        ),
        "allowed_merge_methods": allowed_methods,
        "rule_source": "asf_yaml",
    }


def _normalize_graphql_branch_protection(rule: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(rule, dict):
        return None
    requires_reviews = bool(rule.get("requiresApprovingReviews", False))
    raw_cnt = rule.get("requiredApprovingReviewCount")
    req_count = int(raw_cnt) if isinstance(raw_cnt, int) and raw_cnt >= 0 else (1 if requires_reviews else 0)
    if not requires_reviews:
        req_count = 0
    return {
        "required_approving_review_count": req_count,
        "dismiss_stale_reviews": bool(rule.get("dismissesStaleReviews", False)),
        "require_code_owner_reviews": bool(rule.get("requiresCodeOwnerReviews", False)),
        "strict_status_checks": bool(rule.get("requiresStrictStatusChecks", False)),
        "required_status_checks": [
            str(c) for c in (rule.get("requiredStatusCheckContexts") or []) if c
        ],
        "requires_conversation_resolution": bool(
            rule.get("requiresConversationResolution", False)
        ),
        "allowed_merge_methods": [],
        "rule_source": "branch_protection",
    }


def _normalize_opinionated_reviews(
    review_nodes: list[Any],
    *,
    head_sha: str = "",
) -> list[dict[str, Any]]:
    """Normalize GraphQL latestOpinionatedReviews nodes into canonical reviewer verdicts."""
    out: list[dict[str, Any]] = []
    for node in review_nodes or []:
        if not isinstance(node, dict):
            continue
        state = str(node.get("state") or "").upper()
        if state not in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
            continue
        auth = node.get("author") or {}
        login = str(auth.get("login") or "").strip()
        if not login:
            continue
        assoc = str(node.get("authorAssociation") or "NONE").upper()
        can_push_raw = node.get("authorCanPushToRepository")
        if can_push_raw is None:
            can_push = assoc in {"OWNER", "MEMBER", "COLLABORATOR"}
        else:
            can_push = bool(can_push_raw)
        commit_oid = str(((node.get("commit") or {}).get("oid")) or "")
        out.append(
            {
                "login": login,
                "avatar_url": str(
                    auth.get("avatarUrl") or f"https://avatars.githubusercontent.com/{login}"
                ),
                "state": state,
                "author_association": assoc,
                "author_can_push": can_push,
                "commit_oid": commit_oid,
                "is_current_head": bool(not head_sha or not commit_oid or commit_oid == head_sha),
                "submitted_at": str(node.get("submittedAt") or ""),
            }
        )
    return out


async def fetch_branch_protection_policy(
    client: httpx.AsyncClient,
    owner: str,
    repo: str,
    base_branch: str,
    *,
    graphql_rule: dict[str, Any] | None = None,
    allowed_merge_methods: list[str] | None = None,
) -> dict[str, Any]:
    """Resolve branch merge requirements via GraphQL protection -> GitHub Rulesets -> Apache `.asf.yaml` (cached 10m)."""
    cache_key = (owner.lower(), repo.lower(), base_branch)
    methods_fallback = list(allowed_merge_methods or ["squash", "merge", "rebase"])

    # 1. Direct GraphQL branchProtectionRule (available when token has admin/read protection access)
    gql_policy = _normalize_graphql_branch_protection(graphql_rule)
    if gql_policy is not None:
        if not gql_policy["allowed_merge_methods"]:
            gql_policy["allowed_merge_methods"] = methods_fallback
        _BRANCH_POLICY_CACHE[cache_key] = (time.monotonic(), dict(gql_policy))
        return gql_policy

    cached = _BRANCH_POLICY_CACHE.get(cache_key)
    if cached and (time.monotonic() - cached[0]) < _BRANCH_POLICY_TTL_SECONDS:
        cached_policy = dict(cached[1])
        if allowed_merge_methods:
            cached_policy["allowed_merge_methods"] = list(allowed_merge_methods)
        return cached_policy

    policy: dict[str, Any] = {
        "required_approving_review_count": 0,
        "dismiss_stale_reviews": False,
        "require_code_owner_reviews": False,
        "strict_status_checks": False,
        "required_status_checks": [],
        "requires_conversation_resolution": False,
        "allowed_merge_methods": methods_fallback,
        "rule_source": "none",
    }

    # 2. GitHub Repository Rulesets (/repos/{o}/{r}/rules/branches/{base}) — readable without admin
    try:
        rs_resp = await client.get(f"/repos/{owner}/{repo}/rules/branches/{base_branch}")
        if rs_resp.status_code == 200:
            rules = rs_resp.json()
            if isinstance(rules, list) and rules:
                matched_ruleset = False
                for rule in rules:
                    if not isinstance(rule, dict):
                        continue
                    rtype = str(rule.get("type") or "")
                    params = rule.get("parameters") or {}
                    if rtype == "pull_request" and isinstance(params, dict):
                        matched_ruleset = True
                        cnt = params.get("required_approving_review_count")
                        if isinstance(cnt, int) and cnt > policy["required_approving_review_count"]:
                            policy["required_approving_review_count"] = cnt
                        if params.get("dismiss_stale_reviews_on_push"):
                            policy["dismiss_stale_reviews"] = True
                        if params.get("require_code_owner_review"):
                            policy["require_code_owner_reviews"] = True
                        if params.get("required_review_thread_resolution"):
                            policy["requires_conversation_resolution"] = True
                    elif rtype == "required_status_checks" and isinstance(params, dict):
                        matched_ruleset = True
                        if params.get("strict_required_status_checks_policy"):
                            policy["strict_status_checks"] = True
                        for chk in params.get("required_status_checks") or []:
                            if isinstance(chk, dict) and chk.get("context"):
                                ctx = str(chk["context"])
                                if ctx not in policy["required_status_checks"]:
                                    policy["required_status_checks"].append(ctx)
                if matched_ruleset:
                    policy["rule_source"] = "ruleset"
    except Exception as exc:
        logger.debug("Rulesets fetch skipped for %s/%s@%s: %s", owner, repo, base_branch, exc)

    # 3. Apache `.asf.yaml` (authoritative source of truth for apache/* repositories)
    if policy["rule_source"] == "none":
        try:
            asf_resp = await client.get(
                f"/repos/{owner}/{repo}/contents/.asf.yaml",
                params={"ref": base_branch},
                headers={"Accept": "application/vnd.github.raw+json"},
            )
            if asf_resp.status_code == 200 and asf_resp.text.strip():
                asf_policy = parse_asf_yaml_branch_policy(asf_resp.text, base_branch)
                if asf_policy is not None:
                    if not asf_policy["allowed_merge_methods"]:
                        asf_policy["allowed_merge_methods"] = methods_fallback
                    policy = asf_policy
        except Exception as exc:
            logger.debug(".asf.yaml fetch skipped for %s/%s@%s: %s", owner, repo, base_branch, exc)

    if allowed_merge_methods:
        policy["allowed_merge_methods"] = list(allowed_merge_methods)
    _BRANCH_POLICY_CACHE[cache_key] = (time.monotonic(), dict(policy))
    return policy


def _allowed_methods_from_repo_node(repo_node: dict[str, Any] | None) -> list[str]:
    if not isinstance(repo_node, dict):
        return ["squash", "merge", "rebase"]
    methods: list[str] = []
    if repo_node.get("squashMergeAllowed") is True:
        methods.append("squash")
    if repo_node.get("mergeCommitAllowed") is True:
        methods.append("merge")
    if repo_node.get("rebaseMergeAllowed") is True:
        methods.append("rebase")
    return methods or ["squash", "merge", "rebase"]


def _summarize_rollup_contexts(ctx_nodes: list[Any]) -> dict[str, Any]:
    """Normalize GitHub GraphQL statusCheckRollup.contexts.nodes into a standard CI summary dict."""
    failing_checks: list[dict[str, Any]] = []
    pending_checks: list[str] = []
    passed_checks: list[str] = []
    all_checks: list[dict[str, Any]] = []
    for cn in ctx_nodes:
        if not isinstance(cn, dict):
            continue
        tname = cn.get("__typename")
        if tname == "CheckRun":
            name = str(cn.get("name") or "check")
            st = str(cn.get("status") or "").upper()
            conc = str(cn.get("conclusion") or "").upper()
            url = str(cn.get("detailsUrl") or "")
            title = str(cn.get("title") or "")
            summary = str(cn.get("summary") or "")[:1200]
            if st != "COMPLETED":
                pending_checks.append(name)
                c_state = "pending"
            elif conc in {"SUCCESS", "NEUTRAL", "SKIPPED"}:
                passed_checks.append(name)
                c_state = "passing"
            elif conc == "ACTION_REQUIRED":
                pending_checks.append(name)
                c_state = "action_required"
            else:
                failing_checks.append(
                    {
                        "name": name,
                        "conclusion": conc.lower() or "failure",
                        "html_url": url,
                        "title": title,
                        "summary": summary,
                    }
                )
                c_state = "failing"
            all_checks.append(
                {
                    "name": name,
                    "status": c_state,
                    "conclusion": conc.lower(),
                    "html_url": url,
                    "title": title,
                    "summary": summary,
                }
            )
        elif tname == "StatusContext":
            name = str(cn.get("context") or "status")
            st = str(cn.get("state") or "").upper()
            url = str(cn.get("targetUrl") or "")
            desc = str(cn.get("description") or "")
            if st == "SUCCESS":
                passed_checks.append(name)
                c_state = "passing"
            elif st in {"PENDING", "EXPECTED"}:
                pending_checks.append(name)
                c_state = "pending"
            else:
                failing_checks.append(
                    {
                        "name": name,
                        "conclusion": st.lower() or "failure",
                        "html_url": url,
                        "title": desc,
                        "summary": desc,
                    }
                )
                c_state = "failing"
            all_checks.append(
                {
                    "name": name,
                    "status": c_state,
                    "conclusion": st.lower(),
                    "html_url": url,
                    "title": desc,
                    "summary": desc,
                }
            )

    ci_overall = "none"
    if failing_checks:
        ci_overall = "failing"
    elif any(c.get("status") == "action_required" for c in all_checks) and not passed_checks:
        ci_overall = "action_required"
    elif pending_checks:
        ci_overall = "pending"
    elif passed_checks:
        ci_overall = "passing"

    return {
        "overall": ci_overall,
        "total": len(all_checks),
        "passed_count": len(passed_checks),
        "pending_count": len(pending_checks),
        "failing_count": len(failing_checks),
        "passed": passed_checks,
        "pending": pending_checks,
        "failing": failing_checks,
        "checks": all_checks,
    }


async def _fetch_workflow_runs_ci_fallback(
    client: httpx.AsyncClient, owner: str, repo: str, head_sha: str
) -> dict[str, Any] | None:
    """Fallback to `/actions/runs?head_sha=...` for PRs whose workflows await maintainer approval (`action_required`) or hit `startup_failure`."""
    if not head_sha:
        return None
    try:
        wr_resp = await client.get(
            f"/repos/{owner}/{repo}/actions/runs",
            params={"head_sha": head_sha, "per_page": 50},
        )
        if wr_resp.status_code != 200:
            return None
        runs = wr_resp.json().get("workflow_runs") or []
        if not runs:
            return None
    except Exception as exc:
        logger.debug("Workflow runs fallback skipped for %s/%s@%s: %s", owner, repo, head_sha[:7], exc)
        return None

    # Deduplicate by workflow name keeping latest run
    latest_by_name: dict[str, dict[str, Any]] = {}
    for run in runs:
        if not isinstance(run, dict):
            continue
        name = str(run.get("name") or "workflow")
        if name not in latest_by_name:
            latest_by_name[name] = run

    failing_checks: list[dict[str, Any]] = []
    pending_checks: list[str] = []
    passed_checks: list[str] = []
    all_checks: list[dict[str, Any]] = []
    action_required_count = 0

    for name, run in latest_by_name.items():
        st = str(run.get("status") or "").lower()
        conc = str(run.get("conclusion") or "").lower()
        url = str(run.get("html_url") or "")
        run_id = run.get("id")
        if conc == "action_required" or st in {"waiting", "action_required"}:
            action_required_count += 1
            pending_checks.append(name)
            all_checks.append(
                {
                    "name": name,
                    "run_id": run_id,
                    "status": "action_required",
                    "conclusion": "action_required",
                    "html_url": url,
                    "title": "首次贡献者 PR：等待仓库维护者审批运行 GitHub Actions 工作流",
                    "summary": "",
                }
            )
        elif st != "completed":
            pending_checks.append(name)
            all_checks.append(
                {
                    "name": name,
                    "status": "pending",
                    "conclusion": conc,
                    "html_url": url,
                    "title": f"工作流状态：{st}",
                    "summary": "",
                }
            )
        elif conc in {"success", "neutral", "skipped"}:
            passed_checks.append(name)
            all_checks.append(
                {
                    "name": name,
                    "status": "passing",
                    "conclusion": conc,
                    "html_url": url,
                    "title": "",
                    "summary": "",
                }
            )
        else:
            title_hint = (
                "工作流启动失败 (startup_failure)，常见于 Fork PR 缺少工作流权限或 YAML 触发配置限制"
                if conc == "startup_failure"
                else f"工作流执行失败 ({conc})"
            )
            failing_checks.append(
                {
                    "name": name,
                    "conclusion": conc or "failure",
                    "html_url": url,
                    "title": title_hint,
                    "summary": "",
                }
            )
            all_checks.append(
                {
                    "name": name,
                    "status": "failing",
                    "conclusion": conc or "failure",
                    "html_url": url,
                    "title": title_hint,
                    "summary": "",
                }
            )

    ci_overall = "none"
    if action_required_count > 0 and (not passed_checks or failing_checks):
        ci_overall = "action_required"
    elif failing_checks:
        ci_overall = "failing"
    elif pending_checks:
        ci_overall = "pending"
    elif passed_checks:
        ci_overall = "passing"

    return {
        "overall": ci_overall,
        "total": len(all_checks),
        "passed_count": len(passed_checks),
        "pending_count": len(pending_checks),
        "failing_count": len(failing_checks),
        "action_required_count": action_required_count,
        "passed": passed_checks,
        "pending": pending_checks,
        "failing": failing_checks,
        "checks": all_checks,
        "source": "actions_workflow_runs",
    }


def format_conflict_comment_markdown(
    *,
    pr_number: int,
    base_branch: str,
    conflicted_files: list[str],
    git_apply_patch: str,
    resolution_guide_markdown: str,
    verification_status: str,
    verification_log: str = "",
) -> str:
    """Format a verified, directly applicable `git apply` patch block + guidance comment for GitHub PRs."""
    files_md = "\n".join(f"- `{f}`" for f in conflicted_files) or "- (none detected)"
    badge = "✅ Verified (`git apply --check` + build/test passed)" if verification_status == "VERIFIED_PASS" else f"⚠️ Status: `{verification_status}`"
    log_section = ""
    if verification_log.strip():
        snippet = verification_log.strip()[-2000:]
        log_section = f"\n<details>\n<summary>Verification Output</summary>\n\n```text\n{snippet}\n```\n</details>\n"

    return (
        f"## 🔧 Conflict Resolution Patch & Guidance for PR #{pr_number}\n\n"
        f"**Target Base Branch**: `{base_branch}` | **Verification**: {badge}\n\n"
        f"### Conflicted Files\n{files_md}\n\n"
        f"### File-by-File Resolution Guidance\n{resolution_guide_markdown.strip()}\n\n"
        f"### Ready-to-Apply Patch (`git apply`)\n"
        f"Run the following commands on your PR branch after syncing `{base_branch}`:\n\n"
        f"```bash\n"
        f"git fetch origin {base_branch}\n"
        f"git merge origin/{base_branch} || true\n"
        f"git apply << 'DEEPREVIEWER_PATCH_EOF'\n"
        f"{git_apply_patch.rstrip()}\n"
        f"DEEPREVIEWER_PATCH_EOF\n"
        f"git add {' '.join(conflicted_files)}\n"
        f"git commit -m \"chore: resolve merge conflicts with {base_branch}\"\n"
        f"```\n"
        f"{log_section}\n"
        f"---\n"
        f"*Generated by DeepReviewer (Merge operations are disabled by system policy).*"
    )


class GitHubGateway:
    """Async GitHub client enforcing NoMergeGuardTransport, ETag conditional caching, and rate-limit tracking."""

    def __init__(
        self,
        access_token: str,
        *,
        protected_branches: tuple[str, ...] = DEFAULT_PROTECTED_BRANCHES,
        transport: httpx.AsyncBaseTransport | None = None,
        api_base: str = GITHUB_API_BASE,
        ca_bundle: str | None = None,
    ) -> None:
        self._access_token = access_token
        self._api_base = api_base.rstrip("/")
        self._ca_bundle = (ca_bundle or "").strip() or None
        self._guard_transport = NoMergeGuardTransport(
            wrapped=transport,
            protected_branches=protected_branches,
        )
        self._client = httpx.AsyncClient(
            base_url=self._api_base,
            transport=self._guard_transport,
            verify=_resolve_ssl_verify(self._ca_bundle),
            timeout=30.0,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "DeepReviewer-Cloud/1.0",
            },
        )
        self._etag_cache: dict[str, CachedResponse] = {}
        self.rate_limit = RateLimitState()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> GitHubGateway:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.aclose()

    def _update_rate_limit(self, headers: httpx.Headers) -> None:
        rem = headers.get("x-ratelimit-remaining")
        if rem is not None and rem.isdigit():
            self.rate_limit.remaining = int(rem)
        reset = headers.get("x-ratelimit-reset")
        if reset is not None and reset.isdigit():
            self.rate_limit.reset_at = datetime.fromtimestamp(int(reset), tz=UTC)

    async def _get_json(self, path: str, *, params: dict[str, Any] | None = None, use_etag: bool = True) -> Any:
        cache_key = f"{path}?{httpx.QueryParams(params or {})}"
        headers: dict[str, str] = {}
        if use_etag and cache_key in self._etag_cache:
            headers["If-None-Match"] = self._etag_cache[cache_key].etag

        resp = await self._client.get(path, params=params, headers=headers)
        self._update_rate_limit(resp.headers)
        if resp.status_code == 304 and cache_key in self._etag_cache:
            return self._etag_cache[cache_key].data
        resp.raise_for_status()
        data = resp.json()
        etag = resp.headers.get("etag")
        if use_etag and etag:
            self._etag_cache[cache_key] = CachedResponse(etag=etag, data=data)
        return data

    async def get_authenticated_user(self) -> dict[str, Any]:
        return await self._get_json("/user", use_etag=False)

    async def get_repository(self, owner: str, repo: str) -> dict[str, Any]:
        return await self._get_json(f"/repos/{owner}/{repo}")

    async def list_open_pulls(
        self, owner: str, repo: str, *, per_page: int = 100, max_pages: int = 10
    ) -> list[PullRequestSnapshot]:
        all_snaps: list[PullRequestSnapshot] = []
        capped_per_page = max(1, min(100, per_page))
        for page in range(1, max_pages + 1):
            items = await self._get_json(
                f"/repos/{owner}/{repo}/pulls",
                params={
                    "state": "open",
                    "sort": "updated",
                    "direction": "desc",
                    "per_page": capped_per_page,
                    "page": page,
                },
            )
            if not isinstance(items, list) or not items:
                break
            all_snaps.extend(self._to_pr_snapshot(item) for item in items if isinstance(item, dict))
            if len(items) < capped_per_page:
                break
        return all_snaps

    async def get_pull_request(self, owner: str, repo: str, pr_number: int) -> PullRequestSnapshot:
        data = await self._get_json(f"/repos/{owner}/{repo}/pulls/{pr_number}")
        return self._to_pr_snapshot(data)

    async def get_pull_diff(self, owner: str, repo: str, pr_number: int) -> str:
        resp = await self._client.get(
            f"/repos/{owner}/{repo}/pulls/{pr_number}",
            headers={"Accept": "application/vnd.github.v3.diff"},
        )
        self._update_rate_limit(resp.headers)
        resp.raise_for_status()
        return cap_unified_diff_cleanly(resp.text)

    async def get_ci_summary(self, owner: str, repo: str, head_sha: str) -> dict[str, Any]:
        """Fetch check runs & workflow runs for a commit SHA, plus failing check diagnostics."""
        checks_data = await self._get_json(f"/repos/{owner}/{repo}/commits/{head_sha}/check-runs")
        check_runs = checks_data.get("check_runs", [])
        if not check_runs:
            wf_fallback = await _fetch_workflow_runs_ci_fallback(
                self._client, owner, repo, head_sha
            )
            if wf_fallback is not None:
                return wf_fallback
        failing: list[dict[str, Any]] = []
        pending: list[str] = []
        passed: list[str] = []
        for run in check_runs:
            name = run.get("name", "unknown")
            status = run.get("status", "")
            conclusion = run.get("conclusion")
            if status != "completed":
                pending.append(name)
            elif conclusion in {"success", "neutral", "skipped"}:
                passed.append(name)
            else:
                output = run.get("output") or {}
                failing.append(
                    {
                        "name": name,
                        "conclusion": conclusion,
                        "html_url": run.get("html_url", ""),
                        "title": output.get("title", ""),
                        "summary": (output.get("summary") or "")[:1500],
                    }
                )
        overall = "passing"
        if failing:
            overall = "failing"
        elif pending:
            overall = "pending"
        elif not check_runs:
            overall = "none"
        return {
            "overall": overall,
            "total": len(check_runs),
            "passed_count": len(passed),
            "pending_count": len(pending),
            "failing_count": len(failing),
            "passed": passed,
            "pending": pending,
            "failing": failing,
        }

    async def publish_review(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        commit_id: str,
        body: str,
        comments: list[dict[str, Any]] | None = None,
        event: str = "COMMENT",
    ) -> dict[str, Any]:
        """Submit a GitHub PR review (COMMENT or REQUEST_CHANGES only; never merges)."""
        allowed_events = {"COMMENT", "REQUEST_CHANGES"}
        safe_event = event if event in allowed_events else "COMMENT"
        payload: dict[str, Any] = {
            "commit_id": commit_id,
            "body": body,
            "event": safe_event,
        }
        if comments:
            payload["comments"] = comments
        resp = await self._client.post(f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews", json=payload)
        self._update_rate_limit(resp.headers)
        resp.raise_for_status()
        return resp.json()

    async def publish_issue_comment(self, owner: str, repo: str, pr_number: int, body: str) -> dict[str, Any]:
        resp = await self._client.post(
            f"/repos/{owner}/{repo}/issues/{pr_number}/comments",
            json={"body": body},
        )
        self._update_rate_limit(resp.headers)
        resp.raise_for_status()
        return resp.json()

    async def create_commit_status(
        self,
        owner: str,
        repo: str,
        sha: str,
        *,
        state: str,
        context: str = "deepreviewer/review",
        description: str = "",
        target_url: str = "",
    ) -> dict[str, Any]:
        """Publish an opt-in GitHub Commit Status (`pending` | `success` | `failure` | `error`); never merges."""
        clean_sha = sha.strip()
        if not clean_sha:
            raise ValueError("Commit SHA is required to publish a commit status")
        normalized_state = state.strip().lower()
        if normalized_state not in {"pending", "success", "failure", "error"}:
            normalized_state = "error"
        payload: dict[str, Any] = {
            "state": normalized_state,
            "context": (context or "deepreviewer/review").strip()[:100],
            "description": (description or "").strip()[:140],
        }
        clean_url = (target_url or "").strip()
        if clean_url.startswith(("https://", "http://")):
            payload["target_url"] = clean_url
        resp = await self._client.post(
            f"/repos/{owner}/{repo}/statuses/{clean_sha}",
            json=payload,
        )
        self._update_rate_limit(resp.headers)
        resp.raise_for_status()
        return dict(resp.json())

    async def publish_conflict_patch_comment(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        base_branch: str,
        conflicted_files: list[str],
        git_apply_patch: str,
        resolution_guide_markdown: str,
        verification_status: str,
        verification_log: str = "",
    ) -> dict[str, Any]:
        body = format_conflict_comment_markdown(
            pr_number=pr_number,
            base_branch=base_branch,
            conflicted_files=conflicted_files,
            git_apply_patch=git_apply_patch,
            resolution_guide_markdown=resolution_guide_markdown,
            verification_status=verification_status,
            verification_log=verification_log,
        )
        return await self.publish_issue_comment(owner, repo, pr_number, body)

    async def raw_request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Exposed primarily for policy verification tests — still traverses NoMergeGuardTransport."""
        return await self._client.request(method, path, **kwargs)

    @staticmethod
    def _to_pr_snapshot(data: dict[str, Any]) -> PullRequestSnapshot:
        user_obj = data.get("user") or {}
        author_login = str(user_obj.get("login") or "unknown")
        return PullRequestSnapshot(
            number=int(data["number"]),
            title=str(data.get("title") or ""),
            body=str(data.get("body") or ""),
            author=author_login,
            html_url=str(data.get("html_url") or ""),
            state=str(data.get("state") or "open"),
            merged=bool(data.get("merged") or data.get("merged_at")),
            draft=bool(data.get("draft", False)),
            base_branch=str((data.get("base") or {}).get("ref") or "master"),
            base_sha=str((data.get("base") or {}).get("sha") or ""),
            head_branch=str((data.get("head") or {}).get("ref") or ""),
            head_sha=str((data.get("head") or {}).get("sha") or ""),
            mergeable=data.get("mergeable"),
            mergeable_state=str(data.get("mergeable_state") or "unknown"),
            labels=[str(lbl.get("name", "")) for lbl in (data.get("labels") or []) if isinstance(lbl, dict)],
            updated_at=str(data.get("updated_at") or ""),
            additions=int(data.get("additions") or 0),
            deletions=int(data.get("deletions") or 0),
            changed_files=int(data.get("changed_files") or 0),
            author_avatar_url=str(
                user_obj.get("avatar_url") or f"https://avatars.githubusercontent.com/{author_login}"
            ),
            merged_at=str(data.get("merged_at") or ""),
            merged_by=str((data.get("merged_by") or {}).get("login") or ""),
        )


async def exchange_github_oauth_code(
    *,
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
    token_url: str = GITHUB_OAUTH_ACCESS_TOKEN_URL,
    ca_bundle: str | None = None,
) -> dict[str, Any]:
    """Exchange GitHub.com or GHES OAuth App authorization code for user access token."""
    async with httpx.AsyncClient(
        timeout=20.0, verify=_resolve_ssl_verify(ca_bundle)
    ) as client:
        resp = await client.post(
            token_url,
            headers={"Accept": "application/json"},
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        if "error" in data:
            raise RuntimeError(f"GitHub OAuth exchange failed: {data.get('error_description') or data['error']}")
        return data


_OPEN_PULLS_GRAPHQL_QUERY = """
query($owner: String!, $name: String!, $first: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    squashMergeAllowed
    mergeCommitAllowed
    rebaseMergeAllowed
    pullRequests(
      states: [OPEN]
      first: $first
      after: $after
      orderBy: {field: UPDATED_AT, direction: DESC}
    ) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        number
        title
        body
        url
        state
        isDraft
        updatedAt
        additions
        deletions
        changedFiles
        mergeable
        mergeStateStatus
        reviewDecision
        maintainerCanModify
        baseRefName
        baseRefOid
        baseRef {
          branchProtectionRule {
            requiresApprovingReviews
            requiredApprovingReviewCount
            requiresCodeOwnerReviews
            dismissesStaleReviews
            requiresStatusChecks
            requiresStrictStatusChecks
            requiredStatusCheckContexts
            requiresConversationResolution
          }
        }
        headRefName
        headRefOid
        headRepository {
          nameWithOwner
        }
        author {
          login
          avatarUrl
        }
        labels(first: 10) {
          nodes {
            name
          }
        }
        latestOpinionatedReviews(first: 15) {
          nodes {
            state
            authorAssociation
            authorCanPushToRepository
            submittedAt
            author {
              login
              avatarUrl
            }
            commit {
              oid
            }
          }
        }
        commits(last: 1) {
          nodes {
            commit {
              statusCheckRollup {
                state
                contexts(first: 30) {
                  nodes {
                    __typename
                    ... on CheckRun {
                      name
                      status
                      conclusion
                      detailsUrl
                      title
                    }
                    ... on StatusContext {
                      context
                      state
                      description
                      targetUrl
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
"""


async def _fetch_open_pulls_graphql(
    client: httpx.AsyncClient,
    owner: str,
    repo: str,
    *,
    per_page: int = 100,
    max_pages: int = 10,
) -> list[PullRequestSnapshot]:
    """Fetch all open PRs including +/- diff stats, mergeable conflict state, and CI rollup in 1 GraphQL call per 100 PRs."""
    results: list[PullRequestSnapshot] = []
    cursor: str | None = None
    batch_size = max(1, min(100, per_page))

    for _ in range(max_pages):
        resp = await client.post(
            "/graphql",
            json={
                "query": _OPEN_PULLS_GRAPHQL_QUERY,
                "variables": {
                    "owner": owner,
                    "name": repo,
                    "first": batch_size,
                    "after": cursor,
                },
            },
        )
        resp.raise_for_status()
        body = resp.json()
        if body.get("errors"):
            raise RuntimeError(f"GitHub GraphQL error: {body['errors']}")
        repo_node = (body.get("data") or {}).get("repository") or {}
        allowed_methods = _allowed_methods_from_repo_node(repo_node)
        pr_conn = repo_node.get("pullRequests") or {}
        nodes = pr_conn.get("nodes") or []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            author_obj = node.get("author") or {}
            author_login = str(author_obj.get("login") or "ghost")
            mergeable_raw = str(node.get("mergeable") or "UNKNOWN").upper()
            merge_state_raw = str(node.get("mergeStateStatus") or "").upper()
            review_decision_raw = str(node.get("reviewDecision") or "").upper()
            is_conflicting = mergeable_raw == "CONFLICTING" or merge_state_raw == "DIRTY"
            mergeable_bool: bool | None = (
                False
                if is_conflicting
                else (True if mergeable_raw == "MERGEABLE" else None)
            )
            mergeable_state = (
                "dirty"
                if is_conflicting
                else ("clean" if mergeable_raw == "MERGEABLE" else "unknown")
            )
            head_repo_name = str(((node.get("headRepository") or {}).get("nameWithOwner")) or "")
            maint_can_mod = bool(node.get("maintainerCanModify", False))
            base_branch_name = str(node.get("baseRefName") or "master")
            head_oid = str(node.get("headRefOid") or "")
            gql_bp = ((node.get("baseRef") or {}).get("branchProtectionRule"))
            branch_policy = await fetch_branch_protection_policy(
                client,
                owner,
                repo,
                base_branch_name,
                graphql_rule=gql_bp if isinstance(gql_bp, dict) else None,
                allowed_merge_methods=allowed_methods,
            )
            opinionated_reviews = _normalize_opinionated_reviews(
                ((node.get("latestOpinionatedReviews") or {}).get("nodes")) or [],
                head_sha=head_oid,
            )
            merge_gate_hint = {
                "merge_state_status": merge_state_raw,
                "review_decision": review_decision_raw,
                "opinionated_reviews": opinionated_reviews,
                "branch_policy": branch_policy,
            }
            commit_nodes = ((node.get("commits") or {}).get("nodes")) or []
            rollup_state = ""
            ci_summary_hint: dict[str, Any] | None = None
            if commit_nodes and isinstance(commit_nodes[0], dict):
                rollup = (commit_nodes[0].get("commit") or {}).get("statusCheckRollup") or {}
                rollup_state = str(rollup.get("state") or "").upper()
                ctx_nodes = ((rollup.get("contexts") or {}).get("nodes")) or []
                if ctx_nodes:
                    ci_summary_hint = _summarize_rollup_contexts(ctx_nodes)
            ci_hint = (
                str(ci_summary_hint["overall"])
                if ci_summary_hint
                else (
                    "passing"
                    if rollup_state == "SUCCESS"
                    else (
                        "failing"
                        if rollup_state in {"FAILURE", "ERROR"}
                        else ("pending" if rollup_state in {"PENDING", "EXPECTED"} else "none")
                    )
                )
            )
            label_nodes = ((node.get("labels") or {}).get("nodes")) or []
            labels = [str(lb.get("name")) for lb in label_nodes if isinstance(lb, dict) and lb.get("name")]
            results.append(
                PullRequestSnapshot(
                    number=int(node["number"]),
                    title=str(node.get("title") or ""),
                    body=str(node.get("body") or ""),
                    author=author_login,
                    html_url=str(node.get("url") or ""),
                    state=str(node.get("state") or "OPEN").lower(),
                    merged=False,
                    draft=bool(node.get("isDraft", False)),
                    base_branch=str(node.get("baseRefName") or "master"),
                    base_sha=str(node.get("baseRefOid") or ""),
                    head_branch=str(node.get("headRefName") or ""),
                    head_sha=str(node.get("headRefOid") or ""),
                    mergeable=mergeable_bool,
                    mergeable_state=mergeable_state,
                    labels=labels,
                    updated_at=str(node.get("updatedAt") or ""),
                    additions=int(node.get("additions") or 0),
                    deletions=int(node.get("deletions") or 0),
                    changed_files=int(node.get("changedFiles") or 0),
                    author_avatar_url=str(
                        author_obj.get("avatarUrl")
                        or f"https://avatars.githubusercontent.com/{author_login}"
                    ),
                    head_repo_full_name=head_repo_name,
                    maintainer_can_modify=maint_can_mod,
                    ci_status_hint=ci_hint,
                    ci_summary_hint=ci_summary_hint,
                    merge_state_status=merge_state_raw,
                    review_decision=review_decision_raw,
                    merge_gate_hint=merge_gate_hint,
                )
            )
        page_info = pr_conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage") or not page_info.get("endCursor"):
            break
        cursor = str(page_info["endCursor"])
    return results


async def fetch_public_or_authed_open_pulls(
    owner: str,
    repo: str,
    *,
    access_token: str | None = None,
    per_page: int = 100,
    max_pages: int = 10,
    request_timeout: float = 12.0,
    api_base: str = GITHUB_API_BASE,
    ca_bundle: str | None = None,
) -> list[PullRequestSnapshot]:
    """Fetch all open PRs from GitHub/GHES API (GraphQL when authed for instant +/- & CI stats, REST fallback)."""
    headers: dict[str, str] = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DeepReviewer-Cloud/1.0",
    }
    has_live_token = bool(access_token and not access_token.startswith("gho_demo_"))
    if has_live_token:
        headers["Authorization"] = f"Bearer {access_token}"

    capped_per_page = max(1, min(100, per_page))
    guard = NoMergeGuardTransport()
    resolved_base = (api_base or GITHUB_API_BASE).rstrip("/")
    async with httpx.AsyncClient(
        base_url=resolved_base,
        transport=guard,
        verify=_resolve_ssl_verify(ca_bundle),
        headers=headers,
        timeout=request_timeout,
    ) as client:
        if has_live_token:
            try:
                return await _fetch_open_pulls_graphql(
                    client, owner, repo, per_page=capped_per_page, max_pages=max_pages
                )
            except Exception as exc:
                logger.warning(
                    "GitHub GraphQL open PR fetch failed for %s/%s, falling back to REST: %s",
                    owner,
                    repo,
                    exc,
                )

        results: list[PullRequestSnapshot] = []
        auth_stripped = False
        for page in range(1, max_pages + 1):
            req_headers = {"Authorization": ""} if auth_stripped else None
            if auth_stripped:
                # Explicitly omit Authorization header when retrying anonymously on public repos
                client.headers.pop("Authorization", None)
                req_headers = None
            resp = await client.get(
                f"/repos/{owner}/{repo}/pulls",
                params={
                    "state": "open",
                    "sort": "updated",
                    "direction": "desc",
                    "per_page": capped_per_page,
                    "page": page,
                },
                headers=req_headers,
            )
            if resp.status_code == 401 and has_live_token and not auth_stripped:
                logger.warning(
                    "GitHub REST open PR fetch got 401 for %s/%s; retrying unauthenticated for public repo",
                    owner,
                    repo,
                )
                auth_stripped = True
                client.headers.pop("Authorization", None)
                resp = await client.get(
                    f"/repos/{owner}/{repo}/pulls",
                    params={
                        "state": "open",
                        "sort": "updated",
                        "direction": "desc",
                        "per_page": capped_per_page,
                        "page": page,
                    },
                )
            resp.raise_for_status()
            items = resp.json()
            if not isinstance(items, list) or not items:
                break
            results.extend(GitHubGateway._to_pr_snapshot(it) for it in items if isinstance(it, dict))
            if len(items) < capped_per_page:
                break
        return results


async def fetch_single_pull_state_summary(
    owner: str,
    repo: str,
    pr_number: int,
    *,
    access_token: str | None = None,
    request_timeout: float = 10.0,
    api_base: str = GITHUB_API_BASE,
    ca_bundle: str | None = None,
) -> PullRequestSnapshot | None:
    """Lightweight single-PR state fetch (`open`/`closed`/`merged`, `merged_by`, `merged_at`) with 401 public fallback."""
    headers: dict[str, str] = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DeepReviewer-Cloud/1.0",
    }
    has_live_token = bool(access_token and not access_token.startswith("gho_demo_"))
    if has_live_token:
        headers["Authorization"] = f"Bearer {access_token}"

    guard = NoMergeGuardTransport()
    resolved_base = (api_base or GITHUB_API_BASE).rstrip("/")
    async with httpx.AsyncClient(
        base_url=resolved_base,
        transport=guard,
        verify=_resolve_ssl_verify(ca_bundle),
        headers=headers,
        timeout=request_timeout,
    ) as client:
        resp = await client.get(f"/repos/{owner}/{repo}/pulls/{pr_number}")
        if resp.status_code == 401 and has_live_token:
            logger.warning(
                "GitHub single PR state fetch got 401 for %s/%s#%d; retrying unauthenticated",
                owner,
                repo,
                pr_number,
            )
            client.headers.pop("Authorization", None)
            resp = await client.get(f"/repos/{owner}/{repo}/pulls/{pr_number}")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return GitHubGateway._to_pr_snapshot(resp.json())


async def fetch_public_or_authed_pull_detail_and_ci(
    owner: str,
    repo: str,
    pr_number: int,
    *,
    access_token: str | None = None,
    include_diff: bool = True,
    request_timeout: float = 10.0,
    api_base: str = GITHUB_API_BASE,
    ca_bundle: str | None = None,
) -> tuple[PullRequestSnapshot, str, str]:
    """Fetch single PR full metadata, CI status (`passing`|`failing`|`pending`), and Unified Diff from GitHub/GHES."""
    headers: dict[str, str] = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DeepReviewer-Cloud/1.0",
    }
    has_live_token = bool(access_token and not access_token.startswith("gho_demo_"))
    if has_live_token:
        headers["Authorization"] = f"Bearer {access_token}"

    guard = NoMergeGuardTransport()
    resolved_base = (api_base or GITHUB_API_BASE).rstrip("/")
    async with httpx.AsyncClient(
        base_url=resolved_base,
        transport=guard,
        verify=_resolve_ssl_verify(ca_bundle),
        headers=headers,
        timeout=request_timeout,
    ) as client:
        pr_resp = await client.get(f"/repos/{owner}/{repo}/pulls/{pr_number}")
        if pr_resp.status_code == 401 and has_live_token:
            logger.warning(
                "GitHub PR detail fetch got 401 for %s/%s#%d; retrying unauthenticated",
                owner,
                repo,
                pr_number,
            )
            client.headers.pop("Authorization", None)
            pr_resp = await client.get(f"/repos/{owner}/{repo}/pulls/{pr_number}")
        pr_resp.raise_for_status()
        snap = GitHubGateway._to_pr_snapshot(pr_resp.json())

        ci_status = "pending"
        if snap.head_sha:
            try:
                cr_resp = await client.get(
                    f"/repos/{owner}/{repo}/commits/{snap.head_sha}/check-runs"
                )
                if cr_resp.status_code == 200:
                    runs = cr_resp.json().get("check_runs") or []
                    if any(
                        r.get("status") == "completed"
                        and r.get("conclusion") not in {"success", "neutral", "skipped"}
                        for r in runs
                    ):
                        ci_status = "failing"
                    elif any(r.get("status") != "completed" for r in runs):
                        ci_status = "pending"
                    elif runs:
                        ci_status = "passing"
            except Exception as exc:
                logger.debug("Check-runs fetch skipped for %s/%s#%d: %s", owner, repo, pr_number, exc)

        raw_diff = ""
        if include_diff:
            try:
                d_resp = await client.get(
                    f"/repos/{owner}/{repo}/pulls/{pr_number}",
                    headers={"Accept": "application/vnd.github.v3.diff"},
                )
                if d_resp.status_code == 200:
                    raw_diff = cap_unified_diff_cleanly(d_resp.text)
            except Exception as exc:
                logger.debug("Diff fetch skipped for %s/%s#%d: %s", owner, repo, pr_number, exc)

        return snap, ci_status, raw_diff


_PR_FULL_CONTEXT_GRAPHQL_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    squashMergeAllowed
    mergeCommitAllowed
    rebaseMergeAllowed
    pullRequest(number: $number) {
      number
      title
      body
      url
      state
      merged
      mergedAt
      mergedBy { login }
      isDraft
      updatedAt
      additions
      deletions
      changedFiles
      mergeable
      mergeStateStatus
      reviewDecision
      maintainerCanModify
      baseRefName
      baseRefOid
      baseRef {
        branchProtectionRule {
          requiresApprovingReviews
          requiredApprovingReviewCount
          requiresCodeOwnerReviews
          dismissesStaleReviews
          requiresStatusChecks
          requiresStrictStatusChecks
          requiredStatusCheckContexts
          requiresConversationResolution
        }
      }
      headRefName
      headRefOid
      headRepository { nameWithOwner }
      author { login avatarUrl }
      labels(first: 15) { nodes { name } }
      latestOpinionatedReviews(first: 20) {
        nodes {
          state
          authorAssociation
          authorCanPushToRepository
          submittedAt
          author { login avatarUrl }
          commit { oid }
        }
      }
      commits(last: 30) {
        nodes {
          commit {
            oid
            abbreviatedOid
            messageHeadline
            committedDate
            url
            author {
              name
              user { login avatarUrl }
            }
            statusCheckRollup {
              state
              contexts(first: 50) {
                nodes {
                  __typename
                  ... on CheckRun {
                    name
                    status
                    conclusion
                    detailsUrl
                    title
                    summary
                    completedAt
                  }
                  ... on StatusContext {
                    context
                    state
                    description
                    targetUrl
                    createdAt
                  }
                }
              }
            }
          }
        }
      }
      reviews(last: 30) {
        nodes {
          id
          state
          body
          submittedAt
          url
          author { login avatarUrl }
        }
      }
      comments(last: 30) {
        nodes {
          id
          body
          createdAt
          url
          author { login avatarUrl }
        }
      }
      reviewThreads(last: 30) {
        nodes {
          id
          isResolved
          isOutdated
          path
          line
          comments(first: 10) {
            nodes {
              id
              body
              createdAt
              url
              author { login avatarUrl }
            }
          }
        }
      }
    }
  }
}
"""


async def fetch_pull_request_full_context(
    owner: str,
    repo: str,
    pr_number: int,
    *,
    access_token: str | None = None,
    include_diff: bool = True,
    request_timeout: float = 12.0,
    api_base: str = GITHUB_API_BASE,
    ca_bundle: str | None = None,
) -> tuple[PullRequestSnapshot, dict[str, Any], dict[str, Any], str]:
    """Fetch complete PR context in 1 GraphQL call (+ optional diff): metadata, full CI CheckRuns, commits, reviews, comments, and review threads."""
    headers: dict[str, str] = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DeepReviewer-Cloud/1.0",
    }
    has_live_token = bool(access_token and not access_token.startswith("gho_demo_"))
    if has_live_token:
        headers["Authorization"] = f"Bearer {access_token}"

    guard = NoMergeGuardTransport()
    resolved_base = (api_base or GITHUB_API_BASE).rstrip("/")
    gql_target = _resolve_graphql_path_or_url(resolved_base)
    async with httpx.AsyncClient(
        base_url=resolved_base,
        transport=guard,
        verify=_resolve_ssl_verify(ca_bundle),
        headers=headers,
        timeout=request_timeout,
    ) as client:
        raw_diff = ""
        if include_diff:
            try:
                d_resp = await client.get(
                    f"/repos/{owner}/{repo}/pulls/{pr_number}",
                    headers={"Accept": "application/vnd.github.v3.diff"},
                )
                if d_resp.status_code == 200:
                    raw_diff = cap_unified_diff_cleanly(d_resp.text)
            except Exception as exc:
                logger.debug("Diff fetch skipped for %s/%s#%d: %s", owner, repo, pr_number, exc)

        if has_live_token:
            gql_ok = False
            try:
                resp = await client.post(
                    gql_target,
                    json={
                        "query": _PR_FULL_CONTEXT_GRAPHQL_QUERY,
                        "variables": {"owner": owner, "name": repo, "number": pr_number},
                    },
                )
                resp.raise_for_status()
                body = resp.json()
                gql_ok = True
            except Exception as gql_exc:
                logger.warning(
                    "GitHub GraphQL full context failed for %s/%s#%d, falling back to REST: %s",
                    owner,
                    repo,
                    pr_number,
                    gql_exc,
                )
                body = {}
            repo_node = ((body.get("data") or {}).get("repository") or {}) if gql_ok else {}
            allowed_methods = _allowed_methods_from_repo_node(repo_node) if gql_ok else []
            pr_node = repo_node.get("pullRequest") if gql_ok else None
            if isinstance(pr_node, dict):
                author_obj = pr_node.get("author") or {}
                author_login = str(author_obj.get("login") or "ghost")
                mergeable_raw = str(pr_node.get("mergeable") or "UNKNOWN").upper()
                merge_state_raw = str(pr_node.get("mergeStateStatus") or "").upper()
                review_decision_raw = str(pr_node.get("reviewDecision") or "").upper()
                is_conflicting = mergeable_raw == "CONFLICTING" or merge_state_raw == "DIRTY"
                mergeable_bool: bool | None = (
                    False
                    if is_conflicting
                    else (True if mergeable_raw == "MERGEABLE" else None)
                )
                mergeable_state = (
                    "dirty"
                    if is_conflicting
                    else ("clean" if mergeable_raw == "MERGEABLE" else "unknown")
                )
                head_repo_name = str(((pr_node.get("headRepository") or {}).get("nameWithOwner")) or "")
                maint_can_mod = bool(pr_node.get("maintainerCanModify", False))
                base_branch_name = str(pr_node.get("baseRefName") or "master")
                head_oid = str(pr_node.get("headRefOid") or "")
                gql_bp = ((pr_node.get("baseRef") or {}).get("branchProtectionRule"))
                branch_policy = await fetch_branch_protection_policy(
                    client,
                    owner,
                    repo,
                    base_branch_name,
                    graphql_rule=gql_bp if isinstance(gql_bp, dict) else None,
                    allowed_merge_methods=allowed_methods,
                )
                opinionated_reviews = _normalize_opinionated_reviews(
                    ((pr_node.get("latestOpinionatedReviews") or {}).get("nodes")) or [],
                    head_sha=head_oid,
                )
                merge_gate_info = {
                    "merge_state_status": merge_state_raw,
                    "review_decision": review_decision_raw,
                    "opinionated_reviews": opinionated_reviews,
                    "branch_policy": branch_policy,
                }

                # Extract full CI check runs & status contexts from latest commit (with /actions/runs fallback for action_required workflows)
                commit_nodes = ((pr_node.get("commits") or {}).get("nodes")) or []
                ctx_nodes: list[Any] = []
                if commit_nodes:
                    latest_commit = (commit_nodes[-1] or {}).get("commit") or {}
                    rollup = latest_commit.get("statusCheckRollup") or {}
                    ctx_nodes = ((rollup.get("contexts") or {}).get("nodes")) or []

                ci_summary = _summarize_rollup_contexts(ctx_nodes)
                head_oid = str(pr_node.get("headRefOid") or "")
                if ci_summary["total"] == 0 and head_oid:
                    wf_fallback = await _fetch_workflow_runs_ci_fallback(
                        client, owner, repo, head_oid
                    )
                    if wf_fallback is not None:
                        ci_summary = wf_fallback

                # Build unified chronological activity timeline (commits, reviews, comments) + inline review threads
                events: list[dict[str, Any]] = []
                for cn in commit_nodes:
                    cm = (cn or {}).get("commit") or {}
                    c_auth = cm.get("author") or {}
                    c_user = c_auth.get("user") or {}
                    events.append(
                        {
                            "kind": "commit",
                            "type": "commit",
                            "id": str(cm.get("oid") or ""),
                            "sha": str(cm.get("abbreviatedOid") or "")[:10],
                            "author": str(c_user.get("login") or c_auth.get("name") or author_login),
                            "avatar_url": str(c_user.get("avatarUrl") or ""),
                            "title": str(cm.get("messageHeadline") or ""),
                            "body": "",
                            "url": str(cm.get("url") or ""),
                            "created_at": str(cm.get("committedDate") or ""),
                        }
                    )

                for rv in ((pr_node.get("reviews") or {}).get("nodes")) or []:
                    if not isinstance(rv, dict):
                        continue
                    r_auth = rv.get("author") or {}
                    r_state = str(rv.get("state") or "COMMENTED").upper()
                    r_body = str(rv.get("body") or "").strip()
                    if r_state == "COMMENTED" and not r_body:
                        continue
                    events.append(
                        {
                            "kind": "review",
                            "type": "review",
                            "id": str(rv.get("id") or ""),
                            "state": r_state,
                            "author": str(r_auth.get("login") or "reviewer"),
                            "avatar_url": str(r_auth.get("avatarUrl") or ""),
                            "title": r_state,
                            "body": r_body[:2000],
                            "url": str(rv.get("url") or ""),
                            "created_at": str(rv.get("submittedAt") or ""),
                        }
                    )

                for cm in ((pr_node.get("comments") or {}).get("nodes")) or []:
                    if not isinstance(cm, dict):
                        continue
                    c_auth = cm.get("author") or {}
                    events.append(
                        {
                            "kind": "comment",
                            "type": "comment",
                            "id": str(cm.get("id") or ""),
                            "author": str(c_auth.get("login") or "user"),
                            "avatar_url": str(c_auth.get("avatarUrl") or ""),
                            "title": "发表评论",
                            "body": str(cm.get("body") or "").strip()[:2000],
                            "url": str(cm.get("url") or ""),
                            "created_at": str(cm.get("createdAt") or ""),
                        }
                    )

                review_threads: list[dict[str, Any]] = []
                unresolved_threads_count = 0
                for th in ((pr_node.get("reviewThreads") or {}).get("nodes")) or []:
                    if not isinstance(th, dict):
                        continue
                    t_comments = []
                    for tc in ((th.get("comments") or {}).get("nodes")) or []:
                        if not isinstance(tc, dict):
                            continue
                        t_auth = tc.get("author") or {}
                        t_comments.append(
                            {
                                "id": str(tc.get("id") or ""),
                                "author": str(t_auth.get("login") or "reviewer"),
                                "avatar_url": str(t_auth.get("avatarUrl") or ""),
                                "body": str(tc.get("body") or "").strip()[:1500],
                                "url": str(tc.get("url") or ""),
                                "created_at": str(tc.get("createdAt") or ""),
                            }
                        )
                    if not t_comments:
                        continue
                    is_resolved = bool(th.get("isResolved", False))
                    if not is_resolved:
                        unresolved_threads_count += 1
                    review_threads.append(
                        {
                            "id": str(th.get("id") or ""),
                            "path": str(th.get("path") or ""),
                            "line": th.get("line"),
                            "is_resolved": is_resolved,
                            "is_outdated": bool(th.get("isOutdated", False)),
                            "comments": t_comments,
                        }
                    )

                events.sort(key=lambda e: e.get("created_at") or "")
                timeline: dict[str, Any] = {
                    "events": events,
                    "review_threads": review_threads,
                    "commits_count": len(commit_nodes),
                    "unresolved_threads_count": unresolved_threads_count,
                    "merge_gate": merge_gate_info,
                    "synced_at": datetime.now(UTC).isoformat(),
                }

                label_nodes = ((pr_node.get("labels") or {}).get("nodes")) or []
                labels = [str(lb.get("name")) for lb in label_nodes if isinstance(lb, dict) and lb.get("name")]
                snap = PullRequestSnapshot(
                    number=int(pr_node["number"]),
                    title=str(pr_node.get("title") or ""),
                    body=str(pr_node.get("body") or ""),
                    author=author_login,
                    html_url=str(pr_node.get("url") or ""),
                    state="merged" if pr_node.get("merged") else str(pr_node.get("state") or "OPEN").lower(),
                    merged=bool(pr_node.get("merged")),
                    draft=bool(pr_node.get("isDraft", False)),
                    base_branch=base_branch_name,
                    base_sha=str(pr_node.get("baseRefOid") or ""),
                    head_branch=str(pr_node.get("headRefName") or ""),
                    head_sha=head_oid,
                    mergeable=mergeable_bool,
                    mergeable_state=mergeable_state,
                    labels=labels,
                    updated_at=str(pr_node.get("updatedAt") or ""),
                    additions=int(pr_node.get("additions") or 0),
                    deletions=int(pr_node.get("deletions") or 0),
                    changed_files=int(pr_node.get("changedFiles") or 0),
                    author_avatar_url=str(
                        author_obj.get("avatarUrl")
                        or f"https://avatars.githubusercontent.com/{author_login}"
                    ),
                    head_repo_full_name=head_repo_name,
                    maintainer_can_modify=maint_can_mod,
                    ci_status_hint=str(ci_summary["overall"]),
                    ci_summary_hint=ci_summary,
                    merge_state_status=merge_state_raw,
                    review_decision=review_decision_raw,
                    merge_gate_hint=merge_gate_info,
                    merged_at=str(pr_node.get("mergedAt") or ""),
                    merged_by=str(((pr_node.get("mergedBy") or {}).get("login")) or ""),
                )
                return snap, ci_summary, timeline, raw_diff

        # Fallback to REST detail if unauthenticated
        snap, ci_val, rest_diff = await fetch_public_or_authed_pull_detail_and_ci(
            owner,
            repo,
            pr_number,
            access_token=access_token,
            include_diff=include_diff,
            request_timeout=request_timeout,
        )
        return (
            snap,
            {"overall": ci_val, "total": 0, "passed_count": 0, "pending_count": 0, "failing_count": 0, "passed": [], "pending": [], "failing": [], "checks": []},
            {"events": [], "review_threads": [], "commits_count": 0, "unresolved_threads_count": 0, "synced_at": datetime.now(UTC).isoformat()},
            rest_diff or raw_diff,
        )


async def check_user_github_repo_permission(
    owner: str,
    repo: str,
    *,
    access_token: str,
    api_base: str = GITHUB_API_BASE,
    ca_bundle: str | None = None,
) -> str:
    """Inspect the logged-in user's OWN GitHub/GHES repository permission (`admin` | `maintain` | `write` | `triage` | `read`)."""
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DeepReviewer-Cloud/1.0",
    }
    guard = NoMergeGuardTransport()
    async with httpx.AsyncClient(
        base_url=api_base.rstrip("/"),
        transport=guard,
        verify=_resolve_ssl_verify(ca_bundle),
        headers=headers,
        timeout=15.0,
    ) as client:
        resp = await client.get(f"/repos/{owner}/{repo}")
        resp.raise_for_status()
        perms = resp.json().get("permissions") or {}
        if perms.get("admin"):
            return "admin"
        if perms.get("maintain"):
            return "maintain"
        if perms.get("push"):
            return "write"
        if perms.get("triage"):
            return "triage"
        return "read"


async def approve_pr_workflow_runs(
    owner: str,
    repo: str,
    head_sha: str,
    *,
    access_token: str,
    run_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Approve `action_required` GitHub Actions workflow runs for a first-time contributor PR using the logged-in Committer/PMC's OWN OAuth token."""
    if not access_token or access_token.startswith("gho_demo_"):
        raise RuntimeError("需要本人真实 GitHub OAuth 凭据才能审批 GitHub Actions 工作流。")

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DeepReviewer-Cloud/1.0",
    }
    guard = NoMergeGuardTransport()
    async with httpx.AsyncClient(
        base_url=GITHUB_API_BASE, transport=guard, headers=headers, timeout=20.0
    ) as client:
        target_runs: list[tuple[int, str]] = []
        if run_ids:
            target_runs = [(int(rid), f"run-{rid}") for rid in run_ids]
        else:
            wr_resp = await client.get(
                f"/repos/{owner}/{repo}/actions/runs",
                params={"head_sha": head_sha, "per_page": 50},
            )
            wr_resp.raise_for_status()
            for r in wr_resp.json().get("workflow_runs") or []:
                if not isinstance(r, dict) or not r.get("id"):
                    continue
                st = str(r.get("status") or "").lower()
                conc = str(r.get("conclusion") or "").lower()
                if conc == "action_required" or st in {"waiting", "action_required"}:
                    target_runs.append((int(r["id"]), str(r.get("name") or r["id"])))

        approved: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        for rid, name in target_runs:
            resp = await client.post(f"/repos/{owner}/{repo}/actions/runs/{rid}/approve")
            if resp.status_code in {200, 201, 204}:
                approved.append({"run_id": rid, "name": name})
            else:
                detail = ""
                try:
                    detail = str(resp.json().get("message") or resp.text[:200])
                except Exception:
                    detail = resp.text[:200]
                failed.append(
                    {
                        "run_id": rid,
                        "name": name,
                        "status_code": resp.status_code,
                        "message": detail,
                    }
                )
        return {
            "approved_count": len(approved),
            "approved": approved,
            "failed": failed,
        }


async def execute_human_github_approve_pr(
    owner: str,
    repo: str,
    pr_number: int,
    *,
    access_token: str,
    commit_id: str | None = None,
    body: str = "",
) -> dict[str, Any]:
    """Human-only PR APPROVE review executed strictly with the logged-in user's own GitHub token (never accessible to AI agents)."""
    if not access_token or access_token.startswith("gho_demo_"):
        raise RuntimeError("A real user GitHub OAuth or Personal Access Token is required to submit a live PR approval.")
    payload: dict[str, Any] = {
        "event": "APPROVE",
        "body": body.strip(),
    }
    if commit_id:
        payload["commit_id"] = commit_id
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DeepReviewer-HumanMaintainer/1.0",
    }
    guard = NoMergeGuardTransport()
    async with httpx.AsyncClient(
        base_url=GITHUB_API_BASE, transport=guard, headers=headers, timeout=25.0
    ) as client:
        resp = await client.post(
            f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews",
            json=payload,
        )
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        return data


async def execute_human_github_merge(
    owner: str,
    repo: str,
    pr_number: int,
    *,
    access_token: str,
    merge_method: str = "squash",
    commit_title: str | None = None,
) -> dict[str, Any]:
    """Human-only PR merge executed strictly with the human user's own GitHub OAuth token (never accessible to AI agents)."""
    if not access_token or access_token.startswith("gho_demo_"):
        raise RuntimeError("A real user GitHub OAuth token is required for live GitHub merge execution.")
    allowed_methods = {"merge", "squash", "rebase"}
    safe_method = merge_method if merge_method in allowed_methods else "squash"
    payload: dict[str, Any] = {"merge_method": safe_method}
    if commit_title:
        payload["commit_title"] = commit_title
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "DeepReviewer-HumanMaintainer/1.0",
    }
    async with httpx.AsyncClient(base_url=GITHUB_API_BASE, headers=headers, timeout=25.0) as client:
        resp = await client.put(f"/repos/{owner}/{repo}/pulls/{pr_number}/merge", json=payload)
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        return data


_ADD_THREAD_REPLY_MUTATION = """
mutation($threadId: ID!, $body: String!) {
  addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $threadId, body: $body}) {
    comment {
      id
      body
      createdAt
      url
      author { login avatarUrl }
    }
  }
}
"""

_RESOLVE_THREAD_MUTATION = """
mutation($threadId: ID!) {
  resolveReviewThread(input: {threadId: $threadId}) {
    thread { id isResolved }
  }
}
"""

_UNRESOLVE_THREAD_MUTATION = """
mutation($threadId: ID!) {
  unresolveReviewThread(input: {threadId: $threadId}) {
    thread { id isResolved }
  }
}
"""


async def reply_to_github_review_thread(
    thread_id: str,
    body: str,
    *,
    access_token: str,
    api_base: str = GITHUB_API_BASE,
    ca_bundle: str | None = None,
) -> dict[str, Any]:
    """Post a reply to an inline GitHub PR review thread strictly under the logged-in user's own GitHub token."""
    if not access_token or access_token.startswith("gho_demo_"):
        raise RuntimeError("A real user GitHub OAuth or Personal Access Token is required to reply to review threads.")
    gql_path = _resolve_graphql_path_or_url(api_base)
    graphql_url = f"{api_base.rstrip('/')}{gql_path}" if gql_path.startswith("/") else gql_path
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "DeepReviewer-HumanMaintainer/1.0",
    }
    guard = NoMergeGuardTransport()
    async with httpx.AsyncClient(
        transport=guard,
        headers=headers,
        timeout=25.0,
        verify=_resolve_ssl_verify(ca_bundle),
    ) as client:
        resp = await client.post(
            graphql_url,
            json={
                "query": _ADD_THREAD_REPLY_MUTATION,
                "variables": {"threadId": thread_id, "body": body.strip()},
            },
        )
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("errors"):
            msg = "; ".join(str(e.get("message") or e) for e in payload["errors"])
            raise RuntimeError(f"GitHub GraphQL reply error: {msg}")
        comment = (
            ((payload.get("data") or {}).get("addPullRequestReviewThreadReply") or {}).get("comment")
            or {}
        )
        author = comment.get("author") or {}
        return {
            "id": str(comment.get("id") or ""),
            "author": str(author.get("login") or ""),
            "body": str(comment.get("body") or body.strip()),
            "created_at": str(comment.get("createdAt") or ""),
            "url": str(comment.get("url") or ""),
        }


async def set_github_review_thread_resolved(
    thread_id: str,
    *,
    resolved: bool,
    access_token: str,
    api_base: str = GITHUB_API_BASE,
    ca_bundle: str | None = None,
) -> dict[str, Any]:
    """Resolve or unresolve a GitHub PR review thread strictly under the logged-in user's own GitHub token."""
    if not access_token or access_token.startswith("gho_demo_"):
        raise RuntimeError("A real user GitHub OAuth or Personal Access Token is required to resolve review threads.")
    gql_path = _resolve_graphql_path_or_url(api_base)
    graphql_url = f"{api_base.rstrip('/')}{gql_path}" if gql_path.startswith("/") else gql_path
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "DeepReviewer-HumanMaintainer/1.0",
    }
    mutation = _RESOLVE_THREAD_MUTATION if resolved else _UNRESOLVE_THREAD_MUTATION
    data_key = "resolveReviewThread" if resolved else "unresolveReviewThread"
    guard = NoMergeGuardTransport()
    async with httpx.AsyncClient(
        transport=guard,
        headers=headers,
        timeout=25.0,
        verify=_resolve_ssl_verify(ca_bundle),
    ) as client:
        resp = await client.post(
            graphql_url,
            json={"query": mutation, "variables": {"threadId": thread_id}},
        )
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("errors"):
            msg = "; ".join(str(e.get("message") or e) for e in payload["errors"])
            raise RuntimeError(f"GitHub GraphQL resolve error: {msg}")
        thread_obj = ((payload.get("data") or {}).get(data_key) or {}).get("thread") or {}
        return {
            "id": str(thread_obj.get("id") or thread_id),
            "is_resolved": bool(thread_obj.get("isResolved", resolved)),
        }
