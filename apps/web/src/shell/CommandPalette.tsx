"use client";

import { useMemo } from "react";
import {
  Activity,
  BarChart3,
  FolderGit2,
  GitPullRequest,
  Globe,
  Inbox,
  Keyboard,
  Moon,
  RefreshCw,
  Settings,
  ShieldAlert,
  Sun,
} from "lucide-react";
import { CommandPalette as AstryxCommandPalette } from "@astryxdesign/core/CommandPalette";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { createStaticSource, type SearchableItem } from "@astryxdesign/core/Typeahead";
import type { PullRequestItem, RepositoryItem, UserRole } from "@/lib/types";
import type { InboxQueueId, WorkspaceViewId } from "@/lib/routes";
import { formatPrNumber, getStageMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { isViewAllowedForRole } from "@/shell/ReviewOSShell";

interface PaletteItem extends SearchableItem {
  auxiliaryData: {
    group: string;
    kind: "pr" | "repo" | "nav" | "action";
    subtitle?: string;
    badge?: string;
    dotVariant?: "success" | "warning" | "error" | "accent" | "neutral";
    iconKey: string;
    action: () => void;
  };
}

interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  prs: PullRequestItem[];
  repositories: RepositoryItem[];
  userRole: UserRole;
  darkTheme: boolean;
  onSelectPr: (prId: string) => void;
  onSelectRepo: (repoId: string) => void;
  onSwitchView: (view: WorkspaceViewId, queue?: InboxQueueId) => void;
  onSyncPrs: () => void;
  onReReview?: () => void;
  onToggleTrace: () => void;
  onToggleTheme: () => void;
  onToggleLocale: () => void;
  onOpenShortcuts: () => void;
}

function renderPaletteIcon(key: string) {
  switch (key) {
    case "inbox":
      return <Inbox className="h-4 w-4 text-muted-foreground" />;
    case "patrol":
      return <ShieldAlert className="h-4 w-4 text-muted-foreground" />;
    case "repos":
      return <FolderGit2 className="h-4 w-4 text-muted-foreground" />;
    case "insights":
      return <BarChart3 className="h-4 w-4 text-muted-foreground" />;
    case "settings":
      return <Settings className="h-4 w-4 text-muted-foreground" />;
    case "sync":
      return <RefreshCw className="h-4 w-4 text-muted-foreground" />;
    case "trace":
      return <Activity className="h-4 w-4 text-muted-foreground" />;
    case "sun":
      return <Sun className="h-4 w-4 text-muted-foreground" />;
    case "moon":
      return <Moon className="h-4 w-4 text-muted-foreground" />;
    case "globe":
      return <Globe className="h-4 w-4 text-muted-foreground" />;
    case "keyboard":
      return <Keyboard className="h-4 w-4 text-muted-foreground" />;
    default:
      return <GitPullRequest className="h-4 w-4 text-muted-foreground" />;
  }
}

