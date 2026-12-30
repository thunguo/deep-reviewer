"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { CheckCircle2, Scale, Sparkles, X, XCircle } from "lucide-react";
import { API_BASE, getStoredToken } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import type { RubricEvaluationItem, TraceEventItem } from "@/lib/types";
import { rubricPassed } from "@/lib/format";
import {
  AgentPromptBar,
  AgentThinkingTrace,
  MatrixLoader,
} from "@/components/beautifului/primitives";
import { QuietBadge, StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SpringTabs } from "@/components/ui/spotlight";

interface TraceConsoleProps {
  reviewRunId: string;
  initialTraces: TraceEventItem[];
  rubricEvaluations: RubricEvaluationItem[];
  status: string;
  isBusy?: boolean;
  onClose?: () => void;
  onQuickAction: (
    intent: "re-review" | "jump-diff" | "jump-conflict" | "ask",
    text?: string
  ) => void;
}

type InspectorTab = "timeline" | "rubric";
type SpanFilter = "all" | "tools" | "thinking" | "terminal";

const ALL_SSE_EVENT_TYPES = [
  "stage",
  "skill_loaded",
  "subagent_start",
  "tool_call",
  "tool_result",
  "agent_thinking",
  "terminal_output",
  "rubric_eval",
  "finding",
  "user_question",
  "agent_reply",
  "completed",
  "failed",
] as const;

function mergeTraceEvents(
  existing: TraceEventItem[],
  incoming: TraceEventItem[]
): TraceEventItem[] {
  if (!incoming.length) return existing;
  if (!existing.length) return incoming;
  const byId = new Map<number, TraceEventItem>();
  const noIdKeySet = new Set<string>();
  const result: TraceEventItem[] = [];

  const add = (ev: TraceEventItem) => {
    if (typeof ev.id === "number") {
      if (!byId.has(ev.id)) {
        byId.set(ev.id, ev);
        result.push(ev);
      }
      return;
    }
    const sig = `${ev.event_type}|${ev.agent_name || ""}|${ev.title}|${ev.created_at || ""}`;
    if (!noIdKeySet.has(sig)) {
      noIdKeySet.add(sig);
      result.push(ev);
    }
  };

  for (const ev of incoming) add(ev);
  for (const ev of existing) add(ev);
  result.sort((a, b) => {
    if (typeof a.id === "number" && typeof b.id === "number") return a.id - b.id;
    return (a.created_at || "").localeCompare(b.created_at || "");
  });
  return result;
}

