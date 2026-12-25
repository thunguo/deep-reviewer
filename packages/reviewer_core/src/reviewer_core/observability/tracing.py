"""Dual-channel observability: OpenTelemetry + Langfuse/LangSmith callbacks + live SSE TraceEventBus."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections import defaultdict
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from opentelemetry import trace as otel_trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewer_core.config import Settings
from reviewer_core.persistence.models import TraceEvent

logger = logging.getLogger(__name__)

_OTEL_INITIALIZED = False


def init_opentelemetry(service_name: str = "deepreviewer") -> otel_trace.Tracer:
    """Initialize global OpenTelemetry TracerProvider once."""
    global _OTEL_INITIALIZED
    if not _OTEL_INITIALIZED:
        provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        otel_trace.set_tracer_provider(provider)
        _OTEL_INITIALIZED = True
    return otel_trace.get_tracer(service_name)


def build_tracing_callbacks(
    settings: Settings,
    *,
    langfuse_enabled_override: bool | None = None,
    langsmith_enabled_override: bool | None = None,
) -> list[Any]:
    """Build LangChain/LangGraph tracing callbacks for Langfuse (MIT) and/or LangSmith."""
    callbacks: list[Any] = []
    use_langfuse = settings.langfuse_enabled if langfuse_enabled_override is None else langfuse_enabled_override
    if use_langfuse and settings.langfuse_public_key and settings.langfuse_secret_key:
        try:
            os.environ.setdefault("LANGFUSE_PUBLIC_KEY", settings.langfuse_public_key)
            os.environ.setdefault("LANGFUSE_SECRET_KEY", settings.langfuse_secret_key)
            os.environ.setdefault("LANGFUSE_HOST", settings.langfuse_host)
            from langfuse.langchain import CallbackHandler

            callbacks.append(CallbackHandler())
            logger.info("Enabled Langfuse OpenTelemetry tracing callback -> %s", settings.langfuse_host)
        except Exception as exc:
            logger.warning("Failed to initialize Langfuse callback: %s", exc)

    use_langsmith = settings.langsmith_tracing if langsmith_enabled_override is None else langsmith_enabled_override
    if use_langsmith and settings.langsmith_api_key:
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key
        os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
        logger.info("Enabled LangSmith tracing for project %s", settings.langsmith_project)

    return callbacks


class TraceEventBus:
    """In-process pub/sub + immediately committed PostgreSQL durable trace event recorder for SSE."""

    def __init__(self, db: Any | None = None) -> None:
        self._db = db
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = defaultdict(list)

    async def emit(
        self,
        session: AsyncSession | None,
        *,
        review_run_id: str,
        tenant_id: str,
        event_type: str,
        agent_name: str,
        title: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ts = datetime.now(UTC)
        event_dict: dict[str, Any] = {
            "id": None,
            "review_run_id": review_run_id,
            "event_type": event_type,
            "agent_name": agent_name,
            "title": title,
            "payload": payload or {},
            "created_at": ts.isoformat(),
        }
        persisted_independently = False
        if self._db is not None:
            try:
                async with self._db.session() as trace_sess:
                    row = TraceEvent(
                        review_run_id=review_run_id,
                        tenant_id=tenant_id,
                        event_type=event_type,
                        agent_name=agent_name,
                        title=title,
                        payload_json=payload or {},
                        created_at=ts,
                    )
                    trace_sess.add(row)
                    await trace_sess.flush()
                    event_dict["id"] = row.id
                persisted_independently = True
            except Exception as exc:
                logger.debug(
                    "Independent trace commit fallback to caller session for %s: %s",
                    review_run_id,
                    exc,
                )

        if not persisted_independently and session is not None:
            row = TraceEvent(
                review_run_id=review_run_id,
                tenant_id=tenant_id,
                event_type=event_type,
                agent_name=agent_name,
                title=title,
                payload_json=payload or {},
                created_at=ts,
            )
            session.add(row)
            await session.flush()
            event_dict["id"] = row.id

        for queue in list(self._subscribers.get(review_run_id, [])):
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(event_dict)
        return event_dict

    async def subscribe(
        self,
        review_run_id: str,
        *,
        history: list[dict[str, Any]] | None = None,
        heartbeat_seconds: float = 15.0,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield persisted history first, then stream live events until terminal event or client disconnect."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        self._subscribers[review_run_id].append(queue)
        seen_ids: set[int] = set()
        try:
            for item in history or []:
                if item.get("id") is not None:
                    seen_ids.add(int(item["id"]))
                yield item
                if item.get("event_type") in {"completed", "failed"}:
                    return

            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                except TimeoutError:
                    yield {"event_type": "heartbeat", "title": "keepalive", "payload": {}}
                    continue
                if event.get("id") is not None and int(event["id"]) in seen_ids:
                    continue
                yield event
                if event.get("event_type") in {"completed", "failed"}:
                    return
        finally:
            subs = self._subscribers.get(review_run_id)
            if subs and queue in subs:
                subs.remove(queue)
            if subs is not None and not subs:
                self._subscribers.pop(review_run_id, None)

    @staticmethod
    async def fetch_history(session: AsyncSession, review_run_id: str, tenant_id: str) -> list[dict[str, Any]]:
        stmt = (
            select(TraceEvent)
            .where(TraceEvent.review_run_id == review_run_id, TraceEvent.tenant_id == tenant_id)
            .order_by(TraceEvent.id.asc())
        )
        rows = (await session.execute(stmt)).scalars().all()
        return [
            {
                "id": r.id,
                "review_run_id": r.review_run_id,
                "event_type": r.event_type,
                "agent_name": r.agent_name,
                "title": r.title,
                "payload": r.payload_json or {},
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
