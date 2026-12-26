"""Exact per-model & per-agent LLM token accounting and configurable API cost estimation."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """Per-1M-token USD rates for a model family."""

    input_per_1m: float
    cached_input_per_1m: float
    output_per_1m: float


# Reference USD per 1M tokens (can be overridden via MODEL_PRICING_JSON in .env)
DEFAULT_MODEL_PRICING: dict[str, ModelPricing] = {
    # Sol flagship reasoning tier
    "gpt-6.2-sol": ModelPricing(1.75, 0.175, 14.0),
    "gpt-6.1-sol": ModelPricing(1.75, 0.175, 14.0),
    "gpt-6-sol": ModelPricing(1.50, 0.15, 12.0),
    "gpt-5.6-sol": ModelPricing(1.50, 0.15, 12.0),
    # Luna lightweight fast tier
    "gpt-6-luna": ModelPricing(0.25, 0.025, 2.0),
    "gpt-5.6-luna": ModelPricing(0.25, 0.025, 2.0),
    # Standard OpenAI / Anthropic / Gemini fallbacks
    "gpt-5": ModelPricing(1.25, 0.125, 10.0),
    "gpt-5-mini": ModelPricing(0.25, 0.025, 2.0),
    "gpt-4o": ModelPricing(2.50, 1.25, 10.0),
    "gpt-4o-mini": ModelPricing(0.15, 0.075, 0.60),
    "claude-sonnet": ModelPricing(3.0, 0.30, 15.0),
    "claude-opus": ModelPricing(15.0, 1.50, 75.0),
    "claude-haiku": ModelPricing(0.80, 0.08, 4.0),
    "gemini-2.5-pro": ModelPricing(1.25, 0.31, 10.0),
    "gemini-2.5-flash": ModelPricing(0.15, 0.0375, 0.60),
}

DEFAULT_FALLBACK_PRICING = ModelPricing(1.50, 0.15, 10.0)


def parse_pricing_overrides(raw_json: str | None) -> dict[str, ModelPricing]:
    """Parse optional MODEL_PRICING_JSON env override: {'gpt-6.2-sol': {'input': 1.75, 'cached': 0.175, 'output': 14.0}}."""
    merged = dict(DEFAULT_MODEL_PRICING)
    if not raw_json or not raw_json.strip():
        return merged
    try:
        data = json.loads(raw_json)
        if isinstance(data, dict):
            for k, v in data.items():
                if not isinstance(v, dict):
                    continue
                raw_inp = v.get("input", v.get("input_per_1m"))
                inp = float(raw_inp) if raw_inp is not None else 1.5
                raw_cached = v.get("cached", v.get("cached_input_per_1m"))
                cached = float(raw_cached) if raw_cached is not None else inp * 0.1
                raw_out = v.get("output", v.get("output_per_1m"))
                out = float(raw_out) if raw_out is not None else 10.0
                merged[str(k).strip().lower()] = ModelPricing(inp, cached, out)
    except Exception as exc:
        logger.warning("Invalid MODEL_PRICING_JSON ignored: %s", exc)
    return merged


def resolve_model_pricing(
    model_name: str,
    pricing_table: dict[str, ModelPricing] | None = None,
) -> ModelPricing:
    table = pricing_table or DEFAULT_MODEL_PRICING
    clean = (model_name or "").strip().lower()
    if ":" in clean:
        clean = clean.split(":", 1)[1]
    if "@" in clean:
        clean = clean.rsplit("@", 1)[0]
    if clean in table:
        return table[clean]
    for prefix, price in table.items():
        if clean.startswith(prefix) or prefix in clean:
            return price
    if "luna" in clean or "mini" in clean or "flash" in clean or "haiku" in clean:
        return ModelPricing(0.25, 0.025, 2.0)
    return DEFAULT_FALLBACK_PRICING


def compute_cost_usd(
    *,
    model_name: str,
    input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
    pricing_table: dict[str, ModelPricing] | None = None,
    cost_multiplier: float = 1.0,
) -> float:
    pricing = resolve_model_pricing(model_name, pricing_table)
    cached = max(0, min(cached_input_tokens, input_tokens))
    fresh = max(0, input_tokens - cached)
    raw_usd = (
        (fresh / 1_000_000.0) * pricing.input_per_1m
        + (cached / 1_000_000.0) * pricing.cached_input_per_1m
        + (max(0, output_tokens) / 1_000_000.0) * pricing.output_per_1m
    )
    return raw_usd * max(0.0, cost_multiplier)


def _normalize_agent_bucket(agent_name: str) -> str:
    clean = (agent_name or "").strip()
    if not clean or clean == "chief_reviewer":
        return "chief_reviewer"
    if "RubricMiddleware" in clean or clean == "rubric_grader":
        return "rubric_grader"
    if clean == "tools":
        return "subagents"
    return clean


class TokenUsageAccumulator:
    """Deduplicating accumulator for LangChain `AIMessage.usage_metadata` across root + subagents."""

    def __init__(
        self,
        *,
        pricing_json: str | None = None,
        cost_multiplier: float = 1.0,
        usd_to_cny: float = 7.2,
    ) -> None:
        self._pricing = parse_pricing_overrides(pricing_json)
        self._multiplier = max(0.0, cost_multiplier)
        self._usd_to_cny = max(0.1, usd_to_cny)
        self._seen_msg_ids: set[str] = set()
        self._by_model: dict[str, dict[str, Any]] = {}
        self._by_agent: dict[str, dict[str, Any]] = {}

    def record_usage(
        self,
        *,
        model_name: str,
        agent_name: str,
        input_tokens: int,
        cached_input_tokens: int = 0,
        output_tokens: int = 0,
        reasoning_tokens: int = 0,
        message_id: str | None = None,
    ) -> bool:
        """Record one LLM call; returns False if deduplicated by `message_id`."""
        if message_id:
            if message_id in self._seen_msg_ids:
                return False
            self._seen_msg_ids.add(message_id)

        inp = max(0, int(input_tokens))
        cached = max(0, min(int(cached_input_tokens), inp))
        fresh = inp - cached
        out = max(0, int(output_tokens))
        reason = max(0, int(reasoning_tokens))
        if inp == 0 and out == 0:
            return False

        clean_model = (model_name or "unknown").strip()
        agent_key = _normalize_agent_bucket(agent_name)
        usd = compute_cost_usd(
            model_name=clean_model,
            input_tokens=inp,
            cached_input_tokens=cached,
            output_tokens=out,
            pricing_table=self._pricing,
            cost_multiplier=self._multiplier,
        )

        for store, key in ((self._by_model, clean_model), (self._by_agent, agent_key)):
            rec = store.setdefault(
                key,
                {
                    "calls": 0,
                    "input_tokens": 0,
                    "cached_input_tokens": 0,
                    "uncached_input_tokens": 0,
                    "output_tokens": 0,
                    "reasoning_tokens": 0,
                    "total_tokens": 0,
                    "estimated_cost_usd": 0.0,
                },
            )
            rec["calls"] += 1
            rec["input_tokens"] += inp
            rec["cached_input_tokens"] += cached
            rec["uncached_input_tokens"] += fresh
            rec["output_tokens"] += out
            rec["reasoning_tokens"] += reason
            rec["total_tokens"] += inp + out
            rec["estimated_cost_usd"] += usd

        return True

    def record_message(self, msg: Any, *, agent_name: str = "chief_reviewer") -> bool:
        """Extract `usage_metadata` and `response_metadata.model_name` from a LangChain AIMessage."""
        um = getattr(msg, "usage_metadata", None)
        if not isinstance(um, dict) or not um:
            return False
        rm = getattr(msg, "response_metadata", None) or {}
        model_name = (
            (rm.get("model_name") or rm.get("model") or "unknown")
            if isinstance(rm, dict)
            else "unknown"
        )
        inp_det = um.get("input_token_details") or {}
        out_det = um.get("output_token_details") or {}
        return self.record_usage(
            model_name=str(model_name),
            agent_name=agent_name,
            input_tokens=int(um.get("input_tokens") or 0),
            cached_input_tokens=int(inp_det.get("cache_read") or 0),
            output_tokens=int(um.get("output_tokens") or 0),
            reasoning_tokens=int(out_det.get("reasoning") or 0),
            message_id=str(getattr(msg, "id", "") or "") or None,
        )

    def current_cost_usd(self) -> float:
        """Return live cumulative estimated USD spend so budget guard middleware can monitor in O(1)."""
        return sum(float(v["estimated_cost_usd"]) for v in self._by_model.values())

    def to_dict(self) -> dict[str, Any]:
        """Serialize into a clean JSON-ready summary persisted in `review_runs.token_usage_json`."""
        total_calls = sum(int(v["calls"]) for v in self._by_model.values())
        if total_calls == 0:
            return {}

        total_in = sum(int(v["input_tokens"]) for v in self._by_model.values())
        total_cached = sum(int(v["cached_input_tokens"]) for v in self._by_model.values())
        total_fresh = sum(int(v["uncached_input_tokens"]) for v in self._by_model.values())
        total_out = sum(int(v["output_tokens"]) for v in self._by_model.values())
        total_reason = sum(int(v["reasoning_tokens"]) for v in self._by_model.values())
        total_usd = sum(float(v["estimated_cost_usd"]) for v in self._by_model.values())
        cache_hit_rate = round(total_cached / total_in, 4) if total_in > 0 else 0.0

        by_model_out: dict[str, dict[str, Any]] = {}
        for k, v in sorted(self._by_model.items()):
            in_t = int(v["input_tokens"])
            by_model_out[k] = {
                **v,
                "cache_hit_rate": round(int(v["cached_input_tokens"]) / in_t, 4) if in_t else 0.0,
                "estimated_cost_usd": round(float(v["estimated_cost_usd"]), 4),
                "estimated_cost_cny": round(float(v["estimated_cost_usd"]) * self._usd_to_cny, 2),
            }

        by_agent_out: dict[str, dict[str, Any]] = {}
        for k, v in sorted(self._by_agent.items()):
            in_t = int(v["input_tokens"])
            by_agent_out[k] = {
                **v,
                "cache_hit_rate": round(int(v["cached_input_tokens"]) / in_t, 4) if in_t else 0.0,
                "estimated_cost_usd": round(float(v["estimated_cost_usd"]), 4),
                "estimated_cost_cny": round(float(v["estimated_cost_usd"]) * self._usd_to_cny, 2),
            }

        return {
            "total_calls": total_calls,
            "input_tokens": total_in,
            "cached_input_tokens": total_cached,
            "uncached_input_tokens": total_fresh,
            "output_tokens": total_out,
            "reasoning_tokens": total_reason,
            "total_tokens": total_in + total_out,
            "cache_hit_rate": cache_hit_rate,
            "estimated_cost_usd": round(total_usd, 4),
            "estimated_cost_cny": round(total_usd * self._usd_to_cny, 2),
            "cost_multiplier": self._multiplier,
            "usd_to_cny": self._usd_to_cny,
            "by_model": by_model_out,
            "by_agent": by_agent_out,
        }
