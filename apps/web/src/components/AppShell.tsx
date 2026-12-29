"use client";

import {
  BarChart3,
  ChevronDown,
  GitPullRequest,
  Globe,
  KeyRound,
  LogOut,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Settings,
  ShieldCheck,
  Sun,
  UserCheck,
  Users,
} from "lucide-react";
import type {
  DevAccountItem,
  PullRequestItem,
  RepositoryItem,
  UserProfile,
  UserRole,
} from "@/lib/types";
import { getRoleMeta, getStageMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { QuietBadge, StatusDot } from "@/components/ui/badge";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Tooltip,
} from "@/components/ui/primitives";

export type WorkspaceViewId =
  | "prs"
  | "studio"
  | "patrol"
  | "analytics"
  | "users"
  | "settings";

export function isViewAllowedForRole(view: WorkspaceViewId, role?: UserRole): boolean {
  if (role === "admin") return true;
  if (role === "maintainer") {
    return ["prs", "studio", "patrol", "analytics"].includes(view);
  }
  return ["prs", "studio"].includes(view);
}

interface AppSidebarProps {
  activeView: WorkspaceViewId;
  onSelectView: (view: WorkspaceViewId) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  prs: PullRequestItem[];
  activePrId: string | null;
  onSelectPr: (prId: string) => void;
  activeRepository?: RepositoryItem | null;
  devAccounts: DevAccountItem[];
  user?: UserProfile;
  darkTheme: boolean;
  onToggleTheme: () => void;
  onOpenCommandPalette: () => void;
  onOpenPatDialog: () => void;
  onSwitchPersona: (login: string, name: string) => void;
  onSignOut: () => void;
}

