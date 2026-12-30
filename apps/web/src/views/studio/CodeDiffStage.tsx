"use client";

import { useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Columns2,
  Eye,
  Globe,
  MessageSquarePlus,
  Play,
  RefreshCw,
  Rows3,
  Send,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CodeDiff, type CodeDiffLineRef } from "@astryxdesign/core/CodeDiff";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { Section } from "@astryxdesign/core/Section";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import {
  FindingCard,
  type FilePatchSection,
} from "@/components/DiffReviewPanel";
import { PRSemanticDigestCard } from "@/components/PRSemanticDigestCard";
import { RichMarkdown } from "@/components/ui/rich-markdown";
import { getForgeDisplayName, getVerdictMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import type {
  FindingResolutionStatus,
  PRSemanticDigest,
  PullRequestItem,
  ReviewFindingItem,
  ReviewRunDetail,
  UserProfile,
} from "@/lib/types";

interface CodeDiffStageProps {
  pr: PullRequestItem;
  detail: ReviewRunDetail | null;
  digest: PRSemanticDigest | null;
  user?: UserProfile;
  sections: FilePatchSection[];
  findings: ReviewFindingItem[];
  selectedIds: string[];
  focusedFindingId: string | null;
  viewedFiles: Record<string, boolean>;
  onToggleViewedFile: (filePath: string) => void;
  busyAction: string | null;
  canMarkFalsePositive: boolean;
  isRefreshingDigest: boolean;
  onRefreshDigest: () => void;
  onStartOrReReview: () => void;
  onCancelReview?: (runId: string) => void;
  onOpenCopilot: () => void;
  onOpenChecksLens: () => void;
  onJumpToFile: (filePath: string) => void;
  onToggleSelectFinding: (id: string) => void;
  onSelectFindingBatch: (ids: string[]) => void;
  onPublishSelected: (event: "COMMENT" | "REQUEST_CHANGES") => void;
  onResolveFinding: (
    findingId: string,
    status: FindingResolutionStatus,
    note?: string
  ) => void;
  onEditFinding: (
    findingId: string,
    payload: {
      title: string;
      body_markdown: string;
      suggested_code: string;
      severity: "P0" | "P1" | "P2";
    }
  ) => Promise<void>;
  onCreateManualFinding: (payload: {
    file_path: string;
    line_start: number;
    line_end?: number;
    severity: "P0" | "P1" | "P2";
    title: string;
    body_markdown: string;
    suggested_code?: string;
  }) => Promise<void>;
}

function verdictDotVariant(tone: string): "success" | "warning" | "error" | "accent" | "neutral" {
  if (tone === "emerald") return "success";
  if (tone === "scarlet" || tone === "rose") return "error";
  if (tone === "amber") return "warning";
  if (tone === "cobalt" || tone === "info") return "accent";
  return "neutral";
}

export function CodeDiffStage({
  pr,
  detail,
  digest,
  user,
  sections,
  findings,
  selectedIds,
  focusedFindingId,
  viewedFiles,
  onToggleViewedFile,
  busyAction,
  canMarkFalsePositive,
  isRefreshingDigest,
  onRefreshDigest,
  onStartOrReReview,
  onCancelReview,
  onOpenCopilot,
  onOpenChecksLens,
  onJumpToFile,
  onToggleSelectFinding,
  onSelectFindingBatch,
  onPublishSelected,
  onResolveFinding,
  onEditFinding,
  onCreateManualFinding,
}: CodeDiffStageProps) {
  const { locale, t } = useI18n();
  const isRunActive = detail ? detail.status === "QUEUED" || detail.status === "RUNNING" : false;
  const isRunFailed = detail ? detail.status === "FAILED" : false;
  const isRunCancelled = detail ? detail.status === "CANCELLED" : false;
  const isReviewBusy = busyAction === `review-pr-${pr.id}`;
  const isCancelling = detail ? busyAction === `cancel-review-${detail.id}` : false;
  const isPublishing = busyAction === "publish";
  const readOnlyPreview = !detail;

  // Smart default: stay compact once reviewed diff is ready so reviewer lands directly on code;
  // auto-expand when unreviewed or running/failed until user explicitly toggles.
  const [briefUserState, setBriefUserState] = useState<boolean | null>(null);
  const briefExpanded =
    briefUserState !== null
      ? briefUserState
      : !detail || isRunActive || isRunFailed || sections.length === 0;
  const toggleBrief = () => setBriefUserState(!briefExpanded);
  const [diffMode, setDiffMode] = useState<"unified" | "split">("unified");
  const [composerAnchor, setComposerAnchor] = useState<{
    filePath: string;
    lineNumber: number;
  } | null>(null);
  const [manualTitle, setManualTitle] = useState("");
  const [manualBody, setManualBody] = useState("");
  const [manualSeverity, setManualSeverity] = useState<"P0" | "P1" | "P2">("P1");
  const [submittingManual, setSubmittingManual] = useState(false);

  const verdict = detail ? getVerdictMeta(detail.merge_verdict, locale) : null;
  const summaryPublished = Boolean(
    detail &&
      (detail.published_at || detail.findings.some((f) => f.status === "PUBLISHED"))
  );
  const publishedByLogin =
    detail?.published_by_login ||
    detail?.findings.find((f) => f.published_by_login)?.published_by_login ||
    null;

  const findingsByFile = new Map<string, ReviewFindingItem[]>();
  const prLevelFindings: ReviewFindingItem[] = [];
  for (const f of findings) {
    if (f.file_path) {
      const arr = findingsByFile.get(f.file_path) || [];
      arr.push(f);
      findingsByFile.set(f.file_path, arr);
    } else {
      prLevelFindings.push(f);
    }
  }

  const pendingIds = findings
    .filter((f) => f.status === "PENDING" && f.resolution_status !== "FALSE_POSITIVE")
    .map((f) => f.id);

  const publishLang =
    detail && (detail.review_language_used || detail.repo_review_language) === "zh"
      ? t("studio.publishLangZh")
      : t("studio.publishLangEn");

  const handleSubmitManual = async () => {
    if (!composerAnchor || !manualTitle.trim()) return;
    setSubmittingManual(true);
    try {
      await onCreateManualFinding({
        file_path: composerAnchor.filePath,
        line_start: composerAnchor.lineNumber,
        severity: manualSeverity,
        title: manualTitle.trim(),
        body_markdown: manualBody.trim() || manualTitle.trim(),
      });
      setManualTitle("");
      setManualBody("");
      setComposerAnchor(null);
    } finally {
      setSubmittingManual(false);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col overflow-y-auto bg-background">
      {/* ── Collapsible AI Brief & Verdict Strip (Full-bleed hairline, zero nested card box) ── */}
      <div className="border-b border-border/80 bg-rail/25">
        <div className="flex flex-wrap items-center justify-between gap-3 px-6 py-2.5">
          <button
            type="button"
            onClick={toggleBrief}
            className="flex min-w-0 flex-1 cursor-pointer items-center gap-2.5 text-left"
          >
            {briefExpanded ? (
              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            )}
            <Sparkles className="h-3.5 w-3.5 shrink-0 text-[var(--ai-accent)]" />
            {verdict ? (
              <span className="inline-flex shrink-0 items-center gap-1.5 text-xs font-semibold text-foreground">
                <StatusDot
                  variant={verdictDotVariant(verdict.tone)}
                  label={verdict.label}
                />
                <span>{verdict.label}</span>
              </span>
            ) : (
              <span className="shrink-0 text-xs font-semibold text-foreground">
                {t("studio.pendingReview")}
              </span>
            )}
            {digest?.intent && (
              <span className="min-w-0 truncate text-xs text-muted-foreground">
                — {digest.intent}
              </span>
            )}
          </button>

          <div className="flex shrink-0 items-center gap-2">
            {detail && !isRunActive && !isRunFailed && !isRunCancelled && pr.state === "open" && !summaryPublished && (
              <Button
                size="sm"
                variant="primary"
                label={
                  isPublishing
                    ? t("studio.publishing")
                    : t("studio.publishBtn", { login: user?.github_login || "me" })
                }
                icon={<Send className="h-3.5 w-3.5" />}
                isLoading={isPublishing}
                onClick={() => onPublishSelected("COMMENT")}
              />
            )}
            {summaryPublished && publishedByLogin && (
              <Badge
                variant="success"
                label={t("studio.submittedForgeBadge", {
                  login: publishedByLogin,
                  forge: getForgeDisplayName(pr),
                })}
              />
            )}
            <Button
              size="sm"
              variant="ghost"
              label={
                briefExpanded
                  ? t("v3.studio.briefCollapse")
                  : t("v3.studio.briefExpand")
              }
              onClick={toggleBrief}
            />
          </div>
        </div>

        {/* Expanded In-Place Brief & Chief Summary */}
        {briefExpanded && (
          <div className="border-t border-border/60 bg-background px-6 py-5">
            <div className="mx-auto max-w-[1040px] space-y-5">
              {isRunActive && detail && (
                <Banner
                  status="info"
                  title={t("studio.runningMessage")}
                  description={
                    detail.traces.length > 0
                      ? t("studio.currentProgress", {
                          title: detail.traces[detail.traces.length - 1]?.title || "",
                        })
                      : undefined
                  }
                  endContent={
                    <div className="flex items-center gap-2">
                      <Button
                        size="sm"
                        variant="secondary"
                        label={t("studio.viewLiveTrace")}
                        onClick={onOpenCopilot}
                      />
                      {onCancelReview && (
                        <Button
                          size="sm"
                          variant="destructive"
                          label={isCancelling ? t("studio.cancelling") : t("studio.cancelReview")}
                          icon={<Square className="h-3 w-3 fill-current" />}
                          isLoading={isCancelling}
                          onClick={() => onCancelReview(detail.id)}
                        />
                      )}
                    </div>
                  }
                />
              )}

              {isRunFailed && detail && (
                <Banner
                  status="error"
                  title={t("studio.runFailedTitle")}
                  description={detail.error_message || undefined}
                  endContent={
                    <Button
                      size="sm"
                      variant="secondary"
                      label={t("studio.retryReview")}
                      icon={<RefreshCw className="h-3.5 w-3.5" />}
                      isDisabled={isReviewBusy || pr.draft}
                      onClick={onStartOrReReview}
                    />
                  }
                />
              )}

              {isRunCancelled && detail && (
                <Banner
                  status="warning"
                  title={t("studio.cancelledTitle")}
                  description={detail.error_message || t("studio.cancelledDesc")}
                  endContent={
                    pr.state === "open" ? (
                      <Button
                        size="sm"
                        variant="secondary"
                        label={t("studio.retryReview")}
                        icon={<RefreshCw className="h-3.5 w-3.5" />}
                        isDisabled={isReviewBusy || pr.draft}
                        onClick={onStartOrReReview}
                      />
                    ) : undefined
                  }
                />
              )}

              {!detail && pr.state === "open" && (
                <Banner
                  status="info"
                  title={t("studio.pendingReview")}
                  description={t("studio.startReviewTip")}
                  endContent={
                    <Button
                      size="sm"
                      variant="primary"
                      label={t("studio.startAiReview")}
                      icon={<Play className="h-3.5 w-3.5" />}
                      isLoading={isReviewBusy}
                      isDisabled={pr.draft || !pr.can_start_review}
                      onClick={onStartOrReReview}
                    />
                  }
                />
              )}

              {pr.has_conflict && pr.state === "open" && (
                <Banner
                  status="error"
                  title={t("studio.mergeConflict")}
                  description={t("studio.conflictBannerPrefix", { branch: pr.base_branch })}
                  endContent={
                    <Button
                      size="sm"
                      variant="secondary"
                      label={t("studio.viewConflictPatch")}
                      onClick={onOpenChecksLens}
                    />
                  }
                />
              )}

              <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
                <div className="space-y-4 lg:col-span-6">
                  <PRSemanticDigestCard
                    digest={digest}
                    isRefreshing={isRefreshingDigest}
                    onRefresh={onRefreshDigest}
                    onJumpToFile={onJumpToFile}
                  />
                  {(pr.body || detail?.pr_body) && (
                    <Section variant="transparent" dividers={["top"]} padding={3}>
                      <div className="mb-2 flex items-center justify-between">
                        <Heading level={5} weight="semibold">
                          {t("studio.authorPrDesc")}
                        </Heading>
                        <Text type="code" size="xsm" color="secondary">
                          @{pr.author_login}
                        </Text>
                      </div>
                      <div className="text-sm leading-relaxed">
                        <RichMarkdown content={pr.body || detail?.pr_body || ""} />
                      </div>
                    </Section>
                  )}
                </div>

                {detail?.summary_markdown && (
                  <div className="lg:col-span-6">
                    <Section variant="muted" padding={4}>
                      <div className="mb-2.5 border-b border-border/60 pb-2">
                        <Heading level={5} weight="semibold">
                          {t("studio.summaryTitle")}
                        </Heading>
                      </div>
                      <div className="text-sm leading-relaxed">
                        <RichMarkdown content={detail.summary_markdown} />
                      </div>
                    </Section>
                  </div>
                )}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* ── Sticky Diff Toolbar ── */}
      <div className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-3 border-b border-border/80 bg-background/95 px-6 py-2 backdrop-blur-xs">
        <div className="flex flex-wrap items-center gap-3">
          {!readOnlyPreview && pendingIds.length > 0 && (
            <Button
              variant="ghost"
              size="sm"
              label={
                selectedIds.length === pendingIds.length
                  ? t("diff.deselectAll")
                  : t("diff.selectAllInline", { count: pendingIds.length })
              }
              onClick={() =>
                onSelectFindingBatch(
                  selectedIds.length === pendingIds.length ? [] : pendingIds
                )
              }
            />
          )}
          <Text type="supporting" color="secondary" size="xsm">
            {t("diff.clickLineHint")}
          </Text>
        </div>

        <div className="flex items-center gap-2.5">
          {detail && (
            <span className="hidden items-center gap-1 font-mono-code text-[11px] text-muted-foreground sm:inline-flex">
              <Globe className="h-3 w-3" />
              <span>{publishLang}</span>
            </span>
          )}
          <SegmentedControl
            label="Diff View Mode"
            value={diffMode}
            onChange={(val) => setDiffMode(val as "split" | "unified")}
            size="sm"
          >
            <SegmentedControlItem
              value="unified"
              label={t("diff.modeUnified")}
              icon={<Rows3 className="h-3.5 w-3.5" />}
            />
            <SegmentedControlItem
              value="split"
              label={t("diff.modeSplit")}
              icon={<Columns2 className="h-3.5 w-3.5" />}
            />
          </SegmentedControl>
        </div>
      </div>

      {/* ── PR-Level Findings (no file anchor) ── */}
      {!readOnlyPreview && prLevelFindings.length > 0 && (
        <div className="space-y-3 border-b border-border/70 bg-rail/25 px-6 py-4">
          <Text type="label" display="block">
            {t("diff.prLevelFindings", { count: prLevelFindings.length })}
          </Text>
          {prLevelFindings.map((f) => (
            <FindingCard
              key={f.id}
              finding={f}
              selected={selectedIds.includes(f.id)}
              focused={focusedFindingId === f.id}
              canMarkFalsePositive={canMarkFalsePositive}
              onToggleSelect={() => onToggleSelectFinding(f.id)}
              onResolveFinding={onResolveFinding}
              onEditFinding={onEditFinding}
            />
          ))}
        </div>
      )}

      {/* ── Native Astryx CodeDiff Stream ── */}
      {sections.length === 0 ? (
        <div className="flex flex-1 items-center justify-center p-12">
          <EmptyState title={t("diff.empty")} />
        </div>
      ) : (
        <div className="space-y-5 p-6 pb-28">
          {sections.map((sec) => {
            const fileFindings = findingsByFile.get(sec.filePath) || [];
            const patch = sec.hunks[0] || "";
            const findingsByLine = new Map<number, ReviewFindingItem[]>();
            const fileTopFindings: ReviewFindingItem[] = [];

            for (const f of fileFindings) {
              if (f.line_start && f.line_start > 0) {
                const arr = findingsByLine.get(f.line_start) || [];
                arr.push(f);
                findingsByLine.set(f.line_start, arr);
              } else {
                fileTopFindings.push(f);
              }
            }

            const renderLineAnnotation = (ref: CodeDiffLineRef) => {
              const lineFindings =
                ref.side === "new" ? findingsByLine.get(ref.lineNumber) || [] : [];
              const isComposerHere =
                ref.side === "new" &&
                composerAnchor?.filePath === sec.filePath &&
                composerAnchor?.lineNumber === ref.lineNumber;

              if (lineFindings.length === 0 && !isComposerHere) return null;

              return (
                <div className="space-y-3 bg-shell/60 px-4 py-3">
                  {lineFindings.map((f) => (
                    <FindingCard
                      key={f.id}
                      finding={f}
                      compact
                      selected={selectedIds.includes(f.id)}
                      focused={focusedFindingId === f.id}
                      canMarkFalsePositive={canMarkFalsePositive}
                      onToggleSelect={() => onToggleSelectFinding(f.id)}
                      onResolveFinding={onResolveFinding}
                      onEditFinding={onEditFinding}
                    />
                  ))}

                  {isComposerHere && (
                    <div className="space-y-3 rounded-xl border border-border bg-card p-4">
                      <div className="flex items-center justify-between gap-2">
                        <span className="flex items-center gap-1.5 text-xs font-medium text-foreground">
                          <MessageSquarePlus className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                          <span>
                            {sec.filePath}:L{ref.lineNumber}
                          </span>
                        </span>
                        <SegmentedControl
                          label="Severity"
                          value={manualSeverity}
                          onChange={(v) => setManualSeverity(v as "P0" | "P1" | "P2")}
                          size="sm"
                        >
                          <SegmentedControlItem value="P0" label="P0" />
                          <SegmentedControlItem value="P1" label="P1" />
                          <SegmentedControlItem value="P2" label="P2" />
                        </SegmentedControl>
                      </div>
                      <TextInput
                        label={t("finding.editTitleLabel")}
                        value={manualTitle}
                        onChange={(val) => setManualTitle(val)}
                        placeholder={t("diff.commentTitlePlaceholder")}
                        size="sm"
                        width="100%"
                      />
                      <TextArea
                        label={t("finding.editBodyLabel")}
                        value={manualBody}
                        onChange={(val) => setManualBody(val)}
                        placeholder={t("diff.commentBodyPlaceholder")}
                        rows={3}
                        size="sm"
                        width="100%"
                      />
                      <div className="flex items-center justify-end gap-2">
                        <Button
                          variant="ghost"
                          size="sm"
                          label={t("common.cancel")}
                          onClick={() => setComposerAnchor(null)}
                        />
                        <Button
                          variant="primary"
                          size="sm"
                          isLoading={submittingManual}
                          isDisabled={!manualTitle.trim()}
                          label={t("diff.createCommentBtn")}
                          onClick={() => void handleSubmitManual()}
                        />
                      </div>
                    </div>
                  )}
                </div>
              );
            };

            return (
              <div
                key={sec.filePath}
                data-diff-file={sec.filePath}
                className="space-y-2.5"
              >
                {fileTopFindings.length > 0 && !readOnlyPreview && (
                  <div className="space-y-2">
                    {fileTopFindings.map((f) => (
                      <FindingCard
                        key={f.id}
                        finding={f}
                        compact
                        selected={selectedIds.includes(f.id)}
                        focused={focusedFindingId === f.id}
                        canMarkFalsePositive={canMarkFalsePositive}
                        onToggleSelect={() => onToggleSelectFinding(f.id)}
                        onResolveFinding={onResolveFinding}
                        onEditFinding={onEditFinding}
                      />
                    ))}
                  </div>
                )}

                <CodeDiff
                  source={{ patch, path: sec.filePath }}
                  language={sec.lang}
                  viewMode={diffMode}
                  changeIndicator="bars"
                  inlineHighlight="word"
                  hasChangeBackground
                  hasLineNumbers
                  collapsible={{ defaultIsOpen: !viewedFiles[sec.filePath] }}
                  renderLineAnnotation={!readOnlyPreview ? renderLineAnnotation : undefined}
                  onLineNumberClick={
                    !readOnlyPreview
                      ? (ref) => {
                          if (ref.side === "new") {
                            setComposerAnchor({
                              filePath: sec.filePath,
                              lineNumber: ref.lineNumber,
                            });
                          }
                        }
                      : undefined
                  }
                  endContent={
                    <div className="flex items-center gap-2">
                      {fileFindings.length > 0 && (
                        <Badge
                          variant={
                            fileFindings.some((f) => f.severity === "P0")
                              ? "error"
                              : "warning"
                          }
                          label={String(fileFindings.length)}
                        />
                      )}
                      <Button
                        variant={viewedFiles[sec.filePath] ? "secondary" : "ghost"}
                        size="sm"
                        icon={<Eye className="h-3.5 w-3.5" />}
                        label={t("diff.viewed")}
                        onClick={() => onToggleViewedFile(sec.filePath)}
                      />
                    </div>
                  }
                />
              </div>
            );
          })}
        </div>
      )}

      {/* ── Floating Bottom Publish Dock ── */}
      {!readOnlyPreview && selectedIds.length > 0 && (
        <div className="surface-floating fixed bottom-5 left-1/2 z-30 flex -translate-x-1/2 flex-wrap items-center gap-3 rounded-2xl border border-[var(--border-strong)] px-4 py-2.5">
          <div className="flex items-center gap-2 text-xs">
            <Badge variant="info" label={String(selectedIds.length)} />
            <span className="font-medium text-foreground">
              {t("diff.selectedCount", { count: selectedIds.length })}
              {user?.github_login ? ` · @${user.github_login}` : ""}
            </span>
          </div>

          <div className="flex items-center gap-1.5">
            <Button
              variant="primary"
              size="sm"
              isLoading={isPublishing}
              icon={<Send className="h-3.5 w-3.5" />}
              label={t("trace.dockCommentBtn")}
              onClick={() => onPublishSelected("COMMENT")}
            />
            <Button
              variant="secondary"
              size="sm"
              isDisabled={isPublishing}
              icon={<AlertTriangle className="h-3.5 w-3.5 text-[var(--tone-amber-fg)]" />}
              label={t("diff.requestChanges")}
              onClick={() => onPublishSelected("REQUEST_CHANGES")}
            />
            <Button
              isIconOnly
              variant="ghost"
              size="sm"
              label={t("trace.dockClear")}
              icon={<X className="h-3.5 w-3.5" />}
              onClick={() => onSelectFindingBatch([])}
            />
          </div>
        </div>
      )}
    </div>
  );
}
