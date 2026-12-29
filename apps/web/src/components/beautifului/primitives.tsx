"use client";

import React, { useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertTriangle,
  ArrowUp,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  Cpu,
  Flame,
  GitMerge,
  MessageSquare,
  Scale,
  Send,
  ShieldCheck,
  Sparkles,
  Terminal,
  User,
  Wrench,
  X,
} from "lucide-react";
import type { TraceEventItem } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import {
  InlineCodeTitle,
  MorphCopyButton,
  RichMarkdown,
} from "@/components/ui/rich-markdown";

/* ──────────────────────────────────────────────────────────────────────────
 * 1. MatrixLoader — Adapted directly from BeautifulUI `LoaderGrid`
 *    3x3 pixel-grid choreography + shimmer text + optional elapsed clock
 * ────────────────────────────────────────────────────────────────────────── */

const ORBIT_DELAYS: (number | null)[] = [0, 110, 220, 770, null, 330, 660, 550, 440];
const DRIVE_DELAYS: (number | null)[] = [0, 120, 240, 120, 240, 360, 240, 360, 480];

export function MatrixLoader({
  label,
  variant = "orbit",
  showElapsed = false,
  className,
}: {
  label?: string;
  variant?: "orbit" | "drive";
  showElapsed?: boolean;
  className?: string;
}) {
  const [tenths, setTenths] = useState(0);
  useEffect(() => {
    if (!showElapsed) return;
    const id = setInterval(() => setTenths((t) => t + 1), 100);
    return () => clearInterval(id);
  }, [showElapsed]);

  const delays = variant === "orbit" ? ORBIT_DELAYS : DRIVE_DELAYS;
  const dur = variant === "orbit" ? 960 : 720;

  return (
    <span role="status" className={cn("inline-flex items-center gap-2", className)}>
      <span aria-hidden="true" className="grid shrink-0 grid-cols-3 gap-[2px]">
        {delays.map((delay, i) => (
          <span
            key={i}
            className="h-[3.5px] w-[3.5px] rounded-[1px] bg-[var(--ai-accent)]"
            style={{
              opacity: delay === null ? 0.12 : 0.22,
              animation:
                delay === null
                  ? "none"
                  : `bui-pixel-on ${dur}ms ease-in-out ${delay}ms infinite`,
            }}
          />
        ))}
      </span>
      {label && <span className="dr-shimmer-text text-xs font-medium">{label}</span>}
      {showElapsed && (
        <span className="font-mono-code tabular-nums text-[11px] text-muted-foreground">
          {(tenths / 10).toFixed(1)}s
        </span>
      )}
    </span>
  );
}

/* ──────────────────────────────────────────────────────────────────────────
 * 2. AgentAvatar — Specialist Agent Identity Glyph (BeautifulUI AgentFace)
 * ────────────────────────────────────────────────────────────────────────── */

export function AgentAvatar({
  agentName,
  size = "sm",
}: {
  agentName?: string | null;
  size?: "sm" | "md";
}) {
  const name = (agentName || "chief_reviewer").toLowerCase();
  const dim = size === "md" ? "h-6 w-6" : "h-5 w-5";
  const iconDim = size === "md" ? "h-3.5 w-3.5" : "h-3 w-3";

  if (name.includes("tx") || name.includes("invariant")) {
    return (
      <span
        className={cn(
          "inline-flex shrink-0 items-center justify-center rounded-md border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] text-[var(--tone-rose-fg)]",
          dim
        )}
        title="Distributed Transaction Invariant Specialist"
      >
        <ShieldCheck className={iconDim} />
      </span>
    );
  }
  if (name.includes("e2e") || name.includes("chaos")) {
    return (
      <span
        className={cn(
          "inline-flex shrink-0 items-center justify-center rounded-md border border-[var(--tone-amber-border)] bg-[var(--tone-amber-bg)] text-[var(--tone-amber-fg)]",
          dim
        )}
        title="E2E Sandbox & Chaos Engineer"
      >
        <Flame className={iconDim} />
      </span>
    );
  }
  if (name.includes("rubric") || name.includes("grader")) {
    return (
      <span
        className={cn(
          "inline-flex shrink-0 items-center justify-center rounded-md border border-[var(--tone-emerald-border)] bg-[var(--tone-emerald-bg)] text-[var(--tone-emerald-fg)]",
          dim
        )}
        title="RubricMiddleware Zero-Slop Grader"
      >
        <Scale className={iconDim} />
      </span>
    );
  }
  if (name.includes("conflict") || name.includes("ci")) {
    return (
      <span
        className={cn(
          "inline-flex shrink-0 items-center justify-center rounded-md border border-border bg-secondary text-foreground",
          dim
        )}
        title="CI & Conflict Resolution Specialist"
      >
        <GitMerge className={iconDim} />
      </span>
    );
  }
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-md border border-[var(--ai-accent-border)] bg-[var(--ai-accent-soft)] text-[var(--ai-accent)]",
        dim
      )}
      title="Chief DeepAgents Orchestrator"
    >
      <Sparkles className={iconDim} />
    </span>
  );
}

