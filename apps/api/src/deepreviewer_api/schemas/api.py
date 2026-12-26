"""Pydantic request & response schemas for the DeepReviewer REST API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class DevLoginRequest(BaseModel):
    github_login: str = "seata-admin"
    name: str = "Seata-Go Platform Owner"
    role: str | None = None
    github_repo_permission: str | None = None
    seed_demo_data: bool = True


class UpdateUserRoleRequest(BaseModel):
    role: str = Field(..., pattern="^(admin|maintainer|contributor)$")
    github_repo_permissions: dict[str, str] | None = None


class UpdateSettingsRequest(BaseModel):
    sub2api_base_url: str | None = None
    sub2api_api_key: str | None = None
    model_overrides: dict[str, str] | None = None
    default_patrol_cron: str | None = None
    auto_publish_patrol_comments: bool | None = None
    langfuse_enabled: bool | None = None
    langsmith_enabled: bool | None = None


class CreateRepoRequest(BaseModel):
    full_name: str = Field(..., examples=["apache/incubator-seata-go"])
    default_branch: str | None = None
    pack_id: str | None = None
    patrol_enabled: bool = True
    patrol_cron: str = "0 9 * * *"
    auto_publish_reviews: bool = False
    is_community_shared: bool = False
    clone_url: str | None = None


class UpdateRepoRequest(BaseModel):
    default_branch: str | None = None
    pack_id: str | None = None
    patrol_enabled: bool | None = None
    patrol_cron: str | None = None
    auto_publish_reviews: bool | None = None


class TriggerReviewRequest(BaseModel):
    repository_id: str
    pr_number: int
    pr_title: str = ""
    pr_author: str = ""
    pr_body: str = ""
    pr_url: str = ""
    base_branch: str | None = None
    pr_ref: str | None = None
    raw_diff: str = ""
    pr_labels: list[str] = Field(default_factory=list)
    run_sync: bool = True


class PublishReviewRequest(BaseModel):
    finding_ids: list[str] = Field(default_factory=list)
    event: str = "COMMENT"
    include_summary: bool = True


class FindingFeedbackRequest(BaseModel):
    status: str = Field(..., pattern="^(FALSE_POSITIVE|DISMISSED|PENDING)$")
    note: str = ""


class ResolveFindingRequest(BaseModel):
    resolution_status: str = Field(
        ..., pattern="^(OPEN|ADDRESSED|WONT_FIX|FALSE_POSITIVE)$"
    )
    note: str = ""


class ApprovePullRequestPayload(BaseModel):
    body: str = Field(default="", max_length=4000)


class MergePullRequestPayload(BaseModel):
    merge_method: str = Field(default="squash", pattern="^(squash|merge|rebase)$")
    commit_title: str | None = None


class SyncPullRequestsPayload(BaseModel):
    repository_id: str | None = None


class AskPullRequestQuestionPayload(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    run_id: str | None = None


class ConflictPublishRequest(BaseModel):
    dry_run: bool = False


class GenericActionResponse(BaseModel):
    ok: bool = True
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
