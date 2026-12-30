"""Dual-channel observability: OpenTelemetry + Langfuse/LangSmith callbacks + live SSE TraceEventBus."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
import types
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


def _ensure_langchain_v1_compat_shims() -> None:
    """Register thin sys.modules aliases so Langfuse v2 works seamlessly with LangChain 1.x.

    LangChain 1.x moved callbacks/schema/load modules into langchain_core, whereas
    langfuse==2.x still imports the legacy `langchain.*` paths.
    """
    import langchain_core.agents as lc_agents
    import langchain_core.callbacks.base as lc_callbacks_base
    import langchain_core.documents as lc_documents
    import langchain_core.load.serializable as lc_serializable

    for parent_name in ("langchain.callbacks", "langchain.schema", "langchain.load"):
        if parent_name not in sys.modules:
            sys.modules[parent_name] = types.ModuleType(parent_name)

    sys.modules.setdefault("langchain.callbacks.base", lc_callbacks_base)
    sys.modules.setdefault("langchain.schema.agent", lc_agents)
    sys.modules.setdefault("langchain.schema.document", lc_documents)
    sys.modules.setdefault("langchain.load.serializable", lc_serializable)


def build_tracing_callbacks(
    settings: Settings,
    *,
    langfuse_enabled_override: bool | None = None,
    langsmith_enabled_override: bool | None = None,
    trace_name: str | None = None,
    session_id: str | None = None,
    user_id: str | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> list[Any]:
    """Build LangChain/LangGraph tracing callbacks for Langfuse (v2 REST or v3+ OTel) and/or LangSmith."""
    callbacks: list[Any] = []
    use_langfuse = settings.langfuse_enabled if langfuse_enabled_override is None else langfuse_enabled_override
    if use_langfuse and settings.langfuse_public_key and settings.langfuse_secret_key:
        host = settings.langfuse_host.rstrip("/")
        os.environ.setdefault("LANGFUSE_PUBLIC_KEY", settings.langfuse_public_key)
        os.environ.setdefault("LANGFUSE_SECRET_KEY", settings.langfuse_secret_key)
        os.environ.setdefault("LANGFUSE_HOST", host)
        handler: Any | None = None
        try:
            # Langfuse Python SDK v2 (compatible with lightweight PostgreSQL-only langfuse/langfuse:2)
            _ensure_langchain_v1_compat_shims()
            from langfuse.callback import CallbackHandler as V2CallbackHandler

            handler_kwargs: dict[str, Any] = {
                "public_key": settings.langfuse_public_key,
                "secret_key": settings.langfuse_secret_key,
                "host": host,
            }
            if trace_name:
                handler_kwargs["trace_name"] = trace_name
            if session_id:
                handler_kwargs["session_id"] = session_id
            if user_id:
                handler_kwargs["user_id"] = user_id
            if tags:
                handler_kwargs["tags"] = tags
            if metadata:
                handler_kwargs["metadata"] = metadata
            handler = V2CallbackHandler(**handler_kwargs)
            logger.info("Enabled Langfuse v2 tracing callback -> %s (trace=%s)", host, trace_name or "default")
        except ImportError:
            try:
                # Langfuse Python SDK v3+ fallback (OTel ingestion)
                from langfuse.langchain import CallbackHandler as V3CallbackHandler

                handler = V3CallbackHandler()
                logger.info("Enabled Langfuse v3+ OTel tracing callback -> %s", host)
            except Exception as exc:
                logger.warning("Failed to initialize Langfuse v3+ callback: %s", exc)
        except Exception as exc:
            logger.warning("Failed to initialize Langfuse callback: %s", exc)
        if handler is not None:
            callbacks.append(handler)

    use_langsmith = settings.langsmith_tracing if langsmith_enabled_override is None else langsmith_enabled_override
    if use_langsmith and settings.langsmith_api_key:
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key
        os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
        logger.info("Enabled LangSmith tracing for project %s", settings.langsmith_project)

    return callbacks


def flush_tracing_callbacks(callbacks: list[Any]) -> None:
    """Safely flush any buffered spans/events in tracing callbacks (e.g., Langfuse)."""
    for cb in callbacks:
        flush_fn = getattr(cb, "flush", None)
        if callable(flush_fn):
            try:
                flush_fn()
            except Exception as exc:
                logger.debug("Tracing callback flush failed: %s", exc)


def extract_langfuse_trace_url(
    callbacks: list[Any],
    *,
    internal_host: str = "",
    public_base_url: str = "",
) -> str | None:
    """Extract the browser-accessible Langfuse trace URL from a Langfuse CallbackHandler if available."""
    for cb in callbacks:
        get_url = getattr(cb, "get_trace_url", None)
        if callable(get_url):
            try:
                raw_url = str(get_url() or "").strip()
            except Exception:
                raw_url = ""
            if raw_url:
                if public_base_url and internal_host and raw_url.startswith(internal_host.rstrip("/")):
                    return public_base_url.rstrip("/") + raw_url[len(internal_host.rstrip("/")) :]
                return raw_url
    return None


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
                if item.get("event_type") in {"completed", "failed", "cancelled"}:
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
                if event.get("event_type") in {"completed", "failed", "cancelled"}:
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
