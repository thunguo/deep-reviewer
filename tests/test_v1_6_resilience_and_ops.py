"""v1.6 Milestone 3 tests: ResilientChatModel failover + DeepAgents compatibility, data retention pruning, and audit trail."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from deepagents import create_deep_agent
from deepreviewer_api.main import create_app
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from reviewer_core.agent.model_router import ModelRouterFactory, ResilientChatModel
from reviewer_core.config import Settings
from reviewer_core.persistence import (
    DatabaseManager,
    InstanceConfig,
    NotificationChannel,
    NotificationDelivery,
    PatrolReport,
    Repository,
    ReviewFinding,
    ReviewRun,
    ReviewStatus,
    TraceEvent,
    User,
    UserRole,
    prune_expired_operational_data,
    query_audit_logs,
    record_audit_event,
)
from reviewer_core.security import create_session_token

PG_ADMIN = "postgresql://deepreviewer:deepreviewer@localhost:5432/postgres"
DB_OPS = "deepreviewer_v16_ops_test"
SA_OPS = f"postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/{DB_OPS}"


def _reset_db(name: str = DB_OPS) -> None:
    with psycopg.connect(PG_ADMIN, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(f"DROP DATABASE IF EXISTS {name}")
        conn.execute(f"CREATE DATABASE {name}")


class _FailingChatModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "failing-mock"

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        raise RuntimeError("HTTP 429 upstream rate limit exceeded")

    async def _agenerate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        raise RuntimeError("HTTP 503 primary provider outage")


class _HealthyFallbackModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "healthy-fallback-mock"

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="fallback-sync-ok"))])

    async def _agenerate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="fallback-async-ok"))])


@pytest.mark.asyncio
async def test_resilient_chat_model_failover_and_deepagents_compatibility() -> None:
    triggered: list[tuple[str, str, str]] = []
    resilient = ResilientChatModel(
        primary=_FailingChatModel(),
        fallback=_HealthyFallbackModel(),
        primary_label="anthropic:claude-sonnet-4",
        fallback_label="openai:gpt-4.1",
        on_fallback=lambda p, f, e: triggered.append((p, f, str(e))),
    )
    assert isinstance(resilient, BaseChatModel)

    resp = await resilient.ainvoke([HumanMessage(content="Review this diff")])
    assert resp.content == "fallback-async-ok"
    assert len(triggered) == 1
    assert triggered[0][0] == "anthropic:claude-sonnet-4"
    assert triggered[0][1] == "openai:gpt-4.1"

    # Verify ModelRouterFactory builds a ResilientChatModel accepted by `create_deep_agent`
    settings = Settings()
    factory = ModelRouterFactory.from_settings(
        settings,
        provider_preset="openai",
        tenant_api_key="sk-primary-test",
        llm_tier="balanced",
        fallback_provider_preset="deepseek",
        fallback_api_key="sk-fallback-test",
        fallback_tier="economy",
    )
    assert factory.has_fallback is True
    model = factory.build_model("chief_reviewer")
    assert isinstance(model, ResilientChatModel)
    agent = create_deep_agent(model=model, tools=[])
    assert agent is not None


@pytest.mark.asyncio
async def test_retention_pruning_preserves_findings_and_audit_logs_api() -> None:
    _reset_db()
    settings = Settings(
        database_url=SA_OPS,
        enable_dbos=False,
        sandbox_driver="local_worktree",
    )
    db = DatabaseManager(SA_OPS)
    await db.create_tables()

    old_ts = datetime.now(UTC) - timedelta(days=120)
    recent_ts = datetime.now(UTC) - timedelta(days=5)

    async with db.session() as s:
        admin = User(github_id=88001, github_login="ops-admin", role=UserRole.ADMIN.value)
        s.add(admin)
        await s.flush()
        admin_id = admin.id

        s.add(InstanceConfig(id="default", onboarding_completed=True, retention_days=90))
        repo = Repository(
            tenant_id=admin.id,
            owner="acme",
            name="core",
            full_name="acme/core",
            default_branch="main",
        )
        s.add(repo)
        await s.flush()

        old_run = ReviewRun(
            id=str(uuid.uuid4()),
            tenant_id=admin.id,
            repository_id=repo.id,
            pr_number=10,
            pr_title="Old PR",
            pr_author="dev",
            pr_url="https://github.com/acme/core/pull/10",
            base_branch="main",
            status=ReviewStatus.COMPLETED.value,
            raw_diff="diff --git a/x.go b/x.go\n+old huge diff",
            created_at=old_ts,
        )
        recent_run = ReviewRun(
            id=str(uuid.uuid4()),
            tenant_id=admin.id,
            repository_id=repo.id,
            pr_number=11,
            pr_title="Recent PR",
            pr_author="dev",
            pr_url="https://github.com/acme/core/pull/11",
            base_branch="main",
            status=ReviewStatus.COMPLETED.value,
            raw_diff="diff --git a/y.go b/y.go\n+recent diff",
            created_at=recent_ts,
        )
        s.add_all([old_run, recent_run])
        await s.flush()

        # Finding on old run MUST survive retention pruning
        finding = ReviewFinding(
            review_run_id=old_run.id,
            tenant_id=admin.id,
            rule_id="SEC-001",
            severity="P0",
            title="Keep finding forever",
            body_markdown="Analytics rely on findings",
            created_at=old_ts,
        )
        s.add(finding)
        s.add_all([
            TraceEvent(review_run_id=old_run.id, tenant_id=admin.id, event_type="STEP", title="old", created_at=old_ts),
            TraceEvent(review_run_id=recent_run.id, tenant_id=admin.id, event_type="STEP", title="new", created_at=recent_ts),
            PatrolReport(tenant_id=admin.id, repository_id=repo.id, patrol_date="2025-01-01", created_at=old_ts),
            PatrolReport(tenant_id=admin.id, repository_id=repo.id, patrol_date="2026-12-25", created_at=recent_ts),
        ])
        ch = NotificationChannel(name="ops", channel_type="slack", encrypted_target_url="enc")
        s.add(ch)
        await s.flush()
        s.add(
            NotificationDelivery(
                channel_id=ch.id,
                idempotency_key="old-deliv",
                event_type="patrol_summary",
                status="SENT",
                created_at=old_ts,
            )
        )
        await record_audit_event(
            s,
            action="PR_MERGED",
            actor=admin,
            resource_type="pull_request",
            resource_id="10",
            summary="Merged PR #10",
        )

    # Verify retention pruning directly
    async with db.session() as s:
        res = await prune_expired_operational_data(s)
        assert res.trace_events_deleted == 1
        assert res.notification_deliveries_deleted == 1
        assert res.patrol_reports_deleted == 1
        assert res.review_diffs_cleared == 1

        # Findings & recent diff preserved!
        kept_finding = await s.get(ReviewFinding, finding.id)
        assert kept_finding is not None
        kept_recent = await s.get(ReviewRun, recent_run.id)
        assert kept_recent is not None and kept_recent.raw_diff != ""
        cleared_old = await s.get(ReviewRun, old_run.id)
        assert cleared_old is not None and cleared_old.raw_diff == ""

        logs = await query_audit_logs(s, action="PR_MERGED")
        assert len(logs) == 1
        assert logs[0]["actor_login"] == "ops-admin"
    await db.close()

    # Verify HTTP endpoints: POST /api/settings/retention/prune & GET /api/admin/audit-logs
    jwt_token = create_session_token(
        user_id=admin_id,
        github_login="ops-admin",
        secret_key=settings.app_secret_key,
    )
    app = create_app(settings=settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {jwt_token}"},
        ) as client:
            prune_resp = await client.post("/api/settings/retention/prune")
            assert prune_resp.status_code == 200
            assert prune_resp.json()["ok"] is True

            audit_resp = await client.get("/api/admin/audit-logs")
            assert audit_resp.status_code == 200
            actions = [row["action"] for row in audit_resp.json()["logs"]]
            assert "RETENTION_PRUNED" in actions
            assert "PR_MERGED" in actions
