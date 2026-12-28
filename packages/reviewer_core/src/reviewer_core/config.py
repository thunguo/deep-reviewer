"""Centralized Pydantic v2 settings for DeepReviewer."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_PROJECT_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Core app
    app_env: str = "development"
    app_secret_key: str = "dev-secret-key-change-in-production-32bytes"
    token_encryption_key: str = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
    api_host: str = "0.0.0.0"  # noqa: S104
    api_port: int = 8000
    web_base_url: str = "http://localhost:3000"
    api_base_url: str = "http://localhost:8000"
    enable_dev_auth: bool = True

    # PostgreSQL (Unified: App + LangGraph Checkpointer/Store + DBOS)
    database_url: str = "postgresql+psycopg://deepreviewer:deepreviewer@localhost:5432/deepreviewer"
    langgraph_pg_uri: str = "postgresql://deepreviewer:deepreviewer@localhost:5432/deepreviewer"
    dbos_database_url: str = "postgresql://deepreviewer:deepreviewer@localhost:5432/deepreviewer"

    # GitHub OAuth App & Platform Admin Bootstrap
    github_oauth_client_id: str = ""
    github_oauth_client_secret: str = ""
    github_oauth_redirect_uri: str = "http://localhost:8000/api/auth/github/callback"
    github_webhook_secret: str = "dev-webhook-secret"
    admin_github_logins: str = "seata-admin"

    @property
    def admin_login_set(self) -> set[str]:
        return {x.strip().lower() for x in self.admin_github_logins.split(",") if x.strip()}

    # sub2api LLM Model Gateway
    sub2api_base_url: str = "http://localhost:8080"
    sub2api_api_key: str = ""
    model_chief_reviewer: str = "anthropic:claude-sonnet-4-6"
    model_invariant_reviewer: str = "anthropic:claude-sonnet-4-6"
    model_static_auditor: str = "openai:gpt-4.1-mini"
    model_e2e_engineer: str = "anthropic:claude-sonnet-4-6"
    model_conflict_specialist: str = "anthropic:claude-sonnet-4-6"
    model_rubric_grader: str = "anthropic:claude-sonnet-4-6"

    # Sandbox & Workspace Runtime
    sandbox_driver: Literal["docker_isolated_pod", "opensandbox", "local_worktree"] = "docker_isolated_pod"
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
    def has_live_llm_key(self) -> bool:
        return bool(self.sub2api_api_key.strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings."""
    return Settings()
