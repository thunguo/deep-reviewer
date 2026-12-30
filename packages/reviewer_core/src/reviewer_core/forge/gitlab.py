"""Native GitLab.com & Self-Hosted GitLab CE/EE ForgeProvider adapter backed by NoMergeGuardTransport."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from reviewer_core.forge.github import build_httpx_ssl_verify
from reviewer_core.github_gateway import NoMergeGuardTransport, PullRequestSnapshot

logger = logging.getLogger(__name__)

GITLAB_API_BASE = "https://gitlab.com/api/v4"


def normalize_gitlab_api_base(api_base_url: str | None) -> str:
    """Normalize optional self-hosted GitLab URL (e.g. `https://gitlab.corp.com` -> `https://gitlab.corp.com/api/v4`)."""
    raw = (api_base_url or "").strip().rstrip("/")
    if not raw:
        return GITLAB_API_BASE
    if raw.endswith("/api/v4"):
        return raw
    return f"{raw}/api/v4"


def derive_gitlab_web_base(api_base_url: str | None) -> str:
    """Derive GitLab web/git host origin (e.g. `https://gitlab.com` or `https://gitlab.corp.com`)."""
    norm = normalize_gitlab_api_base(api_base_url)
    if norm.endswith("/api/v4"):
        return norm[: -len("/api/v4")]
    parsed = urlparse(norm)
    return f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else "https://gitlab.com"


def encode_gitlab_project(owner: str, repo: str) -> str:
    """Encode GitLab project path (supporting nested subgroups like `org/team/repo`) for REST v4 URLs."""
    full_path = f"{owner.strip('/')}/{repo.strip('/')}" if owner else repo.strip("/")
    return quote(full_path, safe="")


def _map_gitlab_access_level(level: int) -> str:
    if level >= 50:
        return "admin"
    if level >= 40:
        return "maintain"
    if level >= 30:
        return "write"
    if level >= 20:
        return "read"
    return "none"


def _map_gitlab_pipeline_status(raw_status: str | None) -> str:
    st = (raw_status or "").strip().lower()
    if st in {"success", "manual", "skipped"}:
        return "success"
    if st in {"failed", "canceled"}:
        return "failure"
    if st in {"running", "pending", "created", "preparing", "waiting_for_resource", "scheduled"}:
        return "pending"
    return "unknown"


def _reconstruct_unified_diff(diff_items: list[dict[str, Any]]) -> str:
    """Convert GitLab MR `/diffs` or `/changes` entries into standard git unified diff text."""
    chunks: list[str] = []
    for item in diff_items:
        old_path = str(item.get("old_path") or item.get("new_path") or "").strip()
        new_path = str(item.get("new_path") or old_path).strip()
        diff_body = str(item.get("diff") or "")
        if not new_path or not diff_body:
            continue
        header_lines = [f"diff --git a/{old_path} b/{new_path}"]
        if item.get("new_file"):
            header_lines.append("new file mode 100644")
            header_lines.append("--- /dev/null")
            header_lines.append(f"+++ b/{new_path}")
        elif item.get("deleted_file"):
            header_lines.append("deleted file mode 100644")
            header_lines.append(f"--- a/{old_path}")
            header_lines.append("+++ /dev/null")
        else:
            header_lines.append(f"--- a/{old_path}")
            header_lines.append(f"+++ b/{new_path}")
        chunks.append("\n".join(header_lines) + "\n" + diff_body.rstrip("\n") + "\n")
    return "\n".join(chunks)


def _mr_to_snapshot(mr: dict[str, Any]) -> PullRequestSnapshot:
    iid = int(mr.get("iid") or 0)
    author_obj = mr.get("author") or {}
    diff_refs = mr.get("diff_refs") or {}
    head_pipeline = mr.get("head_pipeline") or {}
    state_raw = str(mr.get("state") or "opened").lower()
    state = "merged" if state_raw == "merged" else ("closed" if state_raw == "closed" else "open")
    has_conflicts = bool(mr.get("has_conflicts", False))
    draft = bool(mr.get("draft", False) or mr.get("work_in_progress", False))
    ci_hint = _map_gitlab_pipeline_status(head_pipeline.get("status"))
    return PullRequestSnapshot(
        number=iid,
        title=str(mr.get("title") or ""),
        body=str(mr.get("description") or ""),
        author=str(author_obj.get("username") or "unknown"),
        author_avatar_url=str(author_obj.get("avatar_url") or ""),
        state=state,
        merged=(state == "merged"),
        draft=draft,
        html_url=str(mr.get("web_url") or ""),
        base_branch=str(mr.get("target_branch") or "main"),
        base_sha=str(diff_refs.get("base_sha") or ""),
        head_branch=str(mr.get("source_branch") or ""),
        head_sha=str(diff_refs.get("head_sha") or mr.get("sha") or ""),
        head_repo_full_name="",
        maintainer_can_modify=bool(mr.get("allow_collaboration", False)),
        mergeable=not has_conflicts,
        mergeable_state="dirty" if has_conflicts else ("clean" if state == "open" else state),
        labels=[str(lbl) for lbl in (mr.get("labels") or [])],
        ci_status_hint=ci_hint,
        updated_at=str(mr.get("updated_at") or ""),
    )


class GitLabForgeProvider:
    """ForgeProvider adapter for GitLab.com & self-hosted GitLab CE/EE enforced by NoMergeGuardTransport."""

    forge_type: str = "gitlab"

    def __init__(
        self,
        access_token: str,
        *,
        api_base_url: str | None = None,
        ca_bundle: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_base_url = normalize_gitlab_api_base(api_base_url)
        self.ca_bundle = (ca_bundle or "").strip() or None
        self._access_token = access_token.strip()
        ssl_verify = build_httpx_ssl_verify(self.ca_bundle)
        inner_transport = transport or httpx.AsyncHTTPTransport(verify=ssl_verify)
        self._guard_transport = NoMergeGuardTransport(wrapped=inner_transport)
        headers: dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": "DeepReviewer-Cloud/1.6",
        }
        if self._access_token:
            headers["PRIVATE-TOKEN"] = self._access_token
        self._client = httpx.AsyncClient(
            base_url=self.api_base_url,
            transport=self._guard_transport,
            timeout=30.0,
            headers=headers,
        )

    async def __aenter__(self) -> GitLabForgeProvider:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_authenticated_user(self) -> dict[str, Any]:
        resp = await self._client.get("/user")
        resp.raise_for_status()
        data = resp.json()
        return {
            "id": data.get("id"),
            "login": str(data.get("username") or ""),
            "name": data.get("name"),
            "email": data.get("email"),
            "avatar_url": data.get("avatar_url"),
        }

    async def get_repo_permission(self, owner: str, repo: str) -> str:
        project_id = encode_gitlab_project(owner, repo)
        resp = await self._client.get(f"/projects/{project_id}")
        if resp.status_code in {401, 403, 404}:
            return "none"
        resp.raise_for_status()
        payload = resp.json()
        perms = payload.get("permissions") or {}
        proj_lvl = int((perms.get("project_access") or {}).get("access_level") or 0)
        grp_lvl = int((perms.get("group_access") or {}).get("access_level") or 0)
        return _map_gitlab_access_level(max(proj_lvl, grp_lvl))

    async def list_open_pulls(
        self, owner: str, repo: str, *, per_page: int = 50
    ) -> list[PullRequestSnapshot]:
        project_id = encode_gitlab_project(owner, repo)
        resp = await self._client.get(
            f"/projects/{project_id}/merge_requests",
            params={"state": "opened", "per_page": min(max(per_page, 1), 100)},
        )
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list):
            return []
        return [_mr_to_snapshot(mr) for mr in items if isinstance(mr, dict)]

    async def get_pull_request(
        self, owner: str, repo: str, pr_number: int
    ) -> PullRequestSnapshot:
        project_id = encode_gitlab_project(owner, repo)
        resp = await self._client.get(f"/projects/{project_id}/merge_requests/{pr_number}")
        resp.raise_for_status()
        return _mr_to_snapshot(resp.json())

    async def get_pull_diff(self, owner: str, repo: str, pr_number: int) -> str:
        project_id = encode_gitlab_project(owner, repo)
        resp = await self._client.get(
            f"/projects/{project_id}/merge_requests/{pr_number}/diffs",
            params={"per_page": 100},
        )
        if resp.status_code == 404:
            # Older self-hosted GitLab instances expose `/changes` instead of `/diffs`
            resp = await self._client.get(
                f"/projects/{project_id}/merge_requests/{pr_number}/changes"
            )
            resp.raise_for_status()
            changes = resp.json().get("changes") or []
            return _reconstruct_unified_diff(changes if isinstance(changes, list) else [])
        resp.raise_for_status()
        diffs = resp.json()
        return _reconstruct_unified_diff(diffs if isinstance(diffs, list) else [])

    async def get_ci_summary(
        self, owner: str, repo: str, head_sha: str
    ) -> dict[str, Any]:
        project_id = encode_gitlab_project(owner, repo)
        pipe_resp = await self._client.get(
            f"/projects/{project_id}/pipelines",
            params={"sha": head_sha, "per_page": 1},
        )
        if pipe_resp.status_code in {401, 403, 404}:
            return {"overall": "unknown", "total": 0, "passed_count": 0, "failing_count": 0, "checks": []}
        pipe_resp.raise_for_status()
        pipelines = pipe_resp.json()
        if not isinstance(pipelines, list) or not pipelines:
            return {"overall": "unknown", "total": 0, "passed_count": 0, "failing_count": 0, "checks": []}

        latest = pipelines[0]
        pipe_id = latest.get("id")
        overall = _map_gitlab_pipeline_status(latest.get("status"))
        jobs_resp = await self._client.get(
            f"/projects/{project_id}/pipelines/{pipe_id}/jobs",
            params={"per_page": 100},
        )
        checks: list[dict[str, Any]] = []
        passed_count = 0
        failing_count = 0
        pending_count = 0
        if jobs_resp.status_code == 200 and isinstance(jobs_resp.json(), list):
            for job in jobs_resp.json():
                j_status = str(job.get("status") or "unknown").lower()
                mapped = _map_gitlab_pipeline_status(j_status)
                bucket = (
                    "passed"
                    if mapped == "success"
                    else ("failing" if mapped == "failure" else "pending")
                )
                if bucket == "passed":
                    passed_count += 1
                elif bucket == "failing":
                    failing_count += 1
                else:
                    pending_count += 1
                checks.append(
                    {
                        "name": str(job.get("name") or "job"),
                        "status": j_status,
                        "conclusion": j_status,
                        "html_url": str(job.get("web_url") or ""),
                        "bucket": bucket,
                    }
                )
        return {
            "overall": overall,
            "total": len(checks),
            "passed_count": passed_count,
            "failing_count": failing_count,
            "pending_count": pending_count,
            "source": "gitlab_pipelines",
            "checks": checks,
        }

    async def publish_review(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        body: str,
        event: str = "COMMENT",
        comments: list[dict[str, Any]] | None = None,
        commit_id: str = "",
    ) -> dict[str, Any]:
        """Publish inline GitLab MR diff discussions with automatic 400/422 folding into the summary note."""
        project_id = encode_gitlab_project(owner, repo)
        inline_comments = list(comments or [])
        posted_inline = 0
        folded_sections: list[str] = []

        diff_refs: dict[str, str] = {}
        if inline_comments:
            try:
                mr_resp = await self._client.get(
                    f"/projects/{project_id}/merge_requests/{pr_number}"
                )
                mr_resp.raise_for_status()
                raw_refs = mr_resp.json().get("diff_refs") or {}
                diff_refs = {
                    "base_sha": str(raw_refs.get("base_sha") or ""),
                    "start_sha": str(raw_refs.get("start_sha") or raw_refs.get("base_sha") or ""),
                    "head_sha": str(raw_refs.get("head_sha") or commit_id or ""),
                }
            except Exception as exc:
                logger.debug("Could not fetch GitLab diff_refs for !%d: %s", pr_number, exc)

        for item in inline_comments:
            path = str(item.get("path") or "").strip()
            line = item.get("line")
            comment_body = str(item.get("body") or "").strip()
            if not comment_body:
                continue
            can_position = bool(
                path
                and isinstance(line, int)
                and line > 0
                and diff_refs.get("base_sha")
                and diff_refs.get("head_sha")
            )
            if can_position:
                pos: dict[str, Any] = {
                    "position_type": "text",
                    "base_sha": diff_refs["base_sha"],
                    "start_sha": diff_refs["start_sha"],
                    "head_sha": diff_refs["head_sha"],
                    "new_path": path,
                    "old_path": path,
                    "new_line": line,
                }
                disc_resp = await self._client.post(
                    f"/projects/{project_id}/merge_requests/{pr_number}/discussions",
                    json={"body": comment_body, "position": pos},
                )
                if 200 <= disc_resp.status_code < 300:
                    posted_inline += 1
                    continue
                if disc_resp.status_code in {400, 422}:
                    folded_sections.append(f"- **`{path}:{line}`**\n  {comment_body}")
                    continue
                disc_resp.raise_for_status()
            else:
                loc = f"`{path}:{line}`" if path and line else (f"`{path}`" if path else "General")
                folded_sections.append(f"- **{loc}**\n  {comment_body}")

        final_body = body.strip()
        if folded_sections:
            final_body = (
                f"{final_body}\n\n### Inline Review Notes\n\n" + "\n\n".join(folded_sections)
            ).strip()

        note_resp = await self._client.post(
            f"/projects/{project_id}/merge_requests/{pr_number}/notes",
            json={"body": final_body or "DeepReviewer review completed."},
        )
        note_resp.raise_for_status()
        note_data = note_resp.json()
        return {
            "id": note_data.get("id"),
            "html_url": note_data.get("web_url") or "",
            "posted_inline": posted_inline,
            "fallback_folded_inline": bool(folded_sections),
        }

    async def list_merge_request_discussions(
        self, owner: str, repo: str, pr_number: int
    ) -> list[dict[str, Any]]:
        """List human/diff MR discussions normalized to DeepReviewer's `review_threads` schema."""
        project_id = encode_gitlab_project(owner, repo)
        resp = await self._client.get(
            f"/projects/{project_id}/merge_requests/{pr_number}/discussions",
            params={"per_page": 100},
        )
        if resp.status_code in {401, 403, 404}:
            return []
        resp.raise_for_status()
        raw_discussions = resp.json()
        if not isinstance(raw_discussions, list):
            return []

        web_base = derive_gitlab_web_base(self.api_base_url)
        mr_url = f"{web_base}/{owner}/{repo}/-/merge_requests/{pr_number}"
        threads: list[dict[str, Any]] = []
        for disc in raw_discussions:
            if not isinstance(disc, dict):
                continue
            disc_id = str(disc.get("id") or "").strip()
            raw_notes = disc.get("notes") or []
            if not disc_id or not isinstance(raw_notes, list):
                continue
            human_notes = [
                n for n in raw_notes if isinstance(n, dict) and not bool(n.get("system", False))
            ]
            if not human_notes:
                continue

            first = human_notes[0]
            raw_pos = first.get("position")
            pos: dict[str, Any] = raw_pos if isinstance(raw_pos, dict) else {}
            path = str(pos.get("new_path") or pos.get("old_path") or "")
            line = pos.get("new_line") or pos.get("old_line")
            resolvable_notes = [n for n in human_notes if bool(n.get("resolvable", False))]
            is_resolved = (
                all(bool(n.get("resolved", False)) for n in resolvable_notes)
                if resolvable_notes
                else False
            )

            comments: list[dict[str, Any]] = []
            for note in human_notes:
                note_id = str(note.get("id") or "")
                raw_author = note.get("author")
                author_obj: dict[str, Any] = raw_author if isinstance(raw_author, dict) else {}
                comments.append(
                    {
                        "id": note_id,
                        "author": str(author_obj.get("username") or "unknown"),
                        "avatar_url": author_obj.get("avatar_url"),
                        "body": str(note.get("body") or ""),
                        "created_at": str(note.get("created_at") or ""),
                        "url": f"{mr_url}#note_{note_id}" if note_id else mr_url,
                    }
                )
            threads.append(
                {
                    "id": disc_id,
                    "is_resolved": is_resolved,
                    "is_outdated": False,
                    "path": path,
                    "line": line,
                    "comments": comments,
                }
            )
        return threads

    async def reply_to_discussion(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        discussion_id: str,
        body: str,
    ) -> dict[str, Any]:
        """Post a reply note to an existing GitLab MR discussion under the caller's own identity."""
        project_id = encode_gitlab_project(owner, repo)
        resp = await self._client.post(
            f"/projects/{project_id}/merge_requests/{pr_number}/discussions/{discussion_id}/notes",
            json={"body": body.strip()},
        )
        resp.raise_for_status()
        note = resp.json()
        raw_author = note.get("author") if isinstance(note, dict) else None
        author_obj: dict[str, Any] = raw_author if isinstance(raw_author, dict) else {}
        note_id = str(note.get("id") or "")
        web_base = derive_gitlab_web_base(self.api_base_url)
        mr_url = f"{web_base}/{owner}/{repo}/-/merge_requests/{pr_number}"
        return {
            "id": note_id,
            "author": str(author_obj.get("username") or "unknown"),
            "avatar_url": author_obj.get("avatar_url"),
            "body": str(note.get("body") or body.strip()),
            "created_at": str(note.get("created_at") or ""),
            "url": f"{mr_url}#note_{note_id}" if note_id else mr_url,
        }

    async def resolve_discussion(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        discussion_id: str,
        *,
        resolved: bool = True,
    ) -> dict[str, Any]:
        """Resolve or unresolve a GitLab MR discussion thread."""
        project_id = encode_gitlab_project(owner, repo)
        resp = await self._client.put(
            f"/projects/{project_id}/merge_requests/{pr_number}/discussions/{discussion_id}",
            json={"resolved": bool(resolved)},
        )
        resp.raise_for_status()
        data = resp.json()
        notes = data.get("notes") if isinstance(data, dict) else None
        is_resolved = bool(resolved)
        if isinstance(notes, list):
            resolvable = [
                n for n in notes if isinstance(n, dict) and bool(n.get("resolvable", False))
            ]
            if resolvable:
                is_resolved = all(bool(n.get("resolved", False)) for n in resolvable)
        return {
            "id": str((data.get("id") if isinstance(data, dict) else None) or discussion_id),
            "is_resolved": is_resolved,
        }

    async def approve_merge_request(
        self, owner: str, repo: str, pr_number: int
    ) -> dict[str, Any]:
        project_id = encode_gitlab_project(owner, repo)
        resp = await self._client.post(
            f"/projects/{project_id}/merge_requests/{pr_number}/approve"
        )
        resp.raise_for_status()
        return dict(resp.json())

    async def create_commit_status(
        self,
        owner: str,
        repo: str,
        sha: str,
        *,
        state: str,
        context: str = "deepreviewer/review",
        description: str = "",
        target_url: str = "",
    ) -> dict[str, Any]:
        """Publish an opt-in GitLab Commit Status (`running` | `success` | `failed`); never merges."""
        clean_sha = sha.strip()
        if not clean_sha:
            raise ValueError("Commit SHA is required to publish a GitLab commit status")
        state_map = {
            "pending": "running",
            "running": "running",
            "success": "success",
            "failure": "failed",
            "failed": "failed",
            "error": "failed",
        }
        gl_state = state_map.get(state.strip().lower(), "failed")
        payload: dict[str, Any] = {
            "state": gl_state,
            "name": (context or "deepreviewer/review").strip()[:100],
            "description": (description or "").strip()[:140],
        }
        clean_url = (target_url or "").strip()
        if clean_url.startswith(("https://", "http://")):
            payload["target_url"] = clean_url
        project_id = encode_gitlab_project(owner, repo)
        resp = await self._client.post(
            f"/projects/{project_id}/statuses/{clean_sha}",
            json=payload,
        )
        resp.raise_for_status()
        return dict(resp.json())

    async def human_merge_merge_request(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        squash: bool = True,
        commit_message: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> dict[str, Any]:
        """Explicit HUMAN-ONLY merge action (never exposed to AI agents; uses a separate direct client)."""
        project_id = encode_gitlab_project(owner, repo)
        ssl_verify = build_httpx_ssl_verify(self.ca_bundle)
        client_kwargs: dict[str, Any] = {
            "base_url": self.api_base_url,
            "timeout": 30.0,
            "headers": {
                "Accept": "application/json",
                "PRIVATE-TOKEN": self._access_token,
                "User-Agent": "DeepReviewer-HumanMerge/1.6",
            },
        }
        if transport is not None:
            client_kwargs["transport"] = transport
        else:
            client_kwargs["verify"] = ssl_verify

        payload: dict[str, Any] = {"squash": squash}
        if commit_message.strip():
            payload["merge_commit_message"] = commit_message.strip()

        async with httpx.AsyncClient(**client_kwargs) as human_client:
            resp = await human_client.put(
                f"/projects/{project_id}/merge_requests/{pr_number}/merge",
                json=payload,
            )
            resp.raise_for_status()
            return dict(resp.json())
