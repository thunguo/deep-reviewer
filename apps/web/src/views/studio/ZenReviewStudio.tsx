"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowLeft,
  Box,
  Check,
  ChevronDown,
  ChevronUp,
  Code2,
  Coins,
  Columns2,
  Download,
  ExternalLink,
  FileText,
  FlaskConical,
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
  PanelLeft,
  PauseCircle,
  Play,
  RefreshCw,
  Rows3,
  Send,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Square,
  Trash2,
  XCircle,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Drawer } from "@astryxdesign/core/Drawer";
import type { DropdownMenuOption } from "@astryxdesign/core/DropdownMenu";
import { Heading } from "@astryxdesign/core/Heading";
import {
  Layout,
  LayoutContent,
  LayoutHeader,
  LayoutPanel,
} from "@astryxdesign/core/Layout";
import { MoreMenu } from "@astryxdesign/core/MoreMenu";
import { Popover } from "@astryxdesign/core/Popover";
import { ResizeHandle, useResizable } from "@astryxdesign/core/Resizable";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { api } from "@/lib/api";
import {
  ciTone,
  formatCountdown,
  formatPrNumber,
  getForgeDisplayName,
  getVerdictMeta,
  workspaceTone,
} from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import type { StudioLensId, StudioTabId } from "@/lib/routes";
import type {
  ConflictItem,
  FindingResolutionStatus,
  PriorFindingVerificationItem,
  PullRequestItem,
  ReviewFindingItem,
  ReviewRunDetail,
  UserProfile,
  VerifiedFixPatchItem,
} from "@/lib/types";
import { useReviewKeyboard } from "@/hooks/useReviewKeyboard";
import type { CIDiagnosisResult } from "@/components/ConflictsStudio";
import { splitMultiFileDiff } from "@/components/DiffReviewPanel";
import { KeyboardShortcutsModal } from "@/components/KeyboardShortcutsModal";
import { AutofixDrawer } from "@/views/studio/AutofixDrawer";
import { ChecksActivityView } from "@/views/studio/ChecksActivityView";
import { CodeDiffStage } from "@/views/studio/CodeDiffStage";
import { CopilotSidePanel } from "@/views/studio/copilot/CopilotSidePanel";
import type { CopilotAskPayload } from "@/views/studio/copilot/copilotUtils";
import { ReviewNavigatorRail } from "@/views/studio/ReviewNavigatorRail";