/* ──────────────────────────────────────────────────────────────────────────
 * 3. SignalMeter — BeautifulUI RecommendationCard 5-bar precision signal meter
 * ────────────────────────────────────────────────────────────────────────── */

export function SignalMeter({
  level,
  tone,
}: {
  level: 1 | 2 | 3 | 4 | 5;
  tone: "emerald" | "amber" | "scarlet" | "cobalt";
}) {
  const activeColor =
    tone === "emerald"
      ? "bg-[var(--tone-emerald)]"
      : tone === "amber"
        ? "bg-[var(--tone-amber)]"
        : tone === "scarlet"
          ? "bg-[var(--tone-rose)]"
          : "bg-[var(--ai-accent)]";

  return (
    <span aria-hidden="true" className="inline-flex items-end gap-[2.5px]">
      {[1, 2, 3, 4, 5].map((bar) => (
        <span
          key={bar}
          style={{ height: `${5 + bar * 2}px` }}
          className={cn(
            "w-[3px] rounded-[1px] transition-colors",
            bar <= level ? activeColor : "bg-muted-foreground/25"
          )}
        />
      ))}
    </span>
  );
}

/* ──────────────────────────────────────────────────────────────────────────
 * 4. AgentThinkingTrace — BeautifulUI `ThinkingState` + `ToolChips`
 * ────────────────────────────────────────────────────────────────────────── */

