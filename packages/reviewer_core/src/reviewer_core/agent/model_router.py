"""Native multi-protocol ModelRouterFactory with retry backoff and optional secondary provider failover."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from langchain_anthropic import ChatAnthropic
from langchain_core.callbacks import (
    AsyncCallbackManagerForLLMRun,
    CallbackManagerForLLMRun,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from pydantic import ConfigDict, Field, SecretStr

from reviewer_core.agent.provider_presets import (
    get_provider_preset,
    resolve_tier_models,
)
from reviewer_core.config import Settings

logger = logging.getLogger(__name__)

AgentRole = Literal[
    "chief_reviewer",
    "invariant_reviewer",
    "static_auditor",
    "e2e_engineer",
    "conflict_specialist",
    "rubric_grader",
]


class ResilientChatModel(BaseChatModel):
    """BaseChatModel-compatible wrapper providing transparent failover to a secondary LLM provider.

    Satisfies `isinstance(model, BaseChatModel)` required by LangGraph / DeepAgents while delegating
    tool-bound runnables via LangChain native `.with_fallbacks([...])`.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    primary: BaseChatModel
    fallback: BaseChatModel
    primary_label: str = "primary"
    fallback_label: str = "fallback"
    on_fallback: Callable[[str, str, Exception], None] | None = Field(default=None, exclude=True)

    @property
    def _llm_type(self) -> str:
        return f"resilient:{self.primary._llm_type}"

    def _notify_fallback(self, exc: Exception) -> None:
        logger.warning(
            "LLM primary (%s) failed (%s: %s); failing over to secondary (%s)",
            self.primary_label,
            type(exc).__name__,
            str(exc)[:200],
            self.fallback_label,
        )
        if self.on_fallback is not None:
            with contextlib.suppress(Exception):
                self.on_fallback(self.primary_label, self.fallback_label, exc)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        try:
            return self.primary._generate(
                messages, stop=stop, run_manager=run_manager, **kwargs
            )
        except Exception as exc:
            self._notify_fallback(exc)
            return self.fallback._generate(
                messages, stop=stop, run_manager=run_manager, **kwargs
            )

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        try:
            return await self.primary._agenerate(
                messages, stop=stop, run_manager=run_manager, **kwargs
            )
        except Exception as exc:
            self._notify_fallback(exc)
            return await self.fallback._agenerate(
                messages, stop=stop, run_manager=run_manager, **kwargs
            )

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[Any, Any]:
        primary_bound = self.primary.bind_tools(tools, tool_choice=tool_choice, **kwargs)
        fallback_bound = self.fallback.bind_tools(tools, tool_choice=tool_choice, **kwargs)
        return primary_bound.with_fallbacks([fallback_bound])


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
    provider_preset: str = "custom"
    supports_prompt_cache_key: bool = True
    supports_reasoning_effort: bool = True
    max_retries: int = 2
    fallback_provider_preset: str | None = None
    fallback_base_url: str | None = None
    fallback_api_key: str | None = None
    fallback_role_models: dict[str, str] | None = None
    on_fallback: Callable[[str, str, Exception], None] | None = None


