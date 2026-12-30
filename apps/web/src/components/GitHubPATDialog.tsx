"use client";

import { useState } from "react";
import { ExternalLink, KeyRound, ShieldCheck, Trash2 } from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useI18n } from "@/lib/i18n";
import type { UserProfile } from "@/lib/types";

interface GitHubPATDialogProps {
  open: boolean;
  onClose: () => void;
  user?: UserProfile;
  isBusy: boolean;
  onBindPAT: (token: string) => Promise<void>;
  onDeletePAT: () => Promise<void>;
  onBindGitLabPAT?: (token: string, baseUrl?: string) => Promise<void>;
  onDeleteGitLabPAT?: () => Promise<void>;
}

const CLASSIC_PAT_URL =
  "https://github.com/settings/tokens/new?scopes=public_repo,workflow&description=DeepReviewer-Workbench";

export function GitHubPATDialog({
  open,
  onClose,
  user,
  isBusy,
  onBindPAT,
  onDeletePAT,
  onBindGitLabPAT,
  onDeleteGitLabPAT,
}: GitHubPATDialogProps) {
  const { t } = useI18n();
  const [forgeTab, setForgeTab] = useState<"github" | "gitlab">("github");
  const [tokenInput, setTokenInput] = useState("");
  const [gitlabTokenInput, setGitlabTokenInput] = useState("");
  const [gitlabUrlInput, setGitlabUrlInput] = useState(user?.gitlab_base_url || "");
  const [localError, setLocalError] = useState<string | null>(null);

  const hasPat = Boolean(user?.has_personal_pat);
  const hasGitLabPat = Boolean(user?.has_gitlab_pat);

  const handleSubmitGitHub = async (e: React.FormEvent) => {
    e.preventDefault();
    setLocalError(null);
    const trimmed = tokenInput.trim();
    if (!trimmed) {
      setLocalError(t("pat.errEmpty"));
      return;
    }
    if (trimmed.startsWith("github_pat_")) {
      setLocalError(t("pat.errFineGrained"));
      return;
    }
    try {
      await onBindPAT(trimmed);
      setTokenInput("");
      onClose();
    } catch (err) {
      setLocalError((err as Error).message);
    }
  };

  const handleSubmitGitLab = async (e: React.FormEvent) => {
    e.preventDefault();
    setLocalError(null);
    const trimmed = gitlabTokenInput.trim();
    if (!trimmed) {
      setLocalError(t("pat.errEmpty"));
      return;
    }
    if (!onBindGitLabPAT) return;
    try {
      await onBindGitLabPAT(trimmed, gitlabUrlInput.trim() || undefined);
      setGitlabTokenInput("");
      onClose();
    } catch (err) {
      setLocalError((err as Error).message);
    }
  };

  return (
    <Dialog
      isOpen={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      width={540}
      purpose="form"
      padding={5}
    >
      <DialogHeader
        title={t("pat.title")}
        subtitle={t("pat.subtitle")}
        onOpenChange={(next) => {
          if (!next) onClose();
        }}
        hasDivider
      />

      <div className="mt-4 space-y-4">
        <SegmentedControl
          label={t("pat.title")}
          value={forgeTab}
          onChange={(val) => {
            setForgeTab(val as "github" | "gitlab");
            setLocalError(null);
          }}
          layout="fill"
          size="sm"
        >
          <SegmentedControlItem value="github" label={t("pat.tabGithub")} />
          <SegmentedControlItem value="gitlab" label={t("pat.tabGitlab")} />
        </SegmentedControl>

        {forgeTab === "github" ? (
          <>
            <div className="space-y-2 rounded-lg border border-border bg-secondary/40 p-3.5 text-xs leading-relaxed text-muted-foreground">
              <div className="flex items-center justify-between gap-2">
                <Text type="label">{t("pat.whyTitle")}</Text>
                <Badge variant="neutral" label={t("pat.neverInSandbox")} />
              </div>
              <ul className="list-disc space-y-1 pl-4">
                <li>{t("pat.bulletCi")}</li>
                <li>{t("pat.bulletReview")}</li>
                <li>{t("pat.bulletMerge")}</li>
              </ul>
              <a
                href={CLASSIC_PAT_URL}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--ai-accent)] hover:underline"
              >
                <span>{t("pat.generateLink")}</span>
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            </div>

            {hasPat && (
              <Banner
                status="success"
                title={t("pat.boundTitle")}
                description={
                  user?.personal_pat_scopes ? `Scopes: ${user.personal_pat_scopes}` : undefined
                }
                endContent={
                  <Button
                    variant="secondary"
                    size="sm"
                    isDisabled={isBusy}
                    icon={<Trash2 className="h-3.5 w-3.5" />}
                    label={t("pat.unbind")}
                    onClick={() => void onDeletePAT()}
                  />
                }
              />
            )}

            <form onSubmit={handleSubmitGitHub} className="space-y-3.5">
              <TextInput
                type="password"
                label={hasPat ? t("pat.updateLabel") : t("pat.pasteLabel")}
                value={tokenInput}
                onChange={(val) => setTokenInput(val)}
                placeholder="ghp_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
                startIcon={<KeyRound className="h-4 w-4" />}
                autoComplete="off"
                width="100%"
              />

              {localError && <Banner status="error" title={localError} />}

              <div className="flex items-center justify-end gap-2 pt-1">
                <Button variant="ghost" size="sm" label={t("common.cancel")} onClick={onClose} />
                <Button
                  type="submit"
                  variant="primary"
                  size="sm"
                  isLoading={isBusy}
                  isDisabled={!tokenInput.trim()}
                  icon={<ShieldCheck className="h-3.5 w-3.5" />}
                  label={isBusy ? t("pat.saving") : t("pat.submit")}
                />
              </div>
            </form>
          </>
        ) : (
          <>
            <div className="space-y-2 rounded-lg border border-border bg-secondary/40 p-3.5 text-xs leading-relaxed text-muted-foreground">
              <div className="flex items-center justify-between gap-2">
                <Text type="label">GitLab Personal Access Token</Text>
                <Badge variant="neutral" label={t("pat.neverInSandbox")} />
              </div>
              <p>{t("pat.gitlabDesc")}</p>
            </div>

            {hasGitLabPat && (
              <Banner
                status="success"
                title={t("pat.gitlabBoundTitle", {
                  user: user?.gitlab_username || "gitlab",
                })}
                description={user?.gitlab_base_url || undefined}
                endContent={
                  onDeleteGitLabPAT ? (
                    <Button
                      variant="secondary"
                      size="sm"
                      isDisabled={isBusy}
                      icon={<Trash2 className="h-3.5 w-3.5" />}
                      label={t("pat.unbind")}
                      onClick={() => void onDeleteGitLabPAT()}
                    />
                  ) : undefined
                }
              />
            )}

            <form onSubmit={handleSubmitGitLab} className="space-y-3.5">
              <TextInput
                label={t("pat.gitlabUrlLabel")}
                value={gitlabUrlInput}
                onChange={(val) => setGitlabUrlInput(val)}
                placeholder={t("pat.gitlabUrlPlaceholder")}
                width="100%"
              />
              <TextInput
                type="password"
                label="GitLab PAT"
                value={gitlabTokenInput}
                onChange={(val) => setGitlabTokenInput(val)}
                placeholder={t("pat.gitlabTokenPlaceholder")}
                startIcon={<KeyRound className="h-4 w-4" />}
                autoComplete="off"
                width="100%"
              />

              {localError && <Banner status="error" title={localError} />}

              <div className="flex items-center justify-end gap-2 pt-1">
                <Button variant="ghost" size="sm" label={t("common.cancel")} onClick={onClose} />
                <Button
                  type="submit"
                  variant="primary"
                  size="sm"
                  isLoading={isBusy}
                  isDisabled={!gitlabTokenInput.trim()}
                  icon={<ShieldCheck className="h-3.5 w-3.5" />}
                  label={isBusy ? t("pat.saving") : t("pat.gitlabBindBtn")}
                />
              </div>
            </form>
          </>
        )}
      </div>
    </Dialog>
  );
}
