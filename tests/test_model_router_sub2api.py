"""Tests for native sub2api multi-protocol ModelRouterFactory (preserving deepagents Anthropic prompt caching)."""

from __future__ import annotations

from deepagents._models import get_model_provider
from langchain_anthropic import ChatAnthropic
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from reviewer_core.agent import (
    ModelRouterFactory,
    parse_model_spec,
    parse_model_spec_with_effort,
)
from reviewer_core.config import Settings


def test_parse_model_spec_auto_detection() -> None:
    assert parse_model_spec("anthropic:claude-sonnet-4-6") == ("anthropic", "claude-sonnet-4-6")
    assert parse_model_spec("claude-opus-4-7") == ("anthropic", "claude-opus-4-7")
    assert parse_model_spec("openai:gpt-4.1-mini") == ("openai", "gpt-4.1-mini")
    assert parse_model_spec("gemini-2.5-pro") == ("google_genai", "gemini-2.5-pro")


def test_sub2api_preserves_native_anthropic_provider_for_prompt_caching() -> None:
    settings = Settings(
        sub2api_base_url="https://sub2api.example.com",
        sub2api_api_key="sk-sub2api-test-key",
        model_chief_reviewer="anthropic:claude-sonnet-4-6",
        model_static_auditor="openai:gpt-4.1-mini",
        model_rubric_grader="google_genai:gemini-2.5-pro",
    )
    router = ModelRouterFactory.from_settings(
        settings,
        role_overrides={"invariant_reviewer": "anthropic:claude-opus-4-7"},
    )

    chief = router.build_model("chief_reviewer")
    assert isinstance(chief, ChatAnthropic)
    # CRITICAL: deepagents._models.get_model_provider must see 'anthropic' so prompt caching stays active!
    assert get_model_provider(chief) == "anthropic"
    assert chief.anthropic_api_url == "https://sub2api.example.com"

    inv = router.build_model("invariant_reviewer")
    assert isinstance(inv, ChatAnthropic)
    assert inv.model == "claude-opus-4-7"

    static_m = router.build_model("static_auditor")
    assert isinstance(static_m, ChatOpenAI)
    assert static_m.openai_api_base == "https://sub2api.example.com/v1"

    grader = router.build_model("rubric_grader")
    assert isinstance(grader, ChatGoogleGenerativeAI)


def test_parse_model_spec_and_router_with_effort_tiers() -> None:
    assert parse_model_spec_with_effort("openai:gpt-6.2-sol@high") == (
        "openai",
        "gpt-6.2-sol",
        "high",
    )
    assert parse_model_spec_with_effort("openai:gpt-6-luna@low") == (
        "openai",
        "gpt-6-luna",
        "low",
    )
    assert parse_model_spec("openai:gpt-6.2-sol@medium") == ("openai", "gpt-6.2-sol")

    settings = Settings(
        sub2api_base_url="https://sub2api.example.com/v1",
        sub2api_api_key="sk-test-effort",
        model_chief_reviewer="openai:gpt-6.2-sol@medium",
        model_invariant_reviewer="openai:gpt-6.2-sol@high",
        model_static_auditor="openai:gpt-6-luna@low",
    )
    router = ModelRouterFactory.from_settings(settings)
    inv = router.build_model("invariant_reviewer")
    static_m = router.build_model("static_auditor")
    assert isinstance(inv, ChatOpenAI)
    assert isinstance(static_m, ChatOpenAI)
    assert inv.model_name == "gpt-6.2-sol"
    assert inv.reasoning_effort == "high"
    assert inv.openai_api_base == "https://sub2api.example.com/v1"
    assert static_m.model_name == "gpt-6-luna"
    assert static_m.reasoning_effort == "low"
