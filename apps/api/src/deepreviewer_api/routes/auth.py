"""GitHub OAuth App login, per-user encrypted credential vault, 3-role RBAC bootstrap, and multi-persona community seed."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import urllib.parse
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from reviewer_core.forge import (
    GitLabForgeProvider,
    build_httpx_ssl_verify,
    derive_forge_oauth_urls,
    normalize_github_api_base,
    normalize_gitlab_api_base,
)
from reviewer_core.github_gateway import (
    GitHubGateway,
    NoMergeGuardTransport,
    check_user_github_repo_permission,
    exchange_github_oauth_code,
)
from reviewer_core.github_gateway.client import GITHUB_API_BASE
from reviewer_core.persistence import (
    ApiToken,
    ConflictResolution,
    FindingResolutionStatus,
    FindingStatus,
    GitHubCredential,
    MergeVerdict,
    PatrolReport,
    PullRequestRecord,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    TenantSetting,
    TraceEvent,
    User,
    UserRole,
    Workspace,
    WorkspaceStatus,
    record_audit_event,
)
from reviewer_core.security import (
    OAUTH_STATE_COOKIE_NAME,
    create_session_token,
    decode_and_verify_oauth_state_cookie,
    encode_oauth_state_cookie,
    extract_oidc_groups,
    fetch_oidc_discovery,
    generate_personal_api_token,
    generate_pkce_pair,
    resolve_sso_role,
    sanitize_api_token_scopes,
    synthesize_external_github_id,
    verify_oidc_id_token,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    get_container,
    get_current_user,
    get_db_session,
    get_optional_current_user,
    is_https_web_origin,
    require_interactive_human_session,
)
from deepreviewer_api.schemas.api import DevLoginRequest, UpdateUserPreferencesRequest

router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = logging.getLogger(__name__)


def _demo_diff_1299() -> str:
    return """diff --git a/pkg/datasource/sql/at_resource_manager.go b/pkg/datasource/sql/at_resource_manager.go
index 1111111..2222222 100644
--- a/pkg/datasource/sql/at_resource_manager.go
+++ b/pkg/datasource/sql/at_resource_manager.go
@@ -15,5 +15,6 @@ package sql
 import (
 \t"context"
 \t"fmt"
+\t"slices"
 \t"sync"
 )
