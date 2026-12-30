"""Opt-in GitHub & GitLab Commit Status reporting (`deepreviewer/review`), strictly best-effort & Zero-Merge."""

from __future__ import annotations

import logging
from typing import Any

from reviewer_core.forge.github import build_forge_provider

logger = logging.getLogger(__name__)

COMMIT_STATUS_CONTEXT = "deepreviewer/review"
VALID_COMMIT_STATUS_MODES = frozenset({"off", "on_publish", "on_review"})


def normalize_commit_status_mode(mode: str | None) -> str:
    raw = (mode or "off").strip().lower()
    return raw if raw in VALID_COMMIT_STATUS_MODES else "off"


def resolve_commit_status_from_publish(
    *,
    event: str,
    unresolved_blockers: int,
) -> tuple[str, str]:
    """Map human publish decision (`APPROVE` | `COMMENT` | `REQUEST_CHANGES`) to `(state, description)`."""
    ev = (event or "COMMENT").strip().upper()
    blockers = max(0, int(unresolved_blockers))
    if ev == "REQUEST_CHANGES" or blockers > 0:
        if blockers > 0:
            return "failure", f"Changes requested ({blockers} blocker finding(s))"
        return "failure", "Changes requested by maintainer via DeepReviewer"
    if ev == "APPROVE":
        return "success", "Approved by maintainer via DeepReviewer"
    return "success", "Human review published via DeepReviewer (0 blockers)"


def resolve_commit_status_from_review(
    *,
    verdict: str | None,
    blocker_count: int,
) -> tuple[str, str]:
    """Map AI review verdict to `(state, description)` for repositories with `commit_status_mode='on_review'`."""
    v = (verdict or "").strip().upper()
    blockers = max(0, int(blocker_count))
    if (
        v in {"BLOCKER", "NEEDS_AUTHOR_CHANGES", "CONFLICT_OR_CI_BLOCKED", "ARCHITECTURE_HIGH_RISK"}
        or blockers > 0
    ):
        return "failure", f"DeepReviewer verdict: {v or 'BLOCKER'} ({blockers} blocker(s))"
    if v in {"READY_TO_MERGE", "READY_WITH_MINOR_NITS", "NEEDS_MINOR_FIX"}:
        return "success", f"DeepReviewer verdict: {v}"
    return "error", f"DeepReviewer review finished with verdict: {v or 'UNKNOWN'}"


async def report_commit_status_best_effort(
    *,
    forge_type: str | None,
    access_token: str | None,
    owner: str,
    repo: str,
    sha: str | None,
    state: str,
    description: str,
    target_url: str = "",
    api_base_url: str | None = None,
    ca_bundle: str | None = None,
    context: str = COMMIT_STATUS_CONTEXT,
) -> dict[str, Any]:
    """Publish commit status to GitHub or GitLab without ever raising or blocking review execution."""
    clean_sha = (sha or "").strip()
    clean_token = (access_token or "").strip()
    if not clean_sha or not clean_token or clean_token.startswith("gho_demo_"):
        return {
            "attempted": False,
            "ok": False,
            "state": state,
            "context": context,
            "description": description,
            "error": "Missing commit SHA or live forge token",
        }

    try:
        provider = build_forge_provider(
            forge_type,
            clean_token,
            api_base_url=api_base_url,
            ca_bundle=ca_bundle,
        )
        async with provider:
            resp = await provider.create_commit_status(
                owner,
                repo,
                clean_sha,
                state=state,
                context=context,
                description=description,
                target_url=target_url,
            )
        return {
            "attempted": True,
            "ok": True,
            "state": state,
            "context": context,
            "description": description,
            "id": resp.get("id"),
            "error": None,
        }
    except Exception as exc:
        logger.warning(
            "Best-effort commit status (%s -> %s) failed for %s/%s@%s: %s",
            context,
            state,
            owner,
            repo,
            clean_sha[:8],
            exc,
        )
        return {
            "attempted": True,
            "ok": False,
            "state": state,
            "context": context,
            "description": description,
            "error": str(exc)[:300],
        }
