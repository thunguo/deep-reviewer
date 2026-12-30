"use client";

import { useEffect, useMemo, useState } from "react";
import { ArrowUpRight, CheckCircle2, Scale, Sparkles, XCircle } from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import {
  ChatComposer,
  ChatLayout,
  ChatMessage,
  ChatMessageBubble,
  ChatMessageList,
  ChatToolCalls,
  type ChatToolCallItem,
} from "@astryxdesign/core/Chat";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { API_BASE, getStoredToken } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import type { RubricEvaluationItem, TraceEventItem } from "@/lib/types";
import { rubricPassed } from "@/lib/format";
import { RichMarkdown } from "@/components/ui/rich-markdown";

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
  onQuickAction,
}: TraceConsoleProps) {
  const { t } = useI18n();
  const [events, setEvents] = useState<TraceEventItem[]>(initialTraces);
  const [tab, setTab] = useState<InspectorTab>("timeline");
  const [draft, setDraft] = useState("");

  useEffect(() => {
    setEvents((prev) => mergeTraceEvents(prev, initialTraces));
  }, [initialTraces]);

  useEffect(() => {
    if (!reviewRunId || (status !== "QUEUED" && status !== "RUNNING")) return;
    const token = getStoredToken();
    const qs = token ? `?token=${encodeURIComponent(token)}` : "";
    const es = new EventSource(
      `${API_BASE}/api/reviews/${encodeURIComponent(reviewRunId)}/stream${qs}`,
      { withCredentials: true }
    );

    const onEvent = (ev: MessageEvent) => {
      try {
        const parsed = JSON.parse(ev.data) as TraceEventItem;
        setEvents((prev) => mergeTraceEvents(prev, [parsed]));
      } catch {
        // ignore malformed heartbeat
      }
    };
    for (const evName of ALL_SSE_EVENT_TYPES) {
      es.addEventListener(evName, onEvent);
    }
    return () => {
      es.close();
    };
  }, [reviewRunId, status]);

  const { toolCalls, conversation } = useMemo(() => {
    const calls: ChatToolCallItem[] = [];
    const msgs: TraceEventItem[] = [];
    for (const ev of events) {
      if (ev.event_type === "user_question" || ev.event_type === "agent_reply") {
        msgs.push(ev);
      } else {
        calls.push({
          name: ev.event_type.replace(/_/g, " "),
          target: ev.title,
          node: ev.agent_name || undefined,
          status:
            ev.event_type === "failed"
              ? "error"
              : status === "RUNNING" && ev === events[events.length - 1]
                ? "running"
                : "complete",
        });
      }
    }
    return { toolCalls: calls, conversation: msgs };
  }, [events, status]);

  const isRunning = status === "QUEUED" || status === "RUNNING";
  const starterPrompts = [
    t("v31.studio.copilotStarterP0"),
    t("v31.studio.copilotStarterPatch"),
    t("v31.studio.copilotStarterRisk"),
  ];

  return (
    <div className="flex h-full min-h-0 flex-col bg-background">
      {/* Hairline Tab Strip with subtle wash */}
      <div className="flex shrink-0 items-center justify-between border-b border-border bg-rail/30 px-4 pt-1">
        <TabList
          value={tab}
          onChange={(v) => setTab(v as InspectorTab)}
          size="sm"
          edge="bleed"
        >
          <Tab
            value="timeline"
            label={t("trace.tabTimeline")}
            icon={<Sparkles className="h-3.5 w-3.5" />}
          />
          <Tab
            value="rubric"
            label={t("trace.tabRubric")}
            icon={<Scale className="h-3.5 w-3.5" />}
            endContent={
              rubricEvaluations.length > 0 ? (
                <span className="font-mono-code text-[11px] tabular-nums text-muted-foreground">
                  {rubricEvaluations.length}
                </span>
              ) : undefined
            }
          />
        </TabList>

        <StatusDot
          variant={isRunning ? "accent" : status === "FAILED" ? "error" : "success"}
          isPulsing={isRunning}
          label={status}
        />
      </div>

      {tab === "timeline" ? (
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden [&>*]:h-full">
          <ChatLayout
            density="compact"
            composer={
              <ChatComposer
                density="compact"
                value={draft}
                onChange={setDraft}
                isDisabled={isBusy}
                placeholder={t("trace.promptPlaceholder")}
                onSubmit={(val) => {
                  const trimmed = val.trim();
                  if (!trimmed) return;
                  setDraft("");
                  onQuickAction("ask", trimmed);
                }}
              />
            }
            emptyState={
              <EmptyState
                title={t("trace.empty")}
                description={t("trace.liveAnalyzing")}
              />
            }
          >
            {/* Top-anchored message stream eliminating blank vertical void */}
            <div className="flex min-h-0 flex-1 flex-col justify-start">
              <ChatMessageList>
                {toolCalls.length > 0 && (
                  <ChatMessage sender="assistant" name="DeepAgents">
                    <ChatToolCalls
                      calls={toolCalls}
                      label={t("trace.toolCallsSummary", {
                        count: toolCalls.length,
                      })}
                      defaultIsExpanded={isRunning}
                    />
                  </ChatMessage>
                )}

                {conversation.map((ev, idx) => {
                  const isUser = ev.event_type === "user_question";
                  const body =
                    typeof ev.payload?.answer === "string"
                      ? ev.payload.answer
                      : typeof ev.payload?.question === "string"
                        ? ev.payload.question
                        : ev.title;
                  return (
                    <ChatMessage
                      key={ev.id ?? `${ev.event_type}-${idx}`}
                      sender={isUser ? "user" : "assistant"}
                      name={isUser ? undefined : "DeepReviewer"}
                    >
                      <ChatMessageBubble>
                        {isUser ? (
                          <Text>{body}</Text>
                        ) : (
                          <div className="text-[13px] leading-relaxed">
                            <RichMarkdown content={body} />
                          </div>
                        )}
                      </ChatMessageBubble>
                    </ChatMessage>
                  );
                })}
              </ChatMessageList>

              {/* Contextual Quick Follow-Up Prompts when conversation hasn't started */}
              {conversation.length === 0 && !isRunning && (
                <div className="mt-4 space-y-2 border-t border-border/60 px-4 pt-4">
                  <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                    {t("v31.studio.copilotStartersTitle")}
                  </div>
                  <div className="space-y-1.5">
                    {starterPrompts.map((prompt) => (
                      <button
                        key={prompt}
                        type="button"
                        disabled={isBusy}
                        onClick={() => onQuickAction("ask", prompt)}
                        className="group flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg border border-border/80 bg-card/60 px-3 py-2 text-left text-xs text-foreground transition-colors hover:border-[var(--border-strong)] hover:bg-accent/50 disabled:opacity-50"
                      >
                        <span className="leading-snug">{prompt}</span>
                        <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-foreground" />
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </ChatLayout>
        </div>
      ) : (
        <div className="flex-1 divide-y divide-border/70 overflow-y-auto px-4 py-2">
          {rubricEvaluations.length === 0 ? (
            <div className="py-10">
              <EmptyState title={t("trace.rubricWaiting")} isCompact />
            </div>
          ) : (
            rubricEvaluations.map((ev, idx) => {
              const ok = rubricPassed(ev.result);
              return (
                <div key={`${ev.iteration}-${idx}`} className="py-3.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2 text-xs font-medium text-foreground">
                      {ok ? (
                        <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--tone-emerald)]" />
                      ) : (
                        <XCircle className="h-4 w-4 shrink-0 text-[var(--tone-rose)]" />
                      )}
                      <span className="tabular-nums">
                        {`${t("trace.rubricHeading")} #${ev.iteration}`}
                      </span>
                    </div>
                    <Badge
                      variant={ok ? "success" : "error"}
                      label={ev.result}
                    />
                  </div>
                  {ev.explanation && (
                    <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
                      {ev.explanation}
                    </p>
                  )}
                  {ev.criteria && ev.criteria.length > 0 && (
                    <div className="mt-2 space-y-1 border-t border-border/60 pt-2">
                      {ev.criteria.map((c, cIdx) => (
                        <div
                          key={`${c.name}-${cIdx}`}
                          className="flex items-start gap-1.5 text-[11.5px] text-muted-foreground"
                        >
                          {c.passed ? (
                            <CheckCircle2 className="mt-0.5 h-3 w-3 shrink-0 text-[var(--tone-emerald)]" />
                          ) : (
                            <XCircle className="mt-0.5 h-3 w-3 shrink-0 text-[var(--tone-rose)]" />
                          )}
                          <span>
                            <strong className="font-medium text-foreground">
                              {c.name}
                            </strong>
                            {c.gap ? ` — ${c.gap}` : ""}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      )}
    </div>
  );
}