@@ -158,6 +159,7 @@ func (a *ATSourceManager) BranchRollback(ctx context.Context, branchResource rm.
 \terr = undoLogMgr.Undo(ctx, branchResource)
 \tif err != nil {
 \t\tlog.Errorf("[stacktrace]Branch rollback failed. xid:[%s], branchID:[%d], err:[%v]", branchResource.Xid, branchResource.BranchId, err)
-\t\ttransErr, ok := err.(*serr.SeataError)
+\t\twrapped := fmt.Errorf("undo failed: %w", err)
+\t\ttransErr, ok := wrapped.(*serr.SeataError)
 \t\tif !ok {
 \t\t\treturn branch.BranchStatusPhaseoneFailed, err
diff --git a/changes/dev.md b/changes/dev.md
index 3333333..4444444 100644
--- a/changes/dev.md
+++ b/changes/dev.md
@@ -1,1 +1,2 @@
 ### bugfix:
+- [#1299] wrap undo error
"""


def _demo_diff_1302_tcc() -> str:
    return """diff --git a/pkg/rm/tcc/fence/fence_driver_conn.go b/pkg/rm/tcc/fence/fence_driver_conn.go
index 812a110..934c220 100644
--- a/pkg/rm/tcc/fence/fence_driver_conn.go
+++ b/pkg/rm/tcc/fence/fence_driver_conn.go
@@ -74,5 +74,6 @@ func (c *FenceTx) Commit() error {
 \tif err := c.insertTCCFenceLog(); err != nil {
 \t\treturn err
 \t}
-\treturn c.targetTx.Commit()
+\t// Commit local business transaction alongside TCC fence record
+\treturn c.targetTx.Commit()
 }
"""


def _demo_diff_1261_xa() -> str:
    return """diff --git a/pkg/datasource/sql/xa/postgres_xa_connection.go b/pkg/datasource/sql/xa/postgres_xa_connection.go
index 4412a10..7781b32 100644
--- a/pkg/datasource/sql/xa/postgres_xa_connection.go
+++ b/pkg/datasource/sql/xa/postgres_xa_connection.go
@@ -92,5 +92,7 @@ func (c *PostgresXAConnection) Commit(ctx context.Context, xid string, onePhase
 \t_, err := c.conn.ExecContext(ctx, fmt.Sprintf("COMMIT PREPARED '%s'", xid))
 \tif err != nil && isPgUndefinedObject42704(err) {
+\t\t// Idempotent redelivery: prepared transaction already committed
+\t\treturn nil
 \t}
 \treturn err
 }
"""


async def _ensure_persona_user(
    session: AsyncSession,
    container: AppContainer,
    *,
    github_login: str,
    name: str,
    default_role: str,
    default_repo_perm: str,
) -> User:
    gh_id = int(hashlib.sha256(github_login.encode()).hexdigest()[:10], 16)
    user = (
        await session.execute(select(User).where(User.github_login == github_login))
    ).scalar_one_or_none()
    if user is None:
        user = User(
            github_id=gh_id,
            github_login=github_login,
            name=name,
            email=f"{github_login}@users.noreply.github.com",
            avatar_url=f"https://avatars.githubusercontent.com/{github_login}",
            role=default_role,
            github_repo_permissions_json={"apache/incubator-seata-go": default_repo_perm},
        )
        session.add(user)
        await session.flush()
    elif not user.github_repo_permissions_json:
        user.role = default_role
        user.github_repo_permissions_json = {"apache/incubator-seata-go": default_repo_perm}

    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    if cred is None:
        # Strictly unique per-user demo credential encrypted with `associated_data=user.id`
        demo_token = f"gho_demo_{github_login}_{user.id[:8]}"
        session.add(
            GitHubCredential(
                user_id=user.id,
                encrypted_access_token=container.cipher.encrypt(
                    demo_token, associated_data=user.id
                ),
                scopes="public_repo,read:user,workflow",
            )
        )
    if (
        await session.execute(select(TenantSetting).where(TenantSetting.user_id == user.id))
    ).scalar_one_or_none() is None:
        session.add(
            TenantSetting(
                user_id=user.id,
                sub2api_base_url=container.settings.sub2api_base_url,
                default_patrol_cron=container.settings.default_patrol_cron,
            )
        )
    await session.flush()
    return user


async def _seed_community_ecosystem(
    session: AsyncSession, container: AppContainer
) -> User:
    """Idempotently seed the 3 community RBAC personas + shared `apache/incubator-seata-go` PR directory."""
    admin_user = await _ensure_persona_user(
        session,
        container,
        github_login="seata-admin",
        name="Seata-Go Platform Owner & PMC",
        default_role=UserRole.ADMIN.value,
        default_repo_perm="write",
    )
    maintainer_user = await _ensure_persona_user(
        session,
        container,
        github_login="seata-maintainer",
        name="Seata-Go Community Reviewer",
        default_role=UserRole.MAINTAINER.value,
        default_repo_perm="triage",
    )
    await _ensure_persona_user(
        session,
        container,
        github_login="contributor-ai",
        name="Community PR Contributor",
        default_role=UserRole.CONTRIBUTOR.value,
        default_repo_perm="read",
    )

    # Ensure shared community repository `apache/incubator-seata-go` (never touching isolated test tenant repos)
    from sqlalchemy import or_

    repo = (
        await session.execute(
            select(Repository)
            .where(
                Repository.full_name == "apache/incubator-seata-go",
                or_(
                    Repository.is_community_shared.is_(True),
                    Repository.tenant_id.in_([admin_user.id, maintainer_user.id]),
                ),
            )
            .order_by(Repository.is_community_shared.desc(), Repository.created_at.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if repo is None:
        pack = container.pack_registry.resolve_for_repo("apache/incubator-seata-go")
        repo = Repository(
            tenant_id=admin_user.id,
            owner="apache",
            name="incubator-seata-go",
            full_name="apache/incubator-seata-go",
            default_branch="master",
            pack_id=pack.pack_id,
            patrol_enabled=True,
            patrol_cron="0 9 * * *",
            is_community_shared=True,
            clone_url="https://github.com/apache/incubator-seata-go.git",
        )
        session.add(repo)
        await session.flush()
    else:
        repo.is_community_shared = True
        repo.tenant_id = admin_user.id
        await session.flush()

    # Upsert 4 realistic Pull Requests representing every real-world workflow state
    pr_specs: list[dict[str, Any]] = [
        {
            "pr_number": 1302,
            "title": "feat(tcc): optimize fence log batch cleanup transaction commit path",
            "body": (
                "Optimizes local TCC fence insertion commit path.\n\n"
                "```release-note\n"
                "type: optimize\n"
                "en: optimize TCC fence commit wrapper execution\n"
                "zh: 优化 TCC Fence 本地事务提交包装路径\n"
                "```"
            ),
            "author_login": "contributor-ai",
            "base_sha": "a3e093691f0c",
            "head_branch": "feat/tcc-fence-batch",
            "head_sha": "8b71d4e902c1",
            "additions": 18,
            "deletions": 4,
            "changed_files": 1,
            "has_conflict": False,
            "ci_status": "passing",
            "draft": False,
            "labels_json": ["tcc", "enhancement"],
            "raw_diff_cache": _demo_diff_1302_tcc(),
        },
        {
            "pr_number": 1299,
            "title": "fix(sql): wrap AT undo rollback error with context",
            "body": "Improves error context in AT branch rollback.",
            "author_login": "contributor-ai",
            "base_sha": "a3e093691f0c",
            "head_branch": "fix/at-undo-error-wrap",
            "head_sha": "f91d8c204ab3",
            "additions": 4,
            "deletions": 1,
            "changed_files": 2,
            "has_conflict": True,
            "ci_status": "failing",
            "draft": False,
            "labels_json": ["at-mode", "bugfix"],
            "raw_diff_cache": _demo_diff_1299(),
            "timeline_json": {
                "events": [
                    {
                        "kind": "commit",
                        "sha": "f91d8c2",
                        "author": "contributor-ai",
                        "title": "fix(sql): wrap AT undo rollback error with context",
                        "created_at": "2026-12-28T10:15:00Z",
                    },
                    {
                        "kind": "comment",
                        "id": "demo-comment-1299-1",
                        "author": "contributor-ai",
                        "body": "Wrapped the undo error for better stack visibility. Could maintainers double-check the `SeataError` check on line 162?",
                        "created_at": "2026-12-28T10:18:00Z",
                    },
                ],
                "review_threads": [
                    {
                        "id": "PRRT_demo_1299_1",
                        "path": "pkg/datasource/sql/at_resource_manager.go",
                        "line": 162,
                        "is_resolved": False,
                        "is_outdated": False,
                        "comments": [
                            {
                                "author": "seata-maintainer",
                                "body": "Wrapping `err` with `fmt.Errorf(\"... %w\", err)` breaks the bare type assertion `wrapped.(*serr.SeataError)`. Please switch to `errors.As(err, &transErr)` so dirty-write rollback errors are not swallowed.",
                                "created_at": "2026-12-28T10:30:00Z",
                            },
                            {
                                "author": "contributor-ai",
                                "body": "Good catch! Should we also add a unit test asserting `BranchStatusPhasetwoRollbackFailedUnretryable` on wrapped `SQLUndoDirtyError`?",
                                "created_at": "2026-12-28T10:42:00Z",
                            },
                        ],
                    }
                ],
                "counts": {
                    "commits": 1,
                    "reviews": 0,
                    "comments": 1,
                    "threads": 1,
                    "unresolved_threads": 1,
                },
            },
        },
        {
            "pr_number": 1261,
            "title": "feat(xa): handle PostgreSQL SQLSTATE 42704 idempotently in XA 2PC commit",
            "body": (
                "Handles duplicate TC commit delivery cleanly on PostgreSQL XA connections.\n\n"
                "```release-note\n"
                "type: bugfix\n"
                "en: handle PostgreSQL SQLSTATE 42704 idempotently during XA commit\n"
                "zh: 修复 PostgreSQL XA 二阶段重复提交返回 42704 时的幂等处理\n"
                "```"
            ),
            "author_login": "xa-dev",
            "base_sha": "a3e093691f0c",
            "head_branch": "fix/pg-xa-idempotent-42704",
            "head_sha": "d4029ab771e8",
            "additions": 12,
            "deletions": 0,
            "changed_files": 1,
            "has_conflict": False,
            "ci_status": "passing",
            "draft": False,
            "labels_json": ["xa-mode", "postgres"],
            "raw_diff_cache": _demo_diff_1261_xa(),
        },
        {
            "pr_number": 1258,
            "title": "[WIP] refactor(tcc): unify fence transaction context key propagation",
            "body": "Work-in-progress refactor of TCC fence context keys.",
            "author_login": "tcc-contributor",
            "base_sha": "a3e093691f0c",
            "head_branch": "refactor/tcc-ctx-key",
            "head_sha": "519c00e112a4",
            "additions": 31,
            "deletions": 19,
            "changed_files": 3,
            "has_conflict": False,
            "ci_status": "pending",
            "draft": True,
            "labels_json": ["WIP", "tcc"],
            "raw_diff_cache": _demo_diff_1302_tcc(),
        },
    ]

    # Check if an earlier ReviewRun for #1299 already exists so head_sha stays aligned on upgrade
    existing_1299 = (
        await session.execute(
            select(ReviewRun)
            .where(ReviewRun.repository_id == repo.id, ReviewRun.pr_number == 1299)
            .order_by(ReviewRun.created_at.desc())
        )
    ).scalars().first()
    if existing_1299 is not None and not existing_1299.head_sha:
        existing_1299.head_sha = "f91d8c204ab3"
    pr_1299_initial_sha = (
        existing_1299.head_sha if (existing_1299 and existing_1299.head_sha) else "f91d8c204ab3"
    )

    for spec in pr_specs:
        existing_pr = (
            await session.execute(
                select(PullRequestRecord).where(
                    PullRequestRecord.repository_id == repo.id,
                    PullRequestRecord.pr_number == spec["pr_number"],
                )
            )
        ).scalar_one_or_none()
        if existing_pr is None:
            head_sha_val = (
                pr_1299_initial_sha
                if int(spec["pr_number"]) == 1299
                else str(spec["head_sha"])
            )
            session.add(
                PullRequestRecord(
                    repository_id=repo.id,
                    pr_number=int(spec["pr_number"]),
                    title=str(spec["title"]),
                    body=str(spec["body"]),
                    author_login=str(spec["author_login"]),
                    author_avatar_url=f"https://avatars.githubusercontent.com/{spec['author_login']}",
                    state="open",
                    draft=bool(spec["draft"]),
                    html_url=f"https://github.com/apache/incubator-seata-go/pull/{spec['pr_number']}",
                    base_branch="master",
                    base_sha=str(spec["base_sha"]),
                    head_branch=str(spec["head_branch"]),
                    head_sha=head_sha_val,
                    additions=int(spec["additions"]),
                    deletions=int(spec["deletions"]),
                    changed_files=int(spec["changed_files"]),
                    has_conflict=bool(spec["has_conflict"]),
                    ci_status=str(spec["ci_status"]),
                    labels_json=list(spec["labels_json"]),
                    raw_diff_cache=str(spec["raw_diff_cache"]),
                    timeline_json=dict(spec["timeline_json"])
                    if "timeline_json" in spec
                    else {},
                )
            )
    await session.flush()

    now = datetime.now(UTC)

    # Seed completed ReviewRun for PR #1299 (3 OPEN P0 findings -> Re-Review & Merge locked!)
    if existing_1299 is None:
        ws_1299 = Workspace(
            tenant_id=admin_user.id,
            repository_id=repo.id,
            pr_number=1299,
            base_branch="master",
            base_sha="a3e093691f0c",
            head_sha="f91d8c204ab3",
            status=WorkspaceStatus.SUSPENDED.value,
            driver=container.runtime.driver_name,
            worktree_path=str(container.settings.workspace_root_dir / "ws-demo-1299" / "repo"),
            has_conflict=True,
            conflict_files_json=["pkg/datasource/sql/at_resource_manager.go"],
            suspended_at=now - timedelta(hours=3, minutes=15),
            expires_at=now + timedelta(hours=44, minutes=45),
            reactivation_count=1,
        )
        session.add(ws_1299)
        await session.flush()

        run_1299 = ReviewRun(
            tenant_id=admin_user.id,
            repository_id=repo.id,
            workspace_id=ws_1299.id,
            triggered_by_user_id=admin_user.id,
            triggered_by_login="seata-admin",
            pr_number=1299,
            pr_title="fix(sql): wrap AT undo rollback error with context",
            pr_author="contributor-ai",
            pr_body="Improves error context in AT branch rollback.",
            pr_url="https://github.com/apache/incubator-seata-go/pull/1299",
            base_branch="master",
            base_sha="a3e093691f0c",
            head_sha="f91d8c204ab3",
            trigger_source="manual",
            status=ReviewStatus.COMPLETED.value,
            merge_verdict=MergeVerdict.CONFLICT_OR_CI_BLOCKED.value,
            estimated_cost_usd=0.048,
            token_usage_json={
                "total_calls": 4,
                "input_tokens": 24500,
                "cached_input_tokens": 16200,
                "uncached_input_tokens": 8300,
                "output_tokens": 2150,
                "reasoning_tokens": 420,
                "total_tokens": 26650,
                "cache_hit_rate": 0.661,
                "estimated_cost_usd": 0.048,
            },
            scorecard_json={
                "distributed_tx_safety": 55,
                "concurrency_and_lang_compat": 55,
                "norms_and_compliance": 20,
                "test_and_e2e_coverage": 75,
                "ci_health": 65,
                "merge_conflict_readiness": 20,
            },
            summary_markdown=(
                "## Seata-Go Chief Reviewer Report — PR #1299\n\n"
                "1. **P0 分布式事务不变量缺陷**: 使用 `fmt.Errorf(\"%w\")` 包装 `undoLogMgr.Undo` 错误导致第 163 行裸类型断言 `wrapped.(*serr.SeataError)` 恒为 `false`，脏写 `SQLUndoDirtyError` 将错误返回 `BranchStatusPhaseoneFailed` 而非 `BranchStatusPhasetwoRollbackFailedUnretryable`。\n"
                "2. **P0 Go 1.20 编译越界**: 引入 Go 1.21 标准库 `slices`，导致 `go1.20.14` CI 构建失败。\n"
                "3. **P0 ASF 变更日志禁令**: 修改了已冻结的 `changes/dev.md` 且缺失双语 `release-note` 代码块。\n"
            ),
            raw_diff=_demo_diff_1299(),
            ci_summary_json={
                "overall": "failing",
                "total": 5,
                "passed_count": 3,
                "pending_count": 0,
                "failing_count": 2,
                "passed": ["license-header", "go-vet", "codeql"],
                "pending": [],
                "failing": [
                    {"name": "build (go1.20.14)", "conclusion": "failure", "title": "package slices is not in GOROOT"},
                    {"name": "changelog-policy", "conclusion": "failure", "title": "changes/ modified & missing release-note"},
                ],
            },
            rubric_evaluations_json=[
                {
                    "iteration": 0,
                    "result": "satisfied",
                    "explanation": "All 3 P0 findings cite exact file:line evidence and verified conflict patch.",
                    "criteria": [
                        {"name": "精确 file:line 代码证据闭环", "passed": True},
                        {"name": "ASF 合规与 Go 1.20 边界校验", "passed": True},
                        {"name": "AT 二阶段回滚不变量推导准确", "passed": True},
                        {"name": "Agent 零自动合并安全约束", "passed": True},
                    ],
                    "unverified": False,
                }
            ],
            started_at=now - timedelta(hours=3, minutes=17),
            completed_at=now - timedelta(hours=3, minutes=15),
        )
        session.add(run_1299)
        await session.flush()

        session.add_all(
            [
                ReviewFinding(
                    review_run_id=run_1299.id,
                    tenant_id=admin_user.id,
                    rule_id="SEATA-TX-010",
                    severity="P0",
                    category="distributed_tx_invariant",
                    title="Wrapping `*serr.SeataError` breaks bare type assertion in `ATSourceManager.BranchRollback`",
                    body_markdown=(
                        "第 162 行使用 `fmt.Errorf(\"undo failed: %w\", err)` 包装错误后直接做裸类型断言 "
                        "`wrapped.(*serr.SeataError)`。由于 `%w` 返回 `*fmt.wrapError`，`ok` 恒为 `false`，导致脏写回滚错误码被吞没。"
                    ),
                    file_path="pkg/datasource/sql/at_resource_manager.go",
                    line_start=162,
                    line_end=163,
                    suggested_code="var transErr *serr.SeataError\nif !errors.As(err, &transErr) {\n\treturn branch.BranchStatusPhasetwoRollbackFailedRetryable, err\n}",
                    source_agent="tx-invariant-reviewer",
                    status=FindingStatus.PENDING.value,
                    resolution_status=FindingResolutionStatus.OPEN.value,
                ),
                ReviewFinding(
                    review_run_id=run_1299.id,
                    tenant_id=admin_user.id,
                    rule_id="SEATA-GO120-001",
                    severity="P0",
                    category="go120_compatibility",
                    title="Go 1.20 incompatibility: importing Go 1.21 stdlib package `slices`",
                    body_markdown="`go.mod` 锁定 `go 1.20` 且 CI 矩阵强制执行 `go1.20.14`，引入 `slices` 将导致构建直接失败。",
                    file_path="pkg/datasource/sql/at_resource_manager.go",
                    line_start=18,
                    line_end=18,
                    suggested_code="// 移除 slices 标准库并使用兼容 Go 1.20 的切片遍历辅助函数。",
                    source_agent="norms-and-static-auditor",
                    status=FindingStatus.PENDING.value,
                    resolution_status=FindingResolutionStatus.OPEN.value,
                ),
                ReviewFinding(
                    review_run_id=run_1299.id,
                    tenant_id=admin_user.id,
                    rule_id="SEATA-NORM-001",
                    severity="P0",
                    category="asf_compliance",
                    title="Forbidden edit under frozen `changes/dev.md` + missing bilingual `release-note`",
                    body_markdown="请回退对冻结目录 `changes/dev.md` 的修改，并在 PR 描述中补充双语 `release-note` 代码块。",
                    file_path="changes/dev.md",
                    line_start=2,
                    line_end=2,
                    suggested_code="```release-note\ntype: bugfix\nen: use errors.As when classifying AT branch rollback errors\nzh: 修复 AT 分支回滚错误类型断言未使用 errors.As 的问题\n```",
                    source_agent="norms-and-static-auditor",
                    status=FindingStatus.PENDING.value,
                    resolution_status=FindingResolutionStatus.OPEN.value,
                ),
            ]
        )

        session.add(
            ConflictResolution(
                review_run_id=run_1299.id,
                workspace_id=ws_1299.id,
                tenant_id=admin_user.id,
                pr_number=1299,
                base_sha="a3e093691f0c",
                head_sha="f91d8c204ab3",
                conflicted_files_json=["pkg/datasource/sql/at_resource_manager.go"],
                git_apply_patch=(
                    "diff --git a/pkg/datasource/sql/at_resource_manager.go b/pkg/datasource/sql/at_resource_manager.go\n"
                    "--- a/pkg/datasource/sql/at_resource_manager.go\n"
                    "+++ b/pkg/datasource/sql/at_resource_manager.go\n"
                    "@@ -159,6 +159,6 @@ func (a *ATSourceManager) BranchRollback(ctx context.Context, branchResource rm.\n"
                    " \tif err != nil {\n"
                    "-\t\ttransErr, ok := err.(*serr.SeataError)\n"
                    "-\t\tif !ok {\n"
                    "+\t\tvar transErr *serr.SeataError\n"
                    "+\t\tif !errors.As(err, &transErr) {\n"
                    " \t\t\treturn branch.BranchStatusPhasetwoRollbackFailedRetryable, err\n"
                    " \t\t}\n"
                ),
                resolution_guide_markdown=(
                    "1. 保留最新 `master` 分支来自 PR #1227 的 `undoLogMgr` 查找逻辑。\n"
                    "2. 将裸 `*serr.SeataError` 类型断言替换为 `errors.As(err, &transErr)`。\n"
                    "3. 移除 Go 1.21 `slices` 导入并回退 `changes/dev.md`。"
                ),
                verification_status="VERIFIED_PASS",
                verification_log="git apply --check passed\ngo1.20.14 build ./... passed\ngo test -race ./pkg/datasource/sql/... passed (20/20)",
            )
        )

        session.add_all(
            [
                TraceEvent(
                    review_run_id=run_1299.id,
                    tenant_id=admin_user.id,
                    event_type="stage",
                    agent_name="chief_reviewer",
                    title="Resolved Skill Pack `Apache Seata-Go Distributed Transaction Expert Pack` (8 skills)",
                    payload_json={"pack_id": "seata-go"},
                ),
                TraceEvent(
                    review_run_id=run_1299.id,
                    tenant_id=admin_user.id,
                    event_type="skill_loaded",
                    agent_name="tx-invariant-reviewer",
                    title="Loaded SKILL.md: `seata-at-sql-and-undo`, `seata-asf-ci-norms`, `ai-era-go-code-smells`",
                    payload_json={"skills": ["seata-at-sql-and-undo", "seata-asf-ci-norms"]},
                ),
                TraceEvent(
                    review_run_id=run_1299.id,
                    tenant_id=admin_user.id,
                    event_type="terminal_output",
                    agent_name="e2e-and-chaos-engineer",
                    title="Executed Go 1.20 build & Seata AT dirty-write rollback probe in isolated Pod sandbox",
                    payload_json={
                        "exit_code": 1,
                        "output": "pkg/datasource/sql/at_resource_manager.go:18:2: package slices is not in GOROOT (/usr/local/go1.20/src/slices)",
                    },
                ),
                TraceEvent(
                    review_run_id=run_1299.id,
                    tenant_id=admin_user.id,
                    event_type="rubric_eval",
                    agent_name="rubric_grader",
                    title="RubricMiddleware verified 4/4 criteria (satisfied)",
                    payload_json={"result": "satisfied", "iteration": 0},
                ),
                TraceEvent(
                    review_run_id=run_1299.id,
                    tenant_id=admin_user.id,
                    event_type="completed",
                    agent_name="chief_reviewer",
                    title="Review completed — Workspace suspended (0 CPU/RAM, 48h TTL active)",
                    payload_json={"merge_verdict": "CONFLICT_OR_CI_BLOCKED"},
                ),
            ]
        )

    # Seed completed clean ReviewRun for PR #1261 (`READY_TO_MERGE`)
    existing_1261 = (
        await session.execute(
            select(ReviewRun).where(
                ReviewRun.repository_id == repo.id, ReviewRun.pr_number == 1261
            )
        )
    ).scalars().first()
    if existing_1261 is None:
        ws_1261 = Workspace(
            tenant_id=admin_user.id,
            repository_id=repo.id,
            pr_number=1261,
            base_branch="master",
            base_sha="a3e093691f0c",
            head_sha="d4029ab771e8",
            status=WorkspaceStatus.SUSPENDED.value,
            driver=container.runtime.driver_name,
            worktree_path=str(container.settings.workspace_root_dir / "ws-demo-1261" / "repo"),
            has_conflict=False,
            conflict_files_json=[],
            suspended_at=now - timedelta(hours=1, minutes=10),
            expires_at=now + timedelta(hours=46, minutes=50),
            reactivation_count=0,
        )
        session.add(ws_1261)
        await session.flush()

        run_1261 = ReviewRun(
            tenant_id=admin_user.id,
            repository_id=repo.id,
            workspace_id=ws_1261.id,
            triggered_by_user_id=admin_user.id,
            triggered_by_login="seata-maintainer",
            pr_number=1261,
            pr_title="feat(xa): handle PostgreSQL SQLSTATE 42704 idempotently in XA 2PC commit",
            pr_author="xa-dev",
            pr_body="Handles duplicate TC commit delivery cleanly on PostgreSQL XA connections.",
            pr_url="https://github.com/apache/incubator-seata-go/pull/1261",
            base_branch="master",
            base_sha="a3e093691f0c",
            head_sha="d4029ab771e8",
            trigger_source="manual",
            status=ReviewStatus.COMPLETED.value,
            merge_verdict=MergeVerdict.READY_TO_MERGE.value,
            estimated_cost_usd=0.029,
            token_usage_json={
                "total_calls": 3,
                "input_tokens": 18200,
                "cached_input_tokens": 13400,
                "uncached_input_tokens": 4800,
                "output_tokens": 1480,
                "reasoning_tokens": 210,
                "total_tokens": 19680,
                "cache_hit_rate": 0.736,
                "estimated_cost_usd": 0.029,
            },
            scorecard_json={
                "distributed_tx_safety": 98,
                "concurrency_and_lang_compat": 100,
                "norms_and_compliance": 100,
                "test_and_e2e_coverage": 94,
                "ci_health": 100,
                "merge_conflict_readiness": 100,
            },
            summary_markdown=(
                "## Seata-Go Chief Reviewer Report — PR #1261\n\n"
                "- **XA 二阶段幂等不变量校验通过**: `COMMIT PREPARED` 捕获 PostgreSQL `SQLSTATE 42704` (undefined_object) 并幂等返回 `nil`，符合 TC 网络重发契约。\n"
                "- **Go 1.20 / ASF 合规 / 双语 `release-note` 全部通过**，可由具备 GitHub 仓库写权限的 Committer 以本人账号执行 Squash Merge。\n"
            ),
            raw_diff=_demo_diff_1261_xa(),
            ci_summary_json={
                "overall": "passing",
                "total": 5,
                "passed_count": 5,
                "pending_count": 0,
                "failing_count": 0,
                "passed": [
                    "build (go1.20.14)",
                    "unit-test (-race)",
                    "e2e-xa-postgres",
                    "license-header",
                    "changelog-policy",
                ],
                "pending": [],
                "failing": [],
            },
            rubric_evaluations_json=[
                {
                    "iteration": 0,
                    "result": "satisfied",
                    "explanation": "XA 2PC idempotency, Go 1.20 build, and ASF release-note verified.",
                    "criteria": [
                        {"name": "XA 二阶段网络重发幂等性验证", "passed": True},
                        {"name": "Go 1.20.14 编译与 -race 通过", "passed": True},
                        {"name": "双语 release-note 与 License 合规", "passed": True},
                    ],
                    "unverified": False,
                }
            ],
            started_at=now - timedelta(hours=1, minutes=12),
            completed_at=now - timedelta(hours=1, minutes=10),
        )
        session.add(run_1261)
        await session.flush()

        session.add_all(
            [
                TraceEvent(
                    review_run_id=run_1261.id,
                    tenant_id=admin_user.id,
                    event_type="skill_loaded",
                    agent_name="tx-invariant-reviewer",
                    title="Loaded SKILL.md: `seata-xa-conn-lifecycle`, `seata-asf-ci-norms`",
                    payload_json={"skills": ["seata-xa-conn-lifecycle"]},
                ),
                TraceEvent(
                    review_run_id=run_1261.id,
                    tenant_id=admin_user.id,
                    event_type="completed",
                    agent_name="chief_reviewer",
                    title="All invariants & CI gates green — Verdict: READY_TO_MERGE",
                    payload_json={"merge_verdict": "READY_TO_MERGE"},
                ),
            ]
        )

    existing_patrol = (
        await session.execute(
            select(PatrolReport).where(PatrolReport.repository_id == repo.id).limit(1)
        )
    ).scalar_one_or_none()
    if existing_patrol is None:
        session.add(
            PatrolReport(
                tenant_id=admin_user.id,
                repository_id=repo.id,
                patrol_date=now.strftime("%Y-%m-%d"),
                total_open_prs=4,
                conflicted_prs_count=1,
                ci_failing_prs_count=1,
                missing_release_note_count=2,
                summary_markdown="## 每日全仓 PR 巡检摘要 — `apache/incubator-seata-go`\n共扫描 4 个 Open PR：1 个存在主干合并冲突与 CI 红灯（#1299），1 个已通过全部审查可合入（#1261），2 个待首次审查（#1302、#1258）。",
                items_json=[
                    {
                        "pr_number": 1302,
                        "title": "feat(tcc): optimize fence log batch cleanup transaction commit path",
                        "author": "contributor-ai",
                        "has_conflict": False,
                        "ci_status": "passing",
                        "failing_checks": [],
                        "missing_release_note": False,
                        "wip_blocked": False,
                        "risk_flags": [],
                    },
                    {
                        "pr_number": 1299,
                        "title": "fix(sql): wrap AT undo rollback error with context",
                        "author": "contributor-ai",
                        "has_conflict": True,
                        "ci_status": "failing",
                        "failing_checks": ["build (go1.20.14)", "changelog-policy"],
                        "missing_release_note": True,
                        "wip_blocked": False,
                        "risk_flags": ["MERGE_CONFLICT", "CI_FAILING", "MISSING_RELEASE_NOTE"],
                    },
                    {
                        "pr_number": 1261,
                        "title": "feat(xa): handle PostgreSQL SQLSTATE 42704 idempotently in XA 2PC commit",
                        "author": "xa-dev",
                        "has_conflict": False,
                        "ci_status": "passing",
                        "failing_checks": [],
                        "missing_release_note": False,
                        "wip_blocked": False,
                        "risk_flags": [],
                    },
                    {
                        "pr_number": 1258,
                        "title": "[WIP] refactor(tcc): unify fence transaction context key propagation",
                        "author": "tcc-contributor",
                        "has_conflict": False,
                        "ci_status": "pending",
                        "failing_checks": [],
                        "missing_release_note": True,
                        "wip_blocked": True,
                        "risk_flags": ["MISSING_RELEASE_NOTE", "WIP_BLOCKED"],
                    },
                ],
            )
        )

    await session.flush()
    return admin_user


def _serialize_user_profile(user: User, cred: GitHubCredential | None) -> dict[str, Any]:
    return {
        "id": user.id,
        "github_id": user.github_id,
        "github_login": user.github_login,
        "name": user.name,
        "email": user.email,
        "avatar_url": user.avatar_url,
        "role": user.role,
        "role_override": user.role_override,
        "ui_language": user.ui_language or "auto",
        "is_local_solo_owner": bool(user.is_local_solo_owner),
        "github_connected": cred is not None,
        "github_scopes": cred.scopes if cred else "",
        "has_personal_pat": bool(cred and cred.encrypted_pat_token),
        "personal_pat_scopes": cred.pat_scopes if cred else "",
        "has_gitlab_pat": bool(cred and cred.encrypted_gitlab_pat_token),
        "gitlab_base_url": cred.gitlab_base_url if cred else None,
        "gitlab_username": cred.gitlab_username if cred else None,
        "auth_provider": getattr(user, "auth_provider", "github") or "github",
        "rate_limit_remaining": cred.rate_limit_remaining if cred else 0,
        "github_repo_permissions": user.github_repo_permissions_json or {},
        "can_manage_platform": user.role == UserRole.ADMIN.value,
        "can_review_all_prs": user.role in {UserRole.ADMIN.value, UserRole.MAINTAINER.value},
        "merge_permission": "SELF_GITHUB_PERMISSION_GATED",
    }


@router.get("/config")
async def get_auth_config(
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Return live authentication configuration (OAuth status and DB-backed dev accounts when enabled)."""
    cfg = container.settings
    dev_accounts: list[dict[str, Any]] = []
    if cfg.enable_dev_auth:
        existing_users = list(
            (await session.execute(select(User).order_by(User.created_at.asc()))).scalars().all()
        )
        if not existing_users:
            await _seed_community_ecosystem(session, container)
            existing_users = list(
                (
                    await session.execute(select(User).order_by(User.created_at.asc()))
                ).scalars().all()
            )
        for u in existing_users:
            dev_accounts.append(
                {
                    "github_login": u.github_login,
                    "name": u.name or u.github_login,
                    "role": u.role,
                    "github_repo_permissions": u.github_repo_permissions_json or {},
                }
            )
    return {
        "github_oauth_enabled": bool(cfg.github_oauth_client_id),
        "gitlab_oauth_enabled": cfg.gitlab_oauth_enabled,
        "gitlab_oauth_base_url": cfg.gitlab_oauth_base_url.rstrip("/"),
        "oidc_enabled": cfg.oidc_enabled,
        "oidc_display_name": cfg.oidc_display_name or "Enterprise SSO (OIDC)",
        "enable_dev_auth": bool(cfg.enable_dev_auth),
        "dev_accounts": dev_accounts,
    }


@router.get("/github/login")
async def github_oauth_login(container: Annotated[AppContainer, Depends(get_container)]):
    cfg = container.settings
    if not cfg.github_oauth_client_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="GITHUB_OAUTH_CLIENT_ID is not configured. Use /api/auth/dev-login in local development.",
        )
    state = secrets.token_urlsafe(24)
    cookie_val = encode_oauth_state_cookie(
        provider="github",
        state=state,
        code_verifier="",
        secret_key=cfg.app_secret_key,
    )
    params = urllib.parse.urlencode(
        {
            "client_id": cfg.github_oauth_client_id,
            "redirect_uri": cfg.github_oauth_redirect_uri,
            "scope": "public_repo read:user user:email workflow",
            "state": state,
        }
    )
    authorize_url, _ = derive_forge_oauth_urls(cfg.forge_api_base_url)
    resp = RedirectResponse(url=f"{authorize_url}?{params}")
    resp.set_cookie(
        OAUTH_STATE_COOKIE_NAME,
        cookie_val,
        httponly=True,
        samesite="lax",
        secure=is_https_web_origin(cfg),
        max_age=600,
    )
    return resp


@router.get("/github/callback")
async def github_oauth_callback(
    request: Request,
    code: str,
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    state: str | None = None,
):
    cfg = container.settings
    try:
        decode_and_verify_oauth_state_cookie(
            request.cookies.get(OAUTH_STATE_COOKIE_NAME),
            expected_provider="github",
            received_state=state,
            secret_key=cfg.app_secret_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    _, token_url = derive_forge_oauth_urls(cfg.forge_api_base_url)
    api_base = normalize_github_api_base(cfg.forge_api_base_url)
    ca_bundle = cfg.forge_ca_bundle or None
    token_data = await exchange_github_oauth_code(
        client_id=cfg.github_oauth_client_id,
        client_secret=cfg.github_oauth_client_secret,
        code=code,
        redirect_uri=cfg.github_oauth_redirect_uri,
        token_url=token_url,
        ca_bundle=ca_bundle,
    )
    access_token = str(token_data["access_token"])
    scopes = str(token_data.get("scope") or "public_repo,read:user,workflow")

    async with GitHubGateway(access_token, api_base=api_base, ca_bundle=ca_bundle) as gw:
        gh_user = await gw.get_authenticated_user()

    github_id = int(gh_user["id"])
    login = str(gh_user["login"])

    # Determine role: ONLY configured admin logins (or first bootstrap user if none exists) get `admin`; all others default to `contributor`!
    admin_count = (
        await session.execute(
            select(func.count()).select_from(User).where(User.role == UserRole.ADMIN.value)
        )
    ).scalar_one()
    initial_role = (
        UserRole.ADMIN.value
        if (login.lower() in cfg.admin_login_set or admin_count == 0)
        else UserRole.CONTRIBUTOR.value
    )

    user = (
        await session.execute(select(User).where(User.github_id == github_id))
    ).scalar_one_or_none()
    if user is None:
        user = User(
            github_id=github_id,
            github_login=login,
            name=gh_user.get("name"),
            email=gh_user.get("email"),
            avatar_url=gh_user.get("avatar_url"),
            role=initial_role,
        )
        session.add(user)
        await session.flush()
    else:
        user.github_login = login
        user.name = gh_user.get("name")
        user.avatar_url = gh_user.get("avatar_url")
        if login.lower() in cfg.admin_login_set:
            user.role = UserRole.ADMIN.value

    encrypted = container.cipher.encrypt(access_token, associated_data=user.id)
    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    if cred is None:
        session.add(
            GitHubCredential(user_id=user.id, encrypted_access_token=encrypted, scopes=scopes)
        )
    else:
        cred.encrypted_access_token = encrypted
        cred.scopes = scopes

    if (
        await session.execute(select(TenantSetting).where(TenantSetting.user_id == user.id))
    ).scalar_one_or_none() is None:
        session.add(TenantSetting(user_id=user.id, default_patrol_cron=cfg.default_patrol_cron))
    await session.flush()

    # Auto-sync user's real GitHub repository permissions across all configured community-shared repositories
    shared_repos = list(
        (
            await session.execute(
                select(Repository).where(Repository.is_community_shared.is_(True))
            )
        )
        .scalars()
        .all()
    )
    if shared_repos:
        perms = dict(user.github_repo_permissions_json or {})
        has_any_write = False
        for repo in shared_repos:
            try:
                real_perm = await check_user_github_repo_permission(
                    repo.owner, repo.name, access_token=access_token
                )
                perms[repo.full_name] = real_perm
                if real_perm in {"admin", "maintain", "write"}:
                    has_any_write = True
            except Exception as exc:
                logger.debug("GitHub repo permission check skipped for %s: %s", repo.full_name, exc)
        user.github_repo_permissions_json = perms
        user.github_permissions_synced_at = datetime.now(UTC)
        # Auto-promote to maintainer if user has real GitHub write/maintain/admin rights and no manual override
        if (
            user.role != UserRole.ADMIN.value
            and not user.role_override
            and has_any_write
        ):
            user.role = UserRole.MAINTAINER.value
        await session.flush()

    jwt_token = create_session_token(
        user_id=user.id, github_login=user.github_login, secret_key=cfg.app_secret_key
    )
    redirect_url = f"{cfg.web_base_url.rstrip('/')}/prs"
    resp = RedirectResponse(url=redirect_url)
    resp.delete_cookie(OAUTH_STATE_COOKIE_NAME)
    resp.set_cookie(
        "dr_session",
        jwt_token,
        httponly=True,
        samesite="lax",
        secure=is_https_web_origin(cfg),
        max_age=86400 * 7,
    )
    return resp


async def _allocate_unique_sso_login(
    session: AsyncSession,
    preferred_login: str,
    provider_tag: str,
) -> str:
    """Allocate a clean unique `github_login` handle without ever colliding with or hijacking an existing user."""
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", preferred_login.strip()).strip("-._")[:80]
    if not base:
        base = f"{provider_tag}-user"
    existing = (
        await session.execute(select(User.id).where(User.github_login == base))
    ).scalar_one_or_none()
    if existing is None:
        return base
    for suffix in (provider_tag, f"{provider_tag}-{secrets.token_hex(3)}", f"{provider_tag}-{secrets.token_hex(4)}"):
        candidate = f"{base[:90]}-{suffix}"
        hit = (
            await session.execute(select(User.id).where(User.github_login == candidate))
        ).scalar_one_or_none()
        if hit is None:
            return candidate
    return f"{provider_tag}-{secrets.token_hex(6)}"


@router.get("/gitlab/login")
async def gitlab_oauth_login(container: Annotated[AppContainer, Depends(get_container)]):
    """Redirect browser to GitLab.com or self-hosted GitLab OAuth2 authorize endpoint with PKCE & signed state."""
    cfg = container.settings
    if not cfg.gitlab_oauth_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="GITLAB_OAUTH_CLIENT_ID and GITLAB_OAUTH_CLIENT_SECRET are not configured.",
        )
    state = secrets.token_urlsafe(24)
    verifier, challenge = generate_pkce_pair()
    cookie_val = encode_oauth_state_cookie(
        provider="gitlab",
        state=state,
        code_verifier=verifier,
        secret_key=cfg.app_secret_key,
    )
    gl_base = cfg.gitlab_oauth_base_url.strip().rstrip("/")
    params = urllib.parse.urlencode(
        {
            "client_id": cfg.gitlab_oauth_client_id,
            "redirect_uri": cfg.gitlab_oauth_redirect_uri,
            "response_type": "code",
            "scope": cfg.gitlab_oauth_scopes,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    resp = RedirectResponse(url=f"{gl_base}/oauth/authorize?{params}")
    resp.set_cookie(
        OAUTH_STATE_COOKIE_NAME,
        cookie_val,
        httponly=True,
        samesite="lax",
        secure=is_https_web_origin(cfg),
        max_age=600,
    )
    return resp


@router.get("/gitlab/callback")
async def gitlab_oauth_callback(
    request: Request,
    code: str,
    state: str,
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Complete GitLab OAuth2 login, store encrypted GitLab token, sync GitLab repo permissions, and issue session."""
    cfg = container.settings
    if not cfg.gitlab_oauth_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="GitLab OAuth2 is not configured.",
        )
    try:
        state_data = decode_and_verify_oauth_state_cookie(
            request.cookies.get(OAUTH_STATE_COOKIE_NAME),
            expected_provider="gitlab",
            received_state=state,
            secret_key=cfg.app_secret_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    gl_base = cfg.gitlab_oauth_base_url.strip().rstrip("/")
    gl_api_base = normalize_gitlab_api_base(gl_base)
    ca_bundle = cfg.forge_ca_bundle or None

    async with httpx.AsyncClient(
        verify=build_httpx_ssl_verify(ca_bundle), timeout=20.0
    ) as client:
        tok_resp = await client.post(
            f"{gl_base}/oauth/token",
            data={
                "client_id": cfg.gitlab_oauth_client_id,
                "client_secret": cfg.gitlab_oauth_client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": cfg.gitlab_oauth_redirect_uri,
                "code_verifier": state_data["code_verifier"],
            },
            headers={"Accept": "application/json"},
        )
        if tok_resp.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"GitLab OAuth token exchange failed ({tok_resp.status_code}).",
            )
        token_payload = tok_resp.json()
        access_token = str(token_payload.get("access_token") or "").strip()
        if not access_token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="GitLab OAuth response missing access_token.",
            )
        user_resp = await client.get(
            f"{gl_api_base}/user",
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        )
        user_resp.raise_for_status()
        gl_user = user_resp.json()

    gl_uid = str(gl_user.get("id") or "")
    gl_username = str(gl_user.get("username") or "").strip()
    gl_email = str(gl_user.get("email") or "").strip() or None
    gl_name = str(gl_user.get("name") or gl_username or "GitLab User").strip()
    gl_avatar = str(gl_user.get("avatar_url") or "").strip() or None
    if not gl_uid or not gl_username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="GitLab user profile missing id or username.",
        )

    ext_subject = f"gitlab:{gl_base}:{gl_uid}"
    admin_count = int(
        (await session.execute(select(func.count()).select_from(User).where(User.role == UserRole.ADMIN.value)))
        .scalar_one()
        or 0
    )
    resolved_role = resolve_sso_role(
        login=gl_username,
        email=gl_email,
        groups=set(),
        admin_logins=cfg.admin_login_set,
        admin_emails=cfg.admin_email_set,
        admin_groups=set(),
        maintainer_groups=set(),
        is_first_admin_bootstrap=(admin_count == 0 and not cfg.admin_login_set and not cfg.admin_email_set),
    )

    # Match strictly by `external_subject` so GitLab login can NEVER overwrite/hijack a GitHub user
    user = (
        await session.execute(select(User).where(User.external_subject == ext_subject))
    ).scalar_one_or_none()
    if user is None:
        unique_login = await _allocate_unique_sso_login(session, gl_username, "gitlab")
        user = User(
            github_id=synthesize_external_github_id(ext_subject),
            github_login=unique_login,
            auth_provider="gitlab",
            external_subject=ext_subject,
            name=gl_name,
            email=gl_email,
            avatar_url=gl_avatar,
            role=resolved_role,
        )
        session.add(user)
        await session.flush()
    else:
        user.name = gl_name
        user.email = gl_email
        user.avatar_url = gl_avatar
        if not user.role_override and resolved_role == UserRole.ADMIN.value:
            user.role = UserRole.ADMIN.value

    # Persist encrypted GitLab OAuth token (+ refresh_token & expiry for automatic rotation)
    enc_gl = container.cipher.encrypt(access_token, associated_data=f"gitlab:{user.id}")
    raw_refresh = str(token_payload.get("refresh_token") or "").strip()
    enc_gl_refresh = (
        container.cipher.encrypt(raw_refresh, associated_data=f"gitlab_refresh:{user.id}")
        if raw_refresh
        else None
    )
    raw_expires_in = token_payload.get("expires_in")
    gl_expires_at = (
        datetime.now(UTC) + timedelta(seconds=int(raw_expires_in))
        if isinstance(raw_expires_in, (int, float)) and raw_expires_in > 0
        else None
    )
    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    if cred is None:
        cred = GitHubCredential(
            user_id=user.id,
            encrypted_access_token=container.cipher.encrypt(
                "gho_demo_gitlab_oauth", associated_data=user.id
            ),
            encrypted_gitlab_pat_token=enc_gl,
            encrypted_gitlab_refresh_token=enc_gl_refresh,
            gitlab_token_expires_at=gl_expires_at,
            gitlab_base_url=gl_api_base,
            gitlab_username=gl_username,
        )
        session.add(cred)
    else:
        cred.encrypted_gitlab_pat_token = enc_gl
        if enc_gl_refresh is not None:
            cred.encrypted_gitlab_refresh_token = enc_gl_refresh
        cred.gitlab_token_expires_at = gl_expires_at
        cred.gitlab_base_url = gl_api_base
        cred.gitlab_username = gl_username

    # Sync real GitLab repository permissions across tracked GitLab repositories
    gl_repos = list(
        (await session.execute(select(Repository).where(Repository.forge_type == "gitlab")))
        .scalars()
        .all()
    )
    if gl_repos:
        perms = dict(user.github_repo_permissions_json or {})
        has_write = False
        async with GitLabForgeProvider(
            access_token, api_base_url=gl_api_base, ca_bundle=ca_bundle
        ) as gl_provider:
            for repo in gl_repos:
                try:
                    perm = await gl_provider.get_repo_permission(repo.owner, repo.name)
                    perms[repo.full_name] = perm
                    if perm in {"admin", "maintain", "write"}:
                        has_write = True
                except Exception as exc:
                    logger.debug("GitLab permission sync skipped for %s: %s", repo.full_name, exc)
        user.github_repo_permissions_json = perms
        user.github_permissions_synced_at = datetime.now(UTC)
        if user.role != UserRole.ADMIN.value and not user.role_override and has_write:
            user.role = UserRole.MAINTAINER.value

    await record_audit_event(
        session,
        action="auth.sso_login",
        actor=user,
        resource_type="user",
        resource_id=user.id,
        summary=f"GitLab OAuth2 login as @{user.github_login} (gitlab:{gl_username}, role={user.role})",
        metadata={"provider": "gitlab", "gitlab_base_url": gl_base, "role": user.role},
    )
    await session.flush()

    jwt_token = create_session_token(
        user_id=user.id, github_login=user.github_login, secret_key=cfg.app_secret_key
    )
    redirect_url = f"{cfg.web_base_url.rstrip('/')}/prs"
    resp = RedirectResponse(url=redirect_url)
    resp.delete_cookie(OAUTH_STATE_COOKIE_NAME)
    resp.set_cookie(
        "dr_session",
        jwt_token,
        httponly=True,
        samesite="lax",
        secure=is_https_web_origin(cfg),
        max_age=86400 * 7,
    )
    return resp


@router.get("/oidc/login")
async def oidc_sso_login(container: Annotated[AppContainer, Depends(get_container)]):
    """Redirect browser to configured OIDC Identity Provider with PKCE, state, and nonce."""
    cfg = container.settings
    if not cfg.oidc_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OIDC_ISSUER_URL and OIDC_CLIENT_ID are not configured.",
        )
    discovery = await fetch_oidc_discovery(
        cfg.oidc_issuer_url, ca_bundle=cfg.forge_ca_bundle or None
    )
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier, challenge = generate_pkce_pair()
    cookie_val = encode_oauth_state_cookie(
        provider="oidc",
        state=state,
        nonce=nonce,
        code_verifier=verifier,
        secret_key=cfg.app_secret_key,
    )
    params = urllib.parse.urlencode(
        {
            "client_id": cfg.oidc_client_id,
            "redirect_uri": cfg.oidc_redirect_uri,
            "response_type": "code",
            "scope": cfg.oidc_scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    auth_ep = str(discovery["authorization_endpoint"])
    sep = "&" if "?" in auth_ep else "?"
    resp = RedirectResponse(url=f"{auth_ep}{sep}{params}")
    resp.set_cookie(
        OAUTH_STATE_COOKIE_NAME,
        cookie_val,
        httponly=True,
        samesite="lax",
        secure=is_https_web_origin(cfg),
        max_age=600,
    )
    return resp


@router.get("/oidc/callback")
async def oidc_sso_callback(
    request: Request,
    code: str,
    state: str,
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    """Complete Generic OIDC SSO callback with strict PyJWT JWKS cryptographic verification & group role mapping."""
    cfg = container.settings
    if not cfg.oidc_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Generic OIDC SSO is not configured.",
        )
    try:
        state_data = decode_and_verify_oauth_state_cookie(
            request.cookies.get(OAUTH_STATE_COOKIE_NAME),
            expected_provider="oidc",
            received_state=state,
            secret_key=cfg.app_secret_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    ca_bundle = cfg.forge_ca_bundle or None
    discovery = await fetch_oidc_discovery(cfg.oidc_issuer_url, ca_bundle=ca_bundle)
    token_ep = str(discovery["token_endpoint"])
    jwks_uri = str(discovery["jwks_uri"])
    issuer = str(discovery["issuer"])
    userinfo_ep = str(discovery.get("userinfo_endpoint") or "")

    async with httpx.AsyncClient(
        verify=build_httpx_ssl_verify(ca_bundle), timeout=20.0
    ) as client:
        form_data: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": cfg.oidc_redirect_uri,
            "client_id": cfg.oidc_client_id,
            "code_verifier": state_data["code_verifier"],
        }
        if cfg.oidc_client_secret:
            form_data["client_secret"] = cfg.oidc_client_secret
        tok_resp = await client.post(
            token_ep, data=form_data, headers={"Accept": "application/json"}
        )
        if tok_resp.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"OIDC token exchange failed ({tok_resp.status_code}).",
            )
        token_payload = tok_resp.json()
        id_token = str(token_payload.get("id_token") or "").strip()
        if not id_token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="OIDC token response missing id_token.",
            )

        jwks_resp = await client.get(jwks_uri, headers={"Accept": "application/json"})
        jwks_resp.raise_for_status()
        jwks = jwks_resp.json()

        try:
            claims = verify_oidc_id_token(
                id_token,
                jwks=jwks,
                issuer=issuer,
                audience=cfg.oidc_client_id,
                expected_nonce=state_data["nonce"] or None,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"OIDC ID token verification failed: {exc}",
            ) from exc

        access_token = str(token_payload.get("access_token") or "").strip()
        if userinfo_ep and access_token:
            try:
                ui_resp = await client.get(
                    userinfo_ep,
                    headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                )
                if ui_resp.status_code == 200:
                    ui_data = ui_resp.json()
                    for k, v in ui_data.items():
                        claims.setdefault(k, v)
            except Exception as exc:
                logger.debug("OIDC userinfo merge skipped: %s", exc)

    sub = str(claims["sub"])
    email = str(claims.get("email") or "").strip() or None
    preferred_login = str(
        claims.get("preferred_username")
        or (email.split("@")[0] if email and "@" in email else "")
        or sub
    ).strip()
    display_name = str(claims.get("name") or preferred_login).strip()
    avatar_url = str(claims.get("picture") or "").strip() or None
    groups = extract_oidc_groups(claims, groups_claim=cfg.oidc_groups_claim)

    admin_count = int(
        (await session.execute(select(func.count()).select_from(User).where(User.role == UserRole.ADMIN.value)))
        .scalar_one()
        or 0
    )
    resolved_role = resolve_sso_role(
        login=preferred_login,
        email=email,
        groups=groups,
        admin_logins=cfg.admin_login_set,
        admin_emails=cfg.admin_email_set,
        admin_groups=cfg.oidc_admin_group_set,
        maintainer_groups=cfg.oidc_maintainer_group_set,
        is_first_admin_bootstrap=(
            admin_count == 0
            and not cfg.admin_login_set
            and not cfg.admin_email_set
            and not cfg.oidc_admin_group_set
        ),
    )

    ext_subject = f"oidc:{issuer.rstrip('/')}:{sub}"
    user = (
        await session.execute(select(User).where(User.external_subject == ext_subject))
    ).scalar_one_or_none()
    if user is None:
        unique_login = await _allocate_unique_sso_login(session, preferred_login, "sso")
        user = User(
            github_id=synthesize_external_github_id(ext_subject),
            github_login=unique_login,
            auth_provider="oidc",
            external_subject=ext_subject,
            name=display_name,
            email=email,
            avatar_url=avatar_url,
            role=resolved_role,
        )
        session.add(user)
        await session.flush()
    else:
        user.name = display_name
        user.email = email
        user.avatar_url = avatar_url
        if not user.role_override:
            user.role = resolved_role

    await record_audit_event(
        session,
        action="auth.sso_login",
        actor=user,
        resource_type="user",
        resource_id=user.id,
        summary=f"OIDC SSO login as @{user.github_login} (issuer={issuer}, role={user.role})",
        metadata={"provider": "oidc", "issuer": issuer, "groups": sorted(groups), "role": user.role},
    )
    await session.flush()

    jwt_token = create_session_token(
        user_id=user.id, github_login=user.github_login, secret_key=cfg.app_secret_key
    )
    redirect_url = f"{cfg.web_base_url.rstrip('/')}/prs"
    resp = RedirectResponse(url=redirect_url)
    resp.delete_cookie(OAUTH_STATE_COOKIE_NAME)
    resp.set_cookie(
        "dr_session",
        jwt_token,
        httponly=True,
        samesite="lax",
        secure=is_https_web_origin(cfg),
        max_age=86400 * 7,
    )
    return resp


@router.post("/dev-login")
async def dev_login(
    req: DevLoginRequest,
    response: Response,
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    if not container.settings.enable_dev_auth:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Dev login disabled")

    if req.seed_demo_data:
        await _seed_community_ecosystem(session, container)

    persona_defaults: dict[str, tuple[str, str]] = {
        "seata-admin": (UserRole.ADMIN.value, "write"),
        "seata-maintainer": (UserRole.MAINTAINER.value, "triage"),
        "contributor-ai": (UserRole.CONTRIBUTOR.value, "read"),
    }
    def_role, def_perm = persona_defaults.get(
        req.github_login,
        (
            req.role or (UserRole.CONTRIBUTOR.value if req.seed_demo_data else UserRole.ADMIN.value),
            req.github_repo_permission or ("read" if req.seed_demo_data else "write"),
        ),
    )
    user = await _ensure_persona_user(
        session,
        container,
        github_login=req.github_login,
        name=req.name,
        default_role=req.role or def_role,
        default_repo_perm=req.github_repo_permission or def_perm,
    )
    if req.role:
        user.role = req.role
    if req.github_repo_permission:
        perms = dict(user.github_repo_permissions_json or {})
        perms["apache/incubator-seata-go"] = req.github_repo_permission
        user.github_repo_permissions_json = perms
    await session.flush()

    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    jwt_token = create_session_token(
        user_id=user.id,
        github_login=user.github_login,
        secret_key=container.settings.app_secret_key,
    )
    response.set_cookie(
        "dr_session",
        jwt_token,
        httponly=True,
        samesite="lax",
        secure=is_https_web_origin(container.settings),
        max_age=86400 * 7,
    )
    return {
        "access_token": jwt_token,
        "token_type": "bearer",
        "user": _serialize_user_profile(user, cred),
    }


@router.post("/logout")
async def logout(
    response: Response,
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    """Clear the HttpOnly `dr_session` cookie on the server so sign-out persists across reloads."""
    response.delete_cookie(
        "dr_session",
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_https_web_origin(container.settings),
    )
    return {"ok": True}


@router.get("/session")
async def get_session_status(
    user: Annotated[User | None, Depends(get_optional_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Non-401 cookie-first session probe for the Web UI (eliminates 401 console noise on login screen)."""
    if user is None:
        return {"authenticated": False, "user": None}
    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    return {
        "authenticated": True,
        "user": _serialize_user_profile(user, cred),
    }


@router.get("/me")
async def get_me(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    return _serialize_user_profile(user, cred)


@router.patch("/me/preferences")
async def update_my_preferences(
    req: UpdateUserPreferencesRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    user.ui_language = req.ui_language
    await session.flush()
    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    return _serialize_user_profile(user, cred)


class BindPersonalPATRequest(BaseModel):
    token: str


@router.post("/pat")
async def bind_personal_github_pat(
    req: BindPersonalPATRequest,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Bind the logged-in user's OWN GitHub Classic PAT (`ghp_...`) for orgs with OAuth App Access Restrictions (e.g. `apache/*`)."""
    import httpx

    raw_pat = req.token.strip()
    if not raw_pat or len(raw_pat) < 12:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请输入有效的 GitHub Classic Personal Access Token（通常以 ghp_ 开头）。",
        )
    if raw_pat.startswith("github_pat_"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "检测到 Fine-grained PAT（github_pat_）。Apache 组织同样限制 Fine-grained PAT，"
                "请创建 Classic PAT（Tokens (classic)，以 ghp_ 开头，勾选 public_repo 和 workflow）。"
            ),
        )

    # Strictly verify token validity AND identity match against current logged-in GitHub user (zero identity mixing!)
    guard = NoMergeGuardTransport()
    try:
        async with httpx.AsyncClient(
            base_url=GITHUB_API_BASE,
            transport=guard,
            timeout=15.0,
            headers={
                "Authorization": f"Bearer {raw_pat}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "DeepReviewer-Cloud/1.0",
            },
        ) as client:
            me_resp = await client.get("/user")
            if me_resp.status_code == 401:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="GitHub Token 无效或已过期，请检查后重新输入。",
                )
            me_resp.raise_for_status()
            pat_user = me_resp.json()
            pat_scopes = str(me_resp.headers.get("x-oauth-scopes") or "")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"校验 GitHub Token 失败：{exc}",
        ) from exc

    pat_login = str(pat_user.get("login") or "")
    if pat_login.lower() != user.github_login.lower():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"身份不匹配：该 Token 属于 @{pat_login}，而当前登录账号为 @{user.github_login}。"
                "为防止身份混用，仅允许绑定本人账号生成的 Classic PAT。"
            ),
        )

    encrypted_pat = container.cipher.encrypt(raw_pat, associated_data=user.id)
    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    if cred is None:
        cred = GitHubCredential(
            user_id=user.id,
            encrypted_access_token=encrypted_pat,
            encrypted_pat_token=encrypted_pat,
            scopes=pat_scopes,
            pat_scopes=pat_scopes,
        )
        session.add(cred)
    else:
        cred.encrypted_pat_token = encrypted_pat
        cred.pat_scopes = pat_scopes

    # Refresh user's real GitHub permissions on shared repos using the newly bound PAT
    repos = list((await session.execute(select(Repository))).scalars().all())
    perms = dict(user.github_repo_permissions_json or {})
    for repo in repos:
        try:
            perms[repo.full_name] = await check_user_github_repo_permission(
                repo.owner, repo.name, access_token=raw_pat
            )
        except Exception as exc:
            logger.debug("Repo permission refresh skipped for %s: %s", repo.full_name, exc)
    user.github_repo_permissions_json = perms
    await session.flush()

    return {
        "ok": True,
        "pat_login": pat_login,
        "pat_scopes": pat_scopes,
        "user": _serialize_user_profile(user, cred),
    }


@router.delete("/pat")
async def delete_personal_github_pat(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Remove the logged-in user's bound personal Classic PAT."""
    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    if cred is not None:
        cred.encrypted_pat_token = None
        cred.pat_scopes = ""
        await session.flush()
    return {"ok": True, "user": _serialize_user_profile(user, cred)}


class BindGitLabPATRequest(BaseModel):
    token: str
    base_url: str | None = None


@router.post("/gitlab-pat")
async def bind_personal_gitlab_pat(
    req: BindGitLabPATRequest,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Bind the logged-in user's OWN GitLab Personal Access Token (`glpat-...`) with AES-256-GCM encryption."""
    from reviewer_core.forge import GitLabForgeProvider, normalize_gitlab_api_base

    raw_pat = req.token.strip()
    if not raw_pat or len(raw_pat) < 12:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please provide a valid GitLab Personal Access Token (e.g. glpat-...).",
        )
    api_base = normalize_gitlab_api_base(req.base_url)
    try:
        async with GitLabForgeProvider(
            raw_pat,
            api_base_url=api_base,
            ca_bundle=container.settings.forge_ca_bundle or None,
        ) as gl:
            gl_user = await gl.get_authenticated_user()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"GitLab PAT verification failed against {api_base}: {exc}",
        ) from exc

    gl_username = str(gl_user.get("login") or "")
    encrypted_gl = container.cipher.encrypt(raw_pat, associated_data=f"gitlab:{user.id}")
    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    if cred is None:
        cred = GitHubCredential(
            user_id=user.id,
            encrypted_access_token=container.cipher.encrypt("gho_demo_gitlab_only", associated_data=user.id),
            encrypted_gitlab_pat_token=encrypted_gl,
            gitlab_base_url=api_base,
            gitlab_username=gl_username,
        )
        session.add(cred)
    else:
        cred.encrypted_gitlab_pat_token = encrypted_gl
        cred.gitlab_base_url = api_base
        cred.gitlab_username = gl_username

    # Refresh permissions for tracked GitLab repos
    repos = list(
        (
            await session.execute(
                select(Repository).where(Repository.forge_type == "gitlab")
            )
        )
        .scalars()
        .all()
    )
    perms = dict(user.github_repo_permissions_json or {})
    async with GitLabForgeProvider(
        raw_pat,
        api_base_url=api_base,
        ca_bundle=container.settings.forge_ca_bundle or None,
    ) as gl:
        for repo in repos:
            try:
                perms[repo.full_name] = await gl.get_repo_permission(repo.owner, repo.name)
            except Exception as exc:
                logger.debug("GitLab permission refresh skipped for %s: %s", repo.full_name, exc)
    user.github_repo_permissions_json = perms
    await session.flush()

    return {
        "ok": True,
        "gitlab_username": gl_username,
        "gitlab_base_url": api_base,
        "user": _serialize_user_profile(user, cred),
    }


@router.delete("/gitlab-pat")
async def delete_personal_gitlab_pat(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Remove the logged-in user's bound personal GitLab PAT."""
    cred = (
        await session.execute(select(GitHubCredential).where(GitHubCredential.user_id == user.id))
    ).scalar_one_or_none()
    if cred is not None:
        cred.encrypted_gitlab_pat_token = None
        cred.gitlab_base_url = None
        cred.gitlab_username = None
        await session.flush()
    return {"ok": True, "user": _serialize_user_profile(user, cred)}


class CreateApiTokenRequest(BaseModel):
    name: str
    scopes: list[str] | None = None
    expires_in_days: int | None = None


def _serialize_api_token(row: ApiToken) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "token_prefix": row.token_prefix,
        "scopes": list(row.scopes_json or []),
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "active": row.revoked_at is None
        and (row.expires_at is None or row.expires_at > datetime.now(UTC)),
    }


@router.get("/api-tokens")
async def list_personal_api_tokens(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """List personal API tokens (`drv_...`) owned by the current user (never returns token secret or hash)."""
    rows = list(
        (
            await session.execute(
                select(ApiToken)
                .where(ApiToken.user_id == user.id)
                .order_by(ApiToken.created_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    return {"tokens": [_serialize_api_token(r) for r in rows]}


@router.post("/api-tokens")
async def create_personal_api_token(
    req: CreateApiTokenRequest,
    user: Annotated[User, Depends(require_interactive_human_session)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Generate a scoped `drv_...` Personal API Token for IDE MCP / CLI clients (secret returned ONCE)."""
    clean_name = req.name.strip()
    if not clean_name or len(clean_name) > 120:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token name must be between 1 and 120 characters.",
        )
    scopes = sanitize_api_token_scopes(req.scopes)
    expires_at: datetime | None = None
    if req.expires_in_days is not None:
        if req.expires_in_days < 1 or req.expires_in_days > 365:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="expires_in_days must be between 1 and 365.",
            )
        expires_at = datetime.now(UTC) + timedelta(days=req.expires_in_days)

    raw_token, prefix, token_hash = generate_personal_api_token()
    row = ApiToken(
        user_id=user.id,
        name=clean_name,
        token_prefix=prefix,
        token_hash=token_hash,
        scopes_json=scopes,
        expires_at=expires_at,
    )
    session.add(row)
    await session.flush()
    await record_audit_event(
        session,
        action="api_token.create",
        actor=user,
        resource_type="api_token",
        resource_id=row.id,
        summary=f"Created personal API token '{clean_name}' ({prefix}...)",
        metadata={"token_prefix": prefix, "scopes": scopes},
    )
    return {
        "ok": True,
        "token": raw_token,
        "api_token": _serialize_api_token(row),
    }


@router.delete("/api-tokens/{token_id}")
async def revoke_personal_api_token(
    token_id: str,
    user: Annotated[User, Depends(require_interactive_human_session)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Revoke a personal API token immediately and log to security audit trail."""
    row = await session.get(ApiToken, token_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(status_code=404, detail="API token not found")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        await session.flush()
        await record_audit_event(
            session,
            action="api_token.revoke",
            actor=user,
            resource_type="api_token",
            resource_id=row.id,
            summary=f"Revoked personal API token '{row.name}' ({row.token_prefix}...)",
            metadata={"token_prefix": row.token_prefix},
        )
    return {"ok": True, "api_token": _serialize_api_token(row)}
