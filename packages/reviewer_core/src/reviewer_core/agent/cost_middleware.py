"""DeepAgents cost-optimization middlewares:

1. SubAgentGuardAndQuotaMiddleware (Manus "Mask, Don't Remove"):
   Keeps system prompt & tool/subagent schemas 100% static across all PRs (preserving 24h KV-cache),
   while enforcing per-PR tier allowlists and hard max-1 invocation quota per specialist at runtime.
2. SandboxOutputSlimmerMiddleware:
   Blocks/rewrites wasteful shell invocations (`git diff --unified=80`, redundant `pwd/git status`)
   and trims passing test floods at the source before they bloat context.
3. ChunkedObservationMaskingMiddleware (JetBrains Research NeurIPS "Observation Masking"):
   Zero-LLM-cost sliding-window masking with a frozen watermark so KV-cache stays intact between chunks.
4. SoftBudgetGuardMiddleware:
   Monitors real-time USD spend via TokenUsageAccumulator; injects a soft wrap-up reminder at 75%
   and sets `tool_choice="none"` (without mutating tool schemas!) at 100% to force clean final synthesis.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest
from langchain.agents.middleware.types import ModelResponse, ToolCallRequest
from langchain_core.messages import HumanMessage, ToolMessage

from reviewer_core.observability import TokenUsageAccumulator

logger = logging.getLogger(__name__)

_REDUNDANT_GIT_RE = re.compile(
    r"^\s*(?:pwd|git\s+(?:status|rev-parse|branch|log\s+-[1-5]|diff\s+--stat))\b"
)
_HUGE_UNIFIED_DIFF_RE = re.compile(r"(--unified=|-U\s*)(\d+)")


class SubAgentGuardAndQuotaMiddleware(AgentMiddleware[Any, Any]):
    """Enforce per-tier subagent allowlist & max-1 invocation per specialist without mutating tool schemas."""

    def __init__(
        self,
        *,
        allowed_subagents: tuple[str, ...],
        max_calls_per_subagent: int = 1,
    ) -> None:
        self._allowed = set(allowed_subagents)
        self._max_calls = max(1, max_calls_per_subagent)
        self._counts: dict[str, int] = {}

    def _check_block_reason(self, request: ToolCallRequest) -> str | None:
        tc = request.tool_call
        if str(tc.get("name") or "") != "task":
            return None
        args = tc.get("args") or {}
        sub_name = str(args.get("subagent_type") or "").strip()
        if not sub_name:
            return None
        if sub_name == "general-purpose":
            return (
                "Subagent `general-purpose` is disabled for cost control. "
                "Inspect the needed code directly using `read_go_symbol`, `grep`, or bounded `read_file`."
            )
        if sub_name not in self._allowed:
            return (
                f"Subagent `{sub_name}` is not active for this PR's risk tier "
                f"(active specialists: {sorted(self._allowed) or 'none'}). "
                "Do NOT delegate here; rely on `<precomputed_facts>` and your direct tools."
            )
        used = self._counts.get(sub_name, 0)
        if used >= self._max_calls:
            return (
                f"Quota reached: specialist `{sub_name}` has already completed its single allowed pass "
                f"({used}/{self._max_calls}). Reuse its findings above and synthesize your final review report now."
            )
        self._counts[sub_name] = used + 1
        return None

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Any],
    ) -> ToolMessage | Any:
        reason = self._check_block_reason(request)
        if reason is not None:
            return ToolMessage(
                content=reason,
                tool_call_id=str(request.tool_call.get("id") or "blocked-subagent"),
                name=str(request.tool_call.get("name") or "task"),
            )
        return handler(request)

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Any]],
    ) -> ToolMessage | Any:
        reason = self._check_block_reason(request)
        if reason is not None:
            return ToolMessage(
                content=reason,
                tool_call_id=str(request.tool_call.get("id") or "blocked-subagent"),
                name=str(request.tool_call.get("name") or "task"),
            )
        return await handler(request)


def _trim_tool_output_text(tool_name: str, text: str, max_chars: int = 5500) -> str:
    """Trim verbose passing test logs and oversized shell outputs at source before they enter history."""
    if not text or len(text) <= max_chars:
        return text

    if tool_name in {"execute", "bash", "shell"}:
        lines = text.splitlines()
        # Keep failure/error/panic/warning lines + summary lines for Go test outputs
        important = [
            ln
            for ln in lines
            if any(
                k in ln
                for k in (
                    "FAIL",
                    "ERROR",
                    "WARNING: DATA RACE",
                    "panic:",
                    "--- FAIL",
                    "ok  \t",
                    "PASS",
                    ".go:",
                )
            )
        ]
        if important and len("\n".join(important)) < max_chars:
            head_snippet = "\n".join(lines[:15])
            tail_snippet = "\n".join(lines[-25:])
            combined = (
                f"{head_snippet}\n\n[... trimmed {len(lines)} total lines; key diagnostics ...]\n"
                + "\n".join(important[:80])
                + f"\n\n[... tail ...]\n{tail_snippet}"
            )
            return combined[:max_chars] + "\n...[truncated]"

    half = max_chars // 2
    return (
        text[:half]
        + f"\n\n[... truncated {len(text) - max_chars} chars of `{tool_name}` output to preserve context budget ...]\n\n"
        + text[-half:]
    )


class SandboxOutputSlimmerMiddleware(AgentMiddleware[Any, Any]):
    """Intercept wasteful shell commands (huge unified diffs, repeated git status) and slim tool outputs."""

    def __init__(self, *, max_output_chars: int = 5500) -> None:
        self._max_output_chars = max(1500, max_output_chars)
        self._git_status_calls = 0

    def _prepare_request(self, request: ToolCallRequest) -> tuple[ToolCallRequest, str | None]:
        tc = request.tool_call
        tname = str(tc.get("name") or "")
        if tname not in {"execute", "bash", "shell"}:
            return request, None
        args = dict(tc.get("args") or {})
        cmd = str(args.get("command") or "").strip()
        if not cmd:
            return request, None

        # Short-circuit repeated pure git-status / pwd probes
        if _REDUNDANT_GIT_RE.match(cmd) and "&&" not in cmd and ";" not in cmd and "|" not in cmd:
            self._git_status_calls += 1
            if self._git_status_calls > 1:
                return request, (
                    "[Skipped redundant git/pwd probe: workspace is already merged onto latest base branch "
                    "and exact changed files/symbols are provided in `<precomputed_facts>` and `<pr_context_bundle>`.]"
                )

        # Clamp outrageous `--unified=80` / `-U 50` diffs down to `-U5`
        def _clamp_u(m: re.Match[str]) -> str:
            val = int(m.group(2))
            return f"{m.group(1)}{min(val, 6)}"

        clamped_cmd = _HUGE_UNIFIED_DIFF_RE.sub(_clamp_u, cmd)
        if clamped_cmd != cmd:
            args["command"] = clamped_cmd
            new_tc: Any = dict(tc)
            new_tc["args"] = args
            request = request.override(tool_call=new_tc)
        return request, None

    def _slim_result(self, tool_name: str, result: Any) -> Any:
        if isinstance(result, ToolMessage) and isinstance(result.content, str):
            trimmed = _trim_tool_output_text(tool_name, result.content, self._max_output_chars)
            if trimmed != result.content:
                return ToolMessage(
                    content=trimmed,
                    tool_call_id=result.tool_call_id,
                    name=result.name,
                    artifact=result.artifact,
                    additional_kwargs=result.additional_kwargs,
                )
        return result

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Any],
    ) -> ToolMessage | Any:
        req2, short_circuit = self._prepare_request(request)
        if short_circuit is not None:
            return ToolMessage(
                content=short_circuit,
                tool_call_id=str(request.tool_call.get("id") or "slimmed"),
                name=str(request.tool_call.get("name") or "execute"),
            )
        return self._slim_result(str(req2.tool_call.get("name") or ""), handler(req2))

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Any]],
    ) -> ToolMessage | Any:
        req2, short_circuit = self._prepare_request(request)
        if short_circuit is not None:
            return ToolMessage(
                content=short_circuit,
                tool_call_id=str(request.tool_call.get("id") or "slimmed"),
                name=str(request.tool_call.get("name") or "execute"),
            )
        res = await handler(req2)
        return self._slim_result(str(req2.tool_call.get("name") or ""), res)


class ChunkedObservationMaskingMiddleware(AgentMiddleware[Any, Any]):
    """Cache-safe Observation Masking (JetBrains Research NeurIPS):

    Replaces old bulky ToolMessage outputs with 1-line placeholders ONLY in discrete chunks
    (every >= `chunk_char_threshold` new chars outside the recent window), freezing the masked
    watermark between chunks so prefix KV-cache hits remain near-100% on subsequent turns.
    """

    def __init__(
        self,
        *,
        keep_recent_messages: int = 8,
        min_mask_chars: int = 900,
        chunk_char_threshold: int = 22_000,
    ) -> None:
        self._keep_recent = max(4, keep_recent_messages)
        self._min_mask_chars = max(300, min_mask_chars)
        self._chunk_threshold = max(6_000, chunk_char_threshold)
        self._masked_up_to_idx: int = -1

    def _apply_masking(self, messages: list[Any]) -> list[Any]:
        n = len(messages)
        candidate_end = n - self._keep_recent
        if candidate_end <= 0:
            return messages

        # Check how many unmasked ToolMessage chars accumulated between watermark and candidate_end
        new_obs_chars = 0
        for idx in range(max(0, self._masked_up_to_idx + 1), candidate_end):
            m = messages[idx]
            if isinstance(m, ToolMessage) and isinstance(m.content, str) and len(m.content) >= self._min_mask_chars:
                new_obs_chars += len(m.content)

        if new_obs_chars >= self._chunk_threshold:
            self._masked_up_to_idx = candidate_end - 1

        if self._masked_up_to_idx < 0:
            return messages

        out: list[Any] = []
        for idx, m in enumerate(messages):
            if (
                idx <= self._masked_up_to_idx
                and isinstance(m, ToolMessage)
                and isinstance(m.content, str)
                and len(m.content) >= self._min_mask_chars
            ):
                first_line = (m.content.splitlines()[0] if m.content else "")[:100].replace("\n", " ")
                placeholder = (
                    f"[Observation masked to preserve context budget: `{m.name or 'tool'}` "
                    f"({len(m.content)} chars, preview: {first_line!r}). Re-read specific lines if needed.]"
                )
                out.append(
                    ToolMessage(
                        content=placeholder,
                        tool_call_id=m.tool_call_id,
                        name=m.name,
                    )
                )
            else:
                out.append(m)
        return out

    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], ModelResponse[Any]],
    ) -> ModelResponse[Any]:
        masked = self._apply_masking(list(request.messages))
        if masked is not request.messages:
            request = request.override(messages=masked)
        return handler(request)

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        masked = self._apply_masking(list(request.messages))
        if masked is not request.messages:
            request = request.override(messages=masked)
        return await handler(request)


class SoftBudgetGuardMiddleware(AgentMiddleware[Any, Any]):
    """Enforce per-PR USD soft warning (75%) and hard tool-stop synthesis (100%) without breaking KV-cache."""

    def __init__(
        self,
        *,
        usage_tracker: TokenUsageAccumulator,
        budget_usd: float,
    ) -> None:
        self._tracker = usage_tracker
        self._budget_usd = max(0.05, float(budget_usd))
        self._soft_warned = False
        self._hard_triggered = False

    def _apply_budget(self, request: ModelRequest[Any]) -> ModelRequest[Any]:
        spent = self._tracker.current_cost_usd()
        if spent >= self._budget_usd:
            self._hard_triggered = True
            msgs = list(request.messages)
            msgs.append(
                HumanMessage(
                    content=(
                        f"[BUDGET CEILING REACHED: ${spent:.3f}/${self._budget_usd:.2f}] "
                        "Stop calling tools immediately. Synthesize and output your complete, evidence-backed "
                        "Chinese Markdown review report + required ```review-findings-json``` and ```pr-digest-json``` blocks NOW."
                    )
                )
            )
            # Keep `tools` schema intact (no KV-cache bust!) and disable further tool calls via tool_choice="none"
            return request.override(messages=msgs, tool_choice="none")

        if spent >= self._budget_usd * 0.75 and not self._soft_warned:
            self._soft_warned = True
            msgs = list(request.messages)
            msgs.append(
                HumanMessage(
                    content=(
                        f"[BUDGET NOTICE: ${spent:.3f}/${self._budget_usd:.2f} used] "
                        "Wrap up remaining verification within 1-2 turns and produce your final review report soon."
                    )
                )
            )
            return request.override(messages=msgs)
        return request

    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], ModelResponse[Any]],
    ) -> ModelResponse[Any]:
        return handler(self._apply_budget(request))

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        return await handler(self._apply_budget(request))


class FinalTurnSynthesisMiddleware(AgentMiddleware[Any, Any]):
    """Guarantee every agent & subagent emits its complete findings/report instead of dying mid-tool-call at run_limit."""

    def __init__(self, *, synthesis_turn: int, is_chief: bool = False) -> None:
        self._synthesis_turn = max(2, synthesis_turn)
        self._is_chief = is_chief
        self._calls = 0

    def _apply_turn_guard(self, request: ModelRequest[Any]) -> ModelRequest[Any]:
        self._calls += 1
        if self._calls >= self._synthesis_turn:
            msgs = list(request.messages)
            instruction = (
                "[FINAL TURN: NO MORE TOOL CALLS] Synthesize all verified evidence from `<precomputed_facts>`, "
                "`<pr_context_bundle>`, and subagent reports right now. Output your COMPLETE Chinese Markdown review "
                "report AND BOTH required ```review-findings-json``` and ```pr-digest-json``` blocks NOW."
                if self._is_chief
                else (
                    "[FINAL TURN: NO MORE TOOL CALLS] Stop calling tools immediately and output your COMPLETE "
                    "compact JSON findings array `[{\"rule_id\",\"severity\",\"category\",\"title\",\"file_path\","
                    "\"line_start\",\"line_end\",\"reason\",\"fix\"}]` plus 3 concise verification bullets NOW."
                )
            )
            msgs.append(HumanMessage(content=instruction))
            return request.override(messages=msgs, tool_choice="none")
        if self._calls == self._synthesis_turn - 1:
            msgs = list(request.messages)
            msgs.append(
                HumanMessage(
                    content="[1 TOOL TURN LEFT] Make only your final essential verification call, or output your complete findings now."
                )
            )
            return request.override(messages=msgs)
        return request

    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], ModelResponse[Any]],
    ) -> ModelResponse[Any]:
        return handler(self._apply_turn_guard(request))

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        return await handler(self._apply_turn_guard(request))
