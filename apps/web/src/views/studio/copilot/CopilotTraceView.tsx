"use client";

import { useMemo, useState } from "react";
import {
  BookOpen,
  Bot,
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Coins,
  Terminal,
  Wrench,
  XCircle,
} from "lucide-react";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { useI18n } from "@/lib/i18n";
import type { TokenUsageSummary, TraceEventItem } from "@/lib/types";
import {
  categorizeTraceEvent,
  formatShortClock,
  type TraceCategory,
} from "@/views/studio/copilot/copilotUtils";

interface CopilotTraceViewProps {
  events: TraceEventItem[];
  status?: string;
  tokenUsage?: TokenUsageSummary;
}

type FilterId = "all" | TraceCategory;

function formatCompactTokens(tokens: number): string {
  if (tokens >= 1_000_000) return `${(tokens / 1_000_000).toFixed(2)}M`;
  if (tokens >= 1_000) return `${Math.round(tokens / 1_000)}k`;
  return String(tokens);
}

function extractTerminalText(ev: TraceEventItem): string | null {
  const p = ev.payload || {};
  for (const key of ["output", "stdout", "stderr", "command", "content", "detail"]) {
    const v = p[key];
    if (typeof v === "string" && v.trim()) return v.trim();
  }
  return null;
}

function extractThinkingText(ev: TraceEventItem): string | null {
  const p = ev.payload || {};
  for (const key of ["thinking", "thought", "summary", "reasoning", "detail"]) {
    const v = p[key];
    if (typeof v === "string" && v.trim()) return v.trim();
  }
  return null;
}

function EventIcon({ type }: { type: string }) {
  if (type === "skill_loaded") {
    return <BookOpen className="h-3.5 w-3.5 text-[var(--ai-accent)]" />;
  }
  if (type === "subagent_start") {
    return <Bot className="h-3.5 w-3.5 text-[var(--ai-accent)]" />;
  }
  if (type === "terminal_output") {
    return <Terminal className="h-3.5 w-3.5 text-muted-foreground" />;
  }
  if (type === "agent_thinking") {
    return <Brain className="h-3.5 w-3.5 text-muted-foreground" />;
  }
  if (type === "completed") {
    return <CheckCircle2 className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />;
  }
  if (type === "failed") {
    return <XCircle className="h-3.5 w-3.5 text-[var(--tone-rose-fg)]" />;
  }
  return <Wrench className="h-3.5 w-3.5 text-muted-foreground" />;
}