export function TraceConsole({
  reviewRunId,
  initialTraces,
  rubricEvaluations,
  status,
  isBusy = false,
  onClose,
  onQuickAction,
}: TraceConsoleProps) {
  const { t } = useI18n();
  const [events, setEvents] = useState<TraceEventItem[]>(initialTraces);
  const [streamConnected, setStreamConnected] = useState(false);
  const [tab, setTab] = useState<InspectorTab>("timeline");
  const [filter, setFilter] = useState<SpanFilter>("all");
  const lastRunIdRef = useRef<string>(reviewRunId);

  useEffect(() => {
    if (lastRunIdRef.current !== reviewRunId) {
      lastRunIdRef.current = reviewRunId;
      setEvents(initialTraces);
    } else {
      setEvents((prev) => mergeTraceEvents(prev, initialTraces));
    }
  }, [initialTraces, reviewRunId]);

  useEffect(() => {
    if (!reviewRunId || status === "COMPLETED" || status === "FAILED" || status === "CANCELLED") {
      setStreamConnected(false);
      return;
    }
    const token = API_BASE ? getStoredToken() : null;
    const url = `${API_BASE}/api/reviews/${reviewRunId}/stream${token ? `?token=${encodeURIComponent(token)}` : ""}`;
    const es = new EventSource(url, { withCredentials: true });
    es.onopen = () => setStreamConnected(true);
    const handleEvent = (raw: MessageEvent) => {
      try {
        const parsed = JSON.parse(raw.data) as TraceEventItem;
        if (parsed.event_type === "heartbeat") return;
        setEvents((prev) => mergeTraceEvents(prev, [parsed]));
      } catch {
        // ignore malformed heartbeat
      }
    };
    for (const type of ALL_SSE_EVENT_TYPES) {
      es.addEventListener(type, handleEvent);
    }
    es.onmessage = handleEvent;
    es.onerror = () => {
      setStreamConnected(false);
    };
    return () => {
      es.close();
      setStreamConnected(false);
    };
  }, [reviewRunId, status]);

  const filteredEvents = useMemo(() => {
    if (filter === "all") return events;
    if (filter === "tools") {
      return events.filter((e) =>
        ["tool_call", "tool_result", "subagent_start", "skill_loaded"].includes(
          e.event_type
        )
      );
    }
    if (filter === "terminal") {
      return events.filter((e) => e.event_type === "terminal_output");
    }
    return events.filter((e) =>
      [
        "stage",
        "agent_thinking",
        "rubric_eval",
        "finding",
        "user_question",
        "agent_reply",
        "completed",
        "failed",
      ].includes(e.event_type)
    );
  }, [events, filter]);

  const latestRubric = rubricEvaluations[rubricEvaluations.length - 1];
  const rubricOk = rubricPassed(latestRubric?.result);
  const isRunning = streamConnected || (status !== "COMPLETED" && status !== "FAILED");

  return (
    <aside
      className="flex h-full flex-col bg-rail"
      aria-label={t("trace.ariaLabel")}
    >
      {/* Header */}
      <div className="flex items-center justify-between border-b border-border px-4 py-3">
        <div className="flex items-center gap-2">
          {isRunning ? (
            <MatrixLoader variant="orbit" />
          ) : (
            <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
          )}
          <span className="text-[13.5px] font-semibold text-foreground">
            {t("trace.title")}
          </span>
          <QuietBadge
            tone={isRunning ? "cobalt" : status === "FAILED" ? "scarlet" : "emerald"}
            dot={isRunning}
            pulse={isRunning}
            className="font-mono-code text-[10px]"
          >
            {streamConnected ? "SSE LIVE" : status}
          </QuietBadge>
        </div>

        {onClose && (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={onClose}
            aria-label={t("trace.closeAria")}
          >
            <X className="h-3.5 w-3.5" />
          </Button>
        )}
      </div>

      {/* Mode Switcher */}
      <div className="flex items-center justify-between border-b border-border px-4 py-2">
        <SpringTabs<InspectorTab>
          layoutId="agent-studio-tab"
          value={tab}
          onChange={setTab}
          options={[
            { id: "timeline", label: t("trace.tabTimeline"), count: events.length },
            {
              id: "rubric",
              label: t("trace.tabRubric"),
              icon: latestRubric ? (
                <StatusDot tone={rubricOk ? "emerald" : "amber"} />
              ) : undefined,
            },
          ]}
        />
      </div>

      {tab === "timeline" ? (
        <>
          <div className="flex items-center gap-1 border-b border-border px-4 py-2 text-xs">
            {(
              [
                { id: "all", label: t("trace.filterAll") },
                { id: "tools", label: t("trace.filterTools") },
                { id: "thinking", label: t("trace.filterThinking") },
                { id: "terminal", label: t("trace.filterTerminal") },
              ] as const
            ).map((f) => (
              <button
                key={f.id}
                type="button"
                onClick={() => setFilter(f.id)}
                className={`rounded-md px-2 py-0.5 transition-colors cursor-pointer ${
                  filter === f.id
                    ? "bg-accent font-medium text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {f.label}
              </button>
            ))}
          </div>

          <div className="flex-1 overflow-y-auto p-3.5">
            {filteredEvents.length === 0 ? (
              <div className="py-12 text-center text-xs text-muted-foreground">
                {t("trace.empty")}
              </div>
            ) : (
              <AgentThinkingTrace events={filteredEvents} isLive={isRunning} />
            )}
          </div>
        </>
      ) : (
        <div className="flex-1 space-y-3 overflow-y-auto p-4 text-xs">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
              <Scale className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
              <span>{t("trace.rubricHeading")}</span>
            </span>
            <span className="font-mono-code text-[10px] text-muted-foreground">
              Independent Grader
            </span>
          </div>

          {rubricEvaluations.length === 0 ? (
            <div className="rounded-xl border border-dashed border-border p-6 text-center text-muted-foreground">
              {t("trace.rubricWaiting")}
            </div>
          ) : (
            rubricEvaluations.map((ev, i) => {
              const ok = rubricPassed(ev.result);
              return (
                <div
                  key={i}
                  className="surface-card space-y-3 rounded-xl p-4"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono-code text-[11px] text-muted-foreground">
                      Iteration #{ev.iteration + 1}
                    </span>
                    <QuietBadge
                      tone={ok ? "emerald" : "amber"}
                      dot
                      className="font-mono-code uppercase"
                    >
                      {ev.result}
                    </QuietBadge>
                  </div>

                  <p className="leading-relaxed text-muted-foreground">{ev.explanation}</p>

                  <ul className="divide-y divide-border border-t border-border">
                    {ev.criteria?.map((c, ci) => (
                      <li key={ci} className="flex items-start gap-2.5 py-2.5">
                        {c.passed ? (
                          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--tone-emerald-fg)]" />
                        ) : (
                          <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--tone-rose-fg)]" />
                        )}
                        <div>
                          <div className="font-medium text-foreground">{c.name}</div>
                          {c.gap && (
                            <div className="mt-0.5 text-[11px] text-[var(--tone-rose-fg)]">
                              {c.gap}
                            </div>
                          )}
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>
              );
            })
          )}
        </div>
      )}

      {/* BeautifulUI Interactive Prompt Bar */}
      <AgentPromptBar isBusy={isBusy} onQuickAction={onQuickAction} />
    </aside>
  );
}
