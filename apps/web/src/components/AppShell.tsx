"use client";

import type { ReactNode } from "react";
import {
  Activity,
  BarChart3,
  BookOpen,
  Check,
  ChevronDown,
  FolderGit2,
  GitPullRequest,
  Globe,
  KeyRound,
  LogOut,
  Moon,
  Search,
  Settings,
  ShieldCheck,
  Sun,
  UserCheck,
  Users,
} from "lucide-react";
import { AppShell as AstryxAppShell } from "@astryxdesign/core/AppShell";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import {
  DropdownMenu,
  DropdownMenuDivider,
  DropdownMenuItem,
} from "@astryxdesign/core/DropdownMenu";
import { Kbd } from "@astryxdesign/core/Kbd";
import {
  SideNav,
  SideNavHeading,
  SideNavItem,
  SideNavSection,
} from "@astryxdesign/core/SideNav";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import type {
  BudgetSnapshotData,
  DevAccountItem,
  HealthStatusData,
  PullRequestItem,
  RepositoryItem,
  UserProfile,
  UserRole,
} from "@/lib/types";
import type { SettingsSectionId, WorkspaceViewId } from "@/lib/routes";
import { formatPrNumber, getRoleMeta, getStageMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";

export type { WorkspaceViewId };

export function isViewAllowedForRole(view: WorkspaceViewId, role?: UserRole): boolean {
  if (role === "admin") return true;
  if (role === "maintainer") {
    return ["prs", "studio", "patrol", "analytics"].includes(view);
  }
  return ["prs", "studio"].includes(view);
}

export function DeepReviewerLogoMark({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" aria-hidden="true">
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
  );
}

export interface AppShellFrameProps {
  activeView: WorkspaceViewId;
  onSelectView: (view: WorkspaceViewId, settingsSection?: SettingsSectionId) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  repositories: RepositoryItem[];
  selectedRepoId: string | null;
  onSelectRepoId: (repoId: string | null) => void;
  prs: PullRequestItem[];
  activePrId: string | null;
  onSelectPr: (prId: string) => void;
  health?: HealthStatusData | null;
  budget?: BudgetSnapshotData | null;
  devAccounts: DevAccountItem[];
  user?: UserProfile;
  darkTheme: boolean;
  onToggleTheme: () => void;
  onOpenCommandPalette: () => void;
  onOpenPatDialog: () => void;
  onSwitchPersona: (login: string, name: string) => void;
  onSignOut: () => void;
  children: ReactNode;
}

export function AppShellFrame({
  activeView,
  onSelectView,
  collapsed,
  onToggleCollapse,
  repositories,
  selectedRepoId,
  onSelectRepoId,
  prs,
  activePrId,
  onSelectPr,
  health,
  budget,
  devAccounts,
  user,
  darkTheme,
  onToggleTheme,
  onOpenCommandPalette,
  onOpenPatDialog,
  onSwitchPersona,
  onSignOut,
  children,
}: AppShellFrameProps) {
  const { locale, toggleLocale, t } = useI18n();
  const role: UserRole = user?.role || "contributor";
  const roleMeta = getRoleMeta(role, locale);
  const selectedRepository =
    repositories.find((r) => r.id === selectedRepoId) || null;
  const repoFullName =
    selectedRepository?.full_name ||
    repositories[0]?.full_name ||
    prs[0]?.repository_full_name ||
    Object.keys(user?.github_repo_permissions || {})[0] ||
    "";
  const repoPerm =
    (repoFullName && user?.github_repo_permissions?.[repoFullName]) || "read";

  const openPrCount = prs.filter((p) => p.state === "open").length;
  const isHealthy = health ? health.db_ok && health.status === "ok" : true;
  const dailyBudgetPct =
    budget && budget.daily_budget_usd && budget.daily_budget_usd > 0
      ? Math.min(999, Math.round((budget.daily_spent_usd / budget.daily_budget_usd) * 100))
      : null;

  const isQueueActive = activeView === "prs" || activeView === "studio";
  const isPatrolActive = activeView === "patrol";
  const isInsightsActive = activeView === "analytics";
  const isReposActive = activeView === "rules";
  const isSettingsActive = activeView === "settings" || activeView === "users";

  const sideNavElement = (
    <SideNav
      collapsible={{
        isCollapsed: collapsed,
        onCollapsedChange: () => onToggleCollapse(),
        hasButton: true,
        buttonLabel: t("nav.collapseSidebarLabel"),
      }}
      header={
        <SideNavHeading
          heading="DeepReviewer"
          icon={
            <span className="flex h-7 w-7 items-center justify-center rounded-lg border border-border bg-card text-foreground">
              <DeepReviewerLogoMark size={15} />
            </span>
          }
        />
      }
      topContent={
        !collapsed ? (
          <div className="space-y-2 px-1">
            {repositories.length > 0 && (
              <DropdownMenu
                placement="below"
                alignment="start"
                menuWidth={248}
                renderTrigger={(triggerProps) => (
                  <button
                    {...triggerProps}
                    type="button"
                    aria-label={t("nav.repoSwitcherLabel")}
                    className="flex h-8 w-full items-center justify-between gap-2 rounded-lg border border-border bg-card px-2.5 text-left transition-colors hover:border-[var(--border-strong)] hover:bg-accent cursor-pointer"
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-[var(--ai-accent)]" />
                      <span className="truncate font-mono-code text-xs font-medium text-foreground">
                        {selectedRepository
                          ? selectedRepository.full_name
                          : t("nav.allRepos")}
                      </span>
                    </span>
                    <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  </button>
                )}
              >
                <DropdownMenuItem
                  label={t("nav.allRepos")}
                  icon={selectedRepoId === null ? <Check className="h-3.5 w-3.5" /> : <FolderGit2 className="h-3.5 w-3.5" />}
                  onClick={() => onSelectRepoId(null)}
                />
                <DropdownMenuDivider />
                {repositories.map((repo) => (
                  <DropdownMenuItem
                    key={repo.id}
                    label={repo.full_name}
                    icon={
                      selectedRepoId === repo.id ? (
                        <Check className="h-3.5 w-3.5" />
                      ) : (
                        <FolderGit2 className="h-3.5 w-3.5" />
                      )
                    }
                    onClick={() => onSelectRepoId(repo.id)}
                  />
                ))}
              </DropdownMenu>
            )}

            <button
              type="button"
              onClick={onOpenCommandPalette}
              aria-label={t("nav.searchShortcut")}
              className="flex h-8 w-full items-center justify-between gap-2 rounded-lg border border-border bg-background/60 px-2.5 text-xs text-muted-foreground transition-colors hover:border-[var(--border-strong)] hover:text-foreground cursor-pointer"
            >
              <span className="flex items-center gap-2 truncate">
                <Search className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">{t("nav.quickSearch")}</span>
              </span>
              <Kbd keys="⌘K" />
            </button>
          </div>
        ) : (
          <div className="flex justify-center">
            <Button
              isIconOnly
              variant="ghost"
              size="sm"
              label={t("nav.searchShortcut")}
              tooltip={t("nav.searchShortcut")}
              icon={<Search className="h-4 w-4" />}
              onClick={onOpenCommandPalette}
            />
          </div>
        )
      }
      footer={
        !collapsed ? (
          <div className="space-y-2.5 pt-1">
            {/* Compact Status & Budget Health Strip */}
            <button
              type="button"
              onClick={() =>
                role === "admin"
                  ? onSelectView("settings", "ai")
                  : onOpenCommandPalette()
              }
              className="flex w-full items-center justify-between gap-2 rounded-lg border border-border bg-card/70 px-2.5 py-1.5 text-left text-xs transition-colors hover:border-[var(--border-strong)] cursor-pointer"
            >
              <span className="flex min-w-0 items-center gap-2">
                <StatusDot
                  variant={isHealthy ? "success" : "error"}
                  label={isHealthy ? t("nav.healthOk") : t("nav.healthDegraded")}
                />
                <span className="truncate font-medium text-foreground">
                  {isHealthy ? t("nav.healthOk") : t("nav.healthDegraded")}
                </span>
              </span>
              <span className="flex shrink-0 items-center gap-1.5 font-mono-code text-[11px] tabular-nums text-muted-foreground">
                {dailyBudgetPct !== null && (
                  <span
                    className={
                      budget?.exceeded
                        ? "text-[var(--tone-rose-fg)]"
                        : budget?.alert_triggered
                          ? "text-[var(--tone-amber-fg)]"
                          : ""
                    }
                  >
                    {dailyBudgetPct}%
                  </span>
                )}
                <span>{health?.version ? `v${health.version}` : "v2.0.0"}</span>
              </span>
            </button>

            {/* User Profile + Quick Appearance Controls */}
            <div className="flex items-center justify-between gap-1.5">
              <DropdownMenu
                placement="above"
                alignment="start"
                menuWidth={248}
                renderTrigger={(triggerProps) => (
                  <button
                    {...triggerProps}
                    type="button"
                    className="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-accent cursor-pointer"
                  >
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-border bg-secondary font-mono-code text-[11px] font-semibold uppercase text-foreground">
                      {(user?.github_login || "U").slice(0, 1)}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-mono-code text-xs font-medium text-foreground">
                        @{user?.github_login || "user"}
                      </span>
                      <span className="block truncate text-[11px] text-muted-foreground">
                        {roleMeta.label} · {repoPerm}
                      </span>
                    </span>
                    <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  </button>
                )}
              >
                <DropdownMenuItem
                  label={`${t("nav.patMenu")} (${user?.has_personal_pat ? t("nav.patBound") : t("nav.patUnbound")})`}
                  icon={<KeyRound className="h-3.5 w-3.5" />}
                  onClick={onOpenPatDialog}
                />
                {role === "admin" && (
                  <DropdownMenuItem
                    label={t("nav.settings")}
                    icon={<Settings className="h-3.5 w-3.5" />}
                    onClick={() => onSelectView("settings", "ai")}
                  />
                )}
                {devAccounts.length > 0 && (
                  <>
                    <DropdownMenuDivider />
                    {devAccounts.map((acc) => (
                      <DropdownMenuItem
                        key={acc.github_login}
                        label={`@${acc.github_login} (${getRoleMeta(acc.role, locale).label})`}
                        icon={<UserCheck className="h-3.5 w-3.5" />}
                        onClick={() => onSwitchPersona(acc.github_login, acc.name)}
                      />
                    ))}
                  </>
                )}
                <DropdownMenuDivider />
                <DropdownMenuItem
                  label={t("common.signOut")}
                  variant="destructive"
                  icon={<LogOut className="h-3.5 w-3.5" />}
                  onClick={onSignOut}
                />
              </DropdownMenu>

              <div className="flex shrink-0 items-center gap-0.5">
                <Button
                  isIconOnly
                  variant="ghost"
                  size="sm"
                  label={t("common.language")}
                  tooltip={t("common.language")}
                  icon={<Globe className="h-3.5 w-3.5" />}
                  onClick={toggleLocale}
                />
                <Button
                  isIconOnly
                  variant="ghost"
                  size="sm"
                  label={darkTheme ? t("common.lightTheme") : t("common.darkTheme")}
                  tooltip={darkTheme ? t("common.lightTheme") : t("common.darkTheme")}
                  icon={darkTheme ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
                  onClick={onToggleTheme}
                />
              </div>
            </div>
          </div>
        ) : (
          <div className="flex flex-col items-center gap-1">
            <Button
              isIconOnly
              variant="ghost"
              size="sm"
              label={t("common.language")}
              tooltip={locale === "zh-CN" ? "EN" : "中文"}
              icon={<Globe className="h-4 w-4" />}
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
        )
      }
    >
      {/* Converged 4-Domain Workspace Navigation */}
      <SideNavSection title={t("nav.workspace")} isHeaderHidden={collapsed}>
        <SideNavItem
          label={role === "contributor" ? t("nav.myPrs") : t("nav.reviewQueue")}
          icon={<GitPullRequest className="h-4 w-4" />}
          isSelected={isQueueActive}
          endContent={
            openPrCount > 0 ? (
              <Badge variant="neutral" label={String(openPrCount)} />
            ) : undefined
          }
          onClick={() => onSelectView("prs")}
        />
        {isViewAllowedForRole("patrol", role) && (
          <SideNavItem
            label={t("nav.patrol")}
            icon={<ShieldCheck className="h-4 w-4" />}
            isSelected={isPatrolActive}
            onClick={() => onSelectView("patrol")}
          />
        )}
        {isViewAllowedForRole("analytics", role) && (
          <SideNavItem
            label={t("nav.insights")}
            icon={<BarChart3 className="h-4 w-4" />}
            isSelected={isInsightsActive}
            onClick={() => onSelectView("analytics")}
          />
        )}
      </SideNavSection>

      {role === "admin" && (
        <SideNavSection title={t("nav.governanceSection")} isHeaderHidden={collapsed}>
          <SideNavItem
            label={t("nav.repositories")}
            icon={<BookOpen className="h-4 w-4" />}
            isSelected={isReposActive}
            endContent={
              repositories.length > 0 ? (
                <Badge variant="neutral" label={String(repositories.length)} />
              ) : undefined
            }
            onClick={() => onSelectView("rules")}
          />
          <SideNavItem
            label={t("nav.users")}
            icon={<Users className="h-4 w-4" />}
            isSelected={activeView === "users"}
            onClick={() => onSelectView("users")}
          />
          <SideNavItem
            label={t("nav.workspaceSettings")}
            icon={<Settings className="h-4 w-4" />}
            isSelected={isSettingsActive && activeView === "settings"}
            onClick={() => onSelectView("settings", "ai")}
          />
        </SideNavSection>
      )}

      {/* Recent Reviews Quick-Jump */}
      {!collapsed && prs.length > 0 && (
        <SideNavSection title={t("nav.recentPrs")}>
          {prs.slice(0, 5).map((pr) => {
            const sm = getStageMeta(pr.review_stage, locale);
            const dotVariant: "success" | "warning" | "error" | "accent" | "neutral" =
              sm.tone === "emerald"
                ? "success"
                : sm.tone === "scarlet"
                  ? "error"
                  : sm.tone === "amber"
                    ? "warning"
                    : sm.tone === "cobalt"
                      ? "accent"
                      : "neutral";
            return (
              <SideNavItem
                key={pr.id}
                size="sm"
                label={`${formatPrNumber(pr)} ${pr.title}`}
                icon={<StatusDot variant={dotVariant} label={sm.label} />}
                isSelected={activeView === "studio" && activePrId === pr.id}
                onClick={() => onSelectPr(pr.id)}
              />
            );
          })}
        </SideNavSection>
      )}
    </SideNav>
  );

  return (
    <AstryxAppShell
      height="fill"
      variant="wash"
      sideNav={sideNavElement}
      mobileNav={false}
    >
      <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden bg-background">
        {children}
      </div>
    </AstryxAppShell>
  );
}

/** Legacy alias preserved for backward compatibility */
export const AppSidebar = AppShellFrame;
export { Activity };
