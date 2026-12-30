"use client";

import { useEffect } from "react";
import { Command } from "cmdk";
import {
  Activity,
  BarChart3,
  BookOpen,
  GitPullRequest,
  Moon,
  RefreshCw,
  Search,
  Settings,
  ShieldCheck,
  Sun,
  Users,
} from "lucide-react";
import type { PullRequestItem, UserRole } from "@/lib/types";
import { formatPrNumber, getStageMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { isViewAllowedForRole, type WorkspaceViewId } from "@/components/AppShell";
import { StatusDot } from "@/components/ui/badge";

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
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onOpenChange(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onOpenChange]);

  const run = (fn: () => void) => {
    fn();
    onOpenChange(false);
  };

  if (!open) return null;

  const navOptions: {
    id: WorkspaceViewId;
    label: string;
    icon: React.ReactNode;
  }[] = [
    {
      id: "prs",
      label: userRole === "contributor" ? t("nav.myPrs") : t("nav.pullRequests"),
      icon: <GitPullRequest className="h-4 w-4" />,
    },
    {
      id: "patrol",
      label: t("nav.patrol"),
      icon: <ShieldCheck className="h-4 w-4" />,
    },
    {
      id: "analytics",
      label: t("nav.analytics"),
      icon: <BarChart3 className="h-4 w-4" />,
    },
    {
      id: "rules",
      label: t("nav.rules"),
      icon: <BookOpen className="h-4 w-4" />,
    },
    {
      id: "users",
      label: t("nav.users"),
      icon: <Users className="h-4 w-4" />,
    },
    {
      id: "settings",
      label: t("nav.settings"),
      icon: <Settings className="h-4 w-4" />,
    },
  ];

  const allowedNavOptions = navOptions.filter((n) =>
    isViewAllowedForRole(n.id, userRole)
  );

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={t("cmd.label")}
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/55 px-4 pt-[12vh] backdrop-blur-[2px]"
      onClick={() => onOpenChange(false)}
    >
      <div
        className="surface-floating w-full max-w-lg overflow-hidden rounded-xl text-popover-foreground"
        onClick={(e) => e.stopPropagation()}
      >
        <Command label={t("cmd.label")} className="flex flex-col">
          <div className="flex items-center gap-2.5 border-b border-border px-4 py-3">
            <Search className="h-4 w-4 shrink-0 text-muted-foreground" />
            <Command.Input
              autoFocus
              placeholder={t("cmd.placeholder")}
              className="w-full bg-transparent text-sm text-foreground placeholder:text-muted-foreground outline-none"
            />
            <kbd className="font-mono-code rounded border border-border bg-secondary px-1.5 py-0.5 text-xs text-muted-foreground">
              ESC
            </kbd>
          </div>

          <Command.List className="max-h-[440px] overflow-y-auto p-2">
            <Command.Empty className="py-10 text-center text-sm text-muted-foreground">
              {t("cmd.empty")}
            </Command.Empty>

            {prs.length > 0 && (
              <Command.Group
                heading="Pull Requests"
                className="[&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:text-muted-foreground"
              >
                {prs.map((pr) => {
                  const sm = getStageMeta(pr.review_stage, locale);
                  return (
                    <Command.Item
                      key={pr.id}
                      value={`${pr.repository_full_name} ${formatPrNumber(pr)} ${pr.title} ${pr.author_login}`}
                      onSelect={() =>
                        run(() => {
                          onSelectPr(pr.id);
                          onSwitchView("studio");
                        })
                      }
                      className="flex cursor-pointer items-center justify-between gap-3 rounded-lg px-2.5 py-2 text-[13.5px] text-foreground aria-selected:bg-accent"
                    >
                      <span className="flex min-w-0 items-center gap-2.5">
                        <StatusDot tone={sm.tone} />
                        <span className="shrink-0 font-mono-code text-xs text-muted-foreground">
                          {formatPrNumber(pr)}
                        </span>
                        <span className="truncate">{pr.title}</span>
                      </span>
                      <span className="shrink-0 text-xs text-muted-foreground">
                        {sm.shortLabel}
                      </span>
                    </Command.Item>
                  );
                })}
              </Command.Group>
            )}

            <Command.Group
              heading={t("cmd.navAndActions")}
              className="[&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:text-muted-foreground"
            >
              {allowedNavOptions.map((item) => (
                <CommandItemRow
                  key={item.id}
                  icon={item.icon}
                  label={item.label}
                  onSelect={() => run(() => onSwitchView(item.id))}
                />
              ))}
              <CommandItemRow
                icon={<RefreshCw className="h-4 w-4" />}
                label={t("cmd.syncPrs")}
                onSelect={() => run(onSyncPrs)}
              />
              {onReReview && (
                <CommandItemRow
                  icon={<RefreshCw className="h-4 w-4" />}
                  label={t("cmd.reReviewCurrent")}
                  onSelect={() => run(onReReview)}
                />
              )}
              <CommandItemRow
                icon={<Activity className="h-4 w-4" />}
                label={t("cmd.toggleTrace")}
                shortcut="T"
                onSelect={() => run(onToggleTrace)}
              />
              <CommandItemRow
                icon={
                  darkTheme ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />
                }
                label={darkTheme ? t("cmd.switchLight") : t("cmd.switchDark")}
                onSelect={() => run(onToggleTheme)}
              />
            </Command.Group>
          </Command.List>
        </Command>
      </div>
    </div>
  );
}

function CommandItemRow({
  icon,
  label,
  shortcut,
  onSelect,
}: {
  icon: React.ReactNode;
  label: string;
  shortcut?: string;
  onSelect: () => void;
}) {
  return (
    <Command.Item
      onSelect={onSelect}
      className="flex cursor-pointer items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-[13.5px] text-foreground aria-selected:bg-accent"
    >
      <span className="flex items-center gap-2.5">
        <span className="text-muted-foreground">{icon}</span>
        <span>{label}</span>
      </span>
      {shortcut && (
        <kbd className="font-mono-code rounded border border-border bg-secondary px-1.5 py-0.5 text-xs text-muted-foreground">
          {shortcut}
        </kbd>
      )}
    </Command.Item>
  );
}
