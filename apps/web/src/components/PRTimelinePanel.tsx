"use client";

import { useMemo, useState } from "react";
import {
  CheckCircle2,
  ExternalLink,
  FileCode2,
  GitCommitHorizontal,
  MessageSquare,
  MessageSquareCode,
  Reply,
  RotateCcw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { useI18n } from "@/lib/i18n";
import type { PRReviewThread, PRTimelineData, PRTimelineEvent } from "@/lib/types";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { RichMarkdown } from "@/components/ui/rich-markdown";

type TimelineFilter = "all" | "commits" | "reviews" | "threads";

interface PRTimelinePanelProps {
  timeline?: PRTimelineData | null;
  prNumber: number;
  viewerLogin?: string;
  busyAction?: string | null;
  onJumpToFile?: (filePath: string) => void;
  onReplyThread?: (threadId: string, body: string) => Promise<void>;
  onResolveThread?: (threadId: string, resolved: boolean) => Promise<void>;
  onDraftThreadReply?: (threadId: string) => Promise<string | null>;
}

function formatShortTime(iso?: string): string {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso.slice(0, 16);
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return iso.slice(0, 16);
  }
}

function reviewStateMeta(state?: string): {
  label: string;
  tone: "emerald" | "scarlet" | "neutral" | "cobalt";
} {
  const s = (state || "").toUpperCase();
  if (s === "APPROVED") return { label: "Approved", tone: "emerald" };
  if (s === "CHANGES_REQUESTED") return { label: "Changes Requested", tone: "scarlet" };
  if (s === "DISMISSED") return { label: "Dismissed", tone: "neutral" };
  return { label: "Commented", tone: "cobalt" };
}

function getEventKind(ev: PRTimelineEvent): "commit" | "review" | "comment" {
  const k = ev.kind || ev.type;
  if (k === "commit" || k === "review" || k === "comment") return k;
  if (ev.sha) return "commit";
  if (ev.state) return "review";
  return "comment";
}

