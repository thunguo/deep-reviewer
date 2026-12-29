"""Multi-provider LLM presets with explicit protocol capability flags and 3-tier role routing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

LLMTier = Literal["economy", "balanced", "deep"]
LLMProtocol = Literal["openai", "anthropic", "google_genai", "multi"]


@dataclass(frozen=True, slots=True)
class ProviderPreset:
    id: str
    name: str
    description: str
    protocol: LLMProtocol
    default_base_url: str
    requires_api_key: bool
    supports_prompt_cache_key: bool
    supports_reasoning_effort: bool
    tiers: dict[LLMTier, dict[str, str]]


PROVIDER_PRESETS: dict[str, ProviderPreset] = {
    "openai": ProviderPreset(
        id="openai",
        name="OpenAI",
        description="Official OpenAI API with native prompt caching and reasoning effort controls.",
        protocol="openai",
        default_base_url="https://api.openai.com/v1",
        requires_api_key=True,
        supports_prompt_cache_key=True,
        supports_reasoning_effort=True,
        tiers={
            "economy": {
                "chief_reviewer": "openai:gpt-4.1-mini",
                "invariant_reviewer": "openai:gpt-4.1",
                "static_auditor": "openai:gpt-4.1-nano",
                "e2e_engineer": "openai:gpt-4.1-mini",
                "conflict_specialist": "openai:gpt-4.1-mini",
                "rubric_grader": "openai:gpt-4.1-nano",
            },
            "balanced": {
                "chief_reviewer": "openai:gpt-4.1",
                "invariant_reviewer": "openai:o4-mini@medium",
                "static_auditor": "openai:gpt-4.1-mini",
                "e2e_engineer": "openai:gpt-4.1",
                "conflict_specialist": "openai:gpt-4.1",
                "rubric_grader": "openai:gpt-4.1-mini",
            },
            "deep": {
                "chief_reviewer": "openai:o3@medium",
                "invariant_reviewer": "openai:o3@high",
                "static_auditor": "openai:gpt-4.1",
                "e2e_engineer": "openai:o4-mini@high",
                "conflict_specialist": "openai:o3@medium",
                "rubric_grader": "openai:gpt-4.1",
            },
        },
    ),
    "anthropic": ProviderPreset(
        id="anthropic",
        name="Anthropic Claude",
        description="Official Anthropic Messages API with native Anthropic prompt caching.",
        protocol="anthropic",
        default_base_url="https://api.anthropic.com",
        requires_api_key=True,
        supports_prompt_cache_key=False,
        supports_reasoning_effort=False,
        tiers={
            "economy": {
                "chief_reviewer": "anthropic:claude-haiku-4-5",
                "invariant_reviewer": "anthropic:claude-sonnet-4-6",
                "static_auditor": "anthropic:claude-haiku-4-5",
                "e2e_engineer": "anthropic:claude-haiku-4-5",
                "conflict_specialist": "anthropic:claude-sonnet-4-6",
                "rubric_grader": "anthropic:claude-haiku-4-5",
            },
            "balanced": {
                "chief_reviewer": "anthropic:claude-sonnet-4-6",
                "invariant_reviewer": "anthropic:claude-sonnet-4-6",
                "static_auditor": "anthropic:claude-haiku-4-5",
                "e2e_engineer": "anthropic:claude-sonnet-4-6",
                "conflict_specialist": "anthropic:claude-sonnet-4-6",
                "rubric_grader": "anthropic:claude-haiku-4-5",
            },
            "deep": {
                "chief_reviewer": "anthropic:claude-opus-4-6",
                "invariant_reviewer": "anthropic:claude-opus-4-6",
                "static_auditor": "anthropic:claude-sonnet-4-6",
                "e2e_engineer": "anthropic:claude-sonnet-4-6",
                "conflict_specialist": "anthropic:claude-opus-4-6",
                "rubric_grader": "anthropic:claude-sonnet-4-6",
            },
        },
    ),
    "gemini": ProviderPreset(
        id="gemini",
        name="Google Gemini",
        description="Google Gemini API with long-context Flash and Pro models.",
        protocol="google_genai",
        default_base_url="",
        requires_api_key=True,
        supports_prompt_cache_key=False,
        supports_reasoning_effort=False,
        tiers={
            "economy": {
                "chief_reviewer": "google_genai:gemini-2.5-flash",
                "invariant_reviewer": "google_genai:gemini-2.5-flash",
                "static_auditor": "google_genai:gemini-2.5-flash",
                "e2e_engineer": "google_genai:gemini-2.5-flash",
                "conflict_specialist": "google_genai:gemini-2.5-flash",
                "rubric_grader": "google_genai:gemini-2.5-flash",
            },
            "balanced": {
                "chief_reviewer": "google_genai:gemini-2.5-pro",
                "invariant_reviewer": "google_genai:gemini-2.5-pro",
                "static_auditor": "google_genai:gemini-2.5-flash",
                "e2e_engineer": "google_genai:gemini-2.5-flash",
                "conflict_specialist": "google_genai:gemini-2.5-pro",
                "rubric_grader": "google_genai:gemini-2.5-flash",
            },
            "deep": {
                "chief_reviewer": "google_genai:gemini-2.5-pro",
                "invariant_reviewer": "google_genai:gemini-2.5-pro",
                "static_auditor": "google_genai:gemini-2.5-pro",
                "e2e_engineer": "google_genai:gemini-2.5-pro",
                "conflict_specialist": "google_genai:gemini-2.5-pro",
                "rubric_grader": "google_genai:gemini-2.5-pro",
            },
        },
    ),
    "deepseek": ProviderPreset(
        id="deepseek",
        name="DeepSeek",
        description="DeepSeek OpenAI-compatible API (automatic prefix caching, no extra_body cache keys).",
        protocol="openai",
        default_base_url="https://api.deepseek.com/v1",
        requires_api_key=True,
        supports_prompt_cache_key=False,
        supports_reasoning_effort=False,
        tiers={
            "economy": {
                "chief_reviewer": "openai:deepseek-chat",
                "invariant_reviewer": "openai:deepseek-chat",
                "static_auditor": "openai:deepseek-chat",
                "e2e_engineer": "openai:deepseek-chat",
                "conflict_specialist": "openai:deepseek-chat",
                "rubric_grader": "openai:deepseek-chat",
            },
            "balanced": {
                "chief_reviewer": "openai:deepseek-chat",
                "invariant_reviewer": "openai:deepseek-reasoner",
                "static_auditor": "openai:deepseek-chat",
                "e2e_engineer": "openai:deepseek-chat",
                "conflict_specialist": "openai:deepseek-chat",
                "rubric_grader": "openai:deepseek-chat",
            },
            "deep": {
                "chief_reviewer": "openai:deepseek-reasoner",
                "invariant_reviewer": "openai:deepseek-reasoner",
                "static_auditor": "openai:deepseek-chat",
                "e2e_engineer": "openai:deepseek-reasoner",
                "conflict_specialist": "openai:deepseek-reasoner",
                "rubric_grader": "openai:deepseek-chat",
            },
        },
    ),
    "openrouter": ProviderPreset(
        id="openrouter",
        name="OpenRouter",
        description="Unified multi-model router via OpenAI-compatible API.",
        protocol="openai",
        default_base_url="https://openrouter.ai/api/v1",
        requires_api_key=True,
        supports_prompt_cache_key=False,
        supports_reasoning_effort=False,
        tiers={
            "economy": {
                "chief_reviewer": "openai:deepseek/deepseek-chat-v3-0324",
                "invariant_reviewer": "openai:anthropic/claude-sonnet-4",
                "static_auditor": "openai:google/gemini-2.5-flash",
                "e2e_engineer": "openai:deepseek/deepseek-chat-v3-0324",
                "conflict_specialist": "openai:deepseek/deepseek-chat-v3-0324",
                "rubric_grader": "openai:google/gemini-2.5-flash",
            },
            "balanced": {
                "chief_reviewer": "openai:anthropic/claude-sonnet-4",
                "invariant_reviewer": "openai:anthropic/claude-sonnet-4",
                "static_auditor": "openai:google/gemini-2.5-flash",
                "e2e_engineer": "openai:anthropic/claude-sonnet-4",
                "conflict_specialist": "openai:anthropic/claude-sonnet-4",
                "rubric_grader": "openai:google/gemini-2.5-flash",
            },
            "deep": {
                "chief_reviewer": "openai:anthropic/claude-opus-4",
                "invariant_reviewer": "openai:anthropic/claude-opus-4",
                "static_auditor": "openai:anthropic/claude-sonnet-4",
                "e2e_engineer": "openai:anthropic/claude-sonnet-4",
                "conflict_specialist": "openai:anthropic/claude-opus-4",
                "rubric_grader": "openai:anthropic/claude-sonnet-4",
            },
        },
    ),
    "ollama": ProviderPreset(
        id="ollama",
        name="Ollama (Local)",
        description="Local OpenAI-compatible Ollama server with zero cloud API cost.",
        protocol="openai",
        default_base_url="http://host.docker.internal:11434/v1",
        requires_api_key=False,
        supports_prompt_cache_key=False,
        supports_reasoning_effort=False,
        tiers={
            "economy": {
                "chief_reviewer": "openai:qwen2.5-coder:14b",
                "invariant_reviewer": "openai:qwen2.5-coder:14b",
                "static_auditor": "openai:qwen2.5-coder:7b",
                "e2e_engineer": "openai:qwen2.5-coder:14b",
                "conflict_specialist": "openai:qwen2.5-coder:14b",
                "rubric_grader": "openai:qwen2.5-coder:7b",
            },
            "balanced": {
                "chief_reviewer": "openai:qwen2.5-coder:32b",
                "invariant_reviewer": "openai:qwen2.5-coder:32b",
                "static_auditor": "openai:qwen2.5-coder:14b",
                "e2e_engineer": "openai:qwen2.5-coder:32b",
                "conflict_specialist": "openai:qwen2.5-coder:32b",
                "rubric_grader": "openai:qwen2.5-coder:14b",
            },
            "deep": {
                "chief_reviewer": "openai:deepseek-r1:32b",
                "invariant_reviewer": "openai:deepseek-r1:32b",
                "static_auditor": "openai:qwen2.5-coder:32b",
                "e2e_engineer": "openai:deepseek-r1:32b",
                "conflict_specialist": "openai:deepseek-r1:32b",
                "rubric_grader": "openai:qwen2.5-coder:32b",
            },
        },
    ),
    "custom": ProviderPreset(
        id="custom",
        name="Custom Gateway (sub2api / LiteLLM / One-API)",
        description="Multi-protocol custom LLM gateway routing OpenAI, Anthropic, and Gemini natively.",
        protocol="multi",
        default_base_url="http://localhost:8080/v1",
        requires_api_key=True,
        supports_prompt_cache_key=True,
        supports_reasoning_effort=True,
        tiers={
            "economy": {
                "chief_reviewer": "openai:gpt-4.1-mini",
                "invariant_reviewer": "openai:gpt-4.1",
                "static_auditor": "openai:gpt-4.1-nano",
                "e2e_engineer": "openai:gpt-4.1-mini",
                "conflict_specialist": "openai:gpt-4.1-mini",
                "rubric_grader": "openai:gpt-4.1-nano",
            },
            "balanced": {
                "chief_reviewer": "anthropic:claude-sonnet-4-6",
                "invariant_reviewer": "anthropic:claude-sonnet-4-6",
                "static_auditor": "openai:gpt-4.1-mini",
                "e2e_engineer": "anthropic:claude-sonnet-4-6",
                "conflict_specialist": "anthropic:claude-sonnet-4-6",
                "rubric_grader": "openai:gpt-4.1-mini",
            },
            "deep": {
                "chief_reviewer": "anthropic:claude-opus-4-6",
                "invariant_reviewer": "anthropic:claude-opus-4-6",
                "static_auditor": "anthropic:claude-sonnet-4-6",
                "e2e_engineer": "anthropic:claude-sonnet-4-6",
                "conflict_specialist": "anthropic:claude-opus-4-6",
                "rubric_grader": "anthropic:claude-sonnet-4-6",
            },
        },
    ),
}


def get_provider_preset(preset_id: str | None) -> ProviderPreset:
    key = (preset_id or "custom").strip().lower()
    return PROVIDER_PRESETS.get(key, PROVIDER_PRESETS["custom"])


def resolve_tier_models(preset_id: str | None, tier: str | None) -> dict[str, str]:
    preset = get_provider_preset(preset_id)
    tier_key: LLMTier = "balanced"
    normalized = (tier or "balanced").strip().lower()
    if normalized in ("economy", "balanced", "deep"):
        tier_key = normalized  # type: ignore[assignment]
    return dict(preset.tiers[tier_key])


def serialize_provider_presets() -> list[dict[str, object]]:
    return [
        {
            "id": p.id,
            "name": p.name,
            "description": p.description,
            "protocol": p.protocol,
            "default_base_url": p.default_base_url,
            "requires_api_key": p.requires_api_key,
            "supports_prompt_cache_key": p.supports_prompt_cache_key,
            "supports_reasoning_effort": p.supports_reasoning_effort,
            "tiers": p.tiers,
        }
        for p in PROVIDER_PRESETS.values()
    ]
