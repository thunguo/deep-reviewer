"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Bell,
  Box,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Cpu,
  Database,
  DollarSign,
  Download,
  KeyRound,
  Layers,
  Plus,
  RefreshCw,
  Send,
  ShieldCheck,
  Trash2,
  Users,
  Zap,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { Layout, LayoutContent, LayoutHeader, LayoutPanel } from "@astryxdesign/core/Layout";
import { Section } from "@astryxdesign/core/Section";
import { Selector } from "@astryxdesign/core/Selector";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { api } from "@/lib/api";
import { formatCountdown, workspaceTone } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { useNotify } from "@/lib/notify";
import type { SettingsSectionId } from "@/lib/routes";
import type {
  AdminUserItem,
  AuditLogItem,
  LLMProviderPresetItem,
  NotificationChannelItem,
  NotificationDeliveryItem,
  PersonalApiTokenItem,
  RepositoryItem,
  SkillPackItem,
  TenantSettingsData,
  UserProfile,
  UserRole,
  WorkspaceItem,
} from "@/lib/types";
import { AdminUsersView } from "@/components/AdminUsersView";

interface InstanceSettingsViewProps {
  settings?: TenantSettingsData;
  packs: SkillPackItem[];
  workspaces: WorkspaceItem[];
  repositories: RepositoryItem[];
  adminUsers: AdminUserItem[];
  currentUser?: UserProfile;
  enableDevAuth: boolean;
  activeSection: SettingsSectionId;
  onSelectSection: (section: SettingsSectionId) => void;
  busyAction: string | null;
  onSaveSettings: (payload: Record<string, unknown>) => void;
  onUpdateUserRole: (
    userId: string,
    role: UserRole,
    githubRepoPermissions?: Record<string, string>
  ) => void;
  onSyncUserPermissions: (userId: string) => void;
  onDestroyWorkspace: (wsId: string) => void;
  onReapExpiredWorkspaces: () => void;
}

