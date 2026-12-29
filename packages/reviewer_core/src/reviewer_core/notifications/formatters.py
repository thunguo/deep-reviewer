"""Native compact payload formatters for 5 outbound notification channels: Slack, Discord, Feishu, Telegram, Generic JSON HMAC."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from typing import Any, Literal

NotificationChannelType = Literal["slack", "discord", "feishu", "telegram", "webhook"]
NotificationEventType = Literal["review_draft_ready", "patrol_summary", "budget_alert", "test"]


@dataclass(slots=True)
class NotificationEvent:
    """High-signal event emitted by DeepReviewer (strictly review_draft_ready, patrol_summary, budget_alert, or test)."""

    event_type: NotificationEventType
    title: str
    summary: str
    url: str = ""
    repo_full_name: str = ""
    severity: Literal["info", "warning", "critical"] = "info"
    fields: dict[str, str] = field(default_factory=dict)


def _escape_telegram_mdv2(text: str) -> str:
    specials = r"_*[]()~`>#+-=|{}.!"
    out: list[str] = []
    for ch in text:
        if ch in specials:
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def format_slack_payload(event: NotificationEvent) -> dict[str, Any]:
    """Slack Block Kit compact card."""
    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": event.title[:150], "emoji": True},
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": event.summary[:2800]},
        },
    ]
    if event.fields:
        blocks.append(
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*{k}*\n{v}"}
                    for k, v in list(event.fields.items())[:8]
                ],
            }
        )
    if event.url:
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Open in DeepReviewer"},
                        "url": event.url,
                    }
                ],
            }
        )
    return {"text": f"{event.title} — {event.summary[:200]}", "blocks": blocks}


def format_discord_payload(event: NotificationEvent) -> dict[str, Any]:
    """Discord Embed card."""
    color_map = {"info": 0x3B82F6, "warning": 0xF59E0B, "critical": 0xEF4444}
    embed: dict[str, Any] = {
        "title": event.title[:256],
        "description": event.summary[:4000],
        "color": color_map.get(event.severity, 0x3B82F6),
        "footer": {"text": f"DeepReviewer · {event.event_type}"},
    }
    if event.url:
        embed["url"] = event.url
    if event.fields:
        embed["fields"] = [
            {"name": k[:256], "value": v[:1024], "inline": True}
            for k, v in list(event.fields.items())[:8]
        ]
    return {"embeds": [embed]}


def format_feishu_payload(
    event: NotificationEvent, *, signing_secret: str | None = None, timestamp: int | None = None
) -> dict[str, Any]:
    """Feishu / Lark interactive card with optional HMAC-SHA256 bot signature."""
    template_map = {"info": "blue", "warning": "orange", "critical": "red"}
    lines = [event.summary]
    for k, v in event.fields.items():
        lines.append(f"**{k}**: {v}")
    elements: list[dict[str, Any]] = [
        {"tag": "markdown", "content": "\n".join(lines)[:4000]},
    ]
    if event.url:
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "前往 DeepReviewer 查看"},
                        "type": "primary",
                        "url": event.url,
                    }
                ],
            }
        )
    payload: dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": event.title[:150]},
                "template": template_map.get(event.severity, "blue"),
            },
            "elements": elements,
        },
    }
    if signing_secret:
        ts = str(timestamp if timestamp is not None else int(time.time()))
        string_to_sign = f"{ts}\n{signing_secret}"
        digest = hmac.new(string_to_sign.encode("utf-8"), b"", digestmod=hashlib.sha256).digest()
        payload["timestamp"] = ts
        payload["sign"] = base64.b64encode(digest).decode("utf-8")
    return payload


def format_telegram_payload(event: NotificationEvent) -> dict[str, Any]:
    """Telegram Bot API sendMessage payload in MarkdownV2."""
    parts = [f"*{_escape_telegram_mdv2(event.title)}*", _escape_telegram_mdv2(event.summary)]
    for k, v in event.fields.items():
        parts.append(f"• *{_escape_telegram_mdv2(k)}*: {_escape_telegram_mdv2(v)}")
    if event.url:
        safe_url = event.url.replace(")", r"\)")
        parts.append(f"[Open in DeepReviewer]({safe_url})")
    return {
        "text": "\n".join(parts)[:4096],
        "parse_mode": "MarkdownV2",
        "disable_web_page_preview": True,
    }


def format_generic_webhook_payload(
    event: NotificationEvent, *, signing_secret: str | None = None
) -> tuple[dict[str, Any], dict[str, str]]:
    """Standard JSON webhook payload + optional `X-DeepReviewer-Signature-256` HMAC header."""
    payload: dict[str, Any] = {
        "event": event.event_type,
        "severity": event.severity,
        "repository": event.repo_full_name,
        "title": event.title,
        "summary": event.summary,
        "url": event.url,
        "fields": event.fields,
        "timestamp": int(time.time()),
    }
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "X-DeepReviewer-Event": event.event_type,
    }
    if signing_secret:
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        sig = hmac.new(signing_secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        headers["X-DeepReviewer-Signature-256"] = f"sha256={sig}"
    return payload, headers


def build_notification_request(
    channel_type: str,
    event: NotificationEvent,
    *,
    signing_secret: str | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Dispatch to the proper formatter and return `(json_payload, headers)`."""
    ctype = channel_type.strip().lower()
    base_headers = {"Content-Type": "application/json"}
    if ctype == "slack":
        return format_slack_payload(event), base_headers
    if ctype == "discord":
        return format_discord_payload(event), base_headers
    if ctype == "feishu":
        return format_feishu_payload(event, signing_secret=signing_secret), base_headers
    if ctype == "telegram":
        return format_telegram_payload(event), base_headers
    return format_generic_webhook_payload(event, signing_secret=signing_secret)