export function AppSidebar({
  activeView,
  onSelectView,
  collapsed,
  onToggleCollapse,
  prs,
  activePrId,
  onSelectPr,
  activeRepository,
  devAccounts,
  user,
  darkTheme,
  onToggleTheme,
  onOpenCommandPalette,
  onOpenPatDialog,
  onSwitchPersona,
  onSignOut,
}: AppSidebarProps) {
  const { locale, toggleLocale, t } = useI18n();
  const role: UserRole = user?.role || "contributor";
  const roleMeta = getRoleMeta(role, locale);
  const repoFullName =
    activeRepository?.full_name ||
    prs[0]?.repository_full_name ||
    Object.keys(user?.github_repo_permissions || {})[0] ||
    "";
  const repoPerm =
    (repoFullName && user?.github_repo_permissions?.[repoFullName]) || "read";

  const openPrCount = prs.filter((p) => p.state === "open").length;

  const primaryNav: {
    id: WorkspaceViewId;
    label: string;
    icon: typeof GitPullRequest;
    badge?: number;
    roles: UserRole[];
  }[] = [
    {
      id: "prs",
      label: role === "contributor" ? t("nav.myPrs") : t("nav.pullRequests"),
      icon: GitPullRequest,
      badge: openPrCount || undefined,
      roles: ["admin", "maintainer", "contributor"],
    },
    {
      id: "patrol",
      label: t("nav.patrol"),
      icon: ShieldCheck,
      roles: ["admin", "maintainer"],
    },
    {
      id: "analytics",
      label: t("nav.analytics"),
      icon: BarChart3,
      roles: ["admin", "maintainer"],
    },
  ];

  const adminNav: {
    id: WorkspaceViewId;
    label: string;
    icon: typeof Users;
  }[] = [
    { id: "users", label: t("nav.users"), icon: Users },
    { id: "settings", label: t("nav.settings"), icon: Settings },
  ];

  const visiblePrimaryNav = primaryNav.filter((item) => item.roles.includes(role));

  return (
    <aside
      aria-label={t("nav.mainNav")}
      style={{
        width: collapsed ? 64 : 236,
        transition: "width 220ms var(--ease-smooth-out)",
      }}
      className="hidden shrink-0 select-none flex-col justify-between bg-shell px-3.5 py-4 lg:flex"
    >
      {/* Top: Brand + Search + Navigation */}
      <div className="flex min-h-0 flex-1 flex-col">
        {/* Brand Header */}
        <div className="mb-4 flex h-8 items-center justify-between px-1">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-border bg-card">
              <svg width="15" height="15" viewBox="0 0 20 20" aria-hidden="true">
                <path
                  d="M4.5 10H9L11.8 6.8H15.5M9 10L11.8 13.2H15.5"
                  stroke="currentColor"
                  strokeWidth="1.7"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  fill="none"
                />
                <circle cx="4.5" cy="10" r="1.6" fill="var(--tone-emerald)" />
                <circle cx="15.5" cy="6.8" r="1.6" fill="var(--ai-accent)" />
                <circle cx="15.5" cy="13.2" r="1.6" fill="var(--tone-rose)" />
              </svg>
            </div>
            {!collapsed && (
              <span className="truncate text-sm font-semibold tracking-[-0.02em] text-foreground">
                DeepReviewer
              </span>
            )}
          </div>

          {!collapsed && (
            <Tooltip content={t("nav.collapseSidebar")} side="right">
              <button
                type="button"
                onClick={onToggleCollapse}
                className="inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground cursor-pointer"
                aria-label={t("nav.collapseSidebarLabel")}
              >
                <PanelLeftClose className="h-4 w-4" />
              </button>
            </Tooltip>
          )}
        </div>

        {/* Search Trigger */}
        {collapsed ? (
          <div className="mb-4 flex flex-col items-center gap-1.5">
            <Tooltip content={t("nav.expandSidebar")} side="right">
              <button
                type="button"
                onClick={onToggleCollapse}
                className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-accent hover:text-foreground cursor-pointer"
                aria-label={t("nav.expandSidebarLabel")}
              >
                <PanelLeftOpen className="h-4 w-4" />
              </button>
            </Tooltip>
            <Tooltip content={t("nav.searchShortcut")} side="right">
              <button
                type="button"
                onClick={onOpenCommandPalette}
                className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-accent hover:text-foreground cursor-pointer"
                aria-label={t("common.search")}
              >
                <Search className="h-4 w-4" />
              </button>
            </Tooltip>
          </div>
        ) : (
          <div className="mb-4">
            <button
              type="button"
              onClick={onOpenCommandPalette}
              className="flex h-8.5 w-full items-center justify-between rounded-lg border border-border bg-card/60 px-3 text-[13px] text-muted-foreground transition-colors hover:border-[var(--border-strong)] hover:text-foreground cursor-pointer"
            >
              <span className="inline-flex items-center gap-2">
                <Search className="h-3.5 w-3.5" />
                <span>{t("nav.searchPrPlaceholder")}</span>
              </span>
              <kbd className="font-mono-code text-xs text-muted-foreground">⌘K</kbd>
            </button>
          </div>
        )}

        {/* Primary Nav (Linear Soft-Fill Style — Zero Hard Borders) */}
        <nav className="space-y-1" aria-label={t("nav.workspace")}>
          {visiblePrimaryNav.map((item) => {
            const Icon = item.icon;
            const active =
              activeView === item.id ||
              (item.id === "prs" && activeView === "studio");
            const btn = (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelectView(item.id)}
                className={`flex h-9 w-full items-center ${
                  collapsed ? "justify-center px-0" : "justify-between px-2.5"
                } rounded-lg text-[13.5px] font-medium transition-colors cursor-pointer ${
                  active
                    ? "bg-accent text-foreground"
                    : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                }`}
              >
                <span className="flex min-w-0 items-center gap-2.5">
                  <Icon
                    className={`h-4 w-4 shrink-0 ${
                      active ? "text-foreground" : "text-muted-foreground"
                    }`}
                  />
                  {!collapsed && <span className="truncate">{item.label}</span>}
                </span>
                {!collapsed && typeof item.badge === "number" && (
                  <span className="font-mono-code tabular-nums text-xs text-muted-foreground">
                    {item.badge}
                  </span>
                )}
              </button>
            );

            return collapsed ? (
              <Tooltip key={item.id} content={item.label} side="right">
                {btn}
              </Tooltip>
            ) : (
              btn
            );
          })}
        </nav>

        {/* Admin Management Nav */}
        {role === "admin" && (
          <div className="mt-5">
            {!collapsed && (
              <div className="mb-1.5 px-2.5 text-xs font-medium text-muted-foreground">
                {t("nav.adminSection")}
              </div>
            )}
            <nav className="space-y-1" aria-label={t("nav.adminNav")}>
              {adminNav.map((item) => {
                const Icon = item.icon;
                const active = activeView === item.id;
                const btn = (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => onSelectView(item.id)}
                    className={`flex h-9 w-full items-center ${
                      collapsed ? "justify-center px-0" : "justify-start gap-2.5 px-2.5"
                    } rounded-lg text-[13.5px] font-medium transition-colors cursor-pointer ${
                      active
                        ? "bg-accent text-foreground"
                        : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                    }`}
                  >
                    <Icon
                      className={`h-4 w-4 shrink-0 ${
                        active ? "text-foreground" : "text-muted-foreground"
                      }`}
                    />
                    {!collapsed && <span className="truncate">{item.label}</span>}
                  </button>
                );

                return collapsed ? (
                  <Tooltip key={item.id} content={item.label} side="right">
                    {btn}
                  </Tooltip>
                ) : (
                  btn
                );
              })}
            </nav>
          </div>
        )}

        {/* Single-Line Clean PR Quick-Jump Directory */}
        {!collapsed && prs.length > 0 && (
          <div className="mt-6 flex min-h-0 flex-1 flex-col">
            <div className="mb-1.5 px-2.5 text-xs font-medium text-muted-foreground">
              {t("nav.recentPrs")}
            </div>

            <div className="flex-1 space-y-0.5 overflow-y-auto">
              {prs.map((pr) => {
                const isSelected = pr.id === activePrId && activeView === "studio";
                const sm = getStageMeta(pr.review_stage, locale);
                return (
                  <button
                    key={pr.id}
                    type="button"
                    onClick={() => {
                      onSelectPr(pr.id);
                      onSelectView("studio");
                    }}
                    title={`#${pr.pr_number} ${pr.title}`}
                    className={`flex h-8 w-full items-center gap-2 rounded-lg px-2.5 text-left text-[13px] transition-colors cursor-pointer ${
                      isSelected
                        ? "bg-accent font-medium text-foreground"
                        : "text-muted-foreground hover:bg-accent/45 hover:text-foreground"
                    }`}
                  >
                    <StatusDot tone={sm.tone} />
                    <span className="shrink-0 font-mono-code text-xs text-muted-foreground">
                      #{pr.pr_number}
                    </span>
                    <span className="truncate">{pr.title}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Bottom: Single Clean User Identity Row */}
      <div className="mt-3 border-t border-border pt-3">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              className={`flex w-full items-center ${
                collapsed ? "h-9 justify-center px-0" : "justify-between px-2 py-1.5"
              } rounded-lg text-[13px] transition-colors hover:bg-accent cursor-pointer`}
              aria-label={t("nav.accountMenu")}
            >
              <span className="flex min-w-0 items-center gap-2.5">
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-secondary font-mono-code text-xs font-semibold uppercase text-foreground">
                  {(user?.github_login || "U").slice(0, 1)}
                </span>
                {!collapsed && (
                  <span className="truncate font-medium text-foreground">
                    @{user?.github_login}
                  </span>
                )}
              </span>

              {!collapsed && (
                <span className="flex shrink-0 items-center gap-1.5">
                  <span className="text-xs text-muted-foreground">{roleMeta.label}</span>
                  <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                </span>
              )}
            </button>
          </DropdownMenuTrigger>

          <DropdownMenuContent align="start" className="w-60">
            {user && (
              <>
                <div className="space-y-1 px-2.5 py-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono-code text-[13px] font-semibold text-foreground">
                      @{user.github_login}
                    </span>
                    <QuietBadge tone={roleMeta.tone}>{roleMeta.label}</QuietBadge>
                  </div>
                  {repoFullName && (
                    <div className="text-xs text-muted-foreground">
                      {t("nav.repoPermission")}:{" "}
                      <span className="font-mono-code text-foreground">{repoPerm}</span>
                    </div>
                  )}
                </div>
                <DropdownMenuSeparator />
              </>
            )}

            {devAccounts.length > 0 && (
              <>
                <div className="px-2.5 py-1 text-xs font-medium text-muted-foreground">
                  {t("nav.switchAccount")}
                </div>
                {devAccounts.map((acc) => {
                  const isCurrent = user?.github_login === acc.github_login;
                  const rm = getRoleMeta(acc.role, locale);
                  return (
                    <DropdownMenuItem
                      key={acc.github_login}
                      onSelect={() => {
                        if (!isCurrent) onSwitchPersona(acc.github_login, acc.name);
                      }}
                    >
                      <UserCheck
                        className={`h-3.5 w-3.5 ${
                          isCurrent
                            ? "text-[var(--tone-emerald-fg)]"
                            : "text-muted-foreground"
                        }`}
                      />
                      <div className="flex min-w-0 flex-1 items-center justify-between gap-2">
                        <span className="truncate font-mono-code text-[13px]">
                          @{acc.github_login}
                        </span>
                        <span className="shrink-0 text-xs text-muted-foreground">
                          {rm.label}
                        </span>
                      </div>
                    </DropdownMenuItem>
                  );
                })}
                <DropdownMenuSeparator />
              </>
            )}

            <DropdownMenuItem onSelect={onOpenPatDialog}>
              <KeyRound className="h-3.5 w-3.5 text-muted-foreground" />
              <div className="flex min-w-0 flex-1 items-center justify-between gap-2">
                <span>{t("nav.patMenu")}</span>
                <span
                  className={`text-xs ${
                    user?.has_personal_pat
                      ? "text-[var(--tone-emerald-fg)]"
                      : "text-[var(--tone-amber-fg)]"
                  }`}
                >
                  {user?.has_personal_pat ? t("nav.patBound") : t("nav.patUnbound")}
                </span>
              </div>
            </DropdownMenuItem>

            <DropdownMenuItem onSelect={toggleLocale}>
              <Globe className="h-3.5 w-3.5 text-muted-foreground" />
              <div className="flex min-w-0 flex-1 items-center justify-between gap-2">
                <span>{t("common.language")}</span>
                <span className="font-mono-code text-xs text-muted-foreground">
                  {locale === "zh-CN" ? "EN" : "中文"}
                </span>
              </div>
            </DropdownMenuItem>

            <DropdownMenuItem onSelect={onToggleTheme}>
              {darkTheme ? (
                <>
                  <Sun className="h-3.5 w-3.5 text-muted-foreground" />
                  <span>{t("common.lightTheme")}</span>
                </>
              ) : (
                <>
                  <Moon className="h-3.5 w-3.5 text-muted-foreground" />
                  <span>{t("common.darkTheme")}</span>
                </>
              )}
            </DropdownMenuItem>

            <DropdownMenuSeparator />

            <DropdownMenuItem destructive onSelect={onSignOut}>
              <LogOut className="h-3.5 w-3.5" />
              <span>{t("common.signOut")}</span>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </aside>
  );
}
