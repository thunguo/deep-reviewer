"""Unit tests for PR Approve eligibility, branch protection thresholds (1/2+ approvers), and Merge Gate checks."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from deepreviewer_api.routes.prs import _compute_pr_gates
from reviewer_core.github_gateway import parse_asf_yaml_branch_policy
from reviewer_core.persistence import MergeVerdict, ReviewStatus


def _make_user(login: str = "thunguo") -> Any:
    return SimpleNamespace(id="u-1", github_login=login, role="admin")


def _make_passing_run(head_sha: str = "abc1234567") -> Any:
    return SimpleNamespace(
        id="run-1",
        status=ReviewStatus.COMPLETED.value,
        merge_verdict=MergeVerdict.READY_TO_MERGE.value,
        head_sha=head_sha,
        completed_at=datetime.now(UTC),
    )


def _make_pr(
    *,
    author_login: str = "contributor1",
    head_sha: str = "abc1234567",
    merge_gate: dict[str, Any] | None = None,
    ci_summary: dict[str, Any] | None = None,
    has_conflict: bool = False,
    draft: bool = False,
) -> Any:
    return SimpleNamespace(
        id="pr-1",
        pr_number=1282,
        author_login=author_login,
        state="open",
        draft=draft,
        base_branch="master",
        head_branch="fix/xid",
        head_sha=head_sha,
        head_repo_full_name="contributor1/incubator-seata-go",
        maintainer_can_modify=True,
        has_conflict=has_conflict,
        ci_status="passing",
        ci_summary_json=ci_summary
        or {
            "overall": "passing",
            "total": 1,
            "passed_count": 1,
            "failing_count": 0,
            "action_required_count": 0,
            "passed": ["changelog-policy"],
            "checks": [{"name": "changelog-policy", "status": "passing", "conclusion": "success"}],
        },
        timeline_json={"merge_gate": merge_gate or {}, "events": [], "unresolved_threads_count": 0},
        merged_by_login=None,
    )


def test_parse_asf_yaml_branch_policy_extracts_seata_go_rules() -> None:
    sample = """
github:
  enabled_merge_buttons:
    squash: true
    merge: false
    rebase: false
  protected_branches:
    master:
      required_status_checks:
        strict: true
        checks:
          - context: changelog-policy
            app_id: 15368
      required_pull_request_reviews:
        dismiss_stale_reviews: true
        required_approving_review_count: 2