export function AgentThinkingTrace({
  events,
  isLive,
}: {
  events: TraceEventItem[];
  isLive: boolean;
}) {
  const { t } = useI18n();
  const [expandedMap, setExpandedMap] = useState<Record<string, boolean>>({});

  return (
    <div className="space-y-2.5">
      {events.map((ev, idx) => {
        const key = String(ev.id ?? `${ev.event_type}-${idx}`);
        const output =
          typeof ev.payload?.output === "string" && ev.payload.output.trim()
            ? ev.payload.output.trim()
            : typeof ev.payload?.args === "string" && ev.payload.args.trim()
              ? ev.payload.args.trim()
              : ev.payload?.args && typeof ev.payload.args === "object"
                ? JSON.stringify(ev.payload.args, null, 2)
                : null;
        const thinkingText =
          typeof ev.payload?.content === "string" && ev.payload.content.trim()
            ? ev.payload.content.trim()
            : typeof ev.payload?.text === "string" && ev.payload.text.trim()
              ? ev.payload.text.trim()
              : null;
        const answerMarkdown =
          typeof ev.payload?.answer_markdown === "string" &&
          ev.payload.answer_markdown.trim()
            ? ev.payload.answer_markdown.trim()
            : null;
        const defaultExpanded =
          ev.event_type === "terminal_output" || ev.event_type === "failed";
        const isOpen = expandedMap[key] ?? defaultExpanded;

        if (ev.event_type === "user_question") {
          return (
            <div
              key={key}
              className="rounded-xl border border-[var(--ai-accent-border)] bg-[var(--ai-accent-soft)] p-3.5"
            >
              <div className="flex items-center gap-2 text-xs font-medium text-[var(--ai-accent)]">
                <User className="h-3.5 w-3.5" />
                <span>{ev.agent_name || t("trace.userQuestion")}</span>
              </div>
              <div className="mt-1.5 text-[13.5px] font-medium text-foreground">
                {ev.title}
              </div>
            </div>
          );
        }

        if (ev.event_type === "agent_reply" && answerMarkdown) {
          return (
            <div key={key} className="surface-card rounded-xl p-3.5">
              <div className="mb-2 flex items-center gap-2 text-xs font-medium text-muted-foreground">
                <MessageSquare className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                <span>{t("trace.agentReply")}</span>
              </div>
              <RichMarkdown content={answerMarkdown} />
            </div>
          );
        }

        const kindMeta =
          ev.event_type === "terminal_output"
            ? {
                label: t("trace.kind.terminal"),
                icon: Terminal,
                badgeTone: "text-[var(--tone-amber-fg)]",
                detailLabel: t("trace.kind.terminalDetail"),
              }
            : ev.event_type === "tool_call"
              ? {
                  label: t("trace.kind.toolCall"),
                  icon: Wrench,
                  badgeTone: "text-[var(--ai-accent)]",
                  detailLabel: t("trace.kind.toolCallDetail"),
                }
              : ev.event_type === "tool_result"
                ? {
                    label: t("trace.kind.toolResult"),
                    icon: CheckCircle2,
                    badgeTone: "text-[var(--tone-emerald-fg)]",
                    detailLabel: t("trace.kind.toolResultDetail"),
                  }
                : ev.event_type === "agent_thinking"
                  ? {
                      label: t("trace.kind.thinking"),
                      icon: Sparkles,
                      badgeTone: "text-[var(--ai-accent)]",
                      detailLabel: t("trace.kind.thinkingDetail"),
                    }
                  : ev.event_type === "subagent_start"
                    ? {
                        label: t("trace.kind.subagent"),
                        icon: Cpu,
                        badgeTone: "text-[var(--tone-amber-fg)]",
                        detailLabel: t("trace.kind.subagentDetail"),
                      }
                    : ev.event_type === "skill_loaded"
                      ? {
                          label: t("trace.kind.skill"),
                          icon: BookOpen,
                          badgeTone: "text-[var(--tone-emerald-fg)]",
                          detailLabel: t("trace.kind.skillDetail"),
                        }
                      : ev.event_type === "rubric_eval"
                        ? {
                            label: t("trace.kind.rubric"),
                            icon: Scale,
                            badgeTone: "text-[var(--tone-emerald-fg)]",
                            detailLabel: t("trace.kind.rubricDetail"),
                          }
                        : ev.event_type === "failed"
                          ? {
                              label: t("trace.kind.failed"),
                              icon: AlertTriangle,
                              badgeTone: "text-[var(--tone-rose-fg)]",
                              detailLabel: t("trace.kind.failedDetail"),
                            }
                          : {
                              label: t("trace.kind.stage"),
                              icon: Cpu,
                              badgeTone: "text-[var(--ai-accent)]",
                              detailLabel: t("trace.kind.stageDetail"),
                            };
        const KindIcon = kindMeta.icon;

        return (
          <div
            key={key}
            className="surface-card relative overflow-hidden rounded-xl p-3.5"
          >
            <div className="flex items-start gap-2.5">
              <AgentAvatar agentName={ev.agent_name} />

              <div className="min-w-0 flex-1">
                <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
                  <span className="inline-flex items-center gap-1 font-medium">
                    <KindIcon className={cn("h-3.5 w-3.5", kindMeta.badgeTone)} />
                    <span>{kindMeta.label}</span>
                  </span>
                  <span className="truncate font-mono-code">
                    {ev.agent_name || "chief_reviewer"}
                  </span>
                </div>

                <div className="mt-1 text-[13px] font-medium leading-snug text-foreground">
                  <InlineCodeTitle text={ev.title} />
                </div>

                {thinkingText && (
                  <div className="mt-2 text-xs leading-relaxed text-muted-foreground">
                    <RichMarkdown content={thinkingText} />
                  </div>
                )}

                {output && (
                  <div className="mt-2">
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedMap((prev) => ({ ...prev, [key]: !isOpen }))
                      }
                      className="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground cursor-pointer"
                    >
                      <ChevronDown
                        className={cn(
                          "h-3 w-3 transition-transform duration-200",
                          !isOpen && "-rotate-90"
                        )}
                      />
                      <span>
                        {isOpen
                          ? t("trace.hideDetail", { label: kindMeta.detailLabel })
                          : t("trace.showDetail", { label: kindMeta.detailLabel })}
                      </span>
                    </button>

                    <div
                      className="grid transition-[grid-template-rows,opacity] duration-250"
                      style={{
                        gridTemplateRows: isOpen ? "1fr" : "0fr",
                        opacity: isOpen ? 1 : 0,
                        transitionTimingFunction: "var(--ease-smooth-out)",
                      }}
                    >
                      <div className="overflow-hidden">
                        <div className="mt-1.5 overflow-hidden rounded-lg border border-border bg-code-bg">
                          <div className="flex items-center justify-between border-b border-border bg-rail px-2.5 py-1">
                            <span className="inline-flex items-center gap-1.5 font-mono-code text-[10px] text-muted-foreground">
                              <span className="h-1.5 w-1.5 rounded-full bg-[var(--tone-amber)]" />
                              {ev.event_type === "terminal_output"
                                ? "isolated-pod · bash"
                                : ev.event_type}
                            </span>
                            <MorphCopyButton text={output} className="h-5 px-1.5 text-[10px]" />
                          </div>
                          <pre className="max-h-44 overflow-auto whitespace-pre-wrap break-words p-2.5 font-mono-code text-[11px] leading-relaxed text-foreground/85">
                            {output}
                          </pre>
                        </div>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        );
      })}

      {isLive && (
        <div className="flex items-center justify-center rounded-xl border border-dashed border-border py-3">
          <MatrixLoader label={t("trace.liveAnalyzing")} showElapsed />
        </div>
      )}
    </div>
  );
}

/* ──────────────────────────────────────────────────────────────────────────
 * 5. FloatingSelectionDock — BeautifulUI `SelectionActions`
 *    Human-in-the-loop batch publish dock that springs into place
 * ────────────────────────────────────────────────────────────────────────── */

export function FloatingSelectionDock({
  selectedCount,
  viewerLogin,
  isPublishing,
  onPublishComment,
  onRequestChanges,
  onClear,
}: {
  selectedCount: number;
  viewerLogin?: string;
  isPublishing: boolean;
  onPublishComment: () => void;
  onRequestChanges: () => void;
  onClear: () => void;
}) {
  const { t } = useI18n();
  return (
    <AnimatePresence>
      {selectedCount > 0 && (
        <div className="pointer-events-none sticky bottom-4 z-30 flex justify-center px-4 pt-2">
          <motion.div
            initial={{ opacity: 0, y: 18, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 14, scale: 0.96 }}
            transition={{ type: "spring", stiffness: 460, damping: 34 }}
            className="surface-floating pointer-events-auto flex flex-wrap items-center gap-2 rounded-2xl px-3.5 py-2"
          >
            <div className="flex items-center gap-2 pr-1 text-xs">
              <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-[var(--ai-accent-soft)] px-1.5 font-mono-code tabular-nums text-[11px] font-semibold text-[var(--ai-accent)]">
                {selectedCount}
              </span>
              <span className="whitespace-nowrap font-medium text-foreground">
                {t("trace.dockPublishAs", { login: viewerLogin || "self" })}
              </span>
            </div>

            <span className="h-4 w-px bg-border" aria-hidden="true" />

            <Button
              type="button"
              variant="default"
              size="sm"
              disabled={isPublishing}
              onClick={onPublishComment}
            >
              <Send className="h-3 w-3" />
              {t("trace.dockCommentBtn")}
            </Button>

            <Button
              type="button"
              variant="amber"
              size="sm"
              disabled={isPublishing}
              onClick={onRequestChanges}
            >
              <AlertTriangle className="h-3.5 w-3.5" />
              <span>Request Changes</span>
            </Button>

            <button
              type="button"
              onClick={onClear}
              className="inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground cursor-pointer"
              aria-label={t("trace.dockClear")}
              title={t("trace.dockClear")}
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
}

/* ──────────────────────────────────────────────────────────────────────────
 * 6. AgentPromptBar — BeautifulUI `PromptBar` AI Copilot Composer
 * ────────────────────────────────────────────────────────────────────────── */

export function AgentPromptBar({
  isBusy,
  onQuickAction,
}: {
  isBusy: boolean;
  onQuickAction: (intent: "re-review" | "jump-diff" | "jump-conflict" | "ask", text?: string) => void;
}) {
  const { t } = useI18n();
  const [draft, setDraft] = useState("");

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draft.trim() || isBusy) return;
    const text = draft.trim();
    setDraft("");
    onQuickAction("ask", text);
  };

  return (
    <div className="border-t border-border bg-rail/90 p-3">
      {/* Quick tactical suggestion pills */}
      <div className="mb-2 flex items-center gap-1.5 overflow-x-auto">
        <button
          type="button"
          onClick={() => onQuickAction("re-review")}
          disabled={isBusy}
          className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-border bg-card px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:border-[var(--border-strong)] hover:text-foreground cursor-pointer"
        >
          <Sparkles className="h-2.5 w-2.5 text-[var(--ai-accent)]" />
          <span>{t("trace.pillReReview")}</span>
        </button>
        <button
          type="button"
          onClick={() => onQuickAction("jump-diff")}
          className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-border bg-card px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:border-[var(--border-strong)] hover:text-foreground cursor-pointer"
        >
          <CheckCircle2 className="h-2.5 w-2.5 text-[var(--tone-emerald-fg)]" />
          <span>{t("trace.pillJumpP0")}</span>
        </button>
        <button
          type="button"
          onClick={() => onQuickAction("jump-conflict")}
          className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-border bg-card px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:border-[var(--border-strong)] hover:text-foreground cursor-pointer"
        >
          <GitMerge className="h-2.5 w-2.5 text-[var(--tone-amber-fg)]" />
          <span>{t("trace.pillConflict")}</span>
        </button>
      </div>

      <form
        onSubmit={handleSubmit}
        className="surface-card flex items-center gap-2 rounded-xl px-3 py-2 transition-colors focus-within:border-[var(--ai-accent-border)]"
      >
        <input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          disabled={isBusy}
          placeholder={isBusy ? t("trace.promptBusy") : t("trace.promptPlaceholder")}
          className="w-full bg-transparent py-1 text-[13px] text-foreground placeholder:text-muted-foreground outline-none"
        />
        <button
          type="submit"
          disabled={!draft.trim() || isBusy}
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-35 cursor-pointer"
          aria-label={t("trace.sendAria")}
        >
          <ArrowUp className="h-4 w-4" />
        </button>
      </form>
    </div>
  );
}
