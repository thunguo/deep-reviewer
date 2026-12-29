"""Language resolution helpers separating viewer digest language from repository GitHub publish language."""

from __future__ import annotations

import re
from typing import Literal

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def normalize_ui_language(raw: str | None) -> Literal["zh-CN", "en-US"]:
    """Normalize user UI language preference to `zh-CN` or `en-US`."""
    val = (raw or "").strip().lower()
    if val.startswith("en"):
        return "en-US"
    return "zh-CN"


def resolve_review_language(
    repo_review_language: str | None,
    *,
    pr_title: str = "",
    pr_body: str = "",
) -> Literal["en", "zh"]:
    """Resolve the formal GitHub review publication language (`en` or `zh`).

    - Explicit repo override (`en` / `zh`) always wins.
    - `auto` inspects CJK character presence in PR title/body; defaults to `en` for global OSS repos.
    """
    cfg = (repo_review_language or "auto").strip().lower()
    if cfg in {"en", "en-us", "english"}:
        return "en"
    if cfg in {"zh", "zh-cn", "chinese"}:
        return "zh"

    sample = f"{pr_title}\n{pr_body}".strip()
    if not sample:
        return "en"
    cjk_count = len(_CJK_RE.findall(sample))
    alpha_or_cjk = sum(1 for ch in sample if ch.isalpha()) or 1
    return "zh" if (cjk_count >= 6 and (cjk_count / alpha_or_cjk) >= 0.15) else "en"


def build_publish_language_instruction(lang: Literal["en", "zh"]) -> str:
    """Return an unambiguous prompt directive controlling formal GitHub review comment language."""
    if lang == "en":
        return (
            "OUTPUT LANGUAGE POLICY (STRICT): Write the formal review summary (`summary_markdown`) and ALL "
            "inline finding titles, explanations, and fix suggestions in clear, concise **English** for GitHub publication."
        )
    return (
        "OUTPUT LANGUAGE POLICY (STRICT): Write the formal review summary (`summary_markdown`) and ALL "
        "inline finding titles, explanations, and fix suggestions in clear, concise **Simplified Chinese (简体中文)** for GitHub publication."
    )
