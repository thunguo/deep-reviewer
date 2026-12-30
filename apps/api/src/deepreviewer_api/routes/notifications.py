"""Admin CRUD & 1-click test endpoints for outbound notification channels (`/api/notifications/*`)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from reviewer_core.notifications import NotificationDispatcher
from reviewer_core.persistence import NotificationChannel, NotificationDelivery, User
from reviewer_core.security import SSRFBlockedError, validate_outbound_webhook_url
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deepreviewer_api.deps import (
    AppContainer,
    get_container,
    get_db_session,
    require_admin,
)

router = APIRouter(prefix="/api/notifications", tags=["notifications"])

VALID_EVENTS = {"review_draft_ready", "patrol_summary", "budget_alert"}


class CreateNotificationChannelRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    channel_type: Literal["slack", "discord", "feishu", "telegram", "webhook"]
    target_url: str = Field(min_length=8, max_length=2000)
    signing_secret: str | None = None
    repository_id: str | None = None
    events: list[str] = Field(
        default_factory=lambda: ["review_draft_ready", "patrol_summary", "budget_alert"]
    )
    enabled: bool = True


class UpdateNotificationChannelRequest(BaseModel):
    name: str | None = None
    target_url: str | None = None
    signing_secret: str | None = None
    events: list[str] | None = None
    enabled: bool | None = None


def _serialize_channel(ch: NotificationChannel) -> dict[str, Any]:
    return {
        "id": ch.id,
        "repository_id": ch.repository_id,
        "name": ch.name,
        "channel_type": ch.channel_type,
        "has_target_url": bool(ch.encrypted_target_url),
        "has_signing_secret": bool(ch.encrypted_signing_secret),
        "events": list(ch.events_json or []),
        "enabled": bool(ch.enabled),
        "created_at": ch.created_at.isoformat(),
        "updated_at": ch.updated_at.isoformat(),
    }


@router.get("/channels")
async def list_notification_channels(
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    rows = list(
        (
            await session.execute(
                select(NotificationChannel).order_by(NotificationChannel.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return {"channels": [_serialize_channel(r) for r in rows]}


@router.post("/channels")
async def create_notification_channel(
    body: CreateNotificationChannelRequest,
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    try:
        clean_url = validate_outbound_webhook_url(
            body.target_url,
            allow_private=container.settings.allow_private_webhook_targets,
            resolve_dns=False,
        )
    except SSRFBlockedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    filtered_events = [e for e in body.events if e in VALID_EVENTS] or list(VALID_EVENTS)
    ch = NotificationChannel(
        repository_id=body.repository_id,
        name=body.name.strip(),
        channel_type=body.channel_type,
        encrypted_target_url="",
        events_json=filtered_events,
        enabled=body.enabled,
    )
    session.add(ch)
    await session.flush()

    ch.encrypted_target_url = container.cipher.encrypt(
        clean_url, associated_data=f"notify:{ch.id}"
    )
    if body.signing_secret and body.signing_secret.strip():
        ch.encrypted_signing_secret = container.cipher.encrypt(
            body.signing_secret.strip(), associated_data=f"notify-sec:{ch.id}"
        )
    await session.flush()
    return {"ok": True, "channel": _serialize_channel(ch)}


@router.patch("/channels/{channel_id}")
async def update_notification_channel(
    channel_id: str,
    body: UpdateNotificationChannelRequest,
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    ch = await session.get(NotificationChannel, channel_id)
    if ch is None:
        raise HTTPException(status_code=404, detail="Notification channel not found")

    if body.name is not None and body.name.strip():
        ch.name = body.name.strip()
    if body.target_url is not None and body.target_url.strip():
        try:
            clean_url = validate_outbound_webhook_url(
                body.target_url,
                allow_private=container.settings.allow_private_webhook_targets,
                resolve_dns=False,
            )
        except SSRFBlockedError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ch.encrypted_target_url = container.cipher.encrypt(
            clean_url, associated_data=f"notify:{ch.id}"
        )
    if body.signing_secret is not None:
        ch.encrypted_signing_secret = (
            container.cipher.encrypt(
                body.signing_secret.strip(), associated_data=f"notify-sec:{ch.id}"
            )
            if body.signing_secret.strip()
            else None
        )
    if body.events is not None:
        ch.events_json = [e for e in body.events if e in VALID_EVENTS]
    if body.enabled is not None:
        ch.enabled = body.enabled

    await session.flush()
    return {"ok": True, "channel": _serialize_channel(ch)}


@router.delete("/channels/{channel_id}")
async def delete_notification_channel(
    channel_id: str,
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    ch = await session.get(NotificationChannel, channel_id)
    if ch is None:
        raise HTTPException(status_code=404, detail="Notification channel not found")
    await session.delete(ch)
    await session.flush()
    return {"ok": True}


@router.post("/channels/{channel_id}/test")
async def test_notification_channel(
    channel_id: str,
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    ch = await session.get(NotificationChannel, channel_id)
    if ch is None:
        raise HTTPException(status_code=404, detail="Notification channel not found")

    dispatcher = NotificationDispatcher(
        cipher=container.cipher,
        allow_private_targets=container.settings.allow_private_webhook_targets,
    )
    res = await dispatcher.send_test_notification(
        session,
        channel=ch,
        web_base_url=container.settings.web_base_url,
    )
    return {"ok": res["status"] == "SENT", "delivery": res}


@router.get("/deliveries")
async def list_notification_deliveries(
    _admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, Any]:
    rows = list(
        (
            await session.execute(
                select(NotificationDelivery)
                .order_by(NotificationDelivery.created_at.desc())
                .limit(30)
            )
        )
        .scalars()
        .all()
    )
    channel_ids = list({d.channel_id for d in rows if d.channel_id})
    channel_map: dict[str, NotificationChannel] = {}
    if channel_ids:
        ch_rows = list(
            (
                await session.execute(
                    select(NotificationChannel).where(NotificationChannel.id.in_(channel_ids))
                )
            )
            .scalars()
            .all()
        )
        channel_map = {c.id: c for c in ch_rows}

    return {
        "deliveries": [
            {
                "id": d.id,
                "channel_id": d.channel_id,
                "channel_name": channel_map[d.channel_id].name
                if d.channel_id in channel_map
                else "Deleted channel",
                "channel_type": channel_map[d.channel_id].channel_type
                if d.channel_id in channel_map
                else "webhook",
                "event_type": d.event_type,
                "idempotency_key": d.idempotency_key,
                "status": d.status,
                "http_status": d.http_status,
                "error_message": d.error_message,
                "created_at": d.created_at.isoformat(),
            }
            for d in rows
        ]
    }
