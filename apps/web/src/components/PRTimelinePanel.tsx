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
import { Avatar } from "@astryxdesign/core/Avatar";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { TextArea } from "@astryxdesign/core/TextArea";
import { useI18n } from "@/lib/i18n";
import type {
  PRReviewThread,
  PRTimelineData,
  PRTimelineEvent,
} from "@/lib/types";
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
  variant: "success" | "error" | "neutral" | "info";
} {
  const s = (state || "").toUpperCase();
  if (s === "APPROVED") return { label: "Approved", variant: "success" };
  if (s === "CHANGES_REQUESTED")
    return { label: "Changes Requested", variant: "error" };
  if (s === "DISMISSED") return { label: "Dismissed", variant: "neutral" };
  return { label: "Commented", variant: "info" };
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
  const [draftsByThread, setDraftsByThread] = useState<Record<string, string>>(
    {}
  );
  const [draftNoticeThreadId, setDraftNoticeThreadId] = useState<string | null>(
    null
  );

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
    <div className="mx-auto max-w-[1040px] space-y-6 px-6 py-5">
      {/* Filter Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <SegmentedControl
          label="Timeline Filter"
          size="sm"
          value={filter}
          onChange={(v) => setFilter(v as TimelineFilter)}
        >
          <SegmentedControlItem
            value="all"
            label={t("timeline.all", { count: events.length + threads.length })}
          />
          <SegmentedControlItem
            value="commits"
            label={t("timeline.commits", { count: commitsCount })}
          />
          <SegmentedControlItem
            value="reviews"
            label={t("timeline.reviews", { count: discussionCount })}
          />
          <SegmentedControlItem
            value="threads"
            label={
              unresolvedThreadCount > 0
                ? t("timeline.threadsUnresolved", {
                    count: threads.length,
                    unresolved: unresolvedThreadCount,
                  })
                : t("timeline.threads", { count: threads.length })
            }
          />
        </SegmentedControl>

        {unresolvedThreadCount > 0 && (
          <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
            <StatusDot variant="warning" label="Unresolved threads" />
            <span className="tabular-nums">
              {t("timeline.unresolvedBadge", { count: unresolvedThreadCount })}
            </span>
          </span>
        )}
      </div>

      {/* Inline Code Review Threads */}
      {showThreads && threads.length > 0 && (
        <section className="space-y-3">
          <div className="flex items-center gap-2">
            <MessageSquareCode className="h-4 w-4 text-[var(--ai-accent)]" />
            <Heading level={5} weight="semibold">
              {t("timeline.threadsHeading", { count: threads.length })}
            </Heading>
          </div>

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
                  className="overflow-hidden rounded-xl border border-border bg-card"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-rail/40 px-4 py-2.5">
                    <div className="flex min-w-0 items-center gap-2">
                      <FileCode2 className="h-4 w-4 shrink-0 text-muted-foreground" />
                      {onJumpToFile ? (
                        <button
                          type="button"
                          onClick={() => onJumpToFile(th.path)}
                          className="cursor-pointer truncate font-mono-code text-xs font-medium text-foreground hover:text-[var(--ai-accent)] hover:underline"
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
                      {th.is_outdated && (
                        <Badge variant="neutral" label="Outdated" />
                      )}
                    </div>

                    <div className="flex items-center gap-2">
                      <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                        <StatusDot
                          variant={th.is_resolved ? "success" : "warning"}
                          label={
                            th.is_resolved
                              ? t("timeline.resolved")
                              : t("timeline.unresolved")
                          }
                        />
                        <span>
                          {th.is_resolved
                            ? t("timeline.resolved")
                            : t("timeline.unresolved")}
                        </span>
                      </span>

                      {hasThreadId && onResolveThread && (
                        <Button
                          size="sm"
                          variant="secondary"
                          isLoading={isResolving}
                          icon={
                            th.is_resolved ? (
                              <RotateCcw className="h-3.5 w-3.5" />
                            ) : (
                              <CheckCircle2 className="h-3.5 w-3.5" />
                            )
                          }
                          label={
                            isResolving
                              ? t("timeline.resolving")
                              : th.is_resolved
                                ? t("timeline.unresolveThread")
                                : t("timeline.resolveThread")
                          }
                          onClick={() => {
                            void onResolveThread(threadId, !th.is_resolved);
                          }}
                        />
                      )}
                    </div>
                  </div>

                  <div className="divide-y divide-border/70">
                    {(th.comments || []).map((c, ci) => (
                      <div key={ci} className="px-4 py-3">
                        <div className="mb-1.5 flex items-center justify-between gap-2 text-xs text-muted-foreground">
                          <span className="inline-flex items-center gap-2">
                            <Avatar name={c.author} size={20} />
                            <span className="font-mono-code font-medium text-foreground">
                              @{c.author}
                            </span>
                          </span>
                          <div className="flex items-center gap-2">
                            <span className="font-mono-code tabular-nums">
                              {formatShortTime(c.created_at)}
                            </span>
                            {c.url && (
                              <Button
                                size="sm"
                                variant="ghost"
                                isIconOnly
                                href={c.url}
                                target="_blank"
                                rel="noreferrer"
                                label={t("timeline.viewOnGithub")}
                                icon={<ExternalLink className="h-3.5 w-3.5" />}
                              />
                            )}
                          </div>
                        </div>
                        <div className="pl-7 text-[13px] leading-relaxed">
                          <RichMarkdown content={c.body} />
                        </div>
                      </div>
                    ))}
                  </div>

                  {hasThreadId && (onReplyThread || onDraftThreadReply) && (
                    <div className="border-t border-border bg-rail/30 px-4 py-3">
                      {!isComposerOpen ? (
                        <div className="flex flex-wrap items-center gap-2">
                          {onReplyThread && (
                            <Button
                              size="sm"
                              variant="secondary"
                              icon={<Reply className="h-3.5 w-3.5" />}
                              label={t("timeline.replyBtn")}
                              onClick={() => setOpenComposerId(threadId)}
                            />
                          )}
                          {onDraftThreadReply && (
                            <Button
                              size="sm"
                              variant="ghost"
                              isLoading={isDrafting}
                              icon={
                                <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                              }
                              label={
                                isDrafting
                                  ? t("timeline.drafting")
                                  : t("timeline.aiDraftBtn")
                              }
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
                            />
                          )}
                        </div>
                      ) : (
                        <div className="space-y-2.5">
                          <TextArea
                            label={t("timeline.replyBtn")}
                            isLabelHidden
                            rows={3}
                            value={draftBody}
                            onChange={(val) =>
                              setDraftsByThread((prev) => ({
                                ...prev,
                                [threadId]: val,
                              }))
                            }
                            placeholder={t("timeline.replyPlaceholder")}
                            width="100%"
                          />
                          {draftNoticeThreadId === threadId && (
                            <p className="text-xs text-muted-foreground">
                              {t("timeline.draftNotice")}
                            </p>
                          )}
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div>
                              {onDraftThreadReply && (
                                <Button
                                  size="sm"
                                  variant="secondary"
                                  isLoading={isDrafting}
                                  isDisabled={isSendingReply}
                                  icon={
                                    <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                                  }
                                  label={
                                    isDrafting
                                      ? t("timeline.drafting")
                                      : t("timeline.aiDraftBtn")
                                  }
                                  onClick={async () => {
                                    const draft =
                                      await onDraftThreadReply(threadId);
                                    if (draft) {
                                      setDraftsByThread((prev) => ({
                                        ...prev,
                                        [threadId]: draft,
                                      }));
                                      setDraftNoticeThreadId(threadId);
                                    }
                                  }}
                                />
                              )}
                            </div>

                            <div className="flex items-center gap-2">
                              <Button
                                size="sm"
                                variant="ghost"
                                isDisabled={isSendingReply}
                                label={t("common.cancel")}
                                onClick={() => setOpenComposerId(null)}
                              />
                              {onReplyThread && (
                                <Button
                                  size="sm"
                                  variant="primary"
                                  isLoading={isSendingReply}
                                  isDisabled={!draftBody.trim()}
                                  icon={<Send className="h-3.5 w-3.5" />}
                                  label={
                                    isSendingReply
                                      ? t("timeline.sendingReply")
                                      : t("timeline.sendReply", {
                                          login: viewerLogin || "self",
                                        })
                                  }
                                  onClick={async () => {
                                    await onReplyThread(
                                      threadId,
                                      draftBody.trim()
                                    );
                                    setDraftsByThread((prev) => ({
                                      ...prev,
                                      [threadId]: "",
                                    }));
                                    setDraftNoticeThreadId(null);
                                    setOpenComposerId(null);
                                  }}
                                />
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

      {/* Chronological Timeline Events */}
      {filter !== "threads" && (
        <section className="space-y-3">
          {filter === "all" && threads.length > 0 && (
            <Heading level={5} weight="semibold">
              {t("timeline.eventsHeading", { count: filteredEvents.length })}
            </Heading>
          )}

          {filteredEvents.length === 0 ? (
            <EmptyState
              title={t("timeline.empty", { number: prNumber })}
              isCompact
            />
          ) : (
            <div className="relative space-y-2.5 pl-6 before:absolute before:bottom-3 before:left-[11px] before:top-3 before:w-px before:bg-border">
              {filteredEvents.map((ev, idx) => {
                const evKind = getEventKind(ev);
                const key = ev.id || `${evKind}-${ev.sha || idx}`;

                if (evKind === "commit") {
                  return (
                    <div
                      key={key}
                      className="relative flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border/80 bg-card/50 px-4 py-2.5"
                    >
                      <span className="absolute -left-[22px] flex h-5 w-5 items-center justify-center rounded-full border border-border bg-background text-muted-foreground">
                        <GitCommitHorizontal className="h-3.5 w-3.5" />
                      </span>

                      <div className="flex min-w-0 flex-1 items-center gap-2.5 text-[13px]">
                        <span className="truncate font-medium text-foreground">
                          {ev.title || "(no commit message)"}
                        </span>
                        <span className="shrink-0 font-mono-code text-xs text-muted-foreground">
                          @{ev.author}
                        </span>
                      </div>

                      <div className="flex shrink-0 items-center gap-2.5 text-xs text-muted-foreground">
                        {ev.sha && (
                          <code className="rounded bg-secondary px-1.5 py-0.5 font-mono-code text-xs text-foreground">
                            {ev.sha}
                          </code>
                        )}
                        <span className="font-mono-code tabular-nums">
                          {formatShortTime(ev.created_at)}
                        </span>
                        {ev.url && (
                          <Button
                            size="sm"
                            variant="ghost"
                            isIconOnly
                            href={ev.url}
                            target="_blank"
                            rel="noreferrer"
                            label={t("timeline.viewCommit")}
                            icon={<ExternalLink className="h-3.5 w-3.5" />}
                          />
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
                    <div
                      key={key}
                      className="relative rounded-xl border border-border bg-card p-4"
                    >
                      <span className="absolute -left-[22px] top-4 flex h-5 w-5 items-center justify-center rounded-full border border-border bg-background text-[var(--ai-accent)]">
                        <ReviewIcon className="h-3.5 w-3.5" />
                      </span>

                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                        <div className="flex items-center gap-2">
                          <Avatar name={ev.author} size={20} />
                          <span className="font-mono-code font-semibold text-foreground">
                            @{ev.author}
                          </span>
                          <Badge variant={rm.variant} label={rm.label} />
                        </div>
                        <div className="flex items-center gap-2">
                          <span className="font-mono-code tabular-nums">
                            {formatShortTime(ev.created_at)}
                          </span>
                          {ev.url && (
                            <Button
                              size="sm"
                              variant="ghost"
                              isIconOnly
                              href={ev.url}
                              target="_blank"
                              rel="noreferrer"
                              label={t("timeline.viewOnGithub")}
                              icon={<ExternalLink className="h-3.5 w-3.5" />}
                            />
                          )}
                        </div>
                      </div>

                      <div className="mt-2.5 pl-7 text-[13px] leading-relaxed">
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
                  <div
                    key={key}
                    className="relative rounded-xl border border-border bg-card p-4"
                  >
                    <span className="absolute -left-[22px] top-4 flex h-5 w-5 items-center justify-center rounded-full border border-border bg-background text-muted-foreground">
                      <MessageSquare className="h-3 w-3" />
                    </span>

                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                      <div className="flex items-center gap-2">
                        <Avatar name={ev.author} size={20} />
                        <span className="font-mono-code font-semibold text-foreground">
                          @{ev.author}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono-code tabular-nums">
                          {formatShortTime(ev.created_at)}
                        </span>
                        {ev.url && (
                          <Button
                            size="sm"
                            variant="ghost"
                            isIconOnly
                            href={ev.url}
                            target="_blank"
                            rel="noreferrer"
                            label={t("timeline.viewOnGithub")}
                            icon={<ExternalLink className="h-3.5 w-3.5" />}
                          />
                        )}
                      </div>
                    </div>

                    <div className="mt-2.5 pl-7 text-[13px] leading-relaxed">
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