export function PRTimelinePanel({
  timeline,
  prNumber,
  viewerLogin,
  busyAction,
  onJumpToFile,
  onReplyThread,
  onResolveThread,
  onDraftThreadReply,
}: PRTimelinePanelProps) {
  const { t } = useI18n();
  const [filter, setFilter] = useState<TimelineFilter>("all");
  const [openComposerId, setOpenComposerId] = useState<string | null>(null);
  const [draftsByThread, setDraftsByThread] = useState<Record<string, string>>({});
  const [draftNoticeThreadId, setDraftNoticeThreadId] = useState<string | null>(null);

  const reviewFallbackLabel = (state?: string): string => {
    const s = (state || "").toUpperCase();
    if (s === "APPROVED") return t("timeline.fallbackApproved");
    if (s === "CHANGES_REQUESTED") return t("timeline.fallbackChanges");
    if (s === "DISMISSED") return t("timeline.fallbackDismissed");
    return t("timeline.fallbackCommented");
  };

  const events: PRTimelineEvent[] = useMemo(
    () => timeline?.events || [],
    [timeline?.events]
  );
  const threads: PRReviewThread[] = useMemo(
    () => timeline?.review_threads || [],
    [timeline?.review_threads]
  );

  const commitsCount = useMemo(
    () => events.filter((e) => getEventKind(e) === "commit").length,
    [events]
  );
  const discussionCount = useMemo(
    () =>
      events.filter((e) => {
        const k = getEventKind(e);
        return k === "review" || k === "comment";
      }).length,
    [events]
  );
  const unresolvedThreadCount = useMemo(
    () => threads.filter((th) => !th.is_resolved).length,
    [threads]
  );

  const filteredEvents = useMemo(() => {
    if (filter === "commits")
      return events.filter((e) => getEventKind(e) === "commit");
    if (filter === "reviews")
      return events.filter((e) => {
        const k = getEventKind(e);
        return k === "review" || k === "comment";
      });
    if (filter === "threads") return [];
    return events;
  }, [events, filter]);

  const showThreads = filter === "all" || filter === "threads";

  return (
    <div className="mx-auto max-w-[1040px] space-y-6 px-7 py-6">
      {/* Filter Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5">
          {(
            [
              { id: "all", label: t("timeline.all", { count: events.length + threads.length }) },
              { id: "commits", label: t("timeline.commits", { count: commitsCount }) },
              { id: "reviews", label: t("timeline.reviews", { count: discussionCount }) },
              {
                id: "threads",
                label:
                  unresolvedThreadCount > 0
                    ? t("timeline.threadsUnresolved", {
                        count: threads.length,
                        unresolved: unresolvedThreadCount,
                      })
                    : t("timeline.threads", { count: threads.length }),
              },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setFilter(tab.id)}
              className={`rounded-lg px-3 py-1.5 text-[13px] font-medium transition-colors cursor-pointer ${
                filter === tab.id
                  ? "bg-accent text-foreground"
                  : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {unresolvedThreadCount > 0 && (
          <QuietBadge tone="amber" dot>
            {t("timeline.unresolvedBadge", { count: unresolvedThreadCount })}
          </QuietBadge>
        )}
      </div>

      {/* Inline Code Review Threads Section */}
      {showThreads && threads.length > 0 && (
        <section className="space-y-3">
          <h2 className="flex items-center gap-2 text-[14px] font-semibold text-foreground">
            <MessageSquareCode className="h-4 w-4 text-[var(--ai-accent)]" />
            <span>{t("timeline.threadsHeading", { count: threads.length })}</span>
          </h2>

          <div className="space-y-3">
            {threads.map((th, idx) => {
              const threadId = th.id || "";
              const hasThreadId = Boolean(threadId);
              const isComposerOpen = hasThreadId && openComposerId === threadId;
              const draftBody = draftsByThread[threadId] || "";
              const isSendingReply = busyAction === `thread-reply-${threadId}`;
              const isResolving = busyAction === `thread-resolve-${threadId}`;
              const isDrafting = busyAction === `thread-draft-${threadId}`;

              return (
                <div
                  key={threadId || `${th.path}-${th.line || 0}-${idx}`}
                  className="surface-card overflow-hidden rounded-xl"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-rail/60 px-4 py-2.5">
                    <div className="flex min-w-0 items-center gap-2">
                      <FileCode2 className="h-4 w-4 shrink-0 text-muted-foreground" />
                      {onJumpToFile ? (
                        <button
                          type="button"
                          onClick={() => onJumpToFile(th.path)}
                          className="truncate font-mono-code text-xs font-medium text-foreground hover:text-[var(--ai-accent)] hover:underline cursor-pointer"
                        >
                          {th.path}
                          {th.line ? `:${th.line}` : ""}
                        </button>
                      ) : (
                        <span className="truncate font-mono-code text-xs font-medium text-foreground">
                          {th.path}
                          {th.line ? `:${th.line}` : ""}
                        </span>
                      )}
                      {th.is_outdated && <QuietBadge tone="neutral">Outdated</QuietBadge>}
                    </div>

                    <div className="flex items-center gap-2">
                      <QuietBadge tone={th.is_resolved ? "emerald" : "amber"} dot>
                        {th.is_resolved ? t("timeline.resolved") : t("timeline.unresolved")}
                      </QuietBadge>

                      {hasThreadId && onResolveThread && (
                        <Button
                          type="button"
                          variant="outline"
                          size="xs"
                          disabled={isResolving}
                          onClick={() => {
                            void onResolveThread(threadId, !th.is_resolved);
                          }}
                        >
                          {th.is_resolved ? (
                            <RotateCcw className="h-3 w-3" />
                          ) : (
                            <CheckCircle2 className="h-3 w-3" />
                          )}
                          <span>
                            {isResolving
                              ? t("timeline.resolving")
                              : th.is_resolved
                                ? t("timeline.unresolveThread")
                                : t("timeline.resolveThread")}
                          </span>
                        </Button>
                      )}
                    </div>
                  </div>

                  <div className="divide-y divide-border">
                    {(th.comments || []).map((c, ci) => (
                      <div key={ci} className="px-4 py-3">
                        <div className="mb-1.5 flex items-center justify-between gap-2 text-xs text-muted-foreground">
                          <span className="font-medium text-foreground">@{c.author}</span>
                          <div className="flex items-center gap-2">
                            <span>{formatShortTime(c.created_at)}</span>
                            {c.url && (
                              <a
                                href={c.url}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex items-center hover:text-foreground"
                                title={t("timeline.viewOnGithub")}
                              >
                                <ExternalLink className="h-3.5 w-3.5" />
                              </a>
                            )}
                          </div>
                        </div>
                        <div className="text-[13.5px] leading-relaxed">
                          <RichMarkdown content={c.body} />
                        </div>
                      </div>
                    ))}
                  </div>

                  {/* Direct Reply & AI Draft Reply Footer */}
                  {hasThreadId && (onReplyThread || onDraftThreadReply) && (
                    <div className="border-t border-border bg-rail/40 px-4 py-3">
                      {!isComposerOpen ? (
                        <div className="flex flex-wrap items-center gap-2">
                          {onReplyThread && (
                            <Button
                              type="button"
                              variant="outline"
                              size="xs"
                              onClick={() => setOpenComposerId(threadId)}
                            >
                              <Reply className="h-3 w-3" />
                              <span>{t("timeline.replyBtn")}</span>
                            </Button>
                          )}
                          {onDraftThreadReply && (
                            <Button
                              type="button"
                              variant="ghost"
                              size="xs"
                              disabled={isDrafting}
                              onClick={async () => {
                                setOpenComposerId(threadId);
                                const draft = await onDraftThreadReply(threadId);
                                if (draft) {
                                  setDraftsByThread((prev) => ({
                                    ...prev,
                                    [threadId]: draft,
                                  }));
                                  setDraftNoticeThreadId(threadId);
                                }
                              }}
                            >
                              <Sparkles className="h-3 w-3 text-[var(--ai-accent)]" />
                              <span>
                                {isDrafting
                                  ? t("timeline.drafting")
                                  : t("timeline.aiDraftBtn")}
                              </span>
                            </Button>
                          )}
                        </div>
                      ) : (
                        <div className="space-y-2.5">
                          <textarea
                            rows={3}
                            value={draftBody}
                            onChange={(e) =>
                              setDraftsByThread((prev) => ({
                                ...prev,
                                [threadId]: e.target.value,
                              }))
                            }
                            placeholder={t("timeline.replyPlaceholder")}
                            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-[13px] text-foreground placeholder:text-muted-foreground outline-none focus:border-[var(--border-strong)]"
                          />
                          {draftNoticeThreadId === threadId && (
                            <p className="text-xs text-muted-foreground">
                              {t("timeline.draftNotice")}
                            </p>
                          )}
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              {onDraftThreadReply && (
                                <Button
                                  type="button"
                                  variant="outline"
                                  size="xs"
                                  disabled={isDrafting || isSendingReply}
                                  onClick={async () => {
                                    const draft = await onDraftThreadReply(threadId);
                                    if (draft) {
                                      setDraftsByThread((prev) => ({
                                        ...prev,
                                        [threadId]: draft,
                                      }));
                                      setDraftNoticeThreadId(threadId);
                                    }
                                  }}
                                >
                                  <Sparkles className="h-3 w-3 text-[var(--ai-accent)]" />
                                  <span>
                                    {isDrafting
                                      ? t("timeline.drafting")
                                      : t("timeline.aiDraftBtn")}
                                  </span>
                                </Button>
                              )}
                            </div>

                            <div className="flex items-center gap-2">
                              <Button
                                type="button"
                                variant="ghost"
                                size="xs"
                                disabled={isSendingReply}
                                onClick={() => setOpenComposerId(null)}
                              >
                                {t("common.cancel")}
                              </Button>
                              {onReplyThread && (
                                <Button
                                  type="button"
                                  size="xs"
                                  disabled={!draftBody.trim() || isSendingReply}
                                  onClick={async () => {
                                    await onReplyThread(threadId, draftBody.trim());
                                    setDraftsByThread((prev) => ({
                                      ...prev,
                                      [threadId]: "",
                                    }));
                                    setDraftNoticeThreadId(null);
                                    setOpenComposerId(null);
                                  }}
                                >
                                  <Send className="h-3 w-3" />
                                  <span>
                                    {isSendingReply
                                      ? t("timeline.sendingReply")
                                      : t("timeline.sendReply", {
                                          login: viewerLogin || "self",
                                        })}
                                  </span>
                                </Button>
                              )}
                            </div>
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* Chronological Timeline Events (Commits, Reviews, Comments) */}
      {filter !== "threads" && (
        <section className="space-y-3">
          {filter === "all" && threads.length > 0 && (
            <h2 className="text-[14px] font-semibold text-foreground">
              {t("timeline.eventsHeading", { count: filteredEvents.length })}
            </h2>
          )}

          {filteredEvents.length === 0 ? (
            <div className="surface-card rounded-xl py-14 text-center text-sm text-muted-foreground">
              {t("timeline.empty", { number: prNumber })}
            </div>
          ) : (
            <div className="relative space-y-3 pl-6 before:absolute before:bottom-3 before:left-[11px] before:top-3 before:w-px before:bg-border">
              {filteredEvents.map((ev, idx) => {
                const evKind = getEventKind(ev);
                const key = ev.id || `${evKind}-${ev.sha || idx}`;

                if (evKind === "commit") {
                  return (
                    <div
                      key={key}
                      className="relative flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-card/60 px-4 py-3"
                    >
                      <span className="absolute -left-[22px] flex h-5 w-5 items-center justify-center rounded-full border border-border bg-background text-muted-foreground">
                        <GitCommitHorizontal className="h-3.5 w-3.5" />
                      </span>

                      <div className="flex min-w-0 flex-1 items-center gap-2.5 text-[13.5px]">
                        <span className="truncate font-medium text-foreground">
                          {ev.title || "(no commit message)"}
                        </span>
                        <span className="shrink-0 text-xs text-muted-foreground">
                          @{ev.author}
                        </span>
                      </div>

                      <div className="flex shrink-0 items-center gap-2.5 text-xs text-muted-foreground">
                        {ev.sha && (
                          <code className="rounded bg-secondary px-1.5 py-0.5 font-mono-code text-xs text-foreground">
                            {ev.sha}
                          </code>
                        )}
                        <span>{formatShortTime(ev.created_at)}</span>
                        {ev.url && (
                          <a
                            href={ev.url}
                            target="_blank"
                            rel="noreferrer"
                            className="hover:text-foreground"
                            title={t("timeline.viewCommit")}
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        )}
                      </div>
                    </div>
                  );
                }

                if (evKind === "review") {
                  const rm = reviewStateMeta(ev.state);
                  const ReviewIcon =
                    ev.state === "APPROVED"
                      ? ShieldCheck
                      : ev.state === "CHANGES_REQUESTED"
                        ? ShieldAlert
                        : CheckCircle2;
                  return (
                    <div key={key} className="surface-card relative rounded-xl p-4">
                      <span className="absolute -left-[22px] top-4 flex h-5 w-5 items-center justify-center rounded-full border border-border bg-background text-[var(--ai-accent)]">
                        <ReviewIcon className="h-3.5 w-3.5" />
                      </span>

                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-foreground">@{ev.author}</span>
                          <QuietBadge tone={rm.tone} dot>
                            {rm.label}
                          </QuietBadge>
                        </div>
                        <div className="flex items-center gap-2">
                          <span>{formatShortTime(ev.created_at)}</span>
                          {ev.url && (
                            <a
                              href={ev.url}
                              target="_blank"
                              rel="noreferrer"
                              className="hover:text-foreground"
                            >
                              <ExternalLink className="h-3.5 w-3.5" />
                            </a>
                          )}
                        </div>
                      </div>

                      <div className="mt-2.5 text-[13.5px] leading-relaxed">
                        {ev.body ? (
                          <RichMarkdown content={ev.body} />
                        ) : (
                          <span className="text-muted-foreground">
                            {reviewFallbackLabel(ev.state)}
                          </span>
                        )}
                      </div>
                    </div>
                  );
                }

                return (
                  <div key={key} className="surface-card relative rounded-xl p-4">
                    <span className="absolute -left-[22px] top-4 flex h-5 w-5 items-center justify-center rounded-full border border-border bg-background text-muted-foreground">
                      <MessageSquare className="h-3 w-3" />
                    </span>

                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                      <span className="font-semibold text-foreground">@{ev.author}</span>
                      <div className="flex items-center gap-2">
                        <span>{formatShortTime(ev.created_at)}</span>
                        {ev.url && (
                          <a
                            href={ev.url}
                            target="_blank"
                            rel="noreferrer"
                            className="hover:text-foreground"
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        )}
                      </div>
                    </div>

                    <div className="mt-2.5 text-[13.5px] leading-relaxed">
                      {ev.body ? (
                        <RichMarkdown content={ev.body} />
                      ) : ev.title ? (
                        <span className="text-foreground">{ev.title}</span>
                      ) : (
                        <span className="text-muted-foreground">
                          {t("timeline.emptyBody")}
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