export function CommandPalette({
  open,
  onOpenChange,
  prs,
  repositories,
  userRole,
  darkTheme,
  onSelectPr,
  onSelectRepo,
  onSwitchView,
  onSyncPrs,
  onReReview,
  onToggleTrace,
  onToggleTheme,
  onToggleLocale,
  onOpenShortcuts,
}: CommandPaletteProps) {
  const { locale, t } = useI18n();

  const items = useMemo<PaletteItem[]>(() => {
    const out: PaletteItem[] = [];

    for (const pr of prs) {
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
      out.push({
        id: `pr:${pr.id}`,
        label: `${formatPrNumber(pr)} ${pr.title}`,
        auxiliaryData: {
          group: "Pull Requests",
          kind: "pr",
          subtitle: `${pr.repository_full_name} · @${pr.author_login}`,
          badge: sm.label,
          dotVariant,
          iconKey: "pr",
          action: () => onSelectPr(pr.id),
        },
      });
    }

    if (isViewAllowedForRole("repositories", userRole)) {
      for (const repo of repositories) {
        out.push({
          id: `repo:${repo.id}`,
          label: repo.full_name,
          auxiliaryData: {
            group: t("v3.nav.repositories"),
            kind: "repo",
            subtitle: `${repo.forge_type === "gitlab" ? "GitLab" : "GitHub"} · ${repo.default_branch}`,
            iconKey: "repos",
            action: () => onSelectRepo(repo.id),
          },
        });
      }
    }

    out.push({
      id: "nav:inbox",
      label: userRole === "contributor" ? t("nav.myPrs") : t("v3.nav.inbox"),
      auxiliaryData: {
        group: t("cmd.navAndActions"),
        kind: "nav",
        iconKey: "inbox",
        action: () => onSwitchView("inbox", "all"),
      },
    });
    if (isViewAllowedForRole("insights", userRole)) {
      out.push({
        id: "nav:patrol",
        label: `${t("v3.nav.inbox")} · ${t("v3.inbox.queuePatrol")}`,
        auxiliaryData: {
          group: t("cmd.navAndActions"),
          kind: "nav",
          iconKey: "patrol",
          action: () => onSwitchView("inbox", "patrol"),
        },
      });
    }
    if (isViewAllowedForRole("repositories", userRole)) {
      out.push({
        id: "nav:repositories",
        label: t("v3.nav.repositories"),
        auxiliaryData: {
          group: t("cmd.navAndActions"),
          kind: "nav",
          iconKey: "repos",
          action: () => onSwitchView("repositories"),
        },
      });
    }
    if (isViewAllowedForRole("insights", userRole)) {
      out.push({
        id: "nav:insights",
        label: t("v3.nav.insights"),
        auxiliaryData: {
          group: t("cmd.navAndActions"),
          kind: "nav",
          iconKey: "insights",
          action: () => onSwitchView("insights"),
        },
      });
    }
    if (isViewAllowedForRole("settings", userRole)) {
      out.push({
        id: "nav:settings",
        label: t("v3.nav.settings"),
        auxiliaryData: {
          group: t("cmd.navAndActions"),
          kind: "nav",
          iconKey: "settings",
          action: () => onSwitchView("settings"),
        },
      });
    }

    out.push({
      id: "act:sync",
      label: t("cmd.syncPrs"),
      auxiliaryData: {
        group: t("cmd.navAndActions"),
        kind: "action",
        iconKey: "sync",
        action: onSyncPrs,
      },
    });
    if (onReReview) {
      out.push({
        id: "act:rereview",
        label: t("cmd.reReviewCurrent"),
        auxiliaryData: {
          group: t("cmd.navAndActions"),
          kind: "action",
          iconKey: "sync",
          action: onReReview,
        },
      });
    }
    out.push({
      id: "act:trace",
      label: t("cmd.toggleTrace"),
      auxiliaryData: {
        group: t("cmd.navAndActions"),
        kind: "action",
        iconKey: "trace",
        action: onToggleTrace,
      },
    });
    out.push({
      id: "act:theme",
      label: darkTheme ? t("cmd.switchLight") : t("cmd.switchDark"),
      auxiliaryData: {
        group: t("cmd.navAndActions"),
        kind: "action",
        iconKey: darkTheme ? "sun" : "moon",
        action: onToggleTheme,
      },
    });
    out.push({
      id: "act:locale",
      label: `${t("v31.shell.switchLanguage")}: ${locale === "zh-CN" ? "English" : "中文"}`,
      auxiliaryData: {
        group: t("cmd.navAndActions"),
        kind: "action",
        iconKey: "globe",
        action: onToggleLocale,
      },
    });
    out.push({
      id: "act:shortcuts",
      label: t("v31.shell.shortcuts"),
      auxiliaryData: {
        group: t("cmd.navAndActions"),
        kind: "action",
        iconKey: "keyboard",
        badge: "?",
        action: onOpenShortcuts,
      },
    });

    return out;
  }, [
    prs,
    repositories,
    locale,
    userRole,
    darkTheme,
    t,
    onSelectPr,
    onSelectRepo,
    onSwitchView,
    onSyncPrs,
    onReReview,
    onToggleTrace,
    onToggleTheme,
    onToggleLocale,
    onOpenShortcuts,
  ]);

  const itemMap = useMemo(() => new Map(items.map((i) => [i.id, i])), [items]);
  const searchSource = useMemo(() => createStaticSource(items), [items]);

  return (
    <AstryxCommandPalette<PaletteItem>
      isOpen={open}
      onOpenChange={onOpenChange}
      searchSource={searchSource}
      label={t("cmd.label")}
      emptySearchText={t("cmd.empty")}
      width={600}
      maxHeight={460}
      onValueChange={(val) => {
        const chosen = itemMap.get(val);
        if (chosen) {
          chosen.auxiliaryData.action();
          onOpenChange(false);
        }
      }}
      renderItem={(item) => (
        <div className="flex w-full min-w-0 items-center justify-between gap-3 py-0.5">
          <div className="flex min-w-0 items-center gap-2.5">
            {item.auxiliaryData.kind === "pr" && item.auxiliaryData.dotVariant ? (
              <StatusDot
                variant={item.auxiliaryData.dotVariant}
                label={item.auxiliaryData.badge || "PR"}
              />
            ) : (
              renderPaletteIcon(item.auxiliaryData.iconKey)
            )}
            <div className="min-w-0">
              <div className="truncate text-[13px] font-medium text-foreground">
                {item.label}
              </div>
              {item.auxiliaryData.subtitle && (
                <div className="truncate font-mono-code text-[11px] text-muted-foreground">
                  {item.auxiliaryData.subtitle}
                </div>
              )}
            </div>
          </div>
          {item.auxiliaryData.badge && (
            <span className="shrink-0 font-mono-code text-[11px] text-muted-foreground">
              {item.auxiliaryData.badge}
            </span>
          )}
        </div>
      )}
    />
  );
}
