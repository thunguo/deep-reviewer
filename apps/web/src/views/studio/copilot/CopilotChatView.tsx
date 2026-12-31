"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  ArrowUpRight,
  BookmarkPlus,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  FileCode2,
  Play,
  Sparkles,
  Wrench,
  X,
  XCircle,
} from "lucide-react";
import { Button } from "@astryxdesign/core/Button";
import {
  ChatMessage,
  ChatMessageBubble,
  ChatMessageMetadata,
} from "@astryxdesign/core/Chat";
import { Markdown } from "@astryxdesign/core/Markdown";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Spinner } from "@astryxdesign/core/Spinner";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import type { FilePatchSection } from "@/components/DiffReviewPanel";
import { useI18n } from "@/lib/i18n";
import { useNotify } from "@/lib/notify";
import type {
  CISummary,
  ConflictItem,
  CopilotMessageItem,
  CopilotToolCallItem,
  PullRequestItem,
  ReviewRunDetail,
  TraceEventItem,
} from "@/lib/types";
import {
  buildCopilotStarters,
  extractAnswerMarkdown,
  extractContextLabels,
  extractFileCitations,
  formatShortClock,
  type CopilotStarter,
  type LocalCopilotTurn,
} from "@/views/studio/copilot/copilotUtils";

interface CopilotChatViewProps {
  pr: PullRequestItem;
  detail: ReviewRunDetail | null;
  activeRunNumber: number;
  ciSummary?: CISummary | null;
  conflicts: ConflictItem[];
  sections: FilePatchSection[];
  traceEvents: TraceEventItem[];
  persistedMessages?: CopilotMessageItem[];
  localTurns: LocalCopilotTurn[];
  isAskBusy: boolean;
  isReviewBusy: boolean;
  onStartReview: () => void;
  onInspectTrace: () => void;
  onSelectStarter: (starter: CopilotStarter) => void;
  onJumpToFile: (filePath: string) => void;
  onCreateManualFinding?: (payload: {
    file_path: string;
    line_start: number;
    severity: "P0" | "P1" | "P2";
    title: string;
    body_markdown: string;
  }) => Promise<void>;
}

interface DisplayMessage {
  id: string;
  sender: "user" | "assistant";
  body: string;
  contextLabels?: string[];
  model?: string;
  toolCalls?: CopilotToolCallItem[];
  createdAt?: string;
  pending?: boolean;
  streaming?: boolean;
}