interface ZenReviewStudioProps {
  pr: PullRequestItem;
  queuePrs: PullRequestItem[];
  detail: ReviewRunDetail | null;
  user?: UserProfile;
  conflicts: ConflictItem[];
  selectedFindingIds: string[];
  busyAction: string | null;
  traceDrawerOpen: boolean;
  activeLens: StudioLensId;
  activeTab: StudioTabId;
  onChangeLens: (lens: StudioLensId, subTab?: StudioTabId) => void;
  onSwitchPr: (prId: string) => void;
  ciDiagnosis?: CIDiagnosisResult | null;
  isDiagnosingCI?: boolean;
  isApprovingCI?: boolean;
  onBackToInbox: () => void;
  onToggleTraceDrawer: () => void;
  onSetTraceDrawerOpen: (open: boolean) => void;
  onSelectRunHistory: (runId: string) => void;
  onRefreshFromGitHub: () => void;
  onStartOrReReview: () => void;
  onCancelReview?: (runId: string) => void;
  onAskQuestion: (
    payload: CopilotAskPayload
  ) => Promise<{ answer_markdown: string; model?: string } | null>;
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

function toneToDot(
  tone: string
): "success" | "warning" | "error" | "accent" | "neutral" {
  if (tone === "emerald") return "success";
  if (tone === "amber") return "warning";
  if (tone === "scarlet" || tone === "rose") return "error";
  if (tone === "cobalt" || tone === "info") return "accent";
  return "neutral";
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

export function ZenReviewStudio({
  pr,
  queuePrs,
  detail,
  user,
  conflicts,
  selectedFindingIds,
  busyAction,
  traceDrawerOpen,
  activeLens,
  activeTab,
  onChangeLens,
  onSwitchPr,
  ciDiagnosis,
  isDiagnosingCI = false,
  isApprovingCI = false,
  onBackToInbox,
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
}: ZenReviewStudioProps) {
  const { locale, t } = useI18n();
  const [navRailOpen, setNavRailOpen] = useState(true);
  const [scopeMode, setScopeMode] = useState<"focused" | "all">("all");
  const [diffScope, setDiffScope] = useState<"full" | "delta">("full");
  const [diffMode, setDiffMode] = useState<"unified" | "split">("unified");
  const [autofixDrawerOpen, setAutofixDrawerOpen] = useState(false);
  const [autofixPatches, setAutofixPatches] = useState<VerifiedFixPatchItem[]>([]);
  const [activePatchId, setActivePatchId] = useState<string | null>(null);
  const [isVerifyingAutofix, setIsVerifyingAutofix] = useState(false);
  const [isApplyingAutofix, setIsApplyingAutofix] = useState(false);
  const [isPushingAutofix, setIsPushingAutofix] = useState(false);
  const [priorVerificationsOverride, setPriorVerificationsOverride] = useState<
    PriorFindingVerificationItem[] | null
  >(null);
  const [isAcceptingVerifications, setIsAcceptingVerifications] = useState(false);
  const [briefUserState, setBriefUserState] = useState<boolean | null>(null);
  const [activeFilePath, setActiveFilePath] = useState<string | null>(null);
  const [focusedFindingId, setFocusedFindingId] = useState<string | null>(null);
  const [viewedFiles, setViewedFiles] = useState<Record<string, boolean>>({});
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [runMetaOpen, setRunMetaOpen] = useState(false);
  const [exportingFmt, setExportingFmt] = useState<string | null>(null);
  const [mergeMethod, setMergeMethod] = useState<"squash" | "merge" | "rebase">(
    "squash"
  );
  const [mergePopoverOpen, setMergePopoverOpen] = useState(false);
  const [publishPopoverOpen, setPublishPopoverOpen] = useState(false);
  const [publishEvent, setPublishEvent] = useState<
    "COMMENT" | "REQUEST_CHANGES" | "APPROVE"
  >("COMMENT");
  const [approveBody, setApproveBody] = useState("");
  const [isWideDesktop, setIsWideDesktop] = useState(true);

  const copilotPane = useResizable({
    defaultSize: 430,
    minSize: 360,
    maxSize: 580,
    autoSaveId: "deepreviewer-copilot-width",
  });

  useEffect(() => {
    if (typeof window === "undefined") return;
    const mq = window.matchMedia("(min-width: 1200px)");
    const sync = () => setIsWideDesktop(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  // Queue Stepper (Prev / Next PR in queue)
  const queueIndex = useMemo(
    () => queuePrs.findIndex((p) => p.id === pr.id),
    [queuePrs, pr.id]
  );
  const prevPr = queueIndex > 0 ? queuePrs[queueIndex - 1] : null;
  const nextPr =
    queueIndex >= 0 && queueIndex < queuePrs.length - 1
      ? queuePrs[queueIndex + 1]
      : null;

  const findingList = useMemo(() => detail?.findings || [], [detail?.findings]);
  const findingIds = useMemo(() => findingList.map((f) => f.id), [findingList]);
  const pendingIds = useMemo(
    () =>
      findingList
        .filter(
          (f) =>
            f.status === "PENDING" &&
            f.resolution_status !== "FALSE_POSITIVE" &&
            !(f.source_agent || "").startsWith("external:")
        )
        .map((f) => f.id),
    [findingList]
  );

  useEffect(() => {
    setDiffScope("full");
    setPriorVerificationsOverride(null);
    setActivePatchId(null);
    let cancelled = false;
    void api
      .listAutofixPatches(pr.id)
      .then((res) => {
        if (!cancelled) setAutofixPatches(res.patches || []);
      })
      .catch(() => {
        if (!cancelled) setAutofixPatches([]);
      });
    return () => {
      cancelled = true;
    };
  }, [pr.id, detail?.id]);

  const hasIncrementalDiff = Boolean(detail?.incremental_diff?.trim());
  const effectiveDiffScope = hasIncrementalDiff ? diffScope : "full";
  const rawDiffToRender =
    effectiveDiffScope === "delta" && detail?.incremental_diff
      ? detail.incremental_diff
      : detail?.raw_diff || pr.raw_diff_preview || "";
  const effectivePriorVerifications = useMemo(
    () => priorVerificationsOverride ?? detail?.prior_verifications ?? [],
    [priorVerificationsOverride, detail?.prior_verifications]
  );

  const handleVerifyAutofix = useCallback(
    async (targetFindingIds: string[]) => {
      if (!targetFindingIds.length) return;
      setAutofixDrawerOpen(true);
      setIsVerifyingAutofix(true);
      try {
        const res = await api.verifyAutofix(
          pr.id,
          targetFindingIds,
          detail?.id || null,
          true
        );
        setAutofixPatches((prev) => [
          res.patch,
          ...prev.filter((p) => p.id !== res.patch.id),
        ]);
        setActivePatchId(res.patch.id);
      } catch (err) {
        onNotify(err instanceof Error ? err.message : "Autofix verification failed");
      } finally {
        setIsVerifyingAutofix(false);
      }
    },
    [pr.id, detail?.id, onNotify]
  );

  const handleApplyAutofixSuggestions = useCallback(
    async (patchId: string) => {
      setIsApplyingAutofix(true);
      try {
        const res = await api.applyAutofixSuggestions(pr.id, patchId);
        setAutofixPatches((prev) =>
          prev.map((p) => (p.id === patchId ? res.patch : p))
        );
        onNotify(
          t("v4.autofix.appliedSuggestions", {
            count: res.updated_finding_ids.length,
          })
        );
        onRefreshFromGitHub();
      } catch (err) {
        onNotify(err instanceof Error ? err.message : "Failed to apply suggestions");
      } finally {
        setIsApplyingAutofix(false);
      }
    },
    [pr.id, onNotify, onRefreshFromGitHub, t]
  );

  const handlePushAutofixBranch = useCallback(
    async (patchId: string, commitMessage?: string) => {
      setIsPushingAutofix(true);
      try {
        const res = await api.pushAutofixBranch(pr.id, patchId, true, commitMessage);
        setAutofixPatches((prev) =>
          prev.map((p) => (p.id === patchId ? res.patch : p))
        );
        onNotify(
          t("v4.autofix.pushedCommit", { sha: res.commit_sha.slice(0, 7) })
        );
        onRefreshFromGitHub();
      } catch (err) {
        onNotify(err instanceof Error ? err.message : "Failed to push fix commit");
      } finally {
        setIsPushingAutofix(false);
      }
    },
    [pr.id, onNotify, onRefreshFromGitHub, t]
  );

  const handleAcceptPriorVerifications = useCallback(
    async (targetFindingIds: string[]) => {
      if (!targetFindingIds.length) return;
      setIsAcceptingVerifications(true);
      try {
        const res = await api.acceptPriorVerifications(
          pr.id,
          targetFindingIds,
          detail?.id || null
        );
        setPriorVerificationsOverride(res.prior_verifications || []);
        onNotify(
          t("v4.round.acceptedBatch", { count: res.accepted_count })
        );
      } catch (err) {
        onNotify(err instanceof Error ? err.message : "Failed to accept verifications");
      } finally {
        setIsAcceptingVerifications(false);
      }
    },
    [pr.id, detail?.id, onNotify, t]
  );

  const allSections = useMemo(
    () => splitMultiFileDiff(rawDiffToRender),
    [rawDiffToRender]
  );
  const findingsFileSet = useMemo(() => {
    const s = new Set<string>();
    for (const f of findingList) {
      if (f.file_path) s.add(f.file_path);
    }
    return s;
  }, [findingList]);
  const displayedSections = useMemo(() => {
    if (scopeMode === "focused" && findingsFileSet.size > 0) {
      return allSections.filter((s) => findingsFileSet.has(s.filePath));
    }
    return allSections;
  }, [allSections, scopeMode, findingsFileSet]);

  const isRunActive = detail
    ? detail.status === "QUEUED" || detail.status === "RUNNING"
    : false;
  const isRunFailed = detail ? detail.status === "FAILED" : false;
  const isRunCancelled = detail ? detail.status === "CANCELLED" : false;

  // Smart default: stay compact once reviewed diff is ready so reviewer lands directly on code
  const briefExpanded =
    briefUserState !== null
      ? briefUserState
      : !detail || isRunActive || isRunFailed || displayedSections.length === 0;
  const toggleBrief = () => setBriefUserState(!briefExpanded);

  const scrollToFile = useCallback(
    (filePath: string) => {
      setActiveFilePath(filePath);
      if (activeLens !== "code") onChangeLens("code", "diff");
      window.setTimeout(() => {
        const el = document.querySelector(
          `[data-diff-file="${CSS.escape(filePath)}"]`
        );
        el?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 60);
    },
    [activeLens, onChangeLens]
  );

  const handleSelectFinding = useCallback(
    (f: ReviewFindingItem) => {
      setFocusedFindingId(f.id);
      if (activeLens !== "code") onChangeLens("code", "diff");
      if (f.file_path) setActiveFilePath(f.file_path);
      window.setTimeout(() => {
        const card = document.querySelector(
          `[data-finding-id="${CSS.escape(f.id)}"]`
        );
        if (card) {
          card.scrollIntoView({ behavior: "smooth", block: "center" });
        } else if (f.file_path) {
          const el = document.querySelector(
            `[data-diff-file="${CSS.escape(f.file_path)}"]`
          );
          el?.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      }, 60);
    },
    [activeLens, onChangeLens]
  );

  const handleCopyShareLink = useCallback(() => {
    if (typeof window === "undefined") return;
    const path =
      activeLens === "checks"
        ? `/prs/${encodeURIComponent(pr.id)}?lens=checks`
        : `/prs/${encodeURIComponent(pr.id)}`;
    void navigator.clipboard
      ?.writeText(`${window.location.origin}${path}`)
      .catch(() => {});
    onNotify(t("studio.linkCopied"));
  }, [pr.id, activeLens, onNotify, t]);

  const handleExportReview = useCallback(
    async (format: "markdown" | "sarif" | "json", includeDismissed = false) => {
      if (!detail) return;
      setExportingFmt(`${format}-${includeDismissed}`);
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

  useReviewKeyboard({
    enabled: true,
    findingIds,
    focusedFindingId,
    onFocusFinding: (id) => {
      setFocusedFindingId(id);
      const found = findingList.find((f) => f.id === id);
      if (found) handleSelectFinding(found);
    },
    onToggleSelectFocused: (id) => {
      const target = findingList.find((f) => f.id === id);
      if (target && target.status === "PENDING") onToggleSelectFinding(id);
    },
    onToggleAddressFocused: (id) => {
      const target = findingList.find((f) => f.id === id);
      if (!target) return;
      onResolveFinding(
        id,
        target.resolution_status === "ADDRESSED" ? "OPEN" : "ADDRESSED"
      );
    },
    onSwitchTabIndex: (idx) => {
      if (idx === 1 || idx === 2) onChangeLens("code", "diff");
      else if (idx === 3) onChangeLens("checks", "timeline");
      else if (idx === 4) onChangeLens("checks", "conflicts");
    },
    onCopyLink: handleCopyShareLink,
    onToggleShortcutsModal: () => setShortcutsOpen((v) => !v),
    onEscape: () => {
      setShortcutsOpen(false);
      setRunMetaOpen(false);
      setMergePopoverOpen(false);
      setPublishPopoverOpen(false);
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
  const effectiveMergeMethod = allowedMergeMethods.includes(mergeMethod)
    ? mergeMethod
    : allowedMergeMethods[0];

  const isReviewBusy = busyAction === `review-pr-${pr.id}`;
  const isRefreshBusy = busyAction === `refresh-pr-${pr.id}`;
  const isAskBusy = busyAction === `ask-pr-${pr.id}`;
  const isApprovingPr = busyAction === `approve-pr-${pr.id}`;
  const isPublishing = busyAction === "publish";
  const isCancellingReview = detail
    ? busyAction === `cancel-review-${detail.id}`
    : false;
  const isResolvingConflict = busyAction === `resolve-conflict-${pr.id}`;
  const isRefreshingDigest = busyAction === `digest-pr-${pr.id}`;
  const canManageWorkspace =
    user?.role === "admin" || user?.role === "maintainer";
  const canMarkFalsePositive =
    user?.role === "admin" || user?.role === "maintainer";
  const verdict = detail ? getVerdictMeta(detail.merge_verdict, locale) : null;

  const summaryPublished = Boolean(
    detail &&
      (detail.published_at ||
        detail.findings.some((f) => f.status === "PUBLISHED"))
  );
  const publishLang =
    detail &&
    (detail.review_language_used || detail.repo_review_language) === "zh"
      ? t("studio.publishLangZh")
      : t("studio.publishLangEn");

  const effectiveDigest = useMemo(() => {
    const detDig = detail?.pr_digest;
    if (
      detDig &&
      (detDig.status === "COMPLETED" || detDig.status === "RUNNING")
    ) {
      return detDig;
    }
    return pr.pr_digest || detDig || null;
  }, [detail?.pr_digest, pr.pr_digest]);

  const prConflicts = useMemo(() => {
    if (pr.conflicts?.length) return pr.conflicts;
    if (detail?.conflicts?.length) return detail.conflicts;
    return conflicts.filter((c) => c.pr_number === pr.pr_number);
  }, [pr.conflicts, detail?.conflicts, pr.pr_number, conflicts]);

  const effectiveCi = useMemo(() => {
    const prCi = pr.ci_summary;
    const detCi = detail?.ci_summary;
    if (prCi && (prCi.total || prCi.checks?.length || prCi.ai_diagnosis))
      return prCi;
    if (detCi && (detCi.total || detCi.checks?.length || detCi.ai_diagnosis))
      return detCi;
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
  const ct = ciTone(ciOverall);
  const ciLabel =
    ciActionRequiredCount > 0 && ciFailingCount === 0
      ? t("studio.ciPillActionRequired", { count: ciActionRequiredCount })
      : ciFailingCount > 0
        ? t("studio.ciPillFailing", { count: ciFailingCount })
        : ciTotalCount > 0 && ciPassedCount === ciTotalCount
          ? t("studio.ciPillPassed", {
              passed: ciPassedCount,
              total: ciTotalCount,
            })
          : ciTotalCount > 0
            ? `CI ${ciPassedCount}/${ciTotalCount}`
            : `CI ${ciOverall}`;

  const checksAlertCount =
    ciFailingCount +
    (pr.has_conflict ? Math.max(1, prConflicts.length) : prConflicts.length);
  const runHistory = pr.run_history || [];
  const activeRunIdx = detail
    ? runHistory.findIndex((r) => r.id === detail.id)
    : -1;
  const activeRunNumber =
    activeRunIdx >= 0 ? runHistory.length - activeRunIdx : pr.runs_count || 1;
  const handledFindingsCount = pr.total_findings_count - pr.open_findings_count;
  const ws = detail?.workspace || pr.workspace;
  const wsTone = workspaceTone(ws?.status);

  const canApproveInPopover = Boolean(
    approval?.viewer_can_approve && !approval.viewer_has_approved
  );

  const moreMenuItems = useMemo<DropdownMenuOption[]>(() => {
    const items: DropdownMenuOption[] = [];
    if (detail && !isRunActive && pr.state === "open") {
      items.push({
        id: "re-review",
        label: pr.can_re_review
          ? t("prs.reReview")
          : pr.total_findings_count > 0
            ? t("studio.reReviewProgress", {
                handled: handledFindingsCount,
                total: pr.total_findings_count,
              })
            : t("prs.reReview"),
        icon: pr.can_re_review ? (
          <RefreshCw
            className={`h-3.5 w-3.5 ${isReviewBusy ? "animate-spin" : ""}`}
          />
        ) : (
          <Lock className="h-3.5 w-3.5" />
        ),
        isDisabled: !pr.can_re_review || isReviewBusy,
        onClick: onStartOrReReview,
      });
    }
    items.push(
      {
        id: "sync",
        label: t("common.sync"),
        icon: (
          <RefreshCw
            className={`h-3.5 w-3.5 ${isRefreshBusy ? "animate-spin" : ""}`}
          />
        ),
        isDisabled: isRefreshBusy,
        onClick: onRefreshFromGitHub,
      },
      {
        id: "copy-link",
        label: t("studio.copyLink"),
        icon: <Link2 className="h-3.5 w-3.5" />,
        onClick: handleCopyShareLink,
      }
    );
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
    if (detail) {
      items.push({
        id: "autofix-patches",
        label:
          autofixPatches.length > 0
            ? `${t("v4.autofix.viewPatchesMenu")} (${autofixPatches.length})`
            : t("v4.autofix.viewPatchesMenu"),
        icon: <FlaskConical className="h-3.5 w-3.5" />,
        onClick: () => setAutofixDrawerOpen(true),
      });
    }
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
    autofixPatches.length,
    detail,
    exportingFmt,
    handleCopyShareLink,
    handleExportReview,
    handledFindingsCount,
    isRefreshBusy,
    isReviewBusy,
    isRunActive,
    onRefreshFromGitHub,
    onStartOrReReview,
    pr,
    t,
  ]);

  const methodLabels: Record<"squash" | "merge" | "rebase", string> = {
    squash: "Squash and merge",
    merge: "Create a merge commit",
    rebase: "Rebase and merge",
  };

  const canPublishReview = Boolean(
    detail && !isRunActive && !isRunFailed && !isRunCancelled && pr.state === "open"
  );

  const studioHeader = (
    <LayoutHeader hasDivider padding={0}>
      <div className="bg-background">
        {/* Bar 1: Uncluttered Studio Header (readable PR title + single Primary CTA) */}
        <div className="flex items-center justify-between gap-3 px-4 py-2 lg:px-5">
          {/* Left: Back + Stepper + Full-Priority PR Title */}
          <div className="flex min-w-0 flex-1 items-center gap-2">
            <Button
              size="sm"
              variant="ghost"
              label={t("v3.studio.backToInbox")}
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={onBackToInbox}
            />

            {queuePrs.length > 1 && queueIndex >= 0 && (
              <div className="hidden items-center gap-0.5 border-l border-border/70 pl-2 sm:flex">
                <Button
                  size="sm"
                  variant="ghost"
                  isIconOnly
                  label={t("v3.studio.prevPr")}
                  tooltip={t("v3.studio.prevPr")}
                  icon={<ChevronUp className="h-3.5 w-3.5" />}
                  isDisabled={!prevPr}
                  onClick={() => prevPr && onSwitchPr(prevPr.id)}
                />
                <span className="px-0.5 font-mono-code text-[11px] tabular-nums text-muted-foreground">
                  {queueIndex + 1}/{queuePrs.length}
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  isIconOnly
                  label={t("v3.studio.nextPr")}
                  tooltip={t("v3.studio.nextPr")}
                  icon={<ChevronDown className="h-3.5 w-3.5" />}
                  isDisabled={!nextPr}
                  onClick={() => nextPr && onSwitchPr(nextPr.id)}
                />
              </div>
            )}

            <div className="h-4 w-px shrink-0 bg-border/70" />
            <PRStateIcon pr={pr} />
            <Text type="code" size="xsm" color="secondary" hasTabularNumbers>
              {formatPrNumber(pr)}
            </Text>
            <div className="min-w-0 flex-1">
              <Heading level={4} weight="semibold" maxLines={1} hasTruncateTooltip>
                {pr.title}
              </Heading>
            </div>
          </div>

          {/* Right: 2-Lens Switch + Single Primary Submit CTA + Merge + MoreMenu + Copilot */}
          <div className="flex shrink-0 items-center gap-1.5">
            <SegmentedControl
              label="Studio Lens"
              size="sm"
              value={activeLens}
              onChange={(val) =>
                onChangeLens(
                  val as StudioLensId,
                  val === "checks" ? "conflicts" : "diff"
                )
              }
            >
              <SegmentedControlItem
                value="code"
                label={t("v3.studio.lensCode")}
              />
              <SegmentedControlItem
                value="checks"
                label={
                  checksAlertCount > 0
                    ? `${t("v3.studio.lensChecks")} (${checksAlertCount})`
                    : t("v3.studio.lensChecks")
                }
              />
            </SegmentedControl>

            <div className="mx-0.5 h-4 w-px bg-border/70" />

            {/* Single Contextual Primary CTA */}
            {!detail ? (
              <Button
                size="sm"
                variant="primary"
                label={
                  isReviewBusy
                    ? t("studio.startingReview")
                    : t("studio.startAiReview")
                }
                icon={<Play className="h-3.5 w-3.5" />}
                isLoading={isReviewBusy}
                isDisabled={pr.draft || !pr.can_start_review}
                onClick={onStartOrReReview}
              />
            ) : isRunActive && onCancelReview ? (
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
            ) : canPublishReview ? (
              <Popover
                label={t("v31.studio.publishPopoverTitle")}
                isOpen={publishPopoverOpen}
                onOpenChange={setPublishPopoverOpen}
                placement="below"
                alignment="end"
                width={412}
                padding={4}
                content={
                  <div className="space-y-3.5 text-[13px]">
                    <div className="flex items-center justify-between gap-2 whitespace-nowrap">
                      <Text type="label" weight="semibold">
                        {t("v31.studio.publishPopoverTitle")}
                      </Text>
                      <span
                        title={publishLang}
                        className="inline-flex shrink-0 items-center gap-1 rounded border border-border/80 bg-secondary/50 px-1.5 py-0.5 font-mono-code text-[11px] text-muted-foreground"
                      >
                        <Globe className="h-3 w-3" />
                        <span>
                          {(detail.review_language_used ||
                            detail.repo_review_language) === "zh"
                            ? "ZH"
                            : "EN"}
                        </span>
                      </span>
                    </div>

                    {pendingIds.length > 0 && (
                      <div className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-secondary/40 px-3 py-2 text-xs">
                        <span className="tabular-nums text-muted-foreground">
                          {t("v31.studio.publishSelectedSummary", {
                            selected: selectedFindingIds.length,
                            total: pendingIds.length,
                          })}
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            onSelectFindingBatch(
                              selectedFindingIds.length === pendingIds.length
                                ? []
                                : pendingIds
                            )
                          }
                          className="cursor-pointer font-medium text-[var(--ai-accent)] hover:underline"
                        >
                          {selectedFindingIds.length === pendingIds.length
                            ? t("diff.deselectAll")
                            : t("diff.selectAllInline", {
                                count: pendingIds.length,
                              })}
                        </button>
                      </div>
                    )}

                    <div className="space-y-1.5">
                      <Text type="label" color="secondary" display="block">
                        {t("v31.studio.publishEventLabel")}
                      </Text>
                      <SegmentedControl
                        label={t("v31.studio.publishEventLabel")}
                        size="sm"
                        layout="fill"
                        value={publishEvent}
                        onChange={(v) =>
                          setPublishEvent(
                            v as "COMMENT" | "REQUEST_CHANGES" | "APPROVE"
                          )
                        }
                      >
                        <SegmentedControlItem
                          value="COMMENT"
                          label={t("v31.studio.publishEventComment")}
                        />
                        <SegmentedControlItem
                          value="REQUEST_CHANGES"
                          label={t("v31.studio.publishEventRequestChanges")}
                        />
                        {canApproveInPopover && (
                          <SegmentedControlItem
                            value="APPROVE"
                            label={t("v31.studio.publishEventApprove")}
                          />
                        )}
                      </SegmentedControl>
                    </div>

                    {publishEvent === "APPROVE" && (
                      <TextArea
                        label={t("studio.approveTitle")}
                        isLabelHidden
                        rows={2}
                        value={approveBody}
                        onChange={setApproveBody}
                        placeholder={t("studio.approvePlaceholder")}
                        width="100%"
                      />
                    )}

                    <div className="flex items-center gap-2">
                      {selectedFindingIds.length > 0 && (
                        <Button
                          size="sm"
                          variant="secondary"
                          isLoading={isVerifyingAutofix}
                          icon={<FlaskConical className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
                          label={t("v4.autofix.verifySelectedBtn", {
                            count: selectedFindingIds.length,
                          })}
                          onClick={() => {
                            setPublishPopoverOpen(false);
                            void handleVerifyAutofix(selectedFindingIds);
                          }}
                        />
                      )}
                      <div className="min-w-0 flex-1">
                        <Button
                          size="sm"
                          variant="primary"
                          width="100%"
                          isLoading={isPublishing || isApprovingPr}
                          icon={
                            publishEvent === "APPROVE" ? (
                              <ShieldCheck className="h-3.5 w-3.5" />
                            ) : (
                              <Send className="h-3.5 w-3.5" />
                            )
                          }
                          label={t("v31.studio.publishSubmitBtn", {
                            login: user?.github_login || "me",
                          })}
                          onClick={() => {
                            setPublishPopoverOpen(false);
                            if (publishEvent === "APPROVE") {
                              const msg = approveBody.trim();
                              setApproveBody("");
                              onApprovePullRequest(msg);
                            } else {
                              onPublishSelected(publishEvent);
                            }
                          }}
                        />
                      </div>
                    </div>
                  </div>
                }
              >
                <Button
                  size="sm"
                  variant={summaryPublished && pr.can_merge ? "secondary" : "primary"}
                  label={
                    selectedFindingIds.length > 0
                      ? t("v31.studio.publishReviewBtn", {
                          count: selectedFindingIds.length,
                        })
                      : t("v31.studio.publishReviewZero")
                  }
                  icon={<Send className="h-3.5 w-3.5" />}
                  isLoading={isPublishing || isApprovingPr}
                />
              </Popover>
            ) : null}

            {/* Native Astryx Merge Gate Popover */}
            {pr.state === "open" && (
              <Popover
                label={t("studio.mergeBtn")}
                isOpen={mergePopoverOpen}
                onOpenChange={setMergePopoverOpen}
                placement="below"
                alignment="end"
                width={356}
                padding={4}
                content={
                  <div className="space-y-3 text-[13px]">
                    <div className="flex items-center justify-between gap-2">
                      <Text type="label" weight="semibold">
                        {pr.can_merge
                          ? t("studio.mergeAllPassed")
                          : t("studio.mergeNotReady")}
                      </Text>
                      <Text
                        type="code"
                        size="xsm"
                        color="secondary"
                        hasTabularNumbers
                      >
                        {passedGateCount}/{totalGateCount}
                      </Text>
                    </div>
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
                            <div className="font-medium text-foreground">
                              {chk.label}
                            </div>
                            <p className="mt-0.5 text-muted-foreground">
                              {chk.detail}
                            </p>
                          </div>
                        </div>
                      ))}
                    </div>
                    {pr.can_merge && (
                      <div className="space-y-2.5 pt-1">
                        <Selector
                          label={t("studio.mergeMethodAria")}
                          isLabelHidden
                          size="sm"
                          value={effectiveMergeMethod}
                          onChange={(val) => {
                            if (
                              val === "squash" ||
                              val === "merge" ||
                              val === "rebase"
                            ) {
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
                          width="100%"
                          label={t("studio.mergeAsBtn", {
                            login: user?.github_login || "self",
                            method: effectiveMergeMethod,
                          })}
                          icon={<GitMerge className="h-3.5 w-3.5" />}
                          onClick={() => {
                            setMergePopoverOpen(false);
                            onMergePullRequest(effectiveMergeMethod);
                          }}
                        />
                      </div>
                    )}
                  </div>
                }
              >
                <Button
                  size="sm"
                  variant={
                    pr.can_merge && summaryPublished ? "primary" : "secondary"
                  }
                  label={
                    pr.can_merge
                      ? t("studio.mergePrBtn")
                      : totalGateCount > 0
                        ? t("studio.mergeGated", {
                            passed: passedGateCount,
                            total: totalGateCount,
                          })
                        : t("studio.mergeBtn")
                  }
                  icon={
                    pr.can_merge ? (
                      <GitMerge className="h-3.5 w-3.5" />
                    ) : (
                      <Lock className="h-3.5 w-3.5" />
                    )
                  }
                  isLoading={busyAction === `merge-pr-${pr.id}`}
                />
              </Popover>
            )}

            <MoreMenu
              items={moreMenuItems}
              label={t("studio.runMeta")}
              variant="ghost"
              size="sm"
              alignment="end"
            />

            <Button
              size="sm"
              variant={traceDrawerOpen ? "secondary" : "ghost"}
              label={t("studio.aiAssistant")}
              icon={
                <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
              }
              onClick={onToggleTraceDrawer}
            />
          </div>
        </div>

        {/* Bar 2: Unified Single-Row Context, Brief Toggle & Diff Controls */}
        <div className="flex items-center justify-between gap-2 border-t border-border/60 px-4 py-1.5 text-xs text-muted-foreground lg:px-5">
          <div className="flex min-w-0 flex-1 items-center gap-x-2 overflow-hidden">
            {activeLens === "code" && (
              <Button
                size="sm"
                variant={navRailOpen ? "secondary" : "ghost"}
                isIconOnly
                label="Toggle Navigator"
                tooltip="Toggle Navigator"
                icon={<PanelLeft className="h-3.5 w-3.5" />}
                onClick={() => setNavRailOpen((v) => !v)}
              />
            )}

            <span className="shrink-0 font-mono-code text-foreground/85">
              @{pr.author_login}
            </span>
            <span className="hidden opacity-35 2xl:inline">·</span>
            <span className="hidden items-center gap-1 font-mono-code 2xl:inline-flex">
              <GitBranch className="h-3 w-3 opacity-65" />
              <span className="max-w-[160px] truncate">{`${pr.head_branch} → ${pr.base_branch}`}</span>
            </span>
            <span className="opacity-35">·</span>
            <span className="shrink-0 font-mono-code tabular-nums">
              <span className="text-[var(--tone-emerald-fg)]">
                +{pr.additions}
              </span>{" "}
              <span className="text-[var(--tone-rose-fg)]">
                -{pr.deletions}
              </span>
            </span>
            <span className="opacity-35">·</span>
            <button
              type="button"
              onClick={() => onChangeLens("checks", "conflicts")}
              className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded px-1.5 py-0.5 font-mono-code transition-colors hover:bg-accent hover:text-foreground"
            >
              <StatusDot variant={toneToDot(ct)} label={ciLabel} />
              <span>{ciLabel}</span>
            </button>
            {pr.has_conflict && pr.state === "open" && (
              <button
                type="button"
                onClick={() => onChangeLens("checks", "conflicts")}
                className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded px-1.5 py-0.5 font-medium text-[var(--tone-rose-fg)] hover:bg-[var(--tone-rose-bg)]"
              >
                <StatusDot
                  variant="error"
                  label={t("studio.mergeConflict")}
                />
                <span>{t("studio.mergeConflict")}</span>
              </button>
            )}

            {activeLens === "code" && (
              <>
                <span className="opacity-35">·</span>
                <button
                  type="button"
                  onClick={toggleBrief}
                  className={`inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-md px-2 py-0.5 font-medium transition-colors ${
                    briefExpanded
                      ? "bg-accent text-foreground"
                      : "text-foreground/85 hover:bg-accent/60"
                  }`}
                >
                  {verdict ? (
                    <StatusDot
                      variant={toneToDot(verdict.tone)}
                      label={verdict.label}
                    />
                  ) : (
                    <Sparkles className="h-3 w-3 text-[var(--ai-accent)]" />
                  )}
                  <span className="whitespace-nowrap">
                    {t("v31.studio.briefToggle")}
                  </span>
                  <ChevronDown
                    className={`h-3 w-3 text-muted-foreground transition-transform ${
                      briefExpanded ? "rotate-180" : ""
                    }`}
                  />
                </button>
              </>
            )}
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {activeLens === "code" && detail && pendingIds.length > 0 && (
              <Button
                variant="ghost"
                size="sm"
                label={
                  selectedFindingIds.length === pendingIds.length
                    ? t("diff.deselectAll")
                    : t("diff.selectAllInline", { count: pendingIds.length })
                }
                onClick={() =>
                  onSelectFindingBatch(
                    selectedFindingIds.length === pendingIds.length
                      ? []
                      : pendingIds
                  )
                }
              />
            )}

            {activeLens === "code" && hasIncrementalDiff && (
              <SegmentedControl
                label="Diff Scope"
                value={effectiveDiffScope}
                onChange={(val) => setDiffScope(val as "full" | "delta")}
                size="sm"
              >
                <SegmentedControlItem
                  value="full"
                  label={t("v4.round.diffScopeFull")}
                />
                <SegmentedControlItem
                  value="delta"
                  label={t("v4.round.diffScopeDelta")}
                />
              </SegmentedControl>
            )}

            {activeLens === "code" && (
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
            )}

            {detail && (
              <Popover
                label={t("studio.runMetaTitle")}
                isOpen={runMetaOpen}
                onOpenChange={setRunMetaOpen}
                placement="below"
                alignment="end"
                width={340}
                padding={4}
                content={
                  <div className="max-h-[70vh] space-y-4 overflow-y-auto text-[13px]">
                    <div className="flex items-center justify-between border-b border-border pb-2">
                      <Text type="label" weight="semibold">
                        {t("studio.runMetaTitle")}
                      </Text>
                      <Button
                        size="sm"
                        variant="ghost"
                        label={t("common.sync")}
                        icon={
                          <RefreshCw
                            className={`h-3 w-3 ${isRefreshBusy ? "animate-spin" : ""}`}
                          />
                        }
                        onClick={onRefreshFromGitHub}
                      />
                    </div>
                    {runHistory.length > 0 && (
                      <div className="space-y-1">
                        <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                          <History className="h-3 w-3" />
                          <span>
                            {t("studio.roundLabel", { n: activeRunNumber })}
                          </span>
                        </div>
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
                              className={`flex w-full cursor-pointer items-center justify-between rounded-md px-2.5 py-1.5 text-xs ${
                                isCur
                                  ? "bg-accent font-medium text-foreground"
                                  : "hover:bg-accent/50"
                              }`}
                            >
                              <span className="flex items-center gap-2 font-mono-code">
                                <StatusDot
                                  variant={toneToDot(vm.tone)}
                                  label={vm.label}
                                />
                                <span>
                                  {t("studio.roundEntry", {
                                    n: rNum,
                                    sha: (rh.head_sha || "").slice(0, 7),
                                  })}
                                </span>
                              </span>
                              <span className="text-[11px] text-muted-foreground">
                                @{rh.triggered_by_login || "bot"}
                              </span>
                            </button>
                          );
                        })}
                      </div>
                    )}
                    {detail.token_usage &&
                      (detail.token_usage.total_tokens || 0) > 0 && (
                        <div className="space-y-1.5 border-t border-border/70 pt-3 text-xs text-muted-foreground">
                          <div className="flex items-center justify-between text-foreground">
                            <span className="inline-flex items-center gap-1.5 font-medium">
                              <Coins className="h-3.5 w-3.5" />
                              {t("studio.tokenCostTitle")}
                            </span>
                            <span className="font-mono-code font-semibold tabular-nums">
                              $
                              {(
                                detail.token_usage.estimated_cost_usd || 0
                              ).toFixed(3)}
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
                              (
                              {Math.round(
                                (detail.token_usage.cache_hit_rate || 0) * 100
                              )}
                              %)
                            </span>
                          </div>
                        </div>
                      )}
                    {ws && canManageWorkspace && (
                      <div className="space-y-2 border-t border-border/70 pt-3 text-xs">
                        <div className="flex items-center justify-between">
                          <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
                            <Box className="h-3.5 w-3.5" />
                            {t("studio.workspaceTitle")}
                          </span>
                          <Badge
                            variant={
                              wsTone === "emerald"
                                ? "success"
                                : wsTone === "amber"
                                  ? "warning"
                                  : "neutral"
                            }
                            label={ws.status}
                          />
                        </div>
                        <div className="flex justify-between text-muted-foreground">
                          <span>{t("studio.autoCleanupTtl")}</span>
                          <span className="font-mono-code text-foreground">
                            {ws.status === "DESTROYED"
                              ? t("studio.destroyed")
                              : formatCountdown(
                                  ws.remaining_ttl_seconds,
                                  locale
                                )}
                          </span>
                        </div>
                        {ws.status !== "DESTROYED" && (
                          <div className="flex items-center gap-2">
                            {ws.status === "ACTIVE" && (
                              <Button
                                size="sm"
                                variant="secondary"
                                label={t("studio.suspend")}
                                icon={<PauseCircle className="h-3.5 w-3.5" />}
                                onClick={() =>
                                  onWorkspaceAction(ws.id, "suspend")
                                }
                              />
                            )}
                            <Button
                              size="sm"
                              variant="destructive"
                              label={t("studio.destroy")}
                              icon={<Trash2 className="h-3.5 w-3.5" />}
                              onClick={() =>
                                onWorkspaceAction(ws.id, "destroy")
                              }
                            />
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                }
              >
                <button
                  type="button"
                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-md px-1.5 py-1 font-mono-code text-[11.5px] text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                >
                  <SlidersHorizontal className="h-3 w-3" />
                  <span className="tabular-nums">
                    {t("studio.roundLabel", { n: activeRunNumber })}
                  </span>
                  {detail.token_usage &&
                    typeof detail.token_usage.estimated_cost_usd === "number" &&
                    detail.token_usage.estimated_cost_usd > 0 && (
                      <span className="tabular-nums">
                        · ${detail.token_usage.estimated_cost_usd.toFixed(3)}
                      </span>
                    )}
                </button>
              </Popover>
            )}
          </div>
        </div>
      </div>
    </LayoutHeader>
  );

  const copilotElement = (
    <CopilotSidePanel
      pr={pr}
      detail={detail}
      activeRunNumber={activeRunNumber}
      ciSummary={effectiveCi}
      conflicts={prConflicts}
      sections={allSections}
      focusedFindingId={focusedFindingId}
      activeFilePath={activeFilePath}
      isReviewBusy={isReviewBusy}
      isAskBusy={isAskBusy}
      onClose={() => onSetTraceDrawerOpen(false)}
      onStartOrReReview={onStartOrReReview}
      onAskQuestion={onAskQuestion}
      onJumpToFile={scrollToFile}
      onCreateManualFinding={onCreateManualFinding}
      onNotify={onNotify}
    />
  );

  return (
    <>
      <Layout
        height="fill"
        header={studioHeader}
        start={
          activeLens === "code" && navRailOpen ? (
            <LayoutPanel
              width={264}
              hasDivider
              isScrollable={false}
              padding={0}
              label="Review Navigator"
            >
              <ReviewNavigatorRail
                findings={findingList}
                selectedFindingIds={selectedFindingIds}
                sections={displayedSections}
                activeFilePath={activeFilePath}
                focusedFindingId={focusedFindingId}
                viewedFiles={viewedFiles}
                scopeMode={scopeMode}
                onToggleScopeMode={() =>
                  setScopeMode((m) => (m === "focused" ? "all" : "focused"))
                }
                onSelectFinding={handleSelectFinding}
                onSelectFile={scrollToFile}
              />
            </LayoutPanel>
          ) : undefined
        }
        end={
          traceDrawerOpen && isWideDesktop ? (
            <>
              <ResizeHandle
                direction="horizontal"
                isReversed
                hasDivider
                pillPlacement="end"
                resizable={copilotPane.props}
                label={t("v32.copilot.resizeLabel")}
              />
              <LayoutPanel
                resizable={copilotPane.props}
                isScrollable={false}
                padding={0}
                role="complementary"
                label={t("studio.aiAssistant")}
              >
                {copilotElement}
              </LayoutPanel>
            </>
          ) : undefined
        }
        content={
          <LayoutContent padding={0}>
            {activeLens === "code" ? (
              <CodeDiffStage
                pr={pr}
                detail={detail}
                digest={effectiveDigest}
                sections={displayedSections}
                findings={findingList}
                selectedIds={selectedFindingIds}
                focusedFindingId={focusedFindingId}
                viewedFiles={viewedFiles}
                briefExpanded={briefExpanded}
                diffMode={diffMode}
                onToggleViewedFile={(fp) =>
                  setViewedFiles((prev) => ({ ...prev, [fp]: !prev[fp] }))
                }
                busyAction={busyAction}
                canMarkFalsePositive={canMarkFalsePositive}
                isRefreshingDigest={isRefreshingDigest}
                onRefreshDigest={onRegenerateDigest}
                onStartOrReReview={onStartOrReReview}
                onCancelReview={onCancelReview}
                onOpenCopilot={() => onSetTraceDrawerOpen(true)}
                onOpenChecksLens={() => onChangeLens("checks", "conflicts")}
                onJumpToFile={scrollToFile}
                onToggleSelectFinding={onToggleSelectFinding}
                onResolveFinding={onResolveFinding}
                onEditFinding={onEditFinding}
                onCreateManualFinding={onCreateManualFinding}
                onVerifyFix={(fid) => void handleVerifyAutofix([fid])}
                priorVerifications={effectivePriorVerifications}
                isAcceptingVerifications={isAcceptingVerifications}
                onAcceptPriorVerifications={handleAcceptPriorVerifications}
                onResolveThread={onResolveThread}
              />
            ) : (
              <ChecksActivityView
                pr={pr}
                detail={detail}
                conflicts={prConflicts}
                ciSummary={effectiveCi}
                initialSubTab={
                  activeTab === "timeline" ? "timeline" : "ci-conflicts"
                }
                user={user}
                busyAction={busyAction}
                ciDiagnosis={ciDiagnosis}
                isDiagnosingCI={isDiagnosingCI}
                isApprovingCI={isApprovingCI}
                isResolvingConflict={isResolvingConflict}
                onApproveCI={onApproveCI}
                onOpenPatDialog={onOpenPatDialog}
                onReDiagnoseCI={onReDiagnoseCI}
                onDiagnoseCI={onDiagnoseCI}
                onGenerateConflictDraft={onGenerateConflictDraft}
                onPushConflictDraft={onPushConflictDraft}
                onDiscardConflictDraft={onDiscardConflictDraft}
                onPublishConflict={onPublishConflict}
                onJumpToFile={scrollToFile}
                onReplyThread={onReplyThread}
                onResolveThread={onResolveThread}
                onDraftThreadReply={onDraftThreadReply}
                onNotify={onNotify}
              />
            )}
          </LayoutContent>
        }
      />

      {/* Narrow-viewport Fallback Astryx Drawer (< 1200px) */}
      {!isWideDesktop && (
        <Drawer
          isOpen={traceDrawerOpen}
          onOpenChange={onSetTraceDrawerOpen}
          label={t("studio.aiAssistant")}
          side="end"
          width="min(460px, 92vw)"
          hasScrim
          padding={0}
        >
          {copilotElement}
        </Drawer>
      )}

      <AutofixDrawer
        isOpen={autofixDrawerOpen}
        onClose={() => setAutofixDrawerOpen(false)}
        pr={pr}
        patches={autofixPatches}
        activePatchId={activePatchId}
        onSelectPatch={setActivePatchId}
        isVerifying={isVerifyingAutofix}
        isApplying={isApplyingAutofix}
        isPushing={isPushingAutofix}
        onApplySuggestions={handleApplyAutofixSuggestions}
        onPushBranch={handlePushAutofixBranch}
      />

      <KeyboardShortcutsModal
        open={shortcutsOpen}
        onClose={() => setShortcutsOpen(false)}
      />
    </>
  );
}
