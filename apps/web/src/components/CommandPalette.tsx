"use client";

import { useMemo } from "react";
import {
  Activity,
  BarChart3,
  BookOpen,
  GitPullRequest,
  Moon,
  RefreshCw,
  Settings,
  ShieldCheck,
  Sun,
  Users,
} from "lucide-react";
import { CommandPalette as AstryxCommandPalette } from "@astryxdesign/core/CommandPalette";
import { Badge } from "@astryxdesign/core/Badge";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { createStaticSource, type SearchableItem } from "@astryxdesign/core/Typeahead";
import type { PullRequestItem, UserRole } from "@/lib/types";
import { formatPrNumber, getStageMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { isViewAllowedForRole, type WorkspaceViewId } from "@/components/AppShell";

interface PaletteItem extends SearchableItem {
  auxiliaryData: {
    group: string;
    kind: "pr" | "nav" | "action";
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
  userRole: UserRole;
  darkTheme: boolean;
  onSelectPr: (prId: string) => void;
  onSwitchView: (view: WorkspaceViewId) => void;
  onSyncPrs: () => void;
  onReReview?: () => void;
  onToggleTrace: () => void;
  onToggleTheme: () => void;
}

function renderPaletteIcon(key: string) {
  switch (key) {
    case "prs":
      return <GitPullRequest className="h-4 w-4 text-muted-foreground" />;
    case "patrol":
      return <ShieldCheck className="h-4 w-4 text-muted-foreground" />;
    case "analytics":
      return <BarChart3 className="h-4 w-4 text-muted-foreground" />;
    case "rules":
      return <BookOpen className="h-4 w-4 text-muted-foreground" />;
    case "users":
      return <Users className="h-4 w-4 text-muted-foreground" />;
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
    default:
      return <GitPullRequest className="h-4 w-4 text-muted-foreground" />;
  }
}

export function CommandPalette({
  open,
  onOpenChange,
  prs,
  userRole,
  darkTheme,
  onSelectPr,
  onSwitchView,
  onSyncPrs,
  onReReview,
  onToggleTrace,
  onToggleTheme,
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
          iconKey: "prs",
          action: () => {
            onSelectPr(pr.id);
            onSwitchView("studio");
          },
        },
      });
    }

    const navDefs: { id: WorkspaceViewId; label: string; iconKey: string }[] = [
      {
        id: "prs",
        label: userRole === "contributor" ? t("nav.myPrs") : t("nav.reviewQueue"),
        iconKey: "prs",
      },
      { id: "patrol", label: t("nav.patrol"), iconKey: "patrol" },
      { id: "analytics", label: t("nav.insights"), iconKey: "analytics" },
      { id: "rules", label: t("nav.repositories"), iconKey: "rules" },
      { id: "users", label: t("nav.users"), iconKey: "users" },
      { id: "settings", label: t("nav.workspaceSettings"), iconKey: "settings" },
    ];

    for (const nav of navDefs) {
      if (!isViewAllowedForRole(nav.id, userRole)) continue;
      out.push({
        id: `nav:${nav.id}`,
        label: nav.label,
        auxiliaryData: {
          group: t("cmd.navAndActions"),
          kind: "nav",
          iconKey: nav.iconKey,
          action: () => onSwitchView(nav.id),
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

    return out;
  }, [
    prs,
    locale,
    userRole,
    darkTheme,
    t,
    onSelectPr,
    onSwitchView,
    onSyncPrs,
    onReReview,
    onToggleTrace,
    onToggleTheme,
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
            <Badge variant="neutral" label={item.auxiliaryData.badge} />
          )}
        </div>
      )}
    />
  );
}
