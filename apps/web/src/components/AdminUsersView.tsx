"use client";

import { CheckCircle2, RefreshCw } from "lucide-react";
import type {
  AdminUserItem,
  RepositoryItem,
  UserProfile,
  UserRole,
} from "@/lib/types";
import { getRoleMeta } from "@/lib/format";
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

const ROLE_OPTIONS: { id: UserRole; label: string }[] = [
  { id: "admin", label: "管理员" },
  { id: "maintainer", label: "维护者" },
  { id: "contributor", label: "贡献者" },
];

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
  const primaryRepoName =
    repositories[0]?.full_name || "apache/incubator-seata-go";

  return (
    <div className="mx-auto max-w-[1160px] space-y-6 px-7 py-7">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <h1 className="text-xl font-semibold tracking-[-0.02em] text-foreground">
            成员权限
          </h1>
          <QuietBadge tone="neutral">{users.length} 人</QuietBadge>
        </div>
      </div>

      <section className="surface-card overflow-hidden rounded-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-border bg-rail/60 text-xs font-medium text-muted-foreground">
                <th className="px-5 py-3">GitHub 账号</th>
                <th className="px-4 py-3">OAuth 状态</th>
                <th className="px-4 py-3">
                  本人仓库权限 ({primaryRepoName.split("/").pop()})
                </th>
                <th className="px-5 py-3 text-right">平台角色</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {users.map((u) => {
                const rm = getRoleMeta(u.role);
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
                            {isSelf && (
                              <QuietBadge tone="cobalt">当前账号</QuietBadge>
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
                          <span>已连接</span>
                        </span>
                      ) : (
                        <span className="text-[13px] text-muted-foreground">
                          未连接
                        </span>
                      )}
                    </td>

                    <td className="px-4 py-4">
                      <div className="flex items-center gap-2">
                        {enableDevAuth ? (
                          <select
                            aria-label={`@${u.github_login} 仓库权限`}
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
                          {hasGhWrite ? "可合并" : "只读/无合并权"}
                        </span>

                        <Tooltip content="从 GitHub 刷新该账号真实仓库权限">
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            disabled={isBusy}
                            onClick={() => onSyncPermissions(u.id)}
                            aria-label="同步 GitHub 权限"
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
                        {ROLE_OPTIONS.map((opt) => {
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
