"use client";

import { useQuery } from "@tanstack/react-query";
import {
  ArrowUpRight,
  Check,
  CheckCircle2,
  Compass,
  ExternalLink,
  FileCode2,
  GitBranch,
  GitMerge,
  Layers,
  Play,
  ShieldCheck,
  Sparkles,
  XCircle,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { Section } from "@astryxdesign/core/Section";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { api } from "@/lib/api";
import {
  ciTone,
  formatPrNumber,
  getStageMeta,
  getVerdictMeta,
} from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import type { PullRequestItem, UserProfile } from "@/lib/types";

interface InboxInspectorPanelProps {
  pr: PullRequestItem | null;
  user?: UserProfile;
  busyAction: string | null;
  onOpenDeepReview: (prId: string, focusFile?: string) => void;
  onQuickStartReview: (prId: string) => void;
  onApprovePr: (prId: string) => void;
  onMergePr: (prId: string, method: "squash" | "merge" | "rebase") => void;
}

function toneToDot(
  tone: string
): "success" | "warning" | "error" | "accent" | "neutral" {
  if (tone === "emerald") return "success";
  if (tone === "scarlet" || tone === "rose") return "error";
  if (tone === "amber") return "warning";
  if (tone === "cobalt" || tone === "info") return "accent";
  return "neutral";
}

function sevBadgeVariant(
  sev: string
): "error" | "warning" | "info" | "neutral" {
  if (sev === "P0") return "error";
  if (sev === "P1") return "warning";
  if (sev === "P2") return "info";
  return "neutral";
}

const CJK_RE = /[\u4e00-\u9fff]/;

export function InboxInspectorPanel({
  pr,
  busyAction,
  onOpenDeepReview,
  onQuickStartReview,
  onApprovePr,
  onMergePr,
}: InboxInspectorPanelProps) {
  const { locale, t } = useI18n();

  const detailQuery = useQuery({
    queryKey: ["inbox-preview", pr?.id, locale],
    queryFn: () => api.getPullRequest(pr!.id, null),
    enabled: Boolean(pr?.id),
    staleTime: 15_000,
  });

  if (!pr) {
    return (
      <div className="flex h-full items-center justify-center p-8">
        <EmptyState
          title={t("v3.nav.inbox")}
          description={t("v3.inbox.inspectorEmpty")}
          isCompact
        />
      </div>
    );
  }

  const richPr = detailQuery.data?.pr || pr;
  const review = detailQuery.data?.active_review || null;
  const digest = review?.pr_digest || richPr.pr_digest || null;
  const findings = (review?.findings || []).filter(
    (f) =>
      f.resolution_status !== "FALSE_POSITIVE" &&
      f.resolution_status !== "ADDRESSED"
  );
  const gates = richPr.merge_gate_checks || [];
  const passedGates = gates.filter((g) => g.passed).length;
  const sm = getStageMeta(richPr.review_stage, locale);
  const verdict = review ? getVerdictMeta(review.merge_verdict, locale) : null;
  const ct = ciTone(richPr.ci_status);
  const isReviewBusy = busyAction === `review-pr-${richPr.id}`;
  const isApproving = busyAction === `approve-pr-${richPr.id}`;
  const isMerging = busyAction === `merge-pr-${richPr.id}`;
  const isReviewed = richPr.runs_count > 0 || Boolean(review);
  const approval = richPr.approval_summary;
  const isLoadingDetail = detailQuery.isLoading && !detailQuery.data;

  // Detect digest language mismatch vs UI locale so bilingual context feels deliberate
  const digestHasCjk = Boolean(digest?.intent && CJK_RE.test(digest.intent));
  const digestLangTag =
    digest?.intent &&
    ((locale === "en-US" && digestHasCjk) ||
      (locale === "zh-CN" && !digestHasCjk))
      ? t("v31.inbox.digestLang", { lang: digestHasCjk ? "ZH" : "EN" })
      : null;

  // Single non-contradictory exception signal (never stack Conflict + Ready together)
  const singleSignal: { variant: "error" | "info" | "neutral"; label: string } | null =
    richPr.state === "open"
      ? richPr.has_conflict
        ? { variant: "error", label: t("prs.filterConflict") }
        : richPr.draft
          ? { variant: "neutral", label: "Draft" }
          : richPr.has_unpublished_review_draft
            ? { variant: "info", label: t("prs.draftPendingSubmit") }
            : null
      : null;

  return (
    <div className="flex h-full min-h-0 flex-col bg-background">
      {/* Sticky Top Action Bar */}
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border/80 px-5 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <StatusDot
            variant={toneToDot(verdict ? verdict.tone : sm.tone)}
            label={sm.label}
          />
          <Text type="code" size="xsm" color="secondary" hasTabularNumbers>
            {formatPrNumber(richPr)}
          </Text>
          <span className="truncate text-xs text-muted-foreground">
            {verdict ? verdict.label : sm.label}
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {richPr.html_url && (
            <Button
              size="sm"
              variant="ghost"
              isIconOnly
              href={richPr.html_url}
              target="_blank"
              rel="noreferrer"
              label={t("prs.openOnGithub")}
              tooltip={t("prs.openOnGithub")}
              icon={<ExternalLink className="h-3.5 w-3.5" />}
            />
          )}
          <Button
            size="sm"
            variant="primary"
            label={t("v3.inbox.openStudio")}
            icon={<ArrowUpRight className="h-3.5 w-3.5" />}
            tooltip={`${t("v3.inbox.openStudio")} (Enter)`}
            onClick={() => onOpenDeepReview(richPr.id)}
          />
        </div>
      </div>

      {/* Scrollable Hairline-Divided Sections (Zero Nested Cards) */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        {/* Section 1: Title, Metadata & Cohesive Triage Action Strip */}
        <Section variant="transparent" dividers={["bottom"]} padding={5}>
          <div className="space-y-3">
            <Heading level={4} weight="semibold">
              {richPr.title}
            </Heading>

            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 font-mono-code text-[11.5px] text-muted-foreground">
              <span>{richPr.repository_full_name}</span>
              <span className="opacity-40">·</span>
              <span>@{richPr.author_login}</span>
              <span className="opacity-40">·</span>
              <span className="inline-flex min-w-0 items-center gap-1">
                <GitBranch className="h-3 w-3 shrink-0 opacity-70" />
                <span className="max-w-[180px] truncate">
                  {richPr.head_branch} → {richPr.base_branch}
                </span>
              </span>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
              <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
                <span className="inline-flex items-center gap-1.5 font-mono-code">
                  <StatusDot
                    variant={toneToDot(ct)}
                    label={`CI ${richPr.ci_status}`}
                  />
                  <span>CI {richPr.ci_status}</span>
                </span>
                <span className="font-mono-code tabular-nums">
                  <span className="text-[var(--tone-emerald-fg)]">
                    +{richPr.additions}
                  </span>{" "}
                  <span className="text-[var(--tone-rose-fg)]">
                    -{richPr.deletions}
                  </span>
                </span>
                {singleSignal && (
                  <Badge
                    variant={singleSignal.variant}
                    label={singleSignal.label}
                  />
                )}
              </div>

              {richPr.state === "open" && (
                <div className="flex shrink-0 items-center gap-1.5">
                  {!isReviewed && (
                    <Button
                      size="sm"
                      variant="secondary"
                      label={t("prs.startReview")}
                      icon={<Play className="h-3.5 w-3.5" />}
                      isLoading={isReviewBusy}
                      isDisabled={richPr.draft || !richPr.can_start_review}
                      onClick={() => onQuickStartReview(richPr.id)}
                    />
                  )}
                  {approval?.viewer_can_approve &&
                    !approval.viewer_has_approved && (
                      <Button
                        size="sm"
                        variant="secondary"
                        label="Approve"
                        icon={
                          <ShieldCheck className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                        }
                        isLoading={isApproving}
                        onClick={() => onApprovePr(richPr.id)}
                      />
                    )}
                  {richPr.can_merge && (
                    <Button
                      size="sm"
                      variant="primary"
                      label={t("studio.mergePrBtn")}
                      icon={<GitMerge className="h-3.5 w-3.5" />}
                      isLoading={isMerging}
                      onClick={() =>
                        onMergePr(
                          richPr.id,
                          approval?.allowed_merge_methods?.[0] || "squash"
                        )
                      }
                    />
                  )}
                </div>
              )}
            </div>
          </div>
        </Section>

        {/* Loading Skeleton during initial PR detail fetch */}
        {isLoadingDetail ? (
          <Section variant="transparent" padding={5}>
            <div className="space-y-4">
              <div className="space-y-2">
                <Skeleton width={110} height={14} index={0} />
                <Skeleton width="100%" height={16} index={1} />
                <Skeleton width="85%" height={16} index={2} />
              </div>
              <div className="space-y-2 pt-2">
                <Skeleton width={96} height={14} index={3} />
                <Skeleton width="100%" height={36} index={4} />
                <Skeleton width="100%" height={36} index={5} />
              </div>
            </div>
          </Section>
        ) : (
          <>
            {/* Section 2: AI Semantic Digest */}
            {digest &&
              digest.status === "COMPLETED" &&
              (digest.intent || digest.changes?.length) && (
                <Section variant="transparent" dividers={["bottom"]} padding={5}>
                  <div className="space-y-3">
                    <div className="flex items-center justify-between gap-2 text-xs font-medium text-muted-foreground">
                      <span className="inline-flex items-center gap-1.5">
                        <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                        <span>{t("digest.title")}</span>
                      </span>
                      {digestLangTag && (
                        <Badge variant="neutral" label={digestLangTag} />
                      )}
                    </div>

                    {digest.intent && (
                      <div className="flex items-start gap-2 text-[13px] leading-relaxed text-foreground">
                        <Compass className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                        <span>{digest.intent}</span>
                      </div>
                    )}

                    {digest.changes && digest.changes.length > 0 && (
                      <ul className="space-y-2 pt-0.5">
                        {digest.changes.slice(0, 4).map((ch, idx) => (
                          <li key={`${ch.area}-${idx}`} className="space-y-1 text-xs">
                            <div className="flex items-start gap-2">
                              <Layers className="mt-0.5 h-3 w-3 shrink-0 text-muted-foreground" />
                              <span className="leading-relaxed text-muted-foreground">
                                <strong className="font-mono-code font-medium text-foreground">
                                  {ch.area}
                                </strong>{" "}
                                {ch.summary}
                              </span>
                            </div>
                            {ch.files && ch.files.length > 0 && (
                              <div className="flex flex-wrap gap-1.5 pl-5">
                                {ch.files.slice(0, 3).map((fp) => (
                                  <button
                                    key={fp}
                                    type="button"
                                    onClick={() => onOpenDeepReview(richPr.id, fp)}
                                    className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 font-mono-code text-[11px] text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                                  >
                                    <FileCode2 className="h-3 w-3" />
                                    <span>{fp.split("/").pop() || fp}</span>
                                  </button>
                                ))}
                              </div>
                            )}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </Section>
              )}

            {/* Section 3: Top Open Findings */}
            {isReviewed && (
              <Section variant="transparent" dividers={["bottom"]} padding={5}>
                <div className="space-y-2.5">
                  <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
                    <span>
                      {t("v3.inbox.topFindings", { count: findings.length })}
                    </span>
                    {findings.length > 0 && (
                      <button
                        type="button"
                        onClick={() => onOpenDeepReview(richPr.id)}
                        className="cursor-pointer text-[11.5px] font-medium text-[var(--ai-accent)] hover:underline"
                      >
                        {t("v3.inbox.openStudio")} →
                      </button>
                    )}
                  </div>

                  {findings.length === 0 ? (
                    <div className="flex items-center gap-2 text-xs text-muted-foreground">
                      <CheckCircle2 className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                      <span>{t("v3.inbox.noFindingsClean")}</span>
                    </div>
                  ) : (
                    <div className="divide-y divide-border/60">
                      {findings.slice(0, 6).map((f) => (
                        <button
                          key={f.id}
                          type="button"
                          onClick={() =>
                            onOpenDeepReview(richPr.id, f.file_path || undefined)
                          }
                          className="flex w-full cursor-pointer items-start gap-2.5 py-2.5 text-left transition-colors hover:bg-accent/40"
                        >
                          <Badge
                            variant={sevBadgeVariant(f.severity)}
                            label={f.severity}
                          />
                          <div className="min-w-0 flex-1">
                            <div className="truncate text-xs font-medium text-foreground">
                              {f.title}
                            </div>
                            {f.file_path && (
                              <div className="mt-0.5 truncate font-mono-code text-[11px] tabular-nums text-muted-foreground">
                                {f.file_path}
                                {f.line_start ? `:L${f.line_start}` : ""}
                              </div>
                            )}
                          </div>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </Section>
            )}

            {/* Section 4: Merge Gate Checklist */}
            {gates.length > 0 && (
              <Section variant="transparent" padding={5}>
                <div className="space-y-2.5">
                  <div className="text-xs font-medium tabular-nums text-muted-foreground">
                    {t("v3.inbox.mergeGates", {
                      passed: passedGates,
                      total: gates.length,
                    })}
                  </div>
                  <div className="space-y-1.5">
                    {gates.map((g) => (
                      <div
                        key={g.key}
                        className="flex items-start gap-2 text-xs text-muted-foreground"
                      >
                        {g.passed ? (
                          <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--tone-emerald-fg)]" />
                        ) : (
                          <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--tone-rose-fg)]" />
                        )}
                        <div className="min-w-0">
                          <span className="font-medium text-foreground">
                            {g.label}
                          </span>
                          <span className="ml-1.5 opacity-80">{g.detail}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </Section>
            )}
          </>
        )}
      </div>
    </div>
  );
}
