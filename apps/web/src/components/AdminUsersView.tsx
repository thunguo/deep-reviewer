"use client";

import { CheckCircle2, RefreshCw } from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Heading } from "@astryxdesign/core/Heading";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import type {
  AdminUserItem,
  RepositoryItem,
  UserProfile,
  UserRole,
} from "@/lib/types";
import { useI18n } from "@/lib/i18n";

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

const REPO_PERM_OPTIONS = [
  { value: "write", label: "write" },
  { value: "triage", label: "triage" },
  { value: "read", label: "read" },
];

export function AdminUsersView({
  users,
  repositories,
  currentUser,
  enableDevAuth,
  busyUserId,
  onUpdateRole,
  onSyncPermissions,
}: AdminUsersViewProps) {
  const { t } = useI18n();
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
          <Heading level={2} weight="semibold">
            {t("users.title")}
          </Heading>
          <Badge variant="neutral" label={t("users.count", { count: users.length })} />
        </div>
      </div>

      <section className="overflow-hidden rounded-xl bg-card ring-1 ring-border/60">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-border/60 bg-rail/60 text-xs font-medium text-muted-foreground">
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
            <tbody className="divide-y divide-border/60">
              {users.map((u) => {
                const isSelf = currentUser?.id === u.id;
                const isBusy = busyUserId === u.id;
                const ghPerm = u.github_repo_permissions?.[primaryRepoName] || "read";
                const hasGhWrite = ["admin", "maintain", "write"].includes(ghPerm);

                return (
                  <tr key={u.id} className="transition-colors hover:bg-accent/30">
                    <td className="px-5 py-4">
                      <div className="flex items-center gap-3">
                        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-secondary font-mono-code text-xs font-semibold uppercase text-foreground">
                          {u.github_login.slice(0, 1)}
                        </span>
                        <div>
                          <div className="flex items-center gap-2">
                            <Text type="code" size="sm" weight="medium">
                              @{u.github_login}
                            </Text>
                            <Badge
                              variant={
                                u.auth_provider === "gitlab"
                                  ? "warning"
                                  : u.auth_provider === "oidc"
                                    ? "success"
                                    : "neutral"
                              }
                              label={(u.auth_provider || "github").toUpperCase()}
                            />
                            {isSelf && (
                              <Badge variant="info" label={t("users.currentAccount")} />
                            )}
                          </div>
                          {u.name && (
                            <Text type="supporting" size="xsm" color="secondary" display="block">
                              {u.name}
                            </Text>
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
                        <Text type="supporting" size="sm" color="secondary">
                          {t("users.disconnected")}
                        </Text>
                      )}
                    </td>

                    <td className="px-4 py-4">
                      <div className="flex items-center gap-2">
                        {enableDevAuth ? (
                          <div className="w-28">
                            <Selector
                              label={t("users.permAria", { login: u.github_login })}
                              isLabelHidden
                              size="sm"
                              isDisabled={isBusy}
                              value={ghPerm}
                              onChange={(val) => {
                                if (val) {
                                  onUpdateRole(u.id, u.role, { [primaryRepoName]: val });
                                }
                              }}
                              options={REPO_PERM_OPTIONS}
                            />
                          </div>
                        ) : (
                          <Badge
                            variant={hasGhWrite ? "success" : "neutral"}
                            label={ghPerm}
                          />
                        )}

                        <Text type="supporting" size="xsm" color="secondary">
                          {hasGhWrite ? t("users.canMerge") : t("users.readOnly")}
                        </Text>

                        <Button
                          size="sm"
                          variant="ghost"
                          isIconOnly
                          label={t("users.syncPermissions")}
                          tooltip={t("users.syncTooltip")}
                          isDisabled={isBusy}
                          icon={
                            <RefreshCw className={`h-3.5 w-3.5 ${isBusy ? "animate-spin" : ""}`} />
                          }
                          onClick={() => onSyncPermissions(u.id)}
                        />
                      </div>
                    </td>

                    <td className="px-5 py-4 text-right">
                      <div className="inline-flex justify-end">
                        <SegmentedControl
                          label={t("users.colRole")}
                          size="sm"
                          isDisabled={isBusy}
                          value={u.role}
                          onChange={(val) => onUpdateRole(u.id, val as UserRole)}
                        >
                          {roleOptions.map((opt) => (
                            <SegmentedControlItem
                              key={opt.id}
                              value={opt.id}
                              label={opt.label}
                            />
                          ))}
                        </SegmentedControl>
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