export function CopilotChatView({
  pr,
  detail,
  activeRunNumber,
  ciSummary,
  conflicts,
  sections,
  traceEvents,
  persistedMessages = [],
  localTurns,
  isAskBusy,
  isReviewBusy,
  onStartReview,
  onInspectTrace,
  onSelectStarter,
  onJumpToFile,
  onCreateManualFinding,
}: CopilotChatViewProps) {
  const { t } = useI18n();
  const notify = useNotify();
  const scrollRef = useRef<HTMLDivElement | null>(null);

  const [saveOpenForId, setSaveOpenForId] = useState<string | null>(null);
  const [saveTitle, setSaveTitle] = useState("");
  const [saveSeverity, setSaveSeverity] = useState<"P0" | "P1" | "P2">("P1");
  const [saveFile, setSaveFile] = useState("");
  const [saveLine, setSaveLine] = useState("1");
  const [savingFinding, setSavingFinding] = useState(false);
  const [expandedToolsForId, setExpandedToolsForId] = useState<Record<string, boolean>>({});

  const isRunning = detail
    ? detail.status === "QUEUED" || detail.status === "RUNNING"
    : false;
  const executionSteps = useMemo(
    () =>
      traceEvents.filter(
        (ev) =>
          ev.event_type !== "user_question" && ev.event_type !== "agent_reply"
      ),
    [traceEvents]
  );
  const latestStepTitle =
    executionSteps.length > 0
      ? executionSteps[executionSteps.length - 1]?.title
      : "";

  // Merge persisted multi-turn Copilot messages (preferred) or legacy trace Q&A with live streaming turns
  const messages = useMemo<DisplayMessage[]>(() => {
    const out: DisplayMessage[] = [];
    const seenIds = new Set<string>();
    const seenQuestions = new Set<string>();

    if (persistedMessages.length > 0) {
      for (const pm of persistedMessages) {
        seenIds.add(pm.id);
        if (pm.role === "user") {
          seenQuestions.add((pm.content_markdown || "").trim());
          out.push({
            id: `pm-${pm.id}`,
            sender: "user",
            body: pm.content_markdown,
            contextLabels: pm.context_labels,
            createdAt: pm.created_at,
          });
        } else {
          out.push({
            id: `pm-${pm.id}`,
            sender: "assistant",
            body: pm.content_markdown,
            model: pm.model_used || undefined,
            toolCalls: pm.tool_calls,
            createdAt: pm.created_at,
          });
        }
      }
    } else {
      for (let i = 0; i < traceEvents.length; i++) {
        const ev = traceEvents[i];
        if (ev.event_type === "user_question") {
          const text = ev.title || "";
          seenQuestions.add(text.trim());
          out.push({
            id: `ev-${ev.id ?? i}`,
            sender: "user",
            body: text,
            contextLabels: extractContextLabels(ev),
            createdAt: ev.created_at,
          });
        } else if (ev.event_type === "agent_reply") {
          const rawTools = Array.isArray(ev.payload?.tool_calls)
            ? (ev.payload.tool_calls as CopilotToolCallItem[])
            : undefined;
          out.push({
            id: `ev-${ev.id ?? i}`,
            sender: "assistant",
            body: extractAnswerMarkdown(ev),
            model:
              typeof ev.payload?.model === "string"
                ? ev.payload.model
                : ev.agent_name || undefined,
            toolCalls: rawTools,
            createdAt: ev.created_at,
          });
        }
      }
    }

    for (const turn of localTurns) {
      if (!turn.pending && !turn.streaming && seenQuestions.has(turn.question.trim())) {
        continue;
      }
      out.push({
        id: `local-q-${turn.id}`,
        sender: "user",
        body: turn.question,
        contextLabels: turn.contextLabels,
        createdAt: turn.createdAt,
      });
      if (turn.pending && !turn.answerMarkdown && !(turn.toolCalls && turn.toolCalls.length > 0)) {
        out.push({
          id: `local-p-${turn.id}`,
          sender: "assistant",
          body: "",
          pending: true,
        });
      } else {
        out.push({
          id: `local-a-${turn.id}`,
          sender: "assistant",
          body: turn.answerMarkdown || "",
          model: turn.model,
          toolCalls: turn.toolCalls,
          createdAt: turn.createdAt,
          streaming: turn.streaming || turn.pending,
        });
      }
    }

    return out;
  }, [persistedMessages, traceEvents, localTurns]);

  const starters = useMemo(
    () => buildCopilotStarters({ pr, detail, ciSummary, conflicts, t }),
    [pr, detail, ciSummary, conflicts, t]
  );

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    requestAnimationFrame(() => {
      el.scrollTop = el.scrollHeight;
    });
  }, [messages.length, isAskBusy]);

  const openSaveFinding = (msg: DisplayMessage) => {
    const cites = extractFileCitations(msg.body, sections);
    const firstCite = cites[0];
    const firstLine = msg.body
      .split("\n")
      .map((l) => l.replace(/^[#*\-\s`]+/, "").trim())
      .find((l) => l.length > 6);
    setSaveOpenForId(msg.id);
    setSaveTitle((firstLine || "AI Copilot finding").slice(0, 120));
    setSaveSeverity("P1");
    setSaveFile(firstCite?.filePath || sections[0]?.filePath || "");
    setSaveLine(String(firstCite?.line || 1));
  };

  const handleSaveFindingSubmit = async (bodyMarkdown: string) => {
    if (!onCreateManualFinding || !saveFile || !saveTitle.trim()) return;
    setSavingFinding(true);
    try {
      await onCreateManualFinding({
        file_path: saveFile,
        line_start: Math.max(1, Number(saveLine) || 1),
        severity: saveSeverity,
        title: saveTitle.trim(),
        body_markdown: bodyMarkdown,
      });
      setSaveOpenForId(null);
    } finally {
      setSavingFinding(false);
    }
  };

  const costUsd = detail?.token_usage?.estimated_cost_usd ?? 0;

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {/* Compact Clickable Run Status Anchor Strip (replaces truncated ChatToolCalls pill) */}
      {detail && (
        <button
          type="button"
          onClick={onInspectTrace}
          className="flex shrink-0 cursor-pointer items-center justify-between gap-2 border-b border-border/70 bg-rail/30 px-4 py-2 text-left text-xs transition-colors hover:bg-accent/40"
        >
          <span className="flex min-w-0 items-center gap-2">
            <StatusDot
              variant={
                isRunning
                  ? "accent"
                  : detail.status === "FAILED"
                    ? "error"
                    : "success"
              }
              isPulsing={isRunning}
              label={detail.status}
            />
            <span className="truncate font-medium text-foreground">
              {isRunning
                ? latestStepTitle || t("v32.copilot.runStripRunning")
                : t("studio.roundLabel", { n: activeRunNumber })}
            </span>
            <span className="shrink-0 font-mono-code text-[11px] tabular-nums text-muted-foreground">
              · {t("v32.copilot.runStripSteps", { count: executionSteps.length })}
              {costUsd > 0 ? ` · $${costUsd.toFixed(3)}` : ""}
            </span>
          </span>
          <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-[var(--ai-accent)]">
            <span>{t("v32.copilot.runStripInspect")}</span>
            <ArrowRight className="h-3 w-3" />
          </span>
        </button>
      )}

      {/* Main Scrollable Conversation Area */}
      <div
        ref={scrollRef}
        className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 pt-4 pb-8"
      >
        {/* Empty Chat State: Dynamic PR-Aware Starters (or Unreviewed Welcome) */}
        {messages.length === 0 ? (
          <div className="space-y-4">
            {!detail && (
              <div className="space-y-3 rounded-xl border border-border/80 bg-rail/30 p-4">
                <div className="flex items-start gap-2.5">
                  <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-[var(--ai-accent)]" />
                  <div className="space-y-1">
                    <div className="text-[13px] font-semibold text-foreground">
                      {t("v32.copilot.unreviewedTitle")}
                    </div>
                    <p className="text-xs leading-relaxed text-muted-foreground">
                      {t("v32.copilot.unreviewedDesc", {
                        files: sections.length,
                        add: pr.additions,
                        del: pr.deletions,
                      })}
                    </p>
                  </div>
                </div>
                {pr.state === "open" && pr.can_start_review && !pr.draft && (
                  <Button
                    size="sm"
                    variant="primary"
                    width="100%"
                    icon={<Play className="h-3.5 w-3.5" />}
                    isLoading={isReviewBusy}
                    label={t("studio.startAiReview")}
                    onClick={onStartReview}
                  />
                )}
              </div>
            )}

            <div className="space-y-2">
              <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                {t("v31.studio.copilotStartersTitle")}
              </div>
              <div className="space-y-1.5">
                {starters.map((st) => (
                  <button
                    key={st.id}
                    type="button"
                    disabled={isAskBusy}
                    onClick={() => onSelectStarter(st)}
                    className="group flex w-full cursor-pointer items-center justify-between gap-2.5 rounded-lg border border-border/80 bg-card/60 px-3 py-2.5 text-left text-xs text-foreground transition-colors hover:border-[var(--border-strong)] hover:bg-accent/50 disabled:opacity-50"
                  >
                    <span className="leading-snug">{st.label}</span>
                    <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-foreground" />
                  </button>
                ))}
              </div>
            </div>
          </div>
        ) : (
          messages.map((msg) => {
            if (msg.sender === "user") {
              return (
                <ChatMessage key={msg.id} sender="user" density="compact">
                  <div className="flex flex-col items-end gap-1.5">
                    {msg.contextLabels && msg.contextLabels.length > 0 && (
                      <div className="flex flex-wrap justify-end gap-1">
                        {msg.contextLabels.map((lbl, idx) => (
                          <span
                            key={`${lbl}-${idx}`}
                            className="rounded border border-border/80 bg-secondary/70 px-1.5 py-0.5 font-mono-code text-[10.5px] text-muted-foreground"
                          >
                            {lbl}
                          </span>
                        ))}
                      </div>
                    )}
                    <ChatMessageBubble>
                      <Text size="sm">{msg.body}</Text>
                    </ChatMessageBubble>
                  </div>
                </ChatMessage>
              );
            }

            if (msg.pending) {
              return (
                <ChatMessage
                  key={msg.id}
                  sender="assistant"
                  name="DeepReviewer"
                  density="compact"
                >
                  <div className="flex items-center gap-2 py-1 text-xs">
                    <Spinner size="sm" />
                    <span className="dr-shimmer-text font-medium">
                      {t("v32.copilot.thinking")}
                    </span>
                  </div>
                </ChatMessage>
              );
            }

            const citations = extractFileCitations(msg.body, sections);
            const isSaveOpen = saveOpenForId === msg.id;

            return (
              <ChatMessage
                key={msg.id}
                sender="assistant"
                name="DeepReviewer"
                density="compact"
                metadata={
                  <ChatMessageMetadata
                    timestamp={formatShortClock(msg.createdAt) || undefined}
                    footer={
                      <div className="flex flex-wrap items-center gap-1.5">
                        {msg.model && (
                          <span className="font-mono-code text-[10.5px] text-muted-foreground">
                            {msg.model}
                          </span>
                        )}
                        <Button
                          size="sm"
                          variant="ghost"
                          isIconOnly
                          label={t("v32.copilot.copyMarkdown")}
                          tooltip={t("v32.copilot.copyMarkdown")}
                          icon={<Copy className="h-3 w-3" />}
                          onClick={() => {
                            void navigator.clipboard
                              ?.writeText(msg.body)
                              .catch(() => {});
                            notify.success(t("v32.copilot.copiedMarkdown"), {
                              uniqueID: "copilot-copy",
                            });
                          }}
                        />
                        {detail && onCreateManualFinding && sections.length > 0 && (
                          <Button
                            size="sm"
                            variant="ghost"
                            label={t("v32.copilot.saveAsFinding")}
                            icon={<BookmarkPlus className="h-3 w-3" />}
                            onClick={() =>
                              isSaveOpen
                                ? setSaveOpenForId(null)
                                : openSaveFinding(msg)
                            }
                          />
                        )}
                      </div>
                    }
                  />
                }
              >
                {/* Collapsible Codebase & Sandbox Tool Execution Strip (v4.0) */}
                {msg.toolCalls && msg.toolCalls.length > 0 && (
                  <div className="mb-2.5 rounded-lg border border-border/75 bg-rail/30">
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedToolsForId((prev) => ({
                          ...prev,
                          [msg.id]: !prev[msg.id],
                        }))
                      }
                      className="flex w-full cursor-pointer items-center justify-between gap-2 px-2.5 py-1.5 text-left text-[11px] font-medium text-muted-foreground hover:text-foreground"
                    >
                      <span className="flex items-center gap-1.5">
                        {expandedToolsForId[msg.id] ? (
                          <ChevronDown className="h-3 w-3" />
                        ) : (
                          <ChevronRight className="h-3 w-3" />
                        )}
                        <Wrench className="h-3 w-3 text-[var(--ai-accent)]" />
                        <span>
                          {t("v4.copilot.toolStepsLabel", {
                            count: msg.toolCalls.length,
                          })}
                        </span>
                      </span>
                      {msg.toolCalls.some((tc) => tc.status === "running") && (
                        <Spinner size="sm" />
                      )}
                    </button>
                    {expandedToolsForId[msg.id] && (
                      <div className="divide-y divide-border/50 border-t border-border/60 px-2.5 py-1">
                        {msg.toolCalls.map((tc) => (
                          <div
                            key={tc.call_id || `${tc.tool}-${tc.summary}`}
                            className="space-y-1 py-1.5 text-[11px]"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="flex min-w-0 items-center gap-1.5 font-mono-code text-foreground">
                                {tc.status === "running" ? (
                                  <Spinner size="sm" />
                                ) : tc.status === "ok" ? (
                                  <CheckCircle2 className="h-3 w-3 shrink-0 text-[var(--tone-emerald-fg)]" />
                                ) : (
                                  <XCircle className="h-3 w-3 shrink-0 text-[var(--tone-rose-fg)]" />
                                )}
                                <span className="truncate">{tc.summary}</span>
                              </span>
                              <span className="shrink-0 font-mono-code text-[10px] tabular-nums text-muted-foreground">
                                {tc.status === "running"
                                  ? t("v4.copilot.toolRunning")
                                  : typeof tc.duration_ms === "number"
                                    ? `${tc.duration_ms}ms`
                                    : tc.status}
                              </span>
                            </div>
                            {tc.output_preview && (
                              <pre className="max-h-24 overflow-auto rounded bg-secondary/50 px-2 py-1 font-mono-code text-[10px] leading-snug text-muted-foreground whitespace-pre-wrap">
                                {tc.output_preview}
                              </pre>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* Borderless Editorial Astryx Markdown Prose */}
                <div className="w-full min-w-0 text-[13px] leading-relaxed text-foreground">
                  {msg.body ? (
                    <Markdown
                      density="compact"
                      headingLevelStart={4}
                      contentWidth="100%"
                    >
                      {msg.body}
                    </Markdown>
                  ) : msg.streaming ? (
                    <div className="flex items-center gap-2 py-1 text-xs">
                      <Spinner size="sm" />
                      <span className="dr-shimmer-text font-medium">
                        {t("v32.copilot.thinking")}
                      </span>
                    </div>
                  ) : null}
                </div>

                {/* Clickable Bidirectional File:Line Citation Chips */}
                {citations.length > 0 && (
                  <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                    {citations.map((cite) => (
                      <Token
                        key={`${cite.filePath}:${cite.line ?? 0}`}
                        size="sm"
                        icon={<FileCode2 className="h-3 w-3" />}
                        label={cite.label}
                        onClick={() => onJumpToFile(cite.filePath)}
                      />
                    ))}
                  </div>
                )}

                {/* Inline Save-as-Finding Quick Action Form */}
                {isSaveOpen && onCreateManualFinding && (
                  <div className="mt-3 space-y-2.5 rounded-xl border border-border bg-card p-3">
                    <div className="flex items-center justify-between gap-2">
                      <Text type="label" weight="semibold">
                        {t("v32.copilot.saveFindingTitle")}
                      </Text>
                      <Button
                        size="sm"
                        variant="ghost"
                        isIconOnly
                        label={t("common.close")}
                        icon={<X className="h-3.5 w-3.5" />}
                        onClick={() => setSaveOpenForId(null)}
                      />
                    </div>
                    <TextInput
                      label={t("finding.editTitleLabel")}
                      size="sm"
                      value={saveTitle}
                      onChange={setSaveTitle}
                      width="100%"
                    />
                    <div className="grid grid-cols-12 gap-2">
                      <div className="col-span-8">
                        <Selector
                          label={t("v32.copilot.saveFindingFile")}
                          size="sm"
                          value={saveFile}
                          onChange={(val) => val && setSaveFile(val)}
                          options={sections.map((s) => ({
                            value: s.filePath,
                            label: s.filePath,
                          }))}
                        />
                      </div>
                      <div className="col-span-4">
                        <TextInput
                          label={t("v32.copilot.saveFindingLine")}
                          size="sm"
                          value={saveLine}
                          onChange={setSaveLine}
                          width="100%"
                        />
                      </div>
                    </div>
                    <div className="flex items-center justify-between gap-2 pt-1">
                      <SegmentedControl
                        label="Severity"
                        size="sm"
                        value={saveSeverity}
                        onChange={(v) =>
                          setSaveSeverity(v as "P0" | "P1" | "P2")
                        }
                      >
                        <SegmentedControlItem value="P0" label="P0" />
                        <SegmentedControlItem value="P1" label="P1" />
                        <SegmentedControlItem value="P2" label="P2" />
                      </SegmentedControl>
                      <Button
                        size="sm"
                        variant="primary"
                        isLoading={savingFinding}
                        isDisabled={!saveTitle.trim() || !saveFile}
                        label={t("v32.copilot.saveFindingBtn")}
                        onClick={() => void handleSaveFindingSubmit(msg.body)}
                      />
                    </div>
                  </div>
                )}
              </ChatMessage>
            );
          })
        )}
      </div>
    </div>
  );
}
