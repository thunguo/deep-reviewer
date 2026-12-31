"""Dedicated v4.0 Pull Request routes for Round-over-Round Verification Acceptance & Agentic Streaming Copilot."""

from __future__ import annotations

import contextlib
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from reviewer_core.agent import (
    CopilotAgentService,
    CopilotWorktreeToolkit,
    ModelRouterFactory,
    format_sse_event,
)
from reviewer_core.persistence import (
    ConflictResolution,
    CopilotMessage,
    FindingResolutionStatus,
    PullRequestRecord,
    Repository,
    ReviewFinding,
    ReviewRun,
    TenantSetting,
    User,
    Workspace,
    WorkspaceStatus,
    record_audit_event,
)
from reviewer_core.sandbox import LocalWorktreeSandbox
from reviewer_core.sandbox.runtime import arun_runtime_call
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    can_access_pr_for_user,
    can_view_repository,
    get_container,
    get_current_user,
    get_db_session,
)
from deepreviewer_api.rate_limit import enforce_llm_rate_limit
from deepreviewer_api.schemas.api import (
    AcceptVerificationsRequest,
    AskPullRequestQuestionPayload,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/prs", tags=["pull-requests-v4"])


async def _load_authorized_pr(
    pr_id: str,
    user: User,
    session: AsyncSession,
) -> tuple[PullRequestRecord, Repository]:
    pr = await session.get(PullRequestRecord, pr_id)
    if pr is None:
        raise HTTPException(status_code=404, detail="Pull Request not found")
    repo = await session.get(Repository, pr.repository_id)
    if repo is None or not can_view_repository(user, repo):
        raise HTTPException(status_code=404, detail="Repository not found")
    if not can_access_pr_for_user(user, repo, pr.author_login):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this Pull Request.",
        )
    return pr, repo


def serialize_copilot_message(msg: CopilotMessage) -> dict[str, Any]:
    return {
        "id": msg.id,
        "repository_id": msg.repository_id,
        "pr_number": msg.pr_number,
        "review_run_id": msg.review_run_id,
        "role": msg.role,
        "author_login": msg.author_login,
        "content_markdown": msg.content_markdown,
        "model_used": msg.model_used,
        "response_language": msg.response_language,
        "context_labels": list(msg.context_labels_json or []),
        "tool_calls": list(msg.tool_calls_json or []),
        "sandbox_used": bool(msg.sandbox_used),
        "created_at": msg.created_at.isoformat(),
    }


