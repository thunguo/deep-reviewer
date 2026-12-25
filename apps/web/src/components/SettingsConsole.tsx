"use client";

import { useEffect, useState } from "react";
import { Box, Layers, Plus, RefreshCw, Server, Trash2 } from "lucide-react";
import type {
  RepositoryItem,
  SkillPackItem,
  TenantSettingsData,
  WorkspaceItem,
} from "@/lib/types";
import { formatCountdown, workspaceTone } from "@/lib/format";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/primitives";

const AGENT_ROLE_LABELS: { key: string; label: string }[] = [
  { key: "chief_reviewer", label: "主控审查 (Chief Reviewer)" },
  { key: "invariant_reviewer", label: "分布式事务不变量专家" },
  { key: "static_auditor", label: "Go 规范与静态审计" },
  { key: "e2e_engineer", label: "隔离沙箱测试与混沌验证" },
  { key: "conflict_specialist", label: "冲突消解与 CI 诊断" },
  { key: "rubric_grader", label: "Rubric 独立质检" },
];

interface SettingsConsoleProps {
  repositories: RepositoryItem[];
  packs: SkillPackItem[];
  workspaces: WorkspaceItem[];
  settings?: TenantSettingsData;
  busyAction: string | null;
  onAddRepo: (fullName: string, cloneUrl?: string) => void;
  onDeleteRepo: (repoId: string) => void;
  onSaveSettings: (payload: Record<string, unknown>) => void;
  onDestroyWorkspace: (wsId: string) => void;
  onReapExpiredWorkspaces: () => void;
}

