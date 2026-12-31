"""Repository-synced Pull Request directory, Finding Resolution Loop, Stateful Re-Review Gate, and Per-User GitHub Merge."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from reviewer_core.agent import (
    ModelRouterFactory,
    apply_pr_terminal_state,
    diagnose_pr_ci_and_persist,
    evaluate_instance_budget,
    generate_pr_digest_and_persist,
    generate_semantic_conflict_draft,
    is_ci_diagnosis_fresh,
    is_pr_digest_fresh,
    preserve_fresh_diagnosis,
    push_conflict_draft_to_pr_branch,
    reconcile_closed_or_merged_prs,
    run_proactive_auto_review_batch,
)
from reviewer_core.agent.language import resolve_review_language
from reviewer_core.forge import (
    GitLabForgeProvider,
    build_httpx_ssl_verify,
    derive_forge_web_base,
    is_live_forge_pr_url,
    normalize_github_api_base,
)
from reviewer_core.forge.dispatch import (
    build_forge_client,
    fetch_forge_pull_full_context,
    is_gitlab_repo,
    resolve_repo_api_base,
    resolve_repo_web_base,
)
from reviewer_core.github_gateway import (
    approve_pr_workflow_runs,
    cap_unified_diff_cleanly,
    execute_human_github_approve_pr,
    execute_human_github_merge,
    fetch_public_or_authed_open_pulls,
    fetch_pull_request_full_context,
    fetch_single_pull_state_summary,
    parse_unified_diff,
    reply_to_github_review_thread,
    set_github_review_thread_resolved,
)
from reviewer_core.persistence import (
    ConflictResolution,
    FindingResolutionStatus,
    FindingStatus,
    InstanceConfig,
    MergeVerdict,
    PullRequestRecord,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    TenantSetting,
    TraceEvent,
    User,
    Workspace,
    WorkspaceStatus,
)
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.active_reviews import (
    get_pr_review_lock,
    register_review_task,
    unregister_review_task,
)
from deepreviewer_api.deps import (
    AppContainer,
    can_access_pr_for_user,
    can_view_repository,
    get_container,
    get_current_user,
    get_db_session,
    get_optional_github_gateway,
    get_user_own_decrypted_forge_token,
    get_user_own_decrypted_github_token,
    is_admin_user,
    is_maintainer_or_admin_user,
    require_interactive_human_session,
    resolve_user_own_github_repo_permission,
)
from deepreviewer_api.publish_arbiter import PUBLISH_ARBITER
from deepreviewer_api.rate_limit import enforce_llm_rate_limit
from deepreviewer_api.routes.reviews import _serialize_finding, _serialize_workspace
from deepreviewer_api.schemas.api import (
    ApprovePullRequestPayload,
    AskPullRequestQuestionPayload,
    BatchReviewPullRequestsPayload,
    CreateManualFindingRequest,
    DraftThreadReplyRequest,
    MergePullRequestPayload,
    ReplyReviewThreadRequest,
    ResolveFindingRequest,
    ResolveReviewThreadRequest,
    SyncPullRequestsPayload,
    UpdateFindingRequest,
)

router = APIRouter(prefix="/api/prs", tags=["pull-requests"])
logger = logging.getLogger(__name__)
_BACKGROUND_REVIEW_TASKS: set[asyncio.Task[Any]] = set()
_ACTIVE_CI_DIAGNOSIS_PR_IDS: set[str] = set()
_ACTIVE_PR_DIGEST_PR_IDS: set[str] = set()
_PR_STATE_CHECK_TS: dict[str, float] = {}
_AUTO_REVIEW_SCAN_LOCK = asyncio.Lock()

GITHUB_WRITE_PERMISSIONS = {"admin", "maintain", "write"}


def _schedule_proactive_pr_digest(
    container: AppContainer,
    pr_id: str,
    run_id: str | None = None,
    *,
    force: bool = False,
) -> bool:
    """Launch background internal-only PR semantic digest generation (deduplicated per PR)."""
    if pr_id in _ACTIVE_PR_DIGEST_PR_IDS and not force:
        return False
    _ACTIVE_PR_DIGEST_PR_IDS.add(pr_id)

    async def _runner() -> None:
        try:
            await generate_pr_digest_and_persist(
                db=container.db,
                settings=container.settings,
                cipher=container.cipher,
                pr_id=pr_id,
                run_id=run_id,
                force=force,
            )
        except Exception as exc:
            logger.warning("Proactive PR semantic digest failed for %s: %s", pr_id, exc)
        finally:
            _ACTIVE_PR_DIGEST_PR_IDS.discard(pr_id)

    task = asyncio.create_task(_runner())
    _BACKGROUND_REVIEW_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_REVIEW_TASKS.discard)
    return True


def _schedule_proactive_ci_diagnosis(
    container: AppContainer,
    pr_id: str,
    access_token: str | None,
    *,
    force: bool = False,
) -> bool:
    """Launch background persisted CI failure diagnosis for `pr_id` (deduplicated per PR)."""
    if pr_id in _ACTIVE_CI_DIAGNOSIS_PR_IDS and not force:
        return False
    _ACTIVE_CI_DIAGNOSIS_PR_IDS.add(pr_id)

    async def _runner() -> None:
        try:
            await diagnose_pr_ci_and_persist(
                db=container.db,
                settings=container.settings,
                cipher=container.cipher,
                pack_registry=container.pack_registry,
                pr_id=pr_id,
                access_token=access_token,
                force=force,
            )
        except Exception as exc:
            logger.warning("Proactive CI diagnosis background task failed for %s: %s", pr_id, exc)
        finally:
            _ACTIVE_CI_DIAGNOSIS_PR_IDS.discard(pr_id)

    task = asyncio.create_task(_runner())
    _BACKGROUND_REVIEW_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_REVIEW_TASKS.discard)
    return True


def _schedule_staggered_repo_enrichment(
    container: AppContainer,
    repo_id: str,
    access_token: str | None,
) -> None:
    """Staggered background pre-enrichment of open PRs (CI workflow runs, timeline, diff, and proactive CI diagnosis)."""
    if not access_token or access_token.startswith("gho_demo_"):
        return

    async def _worker() -> None:
        try:
            async with container.db.session() as sess:
                repo = await sess.get(Repository, repo_id)
                if repo is None:
                    return
                prs = list(
                    (
                        await sess.execute(
                            select(PullRequestRecord)
                            .where(
                                PullRequestRecord.repository_id == repo.id,
                                PullRequestRecord.state == "open",
                            )
                            .order_by(PullRequestRecord.pr_number.desc())
                        )
                    )
                    .scalars()
                    .all()
                )
                targets = [
                    (p.id, p.pr_number, p.head_sha, p.ci_summary_json or {}, p.timeline_json or {}, bool(p.raw_diff_cache))
                    for p in prs
                ]
                owner, name = repo.owner, repo.name

            for idx, (pid, pr_num, head_sha, old_ci, old_tl, has_diff) in enumerate(targets):
                needs_context = (
                    not has_diff
                    or not old_tl
                    or int(old_ci.get("total") or 0) == 0
                )
                if needs_context:
                    if idx > 0:
                        await asyncio.sleep(1.5)
                    try:
                        snap, ci_sum, tl_data, fetched_diff = await fetch_forge_pull_full_context(
                            repo,
                            pr_num,
                            access_token=access_token,
                            include_diff=not has_diff,
                            default_github_api_base=container.settings.forge_api_base_url,
                            ca_bundle=container.settings.forge_ca_bundle or None,
                            request_timeout=12.0,
                        )
                        merged_ci = preserve_fresh_diagnosis(
                            ci_sum, old_ci, head_sha=snap.head_sha or head_sha
                        )
                        async with container.db.session() as up_sess:
                            pr_row = await up_sess.get(PullRequestRecord, pid)
                            if pr_row is not None:
                                await apply_pr_terminal_state(
                                    up_sess,
                                    pr=pr_row,
                                    snap=snap,
                                    repo_full_name=f"{owner}/{name}",
                                    lifecycle=container.lifecycle,
                                )
                                pr_row.ci_status = str(merged_ci.get("overall") or pr_row.ci_status)
                                pr_row.ci_summary_json = merged_ci
                                pr_row.timeline_json = tl_data
                                if fetched_diff and not pr_row.raw_diff_cache:
                                    pr_row.raw_diff_cache = fetched_diff
                                await up_sess.flush()
                        old_ci = merged_ci
                        head_sha = snap.head_sha or head_sha
                    except Exception as exc:
                        logger.debug("Staggered pre-enrichment skipped for %s/%s#%d: %s", owner, name, pr_num, exc)

                if int(old_ci.get("failing_count") or 0) > 0 and not is_ci_diagnosis_fresh(
                    old_ci, head_sha=head_sha
                ):
                    await diagnose_pr_ci_and_persist(
                        db=container.db,
                        settings=container.settings,
                        cipher=container.cipher,
                        pack_registry=container.pack_registry,
                        pr_id=pid,
                        access_token=access_token,
                    )
                    await asyncio.sleep(1.0)
        except Exception as exc:
            logger.debug("Staggered repo enrichment ended with error: %s", exc)

    task = asyncio.create_task(_worker())
    _BACKGROUND_REVIEW_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_REVIEW_TASKS.discard)


def _clean_fixed_diff_for_1299() -> str:
    return """diff --git a/pkg/datasource/sql/at_resource_manager.go b/pkg/datasource/sql/at_resource_manager.go
index 1111111..5555555 100644
--- a/pkg/datasource/sql/at_resource_manager.go
+++ b/pkg/datasource/sql/at_resource_manager.go
@@ -15,5 +15,6 @@ package sql
 import (
 \t"context"
+\t"errors"
 \t"fmt"
 \t"sync"
 )