async def _resolve_pr_workspace(
    session: AsyncSession,
    *,
    repository_id: str,
    pr_number: int,
) -> Workspace | None:
    return (
        await session.execute(
            select(Workspace)
            .where(
                Workspace.repository_id == repository_id,
                Workspace.pr_number == pr_number,
                Workspace.status != WorkspaceStatus.DESTROYED.value,
            )
            .order_by(Workspace.updated_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _load_copilot_context(
    *,
    session: AsyncSession,
    container: AppContainer,
    pr: PullRequestRecord,
    repo: Repository,
    req: AskPullRequestQuestionPayload,
) -> dict[str, Any]:
    from deepreviewer_api.routes.prs import (
        _build_grounded_specialist_answer,
        _resolve_ask_language,
    )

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

    history_rows = list(
        (
            await session.execute(
                select(CopilotMessage)
                .where(
                    CopilotMessage.repository_id == repo.id,
                    CopilotMessage.pr_number == pr.pr_number,
                    CopilotMessage.archived_at.is_(None),
                )
                .order_by(CopilotMessage.created_at.asc())
            )
        )
        .scalars()
        .all()
    )

    ws = await _resolve_pr_workspace(session, repository_id=repo.id, pr_number=pr.pr_number)
    wt_path = Path(ws.worktree_path) if (ws and ws.worktree_path) else None
    if wt_path is not None and not wt_path.exists():  # noqa: ASYNC240
        wt_path = None

    pack = container.pack_registry.resolve_for_repo(
        repo.full_name, preferred_pack_id=repo.pack_id
    )
    ci_data = (
        target_run.ci_summary_json if target_run and target_run.ci_summary_json else None
    ) or (pr.ci_summary_json or {})
    timeline_data = pr.timeline_json or {}
    raw_diff = (target_run.raw_diff if target_run else "") or pr.raw_diff_cache or ""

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
            loc = (
                f"{base}:L{f_obj.line_start}"
                if base and f_obj.line_start
                else (base or f_obj.rule_id)
            )
            context_labels.append(f"{f_obj.severity} · {loc}")
    for fp in ctx_files:
        context_labels.append(fp.split("/")[-1] or fp)
    for cn in ctx_ci_checks:
        context_labels.append(f"CI · {cn}")

    # Resolve optional live LLM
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
    llm: Any | None = None
    model_name = "deterministic-copilot"
    if has_live_key:
        try:
            router_factory = ModelRouterFactory.from_settings(
                container.settings,
                tenant_base_url=t_setting.sub2api_base_url if t_setting else None,
                tenant_api_key=custom_key,
                role_overrides=t_setting.model_overrides_json if t_setting else None,
            )
            llm = router_factory.build_model("chief_reviewer", temperature=0.1)
            model_name = router_factory.spec_for_role("chief_reviewer")
        except Exception as exc:
            logger.warning("Copilot live LLM init fallback to deterministic: %s", exc)

    # Opt-in sandbox executor (activates container if Docker runtime, else LocalWorktreeSandbox)
    async def _sandbox_exec(cmd: str, timeout_s: int) -> tuple[int, str]:
        if ws is not None and ws.container_id and ws.driver == "docker_isolated_pod":
            handle = container.lifecycle._to_handle(ws)
            if ws.status == WorkspaceStatus.SUSPENDED.value:
                await arun_runtime_call(container.runtime.resume, handle)
            backend = container.runtime.get_sandbox_backend(handle)
            res = await arun_runtime_call(backend.execute, cmd, timeout=timeout_s)
            if ws.status == WorkspaceStatus.SUSPENDED.value:
                with contextlib.suppress(Exception):
                    await arun_runtime_call(container.runtime.suspend, handle)
            return int(res.exit_code or 0), str(res.output or "")
        if wt_path is not None:
            sb = LocalWorktreeSandbox(
                workspace_id=f"copilot-{pr.id[:8]}",
                worktree_path=wt_path,
                extra_env={"HOME": str(wt_path.parent)},
            )
            res = await arun_runtime_call(sb.execute, cmd, timeout=timeout_s)
            return int(res.exit_code or 0), str(res.output or "")
        return 1, "No warm worktree or sandbox is available for this PR."

    toolkit = CopilotWorktreeToolkit(
        worktree_path=wt_path,
        raw_diff=raw_diff,
        ci_summary=ci_data,
        allow_sandbox=bool(req.allow_sandbox),
        sandbox_executor=_sandbox_exec if (wt_path is not None or (ws and ws.container_id)) else None,
    )

    fallback_fn = lambda: _build_grounded_specialist_answer(  # noqa: E731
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

    return {
        "target_run": target_run,
        "findings": findings,
        "pack": pack,
        "ci_data": ci_data,
        "timeline_data": timeline_data,
        "raw_diff": raw_diff,
        "question_text": question_text,
        "effective_lang": effective_lang,
        "ctx_finding_ids": ctx_finding_ids,
        "ctx_files": ctx_files,
        "ctx_ci_checks": ctx_ci_checks,
        "context_labels": context_labels,
        "history_messages": [serialize_copilot_message(m) for m in history_rows],
        "llm": llm,
        "model_name": model_name,
        "toolkit": toolkit,
        "fallback_fn": fallback_fn,
    }


@router.get("/{pr_id}/copilot/messages")
async def list_copilot_messages(
    pr_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Return persisted unarchived multi-turn Copilot conversation history & capabilities for a PR."""
    pr, repo = await _load_authorized_pr(pr_id, user, session)
    rows = list(
        (
            await session.execute(
                select(CopilotMessage)
                .where(
                    CopilotMessage.repository_id == repo.id,
                    CopilotMessage.pr_number == pr.pr_number,
                    CopilotMessage.archived_at.is_(None),
                )
                .order_by(CopilotMessage.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    ws = await _resolve_pr_workspace(session, repository_id=repo.id, pr_number=pr.pr_number)
    wt_exists = bool(ws and ws.worktree_path and Path(ws.worktree_path).exists())  # noqa: ASYNC240
    sandbox_capable = bool(
        wt_exists or (ws and ws.container_id and ws.driver == "docker_isolated_pod")
    )
    return {
        "messages": [serialize_copilot_message(r) for r in rows],
        "worktree_available": wt_exists,
        "sandbox_capable": sandbox_capable,
    }


@router.delete("/{pr_id}/copilot/messages")
async def clear_copilot_messages(
    pr_id: str,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Soft-archive the active Copilot thread for a PR (non-destructive Clear Thread)."""
    pr, repo = await _load_authorized_pr(pr_id, user, session)
    rows = list(
        (
            await session.execute(
                select(CopilotMessage).where(
                    CopilotMessage.repository_id == repo.id,
                    CopilotMessage.pr_number == pr.pr_number,
                    CopilotMessage.archived_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    for r in rows:
        r.archived_at = now
    await session.flush()
    return {"ok": True, "archived_count": len(rows)}


async def run_copilot_ask_turn(
    *,
    pr_id: str,
    req: AskPullRequestQuestionPayload,
    request: Request,
    user: User,
    container: AppContainer,
    session: AsyncSession,
) -> dict[str, Any]:
    """Execute one persisted multi-turn Copilot Q&A turn (used by non-streaming `POST /ask`)."""
    enforce_llm_rate_limit(
        request,
        user_id=user.id,
        tier="interactive",
        endpoint="pr_ask",
        limit_rpm=container.settings.llm_interactive_rpm,
    )
    pr, repo = await _load_authorized_pr(pr_id, user, session)
    ctx = await _load_copilot_context(
        session=session, container=container, pr=pr, repo=repo, req=req
    )
    target_run: ReviewRun | None = ctx["target_run"]

    user_msg = CopilotMessage(
        repository_id=repo.id,
        pr_number=pr.pr_number,
        review_run_id=target_run.id if target_run else None,
        tenant_id=repo.tenant_id,
        role="user",
        author_login=user.github_login,
        content_markdown=ctx["question_text"],
        response_language=ctx["effective_lang"],
        context_labels_json=ctx["context_labels"],
        sandbox_used=bool(req.allow_sandbox),
    )
    session.add(user_msg)

    q_event: dict[str, Any] | None = None
    if target_run is not None:
        q_event = await container.event_bus.emit(
            session,
            review_run_id=target_run.id,
            tenant_id=repo.tenant_id,
            event_type="user_question",
            agent_name=f"@{user.github_login}",
            title=ctx["question_text"],
            payload={
                "asked_by": user.github_login,
                "context_labels": ctx["context_labels"],
                "response_language": ctx["effective_lang"],
            },
        )
    await session.flush()

    agent = CopilotAgentService()
    done_payload: dict[str, Any] = {
        "answer_markdown": "",
        "model": ctx["model_name"],
        "tool_calls": [],
        "sandbox_used": False,
    }
    async for ev_name, ev_data in agent.stream_turn(
        question=ctx["question_text"],
        repo_full_name=repo.full_name,
        pr_number=pr.pr_number,
        pr_title=pr.title,
        pack_name=ctx["pack"].manifest.name,
        asker_login=user.github_login,
        response_language=ctx["effective_lang"],
        history_messages=ctx["history_messages"],
        findings=ctx["findings"],
        ci_summary=ctx["ci_data"],
        timeline=ctx["timeline_data"],
        raw_diff=ctx["raw_diff"],
        context_finding_ids=ctx["ctx_finding_ids"],
        context_files=ctx["ctx_files"],
        context_ci_checks=ctx["ctx_ci_checks"],
        toolkit=ctx["toolkit"],
        llm=ctx["llm"],
        model_name=ctx["model_name"],
        fallback_answer_fn=ctx["fallback_fn"],
    ):
        if ev_name == "done":
            done_payload = ev_data

    assistant_msg = CopilotMessage(
        repository_id=repo.id,
        pr_number=pr.pr_number,
        review_run_id=target_run.id if target_run else None,
        tenant_id=repo.tenant_id,
        role="assistant",
        author_login="chief_reviewer",
        content_markdown=str(done_payload.get("answer_markdown") or ""),
        model_used=str(done_payload.get("model") or ctx["model_name"]),
        response_language=ctx["effective_lang"],
        tool_calls_json=list(done_payload.get("tool_calls") or []),
        sandbox_used=bool(done_payload.get("sandbox_used")),
    )
    session.add(assistant_msg)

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
                if ctx["effective_lang"] == "en"
                else f"回复 @{user.github_login} 的技术追问"
            ),
            payload={
                "answer_markdown": assistant_msg.content_markdown,
                "model": assistant_msg.model_used,
                "response_language": ctx["effective_lang"],
                "tool_calls": assistant_msg.tool_calls_json,
            },
        )
    await session.flush()

    return {
        "ok": True,
        "model": assistant_msg.model_used,
        "answer_markdown": assistant_msg.content_markdown,
        "tool_calls": assistant_msg.tool_calls_json,
        "sandbox_used": assistant_msg.sandbox_used,
        "user_message": serialize_copilot_message(user_msg),
        "assistant_message": serialize_copilot_message(assistant_msg),
        "question_event": q_event,
        "reply_event": r_event,
    }


@router.post("/{pr_id}/ask/stream")
async def stream_copilot_ask(
    pr_id: str,
    req: AskPullRequestQuestionPayload,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    container: Annotated[AppContainer, Depends(get_container)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> StreamingResponse:
    """Stream live Agentic Copilot tool steps and answer tokens via SSE while persisting multi-turn history."""
    enforce_llm_rate_limit(
        request,
        user_id=user.id,
        tier="interactive",
        endpoint="pr_ask",
        limit_rpm=container.settings.llm_interactive_rpm,
    )
    pr, repo = await _load_authorized_pr(pr_id, user, session)
    ctx = await _load_copilot_context(
        session=session, container=container, pr=pr, repo=repo, req=req
    )
    target_run: ReviewRun | None = ctx["target_run"]
    target_run_id = target_run.id if target_run else None
    repo_id = repo.id
    repo_tenant_id = repo.tenant_id
    repo_full_name = repo.full_name
    pr_number = pr.pr_number
    pr_title = pr.title
    pack_name = ctx["pack"].manifest.name
    asker_login = user.github_login

    # Persist user message immediately before starting stream
    async with container.db.session() as write_sess:
        user_msg = CopilotMessage(
            repository_id=repo_id,
            pr_number=pr_number,
            review_run_id=target_run_id,
            tenant_id=repo_tenant_id,
            role="user",
            author_login=asker_login,
            content_markdown=ctx["question_text"],
            response_language=ctx["effective_lang"],
            context_labels_json=ctx["context_labels"],
            sandbox_used=bool(req.allow_sandbox),
        )
        write_sess.add(user_msg)
        if target_run_id is not None:
            await container.event_bus.emit(
                write_sess,
                review_run_id=target_run_id,
                tenant_id=repo_tenant_id,
                event_type="user_question",
                agent_name=f"@{asker_login}",
                title=ctx["question_text"],
                payload={
                    "asked_by": asker_login,
                    "context_labels": ctx["context_labels"],
                    "response_language": ctx["effective_lang"],
                },
            )
        await write_sess.flush()
        user_msg_dict = serialize_copilot_message(user_msg)

    async def _sse_generator():
        agent = CopilotAgentService()
        try:
            async for ev_name, ev_data in agent.stream_turn(
                question=ctx["question_text"],
                repo_full_name=repo_full_name,
                pr_number=pr_number,
                pr_title=pr_title,
                pack_name=pack_name,
                asker_login=asker_login,
                response_language=ctx["effective_lang"],
                history_messages=ctx["history_messages"],
                findings=ctx["findings"],
                ci_summary=ctx["ci_data"],
                timeline=ctx["timeline_data"],
                raw_diff=ctx["raw_diff"],
                context_finding_ids=ctx["ctx_finding_ids"],
                context_files=ctx["ctx_files"],
                context_ci_checks=ctx["ctx_ci_checks"],
                toolkit=ctx["toolkit"],
                llm=ctx["llm"],
                model_name=ctx["model_name"],
                fallback_answer_fn=ctx["fallback_fn"],
            ):
                if ev_name == "done":
                    async with container.db.session() as save_sess:
                        assistant_msg = CopilotMessage(
                            repository_id=repo_id,
                            pr_number=pr_number,
                            review_run_id=target_run_id,
                            tenant_id=repo_tenant_id,
                            role="assistant",
                            author_login="chief_reviewer",
                            content_markdown=str(ev_data.get("answer_markdown") or ""),
                            model_used=str(ev_data.get("model") or ctx["model_name"]),
                            response_language=ctx["effective_lang"],
                            tool_calls_json=list(ev_data.get("tool_calls") or []),
                            sandbox_used=bool(ev_data.get("sandbox_used")),
                        )
                        save_sess.add(assistant_msg)
                        if target_run_id is not None:
                            await container.event_bus.emit(
                                save_sess,
                                review_run_id=target_run_id,
                                tenant_id=repo_tenant_id,
                                event_type="agent_reply",
                                agent_name="chief_reviewer",
                                title=(
                                    f"Reply to @{asker_login}"
                                    if ctx["effective_lang"] == "en"
                                    else f"回复 @{asker_login} 的技术追问"
                                ),
                                payload={
                                    "answer_markdown": assistant_msg.content_markdown,
                                    "model": assistant_msg.model_used,
                                    "response_language": ctx["effective_lang"],
                                    "tool_calls": assistant_msg.tool_calls_json,
                                },
                            )
                        await save_sess.flush()
                        assistant_msg_dict = serialize_copilot_message(assistant_msg)
                    done_out = {
                        **ev_data,
                        "user_message": user_msg_dict,
                        "assistant_message": assistant_msg_dict,
                    }
                    yield format_sse_event("done", done_out)
                else:
                    yield format_sse_event(ev_name, ev_data)
        except Exception as exc:
            logger.exception("Copilot SSE stream error for %s#%d: %s", repo_full_name, pr_number, exc)
            yield format_sse_event("error", {"detail": str(exc)[:300]})

    return StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/{pr_id}/verifications/accept")
async def accept_verified_fixed_findings(
    pr_id: str,
    req: AcceptVerificationsRequest,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    """Human-confirmed batch transition of verified-fixed prior findings to `ADDRESSED`."""
    pr, repo = await _load_authorized_pr(pr_id, user, session)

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
    run_ids = {r.id for r in runs}
    if not run_ids:
        raise HTTPException(status_code=404, detail="No review runs found for this PR")

    target_ids = list(dict.fromkeys(fid.strip() for fid in req.finding_ids if fid.strip()))
    if not target_ids:
        raise HTTPException(status_code=400, detail="finding_ids cannot be empty")

    findings = list(
        (
            await session.execute(
                select(ReviewFinding).where(
                    ReviewFinding.id.in_(target_ids),
                    ReviewFinding.review_run_id.in_(run_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    if not findings:
        raise HTTPException(status_code=404, detail="No matching findings found on this PR")

    now = datetime.now(UTC)
    note_text = req.note.strip() or "Confirmed fixed via Round-over-Round verification."
    accepted_ids: list[str] = []
    for f in findings:
        f.resolution_status = FindingResolutionStatus.ADDRESSED.value
        f.resolution_note = note_text
        f.resolved_by_login = user.github_login
        f.resolved_at = now
        accepted_ids.append(f.id)

    # Sync `prior_resolution_status` inside the active review run's `prior_verifications_json`
    active_run = (
        next((r for r in runs if r.id == req.run_id), runs[0])
        if req.run_id
        else runs[0]
    )
    accepted_set = set(accepted_ids)
    updated_matrix: list[dict[str, Any]] = []
    for item in active_run.prior_verifications_json or []:
        if isinstance(item, dict):
            row = dict(item)
            if str(row.get("prior_finding_id") or "") in accepted_set:
                row["prior_resolution_status"] = FindingResolutionStatus.ADDRESSED.value
            updated_matrix.append(row)
    active_run.prior_verifications_json = updated_matrix

    await record_audit_event(
        session,
        actor=user,
        action="verifications_accept_batch",
        resource_type="pull_request",
        resource_id=pr.id,
        summary=f"Accepted {len(accepted_ids)} verified-fixed prior finding(s) as ADDRESSED on {repo.full_name}#{pr.pr_number}",
        metadata={
            "pr_number": pr.pr_number,
            "run_id": active_run.id,
            "accepted_finding_ids": accepted_ids,
        },
        ip_address=request.client.host if request.client else None,
    )
    await session.flush()

    return {
        "ok": True,
        "accepted_count": len(accepted_ids),
        "accepted_finding_ids": accepted_ids,
        "prior_verifications": updated_matrix,
    }
