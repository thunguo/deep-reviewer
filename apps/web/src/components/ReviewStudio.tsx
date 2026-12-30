"use client";

import { useCallback, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  Box,
  Check,
  CheckCircle2,
  Clock,
  Code2,
  Coins,
  Download,
  ExternalLink,
  FileText,
  GitBranch,
  GitMerge,
  GitPullRequest,
  GitPullRequestClosed,
  GitPullRequestDraft,
  Globe,
  History,
  Keyboard,
  Link2,
  Lock,
  MessageSquare,
  PauseCircle,
  Play,
  RefreshCw,
  Send,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Square,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Drawer, DrawerHeader } from "@astryxdesign/core/Drawer";
import type { DropdownMenuOption } from "@astryxdesign/core/DropdownMenu";
import { Heading } from "@astryxdesign/core/Heading";
import { MoreMenu } from "@astryxdesign/core/MoreMenu";
import { Selector } from "@astryxdesign/core/Selector";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import type {
  ConflictItem,
  FindingResolutionStatus,
  PullRequestItem,
  ReviewRunDetail,
  UserProfile,
} from "@/lib/types";
import type { StudioTabId } from "@/lib/routes";
import {
  ciTone,
  formatCountdown,
  formatPrNumber,
  getForgeDisplayName,
  getVerdictMeta,
  workspaceTone,
} from "@/lib/format";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useReviewKeyboard } from "@/hooks/useReviewKeyboard";
import { ConflictsStudio, type CIDiagnosisResult } from "@/components/ConflictsStudio";
import {
  DiffReviewPanel,
  FindingCard,
  splitMultiFileDiff,
} from "@/components/DiffReviewPanel";
import { KeyboardShortcutsModal } from "@/components/KeyboardShortcutsModal";
import { PRSemanticDigestCard } from "@/components/PRSemanticDigestCard";
import { PRTimelinePanel } from "@/components/PRTimelinePanel";
import { TraceConsole } from "@/components/TraceConsole";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/primitives";
import { RichMarkdown } from "@/components/ui/rich-markdown";

export type StudioLens = "walkthrough" | "diff" | "timeline" | "patch-ci";

function tabToLens(tab?: StudioTabId): StudioLens {
  if (tab === "diff") return "diff";
  if (tab === "timeline") return "timeline";
  if (tab === "conflicts") return "patch-ci";
  return "walkthrough";
}

function lensToTab(lens: StudioLens): StudioTabId {
  if (lens === "diff") return "diff";
  if (lens === "timeline") return "timeline";
  if (lens === "patch-ci") return "conflicts";
  return "overview";
}

function toneToBadgeVariant(
  tone: string
): "success" | "warning" | "error" | "info" | "neutral" {
  if (tone === "emerald") return "success";
  if (tone === "amber") return "warning";
  if (tone === "scarlet" || tone === "rose") return "error";
  if (tone === "cobalt" || tone === "info") return "info";
  return "neutral";
}

function toneToDotStatus(
  tone: string
): "success" | "warning" | "error" | "accent" | "neutral" {
  if (tone === "emerald") return "success";
  if (tone === "amber") return "warning";
  if (tone === "scarlet" || tone === "rose") return "error";
  if (tone === "cobalt" || tone === "info") return "accent";
  return "neutral";
}

interface ReviewStudioProps {
  pr: PullRequestItem;
  detail: ReviewRunDetail | null;
  user?: UserProfile;
  conflicts: ConflictItem[];
  selectedFindingIds: string[];
  busyAction: string | null;
  darkTheme: boolean;
  traceDrawerOpen: boolean;
  activeTab?: StudioTabId;
  onTabChange?: (tab: StudioTabId) => void;
  ciDiagnosis?: CIDiagnosisResult | null;
  isDiagnosingCI?: boolean;
  isApprovingCI?: boolean;
  onBackToDirectory: () => void;
  onToggleTraceDrawer: () => void;
  onSetTraceDrawerOpen: (open: boolean) => void;
  onSelectRunHistory: (runId: string) => void;
  onRefreshFromGitHub: () => void;
  onStartOrReReview: () => void;
  onCancelReview?: (runId: string) => void;
  onAskQuestion: (question: string) => void;
  onApproveCI: () => void;
  onOpenPatDialog: () => void;
  onReDiagnoseCI: () => void;
  onDiagnoseCI: (checkName: string, detailText?: string) => void;
  onRegenerateDigest: () => void;
  onGenerateConflictDraft: () => void;
  onPushConflictDraft: (conflictId: string) => void;
  onDiscardConflictDraft: (conflictId: string) => void;
  onApprovePullRequest: (body?: string) => void;
  onMergePullRequest: (method: "squash" | "merge" | "rebase") => void;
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
  onToggleSelectFinding: (id: string) => void;
  onSelectFindingBatch: (ids: string[]) => void;
  onPublishSelected: (event: "COMMENT" | "REQUEST_CHANGES") => void;
  onWorkspaceAction: (wsId: string, action: "suspend" | "destroy") => void;
  onPublishConflict: (conflictId: string) => void;
  onReplyThread?: (threadId: string, body: string) => Promise<void>;
  onResolveThread?: (threadId: string, resolved: boolean) => Promise<void>;
  onDraftThreadReply?: (threadId: string) => Promise<string | null>;
  onNotify: (msg: string) => void;
}

function formatCompactTokens(tokens: number): string {
  if (tokens >= 1_000_000) return `${(tokens / 1_000_000).toFixed(2)}M`;
  if (tokens >= 1_000) return `${Math.round(tokens / 1_000)}k`;
  return String(tokens);
}

function PRStateIcon({ pr }: { pr: PullRequestItem }) {
  const { t } = useI18n();
  if (pr.state === "merged") {
    return (
      <Tooltip content={t("prs.stateMerged")}>
        <span className="inline-flex shrink-0 items-center text-[var(--color-data-categorical-4,#8b5cf6)]">
          <GitMerge className="h-4 w-4" />
        </span>
      </Tooltip>
    );
  }
  if (pr.state === "closed") {
    return (
      <Tooltip content={t("prs.stateClosed")}>
        <span className="inline-flex shrink-0 items-center text-[var(--tone-rose)]">
          <GitPullRequestClosed className="h-4 w-4" />
        </span>
      </Tooltip>
    );
  }
  if (pr.draft) {
    return (
      <Tooltip content={t("prs.stateDraft")}>
        <span className="inline-flex shrink-0 items-center text-muted-foreground">
          <GitPullRequestDraft className="h-4 w-4" />
        </span>
      </Tooltip>
    );
  }
  return (
    <Tooltip content={t("prs.stateOpen")}>
      <span className="inline-flex shrink-0 items-center text-[var(--tone-emerald)]">
        <GitPullRequest className="h-4 w-4" />
      </span>
    </Tooltip>
  );
}

function TabCountPill({ count }: { count?: number }) {
  if (!count || count <= 0) return null;
  return (
    <span className="inline-flex h-4 min-w-[18px] items-center justify-center rounded-full bg-secondary px-1.5 font-mono-code text-[10.5px] font-medium tabular-nums text-muted-foreground">
      {count}
    </span>
  );
}

