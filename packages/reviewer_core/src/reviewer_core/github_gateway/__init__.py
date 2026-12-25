"""GitHub Gateway public exports."""

from reviewer_core.github_gateway.client import (
    GitHubGateway,
    PullRequestSnapshot,
    approve_pr_workflow_runs,
    check_user_github_repo_permission,
    exchange_github_oauth_code,
    execute_human_github_merge,
    fetch_public_or_authed_open_pulls,
    fetch_public_or_authed_pull_detail_and_ci,
    fetch_pull_request_full_context,
    format_conflict_comment_markdown,
)
from reviewer_core.github_gateway.diff_parser import (
    GoSymbol,
    ParsedFileDiff,
    extract_go_symbols,
    find_enclosing_go_symbols,
    parse_unified_diff,
)
from reviewer_core.github_gateway.no_merge_transport import (
    DEFAULT_PROTECTED_BRANCHES,
    MergeOperationForbiddenError,
    NoMergeGuardTransport,
    SyncNoMergeGuardTransport,
    assert_git_push_allowed,
    is_protected_branch,
    validate_outbound_github_request,
)

__all__ = [
    "DEFAULT_PROTECTED_BRANCHES",
    "GitHubGateway",
    "GoSymbol",
    "MergeOperationForbiddenError",
    "NoMergeGuardTransport",
    "ParsedFileDiff",
    "PullRequestSnapshot",
    "SyncNoMergeGuardTransport",
    "approve_pr_workflow_runs",
    "assert_git_push_allowed",
    "check_user_github_repo_permission",
    "exchange_github_oauth_code",
    "execute_human_github_merge",
    "extract_go_symbols",
    "fetch_public_or_authed_open_pulls",
    "fetch_public_or_authed_pull_detail_and_ci",
    "fetch_pull_request_full_context",
    "find_enclosing_go_symbols",
    "format_conflict_comment_markdown",
    "is_protected_branch",
    "parse_unified_diff",
    "validate_outbound_github_request",
]
