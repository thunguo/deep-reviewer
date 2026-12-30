"use client";

import { useMemo } from "react";
import { RefreshCw } from "lucide-react";
import { Avatar } from "@astryxdesign/core/Avatar";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Heading } from "@astryxdesign/core/Heading";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Table, type TableColumn } from "@astryxdesign/core/Table";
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

type UserRow = AdminUserItem & Record<string, unknown>;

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

  const userRows = useMemo<UserRow[]>(
    () => users.map((u) => ({ ...u })),
    [users]
  );

  const columns = useMemo<TableColumn<UserRow>[]>(() => {
    const roleOptions: { id: UserRole; label: string }[] = [
      { id: "admin", label: t("format.role.admin") },
      { id: "maintainer", label: t("format.role.maintainer") },
      { id: "contributor", label: t("format.role.contributor") },
    ];
    return [
      {
        key: "github_login",
        header: t("users.colAccount"),
        renderCell: (u) => {
          const isSelf = currentUser?.id === u.id;
          return (
            <div className="flex items-center gap-3">
              <Avatar name={u.github_login} size={28} />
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
                    <Badge variant="neutral" label={t("users.currentAccount")} />
                  )}
                </div>
                {u.name && (
                  <Text
                    type="supporting"
                    size="xsm"
                    color="secondary"
                    display="block"
                  >
                    {u.name}
                  </Text>
                )}
              </div>
            </div>
          );
        },
      },
      {
        key: "github_connected",
        header: t("users.colOAuth"),
        renderCell: (u) => (
          <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
            <StatusDot
              variant={u.github_connected ? "success" : "neutral"}
              label={
                u.github_connected
                  ? t("users.connected")
                  : t("users.disconnected")
              }
            />
            <span>
              {u.github_connected
                ? t("users.connected")
                : t("users.disconnected")}
            </span>
          </span>
        ),
      },
      {
        key: "repo_perm",
        header: t("users.colRepoPerm", {
          repo: primaryRepoName.split("/").pop() || primaryRepoName,
        }),
        renderCell: (u) => {
          const isBusy = busyUserId === u.id;
          const ghPerm = u.github_repo_permissions?.[primaryRepoName] || "read";
          const hasGhWrite = ["admin", "maintain", "write"].includes(ghPerm);
          return (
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
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${isBusy ? "animate-spin" : ""}`}
                  />
                }
                onClick={() => onSyncPermissions(u.id)}
              />
            </div>
          );
        },
      },
      {
        key: "role",
        header: t("users.colRole"),
        align: "end",
        renderCell: (u) => {
          const isBusy = busyUserId === u.id;
          return (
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
          );
        },
      },
    ];
  }, [
    busyUserId,
    currentUser?.id,
    enableDevAuth,
    onSyncPermissions,
    onUpdateRole,
    primaryRepoName,
    t,
  ]);

  return (
    <div className="mx-auto max-w-[1080px] space-y-5 px-6 py-6">
      <div className="flex items-center gap-3">
        <Heading level={4} weight="semibold">
          {t("users.title")}
        </Heading>
        <Text type="code" size="xsm" color="secondary" hasTabularNumbers>
          {t("users.count", { count: users.length })}
        </Text>
      </div>

      <Table<UserRow>
        data={userRows}
        columns={columns}
        idKey="id"
        density="balanced"
        dividers="rows"
        hasHover
      />
    </div>
  );
}
