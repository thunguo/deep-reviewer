"""Pydantic request & response schemas for the DeepReviewer REST API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class DevLoginRequest(BaseModel):
    github_login: str = "admin"
    name: str = "Platform Owner"
    role: str | None = None
    github_repo_permission: str | None = None
    seed_demo_data: bool = True


class SoloSetupInitRequest(BaseModel):
    setup_token: str = Field(..., min_length=6, max_length=256)
    admin_password: str = Field(..., min_length=8, max_length=128)
    forge_type: Literal["github", "gitlab"] = "github"
    github_pat: str = Field(..., min_length=12, max_length=400)
    forge_api_base_url: str | None = None
    llm_provider_preset: str = "openai"
    llm_base_url: str | None = None
    llm_api_key: str = ""
    llm_tier: str = Field(default="balanced", pattern="^(economy|balanced|deep)$")
    first_repo_full_name: str | None = None
    default_ui_language: str = Field(default="auto", pattern="^(auto|zh-CN|en-US)$")


class SoloLoginRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=128)


class UpgradeDeploymentModeRequest(BaseModel):
    deployment_mode: str = Field(..., pattern="^(solo|community)$")
    new_admin_password: str | None = Field(default=None, min_length=8, max_length=128)


class LLMTestRequest(BaseModel):
    provider_preset: str = "openai"
    base_url: str | None = None
    api_key: str = ""
    model_spec: str | None = None


class UpdateUserPreferencesRequest(BaseModel):
    ui_language: str = Field(..., pattern="^(auto|zh-CN|en-US)$")


class UpdateUserRoleRequest(BaseModel):
    role: str = Field(..., pattern="^(admin|maintainer|contributor)$")
    role_override: str | None = Field(default=None, pattern="^(admin|maintainer|contributor)?$")
    github_repo_permissions: dict[str, str] | None = None


class UpdateSettingsRequest(BaseModel):
    # Canonical v1.0 LLM & instance settings (legacy sub2api_* fields remain fully supported)
    llm_provider_preset: str | None = None
    llm_tier: str | None = Field(default=None, pattern="^(economy|balanced|deep)$")
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    sub2api_base_url: str | None = None
    sub2api_api_key: str | None = None
    model_overrides: dict[str, str] | None = None
    default_patrol_cron: str | None = None
    auto_publish_patrol_comments: bool | None = None
    langfuse_enabled: bool | None = None
    langsmith_enabled: bool | None = None
    daily_budget_usd: float | None = Field(default=None, ge=0.0)
    monthly_budget_usd: float | None = Field(default=None, ge=0.0)
    budget_alert_ratio: float | None = Field(default=None, ge=0.1, le=1.0)
    contributor_daily_review_limit: int | None = Field(default=None, ge=0, le=500)
    default_ui_language: str | None = Field(default=None, pattern="^(auto|zh-CN|en-US)$")
    fallback_llm_provider_preset: str | None = None
    fallback_llm_base_url: str | None = None
    fallback_llm_api_key: str | None = None
    fallback_llm_tier: str | None = Field(default=None, pattern="^(economy|balanced|deep)$")
    retention_days: int | None = Field(default=None, ge=7, le=3650)


class CreateRepoRequest(BaseModel):
    full_name: str = Field(..., examples=["owner/repo"])
    default_branch: str | None = None
    pack_id: str | None = None
    patrol_enabled: bool = True
    patrol_cron: str = "0 9 * * *"
    auto_publish_reviews: bool = False
    is_community_shared: bool = False
    clone_url: str | None = None
    forge_type: str = Field(default="github", pattern="^(github|gitlab)$")
    forge_api_base_url: str | None = None
    review_language: str = Field(default="auto", pattern="^(auto|en|zh)$")
    sandbox_mode: str = Field(default="auto", pattern="^(auto|custom_image|readonly_no_sandbox)$")
    sandbox_network_mode: str = Field(default="bridge", pattern="^(bridge|none)$")
    sandbox_image_override: str | None = None
    auto_review_enabled: bool = True
    commit_status_mode: str = Field(default="off", pattern="^(off|on_publish|on_review)$")
    webhook_enabled: bool = False
    webhook_secret: str | None = None
    contributor_daily_limit: int | None = Field(default=None, ge=0, le=500)


class UpdateRepoRequest(BaseModel):
    default_branch: str | None = None
    pack_id: str | None = None
    patrol_enabled: bool | None = None
    patrol_cron: str | None = None
    auto_publish_reviews: bool | None = None
    is_community_shared: bool | None = None
    forge_api_base_url: str | None = None
    review_language: str | None = Field(default=None, pattern="^(auto|en|zh)$")
    sandbox_mode: str | None = Field(default=None, pattern="^(auto|custom_image|readonly_no_sandbox)$")
    sandbox_network_mode: str | None = Field(default=None, pattern="^(bridge|none)$")
    sandbox_image_override: str | None = None
    auto_review_enabled: bool | None = None
    commit_status_mode: str | None = Field(
        default=None, pattern="^(off|on_publish|on_review)$"
    )
    webhook_enabled: bool | None = None
    webhook_secret: str | None = None
    clear_webhook_secret: bool = False
    contributor_daily_limit: int | None = Field(default=None, ge=0, le=500)
    clear_contributor_daily_limit: bool = False


class RotateWebhookSecretRequest(BaseModel):
    enable_webhook: bool = True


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
    response_language: Literal["zh", "en"] | None = None
    context_finding_ids: list[str] = Field(default_factory=list, max_length=10)
    context_files: list[str] = Field(default_factory=list, max_length=10)
    context_ci_checks: list[str] = Field(default_factory=list, max_length=10)
    allow_sandbox: bool = False


class AcceptVerificationsRequest(BaseModel):
    finding_ids: list[str] = Field(..., min_length=1, max_length=50)
    run_id: str | None = None
    note: str = Field(default="", max_length=500)


class AutofixVerifyRequest(BaseModel):
    finding_ids: list[str] = Field(..., min_length=1, max_length=15)
    run_id: str | None = None
    allow_sandbox: bool = True


class AutofixPushBranchRequest(BaseModel):
    confirm_push: bool = False
    commit_message: str | None = Field(default=None, max_length=200)


class ConflictPublishRequest(BaseModel):
    dry_run: bool = False


class UpdateRepoProfileRequest(BaseModel):
    pack_yaml: str | None = None
    rubric_markdown: str | None = None
    skills_json: list[dict[str, Any]] | None = None


class CreateNotificationChannelRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    channel_type: str = Field(..., pattern="^(slack|discord|feishu|telegram|webhook)$")
    target_url: str = Field(..., min_length=4, max_length=2000)
    signing_secret: str | None = None
    repository_id: str | None = None
    events: list[str] = Field(
        default_factory=lambda: ["review_draft_ready", "patrol_summary", "budget_alert"]
    )
    enabled: bool = True


class UpdateNotificationChannelRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    target_url: str | None = Field(default=None, min_length=4, max_length=2000)
    signing_secret: str | None = None
    events: list[str] | None = None
    enabled: bool | None = None


class UpdateFindingRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    body_markdown: str | None = Field(default=None, min_length=1, max_length=12000)
    suggested_code: str | None = Field(default=None, max_length=8000)
    severity: str | None = Field(default=None, pattern="^(P0|P1|P2)$")


class CreateManualFindingRequest(BaseModel):
    run_id: str | None = None
    file_path: str = Field(..., min_length=1, max_length=500)
    line_start: int = Field(..., ge=1)
    line_end: int | None = Field(default=None, ge=1)
    side: str = Field(default="RIGHT", pattern="^(LEFT|RIGHT)$")
    severity: str = Field(default="P1", pattern="^(P0|P1|P2)$")
    title: str = Field(..., min_length=1, max_length=255)
    body_markdown: str = Field(..., min_length=1, max_length=12000)
    suggested_code: str | None = Field(default=None, max_length=8000)


class ReplyReviewThreadRequest(BaseModel):
    body: str = Field(..., min_length=1, max_length=8000)


class ResolveReviewThreadRequest(BaseModel):
    resolved: bool = True


class DraftThreadReplyRequest(BaseModel):
    instruction: str = Field(default="", max_length=1000)


class BatchReviewPullRequestsPayload(BaseModel):
    pr_ids: list[str] = Field(..., min_length=1, max_length=5)


class GenericActionResponse(BaseModel):
    ok: bool = True
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
