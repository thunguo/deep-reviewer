"use client";

import type { ReactNode } from "react";
import {
  BarChart3,
  ChevronDown,
  FolderGit2,
  Globe,
  Inbox,
  KeyRound,
  Keyboard,
  LogOut,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Settings,
  Sun,
  UserCheck,
} from "lucide-react";
import { AppShell as AstryxAppShell } from "@astryxdesign/core/AppShell";
import { Avatar } from "@astryxdesign/core/Avatar";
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

export function isViewAllowedForRole(view: WorkspaceViewId, role?: UserRole): boolean {
  if (role === "admin") return true;
  if (role === "maintainer") {
    return ["inbox", "studio", "repositories", "insights"].includes(view);
  }
  return ["inbox", "studio"].includes(view);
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

export interface ReviewOSShellProps {
  activeView: WorkspaceViewId;
  onSelectView: (view: WorkspaceViewId, settingsSection?: SettingsSectionId) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  repositories: RepositoryItem[];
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
  onOpenShortcuts: () => void;
  onOpenPatDialog: () => void;
  onSwitchPersona: (login: string, name: string) => void;
  onSignOut: () => void;
  children: ReactNode;
}

export function ReviewOSShell({
  activeView,
  onSelectView,
  collapsed,
  onToggleCollapse,
  repositories,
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
  onOpenShortcuts,
  onOpenPatDialog,
  onSwitchPersona,
  onSignOut,
  children,
}: ReviewOSShellProps) {
  const { locale, toggleLocale, t } = useI18n();
  const role: UserRole = user?.role || "contributor";
  const roleMeta = getRoleMeta(role, locale);

  const needsActionCount = prs.filter(
    (p) =>
      p.state === "open" &&
      (p.has_unpublished_review_draft ||
        p.open_findings_count > 0 ||
        p.can_merge ||
        p.has_conflict)
  ).length;
  const openCount = prs.filter((p) => p.state === "open").length;
  const inboxCounter = needsActionCount > 0 ? needsActionCount : openCount;

  const isHealthy = health ? health.db_ok && health.status === "ok" : true;
  const dailyBudgetPct =
    budget && budget.daily_budget_usd && budget.daily_budget_usd > 0
      ? Math.min(999, Math.round((budget.daily_spent_usd / budget.daily_budget_usd) * 100))
      : null;

  const primaryRepo = repositories[0]?.full_name || prs[0]?.repository_full_name || "";
  const repoPerm = (primaryRepo && user?.github_repo_permissions?.[primaryRepo]) || "read";

  const renderUserMenu = (isCompact: boolean) => {
    if (!user) return null;
    return (
      <DropdownMenu
        placement="above"
        alignment="start"
        menuWidth={248}
        renderTrigger={(triggerProps) =>
          isCompact ? (
            <button
              {...triggerProps}
              type="button"
              aria-label={`@${user.github_login}`}
              title={`@${user.github_login} · ${roleMeta.label}`}
              className="relative flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg transition-colors hover:bg-accent"
            >
              <Avatar name={user.github_login} size={24} />
              <span className="absolute -bottom-0.5 -right-0.5">
                <StatusDot
                  variant={isHealthy ? "success" : "error"}
                  label={isHealthy ? t("nav.healthOk") : t("nav.healthDegraded")}
                />
              </span>
            </button>
          ) : (
            <button
              {...triggerProps}
              type="button"
              className="flex w-full min-w-0 cursor-pointer items-center gap-2.5 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-accent"
            >
              <Avatar name={user.github_login} size={24} />
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-1.5">
                  <span className="truncate font-mono-code text-xs font-medium text-foreground">
                    @{user.github_login}
                  </span>
                  <StatusDot
                    variant={isHealthy ? "success" : "error"}
                    label={isHealthy ? t("nav.healthOk") : t("nav.healthDegraded")}
                  />
                </span>
                <span className="block truncate text-[11px] text-muted-foreground tabular-nums">
                  {roleMeta.label} · {repoPerm}
                  {dailyBudgetPct !== null ? ` · ${dailyBudgetPct}%` : ""}
                </span>
              </span>
              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            </button>
          )
        }
      >
        <DropdownMenuItem
          label={isHealthy ? `${t("nav.healthOk")} · v3.1` : `${t("nav.healthDegraded")} · v3.1`}
          description={
            dailyBudgetPct !== null ? `Budget ${dailyBudgetPct}%` : undefined
          }
          icon={
            <StatusDot
              variant={isHealthy ? "success" : "error"}
              label={isHealthy ? t("nav.healthOk") : t("nav.healthDegraded")}
            />
          }
          isDisabled
        />
        <DropdownMenuDivider />
        <DropdownMenuItem
          label={darkTheme ? t("cmd.switchLight") : t("cmd.switchDark")}
          icon={darkTheme ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
          onClick={onToggleTheme}
        />
        <DropdownMenuItem
          label={`${t("v31.shell.switchLanguage")}: ${locale === "zh-CN" ? "English" : "中文"}`}
          icon={<Globe className="h-3.5 w-3.5" />}
          onClick={toggleLocale}
        />
        <DropdownMenuItem
          label={t("v31.shell.shortcuts")}
          icon={<Keyboard className="h-3.5 w-3.5" />}
          onClick={onOpenShortcuts}
        />
        <DropdownMenuItem
          label={`${t("nav.patMenu")} (${user.has_personal_pat ? t("nav.patBound") : t("nav.patUnbound")})`}
          icon={<KeyRound className="h-3.5 w-3.5" />}
          onClick={onOpenPatDialog}
        />
        {devAccounts.length > 0 && (
          <>
            <DropdownMenuDivider />
            {devAccounts.map((acc) => (
              <DropdownMenuItem
                key={acc.github_login}
                label={`@${acc.github_login}`}
                description={getRoleMeta(acc.role, locale).label}
                icon={<UserCheck className="h-3.5 w-3.5" />}
                isDisabled={acc.github_login === user.github_login}
                onClick={() => onSwitchPersona(acc.github_login, acc.name)}
              />
            ))}
          </>
        )}
        <DropdownMenuDivider />
        <DropdownMenuItem
          label={t("common.signOut")}
          icon={<LogOut className="h-3.5 w-3.5" />}
          variant="destructive"
          onClick={onSignOut}
        />
      </DropdownMenu>
    );
  };

  const sideNavElement = (
    <SideNav
      collapsible={{
        isCollapsed: collapsed,
        onCollapsedChange: () => onToggleCollapse(),
        hasButton: false,
      }}
      header={
        <SideNavHeading
          heading="DeepReviewer"
          icon={
            <span className="flex h-7 w-7 items-center justify-center rounded-lg border border-border bg-card text-foreground">
              <DeepReviewerLogoMark size={15} />
            </span>
          }
          headerEndContent={
            !collapsed ? (
              <Button
                isIconOnly
                variant="ghost"
                size="sm"
                label={t("v31.shell.collapseSidebar")}
                tooltip={t("v31.shell.collapseSidebar")}
                icon={<PanelLeftClose className="h-3.5 w-3.5 text-muted-foreground" />}
                onClick={onToggleCollapse}
              />
            ) : undefined
          }
        />
      }
      topContent={
        !collapsed ? (
          <div className="px-1">
            <button
              type="button"
              onClick={onOpenCommandPalette}
              aria-label={t("nav.searchShortcut")}
              className="flex h-8 w-full cursor-pointer items-center justify-between gap-2 rounded-lg border border-border/80 bg-background/70 px-2.5 text-xs text-muted-foreground transition-colors hover:border-[var(--border-strong)] hover:text-foreground"
            >
              <span className="flex items-center gap-2 truncate">
                <Search className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">{t("nav.quickSearch")}</span>
              </span>
              <Kbd keys="⌘K" />
            </button>
          </div>
        ) : (
          <div className="flex flex-col items-center gap-1">
            <Button
              isIconOnly
              variant="ghost"
              size="sm"
              label={t("v31.shell.expandSidebar")}
              tooltip={t("v31.shell.expandSidebar")}
              icon={<PanelLeftOpen className="h-4 w-4 text-muted-foreground" />}
              onClick={onToggleCollapse}
            />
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
          <div className="space-y-1.5 border-t border-border/70 pt-2">
            {isViewAllowedForRole("settings", role) && (
              <SideNavItem
                label={t("v3.nav.settings")}
                icon={<Settings className="h-4 w-4" />}
                isSelected={activeView === "settings"}
                onClick={() => onSelectView("settings")}
              />
            )}
            <div className="px-0.5 pt-0.5">{renderUserMenu(false)}</div>
          </div>
        ) : (
          <div className="flex flex-col items-center gap-1.5 border-t border-border/70 pt-2">
            {isViewAllowedForRole("settings", role) && (
              <Button
                isIconOnly
                variant={activeView === "settings" ? "secondary" : "ghost"}
                size="sm"
                label={t("v3.nav.settings")}
                tooltip={t("v3.nav.settings")}
                icon={<Settings className="h-4 w-4" />}
                onClick={() => onSelectView("settings")}
              />
            )}
            {renderUserMenu(true)}
          </div>
        )
      }
    >
      {/* Core 3-Pillar Navigation */}
      <SideNavSection title={t("nav.workspace")} isHeaderHidden>
        <SideNavItem
          label={role === "contributor" ? t("nav.myPrs") : t("v3.nav.inbox")}
          icon={<Inbox className="h-4 w-4" />}
          isSelected={activeView === "inbox" || activeView === "studio"}
          endContent={
            inboxCounter > 0 ? (
              <span className="font-mono-code text-[11px] tabular-nums text-muted-foreground">
                {inboxCounter}
              </span>
            ) : undefined
          }
          onClick={() => onSelectView("inbox")}
        />

        {isViewAllowedForRole("repositories", role) && (
          <SideNavItem
            label={t("v3.nav.repositories")}
            icon={<FolderGit2 className="h-4 w-4" />}
            isSelected={activeView === "repositories"}
            endContent={
              repositories.length > 0 ? (
                <span className="font-mono-code text-[11px] tabular-nums text-muted-foreground">
                  {repositories.length}
                </span>
              ) : undefined
            }
            onClick={() => onSelectView("repositories")}
          />
        )}

        {isViewAllowedForRole("insights", role) && (
          <SideNavItem
            label={t("v3.nav.insights")}
            icon={<BarChart3 className="h-4 w-4" />}
            isSelected={activeView === "insights"}
            onClick={() => onSelectView("insights")}
          />
        )}
      </SideNavSection>

      {/* Active PR Quick-Jump (capped to 4 compact entries when expanded) */}
      {!collapsed && prs.length > 0 && (
        <SideNavSection title={t("nav.recentPrs")}>
          {prs.slice(0, 4).map((pr) => {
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
    <div className="h-screen w-screen overflow-hidden bg-shell">
      <AstryxAppShell sideNav={sideNavElement}>
        <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden bg-background">
          {children}
        </div>
      </AstryxAppShell>
    </div>
  );
}