function OverviewPublishDock({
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
  if (selectedCount <= 0) return null;
  return (
    <div className="sticky bottom-5 z-20 mx-auto mt-6 flex w-fit max-w-full flex-wrap items-center gap-3 rounded-2xl border border-border bg-card/95 px-4 py-2.5 shadow-xl backdrop-blur-md">
      <div className="flex items-center gap-2">
        <Badge variant="info" label={String(selectedCount)} />
        <Text type="label" size="sm">
          {t("diff.selectedCount", { count: selectedCount })}
        </Text>
        {viewerLogin && (
          <Text type="code" size="xsm" color="secondary">
            @{viewerLogin}
          </Text>
        )}
      </div>

      <div className="h-4 w-px bg-border" />

      <div className="flex items-center gap-1.5">
        <Button
          size="sm"
          variant="primary"
          label={isPublishing ? t("studio.publishing") : t("trace.dockCommentBtn")}
          icon={<Send className="h-3.5 w-3.5" />}
          isLoading={isPublishing}
          onClick={onPublishComment}
        />
        <Button
          size="sm"
          variant="destructive"
          label={t("diff.requestChanges")}
          isDisabled={isPublishing}
          onClick={onRequestChanges}
        />
        <Button
          size="sm"
          variant="ghost"
          isIconOnly
          label={t("diff.deselectAll")}
          icon={<X className="h-3.5 w-3.5" />}
          onClick={onClear}
        />
      </div>
    </div>
  );
}

export function ReviewStudio({
  pr,
  detail,
  user,
  conflicts,
  selectedFindingIds,
  busyAction,
  darkTheme,
  traceDrawerOpen,
  activeTab,
  onTabChange,
  ciDiagnosis,
  isDiagnosingCI = false,
  isApprovingCI = false,
  onBackToDirectory,
  onToggleTraceDrawer,
  onSetTraceDrawerOpen,
  onSelectRunHistory,
  onRefreshFromGitHub,
  onStartOrReReview,
  onCancelReview,
  onAskQuestion,
  onApproveCI,
  onOpenPatDialog,
  onReDiagnoseCI,
  onDiagnoseCI,
  onRegenerateDigest,
  onGenerateConflictDraft,
  onPushConflictDraft,
  onDiscardConflictDraft,
  onApprovePullRequest,
  onMergePullRequest,
  onResolveFinding,
  onEditFinding,
  onCreateManualFinding,
  onToggleSelectFinding,
  onSelectFindingBatch,
  onPublishSelected,
  onWorkspaceAction,
  onPublishConflict,
  onReplyThread,
  onResolveThread,
  onDraftThreadReply,
  onNotify,
}: ReviewStudioProps) {
  const { locale, t } = useI18n();
  const [internalLens, setInternalLens] = useState<StudioLens>(tabToLens(activeTab));
  const lens: StudioLens = activeTab ? tabToLens(activeTab) : internalLens;
  const setLens = useCallback(
    (next: StudioLens) => {
      setInternalLens(next);
      onTabChange?.(lensToTab(next));
    },
    [onTabChange]
  );
  const [focusFile, setFocusFile] = useState<string | null>(null);
  const [focusedFindingId, setFocusedFindingId] = useState<string | null>(null);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [runMetaOpen, setRunMetaOpen] = useState(false);
  const [exportingFmt, setExportingFmt] = useState<string | null>(null);
  const [mergeMethod, setMergeMethod] = useState<"squash" | "merge" | "rebase">("squash");
  const [mergePopoverOpen, setMergePopoverOpen] = useState(false);
  const [approvePopoverOpen, setApprovePopoverOpen] = useState(false);
  const [approveBody, setApproveBody] = useState("");

  const handleCopyShareLink = useCallback(() => {
    if (typeof window === "undefined") return;
    const tabParam = lensToTab(lens);
    const path =
      tabParam === "overview"
        ? `/prs/${encodeURIComponent(pr.id)}`
        : `/prs/${encodeURIComponent(pr.id)}?tab=${encodeURIComponent(tabParam)}`;
    const fullUrl = `${window.location.origin}${path}`;
    void navigator.clipboard?.writeText(fullUrl).catch(() => {});
    onNotify(t("studio.linkCopied"));
  }, [pr.id, lens, onNotify, t]);

  const handleExportReview = useCallback(
    async (format: "markdown" | "sarif" | "json", includeDismissed = false) => {
      if (!detail) return;
      const key = `${format}-${includeDismissed ? "all" : "active"}`;
      setExportingFmt(key);
      try {
        const filename = await api.downloadReviewExport(
          detail.id,
          format,
          includeDismissed
        );
        onNotify(t("studio.exportSuccess", { filename }));
      } catch (err) {
        onNotify(t("studio.exportFailed", { err: (err as Error).message }));
      } finally {
        setExportingFmt(null);
      }
    },
    [detail, onNotify, t]
  );

  const findingList = useMemo(() => detail?.findings || [], [detail?.findings]);
  const findingIds = useMemo(() => findingList.map((f) => f.id), [findingList]);

  useReviewKeyboard({
    enabled: true,
    findingIds,
    focusedFindingId,
    onFocusFinding: setFocusedFindingId,
    onToggleSelectFocused: (id) => {
      const target = findingList.find((f) => f.id === id);
      if (target && target.status === "PENDING") {
        onToggleSelectFinding(id);
      }
    },
    onToggleAddressFocused: (id) => {
      const target = findingList.find((f) => f.id === id);
      if (!target) return;
      const nextStatus: FindingResolutionStatus =
        target.resolution_status === "ADDRESSED" ? "OPEN" : "ADDRESSED";
      onResolveFinding(id, nextStatus);
    },
    onSwitchTabIndex: (idx) => {
      const map: Record<1 | 2 | 3 | 4, StudioLens> = {
        1: "walkthrough",
        2: "diff",
        3: "timeline",
        4: "patch-ci",
      };
      setLens(map[idx]);
    },
    onCopyLink: handleCopyShareLink,
    onToggleShortcutsModal: () => setShortcutsOpen((v) => !v),
    onEscape: () => {
      setShortcutsOpen(false);
      setRunMetaOpen(false);
      setMergePopoverOpen(false);
      setApprovePopoverOpen(false);
    },
  });

  const approval = pr.approval_summary;
  const mergeChecks = pr.merge_gate_checks || [];
  const passedGateCount = mergeChecks.filter((c) => c.passed).length;
  const totalGateCount = mergeChecks.length;
  const allowedMergeMethods: ("squash" | "merge" | "rebase")[] =
    approval?.allowed_merge_methods && approval.allowed_merge_methods.length > 0
      ? approval.allowed_merge_methods
      : ["squash", "merge", "rebase"];
  const effectiveMergeMethod: "squash" | "merge" | "rebase" = allowedMergeMethods.includes(
    mergeMethod
  )
    ? mergeMethod
    : allowedMergeMethods[0];
  const isApprovingPr = busyAction === `approve-pr-${pr.id}`;

  const canManageWorkspace = user?.role === "admin" || user?.role === "maintainer";
  const canMarkFalsePositive = user?.role === "admin" || user?.role === "maintainer";
  const isReviewBusy = busyAction === `review-pr-${pr.id}`;
  const isRefreshBusy = busyAction === `refresh-pr-${pr.id}`;
  const isAskBusy = busyAction === `ask-pr-${pr.id}`;
  const isResolvingConflict = busyAction === `resolve-conflict-${pr.id}`;
  const isRefreshingDigest = busyAction === `digest-pr-${pr.id}`;

  const effectiveDigest = useMemo(() => {
    const detDig = detail?.pr_digest;
    if (detDig && (detDig.status === "COMPLETED" || detDig.status === "RUNNING")) {
      return detDig;
    }
    return pr.pr_digest || detDig || null;
  }, [detail?.pr_digest, pr.pr_digest]);

  const prConflicts = useMemo(() => {
    if (pr.conflicts?.length) return pr.conflicts;
    if (detail?.conflicts?.length) return detail.conflicts;
    return conflicts.filter((c) => c.pr_number === pr.pr_number);
  }, [pr.conflicts, detail?.conflicts, pr.pr_number, conflicts]);

  const rawDiffToRender = detail?.raw_diff || pr.raw_diff_preview || "";
  const diffSections = useMemo(
    () => splitMultiFileDiff(rawDiffToRender),
    [rawDiffToRender]
  );

  const effectiveCi = useMemo(() => {
    const prCi = pr.ci_summary;
    const detCi = detail?.ci_summary;
    if (prCi && (prCi.total || prCi.checks?.length || prCi.ai_diagnosis)) {
      return prCi;
    }
    if (detCi && (detCi.total || detCi.checks?.length || detCi.ai_diagnosis)) {
      return detCi;
    }
    return prCi || detCi || null;
  }, [detail?.ci_summary, pr.ci_summary]);

  const ciOverall = effectiveCi?.overall || pr.ci_status || "pending";
  const ciFailingCount = effectiveCi?.failing_count || 0;
  const ciPassedCount = effectiveCi?.passed_count || 0;
  const ciTotalCount = effectiveCi?.total || 0;
  const ciActionRequiredCount =
    effectiveCi?.action_required_count ||
    (effectiveCi?.checks || []).filter(
      (c) => c.status === "action_required" || c.conclusion === "action_required"
    ).length;
  const timelineCount =
    (pr.timeline?.events?.length || 0) + (pr.timeline?.review_threads?.length || 0);

  const ciPillLabel =
    ciActionRequiredCount > 0 && ciFailingCount === 0
      ? t("studio.ciPillActionRequired", { count: ciActionRequiredCount })
      : ciFailingCount > 0
        ? t("studio.ciPillFailing", { count: ciFailingCount })
        : ciTotalCount > 0 && ciPassedCount === ciTotalCount
          ? t("studio.ciPillPassed", { passed: ciPassedCount, total: ciTotalCount })
          : ciTotalCount > 0
            ? `CI ${ciPassedCount}/${ciTotalCount}`
            : `CI ${ciOverall}`;

  const ruleSourceLabel =
    approval?.rule_source === "asf_yaml"
      ? t("studio.ruleSourceAsf")
      : approval?.rule_source === "branch_protection"
        ? t("studio.ruleSourceBranch")
        : approval?.rule_source === "ruleset"
          ? t("studio.ruleSourceRuleset")
          : approval?.rule_source === "github_inferred"
            ? t("studio.ruleSourceInferred")
            : t("studio.ruleSourceDefault");

  const isRunActive = detail ? detail.status === "QUEUED" || detail.status === "RUNNING" : false;
  const isRunFailed = detail ? detail.status === "FAILED" : false;
  const isRunCancelled = detail ? detail.status === "CANCELLED" : false;
  const isCancellingReview = detail ? busyAction === `cancel-review-${detail.id}` : false;
  const verdict = detail ? getVerdictMeta(detail.merge_verdict, locale) : null;
  const ws = detail?.workspace || pr.workspace;
  const wsTone = workspaceTone(ws?.status);
  const ct = ciTone(ciOverall);

  const hasConflict = Boolean(pr.has_conflict || ws?.has_conflict || prConflicts.length > 0);
  const patchAndCiCount =
    ciFailingCount +
    (pr.has_conflict ? Math.max(1, prConflicts.length) : prConflicts.length);
  const latestTraceTitle =
    detail && detail.traces.length > 0
      ? detail.traces[detail.traces.length - 1]?.title
      : null;

  const handledFindingsCount = pr.total_findings_count - pr.open_findings_count;
  const pendingPublishIds = useMemo(
    () =>
      (detail?.findings || [])
        .filter((f) => f.status === "PENDING" && f.resolution_status !== "FALSE_POSITIVE")
        .map((f) => f.id),
    [detail?.findings]
  );
  const summaryPublished = Boolean(
    detail &&
      (detail.published_at || detail.findings.some((f) => f.status === "PUBLISHED"))
  );
  const publishedByLogin =
    detail?.published_by_login ||
    detail?.findings.find((f) => f.published_by_login)?.published_by_login ||
    null;
  const isAutoDraft = Boolean(
    detail &&
      !isRunActive &&
      !isRunFailed &&
      !isRunCancelled &&
      !summaryPublished &&
      detail.trigger_source?.startsWith("auto_")
  );

  const runHistory = pr.run_history || [];
  const activeRunIdx = detail ? runHistory.findIndex((r) => r.id === detail.id) : -1;
  const activeRunNumber =
    activeRunIdx >= 0 ? runHistory.length - activeRunIdx : pr.runs_count || 1;

  const openFileInDiff = (filePath?: string | null) => {
    setLens("diff");
    if (filePath) setFocusFile(filePath);
  };

  /* ── Shared Approval Inspector Pill (quiet StatusDot + Text, zero pill soup) ── */
  const renderApprovalMeta = () => {
    if (!approval || pr.state !== "open") return null;
    const reqCnt = approval.required_approving_review_count || 0;
    const validCnt = approval.valid_approvals_count || 0;
    const ineligCnt = approval.ineligible_approvals_count || 0;
    const changesCnt = approval.changes_requested_count || 0;

    let dotStatus: "success" | "warning" | "error" | "neutral" = "neutral";
    let label = "";
    if (changesCnt > 0 || approval.review_decision === "CHANGES_REQUESTED") {
      dotStatus = "error";
      label = t("studio.changesRequested");
    } else if (reqCnt > 0) {
      dotStatus = approval.approvals_satisfied ? "success" : "warning";
      label = approval.approvals_satisfied
        ? t("studio.approvedRatio", { valid: validCnt, req: reqCnt })
        : t("studio.pendingApprovalRatio", { valid: validCnt, req: reqCnt });
    } else if (validCnt > 0) {
      dotStatus = "success";
      label = t("studio.approvedCount", { valid: validCnt });
    } else if (approval.review_decision === "REVIEW_REQUIRED") {
      dotStatus = "warning";
      label = t("studio.pendingApproval");
    } else {
      return null;
    }

    return (
      <Popover>
        <PopoverTrigger asChild>
          <button
            type="button"
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-md px-1.5 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
            title={t("studio.approvalTooltip")}
          >
            <StatusDot variant={dotStatus} label={label} />
            <span className="font-mono-code tabular-nums">{label}</span>
          </button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-80">
          <div className="space-y-3 text-[13px]">
            <div className="flex items-center justify-between gap-2">
              <Text type="label" weight="semibold">
                {t("studio.approvalThresholdTitle")}
              </Text>
              <Badge variant="neutral" label={ruleSourceLabel} />
            </div>

            <div className="rounded-lg bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
              {reqCnt > 0 ? (
                <span>
                  {t("studio.approvalThresholdDesc", {
                    branch: pr.base_branch,
                    req: reqCnt,
                    valid: validCnt,
                    extra:
                      ineligCnt > 0
                        ? t("studio.approvalExtraIneligible", { count: ineligCnt })
                        : "",
                  })}
                </span>
              ) : (
                <span>{t("studio.approvalNoThreshold")}</span>
              )}
              {approval.dismiss_stale_reviews && (
                <div className="mt-1 text-[11px] text-muted-foreground">
                  {t("studio.dismissStaleNote")}
                </div>
              )}
            </div>

            {approval.approvers.length > 0 ? (
              <div className="space-y-1.5">
                {approval.approvers.map((rv) => (
                  <div
                    key={`${rv.login}-${rv.commit_oid || ""}`}
                    className="flex items-start justify-between gap-2 rounded-md bg-secondary/40 px-2.5 py-2 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5 font-medium text-foreground">
                        <span className="font-mono-code">@{rv.login}</span>
                        {rv.state === "APPROVED" ? (
                          <Badge
                            variant={rv.counts_toward_merge ? "success" : "warning"}
                            label={
                              rv.counts_toward_merge
                                ? t("studio.countsTowardMerge")
                                : t("studio.notCounted")
                            }
                          />
                        ) : rv.state === "CHANGES_REQUESTED" ? (
                          <Badge variant="error" label={t("studio.changesRequested")} />
                        ) : (
                          <Badge variant="neutral" label={t("studio.dismissed")} />
                        )}
                      </div>
                      {rv.ineligible_reason && (
                        <div className="mt-0.5 text-[11px] text-muted-foreground">
                          {rv.ineligible_reason}
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <Text type="supporting" color="secondary" size="xsm">
                {t("studio.noApprovers")}
              </Text>
            )}
          </div>
        </PopoverContent>
      </Popover>
    );
  };

  /* ── Shared Approve Control ── */
  const renderApproveControl = () => {
    if (pr.state !== "open" || !approval) return null;
    if (approval.viewer_has_approved) {
      return (
        <Button
          size="sm"
          variant="secondary"
          label={t("studio.alreadyApproved")}
          icon={<ShieldCheck className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />}
          isDisabled
          tooltip={approval.viewer_approve_reason}
        />
      );
    }
    if (!approval.viewer_can_approve) {
      return (
        <Button
          size="sm"
          variant="secondary"
          label="Approve"
          icon={<ShieldCheck className="h-3.5 w-3.5" />}
          isDisabled
          tooltip={approval.viewer_approve_reason}
        />
      );
    }
    return (
      <Popover open={approvePopoverOpen} onOpenChange={setApprovePopoverOpen}>
        <PopoverTrigger asChild>
          <span>
            <Button
              size="sm"
              variant="secondary"
              label={isApprovingPr ? t("studio.submitting") : "Approve"}
              icon={<ShieldCheck className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />}
              isLoading={isApprovingPr}
              tooltip={approval.viewer_approve_reason}
            />
          </span>
        </PopoverTrigger>
        <PopoverContent align="end" className="w-80">
          <div className="space-y-3 text-[13px]">
            <div className="space-y-1">
              <Text type="label" weight="semibold" display="block">
                {t("studio.approveTitle")}
              </Text>
              <Text type="supporting" size="xsm" color="secondary" display="block">
                {t("studio.approveDesc", {
                  login: user?.github_login || "self",
                  branch: pr.base_branch,
                })}
              </Text>
            </div>

            <TextArea
              label={t("studio.approveTitle")}
              isLabelHidden
              rows={2}
              value={approveBody}
              onChange={(val) => setApproveBody(val)}
              placeholder={t("studio.approvePlaceholder")}
            />

            <Button
              size="sm"
              variant="primary"
              label={
                isApprovingPr
                  ? t("studio.submitting")
                  : t("studio.confirmApprove", {
                      login: user?.github_login || "self",
                    })
              }
              icon={<ShieldCheck className="h-3.5 w-3.5" />}
              isLoading={isApprovingPr}
              onClick={() => {
                const msg = approveBody.trim();
                setApprovePopoverOpen(false);
                setApproveBody("");
                onApprovePullRequest(msg);
              }}
            />
          </div>
        </PopoverContent>
      </Popover>
    );
  };

  /* ── Shared Merge Gate Control (Astryx Selector for merge method) ── */
  const renderMergeControl = () => {
    if (pr.state !== "open") return null;
    const methodLabels: Record<"squash" | "merge" | "rebase", string> = {
      squash: "Squash and merge",
      merge: "Create a merge commit",
      rebase: "Rebase and merge",
    };

    return (
      <Popover open={mergePopoverOpen} onOpenChange={setMergePopoverOpen}>
        <PopoverTrigger asChild>
          <span>
            {pr.can_merge ? (
              <Button
                size="sm"
                variant="primary"
                label={t("studio.mergePrBtn")}
                icon={<GitMerge className="h-3.5 w-3.5" />}
                isLoading={busyAction === `merge-pr-${pr.id}`}
              />
            ) : (
              <Button
                size="sm"
                variant="secondary"
                label={
                  totalGateCount > 0
                    ? t("studio.mergeGated", {
                        passed: passedGateCount,
                        total: totalGateCount,
                      })
                    : t("studio.mergeBtn")
                }
                icon={<Lock className="h-3.5 w-3.5" />}
                tooltip={pr.merge_gate_reason}
              />
            )}
          </span>
        </PopoverTrigger>
        <PopoverContent align="end" className="w-88">
          <div className="space-y-3 text-[13px]">
            <div className="flex items-center justify-between gap-2">
              <Text type="label" weight="semibold">
                {pr.can_merge ? t("studio.mergeAllPassed") : t("studio.mergeNotReady")}
              </Text>
              {totalGateCount > 0 && (
                <Text type="code" size="xsm" color="secondary" hasTabularNumbers>
                  {passedGateCount}/{totalGateCount}
                </Text>
              )}
            </div>

            {mergeChecks.length > 0 && (
              <div className="space-y-1.5">
                {mergeChecks.map((chk) => (
                  <div
                    key={chk.key}
                    className={`flex items-start gap-2 rounded-lg px-2.5 py-2 text-xs ${
                      chk.passed
                        ? "bg-secondary/40"
                        : "bg-[var(--tone-rose-bg)]/70"
                    }`}
                  >
                    {chk.passed ? (
                      <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--tone-emerald-fg)]" />
                    ) : (
                      <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--tone-rose-fg)]" />
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-foreground">{chk.label}</span>
                        {!chk.passed && chk.key === "approvals" && approval?.viewer_can_approve && (
                          <button
                            type="button"
                            onClick={() => {
                              setMergePopoverOpen(false);
                              setApprovePopoverOpen(true);
                            }}
                            className="shrink-0 cursor-pointer font-medium text-[var(--tone-emerald-fg)] hover:underline"
                          >
                            {t("studio.approveNow")}
                          </button>
                        )}
                        {!chk.passed &&
                          chk.key === "ci_checks" &&
                          ciActionRequiredCount > 0 &&
                          pr.user_has_github_merge_permission && (
                            <button
                              type="button"
                              onClick={() => {
                                setMergePopoverOpen(false);
                                onApproveCI();
                              }}
                              className="shrink-0 cursor-pointer font-medium text-[var(--tone-amber-fg)] hover:underline"
                            >
                              {t("studio.approveCiShort")}
                            </button>
                          )}
                      </div>
                      <p className="mt-0.5 leading-relaxed text-muted-foreground">{chk.detail}</p>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {pr.can_merge ? (
              <div className="space-y-2.5 pt-1">
                <Selector
                  label={t("studio.mergeMethodAria")}
                  isLabelHidden
                  size="sm"
                  value={effectiveMergeMethod}
                  onChange={(val) => {
                    if (val === "squash" || val === "merge" || val === "rebase") {
                      setMergeMethod(val);
                    }
                  }}
                  options={allowedMergeMethods.map((m) => ({
                    value: m,
                    label: methodLabels[m],
                  }))}
                />
                <Button
                  size="sm"
                  variant="primary"
                  label={
                    busyAction === `merge-pr-${pr.id}`
                      ? t("studio.merging")
                      : t("studio.mergeAsBtn", {
                          login: user?.github_login || "self",
                          method: effectiveMergeMethod,
                        })
                  }
                  icon={<GitMerge className="h-3.5 w-3.5" />}
                  isLoading={busyAction === `merge-pr-${pr.id}`}
                  onClick={() => {
                    setMergePopoverOpen(false);
                    onMergePullRequest(effectiveMergeMethod);
                  }}
                />
              </div>
            ) : (
              <Text type="supporting" size="xsm" color="secondary" display="block">
                {t("studio.mergeUnlockNote")}
              </Text>
            )}
          </div>
        </PopoverContent>
      </Popover>
    );
  };

  /* ── Consolidated MoreMenu (Sync, Copy Link, Export Submenu, Shortcuts, Open Forge) ── */
  const moreMenuItems = useMemo<DropdownMenuOption[]>(() => {
    const items: DropdownMenuOption[] = [
      {
        id: "sync",
        label: t("common.sync"),
        icon: <RefreshCw className={`h-3.5 w-3.5 ${isRefreshBusy ? "animate-spin" : ""}`} />,
        isDisabled: isRefreshBusy,
        onClick: onRefreshFromGitHub,
      },
      {
        id: "copy-link",
        label: t("studio.copyLink"),
        icon: <Link2 className="h-3.5 w-3.5" />,
        onClick: handleCopyShareLink,
      },
    ];

    if (detail && !isRunActive) {
      items.push({ type: "divider" });
      items.push({
        id: "export",
        label: t("studio.exportBtn"),
        icon: <Download className="h-3.5 w-3.5" />,
        isDisabled: exportingFmt !== null,
        items: [
          {
            id: "export-md",
            label: t("studio.exportMd"),
            icon: <FileText className="h-3.5 w-3.5" />,
            onClick: () => void handleExportReview("markdown", false),
          },
          {
            id: "export-sarif",
            label: t("studio.exportSarif"),
            icon: <ShieldCheck className="h-3.5 w-3.5" />,
            onClick: () => void handleExportReview("sarif", false),
          },
          {
            id: "export-json",
            label: t("studio.exportJson"),
            icon: <Code2 className="h-3.5 w-3.5" />,
            onClick: () => void handleExportReview("json", false),
          },
          { type: "divider" },
          {
            id: "export-json-all",
            label: t("studio.exportJsonAll"),
            icon: <Download className="h-3.5 w-3.5" />,
            onClick: () => void handleExportReview("json", true),
          },
        ],
      });
    }

    items.push({ type: "divider" });
    items.push({
      id: "shortcuts",
      label: t("studio.shortcutsBtn"),
      icon: <Keyboard className="h-3.5 w-3.5" />,
      onClick: () => setShortcutsOpen(true),
    });

    if (pr.html_url) {
      items.push({
        id: "open-forge",
        label: getForgeDisplayName(pr),
        icon: <ExternalLink className="h-3.5 w-3.5" />,
        href: pr.html_url,
        target: "_blank",
        rel: "noreferrer",
      });
    }

    return items;
  }, [
    detail,
    exportingFmt,
    handleCopyShareLink,
    handleExportReview,
    isRefreshBusy,
    isRunActive,
    onRefreshFromGitHub,
    pr,
    t,
  ]);

  /* ── Single Primary Verdict Badge ── */
  const primaryStatusBadge = useMemo(() => {
    if (!detail) {
      return <Badge variant="neutral" label={t("studio.pendingReview")} />;
    }
    if (pr.state === "merged") {
      return (
        <Badge
          variant="success"
          label={t("studio.mergedByBadge", {
            login: pr.merged_by_login || "maintainer",
          })}
        />
      );
    }
    if (isRunActive) {
      return <Badge variant="info" label={t("studio.reviewing")} />;
    }
    if (isRunFailed) {
      return <Badge variant="error" label={t("studio.reviewFailed")} />;
    }
    if (isRunCancelled) {
      return <Badge variant="warning" label={t("studio.statusCancelled")} />;
    }
    if (verdict) {
      return <Badge variant={toneToBadgeVariant(verdict.tone)} label={verdict.label} />;
    }
    return null;
  }, [detail, isRunActive, isRunCancelled, isRunFailed, pr.merged_by_login, pr.state, t, verdict]);

  /* ── Run Meta Popover (Round History + Token Cost + Sandbox TTL) ── */
  const renderRunMetaButton = () => {
    if (!detail) return null;
    const cost =
      detail.token_usage &&
      typeof detail.token_usage.estimated_cost_usd === "number" &&
      detail.token_usage.estimated_cost_usd > 0
        ? `$${detail.token_usage.estimated_cost_usd.toFixed(3)}`
        : null;

    return (
      <Popover open={runMetaOpen} onOpenChange={setRunMetaOpen}>
        <PopoverTrigger asChild>
          <button
            type="button"
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-md px-1.5 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
            title={t("studio.runMetaTitle")}
          >
            <SlidersHorizontal className="h-3 w-3" />
            <span>{t("studio.roundLabel", { n: activeRunNumber })}</span>
            {cost && (
              <span className="font-mono-code tabular-nums text-[11px] opacity-85">
                · {cost}
              </span>
            )}
          </button>
        </PopoverTrigger>
        <PopoverContent align="end" className="max-h-[75vh] w-[340px] overflow-y-auto">
          <div className="space-y-4 text-[13px]">
            <div className="flex items-center justify-between border-b border-border pb-2.5">
              <Text type="label" weight="semibold">
                {t("studio.runMetaTitle")}
              </Text>
              {pr.state === "open" && (
                <Button
                  size="sm"
                  variant="ghost"
                  label={t("common.sync")}
                  icon={<RefreshCw className={`h-3 w-3 ${isRefreshBusy ? "animate-spin" : ""}`} />}
                  isDisabled={isRefreshBusy}
                  onClick={onRefreshFromGitHub}
                />
              )}
            </div>

            {runHistory.length > 0 && (
              <div className="space-y-1.5">
                <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
                  <History className="h-3.5 w-3.5" />
                  <span>{t("studio.roundLabel", { n: activeRunNumber })}</span>
                </div>
                <div className="max-h-36 space-y-1 overflow-y-auto">
                  {runHistory.map((rh, idx) => {
                    const rNum = runHistory.length - idx;
                    const vm = getVerdictMeta(rh.merge_verdict, locale);
                    const isCur = rh.id === detail.id;
                    return (
                      <button
                        key={rh.id}
                        type="button"
                        onClick={() => {
                          onSelectRunHistory(rh.id);
                          setRunMetaOpen(false);
                        }}
                        className={`flex w-full cursor-pointer items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-xs transition-colors ${
                          isCur
                            ? "bg-accent font-medium text-foreground"
                            : "bg-secondary/40 text-muted-foreground hover:bg-accent/60 hover:text-foreground"
                        }`}
                      >
                        <span className="flex items-center gap-2 font-mono-code">
                          <StatusDot variant={toneToDotStatus(vm.tone)} label={vm.label} />
                          <span>
                            {t("studio.roundEntry", {
                              n: rNum,
                              sha: (rh.head_sha || "").slice(0, 7),
                            })}
                          </span>
                        </span>
                        <span className="text-[11px]">
                          {`@${rh.triggered_by_login || "bot"}`}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {detail.token_usage && (detail.token_usage.total_tokens || 0) > 0 && (
              <div className="space-y-2 border-t border-border/70 pt-3">
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-medium text-foreground">
                    <Coins className="h-3.5 w-3.5 text-muted-foreground" />
                    {t("studio.tokenCostTitle")}
                  </span>
                  <span className="font-mono-code text-xs font-semibold tabular-nums text-foreground">
                    {typeof detail.token_usage.estimated_cost_usd === "number"
                      ? `$${detail.token_usage.estimated_cost_usd.toFixed(3)}`
                      : ""}
                    {locale !== "en-US" &&
                    typeof detail.token_usage.estimated_cost_cny === "number"
                      ? ` (≈ ¥${detail.token_usage.estimated_cost_cny.toFixed(2)})`
                      : ""}
                  </span>
                </div>

                <div className="space-y-1 rounded-lg bg-muted/40 p-2.5 text-xs text-muted-foreground">
                  <div className="flex justify-between">
                    <span>{t("studio.llmCalls")}</span>
                    <span className="font-mono-code tabular-nums text-foreground">
                      {t("studio.callsUnit", {
                        n: detail.token_usage.total_calls || 0,
                      })}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span>{t("studio.inputVsCache")}</span>
                    <span className="font-mono-code tabular-nums text-foreground">
                      {formatCompactTokens(detail.token_usage.uncached_input_tokens || 0)} /{" "}
                      {formatCompactTokens(detail.token_usage.cached_input_tokens || 0)} (
                      {Math.round((detail.token_usage.cache_hit_rate || 0) * 100)}%)
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span>{t("studio.outputWithReasoning")}</span>
                    <span className="font-mono-code tabular-nums text-foreground">
                      {formatCompactTokens(detail.token_usage.output_tokens || 0)} (
                      {formatCompactTokens(detail.token_usage.reasoning_tokens || 0)})
                    </span>
                  </div>
                </div>

                {detail.token_usage.by_model &&
                  Object.keys(detail.token_usage.by_model).length > 0 && (
                    <div className="space-y-1">
                      {Object.entries(detail.token_usage.by_model).map(([m, stat]) => (
                        <div
                          key={m}
                          className="flex items-center justify-between rounded-md bg-secondary/40 px-2.5 py-1 text-[11px]"
                        >
                          <span className="truncate font-mono-code text-foreground">{m}</span>
                          <span className="shrink-0 font-mono-code tabular-nums text-muted-foreground">
                            {stat.calls}x · {formatCompactTokens(stat.total_tokens)} · $
                            {stat.estimated_cost_usd.toFixed(3)}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
              </div>
            )}

            {ws && canManageWorkspace && (
              <div className="space-y-2 border-t border-border/70 pt-3">
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-medium text-foreground">
                    <Box className="h-3.5 w-3.5 text-muted-foreground" />
                    {t("studio.workspaceTitle")}
                  </span>
                  <Badge variant={toneToBadgeVariant(wsTone)} label={ws.status} />
                </div>
                <div className="space-y-1 rounded-lg bg-muted/40 p-2.5 text-xs text-muted-foreground">
                  <div className="flex justify-between">
                    <span>{t("studio.autoCleanupTtl")}</span>
                    <span className="font-mono-code text-foreground">
                      {ws.status === "DESTROYED"
                        ? t("studio.destroyed")
                        : formatCountdown(ws.remaining_ttl_seconds, locale)}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span>{t("studio.reactivationCount")}</span>
                    <span className="font-mono-code text-foreground">
                      {ws.reactivation_count}
                    </span>
                  </div>
                </div>
                {ws.status !== "DESTROYED" && (
                  <div className="flex items-center gap-2">
                    {ws.status === "ACTIVE" && (
                      <Button
                        size="sm"
                        variant="secondary"
                        label={t("studio.suspend")}
                        icon={<PauseCircle className="h-3.5 w-3.5" />}
                        isDisabled={busyAction === "ws-suspend"}
                        onClick={() => onWorkspaceAction(ws.id, "suspend")}
                      />
                    )}
                    <Button
                      size="sm"
                      variant="destructive"
                      label={t("studio.destroy")}
                      icon={<Trash2 className="h-3.5 w-3.5" />}
                      isDisabled={busyAction === "ws-destroy"}
                      onClick={() => onWorkspaceAction(ws.id, "destroy")}
                    />
                  </div>
                )}
              </div>
            )}
          </div>
        </PopoverContent>
      </Popover>
    );
  };

  /* ── Primary Review Action Button ── */
  const renderPrimaryAction = () => {
    if (!detail) {
      return (
        <Button
          size="sm"
          variant="primary"
          label={isReviewBusy ? t("studio.startingReview") : t("studio.startAiReview")}
          icon={pr.draft ? <Lock className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
          isLoading={isReviewBusy}
          isDisabled={pr.draft || !pr.can_start_review}
          tooltip={pr.draft ? t("prs.draftDisabledTooltip") : t("studio.startReviewTip")}
          onClick={onStartOrReReview}
        />
      );
    }

    if (isRunActive && onCancelReview) {
      return (
        <Button
          size="sm"
          variant="destructive"
          label={isCancellingReview ? t("studio.cancelling") : t("studio.cancelReview")}
          icon={<Square className="h-3 w-3 fill-current" />}
          isLoading={isCancellingReview}
          onClick={() => onCancelReview(detail.id)}
        />
      );
    }

    if (pr.state === "open") {
      return (
        <Button
          size="sm"
          variant={pr.can_re_review ? "primary" : "secondary"}
          label={
            pr.can_re_review
              ? isReviewBusy
                ? t("prs.reviewing")
                : t("prs.reReview")
              : pr.total_findings_count > 0
                ? t("studio.reReviewProgress", {
                    handled: handledFindingsCount,
                    total: pr.total_findings_count,
                  })
                : t("prs.reReview")
          }
          icon={
            pr.can_re_review ? (
              <RefreshCw className={`h-3.5 w-3.5 ${isReviewBusy ? "animate-spin" : ""}`} />
            ) : (
              <Lock className="h-3.5 w-3.5" />
            )
          }
          isLoading={isReviewBusy}
          isDisabled={!pr.can_re_review}
          tooltip={pr.re_review_gate_reason}
          onClick={onStartOrReReview}
        />
      );
    }

    return null;
  };

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden bg-background">
      {/* ── Calm Single-Surface Astryx Studio Header ── */}
      <header className="shrink-0 bg-background px-6 pt-3">
        {/* Row 1: Back + PR# + Unclipped Title + 1 Verdict Badge | Primary CTA + Approve/Merge + MoreMenu + AI Copilot */}
        <div className="flex items-center justify-between gap-4 pb-2">
          <div className="flex min-w-0 flex-1 items-center gap-2.5">
            <Button
              size="sm"
              variant="ghost"
              isIconOnly
              label="Pull Requests"
              icon={<ArrowLeft className="h-4 w-4" />}
              tooltip="Pull Requests"
              onClick={onBackToDirectory}
            />
            <PRStateIcon pr={pr} />
            <Text type="code" size="xsm" color="secondary" hasTabularNumbers>
              {formatPrNumber(pr)}
            </Text>
            <div className="min-w-0 flex-1">
              <Heading level={3} weight="semibold" maxLines={1} hasTruncateTooltip>
                {pr.title}
              </Heading>
            </div>
            <div className="hidden shrink-0 items-center gap-1.5 sm:flex">
              {primaryStatusBadge}
              {pr.draft && <Badge variant="neutral" label="Draft" />}
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {renderPrimaryAction()}
            {renderApproveControl()}
            {renderMergeControl()}
            <MoreMenu
              items={moreMenuItems}
              label={t("studio.runMeta")}
              variant="ghost"
              size="sm"
              alignment="end"
            />
            {detail && (
              <Button
                size="sm"
                variant={traceDrawerOpen ? "secondary" : "ghost"}
                label={t("studio.aiAssistant")}
                icon={<Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
                onClick={onToggleTraceDrawer}
              />
            )}
          </div>
        </div>

        {/* Row 2: Calm Metadata Strip (subtle inline signals, zero badge soup) */}
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 pb-2.5 pl-9 text-xs text-muted-foreground">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <span className="font-mono-code">@{pr.author_login}</span>
            <span className="opacity-40">·</span>
            <span className="inline-flex items-center gap-1 font-mono-code">
              <GitBranch className="h-3 w-3 opacity-70" />
              <span className="max-w-[220px] truncate">{`${pr.head_branch} → ${pr.base_branch}`}</span>
            </span>
            {(pr.additions > 0 || pr.deletions > 0) && (
              <>
                <span className="opacity-40">·</span>
                <span className="inline-flex items-center gap-1 font-mono-code tabular-nums">
                  <span className="text-[var(--tone-emerald-fg)]">+{pr.additions}</span>
                  <span className="text-[var(--tone-rose-fg)]">-{pr.deletions}</span>
                </span>
              </>
            )}
            <span className="opacity-40">·</span>
            <button
              type="button"
              onClick={() => setLens("patch-ci")}
              title={t("studio.ciDetailTip")}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-md px-1.5 py-0.5 font-mono-code text-xs text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
            >
              <StatusDot variant={toneToDotStatus(ct)} label={ciPillLabel} />
              <span>{ciPillLabel}</span>
            </button>

            {pr.has_conflict && pr.state === "open" && (
              <button
                type="button"
                onClick={() => setLens("patch-ci")}
                title={t("studio.conflictWorkbenchTip")}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-md px-1.5 py-0.5 text-xs font-medium text-[var(--tone-rose-fg)] transition-colors hover:bg-[var(--tone-rose-bg)]"
              >
                <StatusDot variant="error" label={t("studio.mergeConflict")} />
                <span>{t("studio.mergeConflict")}</span>
              </button>
            )}

            {renderApprovalMeta()}

            {detail?.sandbox_mode_used === "readonly_no_sandbox" && (
              <Tooltip content={t("studio.readonlyTooltip")}>
                <span className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-[var(--tone-amber-fg)]">
                  <StatusDot variant="warning" label={t("studio.readonlyBadge")} />
                  <span>{t("studio.readonlyBadge")}</span>
                </span>
              </Tooltip>
            )}
          </div>

          <div className="flex items-center gap-2">
            {renderRunMetaButton()}
          </div>
        </div>

        {/* Row 3: Native Astryx TabList */}
        <TabList
          value={lens}
          onChange={(val) => setLens(val as StudioLens)}
          hasDivider
          size="md"
          edge="outsetStart"
        >
          <Tab
            value="walkthrough"
            label={detail ? t("studio.tabReport") : t("studio.tabOverview")}
            icon={<FileText className="h-3.5 w-3.5" />}
            endContent={
              detail && !isRunActive ? (
                <TabCountPill count={detail.findings.length} />
              ) : undefined
            }
          />
          <Tab
            value="diff"
            label={t("studio.tabDiff")}
            icon={<Code2 className="h-3.5 w-3.5" />}
            endContent={<TabCountPill count={diffSections.length} />}
          />
          <Tab
            value="timeline"
            label={t("studio.tabTimeline")}
            icon={<MessageSquare className="h-3.5 w-3.5" />}
            endContent={<TabCountPill count={timelineCount} />}
          />
          <Tab
            value="patch-ci"
            label={t("studio.tabPatchCi")}
            icon={
              ciFailingCount > 0 || pr.has_conflict ? (
                <XCircle className="h-3.5 w-3.5 text-[var(--tone-rose-fg)]" />
              ) : ciOverall === "success" ? (
                <CheckCircle2 className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
              ) : (
                <Clock className="h-3.5 w-3.5" />
              )
            }
            endContent={<TabCountPill count={patchAndCiCount} />}
          />
        </TabList>
      </header>

      {/* ── Main Scrollable Stage ── */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        {lens === "walkthrough" && !detail && (
          <div className="mx-auto max-w-[1160px] space-y-5 px-7 py-6">
            {pr.has_conflict && pr.state === "open" && (
              <Banner
                status="error"
                title={t("studio.mergeConflict")}
                description={
                  t("studio.conflictBannerPrefix", { branch: pr.base_branch }) +
                  (prConflicts.length > 0
                    ? t("studio.conflictBannerHasDraft")
                    : t("studio.conflictBannerNoDraft"))
                }
                endContent={
                  <Button
                    size="sm"
                    variant="secondary"
                    label={
                      prConflicts.length > 0
                        ? t("studio.viewDraft")
                        : t("studio.resolveConflict")
                    }
                    icon={<GitMerge className="h-3.5 w-3.5" />}
                    onClick={() => setLens("patch-ci")}
                  />
                }
              />
            )}

            {ciActionRequiredCount > 0 && (
              <Banner
                status="warning"
                title={t("studio.firstTimeCiBanner", { count: ciActionRequiredCount })}
                endContent={
                  <div className="flex items-center gap-2">
                    {pr.user_has_github_merge_permission && (
                      <Button
                        size="sm"
                        variant="primary"
                        label={
                          isApprovingCI
                            ? t("studio.approvingShort")
                            : t("studio.approveAndRunCi")
                        }
                        icon={<Play className="h-3.5 w-3.5" />}
                        isLoading={isApprovingCI}
                        onClick={onApproveCI}
                      />
                    )}
                    <Button
                      size="sm"
                      variant="secondary"
                      label={t("studio.viewWorkflows")}
                      onClick={() => setLens("patch-ci")}
                    />
                  </div>
                }
              />
            )}

            {ciFailingCount > 0 && (
              <Banner
                status="error"
                title={
                  t("studio.ciFailBanner", { count: ciFailingCount }) +
                  (effectiveCi?.ai_diagnosis?.status === "COMPLETED"
                    ? t("studio.ciFailDiagDone")
                    : t("studio.ciFailDiagRunning"))
                }
                endContent={
                  <Button
                    size="sm"
                    variant="secondary"
                    label={t("studio.viewCiAndDiag")}
                    icon={<Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
                    onClick={() => setLens("patch-ci")}
                  />
                }
              />
            )}

            <PRSemanticDigestCard
              digest={effectiveDigest}
              isRefreshing={isRefreshingDigest}
              onRefresh={onRegenerateDigest}
              onJumpToFile={openFileInDiff}
            />

            {pr.body ? (
              <section className="rounded-xl bg-card p-5 ring-1 ring-border/60">
                <div className="mb-3 flex items-center justify-between gap-2 border-b border-border/60 pb-3">
                  <Heading level={5} weight="semibold">
                    {t("studio.authorPrDesc")}
                  </Heading>
                  <Text type="code" size="xsm" color="secondary">
                    @{pr.author_login}
                  </Text>
                </div>
                <RichMarkdown content={pr.body} />
              </section>
            ) : (
              <div className="rounded-xl bg-card/60 p-6 text-center ring-1 ring-border/50">
                <Text type="supporting" color="secondary" size="sm">
                  {t("studio.noPrDescHint")}
                </Text>
              </div>
            )}
          </div>
        )}

        {lens === "walkthrough" && detail && (
          <div className="mx-auto max-w-[1440px] px-7 py-6">
            <div className="grid grid-cols-1 items-start gap-6 xl:grid-cols-12">
              {/* Left Column: Semantic PR Comprehension */}
              <aside className="min-w-0 space-y-5 xl:sticky xl:top-6 xl:col-span-5 xl:max-h-[calc(100vh-195px)] xl:overflow-y-auto">
                <PRSemanticDigestCard
                  digest={effectiveDigest}
                  isRefreshing={isRefreshingDigest}
                  onRefresh={onRegenerateDigest}
                  onJumpToFile={openFileInDiff}
                />

                <section className="rounded-xl bg-card p-5 ring-1 ring-border/60">
                  <div className="mb-3 flex items-center justify-between gap-2 border-b border-border/60 pb-3">
                    <Heading level={5} weight="semibold">
                      {t("studio.authorPrDesc")}
                    </Heading>
                    <Text type="code" size="xsm" color="secondary">
                      @{pr.author_login}
                    </Text>
                  </div>
                  {pr.body || detail.pr_body ? (
                    <div className="text-sm leading-relaxed">
                      <RichMarkdown content={pr.body || detail.pr_body} />
                    </div>
                  ) : (
                    <Text type="supporting" color="secondary" size="sm">
                      {t("studio.noPrDesc")}
                    </Text>
                  )}
                </section>
              </aside>

              {/* Right Column: Verdict, Findings & Chief Summary */}
              <div className="min-w-0 space-y-6 xl:col-span-7">
                {isRunActive && (
                  <Banner
                    status="info"
                    title={t("studio.runningMessage")}
                    description={
                      latestTraceTitle
                        ? t("studio.currentProgress", { title: latestTraceTitle })
                        : undefined
                    }
                    endContent={
                      <div className="flex items-center gap-2">
                        {!traceDrawerOpen && (
                          <Button
                            size="sm"
                            variant="secondary"
                            label={t("studio.viewLiveTrace")}
                            onClick={() => onSetTraceDrawerOpen(true)}
                          />
                        )}
                        {onCancelReview && (
                          <Button
                            size="sm"
                            variant="destructive"
                            label={
                              isCancellingReview
                                ? t("studio.cancelling")
                                : t("studio.cancelReview")
                            }
                            icon={<Square className="h-3 w-3 fill-current" />}
                            isLoading={isCancellingReview}
                            onClick={() => onCancelReview(detail.id)}
                          />
                        )}
                      </div>
                    }
                  />
                )}

                {isRunFailed && (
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

                {isRunCancelled && (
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

                {/* Concise Completed Verdict Surface */}
                {!isRunActive && !isRunFailed && !isRunCancelled && verdict && (
                  <section className="space-y-4 rounded-xl bg-card p-5 ring-1 ring-border/60">
                    <div className="flex min-w-0 items-start gap-3.5">
                      <div className="mt-0.5 shrink-0">
                        {verdict.tone === "emerald" || pr.state === "merged" ? (
                          <CheckCircle2 className="h-5 w-5 text-[var(--tone-emerald-fg)]" />
                        ) : (
                          <AlertTriangle
                            className={`h-5 w-5 ${
                              verdict.tone === "scarlet"
                                ? "text-[var(--tone-rose-fg)]"
                                : "text-[var(--tone-amber-fg)]"
                            }`}
                          />
                        )}
                      </div>

                      <div className="min-w-0 flex-1 space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <Heading level={4} weight="semibold">
                            {pr.state === "merged"
                              ? t("studio.mergedHeadline", {
                                  login: pr.merged_by_login || "maintainer",
                                })
                              : verdict.label}
                          </Heading>

                          {pr.total_findings_count > 0 && (
                            <Text type="supporting" size="sm" color="secondary" hasTabularNumbers>
                              {t("studio.handledFindings", {
                                handled: handledFindingsCount,
                                total: pr.total_findings_count,
                              })}
                            </Text>
                          )}

                          {isAutoDraft && (
                            <Badge variant="info" label={t("studio.autoDraftBadge")} />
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

                          {hasConflict && pr.state === "open" && (
                            <Badge variant="error" label={t("studio.hasConflictBadge")} />
                          )}

                          {ciFailingCount > 0 && pr.state === "open" && (
                            <button
                              type="button"
                              onClick={() => setLens("patch-ci")}
                              className="cursor-pointer"
                            >
                              <Badge
                                variant="error"
                                label={t("studio.ciFailedBadge", { count: ciFailingCount })}
                              />
                            </button>
                          )}
                        </div>

                        <Text type="body" size="sm" color="secondary" display="block">
                          {pr.state === "merged"
                            ? t("studio.mergedArchiveDesc")
                            : pr.can_merge
                              ? pr.merge_gate_reason
                              : pr.total_findings_count > 0 && !pr.can_re_review
                                ? pr.re_review_gate_reason
                                : verdict.desc}
                        </Text>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2 border-t border-border/60 pt-3.5">
                      {pr.state === "open" && !summaryPublished && (
                        <>
                          <Tooltip
                            content={t("studio.publishLangTooltip", {
                              lang:
                                (detail.review_language_used ||
                                  detail.repo_review_language) === "zh"
                                  ? "ZH"
                                  : "EN",
                            })}
                          >
                            <span className="inline-flex items-center gap-1 rounded-md bg-secondary/70 px-2 py-1 font-mono-code text-[11px] text-muted-foreground">
                              <Globe className="h-3 w-3" />
                              <span>
                                {(detail.review_language_used ||
                                  detail.repo_review_language) === "zh"
                                  ? t("studio.publishLangZh")
                                  : t("studio.publishLangEn")}
                              </span>
                            </span>
                          </Tooltip>
                          <Button
                            size="sm"
                            variant="primary"
                            label={
                              busyAction === "publish"
                                ? t("studio.publishing")
                                : t("studio.publishBtn", {
                                    login: user?.github_login || "me",
                                  })
                            }
                            icon={<Send className="h-3.5 w-3.5" />}
                            isLoading={busyAction === "publish"}
                            tooltip={t("studio.publishTooltip", {
                              login: user?.github_login || "me",
                            })}
                            onClick={() => onPublishSelected("COMMENT")}
                          />
                        </>
                      )}

                      {(hasConflict || ciFailingCount > 0) && (
                        <Button
                          size="sm"
                          variant="secondary"
                          label={
                            ciFailingCount > 0
                              ? t("studio.diagnoseCi")
                              : t("studio.viewConflictPatch")
                          }
                          icon={<Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
                          onClick={() => setLens("patch-ci")}
                        />
                      )}

                      <Button
                        size="sm"
                        variant="ghost"
                        label={t("studio.viewDiff")}
                        icon={<Code2 className="h-3.5 w-3.5" />}
                        onClick={() => setLens("diff")}
                      />
                    </div>
                  </section>
                )}

                {/* Findings List */}
                {detail.findings.length > 0 && (
                  <section className="space-y-3.5">
                    <div className="flex items-center justify-between">
                      <Heading level={4} weight="semibold">
                        {t("studio.findingsSectionTitle", {
                          count: detail.findings.length,
                        })}
                      </Heading>

                      {pendingPublishIds.length > 0 && (
                        <Button
                          size="sm"
                          variant="ghost"
                          label={
                            selectedFindingIds.length === pendingPublishIds.length
                              ? t("diff.deselectAll")
                              : t("studio.selectAllPending", {
                                  count: pendingPublishIds.length,
                                })
                          }
                          onClick={() =>
                            onSelectFindingBatch(
                              selectedFindingIds.length === pendingPublishIds.length
                                ? []
                                : pendingPublishIds
                            )
                          }
                        />
                      )}
                    </div>

                    <div className="space-y-3.5">
                      {detail.findings.map((f) => {
                        const isFocused = focusedFindingId === f.id;
                        return (
                          <div
                            key={f.id}
                            data-finding-id={f.id}
                            onClick={() => setFocusedFindingId(f.id)}
                            className={
                              isFocused
                                ? "rounded-xl ring-2 ring-[var(--ai-accent)]/60 ring-offset-2 ring-offset-background transition-shadow"
                                : "rounded-xl transition-shadow"
                            }
                          >
                            <FindingCard
                              finding={f}
                              selected={selectedFindingIds.includes(f.id)}
                              canMarkFalsePositive={canMarkFalsePositive}
                              showFileLink
                              onJumpToFile={openFileInDiff}
                              onToggleSelect={() => onToggleSelectFinding(f.id)}
                              onResolveFinding={onResolveFinding}
                              onEditFinding={onEditFinding}
                            />
                          </div>
                        );
                      })}
                    </div>
                  </section>
                )}

                {/* Chief Reviewer Summary */}
                {detail.summary_markdown && (
                  <section className="rounded-xl bg-card p-6 ring-1 ring-border/60">
                    <div className="mb-3 border-b border-border/60 pb-3">
                      <Heading level={4} weight="semibold">
                        {t("studio.summaryTitle")}
                      </Heading>
                    </div>
                    <div className="text-sm leading-relaxed">
                      <RichMarkdown content={detail.summary_markdown} />
                    </div>
                  </section>
                )}

                <OverviewPublishDock
                  selectedCount={selectedFindingIds.length}
                  viewerLogin={user?.github_login}
                  isPublishing={busyAction === "publish"}
                  onPublishComment={() => onPublishSelected("COMMENT")}
                  onRequestChanges={() => onPublishSelected("REQUEST_CHANGES")}
                  onClear={() => onSelectFindingBatch([])}
                />
              </div>
            </div>
          </div>
        )}

        {lens === "diff" && (
          <DiffReviewPanel
            rawDiff={rawDiffToRender}
            findings={detail?.findings || []}
            selectedIds={detail ? selectedFindingIds : []}
            viewerLogin={user?.github_login}
            hasPersonalPat={Boolean(user?.has_personal_pat)}
            summaryPublished={summaryPublished}
            publishedByLogin={publishedByLogin}
            canMarkFalsePositive={canMarkFalsePositive}
            readOnlyPreview={!detail}
            onToggleSelect={detail ? onToggleSelectFinding : () => {}}
            onSelectBatch={detail ? onSelectFindingBatch : () => {}}
            onPublishSelected={detail ? onPublishSelected : () => {}}
            onOpenPatDialog={onOpenPatDialog}
            onResolveFinding={detail ? onResolveFinding : undefined}
            onEditFinding={detail ? onEditFinding : undefined}
            onCreateManualFinding={onCreateManualFinding}
            isPublishing={busyAction === "publish"}
            darkTheme={darkTheme}
            focusFile={focusFile}
          />
        )}

        {lens === "timeline" && (
          <PRTimelinePanel
            timeline={pr.timeline}
            prNumber={pr.pr_number}
            viewerLogin={user?.github_login}
            busyAction={busyAction}
            onJumpToFile={openFileInDiff}
            onReplyThread={onReplyThread}
            onResolveThread={onResolveThread}
            onDraftThreadReply={onDraftThreadReply}
          />
        )}

        {lens === "patch-ci" && (
          <ConflictsStudio
            pr={pr}
            conflicts={prConflicts}
            activeReview={detail}
            ciSummary={effectiveCi}
            busyAction={busyAction}
            darkTheme={darkTheme}
            viewerLogin={user?.github_login}
            hasPersonalPat={Boolean(user?.has_personal_pat)}
            canApproveCI={pr.user_has_github_merge_permission}
            isApprovingCI={isApprovingCI}
            isDiagnosingCI={isDiagnosingCI}
            isResolvingConflict={isResolvingConflict}
            ciDiagnosis={ciDiagnosis}
            onApproveCI={onApproveCI}
            onOpenPatDialog={onOpenPatDialog}
            onReDiagnoseCI={onReDiagnoseCI}
            onDiagnoseCI={onDiagnoseCI}
            onGenerateConflictDraft={onGenerateConflictDraft}
            onPushConflictDraft={onPushConflictDraft}
            onDiscardConflictDraft={onDiscardConflictDraft}
            onPublishConflict={onPublishConflict}
            onCopy={onNotify}
            embedded
          />
        )}
      </div>

      {/* ── Native Astryx Slide-Over AI Copilot & Trace Drawer ── */}
      {detail && (
        <Drawer
          isOpen={traceDrawerOpen}
          onOpenChange={onSetTraceDrawerOpen}
          label={t("studio.aiAssistant")}
          side="end"
          width={460}
          hasScrim={false}
          padding={0}
        >
          <div className="flex h-full min-h-0 flex-col bg-background">
            <div className="shrink-0 border-b border-border px-5 py-3.5">
              <DrawerHeader
                title={t("studio.aiAssistant")}
                subtitle={`${formatPrNumber(pr)} · ${t("studio.roundLabel", { n: activeRunNumber })}`}
                onOpenChange={onSetTraceDrawerOpen}
              />
            </div>
            <div className="min-h-0 flex-1 overflow-hidden">
              <TraceConsole
                reviewRunId={detail.id}
                initialTraces={detail.traces}
                rubricEvaluations={detail.rubric_evaluations}
                status={detail.status}
                isBusy={isReviewBusy || isAskBusy}
                onClose={() => onSetTraceDrawerOpen(false)}
                onQuickAction={(intent, text) => {
                  if (intent === "re-review") {
                    if (pr.can_re_review) onStartOrReReview();
                    else onNotify(pr.re_review_gate_reason);
                  } else if (intent === "jump-diff") {
                    const firstP0 = detail.findings.find((f) => f.severity === "P0");
                    openFileInDiff(firstP0?.file_path);
                  } else if (intent === "jump-conflict") {
                    setLens("patch-ci");
                  } else if (intent === "ask" && text) {
                    if (text.toLowerCase().trim() === "/re-review") {
                      if (pr.can_re_review) onStartOrReReview();
                      else onNotify(pr.re_review_gate_reason);
                    } else {
                      onAskQuestion(text);
                    }
                  }
                }}
              />
            </div>
          </div>
        </Drawer>
      )}

      <KeyboardShortcutsModal
        open={shortcutsOpen}
        onClose={() => setShortcutsOpen(false)}
      />
    </div>
  );
}
