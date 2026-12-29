"""Layer-3 Zero-Trust Transport Guard: unconditionally blocks all GitHub PR merge & protected branch push calls."""

from __future__ import annotations

import fnmatch
import json
import re
from typing import Any

import httpx


class MergeOperationForbiddenError(PermissionError):
    """Raised whenever any code path attempts to merge a PR or mutate a protected branch."""


_REST_PR_MERGE_PATH_RE = re.compile(r"^/repos/[^/]+/[^/]+/pulls/\d+/merge/?$", re.IGNORECASE)
_REST_BRANCH_MERGE_PATH_RE = re.compile(r"^/repos/[^/]+/[^/]+/merges/?$", re.IGNORECASE)
_REST_GIT_REF_HEADS_RE = re.compile(r"^/repos/[^/]+/[^/]+/git/refs/heads/(.+)$", re.IGNORECASE)
_REST_CONTENTS_PATH_RE = re.compile(r"^/repos/[^/]+/[^/]+/contents/", re.IGNORECASE)
_GITLAB_MR_MERGE_PATH_RE = re.compile(
    r"^/api/v4/projects/.+/merge_requests/\d+/merge/?$", re.IGNORECASE
)
_GITLAB_COMMITS_PATH_RE = re.compile(
    r"^/api/v4/projects/.+/repository/commits/?$", re.IGNORECASE
)
_GRAPHQL_FORBIDDEN_RE = re.compile(
    r"\b(mergePullRequest|enablePullRequestAutoMerge|mergeBranch|mergeRequestAccept)\b",
    re.IGNORECASE,
)

DEFAULT_PROTECTED_BRANCHES: tuple[str, ...] = ("main", "master", "1.*", "2.*", "release/*")


def is_protected_branch(branch: str, patterns: tuple[str, ...] = DEFAULT_PROTECTED_BRANCHES) -> bool:
    clean = branch.strip().removeprefix("refs/heads/")
    return any(fnmatch.fnmatch(clean, pat) for pat in patterns)


def assert_git_push_allowed(remote_ref: str, protected_patterns: tuple[str, ...] = DEFAULT_PROTECTED_BRANCHES) -> None:
    """Block any local git push command targeting a protected branch."""
    if is_protected_branch(remote_ref, protected_patterns):
        raise MergeOperationForbiddenError(
            f"Blocked by Zero-Trust Policy: git push to protected branch `{remote_ref}` is forbidden."
        )


def _strip_graphql_comments(query: str) -> str:
    return re.sub(r"#[^\n]*", "", query)


def validate_outbound_github_request(
    request: httpx.Request,
    *,
    protected_branches: tuple[str, ...] = DEFAULT_PROTECTED_BRANCHES,
) -> None:
    """Inspect every outbound HTTP request to GitHub and raise MergeOperationForbiddenError on policy violations."""
    method = request.method.upper()
    raw_path = request.url.path
    # Normalize GitHub Enterprise Server `/api/v3` prefix so Zero-Trust guards cover GHES identically
    path = raw_path[len("/api/v3") :] if raw_path.lower().startswith("/api/v3/") else raw_path

    # 1. Block REST PR merge endpoints (GitHub & GitLab)
    if _REST_PR_MERGE_PATH_RE.match(path) or _GITLAB_MR_MERGE_PATH_RE.match(raw_path):
        raise MergeOperationForbiddenError(
            f"Blocked by Zero-Trust Policy: PR/MR merge endpoint `{method} {raw_path}` is permanently forbidden."
        )

    # 2. Block REST repository merge API (/repos/{o}/{r}/merges)
    if method in {"POST", "PUT"} and _REST_BRANCH_MERGE_PATH_RE.match(path):
        raise MergeOperationForbiddenError(
            f"Blocked by Zero-Trust Policy: repository merge endpoint `{method} {path}` is permanently forbidden."
        )

    # 3. Block direct Git Ref mutations & direct file commits on protected branches (GitHub & GitLab)
    if method in {"POST", "PUT", "PATCH", "DELETE"}:
        ref_match = _REST_GIT_REF_HEADS_RE.match(path)
        if ref_match and is_protected_branch(ref_match.group(1), protected_branches):
            raise MergeOperationForbiddenError(
                f"Blocked by Zero-Trust Policy: mutating protected ref `{ref_match.group(1)}` via `{method} {path}` is forbidden."
            )

        if (_REST_CONTENTS_PATH_RE.match(path) or _GITLAB_COMMITS_PATH_RE.match(raw_path)) and request.content:
            try:
                body_obj = json.loads(request.content.decode("utf-8", errors="ignore"))
                target_branch = str(body_obj.get("branch", ""))
                if not target_branch or is_protected_branch(target_branch, protected_branches):
                    raise MergeOperationForbiddenError(
                        f"Blocked by Zero-Trust Policy: direct commit API to protected/default branch `{target_branch or '<default>'}` is forbidden."
                    )
            except json.JSONDecodeError:
                pass

    # 4. Block GraphQL mergePullRequest / enablePullRequestAutoMerge / mergeBranch mutations
    if path.rstrip("/").endswith("/graphql") and request.content:
        raw_text = request.content.decode("utf-8", errors="ignore")
        query_text = raw_text
        try:
            payload: Any = json.loads(raw_text)
            if isinstance(payload, dict) and isinstance(payload.get("query"), str):
                query_text = payload["query"]
        except json.JSONDecodeError:
            pass
        sanitized = _strip_graphql_comments(query_text)
        forbidden = _GRAPHQL_FORBIDDEN_RE.search(sanitized)
        if forbidden:
            raise MergeOperationForbiddenError(
                f"Blocked by Zero-Trust Policy: GraphQL mutation `{forbidden.group(1)}` is permanently forbidden."
            )


class NoMergeGuardTransport(httpx.AsyncBaseTransport):
    """Async httpx transport wrapper that hard-blocks all GitHub merge operations at the wire boundary."""

    def __init__(
        self,
        wrapped: httpx.AsyncBaseTransport | None = None,
        *,
        protected_branches: tuple[str, ...] = DEFAULT_PROTECTED_BRANCHES,
    ) -> None:
        self._wrapped = wrapped or httpx.AsyncHTTPTransport()
        self._protected_branches = protected_branches

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        validate_outbound_github_request(request, protected_branches=self._protected_branches)
        return await self._wrapped.handle_async_request(request)

    async def aclose(self) -> None:
        await self._wrapped.aclose()


class SyncNoMergeGuardTransport(httpx.BaseTransport):
    """Sync httpx transport wrapper mirroring NoMergeGuardTransport."""

    def __init__(
        self,
        wrapped: httpx.BaseTransport | None = None,
        *,
        protected_branches: tuple[str, ...] = DEFAULT_PROTECTED_BRANCHES,
    ) -> None:
        self._wrapped = wrapped or httpx.HTTPTransport()
        self._protected_branches = protected_branches

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        validate_outbound_github_request(request, protected_branches=self._protected_branches)
        return self._wrapped.handle_request(request)

    def close(self) -> None:
        self._wrapped.close()
