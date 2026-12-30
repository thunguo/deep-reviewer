"use client";

import { useState } from "react";
import {
  CheckCircle2,
  Columns2,
  Copy,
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
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { CodeDiff } from "@astryxdesign/core/CodeDiff";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { Popover } from "@astryxdesign/core/Popover";
import { Section } from "@astryxdesign/core/Section";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { Spinner } from "@astryxdesign/core/Spinner";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import type {
  CISummary,
  ConflictItem,
  PullRequestItem,
  ReviewRunDetail,
} from "@/lib/types";
import { ciTone } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { splitMultiFileDiff } from "@/components/DiffReviewPanel";
import { RichMarkdown } from "@/components/ui/rich-markdown";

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

function toneToDot(
  tone: string
): "success" | "warning" | "error" | "accent" | "neutral" {
  if (tone === "emerald") return "success";
  if (tone === "scarlet" || tone === "rose") return "error";
  if (tone === "amber") return "warning";
  if (tone === "cobalt" || tone === "info") return "accent";
  return "neutral";
}

export function ConflictsStudio({
  pr,
  conflicts,
  activeReview,
  ciSummary,
  busyAction,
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
  const [patchDiffMode, setPatchDiffMode] = useState<"split" | "unified">(
    "split"
  );
  const [openPushConfirmId, setOpenPushConfirmId] = useState<string | null>(
    null
  );

  const effectiveCi: CISummary | null =
    (ciSummary &&
    (ciSummary.total ||
      ciSummary.overall ||
      (ciSummary.checks?.length ?? 0) > 0)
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

  const copyPatch = async (patch: string) => {
    try {
      await navigator.clipboard?.writeText(patch);
      onCopy(t("conflicts.copiedPatch"));
    } catch {
      // ignore clipboard error
    }
  };

  const downloadPatch = (c: ConflictItem) => {
    const blob = new Blob([c.git_apply_patch], {
      type: "text/x-patch;charset=utf-8",
    });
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
          ? "mx-auto max-w-[1160px] divide-y divide-border/70 px-6 py-4"
          : "mx-auto max-w-[1160px] divide-y divide-border/70 px-7 py-6"
      }
    >
      {!embedded && (
        <div className="flex items-center justify-between pb-4">
          <Heading level={2} weight="semibold">
            {t("conflicts.pageTitle")}
          </Heading>
          <Badge
            variant="neutral"
            label={t("conflicts.draftCount", { count: conflicts.length })}
          />
        </div>
      )}

      {/* ═══════════════════════════════════════════════════════════════════
       * SECTION 1: MERGE CONFLICT WORKBENCH
       * ═══════════════════════════════════════════════════════════════════ */}
      <Section variant="transparent" padding={0}>
        <div className="space-y-4 py-4">
          {/* Case 1A: Conflict detected, no draft generated yet */}
          {hasConflict && conflicts.length === 0 && (
            <Banner
              status="error"
              title={t("conflicts.detectedTitle")}
              description={t("conflicts.detectedDesc", {
                branch: pr?.base_branch || "main",
              })}
              endContent={
                onGenerateConflictDraft ? (
                  <Button
                    size="sm"
                    variant="primary"
                    isLoading={isResolvingConflict}
                    icon={<Sparkles className="h-3.5 w-3.5" />}
                    label={
                      isResolvingConflict
                        ? t("conflicts.generating")
                        : t("conflicts.generateBtn")
                    }
                    onClick={onGenerateConflictDraft}
                  />
                ) : undefined
              }
            />
          )}

          {/* Case 1B: Regenerating while viewing existing draft */}
          {isResolvingConflict && conflicts.length > 0 && (
            <Banner
              status="info"
              title={t("conflicts.regenerating")}
              endContent={<Spinner size="sm" />}
            />
          )}

          {/* Case 1C: Conflict Resolution Drafts */}
          {conflicts.map((c) => {
            const isPushed = Boolean(c.pushed_at);
            const isPublishedComment = Boolean(c.published_at);
            const isDraft = !isPushed && !isPublishedComment;
            const isPushing = busyAction === `push-conflict-${c.id}`;
            const isPublishingComment = busyAction === `conflict-${c.id}`;
            const patchSections = splitMultiFileDiff(c.git_apply_patch || "");
            const isVerified =
              c.verification_status.includes("VERIFIED") ||
              c.verification_status.includes("PASS") ||
              c.verification_status === "PUSHED_TO_BRANCH";

            return (
              <div key={c.id} className="space-y-4">
                {/* Header & Controls */}
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <GitMerge className="h-4 w-4 text-[var(--ai-accent)]" />
                    <Heading level={4} weight="semibold">
                      {t("conflicts.cardTitle", {
                        number: c.pr_number ?? pr?.pr_number ?? "",
                      })}
                    </Heading>

                    <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                      <StatusDot
                        variant={
                          isPushed || isPublishedComment ? "success" : "warning"
                        }
                        label={c.verification_status}
                      />
                      <span>
                        {isPushed
                          ? t("conflicts.pushedBadge", {
                              sha: (c.pushed_commit_sha || "").slice(0, 7),
                            })
                          : isPublishedComment
                            ? t("conflicts.publishedBadge")
                            : t("conflicts.draftBadge")}
                      </span>
                    </span>

                    <Badge
                      variant={isVerified ? "success" : "warning"}
                      label={
                        c.verification_status.includes("VERIFIED") ||
                        c.verification_status.includes("PASS")
                          ? t("conflicts.verifiedPass")
                          : c.verification_status === "PUSHED_TO_BRANCH"
                            ? t("conflicts.verifiedPushed")
                            : t("conflicts.verifiedManual")
                      }
                    />
                  </div>

                  {/* Human-in-the-Loop Submit Controls */}
                  <div className="flex flex-wrap items-center gap-1.5">
                    {isDraft && canPushToBranch && onPushConflictDraft && (
                      <>
                        {!hasPersonalPat && onOpenPatDialog && (
                          <Button
                            size="sm"
                            variant="secondary"
                            icon={
                              <KeyRound className="h-3.5 w-3.5 text-[var(--tone-amber-fg)]" />
                            }
                            label={t("conflicts.bindPat")}
                            onClick={onOpenPatDialog}
                          />
                        )}

                        <Popover
                          label={t("conflicts.pushConfirmTitle")}
                          isOpen={openPushConfirmId === c.id}
                          onOpenChange={(o) =>
                            setOpenPushConfirmId(o ? c.id : null)
                          }
                          placement="below"
                          alignment="end"
                          width={320}
                          padding={4}
                          content={
                            <div className="space-y-3 text-[13px]">
                              <Text type="label" weight="semibold" display="block">
                                {t("conflicts.pushConfirmTitle")}
                              </Text>
                              <Text
                                type="supporting"
                                color="secondary"
                                display="block"
                              >
                                {t("conflicts.pushConfirmDesc", {
                                  login: viewerLogin || "self",
                                })}
                              </Text>
                              <div className="flex items-center gap-1.5 rounded-lg border border-border bg-code-bg px-3 py-2 font-mono-code text-xs text-foreground">
                                <GitBranch className="h-3.5 w-3.5 shrink-0 opacity-70" />
                                <span className="truncate">
                                  {pr?.head_repo_full_name}:{pr?.head_branch}
                                </span>
                              </div>
                              <Button
                                size="sm"
                                variant="primary"
                                width="100%"
                                isLoading={isPushing}
                                icon={<Upload className="h-3.5 w-3.5" />}
                                label={t("conflicts.pushConfirmBtn")}
                                onClick={() => {
                                  setOpenPushConfirmId(null);
                                  onPushConflictDraft(c.id);
                                }}
                              />
                            </div>
                          }
                        >
                          <Button
                            size="sm"
                            variant="primary"
                            isLoading={isPushing}
                            icon={<Upload className="h-3.5 w-3.5" />}
                            label={
                              isPushing
                                ? t("conflicts.pushing")
                                : t("conflicts.pushBtn")
                            }
                          />
                        </Popover>
                      </>
                    )}

                    {!isPushed && (
                      <Button
                        size="sm"
                        variant={isPublishedComment ? "secondary" : "primary"}
                        isLoading={isPublishingComment}
                        isDisabled={isPublishedComment}
                        icon={
                          isPublishedComment ? (
                            <CheckCircle2 className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                          ) : (
                            <Send className="h-3.5 w-3.5" />
                          )
                        }
                        label={
                          isPublishedComment
                            ? t("conflicts.publishedCommentBtn")
                            : t("conflicts.publishCommentBtn")
                        }
                        onClick={() => onPublishConflict(c.id)}
                      />
                    )}

                    {isDraft && onGenerateConflictDraft && (
                      <Button
                        size="sm"
                        variant="secondary"
                        isLoading={isResolvingConflict}
                        icon={<RefreshCw className="h-3.5 w-3.5" />}
                        label={t("conflicts.regenerateBtn")}
                        onClick={onGenerateConflictDraft}
                      />
                    )}

                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<Copy className="h-3.5 w-3.5" />}
                      label={t("conflicts.copyPatch")}
                      onClick={() => void copyPatch(c.git_apply_patch)}
                    />

                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<Download className="h-3.5 w-3.5" />}
                      label={t("common.download")}
                      onClick={() => downloadPatch(c)}
                    />

                    {isDraft && onDiscardConflictDraft && (
                      <Button
                        size="sm"
                        variant="ghost"
                        isIconOnly
                        label={t("conflicts.discardDraft")}
                        tooltip={t("conflicts.discardDraft")}
                        icon={<Trash2 className="h-3.5 w-3.5" />}
                        onClick={() => onDiscardConflictDraft(c.id)}
                      />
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
                        className="rounded border border-border bg-secondary px-2 py-0.5 font-mono-code text-xs text-foreground"
                      >
                        {f}
                      </code>
                    ))}
                  </div>
                )}

                {/* Intent-Preserving Explanation */}
                {c.resolution_guide_markdown && (
                  <Section variant="muted" padding={4}>
                    <div className="text-sm leading-relaxed">
                      <RichMarkdown content={c.resolution_guide_markdown} />
                    </div>
                  </Section>
                )}

                {/* Interactive Native Astryx CodeDiff Preview */}
                {c.git_apply_patch && (
                  <div className="space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <Text type="label" weight="semibold">
                        {t("conflicts.diffPreviewTitle")}
                      </Text>
                      <SegmentedControl
                        label="Conflict Diff Mode"
                        size="sm"
                        value={patchDiffMode}
                        onChange={(val) =>
                          setPatchDiffMode(val as "split" | "unified")
                        }
                      >
                        <SegmentedControlItem
                          value="split"
                          label={t("diff.modeSplit")}
                          icon={<Columns2 className="h-3.5 w-3.5" />}
                        />
                        <SegmentedControlItem
                          value="unified"
                          label={t("diff.modeUnified")}
                          icon={<Rows3 className="h-3.5 w-3.5" />}
                        />
                      </SegmentedControl>
                    </div>

                    {patchSections.length > 0 ? (
                      <div className="space-y-4">
                        {patchSections.map((sec) => (
                          <CodeDiff
                            key={sec.filePath}
                            source={{
                              patch: sec.hunks[0] || "",
                              path: sec.filePath,
                            }}
                            language={sec.lang}
                            viewMode={patchDiffMode}
                            changeIndicator="bars"
                            inlineHighlight="word"
                            hasChangeBackground
                            hasLineNumbers
                          />
                        ))}
                      </div>
                    ) : (
                      <CodeBlock
                        language="diff"
                        code={c.git_apply_patch}
                        hasCopyButton
                      />
                    )}
                  </div>
                )}

                {/* Verification Log rendered via native Astryx CodeBlock */}
                {c.verification_log && (
                  <CodeBlock
                    title={t("conflicts.verificationLogTitle")}
                    language="bash"
                    code={c.verification_log.trim()}
                    hasCopyButton
                    hasLanguageLabel={false}
                  />
                )}
              </div>
            );
          })}

          {/* Case 1D: Clean — No conflict */}
          {!hasConflict && conflicts.length === 0 && (
            <div className="flex items-center gap-2.5 py-2 text-sm text-muted-foreground">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--tone-emerald-fg)]" />
              <span>
                {t("conflicts.noConflict", {
                  branch: pr?.base_branch || "main",
                })}
              </span>
            </div>
          )}
        </div>
      </Section>

      {/* ═══════════════════════════════════════════════════════════════════
       * SECTION 2: GITHUB ACTIONS / CI CHECKS + AI DIAGNOSIS
       * ═══════════════════════════════════════════════════════════════════ */}
      <Section variant="transparent" padding={0}>
        <div className="space-y-4 py-5">
          {showDiagnosisCard && (
            <Section variant="muted" padding={4}>
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 pb-2.5">
                  <div className="flex items-center gap-2 text-sm font-semibold text-foreground">
                    <Sparkles className="h-4 w-4 text-[var(--ai-accent)]" />
                    <span>
                      {t("conflicts.aiDiagTitle")}
                      {ciDiagnosis?.checkName
                        ? ` · ${ciDiagnosis.checkName}`
                        : ""}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    {effectiveDiagModel && (
                      <Text type="code" size="xsm" color="secondary">
                        {effectiveDiagModel}
                      </Text>
                    )}
                    {!diagIsRunning && onReDiagnoseCI && (
                      <Button
                        size="sm"
                        variant="ghost"
                        icon={<RefreshCw className="h-3.5 w-3.5" />}
                        label={t("conflicts.reAnalyze")}
                        onClick={onReDiagnoseCI}
                      />
                    )}
                  </div>
                </div>

                {diagIsRunning ? (
                  <div className="flex items-center gap-2.5 py-2 text-xs text-muted-foreground">
                    <Spinner size="sm" />
                    <span>{t("conflicts.diagRunning")}</span>
                  </div>
                ) : (
                  <div className="text-sm leading-relaxed">
                    <RichMarkdown content={effectiveDiagMarkdown} />
                  </div>
                )}
              </div>
            </Section>
          )}

          {actionRequiredChecks.length > 0 && (
            <Banner
              status="warning"
              title={t("conflicts.actionRequiredTitle", {
                count: actionRequiredChecks.length,
              })}
              description={t("conflicts.actionRequiredDesc")}
              endContent={
                canApproveCI && onApproveCI ? (
                  <div className="flex flex-wrap items-center gap-2">
                    {!hasPersonalPat && onOpenPatDialog && (
                      <Button
                        size="sm"
                        variant="secondary"
                        icon={<KeyRound className="h-3.5 w-3.5" />}
                        label={t("conflicts.bindClassicPat")}
                        onClick={onOpenPatDialog}
                      />
                    )}
                    <Button
                      size="sm"
                      variant="primary"
                      isLoading={isApprovingCI}
                      icon={<Play className="h-3.5 w-3.5" />}
                      label={
                        isApprovingCI
                          ? t("conflicts.approvingCi")
                          : t("conflicts.approveCiBtn", {
                              login: viewerLogin || "self",
                            })
                      }
                      onClick={onApproveCI}
                    />
                  </div>
                ) : (
                  <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                    <Lock className="h-3.5 w-3.5" />
                    <span>{t("conflicts.writePermRequired")}</span>
                  </span>
                )
              }
            />
          )}

          {/* CI Checks Header */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <Heading level={4} weight="semibold">
                {t("conflicts.ciSectionTitle")}
              </Heading>
              {effectiveCi?.overall && effectiveCi.overall !== "none" && (
                <span className="inline-flex items-center gap-1.5 font-mono-code text-xs uppercase text-muted-foreground">
                  <StatusDot
                    variant={toneToDot(ciTone(effectiveCi.overall))}
                    label={effectiveCi.overall}
                  />
                  <span>
                    {effectiveCi.overall === "action_required"
                      ? t("conflicts.ciActionRequired")
                      : effectiveCi.overall}
                  </span>
                </span>
              )}
              {typeof effectiveCi?.total === "number" &&
                effectiveCi.total > 0 && (
                  <span className="font-mono-code text-xs tabular-nums text-muted-foreground">
                    {t("conflicts.ciPassedRatio", {
                      passed: effectiveCi.passed_count || 0,
                      total: effectiveCi.total,
                    })}
                  </span>
                )}
            </div>

            {failingChecks.length > 0 && !diagIsRunning && onReDiagnoseCI && (
              <Button
                size="sm"
                variant="secondary"
                icon={<Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
                label={
                  effectiveDiagMarkdown
                    ? t("conflicts.updateAiDiag")
                    : t("conflicts.runAiDiag")
                }
                onClick={onReDiagnoseCI}
              />
            )}
          </div>

          {/* Hairline CI Check Rows */}
          {!effectiveCi ||
          (failingChecks.length === 0 &&
            actionRequiredChecks.length === 0 &&
            pendingChecks.length === 0 &&
            passedChecks.length === 0) ? (
            <EmptyState title={t("conflicts.noCiWorkflows")} isCompact />
          ) : (
            <div className="divide-y divide-border/70 border-y border-border/70">
              {failingChecks.map((f, i) => {
                const link = f.html_url || checkUrlByName.get(f.name);
                return (
                  <div key={`fail-${i}`} className="space-y-2 py-3 text-[13px]">
                    <div className="flex flex-wrap items-center justify-between gap-2.5">
                      <div className="flex min-w-0 items-center gap-2">
                        <StatusDot variant="error" label="Failure" />
                        <span className="truncate font-mono-code text-xs font-medium text-foreground">
                          {f.name}
                        </span>
                        {f.conclusion && (
                          <Badge variant="error" label={f.conclusion} />
                        )}
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        {onDiagnoseCI && (
                          <Button
                            size="sm"
                            variant="secondary"
                            isDisabled={diagIsRunning}
                            icon={
                              <Sparkles className="h-3 w-3 text-[var(--ai-accent)]" />
                            }
                            label={t("conflicts.targetedDiag")}
                            onClick={() =>
                              onDiagnoseCI(
                                f.name,
                                f.title || f.summary || f.conclusion
                              )
                            }
                          />
                        )}

                        {link && (
                          <Button
                            size="sm"
                            variant="ghost"
                            href={link}
                            target="_blank"
                            rel="noreferrer"
                            icon={<ExternalLink className="h-3.5 w-3.5" />}
                            label={t("conflicts.logs")}
                          />
                        )}
                      </div>
                    </div>

                    {f.title && (
                      <p className="pl-4 text-xs leading-relaxed text-muted-foreground">
                        {f.title}
                      </p>
                    )}
                    {f.summary && (
                      <div className="pl-4">
                        <CodeBlock
                          language="plaintext"
                          code={f.summary.trim()}
                          hasCopyButton
                          hasLanguageLabel={false}
                        />
                      </div>
                    )}
                  </div>
                );
              })}

              {actionRequiredChecks.map((chk, idx) => (
                <div
                  key={`ar-${chk.name}-${idx}`}
                  className="flex items-center justify-between gap-2.5 py-2.5 text-xs"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <StatusDot variant="warning" label="Action Required" />
                    <span className="truncate font-mono-code font-medium text-foreground">
                      {chk.name}
                    </span>
                    <Badge
                      variant="warning"
                      label={t("conflicts.awaitingApproval")}
                    />
                  </div>
                  {chk.html_url && (
                    <Button
                      size="sm"
                      variant="ghost"
                      isIconOnly
                      href={chk.html_url}
                      target="_blank"
                      rel="noreferrer"
                      label={t("conflicts.logs")}
                      icon={<ExternalLink className="h-3.5 w-3.5" />}
                    />
                  )}
                </div>
              ))}

              {pendingChecks.map((name) => {
                const link = checkUrlByName.get(name);
                return (
                  <div
                    key={`pend-${name}`}
                    className="flex items-center justify-between gap-2 py-2.5 text-xs"
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <StatusDot variant="warning" isPulsing label="Pending" />
                      <span className="truncate font-mono-code text-muted-foreground">
                        {name}
                      </span>
                    </div>
                    {link && (
                      <Button
                        size="sm"
                        variant="ghost"
                        isIconOnly
                        href={link}
                        target="_blank"
                        rel="noreferrer"
                        label={t("conflicts.logs")}
                        icon={<ExternalLink className="h-3.5 w-3.5" />}
                      />
                    )}
                  </div>
                );
              })}

              {passedChecks.map((name) => {
                const link = checkUrlByName.get(name);
                return (
                  <div
                    key={`pass-${name}`}
                    className="flex items-center justify-between gap-2 py-2.5 text-xs"
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <StatusDot variant="success" label="Passed" />
                      <span className="truncate font-mono-code text-foreground/85">
                        {name}
                      </span>
                    </div>
                    {link && (
                      <Button
                        size="sm"
                        variant="ghost"
                        isIconOnly
                        href={link}
                        target="_blank"
                        rel="noreferrer"
                        label={t("conflicts.logs")}
                        icon={<ExternalLink className="h-3.5 w-3.5" />}
                      />
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </Section>
    </div>
  );
}
