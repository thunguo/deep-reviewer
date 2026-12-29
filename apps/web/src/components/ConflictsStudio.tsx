"use client";

import { useState } from "react";
import { DiffModeEnum, DiffView } from "@git-diff-view/react";
import {
  AlertOctagon,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Columns2,
  Download,
  ExternalLink,
  GitBranch,
  GitMerge,
  KeyRound,
  Lock,
  Play,
  RefreshCw,
  Rows3,
  Send,
  ShieldCheck,
  Sparkles,
  Terminal,
  Trash2,
  Upload,
} from "lucide-react";
import type {
  CISummary,
  ConflictItem,
  PullRequestItem,
  ReviewRunDetail,
} from "@/lib/types";
import { ciTone } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { MatrixLoader } from "@/components/beautifului/primitives";
import { splitMultiFileDiff } from "@/components/DiffReviewPanel";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/primitives";
import { MorphCopyButton, RichMarkdown } from "@/components/ui/rich-markdown";
import { SpringTabs } from "@/components/ui/spotlight";

export interface CIDiagnosisResult {
  checkName: string;
  markdown: string;
  model?: string;
}

interface ConflictsStudioProps {
  pr?: PullRequestItem | null;
  conflicts: ConflictItem[];
  activeReview: ReviewRunDetail | null;
  ciSummary?: CISummary | null;
  busyAction: string | null;
  darkTheme?: boolean;
  viewerLogin?: string;
  hasPersonalPat?: boolean;
  canApproveCI?: boolean;
  isApprovingCI?: boolean;
  isDiagnosingCI?: boolean;
  isResolvingConflict?: boolean;
  ciDiagnosis?: CIDiagnosisResult | null;
  onApproveCI?: () => void;
  onOpenPatDialog?: () => void;
  onReDiagnoseCI?: () => void;
  onDiagnoseCI?: (checkName: string, detailText?: string) => void;
  onGenerateConflictDraft?: () => void;
  onPushConflictDraft?: (conflictId: string) => void;
  onDiscardConflictDraft?: (conflictId: string) => void;
  onPublishConflict: (conflictId: string) => void;
  onCopy: (msg: string) => void;
  embedded?: boolean;
}

