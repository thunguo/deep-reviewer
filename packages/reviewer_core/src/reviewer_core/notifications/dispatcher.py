"""Idempotent outbound notification dispatcher backed by `NotificationDelivery.idempotency_key`."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from reviewer_core.notifications.formatters import (
    NotificationEvent,
    build_notification_request,
)
from reviewer_core.persistence import NotificationChannel, NotificationDelivery
from reviewer_core.security import TokenCipher

logger = logging.getLogger(__name__)


def build_web_deep_link(web_base_url: str, path: str = "/") -> str:
    """Build a canonical DeepReviewer web UI deep-link URL without duplicate slashes."""
    base = (web_base_url or "http://localhost:3000").strip().rstrip("/")
    clean_path = "/" + path.lstrip("/") if path else "/"
    return f"{base}{clean_path}"


class NotificationDispatcher:
    """Delivers high-signal events to configured Slack/Discord/Feishu/Telegram/Webhook channels with strict idempotency."""

    def __init__(self, *, cipher: TokenCipher, timeout_seconds: float = 10.0) -> None:
        self.cipher = cipher
        self.timeout_seconds = timeout_seconds

    async def _deliver_to_channel(
        self,
        session: AsyncSession,
        *,
        channel: NotificationChannel,
        event: NotificationEvent,
        idempotency_key: str,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        # Strict idempotency check per (channel_id, idempotency_key)
        per_channel_key = f"{channel.id}:{idempotency_key}"
        existing = (
            await session.execute(
                select(NotificationDelivery)
                .where(NotificationDelivery.idempotency_key == per_channel_key)
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {
                "channel_id": channel.id,
                "channel_name": channel.name,
                "status": "SKIPPED_DUPLICATE",
                "delivery_id": existing.id,
                "http_status": existing.http_status,
            }

        target_url = self.cipher.decrypt(
            channel.encrypted_target_url, associated_data=f"notify:{channel.id}"
        )
        signing_secret = (
            self.cipher.decrypt(
                channel.encrypted_signing_secret, associated_data=f"notify-sec:{channel.id}"
            )
            if channel.encrypted_signing_secret
            else None
        )
        payload, headers = build_notification_request(
            channel.channel_type, event, signing_secret=signing_secret
        )

        # For generic HMAC webhooks, send the exact canonical JSON string that was signed
        raw_body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")

        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=self.timeout_seconds)
        delivery_status = "FAILED"
        http_status: int | None = None
        err_msg: str | None = None
        try:
            resp = await client.post(target_url, content=raw_body, headers=headers)
            http_status = resp.status_code
            if 200 <= resp.status_code < 300:
                delivery_status = "SENT"
            else:
                err_msg = f"HTTP {resp.status_code}: {resp.text[:240]}"
        except Exception as exc:
            err_msg = str(exc)[:300]
            logger.warning(
                "Notification delivery failed for channel %s (%s): %s",
                channel.name,
                channel.channel_type,
                err_msg,
            )
        finally:
            if owns_client:
                await client.aclose()

        delivery = NotificationDelivery(
            channel_id=channel.id,
            event_type=event.event_type,
            idempotency_key=per_channel_key,
            status=delivery_status,
            http_status=http_status,
            error_message=err_msg,
        )
        session.add(delivery)
        await session.flush()
        return {
            "channel_id": channel.id,
            "channel_name": channel.name,
            "channel_type": channel.channel_type,
            "status": delivery_status,
            "delivery_id": delivery.id,
            "http_status": http_status,
            "error_message": err_msg,
        }

    async def dispatch_event(
        self,
        session: AsyncSession,
        *,
        event: NotificationEvent,
        idempotency_key: str,
        repository_id: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> list[dict[str, Any]]:
        """Fan out `event` to all matching enabled channels (global + repository-scoped)."""
        stmt = select(NotificationChannel).where(NotificationChannel.enabled.is_(True))
        if repository_id:
            stmt = stmt.where(
                or_(
                    NotificationChannel.repository_id.is_(None),
                    NotificationChannel.repository_id == repository_id,
                )
            )
        else:
            stmt = stmt.where(NotificationChannel.repository_id.is_(None))

        channels = list((await session.execute(stmt)).scalars().all())
        results: list[dict[str, Any]] = []
        for ch in channels:
            subscribed = set(ch.events_json or [])
            if event.event_type != "test" and event.event_type not in subscribed:
                continue
            res = await self._deliver_to_channel(
                session,
                channel=ch,
                event=event,
                idempotency_key=idempotency_key,
                http_client=http_client,
            )
            results.append(res)
        return results

    async def send_test_notification(
        self,
        session: AsyncSession,
        *,
        channel: NotificationChannel,
        web_base_url: str = "http://localhost:3000",
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Send an immediate test message to verify webhook connectivity."""
        import uuid

        event = NotificationEvent(
            event_type="test",
            title="DeepReviewer Test Notification",
            summary="Connectivity check succeeded! High-signal review drafts, daily patrol summaries, and budget alerts will be delivered here.",
            url=build_web_deep_link(web_base_url, "/settings/notifications"),
            severity="info",
            fields={"Channel": channel.name, "Type": channel.channel_type},
        )
        return await self._deliver_to_channel(
            session,
            channel=channel,
            event=event,
            idempotency_key=f"test:{uuid.uuid4()}",
            http_client=http_client,
        )
