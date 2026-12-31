"use client";

import { useState } from "react";
import {
  CheckCircle2,
  Copy,
  Download,
  FlaskConical,
  GitCommitHorizontal,
  Terminal,
  UploadCloud,
  X,
  XCircle,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { Drawer } from "@astryxdesign/core/Drawer";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useI18n } from "@/lib/i18n";
import { useNotify } from "@/lib/notify";
import type { PullRequestItem, VerifiedFixPatchItem } from "@/lib/types";

interface AutofixDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  pr: PullRequestItem;
  patches: VerifiedFixPatchItem[];
  activePatchId: string | null;
  onSelectPatch: (id: string) => void;
  isVerifying: boolean;
  isApplying: boolean;
  isPushing: boolean;
  onApplySuggestions: (patchId: string) => Promise<void>;
  onPushBranch: (patchId: string, commitMessage?: string) => Promise<void>;
}

export function AutofixDrawer({
  isOpen,
  onClose,
  pr,
  patches,
  activePatchId,
  onSelectPatch,
  isVerifying,
  isApplying,
  isPushing,
  onApplySuggestions,
  onPushBranch,
}: AutofixDrawerProps) {
  const { t } = useI18n();
  const notify = useNotify();
  const [pushDialogOpen, setPushDialogOpen] = useState(false);
  const [commitMessage, setCommitMessage] = useState("");
  const [logExpanded, setLogExpanded] = useState(true);

  const activePatch =
    patches.find((p) => p.id === activePatchId) || patches[0] || null;

  const sameRepo =
    !pr.head_repo_full_name ||
    pr.head_repo_full_name.toLowerCase() ===
      pr.repository_full_name.toLowerCase();
  const canEditPrBranch = sameRepo || Boolean(pr.maintainer_can_modify);
  const canPushActive = Boolean(
    activePatch &&
      activePatch.verification_status !== "VERIFICATION_FAILED" &&
      activePatch.git_apply_patch.trim() &&
      canEditPrBranch &&
      pr.state === "open"
  );

  const statusMeta = (status: VerifiedFixPatchItem["verification_status"]) => {
    if (status === "VERIFIED_PASSED") {
      return {
        label: t("v4.autofix.statusPassed"),
        variant: "success" as const,
        icon: <CheckCircle2 className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />,
      };
    }
    if (status === "VERIFICATION_FAILED") {
      return {
        label: t("v4.autofix.statusFailed"),
        variant: "error" as const,
        icon: <XCircle className="h-3.5 w-3.5 text-[var(--tone-rose-fg)]" />,
      };
    }
    return {
      label: t("v4.autofix.statusUnverified"),
      variant: "neutral" as const,
      icon: <FlaskConical className="h-3.5 w-3.5 text-muted-foreground" />,
    };
  };

  const handleCopyPatch = () => {
    if (!activePatch?.git_apply_patch) return;
    void navigator.clipboard?.writeText(activePatch.git_apply_patch).catch(() => {});
    notify.success(t("v4.autofix.copiedPatch"), { uniqueID: "autofix-copy" });
  };

  const handleDownloadPatch = () => {
    if (!activePatch?.git_apply_patch) return;
    const blob = new Blob([activePatch.git_apply_patch], {
      type: "text/x-diff;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `deepreviewer-pr-${pr.pr_number}-fix-${activePatch.id.slice(0, 8)}.patch`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  const handleConfirmPush = async () => {
    if (!activePatch) return;
    await onPushBranch(activePatch.id, commitMessage.trim() || undefined);
    setPushDialogOpen(false);
    setCommitMessage("");
  };

  return (
    <>
      <Drawer
        isOpen={isOpen}
        onOpenChange={(next) => {
          if (!next) onClose();
        }}
        label={t("v4.autofix.title")}
        side="end"
        width="min(620px, 94vw)"
        hasScrim
        padding={0}
      >
        <div
          data-autofix-drawer="true"
          className="flex h-full min-h-0 flex-col bg-background"
        >
          <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border/80 px-4 py-3">
            <div className="flex items-center gap-2">
              <FlaskConical className="h-4 w-4 text-[var(--ai-accent)]" />
              <span className="text-[13px] font-semibold text-foreground">
                {t("v4.autofix.title")}
              </span>
            </div>
            <Button
              size="sm"
              variant="ghost"
              isIconOnly
              label={t("common.close")}
              icon={<X className="h-3.5 w-3.5" />}
              onClick={onClose}
            />
          </div>
          <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4">
          {isVerifying && (
            <div className="flex items-center gap-3 rounded-xl border border-border bg-secondary/40 px-4 py-3">
              <Spinner size="sm" />
              <span className="text-xs font-medium text-foreground">
                {t("v4.autofix.verifying")}
              </span>
            </div>
          )}

          {patches.length > 1 && (
            <div className="flex flex-wrap items-center gap-1.5 border-b border-border/70 pb-3">
              {patches.slice(0, 6).map((p, idx) => (
                <Button
                  key={p.id}
                  size="sm"
                  variant={activePatch?.id === p.id ? "secondary" : "ghost"}
                  label={`#${patches.length - idx} · ${p.target_files.length}f`}
                  onClick={() => onSelectPatch(p.id)}
                />
              ))}
            </div>
          )}

          {!activePatch ? (
            !isVerifying && (
              <EmptyState
                icon={<FlaskConical className="h-5 w-5 text-muted-foreground" />}
                title={t("v4.autofix.title")}
                description={t("v4.autofix.empty")}
              />
            )
          ) : (
            <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pr-1">
              {/* Status & Telemetry Header */}
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card px-3.5 py-3">
                <div className="flex flex-wrap items-center gap-2">
                  {statusMeta(activePatch.verification_status).icon}
                  <Badge
                    variant={statusMeta(activePatch.verification_status).variant}
                    label={statusMeta(activePatch.verification_status).label}
                  />
                  {activePatch.repair_attempts > 0 && (
                    <Badge
                      variant="neutral"
                      label={t("v4.autofix.repairAttempts", {
                        count: activePatch.repair_attempts,
                      })}
                    />
                  )}
                  <span className="font-mono-code text-[11px] text-muted-foreground">
                    {activePatch.head_sha
                      ? `HEAD ${activePatch.head_sha.slice(0, 7)}`
                      : ""}
                  </span>
                </div>
                {activePatch.pushed_commit_sha && (
                  <Badge
                    variant="success"
                    label={t("v4.autofix.pushedCommit", {
                      sha: activePatch.pushed_commit_sha.slice(0, 7),
                    })}
                  />
                )}
              </div>

              {activePatch.explanation_markdown && (
                <div className="rounded-xl border border-border/70 bg-rail/25 px-3.5 py-2.5 text-xs leading-relaxed text-foreground/90 whitespace-pre-wrap">
                  {activePatch.explanation_markdown}
                </div>
              )}

              {/* 3-Way Zero-Trust Delivery Bar */}
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  size="sm"
                  variant="primary"
                  label={t("v4.autofix.applySuggestions")}
                  icon={<CheckCircle2 className="h-3.5 w-3.5" />}
                  isLoading={isApplying}
                  isDisabled={activePatch.finding_ids.length === 0}
                  onClick={() => void onApplySuggestions(activePatch.id)}
                />
                <Button
                  size="sm"
                  variant="secondary"
                  label={t("v4.autofix.copyPatch")}
                  icon={<Copy className="h-3.5 w-3.5" />}
                  isDisabled={!activePatch.git_apply_patch.trim()}
                  onClick={handleCopyPatch}
                />
                <Button
                  size="sm"
                  variant="secondary"
                  label={t("v4.autofix.downloadPatch")}
                  icon={<Download className="h-3.5 w-3.5" />}
                  isDisabled={!activePatch.git_apply_patch.trim()}
                  onClick={handleDownloadPatch}
                />
                <Button
                  size="sm"
                  variant="secondary"
                  label={t("v4.autofix.pushCommit")}
                  icon={<UploadCloud className="h-3.5 w-3.5" />}
                  isLoading={isPushing}
                  isDisabled={!canPushActive}
                  onClick={() => setPushDialogOpen(true)}
                />
              </div>

              {!canEditPrBranch && (
                <Banner status="info" title={t("v4.autofix.forkNoEdit")} />
              )}

              {/* Unified Patch CodeBlock */}
              {activePatch.git_apply_patch.trim() && (
                <div className="space-y-1.5">
                  <Text type="label" weight="semibold" display="block">
                    {t("v4.autofix.patchDiffTitle")}
                  </Text>
                  <CodeBlock
                    code={activePatch.git_apply_patch}
                    language="diff"
                    hasCopyButton
                  />
                </div>
              )}

              {/* Sandbox Verification Terminal Log */}
              {activePatch.verification_log.trim() && (
                <div className="space-y-1.5">
                  <button
                    type="button"
                    onClick={() => setLogExpanded((v) => !v)}
                    className="flex cursor-pointer items-center gap-1.5 text-xs font-semibold text-foreground"
                  >
                    <Terminal className="h-3.5 w-3.5 text-muted-foreground" />
                    <span>{t("v4.autofix.verifyLogTitle")}</span>
                  </button>
                  {logExpanded && (
                    <CodeBlock
                      code={activePatch.verification_log}
                      language="bash"
                      hasCopyButton
                    />
                  )}
                </div>
              )}
            </div>
          )}
          </div>
        </div>
      </Drawer>

      {/* Human-Confirmed Push Dialog */}
      <Dialog
        isOpen={pushDialogOpen}
        onOpenChange={(next) => {
          if (!next) setPushDialogOpen(false);
        }}
        width={480}
        padding={5}
      >
        <div className="space-y-4">
          <DialogHeader title={t("v4.autofix.pushConfirmTitle")} />
          <div className="space-y-3 text-xs leading-relaxed text-muted-foreground">
            <p>
              {t("v4.autofix.pushConfirmDesc", {
                branch: pr.head_branch || "pr-branch",
                sha: (activePatch?.head_sha || pr.head_sha || "").slice(0, 7),
              })}
            </p>
            <TextInput
              label={t("v4.autofix.commitMessageLabel")}
              size="sm"
              value={commitMessage}
              onChange={setCommitMessage}
              placeholder={`fix: apply sandbox-verified DeepReviewer fixes for PR #${pr.pr_number}`}
              width="100%"
            />
          </div>
          <div className="flex items-center justify-end gap-2 pt-1">
            <Button
              size="sm"
              variant="ghost"
              label={t("common.cancel")}
              onClick={() => setPushDialogOpen(false)}
            />
            <Button
              size="sm"
              variant="primary"
              label={t("v4.autofix.confirmPushBtn")}
              icon={<GitCommitHorizontal className="h-3.5 w-3.5" />}
              isLoading={isPushing}
              onClick={() => void handleConfirmPush()}
            />
          </div>
        </div>
      </Dialog>
    </>
  );
}