export function ConflictsStudio({
  pr,
  conflicts,
  activeReview,
  ciSummary,
  busyAction,
  darkTheme = true,
  viewerLogin,
  hasPersonalPat = false,
  canApproveCI = false,
  isApprovingCI = false,
  isDiagnosingCI = false,
  isResolvingConflict = false,
  ciDiagnosis,
  onApproveCI,
  onOpenPatDialog,
  onReDiagnoseCI,
  onDiagnoseCI,
  onGenerateConflictDraft,
  onPushConflictDraft,
  onDiscardConflictDraft,
  onPublishConflict,
  onCopy,
  embedded = false,
}: ConflictsStudioProps) {
  const { t } = useI18n();
  const [patchDiffMode, setPatchDiffMode] = useState<"split" | "unified">("split");
  const [openPushConfirmId, setOpenPushConfirmId] = useState<string | null>(null);

  const effectiveCi: CISummary | null =
    (ciSummary && (ciSummary.total || ciSummary.overall || (ciSummary.checks?.length ?? 0) > 0)
      ? ciSummary
      : activeReview?.ci_summary) || null;

  const allChecks = effectiveCi?.checks || [];
  const failingChecks = effectiveCi?.failing || [];
  const actionRequiredChecks = allChecks.filter(
    (c) => c.status === "action_required" || c.conclusion === "action_required"
  );
  const actionRequiredNames = new Set(actionRequiredChecks.map((c) => c.name));
  const pendingChecks = (effectiveCi?.pending || []).filter(
    (name) => !actionRequiredNames.has(name)
  );
  const passedChecks = effectiveCi?.passed || [];
  const checkUrlByName = new Map<string, string>();
  for (const c of allChecks) {
    if (c.name && c.html_url) checkUrlByName.set(c.name, c.html_url);
  }

  const persistedDiag = effectiveCi?.ai_diagnosis || null;
  const diagIsRunning = isDiagnosingCI || persistedDiag?.status === "RUNNING";
  const effectiveDiagMarkdown =
    ciDiagnosis?.markdown || persistedDiag?.markdown || "";
  const effectiveDiagModel = ciDiagnosis?.model || persistedDiag?.model || "";
  const showDiagnosisCard = diagIsRunning || Boolean(effectiveDiagMarkdown);

  const hasConflict = Boolean(pr?.has_conflict);
  const canPushToBranch = Boolean(pr?.can_push_conflict_resolution);

  const downloadPatch = (c: ConflictItem) => {
    const blob = new Blob([c.git_apply_patch], { type: "text/x-patch;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `pr-${c.pr_number || "conflict"}-resolution.patch`;
    a.click();
    URL.revokeObjectURL(url);
    onCopy(t("conflicts.downloadedPatch"));
  };

  return (
    <div
      className={
        embedded
          ? "mx-auto max-w-[1200px] space-y-6 p-6"
          : "mx-auto max-w-[1200px] space-y-6 px-7 py-7"
      }
    >
      {!embedded && (
        <div className="flex items-center justify-between">
          <h1 className="text-xl font-semibold tracking-[-0.02em] text-foreground">
            {t("conflicts.pageTitle")}
          </h1>
          <QuietBadge tone="neutral">
            {t("conflicts.draftCount", { count: conflicts.length })}
          </QuietBadge>
        </div>
      )}

      {/* ═══════════════════════════════════════════════════════════════════
       * SECTION 1: MERGE CONFLICT WORKBENCH (Detection -> AI Draft -> Human Confirm)
       * ═══════════════════════════════════════════════════════════════════ */}
      <section className="space-y-4">
        {/* Case 1A: Conflict detected on GitHub, no draft generated yet */}
        {hasConflict && conflicts.length === 0 && (
          <div className="surface-card rounded-xl border-[var(--tone-rose-border)] p-5">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center gap-2.5">
                  <AlertTriangle className="h-4.5 w-4.5 text-[var(--tone-rose-fg)]" />
                  <h2 className="text-[15px] font-semibold text-foreground">
                    {t("conflicts.detectedTitle")}
                  </h2>
                  <QuietBadge tone="scarlet" dot>
                    CONFLICTING
                  </QuietBadge>
                  {pr?.head_repo_full_name && pr.head_branch && (
                    <span className="inline-flex items-center gap-1 font-mono-code text-xs text-muted-foreground">
                      <GitBranch className="h-3.5 w-3.5" />
                      {pr.head_repo_full_name}:{pr.head_branch} ← {pr.base_branch}
                    </span>
                  )}
                </div>
                <p className="max-w-3xl text-[13px] leading-relaxed text-muted-foreground">
                  {t("conflicts.detectedDesc", { branch: pr?.base_branch || "main" })}
                </p>
              </div>

              {onGenerateConflictDraft && (
                <Button
                  type="button"
                  variant="default"
                  size="default"
                  disabled={isResolvingConflict}
                  onClick={onGenerateConflictDraft}
                >
                  {isResolvingConflict ? (
                    <MatrixLoader label={t("conflicts.generating")} />
                  ) : (
                    <>
                      <Sparkles className="h-4 w-4" />
                      <span>{t("conflicts.generateBtn")}</span>
                    </>
                  )}
                </Button>
              )}
            </div>
          </div>
        )}

        {/* Case 1B: AI is regenerating a draft while viewing an existing one */}
        {isResolvingConflict && conflicts.length > 0 && (
          <div className="surface-card rounded-xl border-[var(--ai-accent-border)] bg-[var(--ai-accent-soft)]/30 px-5 py-4">
            <MatrixLoader label={t("conflicts.regenerating")} showElapsed />
          </div>
        )}

        {/* Case 1C: Conflict Resolution Drafts / Submitted Resolutions */}
        {conflicts.map((c) => {
          const isPushed = Boolean(c.pushed_at);
          const isPublishedComment = Boolean(c.published_at);
          const isDraft = !isPushed && !isPublishedComment;
          const isPushing = busyAction === `push-conflict-${c.id}`;
          const isPublishingComment = busyAction === `conflict-${c.id}`;
          const patchSections = splitMultiFileDiff(c.git_apply_patch || "");

          return (
            <div
              key={c.id}
              className={`surface-card space-y-5 rounded-xl p-5 ${
                isDraft ? "border-[var(--tone-amber-border)]" : ""
              }`}
            >
              {/* Top Status & Human Confirmation Bar */}
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
                <div className="flex flex-wrap items-center gap-2.5">
                  <GitMerge className="h-4.5 w-4.5 text-[var(--ai-accent)]" />
                  <span className="text-[15px] font-semibold text-foreground">
                    {t("conflicts.cardTitle", {
                      number: c.pr_number ?? pr?.pr_number ?? "",
                    })}
                  </span>

                  {isPushed ? (
                    <QuietBadge tone="emerald" dot>
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      {t("conflicts.pushedBadge", {
                        sha: (c.pushed_commit_sha || "").slice(0, 7),
                      })}
                    </QuietBadge>
                  ) : isPublishedComment ? (
                    <QuietBadge tone="emerald" dot>
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      {t("conflicts.publishedBadge")}
                    </QuietBadge>
                  ) : (
                    <QuietBadge tone="amber" dot>
                      {t("conflicts.draftBadge")}
                    </QuietBadge>
                  )}

                  <QuietBadge
                    tone={
                      c.verification_status.includes("VERIFIED") ||
                      c.verification_status.includes("PASS") ||
                      c.verification_status === "PUSHED_TO_BRANCH"
                        ? "emerald"
                        : "amber"
                    }
                  >
                    {c.verification_status.includes("VERIFIED") ||
                    c.verification_status.includes("PASS")
                      ? t("conflicts.verifiedPass")
                      : c.verification_status === "PUSHED_TO_BRANCH"
                        ? t("conflicts.verifiedPushed")
                        : t("conflicts.verifiedManual")}
                  </QuietBadge>
                </div>

                {/* Human-in-the-Loop Submit Controls */}
                <div className="flex flex-wrap items-center gap-2">
                  {isDraft && canPushToBranch && onPushConflictDraft && (
                    <>
                      {!hasPersonalPat && onOpenPatDialog && (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={onOpenPatDialog}
                        >
                          <KeyRound className="h-3.5 w-3.5 text-[var(--tone-amber-fg)]" />
                          <span>{t("conflicts.bindPat")}</span>
                        </Button>
                      )}

                      <Popover
                        open={openPushConfirmId === c.id}
                        onOpenChange={(o) => setOpenPushConfirmId(o ? c.id : null)}
                      >
                        <PopoverTrigger asChild>
                          <Button
                            type="button"
                            variant="emerald"
                            size="sm"
                            disabled={isPushing}
                          >
                            <Upload className="h-3.5 w-3.5" />
                            <span>
                              {isPushing
                                ? t("conflicts.pushing")
                                : t("conflicts.pushBtn")}
                            </span>
                          </Button>
                        </PopoverTrigger>
                        <PopoverContent align="end" className="w-80">
                          <div className="space-y-3 text-[13px]">
                            <div className="font-semibold text-foreground">
                              {t("conflicts.pushConfirmTitle")}
                            </div>
                            <p className="text-xs leading-relaxed text-muted-foreground">
                              {t("conflicts.pushConfirmDesc", {
                                login: viewerLogin || "self",
                              })}
                            </p>
                            <div className="rounded-lg border border-border bg-code-bg px-3 py-2 font-mono-code text-xs text-foreground">
                              {pr?.head_repo_full_name}:{pr?.head_branch}
                            </div>
                            <Button
                              type="button"
                              variant="emerald"
                              size="sm"
                              className="w-full"
                              disabled={isPushing}
                              onClick={() => {
                                setOpenPushConfirmId(null);
                                onPushConflictDraft(c.id);
                              }}
                            >
                              <Upload className="h-3.5 w-3.5" />
                              <span>{t("conflicts.pushConfirmBtn")}</span>
                            </Button>
                          </div>
                        </PopoverContent>
                      </Popover>
                    </>
                  )}

                  {!isPushed && (
                    <Button
                      type="button"
                      variant={isPublishedComment ? "secondary" : "default"}
                      size="sm"
                      onClick={() => onPublishConflict(c.id)}
                      disabled={isPublishedComment || isPublishingComment}
                    >
                      {isPublishedComment ? (
                        <>
                          <CheckCircle2 className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                          <span>{t("conflicts.publishedCommentBtn")}</span>
                        </>
                      ) : (
                        <>
                          <Send className="h-3.5 w-3.5" />
                          <span>{t("conflicts.publishCommentBtn")}</span>
                        </>
                      )}
                    </Button>
                  )}

                  {isDraft && onGenerateConflictDraft && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={isResolvingConflict}
                      onClick={onGenerateConflictDraft}
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      <span>{t("conflicts.regenerateBtn")}</span>
                    </Button>
                  )}

                  <MorphCopyButton
                    text={c.git_apply_patch}
                    label={t("conflicts.copyPatch")}
                    copiedLabel={t("common.copied")}
                    className="h-8 px-2.5 text-xs"
                    onCopied={() => onCopy(t("conflicts.copiedPatch"))}
                  />

                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => downloadPatch(c)}
                  >
                    <Download className="h-3.5 w-3.5" />
                    <span>{t("common.download")}</span>
                  </Button>

                  {isDraft && onDiscardConflictDraft && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      onClick={() => onDiscardConflictDraft(c.id)}
                      title={t("conflicts.discardDraft")}
                      aria-label={t("conflicts.discardDraft")}
                    >
                      <Trash2 className="h-3.5 w-3.5 text-muted-foreground" />
                    </Button>
                  )}
                </div>
              </div>

              {/* Conflicted File Pills */}
              {c.conflicted_files.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <span>
                    {t("conflicts.conflictedFiles", {
                      count: c.conflicted_files.length,
                    })}
                  </span>
                  {c.conflicted_files.map((f) => (
                    <code
                      key={f}
                      className="rounded-md border border-border bg-secondary px-2 py-0.5 font-mono-code text-xs text-foreground"
                    >
                      {f}
                    </code>
                  ))}
                </div>
              )}

              {/* Intent-Preserving Explanation */}
              {c.resolution_guide_markdown && (
                <div className="rounded-xl border border-border bg-rail/50 p-4 text-sm">
                  <RichMarkdown content={c.resolution_guide_markdown} />
                </div>
              )}

              {/* Interactive DiffView Preview of Resolved Files */}
              {c.git_apply_patch && (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[13.5px] font-semibold text-foreground">
                      {t("conflicts.diffPreviewTitle")}
                    </span>
                    <SpringTabs<"split" | "unified">
                      layoutId={`conflict-diff-mode-${c.id}`}
                      value={patchDiffMode}
                      onChange={setPatchDiffMode}
                      options={[
                        {
                          id: "split",
                          label: t("diff.modeSplit"),
                          icon: <Columns2 className="h-3.5 w-3.5" />,
                        },
                        {
                          id: "unified",
                          label: t("diff.modeUnified"),
                          icon: <Rows3 className="h-3.5 w-3.5" />,
                        },
                      ]}
                    />
                  </div>

                  {patchSections.length > 0 ? (
                    <div className="space-y-4">
                      {patchSections.map((sec) => (
                        <div
                          key={sec.filePath}
                          className="overflow-hidden rounded-xl border border-border"
                        >
                          <div className="flex items-center justify-between border-b border-border bg-rail/70 px-4 py-2 font-mono-code text-xs text-foreground">
                            <span>{sec.filePath}</span>
                            <span className="tabular-nums">
                              <span className="text-[var(--tone-emerald-fg)]">+{sec.additions}</span>{" "}
                              <span className="text-[var(--tone-rose-fg)]">-{sec.deletions}</span>
                            </span>
                          </div>
                          <div className="dr-diff-host overflow-x-auto text-[13px]">
                            <DiffView
                              data={{
                                oldFile: { fileName: sec.filePath, fileLang: sec.lang },
                                newFile: { fileName: sec.filePath, fileLang: sec.lang },
                                hunks: sec.hunks,
                              }}
                              diffViewMode={
                                patchDiffMode === "split"
                                  ? DiffModeEnum.Split
                                  : DiffModeEnum.Unified
                              }
                              diffViewTheme={darkTheme ? "dark" : "light"}
                              diffViewHighlight={true}
                              diffViewFontSize={13}
                            />
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="overflow-hidden rounded-xl border border-border bg-code-bg">
                      <pre className="overflow-x-auto p-4 font-mono-code text-xs leading-relaxed text-foreground/90">
                        {c.git_apply_patch}
                      </pre>
                    </div>
                  )}
                </div>
              )}

              {/* Verification Log */}
              {c.verification_log && (
                <div
                  className={`rounded-xl border p-4 ${
                    c.verification_status.includes("VERIFIED") ||
                    c.verification_status.includes("PASS")
                      ? "border-[var(--tone-emerald-border)] bg-[var(--tone-emerald-bg)]"
                      : "border-[var(--tone-amber-border)] bg-[var(--tone-amber-bg)]"
                  }`}
                >
                  <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-foreground">
                    <Terminal className="h-3.5 w-3.5" />
                    <span>{t("conflicts.verificationLogTitle")}</span>
                  </div>
                  <pre className="max-h-48 overflow-auto whitespace-pre-wrap font-mono-code text-xs text-foreground/90">
                    {c.verification_log}
                  </pre>
                </div>
              )}
            </div>
          );
        })}

        {/* Case 1D: Genuinely NO conflict */}
        {!hasConflict && conflicts.length === 0 && (
          <div className="surface-card flex items-center gap-3 rounded-xl px-5 py-4">
            <CheckCircle2 className="h-4.5 w-4.5 shrink-0 text-[var(--tone-emerald-fg)]" />
            <div className="text-[13.5px] text-foreground">
              {t("conflicts.noConflict", { branch: pr?.base_branch || "main" })}
            </div>
          </div>
        )}
      </section>

      {/* ═══════════════════════════════════════════════════════════════════
       * SECTION 2: GITHUB ACTIONS / CI CHECKS + PROACTIVE AI DIAGNOSIS
       * ═══════════════════════════════════════════════════════════════════ */}
      <section className="space-y-4">
        {showDiagnosisCard && (
          <div className="surface-card rounded-xl border-[var(--ai-accent-border)] p-5">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
              <div className="flex items-center gap-2 text-[14px] font-semibold text-foreground">
                <Sparkles className="h-4 w-4 text-[var(--ai-accent)]" />
                <span>
                  {t("conflicts.aiDiagTitle")}
                  {ciDiagnosis?.checkName ? ` · ${ciDiagnosis.checkName}` : ""}
                </span>
              </div>
              <div className="flex items-center gap-2">
                {effectiveDiagModel && (
                  <span className="font-mono-code text-xs text-muted-foreground">
                    {effectiveDiagModel}
                  </span>
                )}
                {!diagIsRunning && onReDiagnoseCI && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    onClick={onReDiagnoseCI}
                  >
                    <RefreshCw className="h-3 w-3" />
                    <span>{t("conflicts.reAnalyze")}</span>
                  </Button>
                )}
              </div>
            </div>

            {diagIsRunning ? (
              <div className="py-3">
                <MatrixLoader label={t("conflicts.diagRunning")} showElapsed />
              </div>
            ) : (
              <div className="text-sm leading-relaxed">
                <RichMarkdown content={effectiveDiagMarkdown} />
              </div>
            )}
          </div>
        )}

        {actionRequiredChecks.length > 0 && (
          <div className="rounded-xl border border-[var(--tone-amber-border)] bg-[var(--tone-amber-bg)] p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <div className="flex items-center gap-2 text-[14px] font-semibold text-[var(--tone-amber-fg)]">
                  <ShieldCheck className="h-4 w-4 shrink-0" />
                  <span>
                    {t("conflicts.actionRequiredTitle", {
                      count: actionRequiredChecks.length,
                    })}
                  </span>
                </div>
                <p className="text-xs leading-relaxed text-foreground/80">
                  {t("conflicts.actionRequiredDesc")}
                </p>
              </div>

              {canApproveCI && onApproveCI ? (
                <div className="flex flex-wrap items-center gap-2">
                  {!hasPersonalPat && onOpenPatDialog && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={onOpenPatDialog}
                    >
                      <KeyRound className="h-3.5 w-3.5" />
                      <span>{t("conflicts.bindClassicPat")}</span>
                    </Button>
                  )}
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
                        ? t("conflicts.approvingCi")
                        : t("conflicts.approveCiBtn", {
                            login: viewerLogin || "self",
                          })}
                    </span>
                  </Button>
                </div>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background/60 px-2.5 py-1.5 text-xs text-muted-foreground">
                  <Lock className="h-3.5 w-3.5" />
                  <span>{t("conflicts.writePermRequired")}</span>
                </span>
              )}
            </div>
          </div>
        )}

        <div className="surface-card rounded-xl p-5">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <h2 className="text-[15px] font-semibold text-foreground">
                {t("conflicts.ciSectionTitle")}
              </h2>
              {effectiveCi?.overall && effectiveCi.overall !== "none" && (
                <QuietBadge
                  tone={ciTone(effectiveCi.overall)}
                  dot
                  className="font-mono-code uppercase"
                >
                  {effectiveCi.overall === "action_required"
                    ? t("conflicts.ciActionRequired")
                    : effectiveCi.overall}
                </QuietBadge>
              )}
              {typeof effectiveCi?.total === "number" && effectiveCi.total > 0 && (
                <span className="font-mono-code text-xs text-muted-foreground">
                  {t("conflicts.ciPassedRatio", {
                    passed: effectiveCi.passed_count || 0,
                    total: effectiveCi.total,
                  })}
                </span>
              )}
            </div>

            {failingChecks.length > 0 && !diagIsRunning && onReDiagnoseCI && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={onReDiagnoseCI}
              >
                <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                <span>
                  {effectiveDiagMarkdown
                    ? t("conflicts.updateAiDiag")
                    : t("conflicts.runAiDiag")}
                </span>
              </Button>
            )}
          </div>

          {!effectiveCi ||
          (failingChecks.length === 0 &&
            actionRequiredChecks.length === 0 &&
            pendingChecks.length === 0 &&
            passedChecks.length === 0) ? (
            <p className="py-6 text-center text-sm text-muted-foreground">
              {t("conflicts.noCiWorkflows")}
            </p>
          ) : (
            <div className="space-y-3">
              {failingChecks.map((f, i) => {
                const link = f.html_url || checkUrlByName.get(f.name);
                return (
                  <div
                    key={`fail-${i}`}
                    className="rounded-xl border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] p-4 text-[13px]"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2.5">
                      <div className="flex min-w-0 items-center gap-2 font-medium text-[var(--tone-rose-fg)]">
                        <AlertOctagon className="h-4 w-4 shrink-0" />
                        <span className="truncate">{f.name}</span>
                        {f.conclusion && (
                          <span className="rounded bg-background/60 px-1.5 py-0.5 font-mono-code text-[11px] uppercase">
                            {f.conclusion}
                          </span>
                        )}
                      </div>

                      <div className="flex shrink-0 items-center gap-2">
                        {onDiagnoseCI && (
                          <Button
                            type="button"
                            variant="secondary"
                            size="xs"
                            disabled={diagIsRunning}
                            onClick={() =>
                              onDiagnoseCI(f.name, f.title || f.summary || f.conclusion)
                            }
                          >
                            <Sparkles className="h-3 w-3 text-[var(--ai-accent)]" />
                            <span>{t("conflicts.targetedDiag")}</span>
                          </Button>
                        )}

                        {link && (
                          <a
                            href={link}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 rounded-md border border-border bg-background/70 px-2 py-1 text-xs text-foreground hover:bg-background"
                          >
                            <span>{t("conflicts.logs")}</span>
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                      </div>
                    </div>

                    {f.title && (
                      <p className="mt-2 text-xs leading-relaxed text-foreground/90">
                        {f.title}
                      </p>
                    )}
                    {f.summary && (
                      <pre className="mt-2 max-h-36 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border/60 bg-code-bg/80 p-2.5 font-mono-code text-[11px] leading-relaxed text-foreground/85">
                        {f.summary}
                      </pre>
                    )}
                  </div>
                );
              })}

              {actionRequiredChecks.length > 0 && (
                <div className="divide-y divide-border overflow-hidden rounded-xl border border-[var(--tone-amber-border)] bg-[var(--tone-amber-bg)]/40">
                  {actionRequiredChecks.map((chk, idx) => (
                    <div
                      key={`ar-${chk.name}-${idx}`}
                      className="flex items-center justify-between gap-2.5 px-4 py-2.5 text-[13px]"
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <Clock className="h-4 w-4 shrink-0 text-[var(--tone-amber-fg)]" />
                        <span className="truncate font-medium text-foreground">
                          {chk.name}
                        </span>
                        <span className="shrink-0 rounded bg-background/70 px-1.5 py-0.5 text-[11px] text-[var(--tone-amber-fg)]">
                          {t("conflicts.awaitingApproval")}
                        </span>
                      </div>
                      {chk.html_url && (
                        <a
                          href={chk.html_url}
                          target="_blank"
                          rel="noreferrer"
                          className="shrink-0 text-muted-foreground hover:text-foreground"
                        >
                          <ExternalLink className="h-3.5 w-3.5" />
                        </a>
                      )}
                    </div>
                  ))}
                </div>
              )}

              {pendingChecks.map((name) => {
                const link = checkUrlByName.get(name);
                return (
                  <div
                    key={`pend-${name}`}
                    className="flex items-center justify-between gap-2 rounded-xl border border-[var(--tone-amber-border)] bg-[var(--tone-amber-bg)] px-4 py-2.5 text-[13px] text-[var(--tone-amber-fg)]"
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <Clock className="h-4 w-4 shrink-0" />
                      <span className="truncate">{name}</span>
                    </div>
                    {link && (
                      <a
                        href={link}
                        target="_blank"
                        rel="noreferrer"
                        className="shrink-0 hover:opacity-80"
                      >
                        <ExternalLink className="h-3.5 w-3.5" />
                      </a>
                    )}
                  </div>
                );
              })}

              {passedChecks.length > 0 && (
                <div className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-rail/40">
                  {passedChecks.map((name) => {
                    const link = checkUrlByName.get(name);
                    return (
                      <div
                        key={`pass-${name}`}
                        className="flex items-center justify-between gap-2.5 px-4 py-2.5 text-[13px]"
                      >
                        <div className="flex min-w-0 items-center gap-2.5">
                          <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--tone-emerald-fg)]" />
                          <span className="truncate text-foreground">{name}</span>
                        </div>
                        {link && (
                          <a
                            href={link}
                            target="_blank"
                            rel="noreferrer"
                            className="shrink-0 text-muted-foreground hover:text-foreground"
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