export function SettingsConsole({
  repositories,
  packs,
  workspaces,
  settings,
  busyAction,
  onAddRepo,
  onDeleteRepo,
  onSaveSettings,
  onDestroyWorkspace,
  onReapExpiredWorkspaces,
}: SettingsConsoleProps) {
  const [newRepoName, setNewRepoName] = useState("");
  const [newRepoCloneUrl, setNewRepoCloneUrl] = useState("");

  const [sub2apiUrl, setSub2apiUrl] = useState("");
  const [sub2apiKey, setSub2apiKey] = useState("");
  const [patrolCron, setPatrolCron] = useState("0 9 * * *");
  const [langfuseEnabled, setLangfuseEnabled] = useState(false);
  const [langsmithEnabled, setLangsmithEnabled] = useState(false);
  const [modelOverrides, setModelOverrides] = useState<Record<string, string>>({});
  const [expandedPackId, setExpandedPackId] = useState<string | null>(null);

  useEffect(() => {
    if (settings) {
      setSub2apiUrl(settings.sub2api_base_url);
      setPatrolCron(settings.default_patrol_cron);
      setLangfuseEnabled(settings.langfuse_enabled);
      setLangsmithEnabled(settings.langsmith_enabled);
      setModelOverrides(settings.model_overrides || {});
    }
  }, [settings]);

  const activeWorkspaces = workspaces.filter((w) => w.status !== "DESTROYED");

  return (
    <div className="mx-auto max-w-[1160px] space-y-7 px-7 py-7">
      <h1 className="text-xl font-semibold tracking-[-0.02em] text-foreground">
        系统设置
      </h1>

      {/* 1. Model Gateway & Per-Role Routing */}
      <section className="surface-card space-y-5 rounded-xl p-6">
        <div className="flex items-center justify-between border-b border-border pb-4">
          <div className="flex items-center gap-2.5">
            <Server className="h-4 w-4 text-[var(--ai-accent)]" />
            <h2 className="text-base font-semibold text-foreground">
              模型网关与巡检配置 (sub2api)
            </h2>
          </div>
          <QuietBadge
            tone={
              settings?.has_custom_sub2api_key || settings?.has_platform_sub2api_key
                ? "emerald"
                : "neutral"
            }
          >
            {settings?.has_custom_sub2api_key
              ? "已配置自定义密钥"
              : settings?.has_platform_sub2api_key
                ? "使用环境变量密钥"
                : "本地确定性引擎"}
          </QuietBadge>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div>
            <label className="mb-1.5 block text-[13px] font-medium text-foreground">
              sub2api 地址
            </label>
            <Input
              value={sub2apiUrl}
              onChange={(e) => setSub2apiUrl(e.target.value)}
              className="h-9 font-mono-code text-[13px]"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-[13px] font-medium text-foreground">
              API Key
            </label>
            <Input
              type="password"
              value={sub2apiKey}
              onChange={(e) => setSub2apiKey(e.target.value)}
              placeholder="留空保持不变"
              className="h-9 font-mono-code text-[13px]"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-[13px] font-medium text-foreground">
              每日巡检 Cron
            </label>
            <Input
              value={patrolCron}
              onChange={(e) => setPatrolCron(e.target.value)}
              className="h-9 font-mono-code text-[13px]"
            />
          </div>
        </div>

        {/* Real Per-Agent Model Routing */}
        <div>
          <div className="mb-2.5 text-[13px] font-medium text-foreground">
            智能体角色模型分配
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {AGENT_ROLE_LABELS.map((role) => (
              <div key={role.key} className="space-y-1">
                <label className="block text-xs text-muted-foreground">
                  {role.label}
                </label>
                <Input
                  value={modelOverrides[role.key] || ""}
                  onChange={(e) =>
                    setModelOverrides((prev) => ({
                      ...prev,
                      [role.key]: e.target.value,
                    }))
                  }
                  className="h-8.5 font-mono-code text-xs"
                />
              </div>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-4 border-t border-border pt-4">
          <div className="flex flex-wrap items-center gap-5 text-[13px]">
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <Checkbox
                checked={langfuseEnabled}
                onCheckedChange={(v) => setLangfuseEnabled(Boolean(v))}
              />
              <span>启用 Langfuse Trace 导出</span>
            </label>
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <Checkbox
                checked={langsmithEnabled}
                onCheckedChange={(v) => setLangsmithEnabled(Boolean(v))}
              />
              <span>启用 LangSmith Trace 导出</span>
            </label>
          </div>

          <Button
            type="button"
            variant="default"
            disabled={busyAction === "save-settings"}
            onClick={() => {
              onSaveSettings({
                sub2api_base_url: sub2apiUrl,
                sub2api_api_key: sub2apiKey.trim() || undefined,
                default_patrol_cron: patrolCron,
                model_overrides: modelOverrides,
                langfuse_enabled: langfuseEnabled,
                langsmith_enabled: langsmithEnabled,
              });
              setSub2apiKey("");
            }}
          >
            {busyAction === "save-settings" ? "保存中..." : "保存设置"}
          </Button>
        </div>
      </section>

      {/* 2. Repositories Management */}
      <section className="surface-card space-y-4 rounded-xl p-6">
        <h2 className="text-base font-semibold text-foreground">
          接入仓库 ({repositories.length})
        </h2>

        <div className="flex flex-col gap-2.5 sm:flex-row">
          <Input
            value={newRepoName}
            onChange={(e) => setNewRepoName(e.target.value)}
            placeholder="owner/repo (例如 apache/incubator-seata-go-samples)"
            className="h-9 sm:flex-1"
          />
          <Input
            value={newRepoCloneUrl}
            onChange={(e) => setNewRepoCloneUrl(e.target.value)}
            placeholder="可选自定义 Clone 地址"
            className="h-9 sm:w-72"
          />
          <Button
            type="button"
            variant="secondary"
            disabled={busyAction === "add-repo" || !newRepoName.trim()}
            onClick={() => {
              onAddRepo(newRepoName.trim(), newRepoCloneUrl.trim() || undefined);
              setNewRepoName("");
              setNewRepoCloneUrl("");
            }}
          >
            <Plus className="h-4 w-4" />
            <span>添加仓库</span>
          </Button>
        </div>

        <div className="divide-y divide-border overflow-hidden rounded-xl border border-border">
          {repositories.map((r) => (
            <div
              key={r.id}
              className="flex items-center justify-between gap-4 px-4 py-3 text-sm"
            >
              <div className="flex flex-wrap items-center gap-3">
                <span className="font-mono-code font-medium text-foreground">
                  {r.full_name}
                </span>
                <QuietBadge
                  tone={r.pack_id === "seata-go" ? "cobalt" : "neutral"}
                  className="font-mono-code"
                >
                  {r.pack_id}
                </QuietBadge>
                <span className="text-xs text-muted-foreground">
                  主干 {r.default_branch}
                </span>
              </div>

              {repositories.length > 1 && (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={() => onDeleteRepo(r.id)}
                  aria-label={`移除 ${r.full_name}`}
                >
                  <Trash2 className="h-4 w-4 text-muted-foreground hover:text-[var(--tone-rose-fg)]" />
                </Button>
              )}
            </div>
          ))}
        </div>
      </section>

      {/* 3. Domain Skill Packs & Sandbox Containers */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="surface-card space-y-4 rounded-xl p-6">
          <div className="flex items-center gap-2">
            <Layers className="h-4 w-4 text-[var(--ai-accent)]" />
            <h2 className="text-base font-semibold text-foreground">
              已加载专家套件 ({packs.length})
            </h2>
          </div>

          <div className="divide-y divide-border overflow-hidden rounded-xl border border-border">
            {packs.map((p) => {
              const isExpanded = expandedPackId === p.id;
              return (
                <div key={p.id} className="p-4">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <div className="text-sm font-semibold text-foreground">
                        {p.name}
                      </div>
                      <div className="mt-0.5 text-xs text-muted-foreground">
                        {p.skills.length} 项审查规范 · {p.sidecar_profiles.length} 套测试拓扑
                      </div>
                    </div>
                    <Button
                      type="button"
                      variant="ghost"
                      size="xs"
                      onClick={() =>
                        setExpandedPackId(isExpanded ? null : p.id)
                      }
                    >
                      {isExpanded ? "收起" : "查看规范"}
                    </Button>
                  </div>

                  {isExpanded && (
                    <div className="mt-3 space-y-2 border-t border-border pt-3 text-xs">
                      {p.skills.map((s) => (
                        <div key={s.name} className="space-y-0.5">
                          <div className="font-mono-code font-medium text-foreground">
                            {s.name}
                          </div>
                          <div className="text-muted-foreground">
                            {s.description}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </section>

        <section className="surface-card space-y-4 rounded-xl p-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Box className="h-4 w-4 text-[var(--ai-accent)]" />
              <h2 className="text-base font-semibold text-foreground">
                活跃与挂起沙箱 ({activeWorkspaces.length})
              </h2>
            </div>

            <Button
              type="button"
              variant="outline"
              size="xs"
              onClick={onReapExpiredWorkspaces}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span>清理过期实例</span>
            </Button>
          </div>

          {activeWorkspaces.length === 0 ? (
            <div className="rounded-xl border border-border py-10 text-center text-sm text-muted-foreground">
              当前无驻留沙箱容器
            </div>
          ) : (
            <div className="divide-y divide-border overflow-hidden rounded-xl border border-border">
              {activeWorkspaces.map((ws) => (
                <div
                  key={ws.id}
                  className="flex items-center justify-between gap-3 px-4 py-3 text-sm"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono-code font-medium text-foreground">
                        PR #{ws.pr_number}
                      </span>
                      <QuietBadge tone={workspaceTone(ws.status)} dot>
                        {ws.status}
                      </QuietBadge>
                    </div>
                    <div className="mt-0.5 font-mono-code text-xs text-muted-foreground">
                      剩余保留时间 {formatCountdown(ws.remaining_ttl_seconds)}
                    </div>
                  </div>

                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    disabled={busyAction === "ws-destroy"}
                    onClick={() => onDestroyWorkspace(ws.id)}
                  >
                    <Trash2 className="h-3.5 w-3.5 text-muted-foreground hover:text-[var(--tone-rose-fg)]" />
                    <span>销毁</span>
                  </Button>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
