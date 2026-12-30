"""Centralized Pydantic v2 settings for DeepReviewer v1.0 (backward compatible with legacy SUB2API_* env vars)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_PROJECT_ROOT = Path(__file__).resolve().parents[4]

DEFAULT_INSECURE_APP_SECRET = "dev-secret-key-change-in-production-32bytes"
DEFAULT_INSECURE_ENC_KEY = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # Core app & deployment mode
    app_env: str = "development"
    app_secret_key: str = DEFAULT_INSECURE_APP_SECRET
    token_encryption_key: str = DEFAULT_INSECURE_ENC_KEY
    allow_insecure_dev_secrets: bool = False
    api_host: str = "0.0.0.0"  # noqa: S104
    api_port: int = 8000
    web_base_url: str = "http://localhost:3000"
    api_base_url: str = "http://localhost:8000"
    enable_dev_auth: bool = False
    initial_setup_token: str = ""
    default_ui_language: Literal["auto", "zh-CN", "en-US"] = "auto"

    # PostgreSQL (Unified: App + LangGraph Checkpointer/Store + DBOS)
    database_url: str = "postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/deepreviewer"
    langgraph_pg_uri: str = "postgresql://deepreviewer:deepreviewer@localhost:5432/deepreviewer"
    dbos_database_url: str = "postgresql://deepreviewer:deepreviewer@localhost:5432/deepreviewer"

    # GitHub OAuth App, GitLab OAuth2, Generic OIDC SSO (Community/Team mode) & Enterprise Forge
    forge_api_base_url: str = ""
    forge_ca_bundle: str = ""
    github_oauth_client_id: str = ""
    github_oauth_client_secret: str = ""
    github_oauth_redirect_uri: str = "http://localhost:8000/api/auth/github/callback"
    gitlab_oauth_client_id: str = ""
    gitlab_oauth_client_secret: str = ""
    gitlab_oauth_base_url: str = "https://gitlab.com"
    gitlab_oauth_redirect_uri: str = "http://localhost:8000/api/auth/gitlab/callback"
    gitlab_oauth_scopes: str = "read_user api"
    oidc_issuer_url: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = "http://localhost:8000/api/auth/oidc/callback"
    oidc_scopes: str = "openid profile email"
    oidc_display_name: str = "Enterprise SSO (OIDC)"
    oidc_groups_claim: str = "groups"
    oidc_admin_groups: str = ""
    oidc_maintainer_groups: str = ""
    admin_emails: str = ""
    github_webhook_secret: str = "dev-webhook-secret"
    admin_github_logins: str = ""
    contributor_daily_review_limit: int = 3

    @property
    def admin_login_set(self) -> set[str]:
        return {x.strip().lower() for x in self.admin_github_logins.split(",") if x.strip()}

    @property
    def admin_email_set(self) -> set[str]:
        return {x.strip().lower() for x in self.admin_emails.split(",") if x.strip()}

    @property
    def oidc_admin_group_set(self) -> set[str]:
        return {x.strip().lower() for x in self.oidc_admin_groups.split(",") if x.strip()}

    @property
    def oidc_maintainer_group_set(self) -> set[str]:
        return {x.strip().lower() for x in self.oidc_maintainer_groups.split(",") if x.strip()}

    @property
    def gitlab_oauth_enabled(self) -> bool:
        return bool(self.gitlab_oauth_client_id.strip() and self.gitlab_oauth_client_secret.strip())

    @property
    def oidc_enabled(self) -> bool:
        return bool(self.oidc_issuer_url.strip() and self.oidc_client_id.strip())

    @property
    def has_any_oauth_provider(self) -> bool:
        return bool(self.github_oauth_client_id.strip()) or self.gitlab_oauth_enabled or self.oidc_enabled

    # Multi-provider LLM Gateway (supports canonical LLM_* and legacy SUB2API_* aliases)
    llm_provider_preset: str = "custom"
    llm_tier: Literal["economy", "balanced", "deep"] = "balanced"
    sub2api_base_url: str = Field(
        default="http://localhost:8080",
        validation_alias=AliasChoices("LLM_BASE_URL", "SUB2API_BASE_URL"),
    )
    sub2api_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("LLM_API_KEY", "SUB2API_API_KEY"),
    )
    model_chief_reviewer: str = "anthropic:claude-sonnet-4-6"
    model_invariant_reviewer: str = "anthropic:claude-sonnet-4-6"
    model_static_auditor: str = "openai:gpt-4.1-mini"
    model_e2e_engineer: str = "anthropic:claude-sonnet-4-6"
    model_conflict_specialist: str = "anthropic:claude-sonnet-4-6"
    model_rubric_grader: str = "anthropic:claude-sonnet-4-6"

    # Cost budget guardrails
    daily_budget_usd: float | None = None
    monthly_budget_usd: float | None = None
    budget_alert_ratio: float = 0.8
    metrics_bearer_token: str = ""
    allow_private_webhook_targets: bool = False
    llm_interactive_rpm: int = 12
    llm_heavy_rpm: int = 6

    # Sandbox & Workspace Runtime
    sandbox_driver: Literal["docker_isolated_pod", "opensandbox", "local_worktree"] = "docker_isolated_pod"
    sandbox_network_mode: Literal["bridge", "none"] = "bridge"
    docker_host: str = ""
    docker_oci_runtime: str = ""
    opensandbox_server_url: str = "http://localhost:8090"
    opensandbox_api_key: str = ""
    workspace_root_dir: Path = Field(default_factory=lambda: _PROJECT_ROOT / ".data" / "workspaces")
    git_mirror_root_dir: Path = Field(default_factory=lambda: _PROJECT_ROOT / ".data" / "mirrors")
    packs_dir: Path = Field(default_factory=lambda: _PROJECT_ROOT / "packs")
    workspace_suspend_ttl_hours: int = 48
    max_concurrent_reviews: int = 4

    # Patrol, Proactive Auto-Review (Draft-Only) & Webhook-Free Staggered PR Merge Polling
    default_patrol_cron: str = "0 9 * * *"
    pr_merge_poll_cron: str = "0 */2 * * *"
    pr_merge_poll_stagger_seconds: float = 15.0
    pr_merge_poll_min_rate_limit: int = 100
    auto_review_enabled: bool = True
    auto_review_cron: str = "*/15 * * * *"
    auto_review_batch_size: int = 2
    auto_review_stagger_seconds: float = 8.0

    # Observability & Cost Accounting
    langfuse_enabled: bool = False
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3100"
    langfuse_public_url: str = ""
    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "deepreviewer"
    otel_service_name: str = "deepreviewer"
    otel_exporter_otlp_endpoint: str = ""
    model_pricing_json: str = ""
    api_cost_multiplier: float = 1.0
    usd_to_cny_rate: float = 7.2

    @property
    def llm_base_url(self) -> str:
        return self.sub2api_base_url

    @property
    def llm_api_key(self) -> str:
        return self.sub2api_api_key

    @property
    def has_live_llm_key(self) -> bool:
        return bool(self.sub2api_api_key.strip()) or self.llm_provider_preset == "ollama"

    def insecure_secret_issues(self) -> list[str]:
        """Return security issues if built-in default or weak cryptographic secrets are configured."""
        issues: list[str] = []
        raw_secret = (self.app_secret_key or "").strip()
        if not raw_secret or raw_secret == DEFAULT_INSECURE_APP_SECRET:
            issues.append("APP_SECRET_KEY is using the built-in insecure development default.")
        elif len(raw_secret) < 32:
            issues.append("APP_SECRET_KEY is shorter than 32 characters.")

        raw_enc = (self.token_encryption_key or "").strip()
        if not raw_enc or raw_enc == DEFAULT_INSECURE_ENC_KEY:
            issues.append("TOKEN_ENCRYPTION_KEY is using the built-in all-zero development default.")
        return issues

    @property
    def secrets_hardened(self) -> bool:
        return len(self.insecure_secret_issues()) == 0


def validate_production_secrets(cfg: Settings) -> list[str]:
    """Check secret hardening; raise RuntimeError in APP_ENV=production unless explicitly overridden."""
    issues = cfg.insecure_secret_issues()
    if (
        issues
        and (cfg.app_env or "").strip().lower() == "production"
        and not cfg.allow_insecure_dev_secrets
    ):
        joined = "; ".join(issues)
        raise RuntimeError(
            f"Refusing to start in APP_ENV=production with insecure secrets: {joined} "
            "Generate strong random keys via "
            "`python3 -c 'import secrets; print(secrets.token_urlsafe(48))'` (APP_SECRET_KEY) and "
            "`python3 -c 'import secrets; print(secrets.token_hex(32))'` (TOKEN_ENCRYPTION_KEY), "
            "or set ALLOW_INSECURE_DEV_SECRETS=true only for isolated testing."
        )
    return issues


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings."""
    return Settings()
