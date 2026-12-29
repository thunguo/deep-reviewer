"use client";

import { useMemo, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertTriangle,
  ArrowLeft,
  Box,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock,
  Code2,
  Coins,
  ExternalLink,
  FileText,
  GitBranch,
  GitMerge,
  GitPullRequest,
  GitPullRequestClosed,
  GitPullRequestDraft,
  Globe,
  History,
  Lock,
  MessageSquare,
  PauseCircle,
  Play,
  RefreshCw,
  Send,
  ShieldCheck,
  Sparkles,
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
import {
  ciTone,
  formatCountdown,
  getVerdictMeta,
  workspaceTone,
} from "@/lib/format";
import { useI18n } from "@/lib/i18n";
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
import { PRSemanticDigestCard } from "@/components/PRSemanticDigestCard";
import { PRTimelinePanel } from "@/components/PRTimelinePanel";
import { TraceConsole } from "@/components/TraceConsole";
import { QuietBadge, StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Tooltip,
} from "@/components/ui/primitives";
import { RichMarkdown } from "@/components/ui/rich-markdown";
import { SpringTabs } from "@/components/ui/spotlight";

export type StudioLens = "walkthrough" | "diff" | "timeline" | "patch-ci";

interface ReviewStudioProps {
  pr: PullRequestItem;
  detail: ReviewRunDetail | null;
  user?: UserProfile;
  conflicts: ConflictItem[];
  selectedFindingIds: string[];
  busyAction: string | null;
  darkTheme: boolean;
  traceDrawerOpen: boolean;
  ciDiagnosis?: CIDiagnosisResult | null;
  isDiagnosingCI?: boolean;
  isApprovingCI?: boolean;
  onBackToDirectory: () => void;
  onToggleTraceDrawer: () => void;
  onSetTraceDrawerOpen: (open: boolean) => void;
  onSelectRunHistory: (runId: string) => void;
  onRefreshFromGitHub: () => void;
  onStartOrReReview: () => void;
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
  onToggleSelectFinding: (id: string) => void;
  onSelectFindingBatch: (ids: string[]) => void;
  onPublishSelected: (event: "COMMENT" | "REQUEST_CHANGES") => void;
  onWorkspaceAction: (wsId: string, action: "suspend" | "destroy") => void;
  onPublishConflict: (conflictId: string) => void;
  onNotify: (msg: string) => void;
}

function formatCompactTokens(tokens: number): string {
  if (tokens >= 1_000_000) return `${(tokens / 1_000_000).toFixed(2)}M`;
  if (tokens >= 1_000) return `${Math.round(tokens / 1_000)}k`;
  return String(tokens);
}

function PRStateIcon({ pr }: { pr: PullRequestItem }) {
  if (pr.state === "merged") {
    return (
      <Tooltip content="已合并 (Merged)">
        <span className="inline-flex items-center">
          <GitMerge className="h-4 w-4 text-[#a371f7]" />
        </span>
      </Tooltip>
    );
  }
  if (pr.state === "closed") {
    return (
      <Tooltip content="已关闭 (Closed)">
        <span className="inline-flex items-center">
          <GitPullRequestClosed className="h-4 w-4 text-[var(--tone-rose)]" />
        </span>
      </Tooltip>
    );
  }
  if (pr.draft) {
    return (
      <Tooltip content="草稿 PR (Draft)">
        <span className="inline-flex items-center">
          <GitPullRequestDraft className="h-4 w-4 text-muted-foreground" />
        </span>
      </Tooltip>
    );
  }
  return (
    <Tooltip content="开启中 (Open)">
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
  ciDiagnosis,
  isDiagnosingCI = false,
  isApprovingCI = false,
  onBackToDirectory,
  onToggleTraceDrawer,
  onSetTraceDrawerOpen,
  onSelectRunHistory,
  onRefreshFromGitHub,
  onStartOrReReview,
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
  onToggleSelectFinding,
  onSelectFindingBatch,
  onPublishSelected,
  onWorkspaceAction,
  onPublishConflict,
  onNotify,
}: ReviewStudioProps) {
  const { t } = useI18n();
  const [lens, setLens] = useState<StudioLens>("walkthrough");
  const [focusFile, setFocusFile] = useState<string | null>(null);
  const [mergeMethod, setMergeMethod] = useState<"squash" | "merge" | "rebase">("squash");
  const [mergePopoverOpen, setMergePopoverOpen] = useState(false);
  const [approvePopoverOpen, setApprovePopoverOpen] = useState(false);
  const [approveBody, setApproveBody] = useState("");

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
      ? `CI 待审批 (${ciActionRequiredCount})`
      : ciFailingCount > 0
        ? `CI 失败 (${ciFailingCount})`
        : ciTotalCount > 0 && ciPassedCount === ciTotalCount
          ? `CI 通过 (${ciPassedCount}/${ciTotalCount})`
          : ciTotalCount > 0
            ? `CI ${ciPassedCount}/${ciTotalCount}`
            : `CI ${ciOverall}`;

  const ruleSourceLabel =
    approval?.rule_source === "asf_yaml"
      ? ".asf.yaml 分支保护"
      : approval?.rule_source === "branch_protection"
        ? "GitHub 分支保护"
        : approval?.rule_source === "ruleset"
          ? "GitHub Ruleset"
          : approval?.rule_source === "github_inferred"
            ? "GitHub 保护推断"
            : "默认规则";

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
      label = "要求修改";
    } else if (reqCnt > 0) {
      tone = approval.approvals_satisfied ? "emerald" : "amber";
      label = approval.approvals_satisfied
        ? `已批准 ${validCnt}/${reqCnt}`
        : `待批准 ${validCnt}/${reqCnt}`;
    } else if (validCnt > 0) {
      tone = "emerald";
      label = `已批准 ${validCnt}`;
    } else if (approval.review_decision === "REVIEW_REQUIRED") {
      tone = "amber";
      label = "待批准";
    } else {
      return null;
    }

    return (
      <Popover>
        <PopoverTrigger asChild>
          <button
            type="button"
            className="cursor-pointer transition-opacity hover:opacity-85"
            title="点击查看 Approve 详情与合入门槛校验"
          >
            <QuietBadge tone={tone} dot className="font-mono-code">
              {label}
            </QuietBadge>
          </button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-80">
          <div className="space-y-3 text-[13px]">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-foreground">Approve 合入门槛</span>
              <span className="rounded bg-secondary px-1.5 py-0.5 font-mono-code text-[11px] text-muted-foreground">
                {ruleSourceLabel}
              </span>
            </div>

            <div className="rounded-lg border border-border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
              {reqCnt > 0 ? (
                <span>
                  目标分支 <code className="font-mono-code text-foreground">{pr.base_branch}</code>{" "}
                  需要至少 <strong className="text-foreground">{reqCnt}</strong> 个具备仓库写权限的
                  Approve（当前有效{" "}
                  <strong className="text-foreground">
                    {validCnt}/{reqCnt}
                  </strong>
                  {ineligCnt > 0 ? `，另有 ${ineligCnt} 个不计入` : ""}）。
                </span>
              ) : (
                <span>当前分支未配置强制 Approve 人数门槛。</span>
              )}
              {approval.dismiss_stale_reviews && (
                <div className="mt-1 text-[11px] text-muted-foreground">
                  已开启新提交自动失效旧 Approve（dismiss stale reviews）。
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
                              计入合入门槛
                            </span>
                          ) : (
                            <span className="rounded bg-[var(--tone-amber-bg)] px-1.5 py-0.5 text-[10px] text-[var(--tone-amber-fg)]">
                              不计入
                            </span>
                          )
                        ) : rv.state === "CHANGES_REQUESTED" ? (
                          <span className="rounded bg-[var(--tone-rose-bg)] px-1.5 py-0.5 text-[10px] text-[var(--tone-rose-fg)]">
                            要求修改
                          </span>
                        ) : (
                          <span className="rounded bg-secondary px-1.5 py-0.5 text-[10px] text-muted-foreground">
                            已失效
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
                暂无维护者提交 Approve / Changes Requested。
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
              <span className="text-[var(--tone-emerald-fg)]">已 Approve</span>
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
            <span>{isApprovingPr ? "提交中..." : "Approve"}</span>
          </Button>
        </PopoverTrigger>
        <PopoverContent align="end" className="w-80">
          <div className="space-y-3 text-[13px]">
            <div className="space-y-1">
              <div className="font-semibold text-foreground">批准此 Pull Request</div>
              <p className="text-xs leading-relaxed text-muted-foreground">
                将以你的 GitHub 账号{" "}
                <strong className="font-mono-code text-foreground">@{user?.github_login}</strong>{" "}
                提交 <strong className="text-foreground">Approve</strong>（具备写权限，计入{" "}
                <code className="font-mono-code text-foreground">{pr.base_branch}</code> 合入门槛）。
              </p>
            </div>

            <textarea
              rows={2}
              value={approveBody}
              onChange={(e) => setApproveBody(e.target.value)}
              placeholder="可选：填写批准评语（例如 LGTM）"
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
                {isApprovingPr ? "正在提交..." : `以 @${user?.github_login} 确认 Approve`}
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
              <span>合并 PR</span>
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
                {totalGateCount > 0 ? `合并 (${passedGateCount}/${totalGateCount})` : "合并"}
              </span>
            </Button>
          )}
        </PopoverTrigger>
        <PopoverContent align="end" className="w-88">
          <div className="space-y-3 text-[13px]">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-foreground">
                {pr.can_merge ? "合并门禁全部通过" : "合并门禁未完全满足"}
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
                            立即 Approve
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
                              批准 CI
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
                    aria-label="合并方式"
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
                      ? "正在合并..."
                      : `以 @${user?.github_login} 合并 (${effectiveMergeMethod})`}
                  </span>
                </Button>
              </>
            ) : (
              <p className="text-[11px] leading-relaxed text-muted-foreground">
                满足上方所有阻断条件后自动解锁合并；合并前系统会再次向 GitHub 实时复核保护规则。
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
        <header className="shrink-0 border-b border-border bg-background px-7 pb-0 pt-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2.5 text-[13px] text-muted-foreground">
              <button
                type="button"
                onClick={onBackToDirectory}
                className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg px-2 py-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground cursor-pointer"
              >
                <ArrowLeft className="h-4 w-4" />
                <span>Pull Requests</span>
              </button>

              <PRStateIcon pr={pr} />

              <span className="font-mono-code font-medium text-foreground">
                #{pr.pr_number}
              </span>

              <QuietBadge tone="neutral" dot>
                待审查
              </QuietBadge>

              {pr.draft && <QuietBadge tone="neutral">Draft</QuietBadge>}

              {pr.has_conflict && pr.state === "open" && (
                <button
                  type="button"
                  onClick={() => setLens("patch-ci")}
                  className="cursor-pointer transition-opacity hover:opacity-85"
                  title="点击前往主干合并冲突工作台"
                >
                  <QuietBadge tone="scarlet" dot>
                    合并冲突
                  </QuietBadge>
                </button>
              )}

              <button
                type="button"
                onClick={() => setLens("patch-ci")}
                className="cursor-pointer transition-opacity hover:opacity-85"
                title="点击查看 CI 详情与 AI 失败诊断"
              >
                <QuietBadge tone={ct} dot className="font-mono-code">
                  {ciPillLabel}
                </QuietBadge>
              </button>

              {renderApprovalBadge()}

              {pr.html_url && (
                <a
                  href={pr.html_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground"
                >
                  <span>GitHub</span>
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              )}
            </div>

            <div className="flex items-center gap-2">
              <Tooltip content="从 GitHub 同步最新提交、时间线与 CI 状态">
                <Button
                  type="button"
                  variant="outline"
                  size="icon"
                  disabled={isRefreshBusy}
                  onClick={onRefreshFromGitHub}
                  aria-label="刷新 PR"
                >
                  <RefreshCw className={`h-4 w-4 ${isRefreshBusy ? "animate-spin" : ""}`} />
                </Button>
              </Tooltip>

              <Tooltip
                content={
                  pr.draft
                    ? "当前 PR 处于草稿 (Draft) 状态，作者转为 Ready for review 后方可发起审查"
                    : "启动 DeepAgents 对该 PR 进行深度代码与分布式事务审查"
                }
              >
                <span>
                  <Button
                    type="button"
                    variant={pr.draft ? "secondary" : "default"}
                    size="default"
                    disabled={isReviewBusy || pr.draft || !pr.can_start_review}
                    onClick={onStartOrReReview}
                  >
                    {isReviewBusy ? (
                      <MatrixLoader label="正在拉取主干并审查..." />
                    ) : (
                      <>
                        {pr.draft ? <Lock className="h-4 w-4" /> : <Play className="h-4 w-4" />}
                        <span>开始 AI 审查</span>
                      </>
                    )}
                  </Button>
                </span>
              </Tooltip>

              {renderApproveControl()}
              {renderMergeControl()}
            </div>
          </div>

          <div className="mt-3 flex flex-wrap items-baseline justify-between gap-4 pb-3">
            <h1 className="text-[19px] font-semibold leading-snug tracking-[-0.02em] text-foreground">
              {pr.title}
            </h1>
            <span className="inline-flex items-center gap-2 font-mono-code text-xs text-muted-foreground">
              <span>@{pr.author_login}</span>
              <span>·</span>
              <GitBranch className="h-3.5 w-3.5" />
              <span>{`${pr.head_branch} → ${pr.base_branch}`}</span>
              {(pr.additions > 0 || pr.deletions > 0) && (
                <>
                  <span>·</span>
                  <span className="text-[var(--tone-emerald-fg)]">+{pr.additions}</span>
                  <span className="text-[var(--tone-rose-fg)]">-{pr.deletions}</span>
                </>
              )}
            </span>
          </div>

          <SpringTabs<StudioLens>
            layoutId="studio-unreviewed-lens"
            variant="underline"
            value={lens}
            onChange={setLens}
            options={[
              {
                id: "walkthrough",
                label: "PR 概览",
                icon: <FileText className="h-4 w-4" />,
              },
              {
                id: "diff",
                label: "代码 Diff",
                count: diffSections.length || undefined,
                icon: <Code2 className="h-4 w-4" />,
              },
              {
                id: "timeline",
                label: "动态时间线",
                count: timelineCount || undefined,
                icon: <MessageSquare className="h-4 w-4" />,
              },
              {
                id: "patch-ci",
                label: "CI 与冲突",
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
        </header>

        <div className="min-h-0 flex-1 overflow-y-auto">
          {lens === "walkthrough" && (
            <div className="mx-auto max-w-[1160px] space-y-5 px-7 py-6">
              {pr.has_conflict && pr.state === "open" && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] px-5 py-3.5">
                  <div className="flex items-center gap-2.5 text-[13.5px] font-medium text-[var(--tone-rose-fg)]">
                    <AlertTriangle className="h-4 w-4 shrink-0" />
                    <span>
                      当前 PR 与目标主干 {pr.base_branch} 存在合并冲突
                      {prConflicts.length > 0
                        ? "（已生成 AI 消解预览草案，待人工确认）"
                        : "，可让 AI 语义分析并生成消解预览草案。"}
                    </span>
                  </div>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={() => setLens("patch-ci")}
                  >
                    <GitMerge className="h-3.5 w-3.5" />
                    <span>{prConflicts.length > 0 ? "查看消解草案" : "去处理冲突"}</span>
                  </Button>
                </div>
              )}

              {ciActionRequiredCount > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--tone-amber-border)] bg-[var(--tone-amber-bg)] px-5 py-3.5">
                  <div className="flex items-center gap-2.5 text-[13.5px] font-medium text-[var(--tone-amber-fg)]">
                    <Clock className="h-4 w-4 shrink-0" />
                    <span>
                      首次贡献者 PR：{ciActionRequiredCount} 个 GitHub Actions 工作流等待仓库维护者审批运行。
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
                        <span>{isApprovingCI ? "正在批准..." : "批准并运行 CI"}</span>
                      </Button>
                    )}
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      onClick={() => setLens("patch-ci")}
                    >
                      <span>查看工作流</span>
                    </Button>
                  </div>
                </div>
              )}

              {ciFailingCount > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] px-5 py-3.5">
                  <div className="flex items-center gap-2.5 text-[13.5px] font-medium text-[var(--tone-rose-fg)]">
                    <XCircle className="h-4 w-4 shrink-0" />
                    <span>
                      检测到 {ciFailingCount} 项 CI 检查失败
                      {effectiveCi?.ai_diagnosis?.status === "COMPLETED"
                        ? "（AI 已自动完成失败根因分析）"
                        : "（AI 正在自动分析失败日志...）"}
                    </span>
                  </div>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={() => setLens("patch-ci")}
                  >
                    <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                    <span>查看 CI 与 AI 诊断</span>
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
                      作者原始 PR 说明
                    </span>
                    <span className="font-mono-code text-xs text-muted-foreground">
                      @{pr.author_login}
                    </span>
                  </div>
                  <RichMarkdown content={pr.body} />
                </div>
              ) : (
                <div className="surface-card rounded-xl p-6 text-center text-sm text-muted-foreground">
                  作者未填写 PR 描述，可切换到「代码 Diff」或「动态时间线」查看变更与互动记录。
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
              readOnlyPreview
              onToggleSelect={() => {}}
              onSelectBatch={() => {}}
              onPublishSelected={() => {}}
              isPublishing={false}
              darkTheme={darkTheme}
              focusFile={focusFile}
            />
          )}

          {lens === "timeline" && (
            <PRTimelinePanel
              timeline={pr.timeline}
              prNumber={pr.pr_number}
              onJumpToFile={(fp) => {
                setFocusFile(fp);
                setLens("diff");
              }}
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
      </div>
    );
  }

  /* ────────────────────────────────────────────────────────────────────────
   * CASE B: REVIEWED PULL REQUEST (`detail !== null`)
   * ──────────────────────────────────────────────────────────────────────── */
  const isRunActive = detail.status === "QUEUED" || detail.status === "RUNNING";
  const isRunFailed = detail.status === "FAILED";
  const verdict = getVerdictMeta(detail.merge_verdict);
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
        {/* Clean Header */}
        <header className="shrink-0 border-b border-border bg-background px-7 pb-0 pt-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2.5 text-[13px] text-muted-foreground">
              <button
                type="button"
                onClick={onBackToDirectory}
                className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-2 py-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground cursor-pointer"
              >
                <ArrowLeft className="h-4 w-4" />
                <span>Pull Requests</span>
              </button>

              <PRStateIcon pr={pr} />

              <span className="font-mono-code font-medium text-foreground">
                #{pr.pr_number}
              </span>

              {pr.state === "merged" ? (
                <QuietBadge tone="emerald" dot>
                  {`已由 @${pr.merged_by_login || "maintainer"} 合并`}
                </QuietBadge>
              ) : isRunActive ? (
                <QuietBadge tone="cobalt" dot pulse>
                  AI 审查中
                </QuietBadge>
              ) : isRunFailed ? (
                <QuietBadge tone="scarlet" dot>
                  审查失败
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
                  title="点击前往主干合并冲突工作台"
                >
                  <QuietBadge tone="scarlet" dot>
                    合并冲突
                  </QuietBadge>
                </button>
              )}

              <button
                type="button"
                onClick={() => setLens("patch-ci")}
                className="cursor-pointer transition-opacity hover:opacity-85"
                title="点击查看 CI 检查详情与 AI 诊断"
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

              {runHistory.length > 1 && (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <button
                      type="button"
                      className="inline-flex items-center gap-1 rounded-md border border-border bg-secondary/70 px-2.5 py-0.5 text-xs text-foreground hover:bg-accent cursor-pointer"
                    >
                      <History className="h-3.5 w-3.5 text-muted-foreground" />
                      <span>{`第 ${activeRunNumber} 轮`}</span>
                      <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                    </button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start" className="w-60">
                    {runHistory.map((rh, idx) => {
                      const rNum = runHistory.length - idx;
                      const vm = getVerdictMeta(rh.merge_verdict);
                      return (
                        <DropdownMenuItem
                          key={rh.id}
                          onSelect={() => onSelectRunHistory(rh.id)}
                        >
                          <StatusDot tone={vm.tone} />
                          <div className="flex min-w-0 flex-1 items-center justify-between gap-2 text-xs">
                            <span className="font-mono-code">
                              {`第 ${rNum} 轮 · ${(rh.head_sha || "").slice(0, 7)}`}
                            </span>
                            <span className="text-muted-foreground">
                              {`@${rh.triggered_by_login || "bot"}`}
                            </span>
                          </div>
                        </DropdownMenuItem>
                      );
                    })}
                  </DropdownMenuContent>
                </DropdownMenu>
              )}

              {pr.html_url && (
                <a
                  href={pr.html_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground"
                >
                  <span>GitHub</span>
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              )}
            </div>

            {/* Right Action Bar */}
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              {pr.state === "open" && (
                <Tooltip content="从 GitHub 同步该 PR 最新提交与 CI 状态">
                  <Button
                    type="button"
                    variant="outline"
                    size="icon"
                    disabled={isRefreshBusy}
                    onClick={onRefreshFromGitHub}
                    aria-label="从 GitHub 刷新 PR"
                  >
                    <RefreshCw
                      className={`h-4 w-4 ${isRefreshBusy ? "animate-spin" : ""}`}
                    />
                  </Button>
                </Tooltip>
              )}

              {detail.token_usage && (detail.token_usage.total_tokens || 0) > 0 && (
                <Popover>
                  <PopoverTrigger asChild>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      title="本轮审查 Token 与预估 API 费用明细"
                    >
                      <Coins className="h-3.5 w-3.5 text-muted-foreground" />
                      <span className="font-mono-code tabular-nums text-xs text-muted-foreground">
                        {formatCompactTokens(detail.token_usage.total_tokens || 0)}
                        {typeof detail.token_usage.estimated_cost_cny === "number"
                          ? ` · ¥${detail.token_usage.estimated_cost_cny.toFixed(2)}`
                          : typeof detail.token_usage.estimated_cost_usd === "number"
                            ? ` · $${detail.token_usage.estimated_cost_usd.toFixed(2)}`
                            : ""}
                      </span>
                    </Button>
                  </PopoverTrigger>
                  <PopoverContent align="end" className="w-80">
                    <div className="space-y-3 text-[13px]">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-foreground">本轮 Token 与成本</span>
                        <span className="font-mono-code text-xs font-semibold text-foreground">
                          {typeof detail.token_usage.estimated_cost_cny === "number"
                            ? `≈ ¥${detail.token_usage.estimated_cost_cny.toFixed(2)}`
                            : ""}
                          {typeof detail.token_usage.estimated_cost_usd === "number"
                            ? ` ($${detail.token_usage.estimated_cost_usd.toFixed(3)})`
                            : ""}
                        </span>
                      </div>

                      <div className="space-y-1.5 rounded-lg border border-border bg-muted/40 p-3 text-xs text-muted-foreground">
                        <div className="flex justify-between">
                          <span>LLM 调用次数</span>
                          <span className="font-mono-code tabular-nums text-foreground">
                            {detail.token_usage.total_calls || 0} 次
                          </span>
                        </div>
                        <div className="flex justify-between">
                          <span>新输入 / 缓存命中</span>
                          <span className="font-mono-code tabular-nums text-foreground">
                            {formatCompactTokens(detail.token_usage.uncached_input_tokens || 0)} /{" "}
                            {formatCompactTokens(detail.token_usage.cached_input_tokens || 0)} (
                            {Math.round((detail.token_usage.cache_hit_rate || 0) * 100)}%)
                          </span>
                        </div>
                        <div className="flex justify-between">
                          <span>输出 (含推理)</span>
                          <span className="font-mono-code tabular-nums text-foreground">
                            {formatCompactTokens(detail.token_usage.output_tokens || 0)} (
                            {formatCompactTokens(detail.token_usage.reasoning_tokens || 0)})
                          </span>
                        </div>
                      </div>

                      {detail.token_usage.by_model &&
                        Object.keys(detail.token_usage.by_model).length > 0 && (
                          <div className="space-y-1.5">
                            <div className="text-[11px] font-medium text-muted-foreground">
                              按模型分布
                            </div>
                            <div className="space-y-1">
                              {Object.entries(detail.token_usage.by_model).map(([m, stat]) => (
                                <div
                                  key={m}
                                  className="flex items-center justify-between rounded-md bg-secondary/50 px-2.5 py-1.5 text-xs"
                                >
                                  <span className="font-mono-code text-foreground">{m}</span>
                                  <span className="font-mono-code tabular-nums text-muted-foreground">
                                    {stat.calls}次 · {formatCompactTokens(stat.total_tokens)} · $
                                    {stat.estimated_cost_usd.toFixed(3)}
                                  </span>
                                </div>
                              ))}
                            </div>
                          </div>
                        )}

                      {detail.token_usage.by_agent &&
                        Object.keys(detail.token_usage.by_agent).length > 0 && (
                          <div className="space-y-1.5">
                            <div className="text-[11px] font-medium text-muted-foreground">
                              按智能体分布
                            </div>
                            <div className="space-y-1">
                              {Object.entries(detail.token_usage.by_agent).map(([ag, stat]) => (
                                <div
                                  key={ag}
                                  className="flex items-center justify-between rounded-md bg-secondary/40 px-2.5 py-1 text-xs"
                                >
                                  <span className="font-mono-code text-foreground/90">{ag}</span>
                                  <span className="font-mono-code tabular-nums text-muted-foreground">
                                    {stat.calls}次 · {formatCompactTokens(stat.total_tokens)} · $
                                    {stat.estimated_cost_usd.toFixed(3)}
                                  </span>
                                </div>
                              ))}
                            </div>
                          </div>
                        )}
                    </div>
                  </PopoverContent>
                </Popover>
              )}

              {ws && canManageWorkspace && (
                <Popover>
                  <PopoverTrigger asChild>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      title="工作区容器状态"
                    >
                      <StatusDot tone={wsTone} pulse={ws.status === "ACTIVE"} />
                      <Box className="h-3.5 w-3.5 text-muted-foreground" />
                      <span className="font-mono-code text-xs text-muted-foreground">
                        {ws.status === "DESTROYED"
                          ? "已销毁"
                          : formatCountdown(ws.remaining_ttl_seconds)}
                      </span>
                    </Button>
                  </PopoverTrigger>
                  <PopoverContent align="end">
                    <div className="space-y-3 text-[13px]">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold">审查工作区</span>
                        <QuietBadge tone={wsTone} dot>
                          {ws.status}
                        </QuietBadge>
                      </div>
                      <div className="space-y-1.5 rounded-lg border border-border bg-muted/40 p-3 text-xs text-muted-foreground">
                        <div className="flex justify-between">
                          <span>自动清理倒计时</span>
                          <span className="font-mono-code text-foreground">
                            {ws.status === "DESTROYED"
                              ? "已销毁"
                              : formatCountdown(ws.remaining_ttl_seconds)}
                          </span>
                        </div>
                        <div className="flex justify-between">
                          <span>复用唤醒次数</span>
                          <span className="font-mono-code text-foreground">
                            {ws.reactivation_count} 次
                          </span>
                        </div>
                      </div>
                      {ws.status !== "DESTROYED" && (
                        <div className="flex items-center gap-2">
                          {ws.status === "ACTIVE" && (
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              className="flex-1"
                              disabled={busyAction === "ws-suspend"}
                              onClick={() => onWorkspaceAction(ws.id, "suspend")}
                            >
                              <PauseCircle className="h-3.5 w-3.5" /> 挂起
                            </Button>
                          )}
                          <Button
                            type="button"
                            variant="destructive"
                            size="sm"
                            className="flex-1"
                            disabled={busyAction === "ws-destroy"}
                            onClick={() => onWorkspaceAction(ws.id, "destroy")}
                          >
                            <Trash2 className="h-3.5 w-3.5" /> 销毁
                          </Button>
                        </div>
                      )}
                    </div>
                  </PopoverContent>
                </Popover>
              )}

              {/* Re-Review Button */}
              {pr.state === "open" && (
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
                          <span>{isReviewBusy ? "审查中..." : "重新审查"}</span>
                        </>
                      ) : (
                        <>
                          <Lock className="h-3.5 w-3.5 text-muted-foreground" />
                          <span>
                            {pr.total_findings_count > 0
                              ? `重新审查 (${handledFindingsCount}/${pr.total_findings_count})`
                              : "重新审查"}
                          </span>
                        </>
                      )}
                    </Button>
                  </span>
                </Tooltip>
              )}

              {/* Human PR Approve & Strictly Gated Merge Controls */}
              {renderApproveControl()}
              {renderMergeControl()}

              <Button
                type="button"
                variant={traceDrawerOpen ? "secondary" : "outline"}
                size="sm"
                onClick={onToggleTraceDrawer}
              >
                <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                <span>AI 助手</span>
              </Button>
            </div>
          </div>

          {/* Title & Branch Row */}
          <div className="mt-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 pb-3">
            <h1 className="text-[19px] font-semibold leading-snug tracking-[-0.02em] text-foreground">
              {pr.title}
            </h1>
            <span className="inline-flex items-center gap-2 font-mono-code text-xs text-muted-foreground">
              <span>@{pr.author_login}</span>
              <span>·</span>
              <span>{`${pr.head_branch} → ${pr.base_branch} (${pr.head_sha.slice(0, 7)})`}</span>
              <span>·</span>
              <span className="text-[var(--tone-emerald-fg)]">+{pr.additions}</span>
              <span className="text-[var(--tone-rose-fg)]">-{pr.deletions}</span>
            </span>
          </div>

          {/* 4 Focused Tabs */}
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
                label: "审查报告",
                count: !isRunActive && detail.findings.length ? detail.findings.length : undefined,
                icon: <FileText className="h-4 w-4" />,
              },
              {
                id: "diff",
                label: "代码 Diff",
                count: diffSections.length || undefined,
                icon: <Code2 className="h-4 w-4" />,
              },
              {
                id: "timeline",
                label: "动态时间线",
                count: timelineCount || undefined,
                icon: <MessageSquare className="h-4 w-4" />,
              },
              {
                id: "patch-ci",
                label: "CI 与冲突",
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
                        作者原始 PR 说明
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
                        作者未填写 PR 描述。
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
                          label="DeepAgents 正在隔离沙箱中深度分析代码、CI 状态与分布式事务不变量，完成后将自动生成审查结论..."
                          showElapsed
                        />
                        {!traceDrawerOpen && (
                          <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            onClick={() => onSetTraceDrawerOpen(true)}
                          >
                            查看实时推理轨迹
                          </Button>
                        )}
                      </div>
                      {latestTraceTitle && (
                        <div className="rounded-lg border border-border/70 bg-background/70 px-3.5 py-2 font-mono-code text-xs text-muted-foreground">
                          当前进度：{latestTraceTitle}
                        </div>
                      )}
                    </div>
                  )}

                  {isRunFailed && (
                    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] px-5 py-4 text-[13px] text-[var(--tone-rose-fg)]">
                      <div>
                        <div className="font-semibold">本轮 AI 审查执行失败</div>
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
                        <span>重新发起审查</span>
                      </Button>
                    </div>
                  )}

                  {/* Single Concise Verdict & Action Banner — ONLY shown once review actually completed! */}
                  {!isRunActive && !isRunFailed && (
                    <div className="surface-card flex flex-wrap items-center justify-between gap-4 rounded-xl px-5 py-4">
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
                                ? `该 PR 已由 @${pr.merged_by_login} 合并`
                                : verdict.label}
                            </span>

                            {pr.total_findings_count > 0 && (
                              <span className="text-[13px] text-muted-foreground">
                                · 已处理 {handledFindingsCount}/{pr.total_findings_count} 项意见
                              </span>
                            )}

                            {isAutoDraft && (
                              <QuietBadge tone="cobalt">AI 已自动预审 · 待确认提交</QuietBadge>
                            )}

                            {summaryPublished && publishedByLogin && (
                              <QuietBadge tone="emerald" dot>
                                {`已由 @${publishedByLogin} 提交至 GitHub`}
                              </QuietBadge>
                            )}

                            {hasConflict && pr.state === "open" && (
                              <QuietBadge tone="scarlet">存在合并冲突</QuietBadge>
                            )}

                            {failingCiCount > 0 && pr.state === "open" && (
                              <button
                                type="button"
                                onClick={() => setLens("patch-ci")}
                                className="cursor-pointer"
                              >
                                <QuietBadge tone="scarlet">{`CI ${failingCiCount} 项失败`}</QuietBadge>
                              </button>
                            )}
                          </div>

                          <p className="text-[13.5px] text-muted-foreground">
                            {pr.state === "merged"
                              ? "关联的临时沙箱工作区已自动回收，历史审查记录永久归档。"
                              : pr.can_merge
                                ? pr.merge_gate_reason
                                : pr.total_findings_count > 0 && !pr.can_re_review
                                  ? pr.re_review_gate_reason
                                  : verdict.desc}
                          </p>
                        </div>
                      </div>

                      <div className="flex shrink-0 flex-wrap items-center gap-2">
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
                              content={`将以当前登录账号 @${user?.github_login || "me"} 的身份把审查总结与已选行内意见提交至 GitHub（不含左栏内部变更导读）`}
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
                            <span>{failingCiCount > 0 ? "诊断 CI 失败" : "查看冲突补丁"}</span>
                          </Button>
                        )}

                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => setLens("diff")}
                        >
                          <Code2 className="h-3.5 w-3.5" />
                          <span>查看代码 Diff</span>
                        </Button>
                      </div>
                    </div>
                  )}

                  {/* Immediately Visible Issues List */}
                  {detail.findings.length > 0 && (
                    <section className="space-y-3.5">
                      <div className="flex items-center justify-between">
                        <h2 className="text-[15px] font-semibold text-foreground">
                          审查发现的问题 ({detail.findings.length})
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
                              ? "取消全选"
                              : `全选待发布 (${pendingPublishIds.length})`}
                          </button>
                        )}
                      </div>

                      <div className="space-y-3.5">
                        {detail.findings.map((f) => (
                          <FindingCard
                            key={f.id}
                            finding={f}
                            selected={selectedFindingIds.includes(f.id)}
                            canMarkFalsePositive={canMarkFalsePositive}
                            showFileLink
                            onJumpToFile={openFileInDiff}
                            onToggleSelect={() => onToggleSelectFinding(f.id)}
                            onResolveFinding={onResolveFinding}
                          />
                        ))}
                      </div>
                    </section>
                  )}

                  {/* Chief Reviewer Summary */}
                  {detail.summary_markdown && (
                    <section className="surface-card rounded-xl p-6">
                      <h2 className="mb-3 border-b border-border pb-3 text-[15px] font-semibold text-foreground">
                        审查总结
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
              isPublishing={busyAction === "publish"}
              darkTheme={darkTheme}
              focusFile={focusFile}
            />
          )}

          {lens === "timeline" && (
            <PRTimelinePanel
              timeline={pr.timeline}
              prNumber={pr.pr_number}
              onJumpToFile={openFileInDiff}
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
    </div>
  );
}