"""
    policy = parse_asf_yaml_branch_policy(sample, "master")
    assert policy is not None
    assert policy["required_approving_review_count"] == 2
    assert policy["dismiss_stale_reviews"] is True
    assert policy["strict_status_checks"] is True
    assert policy["required_status_checks"] == ["changelog-policy"]
    assert policy["allowed_merge_methods"] == ["squash"]
    assert policy["rule_source"] == "asf_yaml"


def test_non_write_approval_does_not_count_toward_merge_threshold() -> None:
    pr = _make_pr(
        merge_gate={
            "merge_state_status": "BLOCKED",
            "review_decision": "REVIEW_REQUIRED",
            "branch_policy": {
                "required_approving_review_count": 1,
                "dismiss_stale_reviews": True,
                "strict_status_checks": True,
                "required_status_checks": ["changelog-policy"],
                "allowed_merge_methods": ["squash"],
                "rule_source": "asf_yaml",
            },
            "opinionated_reviews": [
                {
                    "login": "external-lgtm-user",
                    "state": "APPROVED",
                    "author_association": "NONE",
                    "author_can_push": False,
                    "commit_oid": "abc1234567",
                }
            ],
        }
    )
    gates = _compute_pr_gates(
        pr=pr,
        latest_run=_make_passing_run(),
        findings=[],
        user=_make_user("thunguo"),
        user_github_perm="write",
    )
    summary = gates["approval_summary"]
    assert summary["valid_approvals_count"] == 0
    assert summary["ineligible_approvals_count"] == 1
    assert summary["approvers"][0]["counts_toward_merge"] is False
    assert "无仓库写权限" in summary["approvers"][0]["ineligible_reason"]
    assert summary["approvals_satisfied"] is False
    assert summary["viewer_can_approve"] is True
    assert gates["can_merge"] is False
    assert "0/1" in gates["merge_gate_reason"]


def test_two_approver_threshold_requires_two_valid_approvals_and_rejects_stale() -> None:
    policy = {
        "required_approving_review_count": 2,
        "dismiss_stale_reviews": True,
        "strict_status_checks": True,
        "required_status_checks": ["changelog-policy"],
        "allowed_merge_methods": ["squash"],
        "rule_source": "branch_protection",
    }
    # 1 current valid + 1 stale -> still only 1/2 -> blocked!
    pr_one_valid = _make_pr(
        head_sha="newhead999",
        merge_gate={
            "merge_state_status": "BLOCKED",
            "review_decision": "REVIEW_REQUIRED",
            "branch_policy": policy,
            "opinionated_reviews": [
                {
                    "login": "committerA",
                    "state": "APPROVED",
                    "author_can_push": True,
                    "commit_oid": "newhead999",
                },
                {
                    "login": "committerB",
                    "state": "APPROVED",
                    "author_can_push": True,
                    "commit_oid": "oldhead111",
                },
            ],
        },
    )
    g1 = _compute_pr_gates(
        pr=pr_one_valid,
        latest_run=_make_passing_run(head_sha="newhead999"),
        findings=[],
        user=_make_user("thunguo"),
        user_github_perm="write",
    )
    assert g1["approval_summary"]["valid_approvals_count"] == 1
    assert g1["approval_summary"]["ineligible_approvals_count"] == 1
    assert g1["approval_summary"]["approvers"][1]["is_stale"] is True
    assert g1["can_merge"] is False
    assert "1/2" in g1["merge_gate_reason"]

    # Both committers approve latest head -> 2/2 -> CLEAN -> can_merge = True!
    pr_two_valid = _make_pr(
        head_sha="newhead999",
        merge_gate={
            "merge_state_status": "CLEAN",
            "review_decision": "APPROVED",
            "branch_policy": policy,
            "opinionated_reviews": [
                {
                    "login": "committerA",
                    "state": "APPROVED",
                    "author_can_push": True,
                    "commit_oid": "newhead999",
                },
                {
                    "login": "thunguo",
                    "state": "APPROVED",
                    "author_can_push": True,
                    "commit_oid": "newhead999",
                },
            ],
        },
    )
    g2 = _compute_pr_gates(
        pr=pr_two_valid,
        latest_run=_make_passing_run(head_sha="newhead999"),
        findings=[],
        user=_make_user("thunguo"),
        user_github_perm="write",
    )
    assert g2["approval_summary"]["valid_approvals_count"] == 2
    assert g2["approval_summary"]["approvals_satisfied"] is True
    assert g2["approval_summary"]["viewer_has_approved"] is True
    assert g2["approval_summary"]["viewer_can_approve"] is False
    assert g2["can_merge"] is True


def test_self_approve_blocked_and_behind_branch_blocks_strict_merge() -> None:
    pr = _make_pr(
        author_login="thunguo",
        merge_gate={
            "merge_state_status": "BEHIND",
            "review_decision": "APPROVED",
            "branch_policy": {
                "required_approving_review_count": 1,
                "dismiss_stale_reviews": True,
                "strict_status_checks": True,
                "required_status_checks": ["changelog-policy"],
                "allowed_merge_methods": ["squash"],
                "rule_source": "asf_yaml",
            },
            "opinionated_reviews": [
                {
                    "login": "AlexStocks",
                    "state": "APPROVED",
                    "author_can_push": True,
                    "commit_oid": "abc1234567",
                }
            ],
        },
    )
    gates = _compute_pr_gates(
        pr=pr,
        latest_run=_make_passing_run(),
        findings=[],
        user=_make_user("thunguo"),
        user_github_perm="write",
    )
    assert gates["approval_summary"]["viewer_can_approve"] is False
    assert "自己提交" in gates["approval_summary"]["viewer_approve_reason"]
    assert gates["can_merge"] is False
    assert "落后" in gates["merge_gate_reason"]