class ModelRouterFactory:
    """Instantiates role-tiered native LangChain chat models with retry backoff and optional secondary failover."""

    def __init__(self, config: ModelRouterConfig) -> None:
        self.config = config

    @property
    def has_fallback(self) -> bool:
        return bool(
            self.config.fallback_provider_preset
            and (
                self.config.fallback_api_key
                or not get_provider_preset(self.config.fallback_provider_preset).requires_api_key
            )
        )

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        tenant_base_url: str | None = None,
        tenant_api_key: str | None = None,
        role_overrides: dict[str, str] | None = None,
        provider_preset: str | None = None,
        llm_tier: str | None = None,
        fallback_provider_preset: str | None = None,
        fallback_base_url: str | None = None,
        fallback_api_key: str | None = None,
        fallback_tier: str | None = None,
        max_retries: int = 2,
        on_fallback: Callable[[str, str, Exception], None] | None = None,
    ) -> ModelRouterFactory:
        preset_id = (provider_preset or settings.llm_provider_preset or "custom").strip().lower()
        preset = get_provider_preset(preset_id)

        if preset_id != "custom" or llm_tier is not None:
            role_models = resolve_tier_models(preset_id, llm_tier or settings.llm_tier)
        else:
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

        raw_base = (tenant_base_url or "").strip()
        if not raw_base:
            if preset_id != "custom" and preset.default_base_url:
                raw_base = preset.default_base_url
            else:
                raw_base = settings.sub2api_base_url or preset.default_base_url

        raw_key = (tenant_api_key or "").strip() or settings.sub2api_api_key
        if not raw_key and not preset.requires_api_key:
            raw_key = "ollama"

        # Optional secondary fallback provider resolution
        fb_preset_clean = (fallback_provider_preset or "").strip().lower() or None
        fb_base_clean: str | None = None
        fb_key_clean: str | None = None
        fb_role_models: dict[str, str] | None = None
        if fb_preset_clean:
            fb_preset = get_provider_preset(fb_preset_clean)
            fb_base_clean = (fallback_base_url or "").strip() or fb_preset.default_base_url
            fb_key_clean = (fallback_api_key or "").strip() or (
                "ollama" if not fb_preset.requires_api_key else None
            )
            if fb_key_clean:
                fb_role_models = resolve_tier_models(
                    fb_preset.id, fallback_tier or llm_tier or settings.llm_tier
                )

        return cls(
            ModelRouterConfig(
                sub2api_base_url=raw_base.rstrip("/"),
                sub2api_api_key=raw_key,
                role_models=role_models,
                provider_preset=preset.id,
                supports_prompt_cache_key=preset.supports_prompt_cache_key,
                supports_reasoning_effort=preset.supports_reasoning_effort,
                max_retries=max(0, min(max_retries, 5)),
                fallback_provider_preset=fb_preset_clean if fb_role_models else None,
                fallback_base_url=fb_base_clean.rstrip("/") if fb_base_clean else None,
                fallback_api_key=fb_key_clean,
                fallback_role_models=fb_role_models,
                on_fallback=on_fallback,
            )
        )

    def spec_for_role(self, role: AgentRole) -> str:
        return self.config.role_models.get(role, self.config.role_models["chief_reviewer"])

    def _build_single_model(
        self,
        *,
        spec: str,
        preset_id: str,
        base_url: str,
        api_key: str,
        supports_prompt_cache_key: bool,
        supports_reasoning_effort: bool,
        temperature: float,
        effort_override: str | None,
        prompt_cache_key: str | None,
        prompt_cache_retention: str | None,
        max_tokens: int | None,
    ) -> BaseChatModel:
        provider, model_name, effort = parse_model_spec_with_effort(spec)
        if effort_override:
            effort = effort_override.strip().lower()

        preset = get_provider_preset(preset_id)
        if preset.protocol != "multi":
            provider = preset.protocol

        eff_key = api_key or (
            "ollama" if not preset.requires_api_key else "sk-deepreviewer-placeholder"
        )

        if provider == "anthropic":
            anthropic_base = base_url[:-3] if base_url.endswith("/v1") else base_url
            return ChatAnthropic(
                model_name=model_name,
                api_key=SecretStr(eff_key),
                base_url=anthropic_base or "https://api.anthropic.com",
                temperature=temperature,
                max_tokens_to_sample=max_tokens or 6144,
                timeout=120.0,
                max_retries=self.config.max_retries,
                stop=None,
            )

        if provider in {"google_genai", "google", "gemini"}:
            return ChatGoogleGenerativeAI(
                model=model_name,
                google_api_key=eff_key,
                temperature=temperature,
                max_retries=self.config.max_retries,
                client_options={"api_endpoint": base_url} if base_url else None,
            )

        openai_base = base_url if base_url.endswith("/v1") else f"{base_url}/v1"
        openai_kwargs: dict[str, object] = {
            "model": model_name,
            "api_key": SecretStr(eff_key),
            "base_url": openai_base,
            "use_responses_api": False,
            "timeout": 120.0,
            "max_retries": self.config.max_retries,
        }

        if supports_prompt_cache_key:
            extra_body: dict[str, Any] = {}
            if prompt_cache_key:
                scoped_key = (
                    f"{prompt_cache_key}:{effort}"
                    if (effort and supports_reasoning_effort)
                    else prompt_cache_key
                )
                extra_body["prompt_cache_key"] = scoped_key
            if prompt_cache_retention:
                extra_body["prompt_cache_retention"] = prompt_cache_retention
            if extra_body:
                openai_kwargs["extra_body"] = extra_body

        if effort and supports_reasoning_effort:
            openai_kwargs["reasoning_effort"] = effort
        else:
            openai_kwargs["temperature"] = temperature
            if max_tokens is not None and max_tokens > 0:
                openai_kwargs["max_tokens"] = max_tokens

        return ChatOpenAI(**openai_kwargs)  # type: ignore[arg-type]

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
        """Build a native provider chat model (wrapped with ResilientChatModel when a fallback channel is configured)."""
        primary_spec = self.spec_for_role(role)
        primary = self._build_single_model(
            spec=primary_spec,
            preset_id=self.config.provider_preset,
            base_url=self.config.sub2api_base_url,
            api_key=self.config.sub2api_api_key,
            supports_prompt_cache_key=self.config.supports_prompt_cache_key,
            supports_reasoning_effort=self.config.supports_reasoning_effort,
            temperature=temperature,
            effort_override=effort_override,
            prompt_cache_key=prompt_cache_key,
            prompt_cache_retention=prompt_cache_retention,
            max_tokens=max_tokens,
        )

        if (
            self.config.fallback_provider_preset
            and self.config.fallback_role_models
            and self.config.fallback_api_key
        ):
            fb_preset = get_provider_preset(self.config.fallback_provider_preset)
            fb_spec = self.config.fallback_role_models.get(
                role, self.config.fallback_role_models["chief_reviewer"]
            )
            fallback = self._build_single_model(
                spec=fb_spec,
                preset_id=fb_preset.id,
                base_url=self.config.fallback_base_url or fb_preset.default_base_url,
                api_key=self.config.fallback_api_key,
                supports_prompt_cache_key=fb_preset.supports_prompt_cache_key,
                supports_reasoning_effort=fb_preset.supports_reasoning_effort,
                temperature=temperature,
                effort_override=effort_override,
                prompt_cache_key=f"{prompt_cache_key}:fb" if prompt_cache_key else None,
                prompt_cache_retention=prompt_cache_retention,
                max_tokens=max_tokens,
            )
            return ResilientChatModel(
                primary=primary,
                fallback=fallback,
                primary_label=f"{self.config.provider_preset}:{primary_spec}",
                fallback_label=f"{fb_preset.id}:{fb_spec}",
                on_fallback=self.config.on_fallback,
            )

        return primary
