"use client";

import { CheckCircle2, RefreshCw } from "lucide-react";
import type {
  AdminUserItem,
  RepositoryItem,
  UserProfile,
  UserRole,
} from "@/lib/types";
import { getRoleMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/primitives";

interface AdminUsersViewProps {
  users: AdminUserItem[];
  repositories: RepositoryItem[];
  currentUser?: UserProfile;
  enableDevAuth: boolean;
  busyUserId: string | null;
  onUpdateRole: (
    userId: string,
    role: UserRole,
    githubRepoPermissions?: Record<string, string>
  ) => void;
  onSyncPermissions: (userId: string) => void;
}

const REPO_PERM_OPTIONS = ["write", "triage", "read"] as const;

export function AdminUsersView({
  users,
  repositories,
  currentUser,
  enableDevAuth,
  busyUserId,
  onUpdateRole,
  onSyncPermissions,
}: AdminUsersViewProps) {
  const { locale, t } = useI18n();
  const primaryRepoName = repositories[0]?.full_name || "owner/repo";
  const roleOptions: { id: UserRole; label: string }[] = [
    { id: "admin", label: t("format.role.admin") },
    { id: "maintainer", label: t("format.role.maintainer") },
    { id: "contributor", label: t("format.role.contributor") },
  ];

  return (
    <div className="mx-auto max-w-[1160px] space-y-6 px-7 py-7">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <h1 className="text-xl font-semibold tracking-[-0.02em] text-foreground">
            {t("users.title")}
          </h1>
          <QuietBadge tone="neutral">
            {t("users.count", { count: users.length })}
          </QuietBadge>
        </div>
      </div>

      <section className="surface-card overflow-hidden rounded-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-border bg-rail/60 text-xs font-medium text-muted-foreground">
                <th className="px-5 py-3">{t("users.colAccount")}</th>
                <th className="px-4 py-3">{t("users.colOAuth")}</th>
                <th className="px-4 py-3">
                  {t("users.colRepoPerm", {
                    repo: primaryRepoName.split("/").pop() || primaryRepoName,
                  })}
                </th>
                <th className="px-5 py-3 text-right">{t("users.colRole")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {users.map((u) => {
                const rm = getRoleMeta(u.role, locale);
                const isSelf = currentUser?.id === u.id;
                const isBusy = busyUserId === u.id;
                const ghPerm =
                  u.github_repo_permissions?.[primaryRepoName] || "read";
                const hasGhWrite = ["admin", "maintain", "write"].includes(ghPerm);

                return (
                  <tr
                    key={u.id}
                    className="transition-colors hover:bg-accent/30"
                  >
                    <td className="px-5 py-4">
                      <div className="flex items-center gap-3">
                        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-secondary font-mono-code text-xs font-semibold uppercase text-foreground">
                          {u.github_login.slice(0, 1)}
                        </span>
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="font-mono-code font-medium text-foreground">
                              @{u.github_login}
                            </span>
                            <QuietBadge
                              tone={
                                u.auth_provider === "gitlab"
                                  ? "amber"
                                  : u.auth_provider === "oidc"
                                    ? "emerald"
                                    : "neutral"
                              }
                              className="font-mono-code uppercase"
                            >
                              {u.auth_provider || "github"}
                            </QuietBadge>
                            {isSelf && (
                              <QuietBadge tone="cobalt">
                                {t("users.currentAccount")}
                              </QuietBadge>
                            )}
                          </div>
                          {u.name && (
                            <div className="text-xs text-muted-foreground">
                              {u.name}
                            </div>
                          )}
                        </div>
                      </div>
                    </td>

                    <td className="px-4 py-4">
                      {u.github_connected ? (
                        <span className="inline-flex items-center gap-1.5 text-[13px] text-[var(--tone-emerald-fg)]">
                          <CheckCircle2 className="h-4 w-4" />
                          <span>{t("users.connected")}</span>
                        </span>
                      ) : (
                        <span className="text-[13px] text-muted-foreground">
                          {t("users.disconnected")}
                        </span>
                      )}
                    </td>

                    <td className="px-4 py-4">
                      <div className="flex items-center gap-2">
                        {enableDevAuth ? (
                          <select
                            aria-label={t("users.permAria", {
                              login: u.github_login,
                            })}
                            value={ghPerm}
                            disabled={isBusy}
                            onChange={(e) =>
                              onUpdateRole(u.id, u.role, {
                                [primaryRepoName]: e.target.value,
                              })
                            }
                            className="h-8 rounded-lg border border-border bg-card px-2.5 font-mono-code text-xs text-foreground outline-none cursor-pointer"
                          >
                            {REPO_PERM_OPTIONS.map((perm) => (
                              <option key={perm} value={perm}>
                                {perm}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <QuietBadge
                            tone={hasGhWrite ? "emerald" : "neutral"}
                            className="font-mono-code"
                          >
                            {ghPerm}
                          </QuietBadge>
                        )}

                        <span className="text-xs text-muted-foreground">
                          {hasGhWrite ? t("users.canMerge") : t("users.readOnly")}
                        </span>

                        <Tooltip content={t("users.syncTooltip")}>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            disabled={isBusy}
                            onClick={() => onSyncPermissions(u.id)}
                            aria-label={t("users.syncPermissions")}
                          >
                            <RefreshCw
                              className={`h-3.5 w-3.5 ${isBusy ? "animate-spin" : ""}`}
                            />
                          </Button>
                        </Tooltip>
                      </div>
                    </td>

                    <td className="px-5 py-4 text-right">
                      <div className="inline-flex items-center gap-1 rounded-lg border border-border bg-rail/70 p-0.5">
                        {roleOptions.map((opt) => {
                          const active = u.role === opt.id;
                          return (
                            <button
                              key={opt.id}
                              type="button"
                              disabled={isBusy || active}
                              title={rm.desc}
                              onClick={() => onUpdateRole(u.id, opt.id)}
                              className={`rounded-md px-3 py-1 text-[13px] font-medium transition-colors cursor-pointer disabled:cursor-default ${
                                active
                                  ? "bg-card text-foreground shadow-xs"
                                  : "text-muted-foreground hover:text-foreground"
                              }`}
                            >
                              {opt.label}
                            </button>
                          );
                        })}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
