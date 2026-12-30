"use client";

import { useCallback, useMemo, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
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
  XCircle,
} from "lucide-react";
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
import {
  FloatingSelectionDock,
  MatrixLoader,
} from "@/components/beautifului/primitives";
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
import { QuietBadge, StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
  Tooltip,
} from "@/components/ui/primitives";
import { RichMarkdown } from "@/components/ui/rich-markdown";
import { SpringTabs } from "@/components/ui/spotlight";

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
        <span className="inline-flex items-center">
          <GitMerge className="h-4 w-4 text-[#a371f7]" />
        </span>
      </Tooltip>
    );
  }
  if (pr.state === "closed") {
    return (
      <Tooltip content={t("prs.stateClosed")}>
        <span className="inline-flex items-center">
          <GitPullRequestClosed className="h-4 w-4 text-[var(--tone-rose)]" />
        </span>
      </Tooltip>
    );
  }
  if (pr.draft) {
    return (
      <Tooltip content={t("prs.stateDraft")}>
        <span className="inline-flex items-center">
          <GitPullRequestDraft className="h-4 w-4 text-muted-foreground" />
        </span>
      </Tooltip>
    );
  }
  return (
    <Tooltip content={t("prs.stateOpen")}>
      <span className="inline-flex items-center">
        <GitPullRequest className="h-4 w-4 text-[var(--tone-emerald)]" />
      </span>
    </Tooltip>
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
  const [exportOpen, setExportOpen] = useState(false);
  const [exportingFmt, setExportingFmt] = useState<string | null>(null);
  const [copiedLink, setCopiedLink] = useState(false);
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
    setCopiedLink(true);
    onNotify(t("studio.linkCopied"));
    window.setTimeout(() => setCopiedLink(false), 1800);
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
        setExportOpen(false);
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

  const renderApprovalBadge = () => {
    if (!approval || pr.state !== "open") return null;
    const reqCnt = approval.required_approving_review_count || 0;
    const validCnt = approval.valid_approvals_count || 0;
    const ineligCnt = approval.ineligible_approvals_count || 0;
    const changesCnt = approval.changes_requested_count || 0;

    let tone: "emerald" | "amber" | "scarlet" | "neutral" = "neutral";
    let label = "";
    if (changesCnt > 0 || approval.review_decision === "CHANGES_REQUESTED") {
      tone = "scarlet";
      label = t("studio.changesRequested");
    } else if (reqCnt > 0) {
      tone = approval.approvals_satisfied ? "emerald" : "amber";
      label = approval.approvals_satisfied
        ? t("studio.approvedRatio", { valid: validCnt, req: reqCnt })
        : t("studio.pendingApprovalRatio", { valid: validCnt, req: reqCnt });
    } else if (validCnt > 0) {
      tone = "emerald";
      label = t("studio.approvedCount", { valid: validCnt });
    } else if (approval.review_decision === "REVIEW_REQUIRED") {
      tone = "amber";
      label = t("studio.pendingApproval");
    } else {
      return null;
    }

    return (
      <Popover>
        <PopoverTrigger asChild>
          <button
            type="button"
            className="cursor-pointer transition-opacity hover:opacity-85"
            title={t("studio.approvalTooltip")}
          >
            <QuietBadge tone={tone} dot className="font-mono-code">
              {label}
            </QuietBadge>
          </button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-80">
          <div className="space-y-3 text-[13px]">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-foreground">
                {t("studio.approvalThresholdTitle")}
              </span>
              <span className="rounded bg-secondary px-1.5 py-0.5 font-mono-code text-[11px] text-muted-foreground">
                {ruleSourceLabel}
              </span>
            </div>

            <div className="rounded-lg border border-border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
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
                    className="flex items-start justify-between gap-2 rounded-md border border-border/70 bg-secondary/30 px-2.5 py-2 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5 font-medium text-foreground">
                        <span className="font-mono-code">@{rv.login}</span>
                        {rv.state === "APPROVED" ? (
                          rv.counts_toward_merge ? (
                            <span className="rounded bg-[var(--tone-emerald-bg)] px-1.5 py-0.5 text-[10px] text-[var(--tone-emerald-fg)]">
                              {t("studio.countsTowardMerge")}
                            </span>
                          ) : (
                            <span className="rounded bg-[var(--tone-amber-bg)] px-1.5 py-0.5 text-[10px] text-[var(--tone-amber-fg)]">
                              {t("studio.notCounted")}
                            </span>
                          )
                        ) : rv.state === "CHANGES_REQUESTED" ? (
                          <span className="rounded bg-[var(--tone-rose-bg)] px-1.5 py-0.5 text-[10px] text-[var(--tone-rose-fg)]">
                            {t("studio.changesRequested")}
                          </span>
                        ) : (
                          <span className="rounded bg-secondary px-1.5 py-0.5 text-[10px] text-muted-foreground">
                            {t("studio.dismissed")}
                          </span>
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
              <div className="py-1 text-xs text-muted-foreground">
                {t("studio.noApprovers")}
              </div>
            )}
          </div>
        </PopoverContent>
      </Popover>
    );
  };

  const renderApproveControl = () => {
    if (pr.state !== "open" || !approval) return null;
    if (approval.viewer_has_approved) {
      return (
        <Tooltip content={approval.viewer_approve_reason}>
          <span>
            <Button type="button" variant="outline" size="sm" disabled>
              <ShieldCheck className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
              <span className="text-[var(--tone-emerald-fg)]">
                {t("studio.alreadyApproved")}
              </span>
            </Button>
          </span>
        </Tooltip>
      );
    }

    if (!approval.viewer_can_approve) {
      return (
        <Tooltip content={approval.viewer_approve_reason}>
          <span>
            <Button type="button" variant="outline" size="sm" disabled>
              <ShieldCheck className="h-3.5 w-3.5 text-muted-foreground" />
              <span>Approve</span>
            </Button>
          </span>
        </Tooltip>
      );
    }

    return (
      <Popover open={approvePopoverOpen} onOpenChange={setApprovePopoverOpen}>
        <PopoverTrigger asChild>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isApprovingPr}
            title={approval.viewer_approve_reason}
          >
            <ShieldCheck className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
            <span>{isApprovingPr ? t("studio.submitting") : "Approve"}</span>
          </Button>
        </PopoverTrigger>
        <PopoverContent align="end" className="w-80">
          <div className="space-y-3 text-[13px]">
            <div className="space-y-1">
              <div className="font-semibold text-foreground">
                {t("studio.approveTitle")}
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">
                {t("studio.approveDesc", {
                  login: user?.github_login || "self",
                  branch: pr.base_branch,
                })}
              </p>
            </div>

            <textarea
              rows={2}
              value={approveBody}
              onChange={(e) => setApproveBody(e.target.value)}
              placeholder={t("studio.approvePlaceholder")}
              className="w-full resize-none rounded-lg border border-border bg-code-bg px-3 py-2 text-xs text-foreground outline-none focus:border-ring"
            />

            <Button
              type="button"
              variant="emerald"
              size="default"
              className="w-full"
              disabled={isApprovingPr}
              onClick={() => {
                const msg = approveBody.trim();
                setApprovePopoverOpen(false);
                setApproveBody("");
                onApprovePullRequest(msg);
              }}
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              <span>
                {isApprovingPr
                  ? t("studio.submitting")
                  : t("studio.confirmApprove", {
                      login: user?.github_login || "self",
                    })}
              </span>
            </Button>
          </div>
        </PopoverContent>
      </Popover>
    );
  };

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
          {pr.can_merge ? (
            <Button
              type="button"
              variant="emerald"
              size="sm"
              disabled={busyAction === `merge-pr-${pr.id}`}
            >
              <GitMerge className="h-3.5 w-3.5" />
              <span>{t("studio.mergePrBtn")}</span>
            </Button>
          ) : (
            <Button
              type="button"
              variant="outline"
              size="sm"
              title={pr.merge_gate_reason}
            >
              <Lock className="h-3.5 w-3.5 text-muted-foreground" />
              <span>
                {totalGateCount > 0
                  ? t("studio.mergeGated", {
                      passed: passedGateCount,
                      total: totalGateCount,
                    })
                  : t("studio.mergeBtn")}
              </span>
            </Button>
          )}
        </PopoverTrigger>
        <PopoverContent align="end" className="w-88">
          <div className="space-y-3 text-[13px]">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-foreground">
                {pr.can_merge
                  ? t("studio.mergeAllPassed")
                  : t("studio.mergeNotReady")}
              </span>
              {totalGateCount > 0 && (
                <span className="font-mono-code text-xs text-muted-foreground">
                  {passedGateCount}/{totalGateCount}
                </span>
              )}
            </div>

            {mergeChecks.length > 0 && (
              <div className="space-y-1.5">
                {mergeChecks.map((chk) => (
                  <div
                    key={chk.key}
                    className={`flex items-start gap-2 rounded-lg border px-2.5 py-2 text-xs ${
                      chk.passed
                        ? "border-border/60 bg-secondary/30"
                        : "border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)]/60"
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
                            className="shrink-0 font-medium text-[var(--tone-emerald-fg)] hover:underline cursor-pointer"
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
                              className="shrink-0 font-medium text-[var(--tone-amber-fg)] hover:underline cursor-pointer"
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
              <>
                <div className="space-y-1.5 pt-1">
                  <select
                    aria-label={t("studio.mergeMethodAria")}
                    value={effectiveMergeMethod}
                    onChange={(e) =>
                      setMergeMethod(e.target.value as "squash" | "merge" | "rebase")
                    }
                    className="flex h-9 w-full rounded-lg border border-border bg-code-bg px-3 text-[13px] text-foreground outline-none"
                  >
                    {allowedMergeMethods.map((m) => (
                      <option key={m} value={m}>
                        {methodLabels[m]}
                      </option>
                    ))}
                  </select>
                </div>

                <Button
                  type="button"
                  variant="emerald"
                  size="default"
                  className="w-full"
                  disabled={busyAction === `merge-pr-${pr.id}`}
                  onClick={() => {
                    setMergePopoverOpen(false);
                    onMergePullRequest(effectiveMergeMethod);
                  }}
                >
                  <GitMerge className="h-3.5 w-3.5" />
                  <span>
                    {busyAction === `merge-pr-${pr.id}`
                      ? t("studio.merging")
                      : t("studio.mergeAsBtn", {
                          login: user?.github_login || "self",
                          method: effectiveMergeMethod,
                        })}
                  </span>
                </Button>
              </>
            ) : (
              <p className="text-[11px] leading-relaxed text-muted-foreground">
                {t("studio.mergeUnlockNote")}
              </p>
            )}
          </div>
        </PopoverContent>
      </Popover>
    );
  };

  /* ────────────────────────────────────────────────────────────────────────
   * CASE A: UNREVIEWED PULL REQUEST (`detail === null`)
   * ──────────────────────────────────────────────────────────────────────── */
  if (!detail) {
    const ct = ciTone(ciOverall);
    return (
      <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden">
        <header className="shrink-0 border-b border-border bg-background px-6 pb-0 pt-3">
          {/* Row 1: Back + #PR Title + Key Badges + Primary Actions */}
          <div className="flex items-center justify-between gap-3 pb-2.5">
            <div className="flex min-w-0 flex-1 items-center gap-2 text-[13px] text-muted-foreground">
              <Tooltip content="Pull Requests">
                <button
                  type="button"
                  onClick={onBackToDirectory}
                  aria-label="Pull Requests"
                  className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-accent hover:text-foreground cursor-pointer"
                >
                  <ArrowLeft className="h-4 w-4" />
                </button>
              </Tooltip>

              <PRStateIcon pr={pr} />

              <span className="shrink-0 font-mono-code text-xs font-medium text-muted-foreground">
                {formatPrNumber(pr)}
              </span>

              <h1
                title={pr.title}
                className="min-w-0 truncate text-[15.5px] font-semibold tracking-[-0.02em] text-foreground"
              >
                {pr.title}
              </h1>

              <div className="hidden shrink-0 items-center gap-1.5 md:flex">
                <QuietBadge tone="neutral" dot>
                  {t("studio.pendingReview")}
                </QuietBadge>
                {pr.draft && <QuietBadge tone="neutral">Draft</QuietBadge>}
                {pr.has_conflict && pr.state === "open" && (
                  <button
                    type="button"
                    onClick={() => setLens("patch-ci")}
                    className="cursor-pointer transition-opacity hover:opacity-85"
                    title={t("studio.conflictWorkbenchTip")}
                  >
                    <QuietBadge tone="scarlet" dot>
                      {t("studio.mergeConflict")}
                    </QuietBadge>
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setLens("patch-ci")}
                  className="cursor-pointer transition-opacity hover:opacity-85"
                  title={t("studio.ciDetailTip")}
                >
                  <QuietBadge tone={ct} dot className="font-mono-code">
                    {ciPillLabel}
                  </QuietBadge>
                </button>
                {renderApprovalBadge()}
              </div>
            </div>

            <div className="flex shrink-0 items-center gap-1.5">
              <Tooltip content={t("studio.copyLink")}>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={handleCopyShareLink}
                  aria-label={t("studio.copyLink")}
                >
                  {copiedLink ? (
                    <Check className="h-4 w-4 text-[var(--tone-emerald-fg)]" />
                  ) : (
                    <Link2 className="h-4 w-4" />
                  )}
                </Button>
              </Tooltip>

              <Tooltip content={t("studio.refreshPrTip")}>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  disabled={isRefreshBusy}
                  onClick={onRefreshFromGitHub}
                  aria-label={t("studio.refreshPrAria")}
                >
                  <RefreshCw className={`h-4 w-4 ${isRefreshBusy ? "animate-spin" : ""}`} />
                </Button>
              </Tooltip>

              <Tooltip
                content={
                  pr.draft
                    ? t("prs.draftDisabledTooltip")
                    : t("studio.startReviewTip")
                }
              >
                <span>
                  <Button
                    type="button"
                    variant={pr.draft ? "secondary" : "default"}
                    size="sm"
                    disabled={isReviewBusy || pr.draft || !pr.can_start_review}
                    onClick={onStartOrReReview}
                  >
                    {isReviewBusy ? (
                      <MatrixLoader label={t("studio.startingReview")} />
                    ) : (
                      <>
                        {pr.draft ? <Lock className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
                        <span>{t("studio.startAiReview")}</span>
                      </>
                    )}
                  </Button>
                </span>
              </Tooltip>

              {renderApproveControl()}
              {renderMergeControl()}
            </div>
          </div>

          {/* Row 2: 4 Lens Tabs + Compact Branch Meta & Shortcuts */}
          <div className="flex items-center justify-between gap-3">
            <SpringTabs<StudioLens>
              layoutId="studio-unreviewed-lens"
              variant="underline"
              value={lens}
              onChange={setLens}
              options={[
                {
                  id: "walkthrough",
                  label: t("studio.tabOverview"),
                  icon: <FileText className="h-4 w-4" />,
                },
                {
                  id: "diff",
                  label: t("studio.tabDiff"),
                  count: diffSections.length || undefined,
                  icon: <Code2 className="h-4 w-4" />,
                },
                {
                  id: "timeline",
                  label: t("studio.tabTimeline"),
                  count: timelineCount || undefined,
                  icon: <MessageSquare className="h-4 w-4" />,
                },
                {
                  id: "patch-ci",
                  label: t("studio.tabPatchCi"),
                  count:
                    ciFailingCount +
                      (pr.has_conflict ? Math.max(1, prConflicts.length) : prConflicts.length) ||
                    undefined,
                  icon:
                    ciFailingCount > 0 || pr.has_conflict ? (
                      <XCircle className="h-4 w-4 text-[var(--tone-rose-fg)]" />
                    ) : ciOverall === "success" ? (
                      <CheckCircle2 className="h-4 w-4 text-[var(--tone-emerald-fg)]" />
                    ) : (
                      <Clock className="h-4 w-4 text-[var(--tone-amber-fg)]" />
                    ),
                },
              ]}
            />

            <div className="flex shrink-0 items-center gap-2 pb-1.5">
              <span className="hidden items-center gap-1.5 font-mono-code text-xs text-muted-foreground xl:inline-flex">
                <span>@{pr.author_login}</span>
                <span>·</span>
                <GitBranch className="h-3 w-3" />
                <span className="max-w-[200px] truncate">{`${pr.head_branch} → ${pr.base_branch}`}</span>
                {(pr.additions > 0 || pr.deletions > 0) && (
                  <>
                    <span>·</span>
                    <span className="text-[var(--tone-emerald-fg)]">+{pr.additions}</span>
                    <span className="text-[var(--tone-rose-fg)]">-{pr.deletions}</span>
                  </>
                )}
              </span>

              {pr.html_url && (
                <a
                  href={pr.html_url}
                  target="_blank"
                  rel="noreferrer"
                  className="hidden items-center gap-1 text-xs text-muted-foreground hover:text-foreground sm:inline-flex"
                >
                  <span>{getForgeDisplayName(pr)}</span>
                  <ExternalLink className="h-3 w-3" />
                </a>
              )}

              <Tooltip content={`${t("studio.shortcutsBtn")} (?)`}>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={() => setShortcutsOpen(true)}
                  aria-label={t("studio.shortcutsBtn")}
                >
                  <Keyboard className="h-4 w-4" />
                </Button>
              </Tooltip>
            </div>
          </div>
        </header>

        <div className="min-h-0 flex-1 overflow-y-auto">
          {lens === "walkthrough" && (
            <div className="mx-auto max-w-[1160px] space-y-5 px-7 py-6">
              {pr.has_conflict && pr.state === "open" && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] px-5 py-3.5">
                  <div className="flex items-center gap-2.5 text-[13.5px] font-medium text-[var(--tone-rose-fg)]">
                    <AlertTriangle className="h-4 w-4 shrink-0" />
                    <span>
                      {t("studio.conflictBannerPrefix", { branch: pr.base_branch })}
                      {prConflicts.length > 0
                        ? t("studio.conflictBannerHasDraft")
                        : t("studio.conflictBannerNoDraft")}
                    </span>
                  </div>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={() => setLens("patch-ci")}
                  >
                    <GitMerge className="h-3.5 w-3.5" />
                    <span>
                      {prConflicts.length > 0
                        ? t("studio.viewDraft")
                        : t("studio.resolveConflict")}
                    </span>
                  </Button>
                </div>
              )}

              {ciActionRequiredCount > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--tone-amber-border)] bg-[var(--tone-amber-bg)] px-5 py-3.5">
                  <div className="flex items-center gap-2.5 text-[13.5px] font-medium text-[var(--tone-amber-fg)]">
                    <Clock className="h-4 w-4 shrink-0" />
                    <span>
                      {t("studio.firstTimeCiBanner", { count: ciActionRequiredCount })}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    {pr.user_has_github_merge_permission && (
                      <Button
                        type="button"
                        variant="default"
                        size="sm"
                        disabled={isApprovingCI}
                        onClick={onApproveCI}
                      >
                        <Play className="h-3.5 w-3.5" />
                        <span>
                          {isApprovingCI
                            ? t("studio.approvingShort")
                            : t("studio.approveAndRunCi")}
                        </span>
                      </Button>
                    )}
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      onClick={() => setLens("patch-ci")}
                    >
                      <span>{t("studio.viewWorkflows")}</span>
                    </Button>
                  </div>
                </div>
              )}

              {ciFailingCount > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] px-5 py-3.5">
                  <div className="flex items-center gap-2.5 text-[13.5px] font-medium text-[var(--tone-rose-fg)]">
                    <XCircle className="h-4 w-4 shrink-0" />
                    <span>
                      {t("studio.ciFailBanner", { count: ciFailingCount })}
                      {effectiveCi?.ai_diagnosis?.status === "COMPLETED"
                        ? t("studio.ciFailDiagDone")
                        : t("studio.ciFailDiagRunning")}
                    </span>
                  </div>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={() => setLens("patch-ci")}
                  >
                    <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                    <span>{t("studio.viewCiAndDiag")}</span>
                  </Button>
                </div>
              )}

              <PRSemanticDigestCard
                digest={effectiveDigest}
                isRefreshing={isRefreshingDigest}
                onRefresh={onRegenerateDigest}
                onJumpToFile={(fp) => {
                  setFocusFile(fp);
                  setLens("diff");
                }}
              />

              {pr.body ? (
                <div className="surface-card rounded-xl p-5">
                  <div className="mb-3 flex items-center justify-between gap-2 border-b border-border pb-3">
                    <span className="text-[14px] font-semibold text-foreground">
                      {t("studio.authorPrDesc")}
                    </span>
                    <span className="font-mono-code text-xs text-muted-foreground">
                      @{pr.author_login}
                    </span>
                  </div>
                  <RichMarkdown content={pr.body} />
                </div>
              ) : (
                <div className="surface-card rounded-xl p-6 text-center text-sm text-muted-foreground">
                  {t("studio.noPrDescHint")}
                </div>
              )}
            </div>
          )}

          {lens === "diff" && (
            <DiffReviewPanel
              rawDiff={rawDiffToRender}
              findings={[]}
              selectedIds={[]}
              viewerLogin={user?.github_login}
              canMarkFalsePositive={canMarkFalsePositive}
              readOnlyPreview
              onToggleSelect={() => {}}
              onSelectBatch={() => {}}
              onPublishSelected={() => {}}
              onCreateManualFinding={onCreateManualFinding}
              isPublishing={false}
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
              onJumpToFile={(fp) => {
                setFocusFile(fp);
                setLens("diff");
              }}
              onReplyThread={onReplyThread}
              onResolveThread={onResolveThread}
              onDraftThreadReply={onDraftThreadReply}
            />
          )}

          {lens === "patch-ci" && (
            <ConflictsStudio
              pr={pr}
              conflicts={prConflicts}
              activeReview={null}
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
        <KeyboardShortcutsModal
          open={shortcutsOpen}
          onClose={() => setShortcutsOpen(false)}
        />
      </div>
    );
  }

  /* ────────────────────────────────────────────────────────────────────────
   * CASE B: REVIEWED PULL REQUEST (`detail !== null`)
   * ──────────────────────────────────────────────────────────────────────── */
  const isRunActive = detail.status === "QUEUED" || detail.status === "RUNNING";
  const isRunFailed = detail.status === "FAILED";
  const isRunCancelled = detail.status === "CANCELLED";
  const isCancellingReview = busyAction === `cancel-review-${detail.id}`;
  const verdict = getVerdictMeta(detail.merge_verdict, locale);
  const ws = detail.workspace || pr.workspace;
  const wsTone = workspaceTone(ws?.status);
  const ct = ciTone(ciOverall);

  const hasConflict = Boolean(pr.has_conflict || ws?.has_conflict || prConflicts.length > 0);
  const failingCiCount = ciFailingCount;
  const patchAndCiCount = prConflicts.length + failingCiCount;
  const latestTraceTitle =
    detail.traces.length > 0 ? detail.traces[detail.traces.length - 1]?.title : null;

  const handledFindingsCount = pr.total_findings_count - pr.open_findings_count;
  const pendingPublishIds = detail.findings
    .filter((f) => f.status === "PENDING" && f.resolution_status !== "FALSE_POSITIVE")
    .map((f) => f.id);
  const summaryPublished = Boolean(
    detail.published_at || detail.findings.some((f) => f.status === "PUBLISHED")
  );
  const publishedByLogin =
    detail.published_by_login ||
    detail.findings.find((f) => f.published_by_login)?.published_by_login ||
    null;
  const isAutoDraft = Boolean(
    !isRunActive &&
      !isRunFailed &&
      !isRunCancelled &&
      !summaryPublished &&
      detail.trigger_source?.startsWith("auto_")
  );

  const openFileInDiff = (filePath?: string | null) => {
    setLens("diff");
    if (filePath) setFocusFile(filePath);
    if (typeof window !== "undefined" && window.innerWidth < 1640) {
      onSetTraceDrawerOpen(false);
    }
  };

  const runHistory = pr.run_history || [];
  const activeRunIdx = runHistory.findIndex((r) => r.id === detail.id);
  const activeRunNumber =
    activeRunIdx >= 0 ? runHistory.length - activeRunIdx : pr.runs_count || 1;

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col lg:flex-row lg:overflow-hidden">
      {/* Main PR Canvas */}
      <div className="flex min-w-0 flex-1 flex-col lg:h-full lg:overflow-hidden">
        {/* Slimmed 2-Row Operate Header (~40% less vertical chrome) */}
        <header className="shrink-0 border-b border-border bg-background px-6 pb-0 pt-3">
          {/* Row 1: Back + #PR Title + Key Status Badges + Copy Link + Run Meta Popover + Primary Actions */}
          <div className="flex items-center justify-between gap-3 pb-2.5">
            <div className="flex min-w-0 flex-1 items-center gap-2 text-[13px] text-muted-foreground">
              <Tooltip content="Pull Requests">
                <button
                  type="button"
                  onClick={onBackToDirectory}
                  aria-label="Pull Requests"
                  className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-accent hover:text-foreground cursor-pointer"
                >
                  <ArrowLeft className="h-4 w-4" />
                </button>
              </Tooltip>

              <PRStateIcon pr={pr} />

              <span className="shrink-0 font-mono-code text-xs font-medium text-muted-foreground">
                {formatPrNumber(pr)}
              </span>

              <h1
                title={pr.title}
                className="min-w-0 truncate text-[15.5px] font-semibold tracking-[-0.02em] text-foreground"
              >
                {pr.title}
              </h1>

              <div className="hidden shrink-0 items-center gap-1.5 md:flex">
                {pr.state === "merged" ? (
                  <QuietBadge tone="emerald" dot>
                    {t("studio.mergedByBadge", {
                      login: pr.merged_by_login || "maintainer",
                    })}
                  </QuietBadge>
                ) : isRunActive ? (
                  <QuietBadge tone="cobalt" dot pulse>
                    {t("studio.reviewing")}
                  </QuietBadge>
                ) : isRunFailed ? (
                  <QuietBadge tone="scarlet" dot>
                    {t("studio.reviewFailed")}
                  </QuietBadge>
                ) : isRunCancelled ? (
                  <QuietBadge tone="amber" dot>
                    {t("studio.statusCancelled")}
                  </QuietBadge>
                ) : (
                  <QuietBadge tone={verdict.tone} dot>
                    {verdict.label}
                  </QuietBadge>
                )}

                {pr.has_conflict && pr.state === "open" && (
                  <button
                    type="button"
                    onClick={() => setLens("patch-ci")}
                    className="cursor-pointer transition-opacity hover:opacity-85"
                    title={t("studio.conflictWorkbenchTip")}
                  >
                    <QuietBadge tone="scarlet" dot>
                      {t("studio.mergeConflict")}
                    </QuietBadge>
                  </button>
                )}

                <button
                  type="button"
                  onClick={() => setLens("patch-ci")}
                  className="cursor-pointer transition-opacity hover:opacity-85"
                  title={t("studio.ciDetailTip")}
                >
                  <QuietBadge tone={ct} dot className="font-mono-code">
                    {ciPillLabel}
                  </QuietBadge>
                </button>

                {renderApprovalBadge()}

                {detail.sandbox_mode_used === "readonly_no_sandbox" && (
                  <span title={t("studio.readonlyTooltip")}>
                    <QuietBadge tone="amber">{t("studio.readonlyBadge")}</QuietBadge>
                  </span>
                )}
              </div>
            </div>

            {/* Right Action Cluster: Copy Link + Consolidated Run Meta Popover + Primary Actions */}
            <div className="flex shrink-0 items-center gap-1.5">
              <Tooltip content={`${t("studio.copyLink")} (c)`}>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={handleCopyShareLink}
                  aria-label={t("studio.copyLink")}
                >
                  {copiedLink ? (
                    <Check className="h-4 w-4 text-[var(--tone-emerald-fg)]" />
                  ) : (
                    <Link2 className="h-4 w-4" />
                  )}
                </Button>
              </Tooltip>

              {/* Export Review Report Menu (Markdown / SARIF 2.1.0 / JSON) */}
              {!isRunActive && (
                <Popover open={exportOpen} onOpenChange={setExportOpen}>
                  <Tooltip content={t("studio.exportTitle")}>
                    <PopoverTrigger asChild>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={t("studio.exportBtn")}
                      >
                        <Download className="h-4 w-4" />
                      </Button>
                    </PopoverTrigger>
                  </Tooltip>
                  <PopoverContent align="end" className="w-[240px] p-1.5">
                    <div className="px-2 py-1.5 text-[11px] font-medium text-muted-foreground">
                      {t("studio.exportTitle")}
                    </div>
                    <div className="space-y-0.5">
                      <button
                        type="button"
                        disabled={exportingFmt !== null}
                        onClick={() => void handleExportReview("markdown", false)}
                        className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-foreground transition-colors hover:bg-accent disabled:opacity-50 cursor-pointer"
                      >
                        <FileText className="h-3.5 w-3.5 text-muted-foreground" />
                        <span>{t("studio.exportMd")}</span>
                      </button>
                      <button
                        type="button"
                        disabled={exportingFmt !== null}
                        onClick={() => void handleExportReview("sarif", false)}
                        className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-foreground transition-colors hover:bg-accent disabled:opacity-50 cursor-pointer"
                      >
                        <ShieldCheck className="h-3.5 w-3.5 text-muted-foreground" />
                        <span>{t("studio.exportSarif")}</span>
                      </button>
                      <button
                        type="button"
                        disabled={exportingFmt !== null}
                        onClick={() => void handleExportReview("json", false)}
                        className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-foreground transition-colors hover:bg-accent disabled:opacity-50 cursor-pointer"
                      >
                        <Code2 className="h-3.5 w-3.5 text-muted-foreground" />
                        <span>{t("studio.exportJson")}</span>
                      </button>
                      <div className="my-1 border-t border-border" />
                      <button
                        type="button"
                        disabled={exportingFmt !== null}
                        onClick={() => void handleExportReview("json", true)}
                        className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-muted-foreground transition-colors hover:bg-accent hover:text-foreground disabled:opacity-50 cursor-pointer"
                      >
                        <Download className="h-3.5 w-3.5" />
                        <span>{t("studio.exportJsonAll")}</span>
                      </button>
                    </div>
                  </PopoverContent>
                </Popover>
              )}

              {/* Consolidated Run Meta Popover (Cost + Sandbox TTL + Run History + Refresh) */}
              <Popover open={runMetaOpen} onOpenChange={setRunMetaOpen}>
                <PopoverTrigger asChild>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    title={t("studio.runMetaTitle")}
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5 text-muted-foreground" />
                    <span className="hidden sm:inline">{t("studio.runMeta")}</span>
                    {detail.token_usage &&
                      typeof detail.token_usage.estimated_cost_usd === "number" &&
                      detail.token_usage.estimated_cost_usd > 0 && (
                        <span className="hidden font-mono-code tabular-nums text-[11px] text-muted-foreground xl:inline">
                          · ${detail.token_usage.estimated_cost_usd.toFixed(3)}
                        </span>
                      )}
                  </Button>
                </PopoverTrigger>
                <PopoverContent align="end" className="w-[340px] max-h-[75vh] overflow-y-auto">
                  <div className="space-y-4 text-[13px]">
                    <div className="flex items-center justify-between border-b border-border pb-2.5">
                      <span className="font-semibold text-foreground">
                        {t("studio.runMetaTitle")}
                      </span>
                      {pr.state === "open" && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          disabled={isRefreshBusy}
                          onClick={onRefreshFromGitHub}
                        >
                          <RefreshCw
                            className={`h-3 w-3 ${isRefreshBusy ? "animate-spin" : ""}`}
                          />
                          <span>{t("common.sync")}</span>
                        </Button>
                      )}
                    </div>

                    {/* Run History */}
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
                                className={`flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-xs transition-colors cursor-pointer ${
                                  isCur
                                    ? "bg-accent font-medium text-foreground"
                                    : "bg-secondary/40 text-muted-foreground hover:bg-accent/60 hover:text-foreground"
                                }`}
                              >
                                <span className="flex items-center gap-2 font-mono-code">
                                  <StatusDot tone={vm.tone} />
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

                    {/* Token & Cost Breakdown */}
                    {detail.token_usage && (detail.token_usage.total_tokens || 0) > 0 && (
                      <div className="space-y-2 border-t border-border/70 pt-3">
                        <div className="flex items-center justify-between">
                          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-foreground">
                            <Coins className="h-3.5 w-3.5 text-muted-foreground" />
                            {t("studio.tokenCostTitle")}
                          </span>
                          <span className="font-mono-code tabular-nums text-xs font-semibold text-foreground">
                            {typeof detail.token_usage.estimated_cost_usd === "number"
                              ? `$${detail.token_usage.estimated_cost_usd.toFixed(3)}`
                              : ""}
                            {locale !== "en-US" &&
                            typeof detail.token_usage.estimated_cost_cny === "number"
                              ? ` (≈ ¥${detail.token_usage.estimated_cost_cny.toFixed(2)})`
                              : ""}
                          </span>
                        </div>

                        <div className="space-y-1 rounded-lg border border-border bg-muted/40 p-2.5 text-xs text-muted-foreground">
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
                              {formatCompactTokens(
                                detail.token_usage.uncached_input_tokens || 0
                              )}{" "}
                              /{" "}
                              {formatCompactTokens(
                                detail.token_usage.cached_input_tokens || 0
                              )}{" "}
                              ({Math.round((detail.token_usage.cache_hit_rate || 0) * 100)}%)
                            </span>
                          </div>
                          <div className="flex justify-between">
                            <span>{t("studio.outputWithReasoning")}</span>
                            <span className="font-mono-code tabular-nums text-foreground">
                              {formatCompactTokens(detail.token_usage.output_tokens || 0)} (
                              {formatCompactTokens(
                                detail.token_usage.reasoning_tokens || 0
                              )}
                              )
                            </span>
                          </div>
                        </div>

                        {detail.token_usage.by_model &&
                          Object.keys(detail.token_usage.by_model).length > 0 && (
                            <div className="space-y-1">
                              {Object.entries(detail.token_usage.by_model).map(
                                ([m, stat]) => (
                                  <div
                                    key={m}
                                    className="flex items-center justify-between rounded-md bg-secondary/50 px-2.5 py-1 text-[11px]"
                                  >
                                    <span className="truncate font-mono-code text-foreground">
                                      {m}
                                    </span>
                                    <span className="shrink-0 font-mono-code tabular-nums text-muted-foreground">
                                      {stat.calls}x ·{" "}
                                      {formatCompactTokens(stat.total_tokens)} · $
                                      {stat.estimated_cost_usd.toFixed(3)}
                                    </span>
                                  </div>
                                )
                              )}
                            </div>
                          )}
                      </div>
                    )}

                    {/* Sandbox Workspace TTL & Controls */}
                    {ws && canManageWorkspace && (
                      <div className="space-y-2 border-t border-border/70 pt-3">
                        <div className="flex items-center justify-between">
                          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-foreground">
                            <Box className="h-3.5 w-3.5 text-muted-foreground" />
                            {t("studio.workspaceTitle")}
                          </span>
                          <QuietBadge tone={wsTone} dot>
                            {ws.status}
                          </QuietBadge>
                        </div>
                        <div className="space-y-1 rounded-lg border border-border bg-muted/40 p-2.5 text-xs text-muted-foreground">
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
                                type="button"
                                variant="secondary"
                                size="xs"
                                className="flex-1"
                                disabled={busyAction === "ws-suspend"}
                                onClick={() => onWorkspaceAction(ws.id, "suspend")}
                              >
                                <PauseCircle className="h-3 w-3" /> {t("studio.suspend")}
                              </Button>
                            )}
                            <Button
                              type="button"
                              variant="destructive"
                              size="xs"
                              className="flex-1"
                              disabled={busyAction === "ws-destroy"}
                              onClick={() => onWorkspaceAction(ws.id, "destroy")}
                            >
                              <Trash2 className="h-3 w-3" /> {t("studio.destroy")}
                            </Button>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </PopoverContent>
              </Popover>

              {/* Cancel Active Review OR Re-Review Button */}
              {isRunActive && onCancelReview ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={isCancellingReview}
                  onClick={() => onCancelReview(detail.id)}
                  className="border-[var(--tone-rose-border)] text-[var(--tone-rose-fg)] hover:bg-[var(--tone-rose-bg)]"
                >
                  <Square className="h-3 w-3 fill-current" />
                  <span>
                    {isCancellingReview
                      ? t("studio.cancelling")
                      : t("studio.cancelReview")}
                  </span>
                </Button>
              ) : (
                pr.state === "open" && (
                  <Tooltip content={pr.re_review_gate_reason}>
                    <span>
                      <Button
                        type="button"
                        variant={pr.can_re_review ? "default" : "secondary"}
                        size="sm"
                        disabled={!pr.can_re_review || isReviewBusy}
                        onClick={onStartOrReReview}
                      >
                        {pr.can_re_review ? (
                          <>
                            <RefreshCw
                              className={`h-3.5 w-3.5 ${isReviewBusy ? "animate-spin" : ""}`}
                            />
                            <span>
                              {isReviewBusy ? t("prs.reviewing") : t("prs.reReview")}
                            </span>
                          </>
                        ) : (
                          <>
                            <Lock className="h-3.5 w-3.5 text-muted-foreground" />
                            <span>
                              {pr.total_findings_count > 0
                                ? t("studio.reReviewProgress", {
                                    handled: handledFindingsCount,
                                    total: pr.total_findings_count,
                                  })
                                : t("prs.reReview")}
                            </span>
                          </>
                        )}
                      </Button>
                    </span>
                  </Tooltip>
                )
              )}

              {/* Human PR Approve & Strictly Gated Merge Controls */}
              {renderApproveControl()}
              {renderMergeControl()}
            </div>
          </div>

          {/* Row 2: 4 Focused Tabs + Compact Branch Meta + Shortcuts + AI Assistant */}
          <div className="flex items-center justify-between gap-3">
            <SpringTabs<StudioLens>
              layoutId="studio-lens-underline"
              variant="underline"
              value={lens}
              onChange={(next) => {
                setLens(next);
                if (next === "diff" && typeof window !== "undefined" && window.innerWidth < 1640) {
                  onSetTraceDrawerOpen(false);
                }
              }}
              options={[
                {
                  id: "walkthrough",
                  label: t("studio.tabReport"),
                  count:
                    !isRunActive && detail.findings.length
                      ? detail.findings.length
                      : undefined,
                  icon: <FileText className="h-4 w-4" />,
                },
                {
                  id: "diff",
                  label: t("studio.tabDiff"),
                  count: diffSections.length || undefined,
                  icon: <Code2 className="h-4 w-4" />,
                },
                {
                  id: "timeline",
                  label: t("studio.tabTimeline"),
                  count: timelineCount || undefined,
                  icon: <MessageSquare className="h-4 w-4" />,
                },
                {
                  id: "patch-ci",
                  label: t("studio.tabPatchCi"),
                  count: patchAndCiCount || undefined,
                  icon:
                    failingCiCount > 0 ? (
                      <XCircle className="h-4 w-4 text-[var(--tone-rose-fg)]" />
                    ) : (
                      <GitMerge className="h-4 w-4" />
                    ),
                },
              ]}
            />

            <div className="flex shrink-0 items-center gap-2 pb-1.5">
              <span className="hidden items-center gap-1.5 font-mono-code text-xs text-muted-foreground xl:inline-flex">
                <span>@{pr.author_login}</span>
                <span>·</span>
                <span className="max-w-[190px] truncate">{`${pr.head_branch} → ${pr.base_branch}`}</span>
                <span>·</span>
                <span className="text-[var(--tone-emerald-fg)]">+{pr.additions}</span>
                <span className="text-[var(--tone-rose-fg)]">-{pr.deletions}</span>
              </span>

              {pr.html_url && (
                <a
                  href={pr.html_url}
                  target="_blank"
                  rel="noreferrer"
                  className="hidden items-center gap-1 text-xs text-muted-foreground hover:text-foreground sm:inline-flex"
                >
                  <span>{getForgeDisplayName(pr)}</span>
                  <ExternalLink className="h-3 w-3" />
                </a>
              )}

              <Tooltip content={`${t("studio.shortcutsBtn")} (?)`}>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={() => setShortcutsOpen(true)}
                  aria-label={t("studio.shortcutsBtn")}
                >
                  <Keyboard className="h-4 w-4" />
                </Button>
              </Tooltip>

              <Button
                type="button"
                variant={traceDrawerOpen ? "secondary" : "outline"}
                size="sm"
                onClick={onToggleTraceDrawer}
              >
                <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                <span>{t("studio.aiAssistant")}</span>
              </Button>
            </div>
          </div>
        </header>

        {/* Scrollable Content */}
        <div className="min-h-0 flex-1 overflow-y-auto">
          {lens === "walkthrough" && (
            <div className="mx-auto max-w-[1440px] px-7 py-6">
              <div
                className={
                  traceDrawerOpen
                    ? "grid grid-cols-1 gap-6"
                    : "grid grid-cols-1 items-start gap-6 xl:grid-cols-12"
                }
              >
                {/* Left Column: Semantic PR Comprehension (AI Digest + Author's PR Description) */}
                <aside
                  className={
                    traceDrawerOpen
                      ? "min-w-0 space-y-5"
                      : "min-w-0 space-y-5 xl:sticky xl:top-6 xl:col-span-5 xl:max-h-[calc(100vh-195px)] xl:overflow-y-auto"
                  }
                >
                  <PRSemanticDigestCard
                    digest={effectiveDigest}
                    isRefreshing={isRefreshingDigest}
                    onRefresh={onRegenerateDigest}
                    onJumpToFile={openFileInDiff}
                  />

                  <section className="surface-card rounded-xl p-5">
                    <div className="mb-3 flex items-center justify-between gap-2 border-b border-border pb-3">
                      <h2 className="text-[14px] font-semibold text-foreground">
                        {t("studio.authorPrDesc")}
                      </h2>
                      <span className="font-mono-code text-xs text-muted-foreground">
                        @{pr.author_login}
                      </span>
                    </div>
                    {pr.body || detail.pr_body ? (
                      <div className="text-sm leading-relaxed">
                        <RichMarkdown content={pr.body || detail.pr_body} />
                      </div>
                    ) : (
                      <p className="py-4 text-sm text-muted-foreground">
                        {t("studio.noPrDesc")}
                      </p>
                    )}
                  </section>
                </aside>

                {/* Right Column: AI Review Status, Verdict, Issues & Full Report */}
                <div
                  className={
                    traceDrawerOpen
                      ? "min-w-0 space-y-6"
                      : "min-w-0 space-y-6 xl:col-span-7"
                  }
                >
                  {isRunActive && (
                    <div className="surface-card space-y-3 rounded-xl border-[var(--ai-accent-border)] bg-[var(--ai-accent-soft)]/35 px-5 py-5">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <MatrixLoader
                          label={t("studio.runningMessage")}
                          showElapsed
                        />
                        <div className="flex items-center gap-2">
                          {!traceDrawerOpen && (
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              onClick={() => onSetTraceDrawerOpen(true)}
                            >
                              {t("studio.viewLiveTrace")}
                            </Button>
                          )}
                          {onCancelReview && (
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              disabled={isCancellingReview}
                              onClick={() => onCancelReview(detail.id)}
                              className="border-[var(--tone-rose-border)] text-[var(--tone-rose-fg)] hover:bg-[var(--tone-rose-bg)]"
                            >
                              <Square className="h-3 w-3 fill-current" />
                              <span>
                                {isCancellingReview
                                  ? t("studio.cancelling")
                                  : t("studio.cancelReview")}
                              </span>
                            </Button>
                          )}
                        </div>
                      </div>
                      {latestTraceTitle && (
                        <div className="rounded-lg border border-border/70 bg-background/70 px-3.5 py-2 font-mono-code text-xs text-muted-foreground">
                          {t("studio.currentProgress", { title: latestTraceTitle })}
                        </div>
                      )}
                    </div>
                  )}

                  {isRunFailed && (
                    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] px-5 py-4 text-[13px] text-[var(--tone-rose-fg)]">
                      <div>
                        <div className="font-semibold">{t("studio.runFailedTitle")}</div>
                        {detail.error_message && (
                          <p className="mt-1 font-mono-code text-xs opacity-90">
                            {detail.error_message}
                          </p>
                        )}
                      </div>
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        disabled={isReviewBusy || pr.draft}
                        onClick={onStartOrReReview}
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                        <span>{t("studio.retryReview")}</span>
                      </Button>
                    </div>
                  )}

                  {isRunCancelled && (
                    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--tone-amber-border)] bg-[var(--tone-amber-bg)] px-5 py-4 text-[13px] text-[var(--tone-amber-fg)]">
                      <div>
                        <div className="font-semibold">{t("studio.cancelledTitle")}</div>
                        <p className="mt-1 text-xs opacity-90">
                          {detail.error_message || t("studio.cancelledDesc")}
                        </p>
                      </div>
                      {pr.state === "open" && (
                        <Button
                          type="button"
                          variant="secondary"
                          size="sm"
                          disabled={isReviewBusy || pr.draft}
                          onClick={onStartOrReReview}
                        >
                          <RefreshCw className="h-3.5 w-3.5" />
                          <span>{t("studio.retryReview")}</span>
                        </Button>
                      )}
                    </div>
                  )}

                  {/* Single Concise Verdict & Action Banner — ONLY shown once review actually completed! */}
                  {!isRunActive && !isRunFailed && !isRunCancelled && (
                    <div className="surface-card flex flex-col gap-3 rounded-xl px-5 py-4">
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

                        <div className="space-y-1">
                          <div className="flex flex-wrap items-center gap-2.5">
                            <span className="text-base font-semibold text-foreground">
                              {pr.state === "merged"
                                ? t("studio.mergedHeadline", {
                                    login: pr.merged_by_login || "maintainer",
                                  })
                                : verdict.label}
                            </span>

                            {pr.total_findings_count > 0 && (
                              <span className="text-[13px] text-muted-foreground">
                                {t("studio.handledFindings", {
                                  handled: handledFindingsCount,
                                  total: pr.total_findings_count,
                                })}
                              </span>
                            )}

                            {isAutoDraft && (
                              <QuietBadge tone="cobalt">
                                {t("studio.autoDraftBadge")}
                              </QuietBadge>
                            )}

                            {summaryPublished && publishedByLogin && (
                              <QuietBadge tone="emerald" dot>
                                {t("studio.submittedForgeBadge", {
                                  login: publishedByLogin,
                                  forge: getForgeDisplayName(pr),
                                })}
                              </QuietBadge>
                            )}

                            {hasConflict && pr.state === "open" && (
                              <QuietBadge tone="scarlet">
                                {t("studio.hasConflictBadge")}
                              </QuietBadge>
                            )}

                            {failingCiCount > 0 && pr.state === "open" && (
                              <button
                                type="button"
                                onClick={() => setLens("patch-ci")}
                                className="cursor-pointer"
                              >
                                <QuietBadge tone="scarlet">
                                  {t("studio.ciFailedBadge", { count: failingCiCount })}
                                </QuietBadge>
                              </button>
                            )}
                          </div>

                          <p className="text-[13.5px] text-muted-foreground">
                            {pr.state === "merged"
                              ? t("studio.mergedArchiveDesc")
                              : pr.can_merge
                                ? pr.merge_gate_reason
                                : pr.total_findings_count > 0 && !pr.can_re_review
                                  ? pr.re_review_gate_reason
                                  : verdict.desc}
                          </p>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-2 border-t border-border/60 pt-3">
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
                              <span className="inline-flex items-center gap-1 rounded-md border border-border bg-secondary/70 px-2 py-1 font-mono-code text-[11px] text-muted-foreground">
                                <Globe className="h-3 w-3" />
                                <span>
                                  {(detail.review_language_used ||
                                    detail.repo_review_language) === "zh"
                                    ? t("studio.publishLangZh")
                                    : t("studio.publishLangEn")}
                                </span>
                              </span>
                            </Tooltip>
                            <Tooltip
                              content={t("studio.publishTooltip", {
                                login: user?.github_login || "me",
                              })}
                            >
                              <Button
                                type="button"
                                variant="default"
                                size="sm"
                                disabled={busyAction === "publish"}
                                onClick={() => onPublishSelected("COMMENT")}
                              >
                                <Send className="h-3.5 w-3.5" />
                                <span>
                                  {busyAction === "publish"
                                    ? t("studio.publishing")
                                    : t("studio.publishBtn", {
                                        login: user?.github_login || "me",
                                      })}
                                </span>
                              </Button>
                            </Tooltip>
                          </>
                        )}

                        {(hasConflict || failingCiCount > 0) && (
                          <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            onClick={() => setLens("patch-ci")}
                          >
                            <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                            <span>
                              {failingCiCount > 0
                                ? t("studio.diagnoseCi")
                                : t("studio.viewConflictPatch")}
                            </span>
                          </Button>
                        )}

                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => setLens("diff")}
                        >
                          <Code2 className="h-3.5 w-3.5" />
                          <span>{t("studio.viewDiff")}</span>
                        </Button>
                      </div>
                    </div>
                  )}

                  {/* Immediately Visible Issues List */}
                  {detail.findings.length > 0 && (
                    <section className="space-y-3.5">
                      <div className="flex items-center justify-between">
                        <h2 className="text-[15px] font-semibold text-foreground">
                          {t("studio.findingsSectionTitle", {
                            count: detail.findings.length,
                          })}
                        </h2>

                        {pendingPublishIds.length > 0 && (
                          <button
                            type="button"
                            onClick={() =>
                              onSelectFindingBatch(
                                selectedFindingIds.length === pendingPublishIds.length
                                  ? []
                                  : pendingPublishIds
                              )
                            }
                            className="text-[13px] text-muted-foreground hover:text-foreground cursor-pointer"
                          >
                            {selectedFindingIds.length === pendingPublishIds.length
                              ? t("diff.deselectAll")
                              : t("studio.selectAllPending", {
                                  count: pendingPublishIds.length,
                                })}
                          </button>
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
                    <section className="surface-card rounded-xl p-6">
                      <h2 className="mb-3 border-b border-border pb-3 text-[15px] font-semibold text-foreground">
                        {t("studio.summaryTitle")}
                      </h2>
                      <div className="text-sm leading-relaxed">
                        <RichMarkdown content={detail.summary_markdown} />
                      </div>
                    </section>
                  )}

                  {/* Batch Publish Dock right inside Overview too! */}
                  <FloatingSelectionDock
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
              findings={detail.findings}
              selectedIds={selectedFindingIds}
              viewerLogin={user?.github_login}
              hasPersonalPat={Boolean(user?.has_personal_pat)}
              summaryPublished={summaryPublished}
              publishedByLogin={publishedByLogin}
              canMarkFalsePositive={canMarkFalsePositive}
              onToggleSelect={onToggleSelectFinding}
              onSelectBatch={onSelectFindingBatch}
              onPublishSelected={onPublishSelected}
              onOpenPatDialog={onOpenPatDialog}
              onResolveFinding={onResolveFinding}
              onEditFinding={onEditFinding}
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
      </div>

      {/* Collapsible Right AI Assistant & Trace Drawer */}
      <AnimatePresence initial={false}>
        {traceDrawerOpen && (
          <motion.div
            initial={{ width: 0, opacity: 0 }}
            animate={{ width: 372, opacity: 1 }}
            exit={{ width: 0, opacity: 0 }}
            transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
            className="w-full shrink-0 overflow-hidden border-t border-border lg:h-full lg:border-l lg:border-t-0"
          >
            <div className="h-full lg:w-[372px]">
              <TraceConsole
                reviewRunId={detail.id}
                initialTraces={detail.traces}
                rubricEvaluations={detail.rubric_evaluations}
                status={detail.status}
                isBusy={isReviewBusy || isAskBusy}
                onClose={onToggleTraceDrawer}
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
          </motion.div>
        )}
      </AnimatePresence>
      <KeyboardShortcutsModal
        open={shortcutsOpen}
        onClose={() => setShortcutsOpen(false)}
      />
    </div>
  );
}
