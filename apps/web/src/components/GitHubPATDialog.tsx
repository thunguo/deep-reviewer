"use client";

import { useState } from "react";
import {
  CheckCircle2,
  ExternalLink,
  KeyRound,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import { useI18n } from "@/lib/i18n";
import type { UserProfile } from "@/lib/types";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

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

  if (!open) return null;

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
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="surface-floating w-full max-w-[520px] rounded-2xl p-6"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-[var(--ai-accent-border)] bg-[var(--ai-accent-soft)] text-[var(--ai-accent)]">
              <KeyRound className="h-4.5 w-4.5" />
            </span>
            <div>
              <h2 className="text-base font-semibold text-foreground">
                {t("pat.title")}
              </h2>
              <p className="text-xs text-muted-foreground">
                {t("pat.subtitle", { login: user?.github_login || "self" })}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-muted-foreground hover:bg-accent hover:text-foreground cursor-pointer"
            aria-label={t("common.close")}
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Forge Tab Switcher (GitHub / GitLab) */}
        <div className="mt-4 inline-flex w-full rounded-lg border border-border bg-rail/60 p-1">
          <button
            type="button"
            onClick={() => {
              setLocalError(null);
              setForgeTab("github");
            }}
            className={`flex-1 rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
              forgeTab === "github"
                ? "bg-background text-foreground shadow-xs"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            {t("pat.tabGithub")}
          </button>
          <button
            type="button"
            onClick={() => {
              setLocalError(null);
              setForgeTab("gitlab");
            }}
            className={`flex-1 rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
              forgeTab === "gitlab"
                ? "bg-background text-foreground shadow-xs"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            {t("pat.tabGitlab")}
          </button>
        </div>

        {forgeTab === "github" ? (
          <>
            <div className="mt-4 space-y-3 rounded-xl border border-border bg-rail/60 p-4 text-[13px] leading-relaxed text-muted-foreground">
              <p>
                <strong className="text-foreground">{t("pat.whyTitle")} </strong>
                {t("pat.whyDesc")}
              </p>
              <ul className="list-disc space-y-1 pl-5 text-xs">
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
              <div className="mt-4 flex items-center justify-between gap-3 rounded-xl border border-[var(--tone-emerald-border)] bg-[var(--tone-emerald-bg)] px-4 py-3">
                <div className="flex items-center gap-2 text-xs text-[var(--tone-emerald-fg)]">
                  <CheckCircle2 className="h-4 w-4 shrink-0" />
                  <div>
                    <div className="font-semibold">{t("pat.boundTitle")}</div>
                    {user?.personal_pat_scopes && (
                      <div className="font-mono-code opacity-85">
                        Scopes: {user.personal_pat_scopes}
                      </div>
                    )}
                  </div>
                </div>

                <Button
                  type="button"
                  variant="outline"
                  size="xs"
                  disabled={isBusy}
                  onClick={async () => {
                    await onDeletePAT();
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  <span>{t("pat.unbind")}</span>
                </Button>
              </div>
            )}

            <form onSubmit={handleSubmitGitHub} className="mt-4 space-y-3">
              <div className="space-y-1.5">
                <label
                  htmlFor="classic-pat-input"
                  className="flex items-center justify-between text-xs font-medium text-foreground"
                >
                  <span>{hasPat ? t("pat.updateLabel") : t("pat.pasteLabel")}</span>
                  <QuietBadge tone="neutral">{t("pat.neverInSandbox")}</QuietBadge>
                </label>
                <Input
                  id="classic-pat-input"
                  type="password"
                  autoComplete="off"
                  value={tokenInput}
                  onChange={(e) => setTokenInput(e.target.value)}
                  placeholder="ghp_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
                  className="font-mono-code text-xs"
                />
              </div>

              {localError && (
                <div className="rounded-lg border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] px-3 py-2 text-xs text-[var(--tone-rose-fg)]">
                  {localError}
                </div>
              )}

              <div className="flex items-center justify-end gap-2 pt-1">
                <Button type="button" variant="ghost" size="sm" onClick={onClose}>
                  {t("common.cancel")}
                </Button>
                <Button
                  type="submit"
                  variant="default"
                  size="sm"
                  disabled={isBusy || !tokenInput.trim()}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  <span>{isBusy ? t("pat.saving") : t("pat.submit")}</span>
                </Button>
              </div>
            </form>
          </>
        ) : (
          <>
            <div className="mt-4 rounded-xl border border-border bg-rail/60 p-4 text-xs leading-relaxed text-muted-foreground">
              {t("pat.gitlabDesc")}
            </div>

            {hasGitLabPat && (
              <div className="mt-4 flex items-center justify-between gap-3 rounded-xl border border-[var(--tone-emerald-border)] bg-[var(--tone-emerald-bg)] px-4 py-3">
                <div className="flex items-center gap-2 text-xs text-[var(--tone-emerald-fg)]">
                  <CheckCircle2 className="h-4 w-4 shrink-0" />
                  <div>
                    <div className="font-semibold">
                      {t("pat.gitlabBoundTitle", {
                        user: user?.gitlab_username || "gitlab",
                      })}
                    </div>
                    {user?.gitlab_base_url && (
                      <div className="font-mono-code opacity-85">
                        {user.gitlab_base_url}
                      </div>
                    )}
                  </div>
                </div>

                {onDeleteGitLabPAT && (
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    disabled={isBusy}
                    onClick={async () => {
                      await onDeleteGitLabPAT();
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    <span>{t("pat.unbind")}</span>
                  </Button>
                )}
              </div>
            )}

            <form onSubmit={handleSubmitGitLab} className="mt-4 space-y-3">
              <div className="space-y-1.5">
                <label
                  htmlFor="gitlab-url-input"
                  className="block text-xs font-medium text-foreground"
                >
                  {t("pat.gitlabUrlLabel")}
                </label>
                <Input
                  id="gitlab-url-input"
                  value={gitlabUrlInput}
                  onChange={(e) => setGitlabUrlInput(e.target.value)}
                  placeholder={t("pat.gitlabUrlPlaceholder")}
                  className="font-mono-code text-xs"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="gitlab-pat-input"
                  className="flex items-center justify-between text-xs font-medium text-foreground"
                >
                  <span>GitLab PAT</span>
                  <QuietBadge tone="neutral">{t("pat.neverInSandbox")}</QuietBadge>
                </label>
                <Input
                  id="gitlab-pat-input"
                  type="password"
                  autoComplete="off"
                  value={gitlabTokenInput}
                  onChange={(e) => setGitlabTokenInput(e.target.value)}
                  placeholder={t("pat.gitlabTokenPlaceholder")}
                  className="font-mono-code text-xs"
                />
              </div>

              {localError && (
                <div className="rounded-lg border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] px-3 py-2 text-xs text-[var(--tone-rose-fg)]">
                  {localError}
                </div>
              )}

              <div className="flex items-center justify-end gap-2 pt-1">
                <Button type="button" variant="ghost" size="sm" onClick={onClose}>
                  {t("common.cancel")}
                </Button>
                <Button
                  type="submit"
                  variant="default"
                  size="sm"
                  disabled={isBusy || !gitlabTokenInput.trim()}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  <span>{isBusy ? t("pat.saving") : t("pat.gitlabBindBtn")}</span>
                </Button>
              </div>
            </form>
          </>
        )}
      </div>
    </div>
  );
}
