"""Native multi-protocol ModelRouterFactory for self-hosted sub2api gateway.

CRITICAL DESIGN INSIGHT (verified against deepagents._models):
sub2api serves native Anthropic (/v1/messages), OpenAI (/v1/chat/completions), and Gemini (/v1beta).
By instantiating native ChatAnthropic / ChatOpenAI / ChatGoogleGenerativeAI pointed at sub2api's
base_url (instead of routing Claude through ChatOpenAI), deepagents preserves:
  - get_model_provider(model) == 'anthropic'
  - AnthropicPromptCachingMiddleware (70-85% cache savings on long reviews!)
  - Native Claude/OpenAI/Gemini HarnessProfiles
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from reviewer_core.config import Settings

AgentRole = Literal[
    "chief_reviewer",
    "invariant_reviewer",
    "static_auditor",
    "e2e_engineer",
    "conflict_specialist",
    "rubric_grader",
]


def parse_model_spec_with_effort(spec: str) -> tuple[str, str, str | None]:
    """Parse `[provider:]model_name[@effort]` into `(provider, model_name, reasoning_effort)`."""
    clean = spec.strip()
    effort: str | None = None
    if "@" in clean:
        base_part, effort_part = clean.rsplit("@", 1)
        if effort_part.strip().lower() in {"minimal", "low", "medium", "high", "xhigh"}:
            clean = base_part.strip()
            effort = effort_part.strip().lower()

    if ":" in clean:
        provider, model_name = clean.split(":", 1)
        return provider.strip().lower(), model_name.strip(), effort
    lower = clean.lower()
    if lower.startswith("claude"):
        return "anthropic", clean, effort
    if lower.startswith("gemini"):
        return "google_genai", clean, effort
    return "openai", clean, effort


def parse_model_spec(spec: str) -> tuple[str, str]:
    """Parse `provider:model_name[@effort]` or auto-detect provider from bare model identifier."""
    provider, model_name, _effort = parse_model_spec_with_effort(spec)
    return provider, model_name


@dataclass(slots=True)
class ModelRouterConfig:
    sub2api_base_url: str
    sub2api_api_key: str
    role_models: dict[str, str]


class ModelRouterFactory:
    """Instantiates role-tiered native LangChain chat models routed through sub2api."""

    def __init__(self, config: ModelRouterConfig) -> None:
        self.config = config

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        tenant_base_url: str | None = None,
        tenant_api_key: str | None = None,
        role_overrides: dict[str, str] | None = None,
    ) -> ModelRouterFactory:
        role_models = {
            "chief_reviewer": settings.model_chief_reviewer,
            "invariant_reviewer": settings.model_invariant_reviewer,
            "static_auditor": settings.model_static_auditor,
            "e2e_engineer": settings.model_e2e_engineer,
            "conflict_specialist": settings.model_conflict_specialist,
            "rubric_grader": settings.model_rubric_grader,
        }
        if role_overrides:
            for k, v in role_overrides.items():
                if v and v.strip():
                    role_models[k] = v.strip()
        return cls(
            ModelRouterConfig(
                sub2api_base_url=(tenant_base_url or settings.sub2api_base_url).rstrip("/"),
                sub2api_api_key=tenant_api_key or settings.sub2api_api_key,
                role_models=role_models,
            )
        )

    def spec_for_role(self, role: AgentRole) -> str:
        return self.config.role_models.get(role, self.config.role_models["chief_reviewer"])

    def build_model(
        self,
        role: AgentRole,
        *,
        temperature: float = 0.0,
        effort_override: str | None = None,
        prompt_cache_key: str | None = None,
        prompt_cache_retention: str | None = "24h",
        max_tokens: int | None = None,
    ) -> BaseChatModel:
        """Build a native provider chat model pointed at sub2api with effort-isolated 24h prompt caching."""
        spec = self.spec_for_role(role)
        provider, model_name, effort = parse_model_spec_with_effort(spec)
        if effort_override:
            effort = effort_override.strip().lower()
        base_url = self.config.sub2api_base_url
        api_key = self.config.sub2api_api_key or "sk-sub2api-placeholder"

        if provider == "anthropic":
            # Native Anthropic Messages protocol -> preserves deepagents AnthropicPromptCachingMiddleware!
            anthropic_base = base_url[:-3] if base_url.endswith("/v1") else base_url
            return ChatAnthropic(
                model_name=model_name,
                api_key=SecretStr(api_key),
                base_url=anthropic_base,
                temperature=temperature,
                max_tokens_to_sample=max_tokens or 6144,
                timeout=120.0,
                stop=None,
            )

        if provider in {"google_genai", "google", "gemini"}:
            return ChatGoogleGenerativeAI(
                model=model_name,
                google_api_key=api_key,
                temperature=temperature,
                client_options={"api_endpoint": base_url} if base_url else None,
            )

        # OpenAI & OpenAI-compatible models via sub2api /v1 (supports @low / @medium / @high reasoning_effort + 24h prompt caching)
        openai_base = base_url if base_url.endswith("/v1") else f"{base_url}/v1"
        openai_kwargs: dict[str, object] = {
            "model": model_name,
            "api_key": SecretStr(api_key),
            "base_url": openai_base,
            "use_responses_api": False,
            "timeout": 120.0,
        }
        extra_body: dict[str, Any] = {}
        if prompt_cache_key:
            # Isolate cache key by effort so changing reasoning_effort never busts another tier's KV-cache
            scoped_key = f"{prompt_cache_key}:{effort}" if effort else prompt_cache_key
            extra_body["prompt_cache_key"] = scoped_key
        if prompt_cache_retention:
            extra_body["prompt_cache_retention"] = prompt_cache_retention
        if extra_body:
            openai_kwargs["extra_body"] = extra_body
        if effort:
            openai_kwargs["reasoning_effort"] = effort
        else:
            openai_kwargs["temperature"] = temperature
            if max_tokens is not None and max_tokens > 0:
                openai_kwargs["max_tokens"] = max_tokens
        return ChatOpenAI(**openai_kwargs)  # type: ignore[arg-type]