@@ -158,7 +159,7 @@ func (a *ATSourceManager) BranchRollback(ctx context.Context, branchResource rm.
 \terr = undoLogMgr.Undo(ctx, branchResource)
 \tif err != nil {
 \t\tlog.Errorf("[stacktrace]Branch rollback failed. xid:[%s], branchID:[%d], err:[%v]", branchResource.Xid, branchResource.BranchId, err)
-\t\ttransErr, ok := err.(*serr.SeataError)
-\t\tif !ok {
+\t\tvar transErr *serr.SeataError
+\t\tif !errors.As(err, &transErr) {
 \t\t\treturn branch.BranchStatusPhasetwoRollbackFailedRetryable, err
 \t\t}
"""


def _merge_timeline_with_gate_hint(
    existing_timeline: dict[str, Any] | None,
    merge_gate_hint: dict[str, Any] | None,
) -> dict[str, Any]:
    tl = dict(existing_timeline or {})
    if merge_gate_hint:
        tl["merge_gate"] = merge_gate_hint
    return tl


def _resolve_ui_lang(header_lang: str | None, user: User | None = None) -> Literal["en", "zh"]:
    """Resolve active UI language from `X-UI-Language` header or persisted `user.ui_language` (default `zh`)."""
    raw = (header_lang or "").strip().lower()
    if raw.startswith("en"):
        return "en"
    if raw.startswith("zh"):
        return "zh"
    if user is not None:
        u_lang = (user.ui_language or "").strip().lower()
        if u_lang.startswith("en"):
            return "en"
    return "zh"


def _evaluate_approval_and_branch_policy(
    *,
    pr: PullRequestRecord,
    user: User,
    user_github_perm: str,
    ui_lang: Literal["en", "zh"] = "zh",
) -> dict[str, Any]:
    """Compute real GitHub approval eligibility, branch protection policy, and viewer approve capability."""
    is_en = ui_lang == "en"
    timeline: dict[str, Any] = pr.timeline_json if isinstance(pr.timeline_json, dict) else {}
    raw_mg = timeline.get("merge_gate")
    merge_gate: dict[str, Any] = raw_mg if isinstance(raw_mg, dict) else {}
    raw_bp = merge_gate.get("branch_policy")
    branch_policy: dict[str, Any] = raw_bp if isinstance(raw_bp, dict) else {}
    raw_op = merge_gate.get("opinionated_reviews")
    raw_reviews: list[Any] = raw_op if isinstance(raw_op, list) else []

    merge_state_status = str(merge_gate.get("merge_state_status") or "").upper()
    review_decision = str(merge_gate.get("review_decision") or "").upper()
    rule_source = str(branch_policy.get("rule_source") or "none")
    dismiss_stale_reviews = bool(branch_policy.get("dismiss_stale_reviews", False))
    strict_status_checks = bool(branch_policy.get("strict_status_checks", False))
    requires_conversation_resolution = bool(
        branch_policy.get("requires_conversation_resolution", False)
    )
    required_status_checks = [
        str(c) for c in (branch_policy.get("required_status_checks") or []) if c
    ]
    allowed_merge_methods = [
        str(m)
        for m in (branch_policy.get("allowed_merge_methods") or ["squash", "merge", "rebase"])
        if m in {"squash", "merge", "rebase"}
    ] or ["squash", "merge", "rebase"]

    raw_req_count = branch_policy.get("required_approving_review_count")
    required_approving_review_count = (
        int(raw_req_count) if isinstance(raw_req_count, int) and raw_req_count >= 0 else 0
    )

    approvers: list[dict[str, Any]] = []
    valid_approvals_count = 0
    ineligible_approvals_count = 0
    changes_requested_count = 0
    viewer_login_low = user.github_login.strip().lower()
    viewer_has_approved = False

    for rv in raw_reviews:
        if not isinstance(rv, dict):
            continue
        state = str(rv.get("state") or "").upper()
        login = str(rv.get("login") or "").strip()
        if not login or state not in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
            continue
        author_can_push = bool(rv.get("author_can_push", False))
        commit_oid = str(rv.get("commit_oid") or "")
        is_stale = bool(
            dismiss_stale_reviews and pr.head_sha and commit_oid and commit_oid != pr.head_sha
        )
        counts_toward_merge = False
        ineligible_reason = ""

        if state == "APPROVED":
            if not author_can_push:
                ineligible_approvals_count += 1
                ineligible_reason = (
                    "No repository write permission; does not count toward merge threshold"
                    if is_en
                    else "无仓库写权限，不计入合入门槛"
                )
            elif is_stale:
                ineligible_approvals_count += 1
                ineligible_reason = (
                    "Stale approval dismissed by newer commits"
                    if is_en
                    else "PR 有新提交，旧版 Approve 已失效"
                )
            else:
                counts_toward_merge = True
                valid_approvals_count += 1
                if login.lower() == viewer_login_low:
                    viewer_has_approved = True
        elif state == "CHANGES_REQUESTED":
            if author_can_push:
                changes_requested_count += 1
            else:
                ineligible_reason = (
                    "Change request from non-write reviewer"
                    if is_en
                    else "非写权限 Reviewer 的修改建议"
                )
        elif state == "DISMISSED":
            ineligible_reason = (
                "Review dismissed or invalidated by newer commits"
                if is_en
                else "该评审已被驳回或因新提交失效"
            )

        approvers.append(
            {
                "login": login,
                "avatar_url": str(
                    rv.get("avatar_url") or f"https://avatars.githubusercontent.com/{login}"
                ),
                "state": state,
                "author_association": str(rv.get("author_association") or "NONE"),
                "author_can_push": author_can_push,
                "counts_toward_merge": counts_toward_merge,
                "is_stale": is_stale,
                "ineligible_reason": ineligible_reason,
                "commit_oid": commit_oid,
                "submitted_at": str(rv.get("submitted_at") or ""),
            }
        )

    # Fallback inference when branchProtectionRule / .asf.yaml could not be read directly
    if rule_source == "none" and review_decision == "REVIEW_REQUIRED":
        required_approving_review_count = max(1, valid_approvals_count + 1)
        rule_source = "github_inferred"

    approvals_satisfied = (
        changes_requested_count == 0
        and review_decision not in {"REVIEW_REQUIRED", "CHANGES_REQUESTED"}
        and valid_approvals_count >= required_approving_review_count
    )

    # Verify required status checks (e.g., `changelog-policy` from `.asf.yaml`)
    ci_summary_obj = pr.ci_summary_json if isinstance(pr.ci_summary_json, dict) else {}
    passed_check_names = {
        str(c.get("name") or "").strip().lower()
        for c in (ci_summary_obj.get("checks") or [])
        if isinstance(c, dict) and str(c.get("status") or "").lower() == "passing"
    }
    for pname in ci_summary_obj.get("passed") or []:
        if isinstance(pname, str) and pname.strip():
            passed_check_names.add(pname.strip().lower())

    missing_required_checks = [
        req_chk
        for req_chk in required_status_checks
        if req_chk.strip().lower() not in passed_check_names
    ]

    unresolved_threads_count = int(timeline.get("unresolved_threads_count") or 0)

    is_open_pr = pr.state == "open"
    has_write_perm = user_github_perm in GITHUB_WRITE_PERMISSIONS
    is_pr_author = pr.author_login.strip().lower() == viewer_login_low

    viewer_can_approve = False
    viewer_approve_reason = ""
    if not is_open_pr:
        viewer_approve_reason = (
            f"PR is {pr.state} and cannot be approved."
            if is_en
            else f"PR 当前状态为 {pr.state}，无法 Approve。"
        )
    elif pr.draft:
        viewer_approve_reason = (
            "Draft PR must be marked Ready for review before approving."
            if is_en
            else "草稿 (Draft) PR 需作者转为 Ready for review 后再 Approve。"
        )
    elif is_pr_author:
        viewer_approve_reason = (
            "GitHub does not allow approving your own Pull Request."
            if is_en
            else "GitHub 不允许 Approve 自己提交的 Pull Request。"
        )
    elif not has_write_perm:
        viewer_approve_reason = (
            f"@{user.github_login} has `{user_github_perm}` permission (no write access); approvals won't count toward merge."
            if is_en
            else f"当前账号 @{user.github_login} 对该仓库权限为 {user_github_perm}（无写权限），提交的 Approve 不会计入合入门槛。"
        )
    elif viewer_has_approved:
        viewer_approve_reason = (
            f"You (@{user.github_login}) already approved HEAD ({pr.head_sha[:7]})."
            if is_en
            else f"你 (@{user.github_login}) 已对当前最新提交 ({pr.head_sha[:7]}) 提交有效 Approve。"
        )
    else:
        viewer_can_approve = True
        viewer_approve_reason = (
            f"Will submit an eligible Approve review as @{user.github_login} (counts toward merge gate)."
            if is_en
            else f"将以 @{user.github_login} 身份提交有效 Approve（具备仓库写权限，计入合入门槛）。"
        )

    return {
        "review_decision": review_decision or "NONE",
        "merge_state_status": merge_state_status or "UNKNOWN",
        "required_approving_review_count": required_approving_review_count,
        "valid_approvals_count": valid_approvals_count,
        "ineligible_approvals_count": ineligible_approvals_count,
        "changes_requested_count": changes_requested_count,
        "approvals_satisfied": approvals_satisfied,
        "approvers": approvers,
        "dismiss_stale_reviews": dismiss_stale_reviews,
        "strict_status_checks": strict_status_checks,
        "required_status_checks": required_status_checks,
        "missing_required_checks": missing_required_checks,
        "requires_conversation_resolution": requires_conversation_resolution,
        "unresolved_threads_count": unresolved_threads_count,
        "allowed_merge_methods": allowed_merge_methods,
        "rule_source": rule_source,
        "viewer_has_approved": viewer_has_approved,
        "viewer_can_approve": viewer_can_approve,
        "viewer_approve_reason": viewer_approve_reason,
    }


def _compute_pr_gates(
    *,
    pr: PullRequestRecord,
    latest_run: ReviewRun | None,
    findings: list[ReviewFinding],
    user: User,
    user_github_perm: str,
    ui_lang: Literal["en", "zh"] = "zh",
) -> dict[str, Any]:
    is_en = ui_lang == "en"
    total_count = len(findings)
    open_count = sum(
        1
        for f in findings
        if (f.resolution_status or FindingResolutionStatus.OPEN.value)
        == FindingResolutionStatus.OPEN.value
    )
    open_blocking_count = sum(
        1
        for f in findings
        if (f.resolution_status or FindingResolutionStatus.OPEN.value)
        == FindingResolutionStatus.OPEN.value
        and f.severity in {"P0", "P1"}
    )
    addressed_count = sum(
        1 for f in findings if f.resolution_status == FindingResolutionStatus.ADDRESSED.value
    )
    wont_fix_count = sum(
        1 for f in findings if f.resolution_status == FindingResolutionStatus.WONT_FIX.value
    )
    fp_count = sum(
        1
        for f in findings
        if f.resolution_status == FindingResolutionStatus.FALSE_POSITIVE.value
        or f.status == FindingStatus.FALSE_POSITIVE.value
    )

    has_new_commits = bool(
        latest_run
        and pr.head_sha
        and latest_run.head_sha
        and pr.head_sha != latest_run.head_sha
    )
    has_new_timeline_feedback = False
    if latest_run and latest_run.completed_at and isinstance(pr.timeline_json, dict):
        completed_ts = (
            latest_run.completed_at
            if latest_run.completed_at.tzinfo
            else latest_run.completed_at.replace(tzinfo=UTC)
        )
        for ev in pr.timeline_json.get("events") or []:
            ev_kind = ev.get("kind") or ev.get("type")
            if ev_kind not in {"review", "comment", "commit"}:
                continue
            raw_ts = ev.get("created_at")
            if not isinstance(raw_ts, str) or not raw_ts:
                continue
            try:
                ev_dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                if ev_dt > completed_ts:
                    has_new_timeline_feedback = True
                    break
            except ValueError:
                continue

    is_open_pr = pr.state == "open"
    can_start_review = is_open_pr and not pr.draft and latest_run is None
    ci_summary_obj = pr.ci_summary_json if isinstance(pr.ci_summary_json, dict) else {}
    ci_failing = (
        pr.ci_status in {"failing", "failure", "error"}
        or int(ci_summary_obj.get("failing_count") or 0) > 0
    )
    ci_action_required = (
        pr.ci_status == "action_required"
        or int(ci_summary_obj.get("action_required_count") or 0) > 0
    )

    # Re-review gate: unlocked ONLY on failed run, new commits pushed, OR all findings handled/feedbacked
    can_re_review = False
    re_review_reason = ""
    if not is_open_pr:
        re_review_reason = (
            f"PR is {pr.state}; no re-review needed."
            if is_en
            else f"PR 当前状态为 {pr.state}，无需重新审查。"
        )
    elif pr.draft:
        can_re_review = False
        re_review_reason = (
            "Draft PR — review unlocks once marked Ready for review."
            if is_en
            else "当前 PR 处于草稿 (Draft) 状态，需作者转为 Ready for review 后方可发起审查。"
        )
    elif latest_run is None:
        re_review_reason = (
            "Not yet reviewed — click Start AI Review to begin."
            if is_en
            else "该 PR 尚未执行首次审查，请点击「开始 AI 深度审查」。"
        )
    elif latest_run.status in {ReviewStatus.QUEUED.value, ReviewStatus.RUNNING.value}:
        can_re_review = False
        re_review_reason = (
            "AI deep review is currently running; please wait for completion."
            if is_en
            else "当前 PR 正在执行 AI 深度审查，请等待本轮完成。"
        )
    elif latest_run.status == ReviewStatus.FAILED.value:
        can_re_review = True
        re_review_reason = (
            "Previous review failed; you can retry immediately."
            if is_en
            else "上一轮审查执行失败，可立即重新发起审查。"
        )
    elif latest_run.status == ReviewStatus.CANCELLED.value:
        can_re_review = True
        re_review_reason = (
            "Previous review was cancelled; you can start a new review anytime."
            if is_en
            else "上一轮审查已取消，可随时重新发起审查。"
        )
    elif has_new_commits:
        can_re_review = True
        re_review_reason = (
            f"New commit detected ({pr.head_sha[:7]}); ready for incremental re-review."
            if is_en
            else f"检测到新提交 ({pr.head_sha[:7]})，可唤醒沙箱执行增量复审。"
        )
    elif open_count > 0:
        can_re_review = False
        re_review_reason = (
            f"{open_count}/{total_count} finding(s) still open with no new commits; resolve or waive findings before re-review."
            if is_en
            else f"上次审查仍有 {open_count}/{total_count} 条意见未处理或未给反馈，且分支无新提交，暂不可重新审查。"
        )
    elif total_count > 0 and open_count == 0:
        can_re_review = True
        re_review_reason = (
            "All prior findings were addressed or waived; ready for re-review."
            if is_en
            else "全部历史审查意见已完成修复标记或豁免反馈，可执行重新审查确认。"
        )
    elif pr.has_conflict or ci_failing:
        can_re_review = True
        re_review_reason = (
            "Ready for re-review after conflict or CI updates."
            if is_en
            else "冲突或 CI 状态更新后可执行重新审查。"
        )
    elif has_new_timeline_feedback:
        can_re_review = False
        re_review_reason = (
            "No open findings and no new commits since the last review."
            if is_en
            else "上次审查无待处理意见且分支无新提交，无需重复消耗算力审查。"
        )
    else:
        can_re_review = False
        re_review_reason = (
            "Previous review passed with no new commits."
            if is_en
            else "上次审查已全部通过且分支无新提交，无需重复消耗算力审查。"
        )

    # Human Merge Gate: strictly checks current_user's OWN GitHub repo permission,
    # GitHub approval threshold & eligibility, branch protection/CI/conflict, and AI review gate.
    has_gh_merge_perm = user_github_perm in GITHUB_WRITE_PERMISSIONS
    verdict_allows_merge = bool(
        latest_run
        and latest_run.merge_verdict
        in {MergeVerdict.READY_TO_MERGE.value, MergeVerdict.READY_WITH_MINOR_NITS.value}
    )
    approval_summary = _evaluate_approval_and_branch_policy(
        pr=pr,
        user=user,
        user_github_perm=user_github_perm,
        ui_lang=ui_lang,
    )
    req_approvals = int(approval_summary["required_approving_review_count"])
    valid_approvals = int(approval_summary["valid_approvals_count"])
    ineligible_approvals = int(approval_summary["ineligible_approvals_count"])
    changes_requested = int(approval_summary["changes_requested_count"])
    approvals_ok = bool(approval_summary["approvals_satisfied"])
    merge_state_status = str(approval_summary["merge_state_status"] or "")
    strict_behind = bool(
        approval_summary["strict_status_checks"] and merge_state_status == "BEHIND"
    )
    missing_req_checks: list[str] = list(approval_summary["missing_required_checks"] or [])
    unresolved_threads_blocking = bool(
        approval_summary["requires_conversation_resolution"]
        and int(approval_summary["unresolved_threads_count"] or 0) > 0
    )

    merge_gate_checks: list[dict[str, Any]] = []

    # 1. Own GitHub write permission
    merge_gate_checks.append(
        {
            "key": "repo_write_permission",
            "label": "Repository Write Access" if is_en else "仓库合并权限",
            "passed": has_gh_merge_perm,
            "blocking": True,
            "detail": (
                (
                    f"@{user.github_login} has `{user_github_perm}` write access"
                    if has_gh_merge_perm
                    else f"@{user.github_login} has `{user_github_perm}` access; repository write permission is required to merge"
                )
                if is_en
                else (
                    f"当前账号 @{user.github_login} 具备 {user_github_perm} 权限"
                    if has_gh_merge_perm
                    else f"当前账号 @{user.github_login} 权限为 {user_github_perm}，需具备仓库写权限的本人账号才可合并"
                )
            ),
        }
    )

    # 2. PR status & non-Draft
    pr_ready_ok = is_open_pr and not pr.draft
    merge_gate_checks.append(
        {
            "key": "pr_ready",
            "label": "PR Ready" if is_en else "PR 状态就绪",
            "passed": pr_ready_ok,
            "blocking": True,
            "detail": (
                (
                    "Open and ready for review"
                    if pr_ready_ok
                    else (
                        f"Already merged by @{pr.merged_by_login or 'maintainer'}"
                        if pr.state == "merged"
                        else (
                            "Draft PR — mark Ready for review first"
                            if pr.draft
                            else "This PR is closed"
                        )
                    )
                )
                if is_en
                else (
                    "开启中且非草稿"
                    if pr_ready_ok
                    else (
                        f"已由 @{pr.merged_by_login or 'maintainer'} 合并"
                        if pr.state == "merged"
                        else (
                            "当前 PR 为草稿 (Draft)，需转为 Ready for review"
                            if pr.draft
                            else "该 PR 已关闭"
                        )
                    )
                )
            ),
        }
    )

    # 3. Effective Approvals (counts_toward_merge & required count & no changes_requested)
    if changes_requested > 0 or approval_summary["review_decision"] == "CHANGES_REQUESTED":
        approval_detail = (
            f"{max(1, changes_requested)} write-access maintainer(s) requested changes"
            if is_en
            else f"有 {max(1, changes_requested)} 位具备写权限的维护者要求修改 (Changes Requested)"
        )
    elif req_approvals > 0:
        if is_en:
            extra_note = (
                f" ({ineligible_approvals} non-write/stale approval(s) not counted)"
                if ineligible_approvals > 0
                else ""
            )
            approval_detail = (
                f"Valid approvals satisfied ({valid_approvals}/{req_approvals}){extra_note}"
                if approvals_ok
                else f"Only {valid_approvals}/{req_approvals} valid approval(s); requires maintainer with write access{extra_note}"
            )
        else:
            extra_note = (
                f"（另有 {ineligible_approvals} 条非写权限/旧版 Approve 不计入）"
                if ineligible_approvals > 0
                else ""
            )
            if approvals_ok:
                approval_detail = f"有效 Approve 已满足 {valid_approvals}/{req_approvals}{extra_note}"
            else:
                approval_detail = (
                    f"有效 Approve 仅 {valid_approvals}/{req_approvals}，需具备仓库写权限的维护者批准{extra_note}"
                )
    elif approval_summary["review_decision"] == "REVIEW_REQUIRED":
        approval_detail = (
            "Branch protection requires at least 1 approving review from a write-access maintainer"
            if is_en
            else "GitHub 分支保护要求至少 1 个具备写权限的维护者 Approve"
        )
    else:
        if is_en:
            approval_detail = (
                f"{valid_approvals} valid approval(s) (no mandatory threshold on target branch)"
                if valid_approvals > 0
                else "No mandatory approval threshold configured on target branch"
            )
        else:
            approval_detail = (
                f"已有 {valid_approvals} 个有效 Approve（当前分支未强制要求 Approve 数）"
                if valid_approvals > 0
                else "当前目标分支未配置强制 Approve 人数门槛"
            )
    merge_gate_checks.append(
        {
            "key": "approvals",
            "label": (
                (
                    f"Valid Approvals ({valid_approvals}/{req_approvals})"
                    if req_approvals > 0
                    else "Approval Policy"
                )
                if is_en
                else (
                    f"有效 Approve ({valid_approvals}/{req_approvals})"
                    if req_approvals > 0
                    else "人工 Approve 门槛"
                )
            ),
            "passed": approvals_ok,
            "blocking": True,
            "detail": approval_detail,
        }
    )

    # 4. Merge conflict & strict branch up-to-date check
    conflict_ok = (not pr.has_conflict) and merge_state_status != "DIRTY" and not strict_behind
    if pr.has_conflict or merge_state_status == "DIRTY":
        conflict_detail = (
            f"Merge conflicts with base branch {pr.base_branch}; resolve conflicts first"
            if is_en
            else f"与目标分支 {pr.base_branch} 存在合并冲突，请先消解冲突"
        )
    elif strict_behind:
        conflict_detail = (
            f"Branch is behind {pr.base_branch} (strict status checks enabled); update branch first"
            if is_en
            else f"分支落后于 {pr.base_branch}（分支保护开启了 strict 检查），请先同步最新主干"
        )
    else:
        conflict_detail = (
            f"Clean merge with {pr.base_branch}"
            if is_en
            else f"与 {pr.base_branch} 无合并冲突"
        )
    merge_gate_checks.append(
        {
            "key": "conflict_and_branch",
            "label": "Conflict-Free & Up-to-Date" if is_en else "无合并冲突与主干同步",
            "passed": conflict_ok,
            "blocking": True,
            "detail": conflict_detail,
        }
    )

    # 5. CI checks & required status checks
    ci_ok = (not ci_failing) and (not ci_action_required) and (not missing_req_checks)
    if ci_action_required:
        ci_detail = (
            "First-time contributor CI workflow awaiting maintainer approval"
            if is_en
            else "首次贡献者 CI 工作流待维护者批准运行"
        )
    elif ci_failing:
        fail_n = int(ci_summary_obj.get("failing_count") or 1)
        ci_detail = (
            f"{fail_n} failing CI check(s)"
            if is_en
            else f"存在 {fail_n} 项失败的 CI 检查"
        )
    elif missing_req_checks:
        ci_detail = (
            f"Required CI checks not yet passing: {', '.join(missing_req_checks)}"
            if is_en
            else f"必填 CI 检查尚未通过：{', '.join(missing_req_checks)}"
        )
    else:
        if is_en:
            ci_detail = (
                f"Required checks ({', '.join(approval_summary['required_status_checks'])}) and CI passing"
                if approval_summary["required_status_checks"]
                else "No failing or pending-approval CI checks"
            )
        else:
            ci_detail = (
                f"必填检查 ({', '.join(approval_summary['required_status_checks'])}) 与 CI 检查正常"
                if approval_summary["required_status_checks"]
                else "无失败或待审批 CI 检查"
            )
    merge_gate_checks.append(
        {
            "key": "ci_checks",
            "label": "CI & Required Checks" if is_en else "CI 与必填检查",
            "passed": ci_ok,
            "blocking": True,
            "detail": ci_detail,
        }
    )

    # 6. AI Deep Review gate
    ai_ok = False
    if latest_run is None:
        ai_detail = (
            "Complete at least one AI deep review before merging"
            if is_en
            else "合并前需先完成至少一次 AI 深度审查"
        )
    elif latest_run.status in {ReviewStatus.QUEUED.value, ReviewStatus.RUNNING.value}:
        ai_detail = "AI deep review in progress" if is_en else "AI 深度审查正在执行中"
    elif latest_run.status != ReviewStatus.COMPLETED.value:
        ai_detail = (
            "Latest AI review failed or was interrupted; please re-review"
            if is_en
            else "上一轮 AI 审查失败或中断，请重新审查"
        )
    elif has_new_commits:
        ai_detail = (
            f"Unreviewed commits on branch ({pr.head_sha[:7]}); please re-review"
            if is_en
            else f"分支有未审查的新提交 ({pr.head_sha[:7]})，请先重新审查"
        )
    elif open_blocking_count > 0:
        ai_detail = (
            f"{open_blocking_count} open P0/P1 blocking finding(s) unresolved"
            if is_en
            else f"仍有 {open_blocking_count} 条 P0/P1 阻断项未修复或确认豁免"
        )
    elif not verdict_allows_merge:
        ai_detail = (
            "Review verdict does not yet meet merge criteria"
            if is_en
            else "当前审查结论尚未达到可合并标准"
        )
    else:
        ai_ok = True
        ai_detail = (
            "AI deep review passed with zero unresolved P0/P1 blockers"
            if is_en
            else "AI 深度审查通过，无未处理 P0/P1 阻断项"
        )
    merge_gate_checks.append(
        {
            "key": "ai_review",
            "label": "AI Deep Review Gate" if is_en else "AI 深度审查门禁",
            "passed": ai_ok,
            "blocking": True,
            "detail": ai_detail,
        }
    )

    # 7. Optional conversation resolution rule
    if approval_summary["requires_conversation_resolution"]:
        merge_gate_checks.append(
            {
                "key": "conversation_resolution",
                "label": "Conversations Resolved" if is_en else "评审讨论已解决",
                "passed": not unresolved_threads_blocking,
                "blocking": True,
                "detail": (
                    (
                        "All inline review threads resolved"
                        if not unresolved_threads_blocking
                        else f"{approval_summary['unresolved_threads_count']} unresolved review thread(s)"
                    )
                    if is_en
                    else (
                        "所有行内评审讨论已解决"
                        if not unresolved_threads_blocking
                        else f"尚有 {approval_summary['unresolved_threads_count']} 条未解决的 Review 对话线程"
                    )
                ),
            }
        )

    # 8. GitHub authoritative mergeStateStatus safety net (if all above passed yet GitHub still says BLOCKED)
    if (
        merge_state_status == "BLOCKED"
        and all(c["passed"] for c in merge_gate_checks if c["blocking"])
    ):
        merge_gate_checks.append(
            {
                "key": "github_branch_protection",
                "label": "GitHub Branch Protection" if is_en else "GitHub 分支保护校验",
                "passed": False,
                "blocking": True,
                "detail": (
                    "GitHub reports mergeStateStatus=BLOCKED (e.g. CODEOWNERS, signed commits, or required checks); refresh to verify"
                    if is_en
                    else "GitHub 返回分支保护状态为 BLOCKED（可能存在未满足的 CODEOWNERS、签名提交或必填检查），请刷新确认"
                ),
            }
        )

    failed_blocking = [c for c in merge_gate_checks if c["blocking"] and not c["passed"]]
    can_merge = len(failed_blocking) == 0
    if can_merge:
        pr_html_url = str(getattr(pr, "html_url", None) or "")
        pr_tl = getattr(pr, "timeline_json", None)
        is_gl = "/-/merge_requests/" in pr_html_url or (
            isinstance(pr_tl, dict)
            and isinstance(pr_tl.get("merge_gate"), dict)
            and str(pr_tl["merge_gate"].get("forge_type") or "").lower() == "gitlab"
        )
        forge_label = "GitLab" if is_gl else "GitHub"
        merge_reason = (
            f"All {len(merge_gate_checks)} merge gates passed; ready to merge as @{user.github_login}."
            if is_en
            else f"全部 {len(merge_gate_checks)} 项合并门禁已满足，将以你的 {forge_label} 账号 @{user.github_login} 执行合并。"
        )
    else:
        merge_reason = failed_blocking[0]["detail"]

    # High-level lifecycle stage label
    if pr.state == "merged":
        review_stage = "MERGED"
    elif pr.state == "closed":
        review_stage = "CLOSED"
    elif latest_run is None:
        review_stage = "UNREVIEWED"
    elif latest_run.status in {ReviewStatus.QUEUED.value, ReviewStatus.RUNNING.value}:
        review_stage = "REVIEWING"
    elif latest_run.status == ReviewStatus.FAILED.value:
        review_stage = "REVIEW_FAILED"
    elif has_new_commits or (
        total_count > 0
        and open_count == 0
        and not verdict_allows_merge
    ):
        review_stage = "READY_FOR_REREVIEW"
    elif (
        verdict_allows_merge
        and open_blocking_count == 0
        and not pr.has_conflict
        and not ci_failing
        and not ci_action_required
        and not pr.draft
    ):
        review_stage = "READY_TO_MERGE"
    else:
        review_stage = "AWAITING_RESOLUTION"

    can_push_conflict_resolution = bool(
        is_open_pr
        and pr.has_conflict
        and bool(pr.head_repo_full_name and pr.head_branch)
        and (
            (has_gh_merge_perm and pr.maintainer_can_modify)
            or pr.author_login.strip().lower() == user.github_login.strip().lower()
        )
    )

    return {
        "review_stage": review_stage,
        "total_findings_count": total_count,
        "open_findings_count": open_count,
        "open_blocking_count": open_blocking_count,
        "addressed_findings_count": addressed_count,
        "wont_fix_findings_count": wont_fix_count,
        "false_positive_findings_count": fp_count,
        "has_new_commits_since_review": has_new_commits,
        "can_start_review": can_start_review,
        "can_re_review": can_re_review,
        "re_review_gate_reason": re_review_reason,
        "user_github_repo_permission": user_github_perm,
        "user_has_github_merge_permission": has_gh_merge_perm,
        "can_push_conflict_resolution": can_push_conflict_resolution,
        "can_merge": can_merge,
        "merge_gate_reason": merge_reason,
        "approval_summary": approval_summary,
        "merge_gate_checks": merge_gate_checks,
    }


def _serialize_conflict_item(
    c: ConflictResolution, *, repo_full_name: str, base_branch: str
) -> dict[str, Any]:
    return {
        "id": c.id,
        "review_run_id": c.review_run_id,
        "workspace_id": c.workspace_id,
        "repository_full_name": repo_full_name,
        "pr_number": c.pr_number,
        "base_branch": base_branch,
        "base_sha": c.base_sha,
        "head_sha": c.head_sha,
        "conflicted_files": c.conflicted_files_json or [],
        "git_apply_patch": c.git_apply_patch,
        "resolution_guide_markdown": c.resolution_guide_markdown,
        "verification_status": c.verification_status,
        "verification_log": c.verification_log,
        "published_by_login": c.published_by_login,
        "published_comment_id": c.published_comment_id,
        "published_at": c.published_at.isoformat() if c.published_at else None,
        "pushed_commit_sha": c.pushed_commit_sha,
        "pushed_by_login": c.pushed_by_login,
        "pushed_at": c.pushed_at.isoformat() if c.pushed_at else None,
        "created_at": c.created_at.isoformat(),
    }


def _serialize_pr_item(
    *,
    pr: PullRequestRecord,
    repo: Repository,
    runs: list[ReviewRun],
    latest_findings: list[ReviewFinding],
    ws: Workspace | None,
    user: User,
    user_github_perm: str,
    ui_lang: Literal["en", "zh"] = "zh",
) -> dict[str, Any]:
    latest_run = runs[0] if runs else None
    gates = _compute_pr_gates(
        pr=pr,
        latest_run=latest_run,
        findings=latest_findings,
        user=user,
        user_github_perm=user_github_perm,
        ui_lang=ui_lang,
    )
    latest_published_by = (
        latest_run.published_by_login
        if latest_run and latest_run.published_by_login
        else next(
            (f.published_by_login for f in latest_findings if f.published_by_login),
            None,
        )
    )
    has_unpublished_review_draft = bool(
        latest_run
        and latest_run.status == ReviewStatus.COMPLETED.value
        and latest_run.published_at is None
        and not any(f.status == FindingStatus.PUBLISHED.value for f in latest_findings)
    )
    effective_digest = (
        (latest_run.pr_digest_json if latest_run and latest_run.pr_digest_json else None)
        or (pr.pr_digest_json if pr.pr_digest_json else None)
        or {}
    )
    return {
        "id": pr.id,
        "repository_id": repo.id,
        "repository_full_name": repo.full_name,
        "forge_type": (repo.forge_type or "github").strip().lower(),
        "pack_id": repo.pack_id,
        "pr_number": pr.pr_number,
        "title": pr.title,
        "body": pr.body,
        "author_login": pr.author_login,
        "author_avatar_url": pr.author_avatar_url,
        "state": pr.state,
        "draft": pr.draft,
        "html_url": pr.html_url,
        "base_branch": pr.base_branch,
        "base_sha": pr.base_sha,
        "head_branch": pr.head_branch,
        "head_sha": pr.head_sha,
        "head_repo_full_name": pr.head_repo_full_name,
        "maintainer_can_modify": pr.maintainer_can_modify,
        "additions": pr.additions,
        "deletions": pr.deletions,
        "changed_files": pr.changed_files,
        "has_conflict": pr.has_conflict,
        "ci_status": pr.ci_status,
        "ci_summary": pr.ci_summary_json or {},
        "timeline": pr.timeline_json or {},
        "pr_digest": effective_digest,
        "labels": pr.labels_json or [],
        "merged_by_login": pr.merged_by_login,
        "merged_at": pr.merged_at.isoformat() if pr.merged_at else None,
        "updated_at": pr.updated_at.isoformat(),
        "runs_count": len(runs),
        "latest_run_id": latest_run.id if latest_run else None,
        "latest_verdict": latest_run.merge_verdict if latest_run else None,
        "latest_scorecard": (latest_run.scorecard_json or {}) if latest_run else {},
        "latest_token_usage": (latest_run.token_usage_json or {}) if latest_run else {},
        "latest_reviewed_at": (
            latest_run.completed_at.isoformat()
            if latest_run and latest_run.completed_at
            else None
        ),
        "latest_triggered_by": latest_run.triggered_by_login if latest_run else None,
        "latest_trigger_source": latest_run.trigger_source if latest_run else None,
        "latest_published_by_login": latest_published_by,
        "has_unpublished_review_draft": has_unpublished_review_draft,
        "workspace": _serialize_workspace(ws),
        **gates,
    }


async def _load_accessible_repos(user: User, session: AsyncSession) -> list[Repository]:
    stmt = select(Repository).where(
        or_(Repository.is_community_shared.is_(True), Repository.tenant_id == user.id)
    ).order_by(Repository.created_at.asc())
    return list((await session.execute(stmt)).scalars().all())


@router.get("")
async def list_pull_requests(
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    repository_id: str | None = Query(default=None),
    page: int | None = Query(default=None, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    x_ui_language: Annotated[str | None, Header(alias="X-UI-Language")] = None,
) -> dict[str, Any]:
    ui_lang = _resolve_ui_lang(x_ui_language, user)
    repos = await _load_accessible_repos(user, session)
    repo_map = {r.id: r for r in repos if (not repository_id or r.id == repository_id)}
    if not repo_map:
        return {"prs": [], "viewer_role": user.role, "viewer_login": user.github_login}

    perm_by_repo: dict[str, str] = {}
    for r in repo_map.values():
        perm_by_repo[r.id] = await resolve_user_own_github_repo_permission(
            user, r, container, session
        )

    stmt = (
        select(PullRequestRecord)
        .where(PullRequestRecord.repository_id.in_(list(repo_map.keys())))
        .order_by(PullRequestRecord.pr_number.desc())
    )
    all_prs = list((await session.execute(stmt)).scalars().all())

    items: list[dict[str, Any]] = []
    for pr in all_prs:
        repo = repo_map[pr.repository_id]
        if not can_access_pr_for_user(user, repo, pr.author_login):
            continue

        runs = list(
            (
                await session.execute(
                    select(ReviewRun)
                    .where(
                        ReviewRun.repository_id == repo.id,
                        ReviewRun.pr_number == pr.pr_number,
                    )
                    .order_by(ReviewRun.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        latest_run = runs[0] if runs else None
        latest_findings: list[ReviewFinding] = []
        ws: Workspace | None = None
        if latest_run is not None:
            latest_findings = list(
                (
                    await session.execute(
                        select(ReviewFinding).where(ReviewFinding.review_run_id == latest_run.id)
                    )
                )
                .scalars()
                .all()
            )
            if latest_run.workspace_id:
                ws = await session.get(Workspace, latest_run.workspace_id)

        items.append(
            _serialize_pr_item(
                pr=pr,
                repo=repo,
                runs=runs,
                latest_findings=latest_findings,
                ws=ws,
                user=user,
                user_github_perm=perm_by_repo[repo.id],
                ui_lang=ui_lang,
            )
        )

    total = len(items)
    if page is not None:
        start = (page - 1) * page_size
        paged_items = items[start : start + page_size]
        total_pages = max(1, (total + page_size - 1) // page_size)
    else:
        paged_items = items
        total_pages = 1

    return {
        "prs": paged_items,
        "total": total,
        "page": page or 1,
        "page_size": page_size if page is not None else total,
        "total_pages": total_pages,
        "viewer_role": user.role,
        "viewer_login": user.github_login,
    }


@router.post("/sync")
async def sync_repository_pull_requests(
    req: SyncPullRequestsPayload,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Pull all live open PRs from GitHub (full pagination) into the PR directory quickly without N+1 throttling."""
    repos = await _load_accessible_repos(user, session)
    targets = [r for r in repos if (not req.repository_id or r.id == req.repository_id)]
    if not targets:
        raise HTTPException(status_code=404, detail="No accessible repositories to sync")

    user_token = await get_user_own_decrypted_github_token(user, container, session)
    synced_count = 0
    reconciled_merged = 0
    reconciled_closed = 0
    source = "cached"

    for repo in targets:
        live_fetch_ok = False
        per_page = 100
        max_pages = 10
        try:
            if (repo.forge_type or "github").strip().lower() == "gitlab":
                from reviewer_core.forge import GitLabForgeProvider

                from deepreviewer_api.deps import get_user_own_decrypted_gitlab_token

                gl_token, gl_base = await get_user_own_decrypted_gitlab_token(
                    user, container, session
                )
                async with GitLabForgeProvider(
                    gl_token or "",
                    api_base_url=repo.forge_api_base_url or gl_base or None,
                    ca_bundle=container.settings.forge_ca_bundle or None,
                ) as gl:
                    snapshots = await gl.list_open_pulls(
                        repo.owner, repo.name, per_page=per_page
                    )
                source = "gitlab_live"
                live_fetch_ok = True
            else:
                snapshots = await fetch_public_or_authed_open_pulls(
                    repo.owner,
                    repo.name,
                    access_token=user_token,
                    per_page=per_page,
                    max_pages=max_pages,
                    request_timeout=12.0,
                )
                source = "github_live"
                live_fetch_ok = True
        except Exception as exc:
            logger.warning("Forge open PR/MR sync failed for %s: %s", repo.full_name, exc)
            snapshots = []

        existing_repo_pr_count = int(
            (
                await session.execute(
                    select(func.count(PullRequestRecord.id)).where(
                        PullRequestRecord.repository_id == repo.id
                    )
                )
            ).scalar_one()
            or 0
        )
        repo_has_baseline = existing_repo_pr_count > 0

        for snap in snapshots:
            existing = (
                await session.execute(
                    select(PullRequestRecord).where(
                        PullRequestRecord.repository_id == repo.id,
                        PullRequestRecord.pr_number == snap.number,
                    )
                )
            ).scalar_one_or_none()
            is_open_ready = (not snap.merged) and snap.state == "open" and (not snap.draft)

            if existing is None:
                rec = PullRequestRecord(
                    repository_id=repo.id,
                    pr_number=snap.number,
                    title=snap.title,
                    body=snap.body,
                    author_login=snap.author,
                    author_avatar_url=snap.author_avatar_url
                    or f"https://avatars.githubusercontent.com/{snap.author}",
                    state="merged" if snap.merged else snap.state,
                    draft=snap.draft,
                    html_url=snap.html_url,
                    base_branch=snap.base_branch,
                    base_sha=snap.base_sha,
                    head_branch=snap.head_branch,
                    head_sha=snap.head_sha,
                    head_repo_full_name=snap.head_repo_full_name,
                    maintainer_can_modify=snap.maintainer_can_modify,
                    additions=snap.additions,
                    deletions=snap.deletions,
                    changed_files=snap.changed_files,
                    has_conflict=(
                        snap.mergeable is False or snap.mergeable_state == "dirty"
                    ),
                    ci_status=snap.ci_status_hint or "pending",
                    ci_summary_json=snap.ci_summary_hint or {},
                    timeline_json=_merge_timeline_with_gate_hint({}, snap.merge_gate_hint),
                    labels_json=snap.labels,
                    auto_review_eligible_reason=(
                        "auto_new_pr" if (repo_has_baseline and is_open_ready) else None
                    ),
                    github_updated_at=snap.updated_at,
                )
                session.add(rec)
                synced_count += 1
            else:
                was_draft = bool(existing.draft)
                head_changed = bool(
                    snap.head_sha and existing.head_sha and existing.head_sha != snap.head_sha
                )
                existing.title = snap.title or existing.title
                existing.body = snap.body or existing.body
                existing.state = "merged" if snap.merged else snap.state
                if head_changed:
                    existing.head_sha = snap.head_sha
                    # Invalidate cached diff/CI/timeline so opening the PR fetches fresh context on demand
                    existing.raw_diff_cache = ""
                    existing.ci_summary_json = {}
                    existing.timeline_json = {}
                elif snap.head_sha and not existing.head_sha:
                    existing.head_sha = snap.head_sha
                if not is_open_ready:
                    existing.auto_review_eligible_reason = None
                elif head_changed:
                    existing.auto_review_eligible_reason = "auto_new_commit"
                elif was_draft and not snap.draft:
                    existing.auto_review_eligible_reason = "auto_ready_for_review"
                if snap.base_sha:
                    existing.base_sha = snap.base_sha
                if snap.head_repo_full_name:
                    existing.head_repo_full_name = snap.head_repo_full_name
                existing.maintainer_can_modify = snap.maintainer_can_modify
                if snap.additions or snap.deletions or snap.changed_files:
                    existing.additions = snap.additions
                    existing.deletions = snap.deletions
                    existing.changed_files = snap.changed_files
                if snap.mergeable is not None:
                    existing.has_conflict = (
                        snap.mergeable is False or snap.mergeable_state == "dirty"
                    )
                if snap.ci_status_hint:
                    existing.ci_status = snap.ci_status_hint
                if snap.ci_summary_hint:
                    existing.ci_summary_json = preserve_fresh_diagnosis(
                        snap.ci_summary_hint,
                        existing.ci_summary_json,
                        head_sha=snap.head_sha or existing.head_sha,
                    )
                if snap.merge_gate_hint:
                    existing.timeline_json = _merge_timeline_with_gate_hint(
                        existing.timeline_json, snap.merge_gate_hint
                    )
                existing.draft = snap.draft
                existing.labels_json = snap.labels or existing.labels_json
                existing.github_updated_at = snap.updated_at
                synced_count += 1

        if live_fetch_ok:
            rec_stats = await reconcile_closed_or_merged_prs(
                session,
                repo=repo,
                live_open_numbers={s.number for s in snapshots},
                access_token=user_token,
                lifecycle=container.lifecycle,
                sync_complete=len(snapshots) < (per_page * max_pages),
            )
            reconciled_merged += rec_stats["merged"]
            reconciled_closed += rec_stats["closed"]

    await session.flush()
    if source == "github_live" and user_token and not user_token.startswith("gho_demo_"):
        for repo in targets:
            _schedule_staggered_repo_enrichment(container, repo.id, user_token)
    return {
        "ok": True,
        "source": source,
        "synced_count": synced_count,
        "reconciled_merged": reconciled_merged,
        "reconciled_closed": reconciled_closed,
    }


@router.post("/auto-review-scan")
async def trigger_proactive_auto_review_scan(
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    repository_id: str | None = Query(default=None),
    max_prs: int = Query(default=2, ge=1, le=6),
) -> dict[str, Any]:
    """Manually kick off a staggered background draft-only auto-review scan for unreviewed/updated open PRs."""
    if not is_maintainer_or_admin_user(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅社区维护者或管理员可手动触发全仓自动预审扫描。",
        )
    if _AUTO_REVIEW_SCAN_LOCK.locked():
        return {"ok": True, "queued": False, "message": "已有自动预审任务正在后台执行中。"}

    async def _runner() -> None:
        async with _AUTO_REVIEW_SCAN_LOCK:
            try:
                await run_proactive_auto_review_batch(
                    db=container.db,
                    settings=container.settings,
                    cipher=container.cipher,
                    orchestrator=container.orchestrator,
                    max_prs=max_prs,
                    repository_id=repository_id,
                )
            except Exception as exc:
                logger.warning("On-demand auto-review scan failed: %s", exc)

    task = asyncio.create_task(_runner())
    _BACKGROUND_REVIEW_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_REVIEW_TASKS.discard)
    return {
        "ok": True,
        "queued": True,
        "message": f"已在后台启动自动预审（单批最多 {max_prs} 个 PR，仅生成待确认草稿，绝不自动提交至 GitHub）。",
    }


@router.post("/batch-review")
async def batch_review_pull_requests(
    payload: BatchReviewPullRequestsPayload,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    x_ui_language: Annotated[str | None, Header(alias="X-UI-Language")] = None,
) -> dict[str, Any]:
    """Queue up to 5 PRs for background AI review (Maintainer/Admin only, budget-guarded & gate-enforced)."""
    ui_lang = _resolve_ui_lang(x_ui_language, user)
    if not is_maintainer_or_admin_user(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Only repository maintainers or admins can run batch AI reviews."
                if ui_lang == "en-US"
                else "仅仓库维护者或管理员可执行批量 AI 审查。"
            ),
        )

    instance_cfg = (await session.execute(select(InstanceConfig).limit(1))).scalar_one_or_none()
    if instance_cfg is not None:
        budget = await evaluate_instance_budget(session, instance_cfg)
        if budget.exceeded:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Batch review paused: daily/monthly USD budget cap exceeded "
                    f"(today ${budget.daily_spent_usd:.2f}, month ${budget.monthly_spent_usd:.2f})."
                    if ui_lang == "en-US"
                    else f"已触发日/月费用预算上限（今日 ${budget.daily_spent_usd:.2f} / 本月 ${budget.monthly_spent_usd:.2f}），批量审查已暂停。"
                ),
            )

    dedup_ids = list(dict.fromkeys(pid.strip() for pid in payload.pr_ids if pid.strip()))[:5]
    results: list[dict[str, Any]] = []
    queued_count = 0
    skipped_count = 0

    for pid in dedup_ids:
        pr_row = await session.get(PullRequestRecord, pid)
        pr_num = pr_row.pr_number if pr_row is not None else None
        try:
            resp = await start_or_rereview_pull_request(
                pr_id=pid,
                request=request,
                user=user,
                container=container,
                session=session,
                run_async=True,
            )
            active_run = resp.get("active_review") or {}
            queued_count += 1
            results.append(
                {
                    "pr_id": pid,
                    "pr_number": pr_num,
                    "status": "queued",
                    "review_run_id": active_run.get("id"),
                }
            )
        except HTTPException as exc:
            skipped_count += 1
            results.append(
                {
                    "pr_id": pid,
                    "pr_number": pr_num,
                    "status": "skipped",
                    "reason": str(exc.detail),
                }
            )

    return {
        "ok": True,
        "queued_count": queued_count,
        "skipped_count": skipped_count,
        "results": results,
    }


