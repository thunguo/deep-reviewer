"use client";

import { useState } from "react";
import { ArrowRight, GitBranch, Globe, KeyRound, Lock, Moon, ShieldCheck, Sun } from "lucide-react";
import { API_BASE } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import type { AuthConfigData, SetupStatusData } from "@/lib/types";
import { getRoleMeta } from "@/lib/format";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

interface LoginScreenProps {
  darkTheme: boolean;
  authConfig?: AuthConfigData;
  setupStatus?: SetupStatusData;
  onToggleTheme: () => void;
  onPersonaLogin: (login: string, name: string) => void;
  onSoloLogin: (password: string) => Promise<void>;
  isBusy: boolean;
}

export function LoginScreen({
  darkTheme,
  authConfig,
  setupStatus,
  onToggleTheme,
  onPersonaLogin,
  onSoloLogin,
  isBusy,
}: LoginScreenProps) {
  const { locale, toggleLocale, t } = useI18n();
  const [soloPassword, setSoloPassword] = useState("");
  const [soloError, setSoloError] = useState<string | null>(null);

  const devAccounts = authConfig?.enable_dev_auth
    ? authConfig.dev_accounts
    : [];
  const showSoloForm = setupStatus?.deployment_mode === "solo" && setupStatus?.onboarding_completed;
  const showGithubOAuth = Boolean(authConfig?.github_oauth_enabled);
  const showGitlabOAuth = Boolean(authConfig?.gitlab_oauth_enabled);
  const showOidcSso = Boolean(authConfig?.oidc_enabled);
  const hasAnySso = showGithubOAuth || showGitlabOAuth || showOidcSso;

  async function handleSoloSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSoloError(null);
    if (!soloPassword) return;
    try {
      await onSoloLogin(soloPassword);
    } catch (err) {
      setSoloError(err instanceof Error ? err.message : t("auth.wrongPassword"));
    }
  }

  return (
    <div className="relative flex min-h-screen flex-col items-center justify-center bg-shell px-4 text-foreground">
      {/* Theme & Language Toggles */}
      <div className="fixed right-5 top-5 flex items-center gap-1.5">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={toggleLocale}
          className="gap-1.5 font-mono-code text-xs"
          aria-label={t("common.language")}
        >
          <Globe className="h-3.5 w-3.5" />
          <span>{locale === "zh-CN" ? "EN" : "中文"}</span>
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          onClick={onToggleTheme}
          aria-label={darkTheme ? t("common.lightTheme") : t("common.darkTheme")}
        >
          {darkTheme ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </Button>
      </div>

      {/* Centered Focused Sign-In Card */}
      <main className="w-full max-w-[400px]">
        <div className="rounded-xl border border-border bg-background p-7 shadow-lg">
          {/* Brand */}
          <div className="flex flex-col items-center text-center">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-[var(--border-strong)] bg-card">
              <svg width="22" height="22" viewBox="0 0 20 20" aria-hidden="true">
                <path
                  d="M4.5 10H9L11.8 6.8H15.5M9 10L11.8 13.2H15.5"
                  stroke="currentColor"
                  strokeWidth="1.7"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  fill="none"
                />
                <circle cx="4.5" cy="10" r="1.7" fill="var(--tone-emerald)" />
                <circle cx="15.5" cy="6.8" r="1.7" fill="var(--ai-accent)" />
                <circle cx="15.5" cy="13.2" r="1.7" fill="var(--tone-rose)" />
              </svg>
            </div>

            <h1 className="mt-4 flex items-center gap-2 text-lg font-semibold tracking-[-0.02em] text-foreground">
              <span>{t("brand.name")}</span>
              {setupStatus?.version && (
                <QuietBadge tone="neutral" className="font-mono-code text-[11px]">
                  {`v${setupStatus.version}`}
                </QuietBadge>
              )}
            </h1>
            <p className="mt-1 text-sm text-muted-foreground">
              {t("brand.tagline")}
            </p>
          </div>

          {/* Solo Mode Password Sign-In */}
          {showSoloForm && (
            <form onSubmit={handleSoloSubmit} className="mt-6 space-y-3">
              <div>
                <label className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                  <Lock className="h-3.5 w-3.5" />
                  <span>{t("auth.soloPasswordLabel")}</span>
                </label>
                <Input
                  type="password"
                  value={soloPassword}
                  onChange={(e) => setSoloPassword(e.target.value)}
                  placeholder={t("auth.soloPasswordPlaceholder")}
                  className="h-10"
                />
              </div>
              {soloError && (
                <div className="text-xs text-[var(--tone-rose-fg)]">{soloError}</div>
              )}
              <Button type="submit" disabled={isBusy || !soloPassword} className="h-10 w-full">
                <span>{isBusy ? t("auth.loggingIn") : t("auth.soloLoginBtn")}</span>
              </Button>
            </form>
          )}

          {/* Multi-Provider OAuth2 / OIDC Sign-In (GitHub / GitLab / Enterprise OIDC) */}
          {hasAnySso && (
            <div className={showSoloForm ? "mt-4 space-y-2.5 border-t border-border pt-4" : "mt-6 space-y-2.5"}>
              {showGithubOAuth && (
                <a
                  href={`${API_BASE}/api/auth/github/login`}
                  className="inline-flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90"
                >
                  <GitBranch className="h-4 w-4 shrink-0" />
                  <span>{t("auth.githubOAuthBtn")}</span>
                </a>
              )}
              {showGitlabOAuth && (
                <a
                  href={`${API_BASE}/api/auth/gitlab/login`}
                  className={
                    showGithubOAuth
                      ? "inline-flex h-10 w-full items-center justify-center gap-2 rounded-lg border border-border bg-card px-4 text-sm font-medium text-foreground transition-colors hover:border-[var(--border-strong)] hover:bg-accent"
                      : "inline-flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90"
                  }
                >
                  <KeyRound className="h-4 w-4 shrink-0" />
                  <span>{t("auth.gitlabOAuthBtn")}</span>
                </a>
              )}
              {showOidcSso && (
                <a
                  href={`${API_BASE}/api/auth/oidc/login`}
                  className={
                    showGithubOAuth || showGitlabOAuth
                      ? "inline-flex h-10 w-full items-center justify-center gap-2 rounded-lg border border-border bg-card px-4 text-sm font-medium text-foreground transition-colors hover:border-[var(--border-strong)] hover:bg-accent"
                      : "inline-flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90"
                  }
                >
                  <ShieldCheck className="h-4 w-4 shrink-0" />
                  <span>
                    {t("auth.oidcSsoBtn", {
                      provider: authConfig?.oidc_display_name || "Enterprise SSO (OIDC)",
                    })}
                  </span>
                </a>
              )}
            </div>
          )}

          {/* Dev Quick Sign-In (Only rendered when backend ENABLE_DEV_AUTH=true) */}
          {devAccounts.length > 0 && (
            <div className="mt-6 border-t border-border pt-5">
              <div className="mb-2.5 text-xs font-medium text-muted-foreground">
                {t("auth.devQuickLogin")}
              </div>

              <div className="space-y-2">
                {devAccounts.map((acc) => {
                  const rm = getRoleMeta(acc.role, locale);
                  return (
                    <button
                      key={acc.github_login}
                      type="button"
                      disabled={isBusy}
                      onClick={() => onPersonaLogin(acc.github_login, acc.name)}
                      className="group flex w-full items-center justify-between gap-3 rounded-lg border border-border bg-card px-3.5 py-2.5 text-left transition-colors hover:border-[var(--border-strong)] hover:bg-accent disabled:opacity-50 cursor-pointer"
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-secondary font-mono-code text-xs font-semibold uppercase text-foreground">
                          {acc.github_login.slice(0, 1)}
                        </span>
                        <span className="truncate font-mono-code text-sm font-medium text-foreground">
                          @{acc.github_login}
                        </span>
                      </div>

                      <div className="flex shrink-0 items-center gap-2">
                        <QuietBadge tone={rm.tone}>{rm.label}</QuietBadge>
                        <ArrowRight className="h-3.5 w-3.5 text-muted-foreground transition-transform group-hover:translate-x-0.5 group-hover:text-foreground" />
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