export function InstanceSettingsView({
  settings,
  packs,
  workspaces,
  repositories,
  adminUsers,
  currentUser,
  enableDevAuth,
  activeSection,
  onSelectSection,
  busyAction,
  onSaveSettings,
  onUpdateUserRole,
  onSyncUserPermissions,
  onDestroyWorkspace,
  onReapExpiredWorkspaces,
}: InstanceSettingsViewProps) {
  const { locale, t } = useI18n();
  const toast = useNotify();
  const isSolo = settings?.deployment_mode === "solo";

  // AI Models & Budgets state
  const [presets, setPresets] = useState<LLMProviderPresetItem[]>([]);
  const [providerPreset, setProviderPreset] = useState("custom");
  const [modelTier, setModelTier] = useState<"economy" | "balanced" | "deep">("balanced");
  const [llmBaseUrl, setLlmBaseUrl] = useState("");
  const [llmApiKey, setLlmApiKey] = useState("");
  const [dailyBudget, setDailyBudget] = useState("");
  const [monthlyBudget, setMonthlyBudget] = useState("");
  const [contributorQuota, setContributorQuota] = useState("3");
  const [patrolCron, setPatrolCron] = useState("0 9 * * *");
  const [langfuseOn, setLangfuseOn] = useState(false);
  const [langsmithOn, setLangsmithOn] = useState(false);
  const [fallbackPreset, setFallbackPreset] = useState("");
  const [fallbackBaseUrl, setFallbackBaseUrl] = useState("");
  const [fallbackApiKey, setFallbackApiKey] = useState("");
  const [fallbackTier, setFallbackTier] = useState<"economy" | "balanced" | "deep">("balanced");
  const [showAdvancedRoles, setShowAdvancedRoles] = useState(false);
  const [roleModels, setRoleModels] = useState<Record<string, string>>({});
  const [testingLlm, setTestingLlm] = useState(false);

  // Notifications state
  const [channels, setChannels] = useState<NotificationChannelItem[]>([]);
  const [deliveries, setDeliveries] = useState<NotificationDeliveryItem[]>([]);
  const [newChName, setNewChName] = useState("");
  const [newChType, setNewChType] = useState<
    "slack" | "discord" | "feishu" | "telegram" | "webhook"
  >("slack");
  const [newChUrl, setNewChUrl] = useState("");
  const [newChSecret, setNewChSecret] = useState("");
  const [notifBusy, setNotifBusy] = useState<string | null>(null);

  // Developer & MCP API tokens state
  const [apiTokens, setApiTokens] = useState<PersonalApiTokenItem[]>([]);
  const [newTokenName, setNewTokenName] = useState("");
  const [newTokenExpiry, setNewTokenExpiry] = useState("");
  const [revealedToken, setRevealedToken] = useState<string | null>(null);
  const [copiedToken, setCopiedToken] = useState(false);
  const [tokenBusy, setTokenBusy] = useState<string | null>(null);

  // Retention & Audit state
  const [retentionDays, setRetentionDays] = useState("90");
  const [pruningData, setPruningData] = useState(false);
  const [auditLogs, setAuditLogs] = useState<AuditLogItem[]>([]);
  const [auditActionFilter, setAuditActionFilter] = useState("");

  const resetAiFromSettings = useCallback(() => {
    if (!settings) return;
    setProviderPreset(settings.llm_provider_preset || "custom");
    setModelTier(
      (settings.llm_tier as "economy" | "balanced" | "deep") || "balanced"
    );
    setLlmBaseUrl(settings.llm_base_url || settings.sub2api_base_url || "");
    setLlmApiKey("");
    setDailyBudget(
      settings.daily_budget_usd != null ? String(settings.daily_budget_usd) : ""
    );
    setMonthlyBudget(
      settings.monthly_budget_usd != null ? String(settings.monthly_budget_usd) : ""
    );
    setContributorQuota(String(settings.contributor_daily_review_limit ?? 3));
    setPatrolCron(settings.default_patrol_cron || "0 9 * * *");
    setLangfuseOn(Boolean(settings.langfuse_enabled));
    setLangsmithOn(Boolean(settings.langsmith_enabled));
    setFallbackPreset(settings.fallback_llm_provider_preset || "");
    setFallbackBaseUrl(settings.fallback_llm_base_url || "");
    setFallbackApiKey("");
    setFallbackTier(
      (settings.fallback_llm_tier as "economy" | "balanced" | "deep") || "balanced"
    );
    setRetentionDays(String(settings.retention_days ?? 90));
    setRoleModels({
      chief_reviewer: settings.model_overrides?.chief_reviewer || "",
      invariant_reviewer: settings.model_overrides?.invariant_reviewer || "",
      static_auditor: settings.model_overrides?.static_auditor || "",
      e2e_engineer: settings.model_overrides?.e2e_engineer || "",
      conflict_specialist: settings.model_overrides?.conflict_specialist || "",
      rubric_grader: settings.model_overrides?.rubric_grader || "",
    });
  }, [settings]);

  useEffect(() => {
    resetAiFromSettings();
  }, [resetAiFromSettings]);

  const isAiDirty = useMemo(() => {
    if (!settings) return false;
    const baseUrlOrig = settings.llm_base_url || settings.sub2api_base_url || "";
    const dailyOrig =
      settings.daily_budget_usd != null ? String(settings.daily_budget_usd) : "";
    const monthlyOrig =
      settings.monthly_budget_usd != null ? String(settings.monthly_budget_usd) : "";
    const quotaOrig = String(settings.contributor_daily_review_limit ?? 3);
    const cronOrig = settings.default_patrol_cron || "0 9 * * *";
    if (
      providerPreset !== (settings.llm_provider_preset || "custom") ||
      modelTier !== ((settings.llm_tier as "economy" | "balanced" | "deep") || "balanced") ||
      llmBaseUrl !== baseUrlOrig ||
      llmApiKey.trim().length > 0 ||
      dailyBudget !== dailyOrig ||
      monthlyBudget !== monthlyOrig ||
      contributorQuota !== quotaOrig ||
      patrolCron !== cronOrig ||
      langfuseOn !== Boolean(settings.langfuse_enabled) ||
      langsmithOn !== Boolean(settings.langsmith_enabled) ||
      fallbackPreset !== (settings.fallback_llm_provider_preset || "") ||
      fallbackBaseUrl !== (settings.fallback_llm_base_url || "") ||
      fallbackApiKey.trim().length > 0 ||
      fallbackTier !==
        ((settings.fallback_llm_tier as "economy" | "balanced" | "deep") || "balanced")
    ) {
      return true;
    }
    if (showAdvancedRoles) {
      const orig = settings.model_overrides || {};
      for (const [k, v] of Object.entries(roleModels)) {
        if ((orig[k] || "") !== v) return true;
      }
    }
    return false;
  }, [
    settings,
    providerPreset,
    modelTier,
    llmBaseUrl,
    llmApiKey,
    dailyBudget,
    monthlyBudget,
    contributorQuota,
    patrolCron,
    langfuseOn,
    langsmithOn,
    fallbackPreset,
    fallbackBaseUrl,
    fallbackApiKey,
    fallbackTier,
    showAdvancedRoles,
    roleModels,
  ]);

  useEffect(() => {
    void api
      .listLLMPresets()
      .then((res) => setPresets(res.presets || []))
      .catch(() => {});
  }, []);

  const loadChannels = useCallback(async () => {
    try {
      const [cRes, dRes] = await Promise.all([
        api.listNotificationChannels(),
        api.listNotificationDeliveries(),
      ]);
      setChannels(cRes.channels || []);
      setDeliveries(dRes.deliveries || []);
    } catch {
      // Ignore transient errors
    }
  }, []);

  const loadApiTokens = useCallback(async () => {
    try {
      const res = await api.listApiTokens();
      setApiTokens(res.tokens || []);
    } catch {
      // Ignore transient errors
    }
  }, []);

  const loadAuditLogs = useCallback(async (actionFilter = "") => {
    try {
      const res = await api.listAuditLogs(actionFilter || null, 80);
      setAuditLogs(res.logs || []);
    } catch {
      // Ignore transient errors
    }
  }, []);

  useEffect(() => {
    if (activeSection === "notifications") void loadChannels();
    if (activeSection === "developer") void loadApiTokens();
    if (activeSection === "ops") void loadAuditLogs(auditActionFilter);
  }, [activeSection, auditActionFilter, loadChannels, loadApiTokens, loadAuditLogs]);

  const effectiveSection: SettingsSectionId =
    isSolo && activeSection === "members" ? "ai" : activeSection;

  const activeWorkspaces = workspaces.filter((w) => w.status !== "DESTROYED");

  const navItems: {
    id: SettingsSectionId;
    label: string;
    icon: typeof Cpu;
    badge?: number;
  }[] = [
    { id: "ai", label: t("settings.navAi"), icon: Cpu },
    {
      id: "notifications",
      label: t("settings.navNotifications"),
      icon: Bell,
      badge: channels.length || undefined,
    },
    { id: "developer", label: t("v3.settings.navDeveloper"), icon: KeyRound },
    ...(!isSolo
      ? [
          {
            id: "members" as const,
            label: t("v3.settings.navMembers"),
            icon: Users,
            badge: adminUsers.length || undefined,
          },
        ]
      : []),
    {
      id: "ops",
      label: t("v3.settings.navOps"),
      icon: Layers,
      badge: activeWorkspaces.length || undefined,
    },
  ];

  const handleSelectPreset = (presetId: string) => {
    setProviderPreset(presetId);
    const found = presets.find((p) => p.id === presetId);
    if (found?.default_base_url) setLlmBaseUrl(found.default_base_url);
  };

  const handleTestLlm = async () => {
    setTestingLlm(true);
    try {
      const res = await api.testLLMConnectivity({
        provider_preset: providerPreset,
        base_url: llmBaseUrl.trim() || undefined,
        api_key: llmApiKey.trim(),
      });
      if (res.ok) {
        toast.success(t("onboarding.testSuccess", { ms: res.latency_ms ?? 0 }));
      } else {
        toast.error(res.detail || t("onboarding.testFailed"));
      }
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setTestingLlm(false);
    }
  };

  const handleSaveAi = () => {
    const payload: Record<string, unknown> = {
      llm_provider_preset: providerPreset,
      llm_tier: modelTier,
      llm_base_url: llmBaseUrl.trim() || null,
      daily_budget_usd: dailyBudget.trim() ? Number(dailyBudget) : null,
      monthly_budget_usd: monthlyBudget.trim() ? Number(monthlyBudget) : null,
      contributor_daily_review_limit: Math.max(0, Number(contributorQuota || "0")),
      default_patrol_cron: patrolCron.trim() || "0 9 * * *",
      langfuse_enabled: langfuseOn,
      langsmith_enabled: langsmithOn,
      fallback_llm_provider_preset: fallbackPreset || null,
      fallback_llm_base_url: fallbackPreset ? fallbackBaseUrl.trim() || null : null,
      fallback_llm_tier: fallbackPreset ? fallbackTier : null,
    };
    if (llmApiKey.trim()) payload.llm_api_key = llmApiKey.trim();
    if (fallbackPreset && fallbackApiKey.trim()) {
      payload.fallback_llm_api_key = fallbackApiKey.trim();
    }
    if (showAdvancedRoles) {
      const overrides: Record<string, string> = {};
      for (const [k, v] of Object.entries(roleModels)) {
        if (v.trim()) overrides[k] = v.trim();
      }
      payload.model_overrides = overrides;
    }
    onSaveSettings(payload);
    setLlmApiKey("");
    setFallbackApiKey("");
  };

  const handleCreateChannel = async () => {
    if (!newChName.trim() || !newChUrl.trim()) return;
    setNotifBusy("create");
    try {
      const chName = newChName.trim();
      await api.createNotificationChannel({
        name: chName,
        channel_type: newChType,
        target_url: newChUrl.trim(),
        signing_secret: newChSecret.trim() || undefined,
      });
      setNewChName("");
      setNewChUrl("");
      setNewChSecret("");
      await loadChannels();
      toast.success(t("settings.channelAdded", { name: chName }));
    } catch (err) {
      toast.error(t("toast.opFail", { err: (err as Error).message }));
    } finally {
      setNotifBusy(null);
    }
  };

  const handleCreateToken = async () => {
    if (!newTokenName.trim()) return;
    setTokenBusy("create");
    try {
      const res = await api.createApiToken({
        name: newTokenName.trim(),
        expires_in_days: newTokenExpiry ? Number(newTokenExpiry) : null,
      });
      setRevealedToken(res.token);
      setNewTokenName("");
      await loadApiTokens();
      toast.success(t("toast.apiTokenCreated"));
    } catch (err) {
      toast.error(t("toast.opFail", { err: (err as Error).message }));
    } finally {
      setTokenBusy(null);
    }
  };

  const apiOrigin =
    typeof window !== "undefined" ? window.location.origin : "https://your-host";
  const mcpConfigJson = JSON.stringify(
    {
      mcpServers: {
        deepreviewer: {
          command: "deepreviewer",
          args: ["mcp"],
          env: {
            DEEPREVIEWER_API_URL: apiOrigin,
            DEEPREVIEWER_API_TOKEN: revealedToken || "<YOUR_DRT_TOKEN>",
          },
        },
      },
    },
    null,
    2
  );
  const installHookCommand = `deepreviewer install-hook --mode pre-commit`;

  const presetList =
    presets.length > 0
      ? presets
      : [
          { id: "openai", name: "OpenAI" },
          { id: "anthropic", name: "Anthropic" },
          { id: "gemini", name: "Gemini" },
          { id: "deepseek", name: "DeepSeek" },
          { id: "openrouter", name: "OpenRouter" },
          { id: "ollama", name: "Ollama" },
          { id: "custom", name: "Custom" },
        ];

  return (
    <Layout
      height="fill"
      header={
        <LayoutHeader hasDivider padding={0}>
          <div className="flex items-center justify-between gap-3 bg-background px-6 py-3">
            <div className="flex items-center gap-3">
              <Heading level={3} weight="semibold">
                {t("v3.nav.settings")}
              </Heading>
              {settings?.deployment_mode && (
                <span className="inline-flex items-center gap-1.5 rounded-md border border-border/80 bg-secondary/50 px-2 py-0.5 text-xs text-muted-foreground">
                  <StatusDot
                    variant={isSolo ? "neutral" : "accent"}
                    label={
                      isSolo ? t("v31.settings.modeSolo") : t("v31.settings.modeCommunity")
                    }
                  />
                  <span>
                    {isSolo ? t("v31.settings.modeSolo") : t("v31.settings.modeCommunity")}
                  </span>
                </span>
              )}
            </div>
          </div>
        </LayoutHeader>
      }
      start={
        <LayoutPanel
          width={228}
          hasDivider
          isScrollable
          padding={3}
          label="Instance Settings Navigation"
        >
          <nav className="space-y-0.5">
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = effectiveSection === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => onSelectSection(item.id)}
                  className={`flex h-9 w-full cursor-pointer items-center justify-between gap-2.5 rounded-lg px-3 text-[13px] font-medium transition-colors ${
                    active
                      ? "bg-accent text-foreground"
                      : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <Icon className="h-4 w-4 shrink-0" />
                    <span className="truncate">{item.label}</span>
                  </span>
                  {typeof item.badge === "number" && (
                    <span className="font-mono-code text-[11px] tabular-nums text-muted-foreground">
                      {item.badge}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>
        </LayoutPanel>
      }
      content={
        <LayoutContent padding={0}>
          <div className="h-full overflow-y-auto">
            {/* ── SECTION 1: AI MODELS & BUDGETS (Borderless Astryx Sections) ── */}
            {effectiveSection === "ai" && (
              <div className="relative flex min-h-full flex-col">
              <div className="mx-auto w-full max-w-[820px] flex-1 px-6 py-4 pb-24">
                <Section variant="transparent" dividers={["bottom"]} padding={5}>
                  <div className="space-y-5">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <Heading level={4} weight="semibold">
                          {t("settings.llmSection")}
                        </Heading>
                        <Text type="supporting" color="secondary" size="xsm" display="block">
                          {t("settings.sectionAiDesc")}
                        </Text>
                      </div>
                      <span className="inline-flex items-center gap-1.5 rounded-md border border-border/80 bg-secondary/40 px-2.5 py-1 text-xs text-muted-foreground">
                        <StatusDot
                          variant={
                            settings?.has_custom_llm_key || settings?.has_platform_sub2api_key
                              ? "success"
                              : "neutral"
                          }
                          label={
                            settings?.has_custom_llm_key
                              ? t("settings.keyEncrypted")
                              : settings?.has_platform_sub2api_key
                                ? t("settings.keyEnv")
                                : t("settings.keyNone")
                          }
                        />
                        <span>
                          {settings?.has_custom_llm_key
                            ? t("settings.keyEncrypted")
                            : settings?.has_platform_sub2api_key
                              ? t("settings.keyEnv")
                              : t("settings.keyNone")}
                        </span>
                      </span>
                    </div>

                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
                      {presetList.map((p) => {
                        const selected = providerPreset === p.id;
                        return (
                          <button
                            key={p.id}
                            type="button"
                            onClick={() => handleSelectPreset(p.id)}
                            className={`cursor-pointer rounded-lg border px-2.5 py-2 text-center text-xs font-medium transition-colors ${
                              selected
                                ? "border-foreground/75 bg-accent/80 text-foreground"
                                : "border-border/70 bg-transparent text-muted-foreground hover:border-[var(--border-strong)] hover:text-foreground"
                            }`}
                          >
                            {p.name.split(" ")[0]}
                          </button>
                        );
                      })}
                    </div>

                    <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
                      <div className="md:col-span-4">
                        <TextInput
                          label="LLM Base URL"
                          size="sm"
                          value={llmBaseUrl}
                          onChange={setLlmBaseUrl}
                          placeholder="https://api.openai.com/v1"
                          width="100%"
                        />
                      </div>
                      <div className="flex items-end gap-2 md:col-span-5">
                        <div className="min-w-0 flex-1">
                          <TextInput
                            label="API Key"
                            size="sm"
                            type="password"
                            value={llmApiKey}
                            onChange={setLlmApiKey}
                            placeholder={t("settings.apiKeyKeepPlaceholder")}
                            width="100%"
                          />
                        </div>
                        <div className="shrink-0">
                          <Button
                            size="sm"
                            variant="secondary"
                            label={t("common.test")}
                            icon={<Zap className="h-3.5 w-3.5" />}
                            isLoading={testingLlm}
                            onClick={() => void handleTestLlm()}
                          />
                        </div>
                      </div>
                      <div className="md:col-span-3">
                        <TextInput
                          label={t("settings.patrolCron")}
                          size="sm"
                          value={patrolCron}
                          onChange={setPatrolCron}
                          placeholder="0 9 * * *"
                          width="100%"
                        />
                      </div>
                    </div>

                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                      {(
                        [
                          {
                            id: "economy" as const,
                            label: t("onboarding.tierEconomy"),
                            desc: t("onboarding.tierEconomyHint"),
                          },
                          {
                            id: "balanced" as const,
                            label: t("onboarding.tierBalanced"),
                            desc: t("onboarding.tierBalancedHint"),
                          },
                          {
                            id: "deep" as const,
                            label: t("onboarding.tierDeep"),
                            desc: t("onboarding.tierDeepHint"),
                          },
                        ] as const
                      ).map((tier) => {
                        const selected = modelTier === tier.id;
                        return (
                          <button
                            key={tier.id}
                            type="button"
                            onClick={() => setModelTier(tier.id)}
                            className={`cursor-pointer rounded-lg border p-3 text-left transition-colors ${
                              selected
                                ? "border-foreground/75 bg-accent/70"
                                : "border-border/70 hover:border-[var(--border-strong)] hover:bg-accent/30"
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-xs font-semibold text-foreground">
                                {tier.label}
                              </span>
                              {selected && (
                                <Check className="h-3.5 w-3.5 shrink-0 text-foreground" />
                              )}
                            </div>
                            <div className="mt-1 text-[11px] text-muted-foreground">
                              {tier.desc}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </Section>

                <Section variant="transparent" dividers={["bottom"]} padding={5}>
                  <div className="space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <DollarSign className="h-4 w-4 text-[var(--ai-accent)]" />
                        <Heading level={5} weight="semibold">
                          {t("settings.budgetSection")}
                        </Heading>
                      </div>
                      {settings?.budget_snapshot && (
                        <span className="font-mono-code text-xs tabular-nums text-muted-foreground">
                          Today ${settings.budget_snapshot.daily_spent_usd.toFixed(4)} · Month $
                          {settings.budget_snapshot.monthly_spent_usd.toFixed(4)}
                        </span>
                      )}
                    </div>
                    <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                      <TextInput
                        label={t("settings.dailyBudget")}
                        size="sm"
                        value={dailyBudget}
                        onChange={setDailyBudget}
                        placeholder="e.g. 5.0"
                        width="100%"
                      />
                      <TextInput
                        label={t("settings.monthlyBudget")}
                        size="sm"
                        value={monthlyBudget}
                        onChange={setMonthlyBudget}
                        placeholder="e.g. 50.0"
                        width="100%"
                      />
                      <TextInput
                        label={t("settings.contributorLimit")}
                        size="sm"
                        value={contributorQuota}
                        onChange={setContributorQuota}
                        placeholder="3"
                        width="100%"
                      />
                    </div>
                  </div>
                </Section>

                <Section variant="transparent" dividers={["bottom"]} padding={5}>
                  <div className="space-y-4">
                    <div>
                      <Heading level={5} weight="semibold">
                        {t("settings.fallbackTitle")}
                      </Heading>
                      <Text type="supporting" color="secondary" size="xsm" display="block">
                        {t("settings.fallbackDesc")}
                      </Text>
                    </div>
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                      <Selector
                        label={t("settings.fallbackProvider")}
                        size="sm"
                        value={fallbackPreset || "__none__"}
                        onChange={(raw) => {
                          const val = !raw || raw === "__none__" ? "" : raw;
                          setFallbackPreset(val);
                          const found = presets.find((p) => p.id === val);
                          if (found?.default_base_url) setFallbackBaseUrl(found.default_base_url);
                        }}
                        options={[
                          { value: "__none__", label: t("settings.fallbackDisabled") },
                          ...presetList.map((p) => ({ value: p.id, label: p.name })),
                        ]}
                      />
                      <TextInput
                        label={t("settings.fallbackBaseUrl")}
                        size="sm"
                        isDisabled={!fallbackPreset}
                        value={fallbackBaseUrl}
                        onChange={setFallbackBaseUrl}
                        placeholder="https://api.deepseek.com/v1"
                        width="100%"
                      />
                      <TextInput
                        label={t("settings.fallbackApiKey")}
                        size="sm"
                        type="password"
                        isDisabled={!fallbackPreset}
                        value={fallbackApiKey}
                        onChange={setFallbackApiKey}
                        placeholder={t("settings.fallbackKeyKeep")}
                        width="100%"
                      />
                      <Selector
                        label={t("settings.fallbackTier")}
                        size="sm"
                        isDisabled={!fallbackPreset}
                        value={fallbackTier}
                        onChange={(val) => {
                          if (val === "economy" || val === "balanced" || val === "deep") {
                            setFallbackTier(val);
                          }
                        }}
                        options={[
                          { value: "economy", label: t("onboarding.tierEconomy") },
                          { value: "balanced", label: t("onboarding.tierBalanced") },
                          { value: "deep", label: t("onboarding.tierDeep") },
                        ]}
                      />
                    </div>
                  </div>
                </Section>

                <Section variant="transparent" padding={5}>
                  <div className="space-y-4">
                    <button
                      type="button"
                      onClick={() => setShowAdvancedRoles((v) => !v)}
                      className="inline-flex cursor-pointer items-center gap-1.5 text-xs font-medium text-muted-foreground hover:text-foreground"
                    >
                      {showAdvancedRoles ? (
                        <ChevronDown className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5" />
                      )}
                      <span>{t("settings.advancedRoles")}</span>
                    </button>

                    {showAdvancedRoles && (
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                        {(
                          [
                            "chief_reviewer",
                            "invariant_reviewer",
                            "static_auditor",
                            "e2e_engineer",
                            "conflict_specialist",
                            "rubric_grader",
                          ] as const
                        ).map((rk) => (
                          <TextInput
                            key={rk}
                            label={t(`settings.role.${rk}`)}
                            size="sm"
                            value={roleModels[rk] || ""}
                            onChange={(val) =>
                              setRoleModels((prev) => ({ ...prev, [rk]: val }))
                            }
                            width="100%"
                          />
                        ))}
                      </div>
                    )}

                    {/* Consistent Left-Label / Right-Switch Telemetry Rows */}
                    <div className="divide-y divide-border/60 border-t border-border/60">
                      <div className="flex items-center justify-between gap-4 py-3">
                        <span className="text-[13px] font-medium text-foreground">
                          {t("settings.enableLangfuse")}
                        </span>
                        <Switch
                          label={t("settings.enableLangfuse")}
                          isLabelHidden
                          size="sm"
                          value={langfuseOn}
                          onChange={setLangfuseOn}
                        />
                      </div>
                      <div className="flex items-center justify-between gap-4 py-3">
                        <span className="text-[13px] font-medium text-foreground">
                          {t("settings.enableLangsmith")}
                        </span>
                        <Switch
                          label={t("settings.enableLangsmith")}
                          isLabelHidden
                          size="sm"
                          value={langsmithOn}
                          onChange={setLangsmithOn}
                        />
                      </div>
                    </div>
                  </div>
                </Section>
              </div>

              {/* Sticky Bottom Unsaved Changes Bar (decoupled from individual switches) */}
              <div className="sticky bottom-0 z-10 border-t border-border/80 bg-background/95 px-6 py-3 backdrop-blur-xs">
                <div className="mx-auto flex max-w-[820px] items-center justify-between gap-3">
                  <div className="flex items-center gap-2 text-xs text-muted-foreground">
                    <StatusDot
                      variant={isAiDirty ? "warning" : "neutral"}
                      label={isAiDirty ? t("v31.settings.unsavedChanges") : t("settings.saveSettings")}
                    />
                    <span>
                      {isAiDirty
                        ? t("v31.settings.unsavedChanges")
                        : t("settings.sectionAiDesc")}
                    </span>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {isAiDirty && (
                      <Button
                        size="sm"
                        variant="ghost"
                        label={t("v31.settings.discard")}
                        onClick={resetAiFromSettings}
                      />
                    )}
                    <Button
                      size="sm"
                      variant="primary"
                      label={
                        busyAction === "save-settings"
                          ? t("common.saving")
                          : t("settings.saveSettings")
                      }
                      isLoading={busyAction === "save-settings"}
                      isDisabled={!isAiDirty && busyAction !== "save-settings"}
                      onClick={handleSaveAi}
                    />
                  </div>
                </div>
              </div>
              </div>
            )}

            {/* ── SECTION 2: NOTIFICATIONS & DELIVERIES ── */}
            {effectiveSection === "notifications" && (
              <div className="mx-auto max-w-[860px] px-6 py-4">
                <Section variant="transparent" dividers={["bottom"]} padding={5}>
                  <div className="space-y-4">
                    <div>
                      <Heading level={4} weight="semibold">
                        {t("settings.notificationsSection")}
                      </Heading>
                      <Text type="supporting" color="secondary" size="xsm" display="block">
                        {t("settings.notificationsDesc")}
                      </Text>
                    </div>

                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-12">
                      <div className="sm:col-span-3">
                        <TextInput
                          label={t("settings.channelNamePlaceholder")}
                          isLabelHidden
                          size="sm"
                          value={newChName}
                          onChange={setNewChName}
                          placeholder={t("settings.channelNamePlaceholder")}
                          width="100%"
                        />
                      </div>
                      <div className="sm:col-span-2">
                        <Selector
                          label="Channel Type"
                          isLabelHidden
                          size="sm"
                          value={newChType}
                          onChange={(val) => {
                            if (
                              val === "slack" ||
                              val === "discord" ||
                              val === "feishu" ||
                              val === "telegram" ||
                              val === "webhook"
                            ) {
                              setNewChType(val);
                            }
                          }}
                          options={[
                            { value: "slack", label: "Slack" },
                            { value: "discord", label: "Discord" },
                            { value: "feishu", label: t("settings.channelFeishu") },
                            { value: "telegram", label: "Telegram" },
                            { value: "webhook", label: "JSON HMAC" },
                          ]}
                        />
                      </div>
                      <div className="sm:col-span-3">
                        <TextInput
                          label={t("settings.channelUrlPlaceholder")}
                          isLabelHidden
                          size="sm"
                          value={newChUrl}
                          onChange={setNewChUrl}
                          placeholder={t("settings.channelUrlPlaceholder")}
                          width="100%"
                        />
                      </div>
                      <div className="sm:col-span-2">
                        <TextInput
                          label={t("settings.channelSecretPlaceholder")}
                          isLabelHidden
                          size="sm"
                          type="password"
                          value={newChSecret}
                          onChange={setNewChSecret}
                          placeholder={t("settings.channelSecretPlaceholder")}
                          width="100%"
                        />
                      </div>
                      <div className="sm:col-span-2">
                        <Button
                          size="sm"
                          variant="primary"
                          label={t("common.add")}
                          icon={<Plus className="h-3.5 w-3.5" />}
                          isLoading={notifBusy === "create"}
                          isDisabled={!newChName.trim() || !newChUrl.trim()}
                          onClick={() => void handleCreateChannel()}
                        />
                      </div>
                    </div>

                    <div className="divide-y divide-border/70 border-t border-border/70">
                      {channels.length === 0 ? (
                        <div className="py-4">
                          <EmptyState
                            title={t("settings.noChannels")}
                            isCompact
                          />
                        </div>
                      ) : (
                        channels.map((ch) => (
                          <div
                            key={ch.id}
                            className="flex flex-wrap items-center justify-between gap-3 py-3 text-xs"
                          >
                            <div className="flex items-center gap-2.5">
                              <StatusDot
                                variant={ch.enabled ? "success" : "neutral"}
                                label={ch.enabled ? "Enabled" : "Disabled"}
                              />
                              <span className="font-medium text-foreground">{ch.name}</span>
                              <Badge variant="neutral" label={ch.channel_type.toUpperCase()} />
                              {ch.has_signing_secret && (
                                <Badge variant="info" label="HMAC" />
                              )}
                            </div>
                            <div className="flex items-center gap-1.5">
                              <Button
                                size="sm"
                                variant="ghost"
                                label={t("settings.testChannel")}
                                icon={<Send className="h-3.5 w-3.5" />}
                                isLoading={notifBusy === `test-${ch.id}`}
                                onClick={async () => {
                                  setNotifBusy(`test-${ch.id}`);
                                  try {
                                    const res = await api.testNotificationChannel(ch.id);
                                    await loadChannels();
                                    toast.success(
                                      t("settings.channelTestOk", {
                                        status: res.delivery?.http_status ?? 200,
                                      })
                                    );
                                  } catch (err) {
                                    toast.error(t("toast.opFail", { err: (err as Error).message }));
                                  } finally {
                                    setNotifBusy(null);
                                  }
                                }}
                              />
                              <Button
                                size="sm"
                                variant="ghost"
                                isIconOnly
                                label={t("common.delete")}
                                icon={<Trash2 className="h-3.5 w-3.5" />}
                                onClick={async () => {
                                  await api.deleteNotificationChannel(ch.id);
                                  await loadChannels();
                                  toast.success(t("settings.channelDeleted"));
                                }}
                              />
                            </div>
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                </Section>

                <Section variant="transparent" padding={5}>
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <Heading level={5} weight="semibold">
                        {t("settings.deliveriesTitle")}
                      </Heading>
                      <Button
                        size="sm"
                        variant="ghost"
                        label={t("analytics.refresh")}
                        icon={<RefreshCw className="h-3.5 w-3.5" />}
                        onClick={() => void loadChannels()}
                      />
                    </div>
                    {deliveries.length === 0 ? (
                      <div className="py-6 text-center text-xs text-muted-foreground">
                        {t("settings.deliveriesEmpty")}
                      </div>
                    ) : (
                      <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                          <thead className="border-b border-border/70 text-muted-foreground">
                            <tr>
                              <th className="py-2 pr-4 font-medium">{t("settings.deliveriesColEvent")}</th>
                              <th className="py-2 pr-4 font-medium">{t("settings.deliveriesColChannel")}</th>
                              <th className="py-2 pr-4 font-medium">{t("settings.deliveriesColStatus")}</th>
                              <th className="py-2 font-medium">{t("settings.deliveriesColTime")}</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border/60">
                            {deliveries.slice(0, 20).map((d) => (
                              <tr key={d.id}>
                                <td className="py-2.5 pr-4 font-mono-code text-foreground">
                                  {d.event_type}
                                </td>
                                <td className="py-2.5 pr-4 text-muted-foreground">
                                  {d.channel_name || d.channel_type}
                                </td>
                                <td className="py-2.5 pr-4">
                                  <StatusDot
                                    variant={d.status === "SENT" ? "success" : "error"}
                                    label={d.status}
                                  />{" "}
                                  <span className="font-mono-code">{d.status}</span>
                                </td>
                                <td className="py-2.5 font-mono-code text-muted-foreground">
                                  {d.created_at ? new Date(d.created_at).toLocaleString() : ""}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </Section>
              </div>
            )}

            {/* ── SECTION 3: DEVELOPER API TOKENS & IDE MCP ── */}
            {effectiveSection === "developer" && (
              <div className="mx-auto max-w-[860px] px-6 py-4">
                <Section variant="transparent" dividers={["bottom"]} padding={5}>
                  <div className="space-y-4">
                    <div>
                      <Heading level={4} weight="semibold">
                        {t("settings.mcpTitle")}
                      </Heading>
                      <Text type="supporting" color="secondary" size="xsm" display="block">
                        {t("settings.mcpDesc")}
                      </Text>
                    </div>

                    <div className="flex flex-wrap items-end gap-2.5">
                      <div className="min-w-[200px] flex-1">
                        <TextInput
                          label={t("settings.mcpTokenNameLabel")}
                          size="sm"
                          value={newTokenName}
                          onChange={setNewTokenName}
                          placeholder={t("settings.mcpTokenNamePlaceholder")}
                          width="100%"
                        />
                      </div>
                      <div className="w-40">
                        <Selector
                          label={t("settings.mcpExpiryLabel")}
                          size="sm"
                          value={newTokenExpiry || "__never__"}
                          onChange={(val) =>
                            setNewTokenExpiry(!val || val === "__never__" ? "" : val)
                          }
                          options={[
                            { value: "__never__", label: t("settings.mcpExpiryNever") },
                            { value: "30", label: t("settings.mcpExpiry30d") },
                            { value: "90", label: t("settings.mcpExpiry90d") },
                            { value: "180", label: t("settings.mcpExpiry180d") },
                          ]}
                        />
                      </div>
                      <Button
                        size="sm"
                        variant="primary"
                        label={
                          tokenBusy === "create"
                            ? t("settings.mcpGenerating")
                            : t("settings.mcpGenerateBtn")
                        }
                        icon={<Plus className="h-3.5 w-3.5" />}
                        isLoading={tokenBusy === "create"}
                        isDisabled={!newTokenName.trim()}
                        onClick={() => void handleCreateToken()}
                      />
                    </div>

                    {revealedToken && (
                      <Banner
                        status="success"
                        title={t("settings.mcpRevealTitle")}
                        description={revealedToken}
                        endContent={
                          <Button
                            size="sm"
                            variant="secondary"
                            label={copiedToken ? "Copied" : t("settings.mcpCopyToken")}
                            icon={
                              copiedToken ? (
                                <Check className="h-3.5 w-3.5" />
                              ) : (
                                <Copy className="h-3.5 w-3.5" />
                              )
                            }
                            onClick={() => {
                              void navigator.clipboard?.writeText(revealedToken).catch(() => {});
                              setCopiedToken(true);
                              window.setTimeout(() => setCopiedToken(false), 1600);
                            }}
                          />
                        }
                      />
                    )}

                    {apiTokens.length === 0 ? (
                      <div className="rounded-lg border border-border/70 py-4">
                        <EmptyState
                          title={t("settings.mcpTokensEmpty")}
                          isCompact
                        />
                      </div>
                    ) : (
                      <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                          <thead className="border-b border-border/70 text-muted-foreground">
                            <tr>
                              <th className="py-2 pr-4 font-medium">{t("settings.mcpColName")}</th>
                              <th className="py-2 pr-4 font-medium">{t("settings.mcpColPrefix")}</th>
                              <th className="py-2 pr-4 font-medium">{t("settings.mcpColLastUsed")}</th>
                              <th className="py-2 pr-4 font-medium">{t("settings.mcpColStatus")}</th>
                              <th className="py-2 text-right font-medium" />
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border/60">
                            {apiTokens.map((tok) => (
                              <tr key={tok.id}>
                                <td className="py-2.5 pr-4 font-medium text-foreground">
                                  {tok.name}
                                </td>
                                <td className="py-2.5 pr-4 font-mono-code text-muted-foreground">
                                  {tok.token_prefix}...
                                </td>
                                <td className="py-2.5 pr-4 font-mono-code text-muted-foreground">
                                  {tok.last_used_at
                                    ? new Date(tok.last_used_at).toLocaleString()
                                    : t("settings.mcpNeverUsed")}
                                </td>
                                <td className="py-2.5 pr-4">
                                  <Badge
                                    variant={tok.active ? "success" : "error"}
                                    label={
                                      tok.active
                                        ? t("settings.mcpStatusActive")
                                        : t("settings.mcpStatusRevoked")
                                    }
                                  />
                                </td>
                                <td className="py-2.5 text-right">
                                  {tok.active && (
                                    <Button
                                      size="sm"
                                      variant="ghost"
                                      label={t("settings.mcpRevokeBtn")}
                                      onClick={async () => {
                                        await api.revokeApiToken(tok.id);
                                        await loadApiTokens();
                                        toast.success(t("toast.apiTokenRevoked"));
                                      }}
                                    />
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </Section>

                <Section variant="transparent" padding={5}>
                  <div className="space-y-4">
                    <CodeBlock
                      title={t("settings.mcpSnippetTitle")}
                      language="json"
                      code={mcpConfigJson}
                      hasCopyButton
                    />
                    <CodeBlock
                      title={t("settings.mcpHookTitle")}
                      language="bash"
                      code={installHookCommand}
                      hasCopyButton
                    />
                  </div>
                </Section>
              </div>
            )}

            {/* ── SECTION 4: MEMBERS & ACCESS (Community mode only) ── */}
            {effectiveSection === "members" && !isSolo && (
              <AdminUsersView
                users={adminUsers}
                repositories={repositories}
                currentUser={currentUser}
                enableDevAuth={enableDevAuth}
                busyUserId={
                  busyAction?.startsWith("role-")
                    ? busyAction.replace("role-", "")
                    : null
                }
                onUpdateRole={onUpdateUserRole}
                onSyncPermissions={onSyncUserPermissions}
              />
            )}

            {/* ── SECTION 5: SANDBOXES, PACKS, RETENTION & AUDIT LOG ── */}
            {effectiveSection === "ops" && (
              <div className="mx-auto max-w-[860px] px-6 py-4">
                <Section variant="transparent" dividers={["bottom"]} padding={5}>
                  <div className="space-y-3">
                    <div className="flex items-center justify-between gap-3">
                      <div className="flex items-center gap-2">
                        <Box className="h-4 w-4 text-[var(--ai-accent)]" />
                        <Heading level={4} weight="semibold">
                          {t("settings.workspacesSection", { count: activeWorkspaces.length })}
                        </Heading>
                      </div>
                      <Button
                        size="sm"
                        variant="secondary"
                        label={t("settings.reapExpired")}
                        onClick={onReapExpiredWorkspaces}
                      />
                    </div>
                    {activeWorkspaces.length === 0 ? (
                      <div className="py-5 text-center text-xs text-muted-foreground">
                        {t("settings.noWorkspaces")}
                      </div>
                    ) : (
                      <div className="divide-y divide-border/60">
                        {activeWorkspaces.map((ws) => (
                          <div
                            key={ws.id}
                            className="flex flex-wrap items-center justify-between gap-3 py-2.5 text-xs"
                          >
                            <div className="flex items-center gap-2.5">
                              <StatusDot
                                variant={
                                  workspaceTone(ws.status) === "emerald"
                                    ? "success"
                                    : "warning"
                                }
                                label={ws.status}
                              />
                              <span className="font-mono-code font-medium text-foreground">
                                PR #{ws.pr_number}
                              </span>
                              <span className="font-mono-code text-muted-foreground">
                                TTL {formatCountdown(ws.remaining_ttl_seconds, locale)}
                              </span>
                            </div>
                            <Button
                              size="sm"
                              variant="destructive"
                              label={t("studio.destroy")}
                              icon={<Trash2 className="h-3.5 w-3.5" />}
                              onClick={() => onDestroyWorkspace(ws.id)}
                            />
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </Section>

                <Section variant="transparent" dividers={["bottom"]} padding={5}>
                  <div className="space-y-3">
                    <div className="flex items-center gap-2">
                      <Layers className="h-4 w-4 text-[var(--ai-accent)]" />
                      <Heading level={4} weight="semibold">
                        {t("settings.packsSection", { count: packs.length })}
                      </Heading>
                    </div>
                    <div className="divide-y divide-border/60">
                      {packs.map((pk) => (
                        <div
                          key={pk.id}
                          className="flex items-center justify-between gap-3 py-2.5 text-xs"
                        >
                          <div>
                            <div className="font-mono-code font-medium text-foreground">
                              {pk.name} ({pk.id})
                            </div>
                            <div className="text-muted-foreground">{pk.description}</div>
                          </div>
                          <Badge variant="neutral" label={`${pk.skills.length} skills`} />
                        </div>
                      ))}
                    </div>
                  </div>
                </Section>

                <Section variant="transparent" dividers={["bottom"]} padding={5}>
                  <div className="space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex items-center gap-2">
                        <Database className="h-4 w-4 text-[var(--ai-accent)]" />
                        <Heading level={4} weight="semibold">
                          {t("settings.retentionTitle")}
                        </Heading>
                      </div>
                      <Button
                        size="sm"
                        variant="secondary"
                        label={pruningData ? t("settings.pruning") : t("settings.pruneNowBtn")}
                        icon={<Trash2 className="h-3.5 w-3.5" />}
                        isLoading={pruningData}
                        onClick={async () => {
                          setPruningData(true);
                          try {
                            const res = await api.pruneRetentionData();
                            toast.success(
                              t("settings.pruneDone", {
                                traces: res.result.trace_events_deleted,
                                deliveries: res.result.notification_deliveries_deleted,
                                patrols: res.result.patrol_reports_deleted,
                                diffs: res.result.review_diffs_cleared,
                              })
                            );
                          } catch (err) {
                            toast.error(t("toast.opFail", { err: (err as Error).message }));
                          } finally {
                            setPruningData(false);
                          }
                        }}
                      />
                    </div>
                    <div className="flex items-end gap-2.5">
                      <div className="w-56">
                        <TextInput
                          label={t("settings.retentionDaysLabel")}
                          size="sm"
                          value={retentionDays}
                          onChange={setRetentionDays}
                          width="100%"
                        />
                      </div>
                      <Button
                        size="sm"
                        variant="primary"
                        label={t("settings.saveSettings")}
                        onClick={() =>
                          onSaveSettings({
                            retention_days: Math.max(
                              7,
                              Math.min(3650, Number(retentionDays || "90"))
                            ),
                          })
                        }
                      />
                    </div>
                  </div>
                </Section>

                <Section variant="transparent" padding={5}>
                  <div className="space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex items-center gap-2">
                        <ShieldCheck className="h-4 w-4 text-[var(--tone-emerald-fg)]" />
                        <Heading level={4} weight="semibold">
                          {t("settings.auditTitle")}
                        </Heading>
                      </div>
                      <div className="flex items-center gap-2">
                        <div className="w-48">
                          <Selector
                            label={t("settings.auditColAction")}
                            isLabelHidden
                            size="sm"
                            value={auditActionFilter || "__all__"}
                            onChange={(val) =>
                              setAuditActionFilter(!val || val === "__all__" ? "" : val)
                            }
                            options={[
                              { value: "__all__", label: t("settings.auditAllActions") },
                              { value: "SETTINGS_UPDATED", label: "SETTINGS_UPDATED" },
                              { value: "REPO_ADDED", label: "REPO_ADDED" },
                              { value: "USER_ROLE_UPDATED", label: "USER_ROLE_UPDATED" },
                              { value: "RETENTION_PRUNED", label: "RETENTION_PRUNED" },
                              { value: "PR_APPROVED", label: "PR_APPROVED" },
                              { value: "PR_MERGED", label: "PR_MERGED" },
                              { value: "api_token.create", label: "api_token.create" },
                              { value: "api_token.revoke", label: "api_token.revoke" },
                            ]}
                          />
                        </div>
                        <Button
                          size="sm"
                          variant="secondary"
                          label={t("settings.auditExportCsv")}
                          icon={<Download className="h-3.5 w-3.5" />}
                          onClick={() =>
                            void api
                              .downloadAuditLogsExport("csv", auditActionFilter || null)
                              .catch((err) =>
                                toast.error(
                                  t("settings.auditExportFail", {
                                    err: (err as Error).message,
                                  })
                                )
                              )
                          }
                        />
                        <Button
                          size="sm"
                          variant="secondary"
                          label={t("settings.auditExportJsonl")}
                          icon={<Download className="h-3.5 w-3.5" />}
                          onClick={() =>
                            void api
                              .downloadAuditLogsExport("jsonl", auditActionFilter || null)
                              .catch((err) =>
                                toast.error(
                                  t("settings.auditExportFail", {
                                    err: (err as Error).message,
                                  })
                                )
                              )
                          }
                        />
                      </div>
                    </div>

                    {auditLogs.length === 0 ? (
                      <div className="py-6 text-center text-xs text-muted-foreground">
                        {t("settings.auditEmpty")}
                      </div>
                    ) : (
                      <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                          <thead className="border-b border-border/70 text-muted-foreground">
                            <tr>
                              <th className="py-2 pr-4 font-medium">{t("settings.auditColTime")}</th>
                              <th className="py-2 pr-4 font-medium">{t("settings.auditColActor")}</th>
                              <th className="py-2 pr-4 font-medium">{t("settings.auditColAction")}</th>
                              <th className="py-2 font-medium">{t("settings.auditColSummary")}</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border/60">
                            {auditLogs.slice(0, 30).map((log) => (
                              <tr key={log.id}>
                                <td className="whitespace-nowrap py-2 pr-4 font-mono-code text-muted-foreground">
                                  {new Date(log.created_at).toLocaleString()}
                                </td>
                                <td className="py-2 pr-4 font-mono-code text-foreground">
                                  @{log.actor_login}
                                </td>
                                <td className="py-2 pr-4 font-mono-code text-foreground">
                                  {log.action}
                                </td>
                                <td className="py-2 font-mono-code text-muted-foreground">
                                  {log.summary ||
                                    `${log.resource_type}${log.resource_id ? `:${log.resource_id}` : ""}`}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </Section>
              </div>
            )}
          </div>
        </LayoutContent>
      }
    />
  );
}