@router.get("/{pr_id}")
async def get_pull_request_detail(
    pr_id: str,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    run_id: str | None = Query(default=None),
    x_ui_language: Annotated[str | None, Header(alias="X-UI-Language")] = None,
) -> dict[str, Any]:
    ui_lang = _resolve_ui_lang(x_ui_language, user)
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="社区贡献者 (contributor) 仅可查看并自检本人提交的 Pull Request。",
        )

    # On-demand enrichment: immediately load real diff, +/- stats, full CI CheckRuns/WorkflowRuns & Activity Timeline when opening a PR
    user_token = await get_user_own_decrypted_github_token(user, container, session)
    is_demo_token = bool(user_token and user_token.startswith("gho_demo_"))
    ci_cached_total = int((pr.ci_summary_json or {}).get("total") or 0)
    timeline_has_merge_gate = bool(
        isinstance(pr.timeline_json, dict) and isinstance(pr.timeline_json.get("merge_gate"), dict)
    )
    full_context_refreshed = False
    if (
        (
            not pr.raw_diff_cache
            or pr.changed_files == 0
            or not pr.timeline_json
            or not timeline_has_merge_gate
            or not pr.ci_summary_json
            or ci_cached_total == 0
        )
        and is_live_forge_pr_url(
            pr.html_url,
            api_base_url=repo.forge_api_base_url or container.settings.forge_api_base_url,
            forge_type=repo.forge_type,
        )
        and pr.state == "open"
        and not is_demo_token
    ):
        try:
            forge_tok = await get_user_own_decrypted_forge_token(user, repo, container, session)
            snap, ci_summary, timeline_data, fetched_diff = await fetch_forge_pull_full_context(
                repo,
                pr.pr_number,
                access_token=forge_tok,
                include_diff=not bool(pr.raw_diff_cache),
                default_github_api_base=container.settings.forge_api_base_url,
                ca_bundle=container.settings.forge_ca_bundle or None,
                request_timeout=12.0,
            )
            full_context_refreshed = True
            await apply_pr_terminal_state(
                session,
                pr=pr,
                snap=snap,
                repo_full_name=repo.full_name,
                lifecycle=container.lifecycle,
            )
            if snap.additions or snap.deletions or snap.changed_files:
                pr.additions = snap.additions
                pr.deletions = snap.deletions
                pr.changed_files = snap.changed_files
            if snap.head_repo_full_name:
                pr.head_repo_full_name = snap.head_repo_full_name
            pr.maintainer_can_modify = snap.maintainer_can_modify
            if pr.state == "open" and snap.mergeable is not None:
                pr.has_conflict = snap.mergeable is False or snap.mergeable_state == "dirty"
            merged_ci = preserve_fresh_diagnosis(
                ci_summary, pr.ci_summary_json, head_sha=snap.head_sha or pr.head_sha
            )
            pr.ci_status = str(merged_ci.get("overall") or pr.ci_status)
            pr.ci_summary_json = merged_ci
            pr.timeline_json = timeline_data
            if fetched_diff:
                pr.raw_diff_cache = fetched_diff
            await session.flush()
        except Exception as exc:
            logger.debug("On-demand full PR context skipped for %s#%d: %s", repo.full_name, pr.pr_number, exc)

    # Lightweight GitHub state freshness check (at most once per 120s per PR) so PRs merged/closed
    # directly on GitHub immediately reflect their real state when opened even if diff/CI were cached.
    if (
        not full_context_refreshed
        and pr.state == "open"
        and is_live_forge_pr_url(
            pr.html_url, api_base_url=repo.forge_api_base_url or container.settings.forge_api_base_url
        )
        and not is_demo_token
    ):
        now_ts = datetime.now(UTC).timestamp()
        last_chk = _PR_STATE_CHECK_TS.get(pr.id, 0.0)
        if now_ts - last_chk >= 120.0:
            _PR_STATE_CHECK_TS[pr.id] = now_ts
            try:
                repo_api_base = normalize_github_api_base(
                    repo.forge_api_base_url or container.settings.forge_api_base_url
                )
                state_snap = await fetch_single_pull_state_summary(
                    repo.owner,
                    repo.name,
                    pr.pr_number,
                    access_token=user_token,
                    request_timeout=8.0,
                    api_base=repo_api_base,
                    ca_bundle=container.settings.forge_ca_bundle or None,
                )
                if state_snap is not None:
                    changed = await apply_pr_terminal_state(
                        session,
                        pr=pr,
                        snap=state_snap,
                        repo_full_name=repo.full_name,
                        lifecycle=container.lifecycle,
                    )
                    if changed:
                        await session.flush()
            except Exception as st_exc:
                logger.debug("Lightweight PR state check skipped for %s#%d: %s", repo.full_name, pr.pr_number, st_exc)

    # Proactive CI Failure Auto-Diagnosis: if PR has failing CI checks and no fresh diagnosis yet, start immediately in background!
    if (
        not is_demo_token
        and pr.state == "open"
        and int((pr.ci_summary_json or {}).get("failing_count") or 0) > 0
        and not is_ci_diagnosis_fresh(pr.ci_summary_json, head_sha=pr.head_sha)
    ):
        ci_mut = dict(pr.ci_summary_json or {})
        ci_mut["ai_diagnosis"] = {
            "status": "RUNNING",
            "head_sha": pr.head_sha,
            "failing_fingerprint": "|".join(
                sorted(
                    f"{f.get('name', '')}:{f.get('conclusion', '')}"
                    for f in (ci_mut.get("failing") or [])
                    if isinstance(f, dict)
                )
            ),
            "markdown": "",
            "model": "",
            "updated_at": datetime.now(UTC).isoformat(),
        }
        pr.ci_summary_json = ci_mut
        await session.flush()
        _schedule_proactive_ci_diagnosis(container, pr.id, user_token, force=False)

    user_perm = await resolve_user_own_github_repo_permission(user, repo, container, session)
    runs = list(
        (
            await session.execute(
                select(ReviewRun)
                .where(
                    ReviewRun.repository_id == repo.id,
                    ReviewRun.pr_number == pr.pr_number,
                )
                .order_by(ReviewRun.created_at.desc())
            )
        )
        .scalars()
        .all()
    )

    latest_run = runs[0] if runs else None
    selected_run = (
        next((r for r in runs if r.id == run_id), latest_run) if run_id else latest_run
    )

    # Proactive Internal-Only PR Semantic Digest: auto-generate "Why & What Changed" once diff is available
    existing_digest = (
        (selected_run.pr_digest_json if selected_run and selected_run.pr_digest_json else None)
        or (pr.pr_digest_json if pr.pr_digest_json else None)
    )
    has_diff_for_digest = bool(
        pr.raw_diff_cache or (selected_run and selected_run.raw_diff)
    )
    if (
        has_diff_for_digest
        and not is_pr_digest_fresh(existing_digest, head_sha=pr.head_sha)
        and (
            selected_run is None
            or selected_run.status not in {ReviewStatus.QUEUED.value, ReviewStatus.RUNNING.value}
        )
    ):
        pr.pr_digest_json = {
            "status": "RUNNING",
            "head_sha": pr.head_sha,
            "scope_tag": "chore",
            "intent": "",
            "changes": [],
            "impact_note": "",
            "model": "",
            "updated_at": datetime.now(UTC).isoformat(),
        }
        await session.flush()
        _schedule_proactive_pr_digest(
            container,
            pr.id,
            run_id=selected_run.id if selected_run else None,
            force=False,
        )

    latest_findings: list[ReviewFinding] = []
    if latest_run is not None:
        latest_findings = list(
            (
                await session.execute(
                    select(ReviewFinding)
                    .where(ReviewFinding.review_run_id == latest_run.id)
                    .order_by(ReviewFinding.severity.asc())
                )
            )
            .scalars()
            .all()
        )

    ws: Workspace | None = None
    active_review_detail: dict[str, Any] | None = None
    if selected_run is not None:
        ws = (
            await session.get(Workspace, selected_run.workspace_id)
            if selected_run.workspace_id
            else None
        )
        sel_findings = (
            latest_findings
            if (latest_run and selected_run.id == latest_run.id)
            else list(
                (
                    await session.execute(
                        select(ReviewFinding)
                        .where(ReviewFinding.review_run_id == selected_run.id)
                        .order_by(ReviewFinding.severity.asc())
                    )
                )
                .scalars()
                .all()
            )
        )
        sel_conflicts = list(
            (
                await session.execute(
                    select(ConflictResolution)
                    .where(
                        or_(
                            ConflictResolution.review_run_id == selected_run.id,
                            (
                                (ConflictResolution.repository_id == repo.id)
                                & (ConflictResolution.pr_number == pr.pr_number)
                            ),
                        )
                    )
                    .order_by(ConflictResolution.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        traces = list(
            (
                await session.execute(
                    select(TraceEvent)
                    .where(TraceEvent.review_run_id == selected_run.id)
                    .order_by(TraceEvent.id.asc())
                )
            )
            .scalars()
            .all()
        )

        active_review_detail = {
            "id": selected_run.id,
            "repository_id": repo.id,
            "repository_full_name": repo.full_name,
            "pack_id": repo.pack_id,
            "workspace_id": selected_run.workspace_id,
            "workspace": _serialize_workspace(ws),
            "triggered_by_login": selected_run.triggered_by_login,
            "pr_number": selected_run.pr_number,
            "pr_title": selected_run.pr_title,
            "pr_author": selected_run.pr_author,
            "pr_url": selected_run.pr_url,
            "pr_body": selected_run.pr_body,
            "base_branch": selected_run.base_branch,
            "base_sha": selected_run.base_sha,
            "head_sha": selected_run.head_sha,
            "trigger_source": selected_run.trigger_source,
            "status": selected_run.status,
            "merge_verdict": selected_run.merge_verdict,
            "sandbox_mode_used": selected_run.sandbox_mode_used,
            "review_language_used": selected_run.review_language_used,
            "repo_review_language": repo.review_language,
            "estimated_cost_usd": selected_run.estimated_cost_usd,
            "scorecard": selected_run.scorecard_json or {},
            "token_usage": selected_run.token_usage_json or {},
            "pr_digest": selected_run.pr_digest_json or pr.pr_digest_json or {},
            "ci_summary": selected_run.ci_summary_json or {},
            "summary_markdown": selected_run.summary_markdown,
            "raw_diff": selected_run.raw_diff or pr.raw_diff_cache,
            "previous_run_id": selected_run.previous_run_id,
            "previous_head_sha": selected_run.previous_head_sha,
            "incremental_diff": selected_run.incremental_diff or "",
            "prior_verifications": selected_run.prior_verifications_json or [],
            "e2e_summary": selected_run.e2e_summary_json or {},
            "rubric_evaluations": selected_run.rubric_evaluations_json or [],
            "trace_url": selected_run.trace_url,
            "error_message": selected_run.error_message,
            "published_review_id": selected_run.published_review_id,
            "published_by_login": selected_run.published_by_login,
            "published_at": (
                selected_run.published_at.isoformat() if selected_run.published_at else None
            ),
            "started_at": (
                selected_run.started_at.isoformat() if selected_run.started_at else None
            ),
            "completed_at": (
                selected_run.completed_at.isoformat() if selected_run.completed_at else None
            ),
            "created_at": selected_run.created_at.isoformat(),
            "findings": [
                _serialize_finding(
                    f,
                    review_threads=(pr.timeline_json or {}).get("review_threads"),
                )
                for f in sel_findings
            ],
            "conflicts": [
                _serialize_conflict_item(
                    c, repo_full_name=repo.full_name, base_branch=selected_run.base_branch
                )
                for c in sel_conflicts
            ],
            "traces": [
                {
                    "id": t.id,
                    "review_run_id": t.review_run_id,
                    "event_type": t.event_type,
                    "agent_name": t.agent_name,
                    "title": t.title,
                    "payload": t.payload_json or {},
                    "created_at": t.created_at.isoformat(),
                }
                for t in traces
            ],
        }

    pr_data = _serialize_pr_item(
        pr=pr,
        repo=repo,
        runs=runs,
        latest_findings=latest_findings,
        ws=ws,
        user=user,
        user_github_perm=user_perm,
        ui_lang=ui_lang,
    )
    pr_data["raw_diff_preview"] = pr.raw_diff_cache
    pr_data["run_history"] = [
        {
            "id": r.id,
            "head_sha": r.head_sha,
            "merge_verdict": r.merge_verdict,
            "status": r.status,
            "trigger_source": r.trigger_source,
            "triggered_by_login": r.triggered_by_login,
            "token_usage": r.token_usage_json or {},
            "created_at": r.created_at.isoformat(),
        }
        for r in runs
    ]
    run_ids = [r.id for r in runs]
    conflict_filter = (
        or_(
            ConflictResolution.repository_id == repo.id,
            ConflictResolution.review_run_id.in_(run_ids),
        )
        if run_ids
        else (ConflictResolution.repository_id == repo.id)
    )
    pr_conflicts_rows = list(
        (
            await session.execute(
                select(ConflictResolution)
                .where(ConflictResolution.pr_number == pr.pr_number, conflict_filter)
                .order_by(ConflictResolution.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    pr_data["conflicts"] = [
        _serialize_conflict_item(c, repo_full_name=repo.full_name, base_branch=pr.base_branch)
        for c in pr_conflicts_rows
    ]
    return {
        "pr": pr_data,
        "active_review": active_review_detail,
    }


async def _execute_review_in_background(
    *,
    container: AppContainer,
    run_id: str,
    pr_id: str,
    repo_id: str,
    triggered_by_login: str,
    user_github_token: str | None,
    waived_rule_ids: set[str],
) -> None:
    try:
        async with container.db.session() as bg_session:
            run = await bg_session.get(ReviewRun, run_id)
            pr = await bg_session.get(PullRequestRecord, pr_id)
            repo = await bg_session.get(Repository, repo_id)
            if run is None or pr is None or repo is None:
                return

            # Refresh full CI & PR timeline context before running DeepAgents
            repo_api_base = resolve_repo_api_base(
                repo, default_github_api_base=container.settings.forge_api_base_url
            )
            repo_web_base = resolve_repo_web_base(
                repo, default_github_api_base=container.settings.forge_api_base_url
            )
            if is_live_forge_pr_url(
                pr.html_url, api_base_url=repo_api_base, forge_type=repo.forge_type
            ):
                try:
                    snap, ci_summary, timeline_data, fetched_diff = (
                        await fetch_forge_pull_full_context(
                            repo,
                            pr.pr_number,
                            access_token=user_github_token,
                            include_diff=(not bool(run.raw_diff) or len(run.raw_diff) == 150_000),
                            default_github_api_base=container.settings.forge_api_base_url,
                            ca_bundle=container.settings.forge_ca_bundle or None,
                            request_timeout=12.0,
                        )
                    )
                    pr.ci_status = str(ci_summary.get("overall") or pr.ci_status)
                    pr.ci_summary_json = ci_summary
                    pr.timeline_json = timeline_data
                    run.ci_summary_json = ci_summary
                    if fetched_diff and (not run.raw_diff or len(run.raw_diff) == 150_000):
                        run.raw_diff = fetched_diff
                        pr.raw_diff_cache = fetched_diff
                    if snap.head_sha:
                        pr.head_sha = snap.head_sha
                except Exception as ctx_exc:
                    logger.debug("Pre-review full context refresh skipped: %s", ctx_exc)

            t_setting = (
                await bg_session.execute(
                    select(TenantSetting).where(TenantSetting.user_id == repo.tenant_id)
                )
            ).scalar_one_or_none()
            custom_key = (
                container.cipher.decrypt(
                    t_setting.encrypted_sub2api_key, associated_data=repo.tenant_id
                )
                if t_setting and t_setting.encrypted_sub2api_key
                else None
            )
            gw = build_forge_client(
                repo,
                access_token=user_github_token,
                default_github_api_base=container.settings.forge_api_base_url,
                ca_bundle=container.settings.forge_ca_bundle or None,
            )
            try:
                await container.orchestrator.execute_review_run(
                    bg_session,
                    review_run=run,
                    repository=repo,
                    repo_url=repo.clone_url or f"{repo_web_base}/{repo.full_name}.git",
                    pr_ref=None,
                    pr_labels=pr.labels_json or [],
                    github_gateway=gw,
                    pr_timeline=pr.timeline_json or {},
                    tenant_sub2api_url=t_setting.sub2api_base_url if t_setting else None,
                    tenant_sub2api_key=custom_key,
                    model_overrides=t_setting.model_overrides_json if t_setting else None,
                    git_access_token=user_github_token,
                )
            finally:
                if gw is not None:
                    await gw.aclose()
            if pr.head_sha:
                run.head_sha = pr.head_sha
            if run.raw_diff and (
                not pr.raw_diff_cache
                or len(pr.raw_diff_cache) == 150_000
                or len(run.raw_diff) > len(pr.raw_diff_cache)
            ):
                pr.raw_diff_cache = run.raw_diff
            if waived_rule_ids:
                new_findings = list(
                    (
                        await bg_session.execute(
                            select(ReviewFinding).where(ReviewFinding.review_run_id == run.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                for nf in new_findings:
                    if nf.rule_id in waived_rule_ids:
                        nf.resolution_status = FindingResolutionStatus.WONT_FIX.value
                        nf.resolution_note = "已在上一轮审查中确认豁免 / 处理完毕"
                        nf.resolved_by_login = triggered_by_login
                        nf.resolved_at = datetime.now(UTC)
                remaining_blocking = [
                    nf
                    for nf in new_findings
                    if nf.resolution_status == FindingResolutionStatus.OPEN.value
                    and nf.severity in {"P0", "P1"}
                ]
                if not remaining_blocking and not pr.has_conflict:
                    run.merge_verdict = MergeVerdict.READY_WITH_MINOR_NITS.value
            await bg_session.flush()
    except asyncio.CancelledError:
        logger.info("Background review run %s was cancelled.", run_id)
        try:
            async with container.db.session() as cancel_session:
                cancelled_run = await cancel_session.get(ReviewRun, run_id)
                if cancelled_run is not None and cancelled_run.status in {
                    ReviewStatus.QUEUED.value,
                    ReviewStatus.RUNNING.value,
                }:
                    cancelled_run.status = ReviewStatus.CANCELLED.value
                    cancelled_run.completed_at = datetime.now(UTC)
                    if not cancelled_run.error_message:
                        cancelled_run.error_message = "Cancelled by user"
                    if cancelled_run.workspace_id:
                        ws = await cancel_session.get(Workspace, cancelled_run.workspace_id)
                        if ws is not None and ws.status == WorkspaceStatus.ACTIVE.value:
                            try:
                                await container.lifecycle.suspend_workspace(cancel_session, ws)
                            except Exception as ws_exc:
                                logger.debug(
                                    "Workspace suspend on cancel skipped for %s: %s",
                                    ws.id,
                                    ws_exc,
                                )
                    await container.event_bus.emit(
                        cancel_session,
                        review_run_id=cancelled_run.id,
                        tenant_id=cancelled_run.tenant_id,
                        agent_name="system",
                        event_type="cancelled",
                        title="Review cancelled",
                        payload={"reason": cancelled_run.error_message},
                    )
                    await cancel_session.flush()
        except Exception as inner_exc:
            logger.warning("Failed to persist cancellation for %s: %s", run_id, inner_exc)
        raise
    except Exception as exc:
        logger.exception("Background review run %s failed: %s", run_id, exc)
        try:
            async with container.db.session() as err_session:
                failed_run = await err_session.get(ReviewRun, run_id)
                if failed_run is not None and failed_run.status not in {
                    ReviewStatus.FAILED.value,
                    ReviewStatus.CANCELLED.value,
                }:
                    failed_run.status = ReviewStatus.FAILED.value
                    failed_run.error_message = str(exc)[:2000]
                    failed_run.completed_at = datetime.now(UTC)
                    await err_session.flush()
        except Exception as inner_exc:
            logger.error("Failed to persist background review error for %s: %s", run_id, inner_exc)
    finally:
        unregister_review_task(run_id)


@router.post("/{pr_id}/review")
async def start_or_rereview_pull_request(
    pr_id: str,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    run_async: bool = Query(default=False),
) -> dict[str, Any]:
    """Start initial AI review on an unreviewed PR, or run gated Re-Review when findings were handled or new commits exist."""
    enforce_llm_rate_limit(
        request,
        user_id=user.id,
        tier="heavy",
        endpoint="pr_review",
        limit_rpm=container.settings.llm_heavy_rpm,
    )
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="社区贡献者 (contributor) 不可对他人提交的 Pull Request 发起审查。",
        )

    async with get_pr_review_lock(pr_id):
        active_existing = (
            await session.execute(
                select(ReviewRun.id)
                .where(
                    ReviewRun.repository_id == repo.id,
                    ReviewRun.pr_number == pr.pr_number,
                    ReviewRun.status.in_(
                        [ReviewStatus.QUEUED.value, ReviewStatus.RUNNING.value]
                    ),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if active_existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An AI review is already in progress for this pull request.",
            )

        return await _start_or_rereview_locked(
            pr=pr,
            repo=repo,
            user=user,
            container=container,
            session=session,
            run_async=run_async,
        )


async def _start_or_rereview_locked(
    *,
    pr: PullRequestRecord,
    repo: Repository,
    user: User,
    container: AppContainer,
    session: AsyncSession,
    run_async: bool,
) -> dict[str, Any]:
    """Execute gated review creation strictly under the per-PR single-flight lock."""
    runs = list(
        (
            await session.execute(
                select(ReviewRun)
                .where(
                    ReviewRun.repository_id == repo.id,
                    ReviewRun.pr_number == pr.pr_number,
                )
                .order_by(ReviewRun.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    latest_run = runs[0] if runs else None
    latest_findings: list[ReviewFinding] = []
    if latest_run is not None:
        latest_findings = list(
            (
                await session.execute(
                    select(ReviewFinding).where(ReviewFinding.review_run_id == latest_run.id)
                )
            )
            .scalars()
            .all()
        )

    user_perm = await resolve_user_own_github_repo_permission(user, repo, container, session)
    gates = _compute_pr_gates(
        pr=pr,
        latest_run=latest_run,
        findings=latest_findings,
        user=user,
        user_github_perm=user_perm,
    )

    if pr.draft:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="当前 PR 处于草稿 (Draft) 状态，需作者转为 Ready for review 后方可发起 AI 审查。",
        )

    if latest_run is not None and not gates["can_re_review"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=gates["re_review_gate_reason"],
        )

    # Fetch live diff from forge using user's own token (or public diff URL) if not cached yet
    raw_diff = pr.raw_diff_cache
    if not raw_diff:
        own_forge_tok = await get_user_own_decrypted_forge_token(user, repo, container, session)
        gw = build_forge_client(
            repo,
            access_token=own_forge_tok,
            default_github_api_base=container.settings.forge_api_base_url,
            ca_bundle=container.settings.forge_ca_bundle or None,
        )
        if gw is not None:
            try:
                async with gw:
                    raw_diff = await gw.get_pull_diff(repo.owner, repo.name, pr.pr_number)
                    pr.raw_diff_cache = raw_diff
            except Exception as exc:
                logger.debug("Forge gateway diff fetch skipped for #%s: %s", pr.pr_number, exc)
        if not raw_diff and is_live_forge_pr_url(
            pr.html_url,
            api_base_url=repo.forge_api_base_url or container.settings.forge_api_base_url,
            forge_type=repo.forge_type,
        ):
            import httpx

            try:
                async with httpx.AsyncClient(
                    timeout=10.0,
                    follow_redirects=True,
                    verify=build_httpx_ssl_verify(container.settings.forge_ca_bundle or None),
                ) as hc:
                    d_resp = await hc.get(f"{pr.html_url}.diff")
                    if d_resp.status_code == 200:
                        raw_diff = cap_unified_diff_cleanly(d_resp.text)
                        pr.raw_diff_cache = raw_diff
            except Exception as exc:
                logger.debug("Public diff fallback skipped for #%s: %s", pr.pr_number, exc)

    # collects waived/false-positive rule IDs from prior run when re-reviewing at same commit
    waived_rule_ids: set[str] = set()
    if latest_run is not None and not gates["has_new_commits_since_review"]:
        waived_rule_ids = {
            f.rule_id
            for f in latest_findings
            if f.resolution_status
            in {
                FindingResolutionStatus.WONT_FIX.value,
                FindingResolutionStatus.FALSE_POSITIVE.value,
                FindingResolutionStatus.ADDRESSED.value,
            }
        }

    run = ReviewRun(
        tenant_id=repo.tenant_id,
        repository_id=repo.id,
        workspace_id=latest_run.workspace_id if latest_run else None,
        triggered_by_user_id=user.id,
        triggered_by_login=user.github_login,
        pr_number=pr.pr_number,
        pr_title=pr.title,
        pr_author=pr.author_login,
        pr_body=pr.body,
        pr_url=pr.html_url,
        base_branch=pr.base_branch,
        base_sha=pr.base_sha or None,
        head_sha=pr.head_sha or None,
        trigger_source="re_review" if latest_run else "manual",
        status=ReviewStatus.RUNNING.value if run_async else ReviewStatus.QUEUED.value,
        started_at=datetime.now(UTC) if run_async else None,
        raw_diff=raw_diff,
    )
    session.add(run)
    pr.auto_review_eligible_reason = None
    await session.flush()

    if run_async:
        own_tok = await get_user_own_decrypted_forge_token(user, repo, container, session)
        await session.commit()
        task = asyncio.create_task(
            _execute_review_in_background(
                container=container,
                run_id=run.id,
                pr_id=pr.id,
                repo_id=repo.id,
                triggered_by_login=user.github_login,
                user_github_token=own_tok,
                waived_rule_ids=waived_rule_ids,
            )
        )
        _BACKGROUND_REVIEW_TASKS.add(task)
        task.add_done_callback(_BACKGROUND_REVIEW_TASKS.discard)
        register_review_task(run.id, task)
        return await get_pull_request_detail(
            pr_id=pr.id, user=user, container=container, session=session, run_id=run.id
        )

    t_setting = (
        await session.execute(select(TenantSetting).where(TenantSetting.user_id == repo.tenant_id))
    ).scalar_one_or_none()
    custom_key = (
        container.cipher.decrypt(
            t_setting.encrypted_sub2api_key, associated_data=repo.tenant_id
        )
        if t_setting and t_setting.encrypted_sub2api_key
        else None
    )

    try:
        own_tok_sync = await get_user_own_decrypted_forge_token(user, repo, container, session)
        repo_web_base_sync = resolve_repo_web_base(
            repo, default_github_api_base=container.settings.forge_api_base_url
        )
        gw = build_forge_client(
            repo,
            access_token=own_tok_sync,
            default_github_api_base=container.settings.forge_api_base_url,
            ca_bundle=container.settings.forge_ca_bundle or None,
        )
        if gw is None and (repo.forge_type or "github").strip().lower() != "gitlab":
            gw = await get_optional_github_gateway(user, container, session)
        try:
            await container.orchestrator.execute_review_run(
                session,
                review_run=run,
                repository=repo,
                repo_url=repo.clone_url or f"{repo_web_base_sync}/{repo.full_name}.git",
                pr_ref=None,
                pr_labels=pr.labels_json or [],
                github_gateway=gw,
                pr_timeline=pr.timeline_json or {},
                tenant_sub2api_url=t_setting.sub2api_base_url if t_setting else None,
                tenant_sub2api_key=custom_key,
                model_overrides=t_setting.model_overrides_json if t_setting else None,
                git_access_token=own_tok_sync,
                digest_language=user.ui_language or "zh-CN",
            )
        finally:
            if gw is not None:
                await gw.aclose()
    except Exception as exc:
        logger.exception("Review execution failed for %s#%d", repo.full_name, pr.pr_number)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"深度审查执行失败：{exc}",
        ) from exc

    # Ensure head_sha reflects the PR's synced head_sha for accurate commit tracking
    if pr.head_sha:
        run.head_sha = pr.head_sha

    # Carry over acknowledged waivers if re-reviewed without new commits
    new_findings = list(
        (
            await session.execute(
                select(ReviewFinding).where(ReviewFinding.review_run_id == run.id)
            )
        )
        .scalars()
        .all()
    )
    if waived_rule_ids:
        for nf in new_findings:
            if nf.rule_id in waived_rule_ids:
                nf.resolution_status = FindingResolutionStatus.WONT_FIX.value
                nf.resolution_note = "已在上一轮审查中确认豁免 / 处理完毕"
                nf.resolved_by_login = user.github_login
                nf.resolved_at = datetime.now(UTC)
        remaining_blocking = [
            nf
            for nf in new_findings
            if nf.resolution_status == FindingResolutionStatus.OPEN.value
            and nf.severity in {"P0", "P1"}
        ]
        if not remaining_blocking and not pr.has_conflict:
            run.merge_verdict = MergeVerdict.READY_WITH_MINOR_NITS.value

    await session.flush()
    return await get_pull_request_detail(
        pr_id=pr.id, user=user, container=container, session=session, run_id=run.id
    )


@router.post("/{pr_id}/findings/{finding_id}/resolve")
async def resolve_or_feedback_finding(
    pr_id: str,
    finding_id: str,
    req: ResolveFindingRequest,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Allow PR author (on own PR) or Maintainer/Admin to mark finding ADDRESSED / WONT_FIX / FALSE_POSITIVE / OPEN."""
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权操作他人 PR 的审查项。")

    finding = await session.get(ReviewFinding, finding_id)
    if finding is None:
        raise HTTPException(status_code=404, detail="Finding not found")
    run = await session.get(ReviewRun, finding.review_run_id)
    if run is None or run.repository_id != repo.id or run.pr_number != pr.pr_number:
        raise HTTPException(status_code=404, detail="Finding does not belong to this PR")

    if (
        req.resolution_status == FindingResolutionStatus.FALSE_POSITIVE.value
        and not is_maintainer_or_admin_user(user)
        and not (repo.tenant_id == user.id and is_admin_user(user))
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅社区维护者 (maintainer) 或管理员可将规则判定为系统误报并写入 AGENTS.md 记忆库；贡献者可使用「已修复」或「无需处理（附说明）」。",
        )

    finding.resolution_status = req.resolution_status
    finding.resolution_note = req.note.strip() or None
    if req.resolution_status == FindingResolutionStatus.OPEN.value:
        finding.resolved_by_login = None
        finding.resolved_at = None
        if finding.status == FindingStatus.FALSE_POSITIVE.value:
            finding.status = FindingStatus.PENDING.value
    else:
        finding.resolved_by_login = user.github_login
        finding.resolved_at = datetime.now(UTC)

    memory_updated = False
    if req.resolution_status == FindingResolutionStatus.FALSE_POSITIVE.value:
        finding.status = FindingStatus.FALSE_POSITIVE.value
        await container.memory_feedback.record_false_positive_lesson(
            tenant_id=repo.tenant_id,
            repo_full_name=repo.full_name,
            finding=finding,
            reviewer_note=req.note or f"Marked false positive by @{user.github_login}",
        )
        memory_updated = True

    await session.flush()
    return {
        "ok": True,
        "memory_updated": memory_updated,
        "finding": _serialize_finding(finding),
    }


@router.patch("/{pr_id}/findings/{finding_id}")
async def update_pr_finding(
    pr_id: str,
    finding_id: str,
    req: UpdateFindingRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Allow Maintainer/Admin/Repo Owner to inline-edit an unpublished finding before publishing to GitHub."""
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not (is_maintainer_or_admin_user(user) or repo.tenant_id == user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only repository maintainers, admins, or owners can edit review findings.",
        )

    finding = await session.get(ReviewFinding, finding_id)
    if finding is None:
        raise HTTPException(status_code=404, detail="Finding not found")
    run = await session.get(ReviewRun, finding.review_run_id)
    if run is None or run.repository_id != repo.id or run.pr_number != pr.pr_number:
        raise HTTPException(status_code=404, detail="Finding does not belong to this PR")
    if finding.status == FindingStatus.PUBLISHED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Published findings cannot be edited; add a new manual comment instead.",
        )

    if req.title is not None:
        finding.title = req.title.strip()
    if req.body_markdown is not None:
        finding.body_markdown = req.body_markdown.strip()
    if req.suggested_code is not None:
        finding.suggested_code = req.suggested_code.strip() or None
    if req.severity is not None:
        finding.severity = req.severity

    await session.flush()
    return {
        "ok": True,
        "finding": _serialize_finding(finding),
    }


@router.post("/{pr_id}/findings", status_code=status.HTTP_201_CREATED)
async def create_manual_pr_finding(
    pr_id: str,
    req: CreateManualFindingRequest,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Allow Maintainer/Admin/Repo Owner to add a manual human inline comment to be bundled into the GitHub Review."""
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not (is_maintainer_or_admin_user(user) or repo.tenant_id == user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only repository maintainers, admins, or owners can add manual inline review comments.",
        )

    target_run: ReviewRun | None = None
    if req.run_id:
        cand = await session.get(ReviewRun, req.run_id)
        if cand is None or cand.repository_id != repo.id or cand.pr_number != pr.pr_number:
            raise HTTPException(status_code=404, detail="Review run not found for this PR")
        target_run = cand
    else:
        target_run = (
            await session.execute(
                select(ReviewRun)
                .where(
                    ReviewRun.repository_id == repo.id,
                    ReviewRun.pr_number == pr.pr_number,
                )
                .order_by(ReviewRun.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    if target_run is None:
        web_base = derive_forge_web_base(
            repo.forge_api_base_url or container.settings.forge_api_base_url
        )
        now = datetime.now(UTC)
        target_run = ReviewRun(
            tenant_id=repo.tenant_id,
            repository_id=repo.id,
            triggered_by_user_id=user.id,
            triggered_by_login=user.github_login,
            pr_number=pr.pr_number,
            pr_title=pr.title,
            pr_author=pr.author_login,
            pr_body=pr.body or "",
            pr_url=pr.html_url or f"{web_base}/{repo.full_name}/pull/{pr.pr_number}",
            base_branch=pr.base_branch,
            base_sha=pr.base_sha,
            head_sha=pr.head_sha,
            trigger_source="human_manual",
            status=ReviewStatus.COMPLETED.value,
            merge_verdict=MergeVerdict.NEEDS_AUTHOR_CHANGES.value,
            raw_diff=pr.raw_diff_cache or "",
            summary_markdown=f"Manual review comments drafted by @{user.github_login}.",
            started_at=now,
            completed_at=now,
        )
        session.add(target_run)
        await session.flush()

    end_line = max(req.line_start, req.line_end or req.line_start)
    finding = ReviewFinding(
        review_run_id=target_run.id,
        tenant_id=repo.tenant_id,
        rule_id="HUMAN-REVIEW",
        severity=req.severity,
        category="human_review",
        title=req.title.strip(),
        body_markdown=req.body_markdown.strip(),
        file_path=req.file_path.strip(),
        line_start=req.line_start,
        line_end=end_line,
        side=req.side,
        suggested_code=(req.suggested_code.strip() or None) if req.suggested_code else None,
        source_agent=f"human:@{user.github_login}",
        status=FindingStatus.PENDING.value,
        resolution_status=FindingResolutionStatus.OPEN.value,
    )
    session.add(finding)
    await session.flush()

    return {
        "ok": True,
        "run_id": target_run.id,
        "finding": _serialize_finding(finding),
    }


@router.post("/{pr_id}/simulate-push")
async def simulate_author_fix_commit(
    pr_id: str,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Dev-mode helper: simulate PR author pushing a new commit resolving conflicts & Go 1.20 / errors.As bugs."""
    if not container.settings.enable_dev_auth:
        raise HTTPException(status_code=403, detail="Only available in development mode")
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(status_code=403, detail="Forbidden")

    new_sha = f"c84e19b{int(datetime.now(UTC).timestamp()) % 100000:05d}"
    pr.head_sha = new_sha
    pr.has_conflict = False
    pr.ci_status = "passing"
    pr.raw_diff_cache = _clean_fixed_diff_for_1299()
    if "```release-note" not in (pr.body or ""):
        pr.body = (
            (pr.body or "").strip()
            + "\n\n```release-note\ntype: bugfix\nen: use errors.As when classifying AT branch rollback errors\nzh: 修复 AT 分支回滚错误类型断言未使用 errors.As 的问题\n```\n"
        )
    await session.flush()
    return await get_pull_request_detail(
        pr_id=pr.id, user=user, container=container, session=session
    )


@router.post("/{pr_id}/approve")
async def human_approve_pull_request(
    pr_id: str,
    req: ApprovePullRequestPayload,
    user: Annotated[User, Depends(require_interactive_human_session)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Submit a formal GitHub PR APPROVE review STRICTLY using the logged-in human's OWN GitHub token."""
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")

    if pr.state != "open":
        raise HTTPException(status_code=409, detail=f"PR 当前状态为 {pr.state}，无法 Approve。")
    if pr.draft:
        raise HTTPException(status_code=409, detail="草稿 (Draft) PR 需作者转为 Ready for review 后再 Approve。")
    if pr.author_login.strip().lower() == user.github_login.strip().lower():
        raise HTTPException(
            status_code=400,
            detail="GitHub 不允许批准 (Approve) 自己提交的 Pull Request。",
        )

    user_perm = await resolve_user_own_github_repo_permission(user, repo, container, session)
    if user_perm not in GITHUB_WRITE_PERMISSIONS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"当前账号 @{user.github_login} 对仓库 {repo.full_name} 的权限为 `{user_perm}`（无写权限），"
                "提交的 Approve 不会计入该仓库的合入门槛。仅具备仓库写权限的 Committer / Maintainer 可在平台内提交有效 Approve。"
            ),
        )

    if (repo.forge_type or "github").strip().lower() == "gitlab":
        from reviewer_core.forge import GitLabForgeProvider

        from deepreviewer_api.deps import get_user_own_decrypted_gitlab_token

        gl_token, gl_base = await get_user_own_decrypted_gitlab_token(user, container, session)
        if not gl_token:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Please bind your personal GitLab PAT before approving GitLab Merge Requests.",
            )
        async with GitLabForgeProvider(
            gl_token,
            api_base_url=repo.forge_api_base_url or gl_base or None,
            ca_bundle=container.settings.forge_ca_bundle or None,
        ) as gl:
            gl_res = await gl.approve_merge_request(repo.owner, repo.name, pr.pr_number)
        detail = await get_pull_request_detail(
            pr_id=pr.id, user=user, container=container, session=session
        )
        return {
            "ok": True,
            "mode": "gitlab_live",
            "approved_by_login": user.github_login,
            "github_review_id": gl_res.get("id"),
            "github_review_url": pr.html_url,
            **detail,
        }

    own_token = await get_user_own_decrypted_github_token(
        user, container, session, prefer_pat=True
    )
    if not own_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前账号 @{user.github_login} 未绑定有效的本人 GitHub 凭据。",
        )

    review_id: int | None = None
    review_url: str | None = None
    mode = "demo_authenticated_as_self"
    now_iso = datetime.now(UTC).isoformat()

    if own_token.startswith("gho_demo_"):
        # Demo-mode approval updates timeline_json["merge_gate"] locally
        tl = dict(pr.timeline_json or {})
        mg = dict(tl.get("merge_gate") or {})
        reviews_list = [
            r
            for r in (mg.get("opinionated_reviews") or [])
            if isinstance(r, dict)
            and str(r.get("login") or "").lower() != user.github_login.strip().lower()
        ]
        reviews_list.append(
            {
                "login": user.github_login,
                "avatar_url": user.avatar_url or f"https://avatars.githubusercontent.com/{user.github_login}",
                "state": "APPROVED",
                "author_association": "MEMBER",
                "author_can_push": True,
                "commit_oid": pr.head_sha,
                "is_current_head": True,
                "submitted_at": now_iso,
            }
        )
        mg["opinionated_reviews"] = reviews_list
        mg["review_decision"] = "APPROVED"
        if mg.get("merge_state_status") == "BLOCKED":
            mg["merge_state_status"] = "CLEAN"
        tl["merge_gate"] = mg
        pr.timeline_json = tl
        await session.flush()
    else:
        try:
            gh_res = await execute_human_github_approve_pr(
                repo.owner,
                repo.name,
                pr.pr_number,
                access_token=own_token,
                commit_id=pr.head_sha or None,
                body=req.body or "",
            )
            mode = "github_live"
            review_id = gh_res.get("id")
            review_url = gh_res.get("html_url")
        except httpx.HTTPStatusError as exc:
            err_text = ""
            try:
                err_text = str(exc.response.json().get("message") or exc.response.text[:300])
            except Exception:
                err_text = exc.response.text[:300]
            if exc.response.status_code == 403 and "OAuth App access restrictions" in err_text:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        f"`{repo.owner}` 组织开启了 GitHub OAuth App 写权限限制。请在左下角个人菜单绑定你本人的 "
                        "GitHub Classic PAT（ghp_ 开头，勾选 public_repo）后重试即可在平台内一键 Approve。"
                    ),
                ) from exc
            raise HTTPException(
                status_code=exc.response.status_code,
                detail=f"GitHub 拒绝了 Approve 请求（HTTP {exc.response.status_code}）：{err_text}",
            ) from exc

        # Immediately refresh live GitHub reviewDecision / mergeStateStatus / timeline!
        try:
            snap, ci_summary, timeline_data, _ = await fetch_pull_request_full_context(
                repo.owner,
                repo.name,
                pr.pr_number,
                access_token=own_token,
                include_diff=False,
                request_timeout=12.0,
            )
            if snap.head_sha:
                pr.head_sha = snap.head_sha
            if snap.mergeable is not None:
                pr.has_conflict = snap.mergeable is False or snap.mergeable_state == "dirty"
            merged_ci = preserve_fresh_diagnosis(
                ci_summary, pr.ci_summary_json, head_sha=snap.head_sha or pr.head_sha
            )
            pr.ci_status = str(merged_ci.get("overall") or pr.ci_status)
            pr.ci_summary_json = merged_ci
            pr.timeline_json = timeline_data
            await session.flush()
        except Exception as exc:
            logger.debug("Post-approve context refresh skipped for %s#%d: %s", repo.full_name, pr.pr_number, exc)

    detail = await get_pull_request_detail(
        pr_id=pr.id, user=user, container=container, session=session
    )
    return {
        "ok": True,
        "mode": mode,
        "approved_by_login": user.github_login,
        "github_review_id": review_id,
        "github_review_url": review_url,
        **detail,
    }


@router.post("/{pr_id}/merge")
async def human_merge_pull_request(
    pr_id: str,
    req: MergePullRequestPayload,
    user: Annotated[User, Depends(require_interactive_human_session)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Execute a human-confirmed PR merge STRICTLY using `user`'s OWN GitHub OAuth/PAT account & live GitHub merge-gate verification."""
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")

    user_perm = await resolve_user_own_github_repo_permission(user, repo, container, session)
    if user_perm not in GITHUB_WRITE_PERMISSIONS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"拒绝合并：你当前登录的 GitHub 账号 (@{user.github_login}) 对仓库 {repo.full_name} "
                f"的权限为 `{user_perm}`，没有仓库合并权限。所有 GitHub 操作均严格使用登录者本人身份，绝不借用管理员账号。"
            ),
        )

    own_token = await get_user_own_decrypted_github_token(
        user, container, session, prefer_pat=True
    )
    if not own_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前账号 @{user.github_login} 未绑定有效的本人 GitHub OAuth 凭据。",
        )

    # Real-time live GitHub/GHES pre-merge verification (prevents merging with stale approval/CI/conflict state!)
    repo_api_base_merge = normalize_github_api_base(
        repo.forge_api_base_url or container.settings.forge_api_base_url
    )
    if not own_token.startswith("gho_demo_") and is_live_forge_pr_url(
        pr.html_url, api_base_url=repo_api_base_merge
    ):
        try:
            snap, ci_summary, timeline_data, _ = await fetch_pull_request_full_context(
                repo.owner,
                repo.name,
                pr.pr_number,
                access_token=own_token,
                include_diff=False,
                request_timeout=12.0,
                api_base=repo_api_base_merge,
                ca_bundle=container.settings.forge_ca_bundle or None,
            )
            pr.state = "merged" if snap.merged else snap.state
            pr.draft = snap.draft
            if snap.head_sha:
                pr.head_sha = snap.head_sha
            if snap.mergeable is not None:
                pr.has_conflict = snap.mergeable is False or snap.mergeable_state == "dirty"
            merged_ci = preserve_fresh_diagnosis(
                ci_summary, pr.ci_summary_json, head_sha=snap.head_sha or pr.head_sha
            )
            pr.ci_status = str(merged_ci.get("overall") or pr.ci_status)
            pr.ci_summary_json = merged_ci
            pr.timeline_json = timeline_data
            await session.flush()
        except Exception as exc:
            logger.debug("Pre-merge live GitHub refresh skipped for %s#%d: %s", repo.full_name, pr.pr_number, exc)

    runs = list(
        (
            await session.execute(
                select(ReviewRun)
                .where(
                    ReviewRun.repository_id == repo.id,
                    ReviewRun.pr_number == pr.pr_number,
                )
                .order_by(ReviewRun.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    latest_run = runs[0] if runs else None
    latest_findings: list[ReviewFinding] = []
    if latest_run is not None:
        latest_findings = list(
            (
                await session.execute(
                    select(ReviewFinding).where(ReviewFinding.review_run_id == latest_run.id)
                )
            )
            .scalars()
            .all()
        )

    gates = _compute_pr_gates(
        pr=pr,
        latest_run=latest_run,
        findings=latest_findings,
        user=user,
        user_github_perm=user_perm,
    )
    if not gates["can_merge"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=gates["merge_gate_reason"],
        )

    allowed_methods = list((gates.get("approval_summary") or {}).get("allowed_merge_methods") or [])
    if allowed_methods and req.merge_method not in allowed_methods:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"仓库 {repo.full_name} 仅允许使用 {' / '.join(allowed_methods)} 方式合并，"
                f"不支持 `{req.merge_method}`。"
            ),
        )

    mode = "demo_authenticated_as_self"
    merge_sha: str | None = None
    if (repo.forge_type or "github").strip().lower() == "gitlab":
        from reviewer_core.forge import GitLabForgeProvider

        from deepreviewer_api.deps import get_user_own_decrypted_gitlab_token

        gl_token, gl_base = await get_user_own_decrypted_gitlab_token(user, container, session)
        if not gl_token:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Please bind your personal GitLab PAT before merging GitLab Merge Requests.",
            )
        async with GitLabForgeProvider(
            gl_token,
            api_base_url=repo.forge_api_base_url or gl_base or None,
            ca_bundle=container.settings.forge_ca_bundle or None,
        ) as gl:
            gl_merge = await gl.human_merge_merge_request(
                repo.owner,
                repo.name,
                pr.pr_number,
                squash=(req.merge_method == "squash"),
                commit_message=req.commit_title or f"{pr.title} (!{pr.pr_number})",
            )
        mode = "gitlab_live"
        merge_sha = str(gl_merge.get("merge_commit_sha") or gl_merge.get("sha") or "") or None
    elif not own_token.startswith("gho_demo_"):
        try:
            gh_res = await execute_human_github_merge(
                repo.owner,
                repo.name,
                pr.pr_number,
                access_token=own_token,
                merge_method=req.merge_method,
                commit_title=req.commit_title or f"{pr.title} (#{pr.pr_number})",
            )
            mode = "github_live"
            merge_sha = gh_res.get("sha")
        except httpx.HTTPStatusError as exc:
            err_text = ""
            try:
                err_text = str(exc.response.json().get("message") or exc.response.text[:300])
            except Exception:
                err_text = exc.response.text[:300]
            if exc.response.status_code == 403 and "OAuth App access restrictions" in err_text:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        f"`{repo.owner}` 组织开启了 GitHub OAuth App 写权限限制。请在左下角个人菜单绑定你本人的 "
                        "GitHub Classic PAT（ghp_ 开头，勾选 public_repo）后重试即可合并。"
                    ),
                ) from exc
            raise HTTPException(
                status_code=exc.response.status_code,
                detail=f"GitHub 拒绝了合并请求（HTTP {exc.response.status_code}）：{err_text}",
            ) from exc

    now = datetime.now(UTC)
    pr.state = "merged"
    pr.merged_by_login = user.github_login
    pr.merged_at = now

    # Automatically destroy any active/suspended 48h workspaces for this merged PR!
    destroyed_ws_ids: list[str] = []
    ws_rows = list(
        (
            await session.execute(
                select(Workspace).where(
                    Workspace.repository_id == repo.id,
                    Workspace.pr_number == pr.pr_number,
                    Workspace.status != WorkspaceStatus.DESTROYED.value,
                )
            )
        )
        .scalars()
        .all()
    )
    for ws in ws_rows:
        await container.lifecycle.destroy_workspace(
            session, ws, reason="PR_MERGED", repo_full_name=repo.full_name
        )
        destroyed_ws_ids.append(ws.id)

    await session.flush()
    return {
        "ok": True,
        "mode": mode,
        "merged_by_login": user.github_login,
        "merge_method": req.merge_method,
        "merge_sha": merge_sha,
        "destroyed_workspace_ids": destroyed_ws_ids,
    }


@router.post("/{pr_id}/refresh")
async def refresh_pull_request_from_github(
    pr_id: str,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Refresh a single PR's latest commits, mergeability, CI status, and diff directly from GitHub."""
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权访问他人 PR。")

    user_token = await get_user_own_decrypted_forge_token(user, repo, container, session)
    try:
        snap, ci_summary, timeline_data, raw_diff = await fetch_forge_pull_full_context(
            repo,
            pr.pr_number,
            access_token=user_token,
            include_diff=True,
            default_github_api_base=container.settings.forge_api_base_url,
            ca_bundle=container.settings.forge_ca_bundle or None,
            request_timeout=12.0,
        )
        was_draft = bool(pr.draft)
        head_changed = bool(snap.head_sha and pr.head_sha and snap.head_sha != pr.head_sha)
        pr.title = snap.title or pr.title
        pr.body = snap.body or pr.body
        is_terminal = await apply_pr_terminal_state(
            session,
            pr=pr,
            snap=snap,
            repo_full_name=repo.full_name,
            lifecycle=container.lifecycle,
        )
        if not is_terminal:
            pr.state = "merged" if snap.merged else snap.state
            pr.draft = snap.draft
        if snap.base_sha:
            pr.base_sha = snap.base_sha
        if snap.head_sha:
            pr.head_sha = snap.head_sha
        if snap.merged or snap.state != "open" or snap.draft:
            pr.auto_review_eligible_reason = None
        elif head_changed:
            pr.auto_review_eligible_reason = "auto_new_commit"
        elif was_draft and not snap.draft:
            pr.auto_review_eligible_reason = "auto_ready_for_review"
        if snap.head_repo_full_name:
            pr.head_repo_full_name = snap.head_repo_full_name
        pr.maintainer_can_modify = snap.maintainer_can_modify
        if snap.additions or snap.deletions or snap.changed_files:
            pr.additions = snap.additions
            pr.deletions = snap.deletions
            pr.changed_files = snap.changed_files
        if snap.mergeable is not None:
            pr.has_conflict = snap.mergeable is False or snap.mergeable_state == "dirty"
        merged_ci = preserve_fresh_diagnosis(
            ci_summary, pr.ci_summary_json, head_sha=snap.head_sha or pr.head_sha
        )
        pr.ci_status = str(merged_ci.get("overall") or pr.ci_status)
        pr.ci_summary_json = merged_ci
        pr.timeline_json = timeline_data
        pr.labels_json = snap.labels or pr.labels_json
        if raw_diff:
            pr.raw_diff_cache = raw_diff
        pr.github_updated_at = snap.updated_at
        await session.flush()
    except Exception as exc:
        logger.debug("Live GitHub single-PR refresh skipped for %s#%d: %s", repo.full_name, pr.pr_number, exc)

    return await get_pull_request_detail(
        pr_id=pr.id, user=user, container=container, session=session
    )


@router.post("/{pr_id}/ci/approve")
async def approve_pull_request_ci_workflows(
    pr_id: str,
    user: Annotated[User, Depends(require_interactive_human_session)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Approve `action_required` GitHub Actions workflow runs for a first-time contributor PR using the logged-in Committer/PMC's OWN GitHub account."""
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")

    user_perm = await resolve_user_own_github_repo_permission(user, repo, container, session)
    if user_perm not in GITHUB_WRITE_PERMISSIONS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"当前 GitHub 账号 @{user.github_login} 对 {repo.full_name} 的权限为 `{user_perm}`，"
                "仅具备仓库写权限的 Committer / PMC 可审批运行首次贡献者的 GitHub Actions 工作流。"
            ),
        )

    own_token = await get_user_own_decrypted_github_token(
        user, container, session, prefer_pat=True
    )
    if not own_token or own_token.startswith("gho_demo_"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="需要通过 GitHub OAuth 登录本人账号才能在平台内直接审批运行工作流。",
        )

    if not pr.head_sha:
        raise HTTPException(status_code=400, detail="当前 PR 缺少 head_sha，请稍后重试。")

    result = await approve_pr_workflow_runs(
        repo.owner,
        repo.name,
        pr.head_sha,
        access_token=own_token,
    )

    if result["approved_count"] == 0 and result["failed"]:
        first_err = result["failed"][0]
        err_msg = str(first_err.get("message") or "")
        if "OAuth App access restrictions" in err_msg:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"`{repo.owner}` 组织开启了 GitHub OAuth App 写权限限制。请在左下角个人菜单绑定你本人的 "
                    "GitHub Classic PAT（ghp_ 开头，勾选 public_repo + workflow）后重试即可在平台内一键审批。"
                ),
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"GitHub 拒绝了工作流审批（HTTP {first_err.get('status_code')}）：{err_msg}。"
                "请确认你的 Classic PAT 已勾选 workflow 与 public_repo 权限。"
            ),
        )

    # Immediately refresh CI state after approving runs so UI transitions to pending/running right away
    try:
        snap, ci_summary, timeline_data, _ = await fetch_pull_request_full_context(
            repo.owner,
            repo.name,
            pr.pr_number,
            access_token=own_token,
            include_diff=False,
            request_timeout=12.0,
        )
        pr.ci_status = str(ci_summary.get("overall") or "pending")
        pr.ci_summary_json = ci_summary
        pr.timeline_json = timeline_data
        if snap.head_sha:
            pr.head_sha = snap.head_sha
        await session.flush()
    except Exception as exc:
        logger.debug("Post-approve CI refresh skipped for %s#%d: %s", repo.full_name, pr.pr_number, exc)

    detail = await get_pull_request_detail(
        pr_id=pr.id, user=user, container=container, session=session
    )
    return {
        "ok": True,
        "acted_as_github_login": user.github_login,
        **result,
        **detail,
    }


@router.post("/{pr_id}/ci/diagnose")
async def trigger_ci_diagnosis_for_pr(
    pr_id: str,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Force re-run persisted AI CI failure diagnosis for a PR."""
    enforce_llm_rate_limit(
        request,
        user_id=user.id,
        tier="interactive",
        endpoint="pr_ci_diagnose",
        limit_rpm=container.settings.llm_interactive_rpm,
    )
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权操作他人 PR。")

    own_token = await get_user_own_decrypted_github_token(user, container, session)
    diag = await diagnose_pr_ci_and_persist(
        db=container.db,
        settings=container.settings,
        cipher=container.cipher,
        pack_registry=container.pack_registry,
        pr_id=pr.id,
        access_token=own_token,
        force=True,
    )
    return {"ok": True, "ai_diagnosis": diag}


@router.post("/{pr_id}/conflicts/resolve")
async def generate_pr_conflict_resolution_draft(
    pr_id: str,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Generate an intent-preserving AI merge-conflict resolution DRAFT for human preview (NEVER auto-pushes to GitHub)."""
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权操作他人 PR。")
    if pr.state != "open":
        raise HTTPException(status_code=400, detail="仅开放中的 PR 可生成冲突消解草案。")

    t_setting = (
        await session.execute(select(TenantSetting).where(TenantSetting.user_id == repo.tenant_id))
    ).scalar_one_or_none()
    custom_key = (
        container.cipher.decrypt(t_setting.encrypted_sub2api_key, associated_data=repo.tenant_id)
        if t_setting and t_setting.encrypted_sub2api_key
        else None
    )

    user_token = await get_user_own_decrypted_forge_token(
        user, repo, container, session, prefer_pat=True
    )
    web_base = resolve_repo_web_base(
        repo, default_github_api_base=container.settings.forge_api_base_url
    )
    try:
        draft_res = await generate_semantic_conflict_draft(
            settings=container.settings,
            git_manager=container.git_manager,
            repo_full_name=repo.full_name,
            repo_url=repo.clone_url or f"{web_base}/{repo.full_name}.git",
            pr_number=pr.pr_number,
            pr_title=pr.title,
            pr_body=pr.body or "",
            base_branch=pr.base_branch or repo.default_branch,
            tenant_sub2api_url=t_setting.sub2api_base_url if t_setting else None,
            tenant_sub2api_key=custom_key,
            model_overrides=t_setting.model_overrides_json if t_setting else None,
            access_token=user_token,
            ca_bundle=container.settings.forge_ca_bundle or None,
            sandbox_mode=repo.sandbox_mode or "auto",
            sandbox_image_override=repo.sandbox_image_override,
            forge_type=repo.forge_type or "github",
        )
    except Exception as exc:
        logger.exception("Conflict draft generation failed for %s#%d", repo.full_name, pr.pr_number)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"AI 冲突消解草案生成失败：{exc}",
        ) from exc

    if draft_res.verification_status == "NO_CONFLICT":
        pr.has_conflict = False
        await session.flush()
        return {
            "ok": True,
            "no_conflict": True,
            "message": draft_res.resolution_guide_markdown,
            "conflict": None,
        }

    # Attach to latest review run if one exists (nullable otherwise)
    latest_run = (
        await session.execute(
            select(ReviewRun)
            .where(ReviewRun.repository_id == repo.id, ReviewRun.pr_number == pr.pr_number)
            .order_by(ReviewRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    # Replace any previous unpushed & unpublished drafts for this PR so UI stays clean
    old_drafts = list(
        (
            await session.execute(
                select(ConflictResolution).where(
                    ConflictResolution.repository_id == repo.id,
                    ConflictResolution.pr_number == pr.pr_number,
                    ConflictResolution.published_at.is_(None),
                    ConflictResolution.pushed_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for old in old_drafts:
        await session.delete(old)

    row = ConflictResolution(
        review_run_id=latest_run.id if latest_run else None,
        repository_id=repo.id,
        workspace_id=latest_run.workspace_id if latest_run else None,
        tenant_id=repo.tenant_id,
        pr_number=pr.pr_number,
        base_sha=draft_res.base_sha,
        head_sha=draft_res.head_sha,
        conflicted_files_json=draft_res.conflicted_files,
        git_apply_patch=draft_res.git_apply_patch,
        resolution_guide_markdown=draft_res.resolution_guide_markdown,
        verification_status=draft_res.verification_status,
        verification_log=draft_res.verification_log,
    )
    session.add(row)
    await session.flush()

    return {
        "ok": True,
        "no_conflict": False,
        "conflict": _serialize_conflict_item(
            row, repo_full_name=repo.full_name, base_branch=pr.base_branch
        ),
    }


@router.post("/{pr_id}/digest")
async def regenerate_pr_semantic_digest(
    pr_id: str,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Force refresh the internal-only AI semantic digest (intent + semantic changes) for a PR."""
    enforce_llm_rate_limit(
        request,
        user_id=user.id,
        tier="interactive",
        endpoint="pr_digest",
        limit_rpm=container.settings.llm_interactive_rpm,
    )
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权操作他人 PR。")

    latest_run = (
        await session.execute(
            select(ReviewRun)
            .where(ReviewRun.repository_id == repo.id, ReviewRun.pr_number == pr.pr_number)
            .order_by(ReviewRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    digest = await generate_pr_digest_and_persist(
        db=container.db,
        settings=container.settings,
        cipher=container.cipher,
        pr_id=pr.id,
        run_id=latest_run.id if latest_run else None,
        force=True,
        digest_language=user.ui_language or "zh-CN",
    )
    return {"ok": True, "pr_digest": digest}


@router.post("/{pr_id}/conflicts/{conflict_id}/push-branch")
async def push_pr_conflict_draft_to_branch(
    pr_id: str,
    conflict_id: str,
    user: Annotated[User, Depends(require_interactive_human_session)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Human-confirmed push of a reviewed conflict-resolution draft commit directly to the PR head branch using user's OWN Classic PAT.

    Protected by permission-priority arbitration + PostgreSQL row lock so concurrent pushes never collide.
    """
    pr_preview = await session.get(PullRequestRecord, pr_id)
    if pr_preview is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr_preview.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")

    user_perm = await resolve_user_own_github_repo_permission(user, repo, container, session)
    is_author = pr_preview.author_login.strip().lower() == user.github_login.strip().lower()
    if not is_author and not (user_perm in GITHUB_WRITE_PERMISSIONS and pr_preview.maintainer_can_modify):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"当前账号 @{user.github_login} 无权推送至该 PR 分支（仓库权限 `{user_perm}`，"
                f"允许维护者修改=`{pr_preview.maintainer_can_modify}`）。你可以改为「发布补丁评论」供 PR 作者本地应用。"
            ),
        )

    own_token = await get_user_own_decrypted_forge_token(
        user, repo, container, session, prefer_pat=True
    )
    if not own_token or own_token.startswith("gho_demo_"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="请先在左下角个人菜单绑定你本人的 Forge PAT 后再推送至 PR 分支。",
        )

    async with PUBLISH_ARBITER.hold(
        f"conflict-push:{conflict_id}",
        github_repo_perm=user_perm,
        platform_role=user.role,
    ):
        conflict = (
            await session.execute(
                select(ConflictResolution)
                .where(ConflictResolution.id == conflict_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        pr = (
            await session.execute(
                select(PullRequestRecord)
                .where(PullRequestRecord.id == pr_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if conflict is None or pr is None or conflict.pr_number != pr.pr_number:
            raise HTTPException(status_code=404, detail="冲突消解草案不存在。")
        if conflict.pushed_at is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"该冲突消解草案已由 @{conflict.pushed_by_login or user.github_login} 推送至 PR 分支（{conflict.pushed_commit_sha or ''}），请勿重复提交。",
            )

        web_base = resolve_repo_web_base(
            repo, default_github_api_base=container.settings.forge_api_base_url
        )
        try:
            new_sha = await push_conflict_draft_to_pr_branch(
                git_manager=container.git_manager,
                base_repo_full_name=repo.full_name,
                base_repo_url=repo.clone_url or f"{web_base}/{repo.full_name}.git",
                head_repo_full_name=pr.head_repo_full_name,
                head_branch=pr.head_branch,
                base_branch=pr.base_branch or repo.default_branch,
                pr_number=pr.pr_number,
                base_sha=conflict.base_sha or "",
                head_sha=conflict.head_sha or "",
                conflicted_files=conflict.conflicted_files_json or [],
                git_apply_patch=conflict.git_apply_patch,
                actor_github_login=user.github_login,
                actor_access_token=own_token,
                forge_api_base_url=repo.forge_api_base_url or container.settings.forge_api_base_url,
                ca_bundle=container.settings.forge_ca_bundle or None,
                forge_type=repo.forge_type or "github",
            )
        except Exception as exc:
            msg = str(exc)
            if "OAuth App access restrictions" in msg or "403" in msg or "Permission" in msg:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"GitHub 拒绝推送：{msg}（请确认已绑定包含 public_repo 权限的本人 Classic PAT）",
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=msg,
            ) from exc

        now = datetime.now(UTC)
        conflict.pushed_commit_sha = new_sha
        conflict.pushed_by_login = user.github_login
        conflict.pushed_at = now
        conflict.verification_status = "PUSHED_TO_BRANCH"
        pr.head_sha = new_sha
        pr.has_conflict = False
        pr.raw_diff_cache = ""
        await session.commit()

        return {
            "ok": True,
            "acted_as_github_login": user.github_login,
            "pushed_commit_sha": new_sha,
            "target_branch": f"{pr.head_repo_full_name}:{pr.head_branch}",
            "conflict": _serialize_conflict_item(
                conflict, repo_full_name=repo.full_name, base_branch=pr.base_branch
            ),
        }


@router.delete("/{pr_id}/conflicts/{conflict_id}")
async def discard_pr_conflict_draft(
    pr_id: str,
    conflict_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Discard an unsubmitted conflict-resolution draft."""
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权删除他人 PR 的草案。")
    conflict = await session.get(ConflictResolution, conflict_id)
    if conflict is None or conflict.pr_number != pr.pr_number:
        raise HTTPException(status_code=404, detail="草案不存在。")
    if conflict.pushed_at or conflict.published_at:
        raise HTTPException(status_code=400, detail="已提交到 GitHub 的记录不可删除。")
    await session.delete(conflict)
    await session.flush()
    return {"ok": True}


def _resolve_ask_language(question: str, requested: str | None) -> str:
    if requested in ("zh", "en"):
        return requested
    if any("\u4e00" <= ch <= "\u9fff" for ch in question):
        return "zh"
    return "en"


def _build_grounded_specialist_answer(
    *,
    question: str,
    pr: PullRequestRecord,
    repo: Repository,
    findings: list[ReviewFinding],
    conflicts: list[ConflictResolution],
    pack_skills: list[Any],
    ci_summary: dict[str, Any] | None = None,
    timeline: dict[str, Any] | None = None,
    response_language: str | None = None,
    context_finding_ids: list[str] | None = None,
    context_files: list[str] | None = None,
    context_ci_checks: list[str] | None = None,
) -> str:
    lang = _resolve_ask_language(question, response_language)
    is_en = lang == "en"
    q_lower = question.lower()
    diff_files = parse_unified_diff(pr.raw_diff_cache or "")
    file_names = [df.path for df in diff_files]
    ci_data = ci_summary or (pr.ci_summary_json or {})
    tl_data = timeline or (pr.timeline_json or {})
    ctx_finding_set = set(context_finding_ids or [])
    ctx_file_set = set(context_files or [])
    ctx_ci_set = set(context_ci_checks or [])

    prioritized_findings = (
        [f for f in findings if f.id in ctx_finding_set]
        + [f for f in findings if f.id not in ctx_finding_set]
        if ctx_finding_set
        else list(findings)
    )
    if ctx_file_set:
        prioritized_findings = [
            f for f in prioritized_findings if f.file_path in ctx_file_set
        ] + [f for f in prioritized_findings if f.file_path not in ctx_file_set]

    matched_skills = [
        s
        for s in pack_skills
        if any(tok in q_lower for tok in s.name.lower().split("-"))
        or any(
            any(fn.startswith(trig.rstrip("*")) for trig in s.path_triggers)
            for fn in (list(ctx_file_set) or file_names)
        )
    ] or list(pack_skills[:2])

    head_short = (pr.head_sha or "")[:7]
    if is_en:
        lines: list[str] = [
            f"Grounded review analysis for **{repo.full_name}#{pr.pr_number}** (`{pr.head_branch} → {pr.base_branch}`, HEAD `{head_short}`):"
        ]
    else:
        lines = [
            f"针对 **{repo.full_name}#{pr.pr_number}**（分支 `{pr.head_branch} → {pr.base_branch}`，当前 HEAD `{head_short}`）的代码与 CI 诊断分析：",
        ]

    if ctx_file_set:
        focused_str = ", ".join(f"`{fp}`" for fp in sorted(ctx_file_set))
        lines.append(
            f"\n**Focused files**: {focused_str}"
            if is_en
            else f"\n**聚焦文件**：{focused_str}"
        )

    failing_ci = list(ci_data.get("failing") or [])
    if ctx_ci_set:
        failing_ci = [fc for fc in failing_ci if fc.get("name") in ctx_ci_set] + [
            fc for fc in failing_ci if fc.get("name") not in ctx_ci_set
        ]
    if failing_ci and (
        ctx_ci_set
        or "ci" in q_lower
        or "失败" in q_lower
        or "check" in q_lower
        or "lint" in q_lower
        or "license" in q_lower
        or "test" in q_lower
        or not prioritized_findings
    ):
        lines.append(
            f"\n### Failing CI Checks ({len(failing_ci)})"
            if is_en
            else f"\n### CI 失败项分析（共 {len(failing_ci)} 项失败）"
        )
        for fc in failing_ci[:6]:
            name = fc.get("name", "unknown")
            concl = fc.get("conclusion", "FAILURE")
            title = fc.get("title") or ""
            summary = (fc.get("summary") or "")[:360]
            sep = ": " if is_en else "："
            lines.append(f"- **`{name}`** (`{concl}`){f'{sep}{title}' if title else ''}")
            if summary:
                lines.append(
                    f"  - Summary: {summary}" if is_en else f"  - 诊断摘要：{summary}"
                )
            name_low = name.lower()
            if "license" in name_low or "header" in name_low:
                lines.append(
                    "  - Suggested fix: ensure new files include the required license header."
                    if is_en
                    else "  - 修复建议：请确认所有新增文件顶部包含规范要求的 License Header。"
                )
            elif "lint" in name_low or "golangci" in name_low:
                lines.append(
                    "  - Suggested fix: run repository linters/formatters locally and verify toolchain version compatibility."
                    if is_en
                    else "  - 修复建议：请在本地运行仓库 Linter 与格式化检查，并核对目标工具链版本兼容性。"
                )
            elif "test" in name_low or "unit" in name_low or "integration" in name_low or "build" in name_low:
                lines.append(
                    "  - Suggested fix: reproduce the failing build/test target locally against the modified files and verify race/error handling."
                    if is_en
                    else "  - 修复建议：请结合本次改动文件在本地复现失败的构建/测试目标，重点排查编译依赖、并发竞争或错误包装断言。"
                )

    unresolved_threads = [
        t for t in (tl_data.get("review_threads") or []) if not t.get("is_resolved")
    ]
    if unresolved_threads and (
        "评论" in q_lower or "review" in q_lower or "thread" in q_lower or "时间线" in q_lower or "解决" in q_lower
    ):
        lines.append(
            f"\n### Unresolved Review Threads ({len(unresolved_threads)})"
            if is_en
            else f"\n### 未解决的行内 Review 讨论（{len(unresolved_threads)} 条）"
        )
        for th in unresolved_threads[:5]:
            first = (th.get("comments") or [{}])[0]
            lines.append(
                f"- `{th.get('path')}:L{th.get('line') or '?'}` (@{first.get('author', 'reviewer')}): {(first.get('body') or '')[:140]}"
            )

    if prioritized_findings:
        open_items = [
            f
            for f in prioritized_findings
            if (f.resolution_status or FindingResolutionStatus.OPEN.value)
            == FindingResolutionStatus.OPEN.value
        ]
        lines.append(
            f"\n### Review Findings ({len(prioritized_findings)} total, {len(open_items)} open)"
            if is_en
            else f"\n### 当前检出问题状态（共 {len(prioritized_findings)} 项，待处理 {len(open_items)} 项）"
        )
        for f in prioritized_findings:
            loc = (
                f"`{f.file_path}:L{f.line_start}`"
                if f.file_path and f.line_start
                else ("PR-wide" if is_en else "PR 全局规范")
            )
            status_tag = f.resolution_status or "OPEN"
            sep = ": " if is_en else "："
            lines.append(
                f"- **[{f.severity}] `{f.rule_id}`** ({loc}, `{status_tag}`){sep}{f.title}"
            )
            if f.body_markdown and (f.id in ctx_finding_set or "explain" in q_lower or "root cause" in q_lower or "原因" in q_lower or "解释" in q_lower):
                lines.append(f"  - {f.body_markdown.strip()[:360]}")
            if f.suggested_code and (
                f.id in ctx_finding_set
                or "fix" in q_lower
                or "patch" in q_lower
                or "修复" in q_lower
                or "补丁" in q_lower
                or "怎么改" in q_lower
                or f.rule_id.lower() in q_lower
                or (f.file_path and f.file_path.split("/")[-1].lower() in q_lower)
            ):
                snippet = f.suggested_code.strip()
                if snippet.startswith("```"):
                    lines.append(f"\n{snippet}\n")
                else:
                    lines.append(f"\n```\n{snippet}\n```\n")
    elif not failing_ci:
        changed_str = (
            ", ".join(f"`{fn}`" for fn in file_names[:10])
            if file_names
            else ("no changed files" if is_en else "无变更文件")
        )
        lines.append(
            f"\n- **Review status**: no blocking findings detected yet. Changed files: {changed_str}."
            if is_en
            else f"\n- **静态规范与不变量状态**：当前版本暂未检出阻断问题，变更文件：{changed_str}。"
        )

    if conflicts and ("conflict" in q_lower or "冲突" in q_lower or "patch" in q_lower or pr.has_conflict):
        c = conflicts[0]
        c_files = ", ".join(f"`{cf}`" for cf in (c.conflicted_files_json or []))
        lines.append(
            f"\n### Merge Conflict Resolution\n- Conflicted files: {c_files} (verification: `{c.verification_status}`).\n- Switch to the **Checks & Activity** lens to inspect, copy, or post the verified patch."
            if is_en
            else f"\n### 主干冲突消解建议\n- 冲突文件：{c_files}（沙箱验证状态：`{c.verification_status}`）。\n- 可在「CI 与动态」视图直接复制或一键发布已通过 `git apply --check` 的标准补丁。"
        )

    if matched_skills:
        skill_tags = ", ".join(f"`{s.name}`" for s in matched_skills[:3])
        lines.append(
            f"\n### Active Skill Pack Context ({skill_tags})"
            if is_en
            else f"\n### 依据领域专家套件规范 ({skill_tags})"
        )
        for s in matched_skills[:2]:
            sep = ": " if is_en else "："
            lines.append(f"- **{s.name}**{sep}{s.description}")

    return "\n".join(lines)


@router.post("/{pr_id}/ask")
async def ask_deepagents_on_pull_request(
    pr_id: str,
    req: AskPullRequestQuestionPayload,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Ask DeepAgents a follow-up question or CI failure diagnosis grounded in PR diff, CI checks, timeline, and Seata-Go SKILL.md pack."""
    enforce_llm_rate_limit(
        request,
        user_id=user.id,
        tier="interactive",
        endpoint="pr_ask",
        limit_rpm=container.settings.llm_interactive_rpm,
    )
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权追问他人 PR。")

    runs = list(
        (
            await session.execute(
                select(ReviewRun)
                .where(
                    ReviewRun.repository_id == repo.id,
                    ReviewRun.pr_number == pr.pr_number,
                )
                .order_by(ReviewRun.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    target_run = (
        next((r for r in runs if r.id == req.run_id), runs[0] if runs else None)
        if req.run_id
        else (runs[0] if runs else None)
    )

    findings: list[ReviewFinding] = []
    conflicts: list[ConflictResolution] = []
    if target_run is not None:
        findings = list(
            (
                await session.execute(
                    select(ReviewFinding).where(ReviewFinding.review_run_id == target_run.id)
                )
            )
            .scalars()
            .all()
        )
        conflicts = list(
            (
                await session.execute(
                    select(ConflictResolution).where(
                        ConflictResolution.review_run_id == target_run.id
                    )
                )
            )
            .scalars()
            .all()
        )

    pack = container.pack_registry.resolve_for_repo(
        repo.full_name, preferred_pack_id=repo.pack_id
    )
    ci_data = (target_run.ci_summary_json if target_run and target_run.ci_summary_json else None) or (
        pr.ci_summary_json or {}
    )
    timeline_data = pr.timeline_json or {}

    question_text = req.question.strip()
    effective_lang = _resolve_ask_language(question_text, req.response_language)
    ctx_finding_ids = [fid for fid in (req.context_finding_ids or []) if fid]
    ctx_files = [fp for fp in (req.context_files or []) if fp]
    ctx_ci_checks = [cn for cn in (req.context_ci_checks or []) if cn]

    finding_by_id = {f.id: f for f in findings}
    context_labels: list[str] = []
    for fid in ctx_finding_ids:
        f_obj = finding_by_id.get(fid)
        if f_obj:
            base = (f_obj.file_path or "").split("/")[-1]
            loc = f"{base}:L{f_obj.line_start}" if base and f_obj.line_start else (base or f_obj.rule_id)
            context_labels.append(f"{f_obj.severity} · {loc}")
    for fp in ctx_files:
        context_labels.append(fp.split("/")[-1] or fp)
    for cn in ctx_ci_checks:
        context_labels.append(f"CI · {cn}")

    q_event: dict[str, Any] | None = None
    if target_run is not None:
        q_event = await container.event_bus.emit(
            session,
            review_run_id=target_run.id,
            tenant_id=repo.tenant_id,
            event_type="user_question",
            agent_name=f"@{user.github_login}",
            title=question_text,
            payload={
                "asked_by": user.github_login,
                "context_labels": context_labels,
                "response_language": effective_lang,
            },
        )

    # Invoke live sub2api LLM if configured, else grounded code & SKILL.md analyzer
    t_setting = (
        await session.execute(
            select(TenantSetting).where(TenantSetting.user_id == repo.tenant_id)
        )
    ).scalar_one_or_none()
    custom_key = (
        container.cipher.decrypt(
            t_setting.encrypted_sub2api_key, associated_data=repo.tenant_id
        )
        if t_setting and t_setting.encrypted_sub2api_key
        else None
    )
    has_live_key = bool(custom_key or container.settings.has_live_llm_key)

    answer_md = ""
    model_used = "deterministic-seata-pack"
    if has_live_key:
        try:
            router_factory = ModelRouterFactory.from_settings(
                container.settings,
                tenant_base_url=t_setting.sub2api_base_url if t_setting else None,
                tenant_api_key=custom_key,
                role_overrides=t_setting.model_overrides_json if t_setting else None,
            )
            llm = router_factory.build_model("chief_reviewer", temperature=0.1)
            model_used = router_factory.spec_for_role("chief_reviewer")
            findings_ctx = "\n".join(
                f"- [{f.severity}] {f.rule_id} ({f.file_path}:{f.line_start}): {f.title} | {f.body_markdown}"
                for f in findings
            )
            ci_lines: list[str] = []
            for fc in (ci_data.get("failing") or [])[:10]:
                ci_lines.append(
                    f"- [FAIL] {fc.get('name')} ({fc.get('conclusion')}): {fc.get('title') or ''} {str(fc.get('summary') or '')[:400]}"
                )
            for pc in (ci_data.get("pending") or [])[:5]:
                ci_lines.append(f"- [PENDING] {pc}")
            for okc in (ci_data.get("passed") or [])[:8]:
                ci_lines.append(f"- [PASS] {okc}")
            ci_ctx = "\n".join(ci_lines) or f"Overall: {ci_data.get('overall', pr.ci_status)}"

            tl_lines: list[str] = []
            for ev in (timeline_data.get("events") or [])[-12:]:
                tl_lines.append(
                    f"- [{ev.get('kind') or ev.get('type') or 'event'}] @{ev.get('author')} ({ev.get('created_at', '')[:16]}): {(ev.get('body') or ev.get('title') or '')[:180]}"
                )
            unresolved_cnt = sum(
                1 for t in (timeline_data.get("review_threads") or []) if not t.get("is_resolved")
            )
            tl_ctx = (
                f"Unresolved inline review threads: {unresolved_cnt}\n" + "\n".join(tl_lines)
                if tl_lines
                else "No recent timeline events."
            )

            diff_src = (target_run.raw_diff if target_run else "") or pr.raw_diff_cache or ""
            focused_blocks: list[str] = []
            if ctx_finding_ids:
                picked = [
                    f"- [{finding_by_id[fid].severity}] {finding_by_id[fid].rule_id} ({finding_by_id[fid].file_path}:L{finding_by_id[fid].line_start}): {finding_by_id[fid].title} | {finding_by_id[fid].body_markdown}"
                    for fid in ctx_finding_ids
                    if fid in finding_by_id
                ]
                if picked:
                    focused_blocks.append("Focused Findings:\n" + "\n".join(picked))
            if ctx_files:
                focused_blocks.append("Focused Files:\n" + "\n".join(f"- {fp}" for fp in ctx_files))
            if ctx_ci_checks:
                focused_blocks.append("Focused CI Checks:\n" + "\n".join(f"- {cn}" for cn in ctx_ci_checks))
            focused_ctx = ("\n\n".join(focused_blocks) + "\n\n") if focused_blocks else ""
            lang_instruction = (
                "Reply concisely in English Markdown with root-cause analysis and concrete file:line references and code adjustments."
                if effective_lang == "en"
                else "Reply concisely in Chinese Markdown with root-cause analysis and concrete file:line references and code adjustments."
            )
            prompt = (
                f"You are DeepReviewer, a principal code reviewer for {repo.full_name} (skill pack: {pack.manifest.name}).\n"
                f"Repository: {repo.full_name} PR #{pr.pr_number} ({pr.title})\n"
                f"{focused_ctx}"
                f"CI Status ({ci_data.get('overall', pr.ci_status)}):\n{ci_ctx}\n\n"
                f"PR Activity Timeline:\n{tl_ctx}\n\n"
                f"Findings:\n{findings_ctx or 'None'}\n\n"
                f"Diff:\n{diff_src[:12000]}\n\n"
                f"Reviewer @{user.github_login} asks: {question_text}\n"
                f"{lang_instruction}"
            )
            ai_msg = await llm.ainvoke(prompt)
            answer_md = (
                str(ai_msg.content)
                if isinstance(ai_msg.content, str)
                else str(ai_msg.content)
            ).strip()
        except Exception as exc:
            logger.warning("Live sub2api Q&A fallback to deterministic analyzer: %s", exc)

    if not answer_md:
        answer_md = _build_grounded_specialist_answer(
            question=question_text,
            pr=pr,
            repo=repo,
            findings=findings,
            conflicts=conflicts,
            pack_skills=pack.skills,
            ci_summary=ci_data,
            timeline=timeline_data,
            response_language=effective_lang,
            context_finding_ids=ctx_finding_ids,
            context_files=ctx_files,
            context_ci_checks=ctx_ci_checks,
        )

    r_event: dict[str, Any] | None = None
    if target_run is not None:
        r_event = await container.event_bus.emit(
            session,
            review_run_id=target_run.id,
            tenant_id=repo.tenant_id,
            event_type="agent_reply",
            agent_name="chief_reviewer",
            title=(
                f"Reply to @{user.github_login}"
                if effective_lang == "en"
                else f"回复 @{user.github_login} 的技术追问"
            ),
            payload={
                "answer_markdown": answer_md,
                "model": model_used,
                "response_language": effective_lang,
            },
        )
    await session.flush()

    return {
        "ok": True,
        "model": model_used,
        "answer_markdown": answer_md,
        "question_event": q_event,
        "reply_event": r_event,
    }


def _find_timeline_thread(
    timeline_json: dict[str, Any] | None, thread_id: str
) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    tl: dict[str, Any] = dict(timeline_json) if isinstance(timeline_json, dict) else {}
    raw_threads = tl.get("review_threads")
    threads: list[dict[str, Any]] = [
        dict(t) for t in (raw_threads if isinstance(raw_threads, list) else []) if isinstance(t, dict)
    ]
    for idx, th in enumerate(threads):
        if str(th.get("id") or "") == thread_id:
            return tl, threads, idx
    return tl, threads, -1


@router.post("/{pr_id}/threads/{thread_id}/reply")
async def reply_to_pr_review_thread(
    pr_id: str,
    thread_id: str,
    req: ReplyReviewThreadRequest,
    user: Annotated[User, Depends(require_interactive_human_session)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Post a reply to an inline GitHub PR review thread strictly under the logged-in user's own GitHub identity."""
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

    own_token = await get_user_own_decrypted_forge_token(user, repo, container, session)
    repo_api_base = resolve_repo_api_base(
        repo, default_github_api_base=container.settings.forge_api_base_url
    )
    is_live = bool(
        own_token
        and not own_token.startswith("gho_demo_")
        and is_live_forge_pr_url(
            pr.html_url, api_base_url=repo_api_base, forge_type=repo.forge_type
        )
    )
    now_iso = datetime.now(UTC).isoformat()

    if is_live and is_gitlab_repo(repo):
        try:
            async with GitLabForgeProvider(
                own_token or "",
                api_base_url=repo_api_base,
                ca_bundle=container.settings.forge_ca_bundle or None,
            ) as gl:
                comment = await gl.reply_to_discussion(
                    repo.owner, repo.name, pr.pr_number, thread_id, req.body
                )
            mode = f"gitlab_live_as_@{user.github_login}"
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to post GitLab discussion reply: {exc}",
            ) from exc
    elif is_live:
        try:
            comment = await reply_to_github_review_thread(
                thread_id,
                req.body,
                access_token=own_token or "",
                api_base=repo_api_base,
                ca_bundle=container.settings.forge_ca_bundle or None,
            )
            mode = f"github_live_as_@{user.github_login}"
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to post GitHub thread reply: {exc}",
            ) from exc
    else:
        comment = {
            "id": f"local-reply-{int(datetime.now(UTC).timestamp())}",
            "author": user.github_login,
            "body": req.body.strip(),
            "created_at": now_iso,
            "url": pr.html_url or "",
        }
        mode = f"local_simulated_as_@{user.github_login}"

    tl, threads, idx = _find_timeline_thread(pr.timeline_json, thread_id)
    if idx >= 0:
        comments = list(threads[idx].get("comments") or [])
        comments.append(comment)
        threads[idx]["comments"] = comments
        tl["review_threads"] = threads
        pr.timeline_json = tl
        await session.flush()

    return {
        "ok": True,
        "mode": mode,
        "acted_as_github_login": user.github_login,
        "comment": comment,
    }


@router.post("/{pr_id}/threads/{thread_id}/resolve")
async def resolve_pr_review_thread(
    pr_id: str,
    thread_id: str,
    req: ResolveReviewThreadRequest,
    user: Annotated[User, Depends(require_interactive_human_session)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Resolve or unresolve an inline GitHub PR review thread under the logged-in user's own GitHub identity."""
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

    own_token = await get_user_own_decrypted_forge_token(user, repo, container, session)
    repo_api_base = resolve_repo_api_base(
        repo, default_github_api_base=container.settings.forge_api_base_url
    )
    is_live = bool(
        own_token
        and not own_token.startswith("gho_demo_")
        and is_live_forge_pr_url(
            pr.html_url, api_base_url=repo_api_base, forge_type=repo.forge_type
        )
    )
    resolved_state = bool(req.resolved)
    if is_live and is_gitlab_repo(repo):
        try:
            async with GitLabForgeProvider(
                own_token or "",
                api_base_url=repo_api_base,
                ca_bundle=container.settings.forge_ca_bundle or None,
            ) as gl:
                gl_res = await gl.resolve_discussion(
                    repo.owner,
                    repo.name,
                    pr.pr_number,
                    thread_id,
                    resolved=resolved_state,
                )
            resolved_state = bool(gl_res.get("is_resolved", resolved_state))
            mode = f"gitlab_live_as_@{user.github_login}"
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to update GitLab discussion resolution: {exc}",
            ) from exc
    elif is_live:
        try:
            gh_res = await set_github_review_thread_resolved(
                thread_id,
                resolved=resolved_state,
                access_token=own_token or "",
                api_base=repo_api_base,
                ca_bundle=container.settings.forge_ca_bundle or None,
            )
            resolved_state = bool(gh_res.get("is_resolved", resolved_state))
            mode = f"github_live_as_@{user.github_login}"
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to update GitHub thread resolution: {exc}",
            ) from exc
    else:
        mode = f"local_simulated_as_@{user.github_login}"

    tl, threads, idx = _find_timeline_thread(pr.timeline_json, thread_id)
    if idx >= 0:
        threads[idx]["is_resolved"] = resolved_state
        tl["review_threads"] = threads
        tl["unresolved_threads_count"] = sum(
            1 for th in threads if not bool(th.get("is_resolved"))
        )
        pr.timeline_json = tl
        await session.flush()

    return {
        "ok": True,
        "mode": mode,
        "thread_id": thread_id,
        "is_resolved": resolved_state,
    }


@router.post("/{pr_id}/threads/{thread_id}/draft-reply")
async def draft_ai_reply_for_review_thread(
    pr_id: str,
    thread_id: str,
    req: DraftThreadReplyRequest,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Generate a code-grounded AI draft reply in the repository's configured review_language (NEVER auto-posted)."""
    enforce_llm_rate_limit(
        request,
        user_id=user.id,
        tier="interactive",
        endpoint="pr_draft_reply",
        limit_rpm=container.settings.llm_interactive_rpm,
    )
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

    _tl, threads, idx = _find_timeline_thread(pr.timeline_json, thread_id)
    thread = threads[idx] if idx >= 0 else {"path": "", "line": None, "comments": []}
    comments = list(thread.get("comments") or [])
    target_lang = resolve_review_language(
        repo_review_language=repo.review_language,
        pr_title=pr.title,
        pr_body=pr.body or "",
    )

    t_setting = (
        await session.execute(select(TenantSetting).where(TenantSetting.user_id == repo.tenant_id))
    ).scalar_one_or_none()
    custom_key = (
        container.cipher.decrypt(t_setting.encrypted_sub2api_key, associated_data=repo.tenant_id)
        if t_setting and t_setting.encrypted_sub2api_key
        else None
    )
    has_live_llm = bool(
        (custom_key or container.settings.sub2api_api_key).strip()
        or container.settings.llm_provider_preset == "ollama"
    )

    draft_text = ""
    model_used = "deterministic-drafter"
    if has_live_llm:
        try:
            router_factory = ModelRouterFactory.from_settings(
                container.settings,
                tenant_base_url=t_setting.sub2api_base_url if t_setting else None,
                tenant_api_key=custom_key,
                role_overrides=t_setting.model_overrides_json if t_setting else None,
            )
            llm = router_factory.build_model("static_auditor", temperature=0.2)
            model_used = router_factory.spec_for_role("static_auditor")
            thread_transcript = "\n".join(
                f"- @{c.get('author', 'user')}: {str(c.get('body') or '')[:800]}"
                for c in comments[-6:]
            )
            lang_hint = "Simplified Chinese" if target_lang == "zh" else "English"
            prompt = (
                f"You are drafting a concise, constructive GitHub PR review thread reply on behalf of @{user.github_login} "
                f"for `{repo.full_name}` PR #{pr.pr_number} ({pr.title}).\n"
                f"File: `{thread.get('path') or '(unknown)'}` Line: {thread.get('line') or 'N/A'}\n"
                f"Thread history:\n{thread_transcript or '(no comments)'}\n\n"
                f"{f'Extra guidance from @{user.github_login}: {req.instruction}' if req.instruction.strip() else ''}\n"
                f"Write ONLY the ready-to-edit reply body in {lang_hint} (2-5 concise sentences, concrete and respectful)."
            )
            ai_msg = await asyncio.wait_for(llm.ainvoke(prompt), timeout=30.0)
            draft_text = str(getattr(ai_msg, "content", ai_msg) or "").strip()
        except Exception as exc:
            logger.warning("AI thread draft reply fallback to template: %s", exc)

    if not draft_text:
        loc = f"`{thread.get('path')}:{thread.get('line')}`" if thread.get("path") else "this location"
        if target_lang == "zh":
            draft_text = (
                f"感谢反馈！关于 {loc} 的这处讨论，建议进一步确认边界条件与单元测试覆盖；"
                "确认无误后我们可以直接 Resolve 该线程。"
            )
        else:
            draft_text = (
                f"Thanks for the update on {loc}! Please double-check edge-case handling and add a quick unit test if applicable — "
                "once verified we can resolve this thread."
            )

    return {
        "ok": True,
        "language": target_lang,
        "model": model_used,
        "draft_markdown": draft_text,
    }