export function CopilotTraceView({
  events,
  status,
  tokenUsage,
}: CopilotTraceViewProps) {
  const { t } = useI18n();
  const [filter, setFilter] = useState<FilterId>("all");
  const [expandedKeys, setExpandedKeys] = useState<Record<string, boolean>>({});

  const executionEvents = useMemo(
    () =>
      events.filter(
        (ev) =>
          ev.event_type !== "user_question" && ev.event_type !== "agent_reply"
      ),
    [events]
  );

  const counts = useMemo(() => {
    let tools = 0;
    let sandbox = 0;
    let subagents = 0;
    for (const ev of executionEvents) {
      const cat = categorizeTraceEvent(ev);
      if (cat === "tools") tools++;
      else if (cat === "sandbox") sandbox++;
      else if (cat === "subagents") subagents++;
    }
    return { all: executionEvents.length, tools, sandbox, subagents };
  }, [executionEvents]);

  const filtered = useMemo(() => {
    if (filter === "all") return executionEvents;
    return executionEvents.filter((ev) => categorizeTraceEvent(ev) === filter);
  }, [executionEvents, filter]);

  const isRunning = status === "QUEUED" || status === "RUNNING";

  const toggleExpand = (key: string) =>
    setExpandedKeys((prev) => ({ ...prev, [key]: !prev[key] }));

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {/* Compact Category Filter Strip */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border/70 px-3.5 py-2">
        <div className="flex flex-wrap items-center gap-1">
          {(
            [
              { id: "all" as const, label: `${t("v32.copilot.traceFilterAll")} (${counts.all})` },
              { id: "tools" as const, label: t("v32.copilot.traceFilterTools"), count: counts.tools },
              { id: "sandbox" as const, label: t("v32.copilot.traceFilterSandbox"), count: counts.sandbox },
              { id: "subagents" as const, label: t("v32.copilot.traceFilterSubagents"), count: counts.subagents },
            ] as { id: FilterId; label: string; count?: number }[]
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setFilter(item.id)}
              className={`cursor-pointer rounded-md px-2 py-0.5 text-[11px] font-medium tabular-nums transition-colors ${
                filter === item.id
                  ? "bg-accent text-foreground"
                  : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
              }`}
            >
              {item.count !== undefined && item.count > 0
                ? `${item.label} ${item.count}`
                : item.label}
            </button>
          ))}
        </div>

        {isRunning && (
          <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-[var(--ai-accent)]">
            <StatusDot variant="accent" isPulsing label="Live" />
            <span>{t("v32.copilot.traceLiveBadge")}</span>
          </span>
        )}
      </div>

      {/* Execution Timeline */}
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
        {filtered.length === 0 ? (
          <div className="py-10">
            <EmptyState title={t("v32.copilot.traceEmpty")} isCompact />
          </div>
        ) : (
          <div className="divide-y divide-border/60">
            {filtered.map((ev, idx) => {
              const key = `${ev.id ?? idx}-${ev.event_type}`;
              const termText =
                ev.event_type === "terminal_output"
                  ? extractTerminalText(ev)
                  : null;
              const thinkText =
                ev.event_type === "agent_thinking"
                  ? extractThinkingText(ev)
                  : null;
              const hasDetail = Boolean(termText || thinkText);
              const isOpen = Boolean(expandedKeys[key]);
              const timeStr = formatShortClock(ev.created_at);

              return (
                <div key={key} className="py-2.5 text-xs">
                  <div className="flex items-start gap-2.5">
                    <span className="mt-0.5 shrink-0">
                      <EventIcon type={ev.event_type} />
                    </span>

                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex items-start justify-between gap-2">
                        <span className="font-medium leading-snug text-foreground">
                          {ev.title}
                        </span>
                        {timeStr && (
                          <span className="shrink-0 font-mono-code text-[10.5px] tabular-nums text-muted-foreground">
                            {timeStr}
                          </span>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-2 font-mono-code text-[10.5px] text-muted-foreground">
                        <span>{ev.event_type.replace(/_/g, " ")}</span>
                        {ev.agent_name && (
                          <>
                            <span className="opacity-40">·</span>
                            <span>{ev.agent_name}</span>
                          </>
                        )}
                        {hasDetail && (
                          <button
                            type="button"
                            onClick={() => toggleExpand(key)}
                            className="inline-flex cursor-pointer items-center gap-0.5 text-[var(--ai-accent)] hover:underline"
                          >
                            {isOpen ? (
                              <ChevronDown className="h-3 w-3" />
                            ) : (
                              <ChevronRight className="h-3 w-3" />
                            )}
                            <span>{isOpen ? "Hide" : "Output"}</span>
                          </button>
                        )}
                      </div>

                      {isOpen && termText && (
                        <div className="pt-1.5">
                          <CodeBlock
                            language="bash"
                            code={termText}
                            hasCopyButton
                            hasLanguageLabel={false}
                          />
                        </div>
                      )}

                      {isOpen && thinkText && (
                        <div className="mt-1.5 rounded-lg border border-border/70 bg-rail/40 px-3 py-2 text-[11.5px] leading-relaxed text-muted-foreground">
                          {thinkText}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Footer Token & Cost Breakdown */}
      {tokenUsage && (tokenUsage.total_tokens || 0) > 0 && (
        <div className="shrink-0 border-t border-border/80 bg-rail/25 px-4 py-2.5 text-xs">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
              <Coins className="h-3.5 w-3.5 text-muted-foreground" />
              <span>{t("v32.copilot.traceTokenSummary")}</span>
            </span>
            <span className="font-mono-code font-semibold tabular-nums text-foreground">
              ${(tokenUsage.estimated_cost_usd || 0).toFixed(3)}
            </span>
          </div>
          <div className="mt-1 flex items-center justify-between font-mono-code text-[11px] tabular-nums text-muted-foreground">
            <span>
              In {formatCompactTokens(tokenUsage.uncached_input_tokens || 0)} ·
              Cache {formatCompactTokens(tokenUsage.cached_input_tokens || 0)} (
              {Math.round((tokenUsage.cache_hit_rate || 0) * 100)}%)
            </span>
            <span>Out {formatCompactTokens(tokenUsage.output_tokens || 0)}</span>
          </div>
        </div>
      )}
    </div>
  );
}
