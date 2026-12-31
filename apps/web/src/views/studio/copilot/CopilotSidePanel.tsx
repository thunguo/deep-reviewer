"use client";

import { useEffect, useMemo, useState } from "react";
import { Sparkles, Trash2, X } from "lucide-react";
import { Button } from "@astryxdesign/core/Button";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import type { FilePatchSection } from "@/components/DiffReviewPanel";
import { API_BASE, api, getStoredToken } from "@/lib/api";
import { formatPrNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import type {
  CISummary,
  ConflictItem,
  CopilotMessageItem,
  CopilotToolCallItem,
  PullRequestItem,
  ReviewRunDetail,
  TraceEventItem,
} from "@/lib/types";
import { CopilotChatView } from "@/views/studio/copilot/CopilotChatView";
import { CopilotComposer } from "@/views/studio/copilot/CopilotComposer";
import { CopilotRubricView } from "@/views/studio/copilot/CopilotRubricView";
import { CopilotTraceView } from "@/views/studio/copilot/CopilotTraceView";
import {
  ALL_COPILOT_SSE_EVENTS,
  fileContextItem,
  findingContextItem,
  mergeTraceEvents,
  type CopilotAskPayload,
  type CopilotContextItem,
  type CopilotStarter,
  type LocalCopilotTurn,
} from "@/views/studio/copilot/copilotUtils";

export type CopilotLensId = "chat" | "trace" | "rubric";

interface CopilotSidePanelProps {
  pr: PullRequestItem;
  detail: ReviewRunDetail | null;
  activeRunNumber: number;
  ciSummary?: CISummary | null;
  conflicts: ConflictItem[];
  sections: FilePatchSection[];
  focusedFindingId: string | null;
  activeFilePath: string | null;
  isReviewBusy: boolean;
  isAskBusy: boolean;
  onClose: () => void;
  onStartOrReReview: () => void;
  onAskQuestion: (
    payload: CopilotAskPayload
  ) => Promise<{ answer_markdown: string; model?: string } | null>;
  onJumpToFile: (filePath: string) => void;
  onCreateManualFinding?: (payload: {
    file_path: string;
    line_start: number;
    severity: "P0" | "P1" | "P2";
    title: string;
    body_markdown: string;
  }) => Promise<void>;
  onNotify: (msg: string) => void;
}

export function CopilotSidePanel({
  pr,
  detail,
  activeRunNumber,
  ciSummary,
  conflicts,
  sections,
  focusedFindingId,
  activeFilePath,
  isReviewBusy,
  isAskBusy,
  onClose,
  onStartOrReReview,
  onAskQuestion,
  onJumpToFile,
  onCreateManualFinding,
  onNotify,
}: CopilotSidePanelProps) {
  const { locale, t } = useI18n();
  const [lens, setLens] = useState<CopilotLensId>("chat");
  const [draft, setDraft] = useState("");
  const [events, setEvents] = useState<TraceEventItem[]>(detail?.traces || []);
  const [persistedMessages, setPersistedMessages] = useState<CopilotMessageItem[]>([]);
  const [sandboxCapable, setSandboxCapable] = useState(false);
  const [sandboxEnabled, setSandboxEnabled] = useState(false);
  const [isStreaming, setIsStreaming] = useState(false);
  const [localTurns, setLocalTurns] = useState<LocalCopilotTurn[]>([]);
  const [manualContext, setManualContext] = useState<CopilotContextItem[]>([]);
  const [dismissedAutoKey, setDismissedAutoKey] = useState<string | null>(null);

  // Reset local session state & hydrate persisted multi-turn history when switching PRs
  useEffect(() => {
    setEvents(detail?.traces || []);
    setLocalTurns([]);
    setManualContext([]);
    setDismissedAutoKey(null);
    setLens("chat");
    let cancelled = false;
    void api
      .listCopilotMessages(pr.id)
      .then((res) => {
        if (cancelled) return;
        setPersistedMessages(res.messages || []);
        setSandboxCapable(Boolean(res.sandbox_capable));
      })
      .catch(() => {
        if (cancelled) return;
        setPersistedMessages([]);
        setSandboxCapable(false);
      });
    return () => {
      cancelled = true;
    };
  }, [pr.id, detail?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // Merge fresh traces whenever PR detail refreshes
  useEffect(() => {
    if (!detail?.traces) return;
    setEvents((prev) => mergeTraceEvents(prev, detail.traces));
  }, [detail?.traces]);

  // Live SSE streaming when a review run is active
  const reviewRunId = detail?.id;
  const runStatus = detail?.status;
  useEffect(() => {
    if (!reviewRunId || (runStatus !== "QUEUED" && runStatus !== "RUNNING")) {
      return;
    }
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
        // ignore heartbeat
      }
    };
    for (const evName of ALL_COPILOT_SSE_EVENTS) {
      es.addEventListener(evName, onEvent);
    }
    return () => {
      es.close();
    };
  }, [reviewRunId, runStatus]);

  const findings = useMemo(() => detail?.findings || [], [detail?.findings]);
  const rubricEvaluations = useMemo(
    () => detail?.rubric_evaluations || [],
    [detail?.rubric_evaluations]
  );

  // Auto-synced context item from the user's current Diff focus (finding > file)
  const autoContextItem = useMemo<CopilotContextItem | null>(() => {
    if (focusedFindingId) {
      const f = findings.find((x) => x.id === focusedFindingId);
      if (f) {
        const key = `finding:${f.id}`;
        return dismissedAutoKey === key ? null : findingContextItem(f, true);
      }
    }
    if (activeFilePath) {
      const key = `file:${activeFilePath}`;
      return dismissedAutoKey === key
        ? null
        : fileContextItem(activeFilePath, true);
    }
    return null;
  }, [focusedFindingId, activeFilePath, findings, dismissedAutoKey]);

  const activeContextItems = useMemo<CopilotContextItem[]>(() => {
    const out: CopilotContextItem[] = [];
    const seen = new Set<string>();
    if (autoContextItem) {
      const k = `${autoContextItem.kind}:${autoContextItem.id}`;
      seen.add(k);
      out.push(autoContextItem);
    }
    for (const item of manualContext) {
      const k = `${item.kind}:${item.id}`;
      if (!seen.has(k)) {
        seen.add(k);
        out.push(item);
      }
    }
    return out;
  }, [autoContextItem, manualContext]);

  const toggleManualContext = (item: CopilotContextItem) => {
    const key = `${item.kind}:${item.id}`;
    if (autoContextItem && `${autoContextItem.kind}:${autoContextItem.id}` === key) {
      setDismissedAutoKey(key);
      return;
    }
    setManualContext((prev) => {
      const exists = prev.some((x) => `${x.kind}:${x.id}` === key);
      if (exists) return prev.filter((x) => `${x.kind}:${x.id}` !== key);
      return [...prev, { ...item, auto: false }];
    });
  };

  const removeContextItem = (item: CopilotContextItem) => {
    const key = `${item.kind}:${item.id}`;
    if (item.auto) {
      setDismissedAutoKey(key);
    }
    setManualContext((prev) =>
      prev.filter((x) => `${x.kind}:${x.id}` !== key)
    );
  };

  const dispatchQuestion = async (
    question: string,
    overrideCtx?: {
      contextFindingIds?: string[];
      contextFiles?: string[];
      contextCiChecks?: string[];
    }
  ) => {
    const trimmed = question.trim();
    if (!trimmed) return;
    setLens("chat");
    setDraft("");

    const findingIds =
      overrideCtx?.contextFindingIds ??
      activeContextItems
        .filter((c) => c.kind === "finding")
        .map((c) => c.id);
    const files =
      overrideCtx?.contextFiles ??
      activeContextItems.filter((c) => c.kind === "file").map((c) => c.id);
    const ciChecks =
      overrideCtx?.contextCiChecks ??
      activeContextItems.filter((c) => c.kind === "ci").map((c) => c.id);
    const labels = activeContextItems.map((c) => c.label);

    const turnId = `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    const nowIso = new Date().toISOString();
    const effectiveAllowSandbox =
      sandboxEnabled || trimmed.toLowerCase().startsWith("/verify ");

    setLocalTurns((prev) => [
      ...prev,
      {
        id: turnId,
        question: trimmed,
        contextLabels: labels,
        toolCalls: [],
        answerMarkdown: "",
        createdAt: nowIso,
        pending: true,
        streaming: true,
      },
    ]);
    setIsStreaming(true);

    try {
      let streamedText = "";
      const activeTools: CopilotToolCallItem[] = [];
      let completedUserMsg: CopilotMessageItem | undefined;
      let completedAssistantMsg: CopilotMessageItem | undefined;

      await api.streamCopilotAsk(
        pr.id,
        {
          question: trimmed,
          run_id: detail?.id || null,
          response_language: locale === "zh-CN" ? "zh" : "en",
          context_finding_ids: findingIds,
          context_files: files,
          context_ci_checks: ciChecks,
          allow_sandbox: effectiveAllowSandbox,
        },
        {
          onToolStart: (tool) => {
            activeTools.push(tool);
            setLocalTurns((prev) =>
              prev.map((turn) =>
                turn.id === turnId
                  ? { ...turn, pending: false, toolCalls: [...activeTools] }
                  : turn
              )
            );
          },
          onToolEnd: (tool) => {
            const idx = activeTools.findIndex((tItem) => tItem.call_id === tool.call_id);
            if (idx >= 0) activeTools[idx] = tool;
            else activeTools.push(tool);
            setLocalTurns((prev) =>
              prev.map((turn) =>
                turn.id === turnId
                  ? { ...turn, pending: false, toolCalls: [...activeTools] }
                  : turn
              )
            );
          },
          onToken: (delta) => {
            streamedText += delta;
            setLocalTurns((prev) =>
              prev.map((turn) =>
                turn.id === turnId
                  ? {
                      ...turn,
                      pending: false,
                      streaming: true,
                      answerMarkdown: streamedText,
                    }
                  : turn
              )
            );
          },
          onDone: (doneData) => {
            completedUserMsg = doneData.user_message;
            completedAssistantMsg = doneData.assistant_message;
            setLocalTurns((prev) =>
              prev.map((turn) =>
                turn.id === turnId
                  ? {
                      ...turn,
                      pending: false,
                      streaming: false,
                      answerMarkdown: doneData.answer_markdown || streamedText,
                      model: doneData.model,
                      toolCalls: doneData.tool_calls || activeTools,
                      sandboxUsed: doneData.sandbox_used,
                    }
                  : turn
              )
            );
          },
          onError: (errDetail) => {
            onNotify(errDetail);
          },
        }
      );

      if (completedUserMsg && completedAssistantMsg) {
        setPersistedMessages((prev) => [
          ...prev,
          completedUserMsg!,
          completedAssistantMsg!,
        ]);
        setLocalTurns((prev) => prev.filter((tItem) => tItem.id !== turnId));
      }
    } catch {
      // Fallback to non-streaming handler if SSE proxy is unavailable
      const res = await onAskQuestion({
        question: trimmed,
        contextFindingIds: findingIds,
        contextFiles: files,
        contextCiChecks: ciChecks,
        contextLabels: labels,
        allowSandbox: effectiveAllowSandbox,
      });
      if (res) {
        setLocalTurns((prev) =>
          prev.map((turn) =>
            turn.id === turnId
              ? {
                  ...turn,
                  pending: false,
                  streaming: false,
                  answerMarkdown: res.answer_markdown,
                  model: res.model,
                }
              : turn
          )
        );
      } else {
        setLocalTurns((prev) => prev.filter((turn) => turn.id !== turnId));
      }
    } finally {
      setIsStreaming(false);
    }
  };

  const handleClearThread = async () => {
    try {
      await api.clearCopilotMessages(pr.id);
      setPersistedMessages([]);
      setLocalTurns([]);
      onNotify(t("v4.copilot.clearedThread"));
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Failed to clear thread");
    }
  };

  const handleSelectStarter = (starter: CopilotStarter) => {
    void dispatchQuestion(starter.prompt, {
      contextFindingIds: starter.contextFindingIds,
      contextFiles: starter.contextFiles,
      contextCiChecks: starter.contextCiChecks,
    });
  };

  const handleSlashCommand = (
    cmd: "explain" | "patch" | "tests" | "ci" | "verify" | "re-review"
  ) => {
    if (cmd === "re-review") {
      if (pr.can_re_review) onStartOrReReview();
      else onNotify(pr.re_review_gate_reason);
      return;
    }
    if (cmd === "verify") {
      setSandboxEnabled(true);
      setDraft("/verify ");
      return;
    }
    const promptMap = {
      explain: t("v32.copilot.slashExplainDesc"),
      patch: t("v32.copilot.slashPatchDesc"),
      tests: t("v32.copilot.slashTestsDesc"),
      ci: t("v32.copilot.slashCiDesc"),
    };
    void dispatchQuestion(promptMap[cmd]);
  };

  const executionStepCount = useMemo(
    () =>
      events.filter(
        (ev) =>
          ev.event_type !== "user_question" && ev.event_type !== "agent_reply"
      ).length,
    [events]
  );

  const isRunning = runStatus === "QUEUED" || runStatus === "RUNNING";
  const costUsd = detail?.token_usage?.estimated_cost_usd ?? 0;

  return (
    <div
      data-copilot-panel="true"
      className="flex h-full min-h-0 flex-col bg-background"
    >
      {/* Compact 44px Hairline Panel Header */}
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border/80 px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <Sparkles className="h-3.5 w-3.5 shrink-0 text-[var(--ai-accent)]" />
          <span className="shrink-0 text-[13px] font-semibold text-foreground">
            {t("v32.copilot.title")}
          </span>
          <StatusDot
            variant={
              !detail
                ? "neutral"
                : isRunning
                  ? "accent"
                  : runStatus === "FAILED"
                    ? "error"
                    : "success"
            }
            isPulsing={isRunning}
            label={runStatus || "ready"}
          />
          <span className="min-w-0 truncate font-mono-code text-[11px] tabular-nums text-muted-foreground">
            {detail
              ? `${formatPrNumber(pr)} · ${t("studio.roundLabel", { n: activeRunNumber })}${costUsd > 0 ? ` · $${costUsd.toFixed(3)}` : ""}`
              : `${formatPrNumber(pr)} · ${t("v32.copilot.unreviewedMeta")}`}
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-0.5">
          {(persistedMessages.length > 0 || localTurns.length > 0) && (
            <Button
              size="sm"
              variant="ghost"
              isIconOnly
              label={t("v4.copilot.clearThread")}
              tooltip={t("v4.copilot.clearThread")}
              icon={<Trash2 className="h-3.5 w-3.5" />}
              isDisabled={isStreaming || isAskBusy}
              onClick={() => void handleClearThread()}
            />
          )}
          <Button
            size="sm"
            variant="ghost"
            isIconOnly
            label={t("v32.copilot.closeTooltip")}
            tooltip={t("v32.copilot.closeTooltip")}
            icon={<X className="h-3.5 w-3.5" />}
            onClick={onClose}
          />
        </div>
      </div>

      {/* 3-Lens Mode Switcher (Chat | Trace | Rubric) */}
      <div className="shrink-0 border-b border-border/70 bg-rail/25 px-3.5 py-2">
        <SegmentedControl
          label="Copilot View"
          size="sm"
          layout="fill"
          value={lens}
          onChange={(v) => setLens(v as CopilotLensId)}
        >
          <SegmentedControlItem value="chat" label={t("v32.copilot.lensChat")} />
          <SegmentedControlItem
            value="trace"
            label={
              executionStepCount > 0
                ? `${t("v32.copilot.lensTrace")} (${executionStepCount})`
                : t("v32.copilot.lensTrace")
            }
          />
          <SegmentedControlItem
            value="rubric"
            label={
              rubricEvaluations.length > 0
                ? `${t("v32.copilot.lensRubric")} (${rubricEvaluations.length})`
                : t("v32.copilot.lensRubric")
            }
          />
        </SegmentedControl>
      </div>

      {/* Lens Content */}
      {lens === "chat" && (
        <>
          <CopilotChatView
            pr={pr}
            detail={detail}
            activeRunNumber={activeRunNumber}
            ciSummary={ciSummary}
            conflicts={conflicts}
            sections={sections}
            traceEvents={events}
            persistedMessages={persistedMessages}
            localTurns={localTurns}
            isAskBusy={isAskBusy || isStreaming}
            isReviewBusy={isReviewBusy}
            onStartReview={onStartOrReReview}
            onInspectTrace={() => setLens("trace")}
            onSelectStarter={handleSelectStarter}
            onJumpToFile={onJumpToFile}
            onCreateManualFinding={onCreateManualFinding}
          />
          <CopilotComposer
            draft={draft}
            onChangeDraft={setDraft}
            isBusy={isAskBusy || isStreaming}
            contextItems={activeContextItems}
            findings={findings}
            sections={sections}
            ciSummary={ciSummary}
            canReReview={Boolean(pr.can_re_review)}
            sandboxEnabled={sandboxEnabled}
            sandboxCapable={sandboxCapable}
            onToggleSandbox={() => setSandboxEnabled((v) => !v)}
            onToggleContextItem={toggleManualContext}
            onRemoveContextItem={removeContextItem}
            onSubmit={(val) => void dispatchQuestion(val)}
            onTriggerSlashCommand={handleSlashCommand}
          />
        </>
      )}

      {lens === "trace" && (
        <CopilotTraceView
          events={events}
          status={runStatus}
          tokenUsage={detail?.token_usage}
        />
      )}

      {lens === "rubric" && (
        <CopilotRubricView
          scorecard={detail?.scorecard}
          rubricEvaluations={rubricEvaluations}
        />
      )}
    </div>
  );
}
