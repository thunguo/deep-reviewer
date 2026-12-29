"""Outbound high-signal notification webhooks package."""

from reviewer_core.notifications.dispatcher import NotificationDispatcher, build_web_deep_link
from reviewer_core.notifications.formatters import (
    NotificationChannelType,
    NotificationEvent,
    NotificationEventType,
    build_notification_request,
    format_discord_payload,
    format_feishu_payload,
    format_generic_webhook_payload,
    format_slack_payload,
    format_telegram_payload,
)

__all__ = [
    "NotificationChannelType",
    "NotificationDispatcher",
    "NotificationEvent",
    "NotificationEventType",
    "build_notification_request",
    "build_web_deep_link",
    "format_discord_payload",
    "format_feishu_payload",
    "format_generic_webhook_payload",
    "format_slack_payload",
    "format_telegram_payload",
]
