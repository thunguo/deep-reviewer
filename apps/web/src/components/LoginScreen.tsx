"use client";

import { useState } from "react";
import {
  ArrowRight,
  GitBranch,
  Globe,
  KeyRound,
  Lock,
  Moon,
  ShieldCheck,
  Sun,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Divider } from "@astryxdesign/core/Divider";
import { Heading } from "@astryxdesign/core/Heading";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { API_BASE } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import type { AuthConfigData, SetupStatusData } from "@/lib/types";
import { getRoleMeta } from "@/lib/format";
import { DeepReviewerLogoMark } from "@/components/AppShell";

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
  const showSoloForm =
    setupStatus?.deployment_mode === "solo" && setupStatus?.onboarding_completed;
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
    <div className="relative flex min-h-screen flex-col items-center justify-center bg-shell px-4 py-12 text-foreground">
      {/* Top-Right Quiet Controls */}
      <div className="fixed right-5 top-5 flex items-center gap-1.5">
        <Button
          variant="ghost"
          size="sm"
          label={locale === "zh-CN" ? "EN" : "中文"}
          icon={<Globe className="h-3.5 w-3.5" />}
          onClick={toggleLocale}
        />
        <Button
          isIconOnly
          variant="ghost"
          size="sm"
          label={darkTheme ? t("common.lightTheme") : t("common.darkTheme")}
          tooltip={darkTheme ? t("common.lightTheme") : t("common.darkTheme")}
          icon={darkTheme ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          onClick={onToggleTheme}
        />
      </div>

      {/* Centered Architectural Sign-In Surface */}
      <main className="w-full max-w-[420px]">
        <Card elevation="low" padding={6}>
          <div className="space-y-6">
            {/* Brand Header */}
            <div className="flex flex-col items-center text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-xl border border-border bg-secondary text-foreground">
                <DeepReviewerLogoMark size={24} />
              </div>

              <div className="mt-4 flex items-center gap-2">
                <Heading level={2}>{t("brand.name")}</Heading>
                {setupStatus?.version && (
                  <Badge variant="neutral" label={`v${setupStatus.version}`} />
                )}
              </div>
              <div className="mt-1">
                <Text type="supporting" color="secondary">
                  {t("brand.tagline")}
                </Text>
              </div>
            </div>

            {/* Solo Mode Password Sign-In */}
            {showSoloForm && (
              <form onSubmit={handleSoloSubmit} className="space-y-3.5">
                <TextInput
                  type="password"
                  label={t("auth.soloPasswordLabel")}
                  value={soloPassword}
                  onChange={(val) => setSoloPassword(val)}
                  placeholder={t("auth.soloPasswordPlaceholder")}
                  startIcon={<Lock className="h-4 w-4" />}
                  autoComplete="current-password"
                  width="100%"
                />
                {soloError && <Banner status="error" title={soloError} />}
                <Button
                  type="submit"
                  variant="primary"
                  size="md"
                  width="100%"
                  isLoading={isBusy}
                  isDisabled={!soloPassword}
                  label={isBusy ? t("auth.loggingIn") : t("auth.soloLoginBtn")}
                />
              </form>
            )}

            {/* Multi-Provider OAuth2 / OIDC Sign-In */}
            {hasAnySso && (
              <div className="space-y-2.5">
                {showSoloForm && <Divider />}
                {showGithubOAuth && (
                  <Button
                    href={`${API_BASE}/api/auth/github/login`}
                    variant="primary"
                    size="md"
                    width="100%"
                    icon={<GitBranch className="h-4 w-4" />}
                    label={t("auth.githubOAuthBtn")}
                  />
                )}
                {showGitlabOAuth && (
                  <Button
                    href={`${API_BASE}/api/auth/gitlab/login`}
                    variant={showGithubOAuth ? "secondary" : "primary"}
                    size="md"
                    width="100%"
                    icon={<KeyRound className="h-4 w-4" />}
                    label={t("auth.gitlabOAuthBtn")}
                  />
                )}
                {showOidcSso && (
                  <Button
                    href={`${API_BASE}/api/auth/oidc/login`}
                    variant={showGithubOAuth || showGitlabOAuth ? "secondary" : "primary"}
                    size="md"
                    width="100%"
                    icon={<ShieldCheck className="h-4 w-4" />}
                    label={t("auth.oidcSsoBtn", {
                      provider: authConfig?.oidc_display_name || "Enterprise SSO (OIDC)",
                    })}
                  />
                )}
              </div>
            )}

            {/* Dev Quick Sign-In */}
            {devAccounts.length > 0 && (
              <div className="space-y-3">
                <Divider />
                <Text type="supporting" color="secondary" display="block">
                  {t("auth.devQuickLogin")}
                </Text>

                <div className="space-y-2">
                  {devAccounts.map((acc) => {
                    const rm = getRoleMeta(acc.role, locale);
                    const badgeVariant =
                      rm.tone === "emerald"
                        ? "success"
                        : rm.tone === "cobalt"
                          ? "info"
                          : "neutral";
                    return (
                      <button
                        key={acc.github_login}
                        type="button"
                        disabled={isBusy}
                        onClick={() => onPersonaLogin(acc.github_login, acc.name)}
                        className="group flex w-full items-center justify-between gap-3 rounded-lg border border-border bg-background px-3.5 py-2.5 text-left transition-colors hover:border-[var(--border-strong)] hover:bg-accent disabled:opacity-50 cursor-pointer"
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
                          <Badge variant={badgeVariant} label={rm.label} />
                          <ArrowRight className="h-3.5 w-3.5 text-muted-foreground transition-transform group-hover:translate-x-0.5 group-hover:text-foreground" />
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        </Card>
      </main>
    </div>
  );
}
