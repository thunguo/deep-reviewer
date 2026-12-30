"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Bell,
  BookOpen,
  Box,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Cpu,
  Database,
  DollarSign,
  Download,
  FolderGit2,
  KeyRound,
  Layers,
  Plus,
  RefreshCw,
  Send,
  ShieldCheck,
  Terminal,
  Trash2,
  Webhook,
  Zap,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useI18n, type I18nKey } from "@/lib/i18n";
import type { SettingsSectionId } from "@/lib/routes";
import { RepoProfileEditor } from "@/components/RepoProfileEditor";
import type {
  AuditLogItem,
  LLMProviderPresetItem,
  NotificationChannelItem,
  NotificationDeliveryItem,
  PersonalApiTokenItem,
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

const AGENT_ROLE_KEYS: { key: string; labelKey: I18nKey }[] = [
  { key: "chief_reviewer", labelKey: "settings.role.chief_reviewer" },
  { key: "invariant_reviewer", labelKey: "settings.role.invariant_reviewer" },
  { key: "static_auditor", labelKey: "settings.role.static_auditor" },
  { key: "e2e_engineer", labelKey: "settings.role.e2e_engineer" },
  { key: "conflict_specialist", labelKey: "settings.role.conflict_specialist" },
  { key: "rubric_grader", labelKey: "settings.role.rubric_grader" },
];

interface SettingsConsoleProps {
  repositories: RepositoryItem[];
  packs: SkillPackItem[];
  workspaces: WorkspaceItem[];
  settings?: TenantSettingsData;
  activeSection?: SettingsSectionId;
  onSelectSection?: (section: SettingsSectionId) => void;
  onOpenRulesForRepo?: (repoId: string) => void;
  busyAction: string | null;
  onAddRepo: (
    fullName: string,
    options?: {
      cloneUrl?: string;
      forgeType?: "github" | "gitlab";
      forgeApiBaseUrl?: string;
      reviewLanguage?: "auto" | "en" | "zh";
      sandboxMode?: "auto" | "custom_image" | "readonly_no_sandbox";
    }
  ) => void;
  onUpdateRepo?: (repoId: string, payload: Record<string, unknown>) => void;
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
  activeSection,
  onSelectSection,
  onOpenRulesForRepo,
  busyAction,
  onAddRepo,
  onUpdateRepo,
  onDeleteRepo,
  onSaveSettings,
  onDestroyWorkspace,
  onReapExpiredWorkspaces,
}: SettingsConsoleProps) {
  const { locale, t } = useI18n();
  const [internalSection, setInternalSection] = useState<SettingsSectionId>(
    activeSection || "ai"
  );
  const currentSection: SettingsSectionId = activeSection || internalSection;
  const setSection = (sec: SettingsSectionId) => {
    setInternalSection(sec);
    onSelectSection?.(sec);
  };

  const [presets, setPresets] = useState<LLMProviderPresetItem[]>([]);
  const [channels, setChannels] = useState<NotificationChannelItem[]>([]);
  const [deliveries, setDeliveries] = useState<NotificationDeliveryItem[]>([]);
  const [deliveriesLoading, setDeliveriesLoading] = useState(false);
  const [newChName, setNewChName] = useState("");
  const [newChType, setNewChType] = useState<
    "slack" | "discord" | "feishu" | "telegram" | "webhook"
  >("slack");
  const [newChUrl, setNewChUrl] = useState("");
  const [newChSecret, setNewChSecret] = useState("");
  const [channelBusy, setChannelBusy] = useState<string | null>(null);
  const [newRepoName, setNewRepoName] = useState("");
  const [newRepoForgeType, setNewRepoForgeType] = useState<"github" | "gitlab">("github");
  const [newRepoForgeUrl, setNewRepoForgeUrl] = useState("");
  const [newRepoReviewLang, setNewRepoReviewLang] = useState<"auto" | "en" | "zh">("auto");
  const [newRepoSandboxMode, setNewRepoSandboxMode] = useState<
    "auto" | "custom_image" | "readonly_no_sandbox"
  >("auto");

  const [providerPreset, setProviderPreset] = useState("custom");
  const [llmTier, setLlmTier] = useState<"economy" | "balanced" | "deep">("balanced");
  const [llmBaseUrl, setLlmBaseUrl] = useState("");
  const [llmApiKey, setLlmApiKey] = useState("");
  const [fallbackPreset, setFallbackPreset] = useState("");
  const [fallbackBaseUrl, setFallbackBaseUrl] = useState("");
  const [fallbackApiKey, setFallbackApiKey] = useState("");
  const [fallbackTier, setFallbackTier] = useState<"economy" | "balanced" | "deep">("balanced");
  const [retentionDays, setRetentionDays] = useState("90");
  const [pruningData, setPruningData] = useState(false);
  const [auditLogs, setAuditLogs] = useState<AuditLogItem[]>([]);
  const [auditActionFilter, setAuditActionFilter] = useState("");
  const [auditLoading, setAuditLoading] = useState(false);
  const [apiTokens, setApiTokens] = useState<PersonalApiTokenItem[]>([]);
  const [newTokenName, setNewTokenName] = useState("");
  const [newTokenExpiry, setNewTokenExpiry] = useState("");
  const [tokenBusy, setTokenBusy] = useState<string | null>(null);
  const [revealedToken, setRevealedToken] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [dailyBudget, setDailyBudget] = useState("");
  const [monthlyBudget, setMonthlyBudget] = useState("");
  const [contributorLimit, setContributorLimit] = useState("3");
  const [patrolCron, setPatrolCron] = useState("0 9 * * *");
  const [langfuseEnabled, setLangfuseEnabled] = useState(false);
  const [langsmithEnabled, setLangsmithEnabled] = useState(false);
  const [modelOverrides, setModelOverrides] = useState<Record<string, string>>({});
  const [showAdvancedRoles, setShowAdvancedRoles] = useState(false);
  const [testingLlm, setTestingLlm] = useState(false);
  const [llmTestFeedback, setLlmTestFeedback] = useState<{
    ok: boolean;
    text: string;
  } | null>(null);
  const [expandedPackId, setExpandedPackId] = useState<string | null>(null);
  const [expandedRepoAdvancedId, setExpandedRepoAdvancedId] = useState<string | null>(null);
  const [repoQuotaDrafts, setRepoQuotaDrafts] = useState<Record<string, string>>({});
  const [repoSecretDrafts, setRepoSecretDrafts] = useState<Record<string, string>>({});
  const [rotatingWebhookRepoId, setRotatingWebhookRepoId] = useState<string | null>(null);
  const [revealedWebhookSecret, setRevealedWebhookSecret] = useState<{
    repoId: string;
    secret: string;
  } | null>(null);
  const [editingProfileRepo, setEditingProfileRepo] = useState<{
    id: string;
    fullName: string;
  } | null>(null);

  const loadAuditLogs = useCallback(async (actionFilter = "") => {
    setAuditLoading(true);
    try {
      const res = await api.listAuditLogs(actionFilter || null, 80);
      setAuditLogs(res.logs || []);
    } catch {
      // Ignore quietly if non-admin
    } finally {
      setAuditLoading(false);
    }
  }, []);

  const loadApiTokens = useCallback(async () => {
    try {
      const res = await api.listApiTokens();
      setApiTokens(res.tokens || []);
    } catch {
      // Ignore quietly if unauthenticated
    }
  }, []);

  const loadDeliveries = useCallback(async () => {
    setDeliveriesLoading(true);
    try {
      const res = await api.listNotificationDeliveries();
      setDeliveries(res.deliveries || []);
    } catch {
      // non-fatal
    } finally {
      setDeliveriesLoading(false);
    }
  }, []);

  useEffect(() => {
    api
      .listLLMPresets()
      .then((res) => setPresets(res.presets))
      .catch(() => {});
    api
      .listNotificationChannels()
      .then((res) => setChannels(res.channels))
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (currentSection === "notifications") {
      void loadDeliveries();
    }
    if (currentSection === "sandboxes") {
      void loadAuditLogs(auditActionFilter);
      void loadApiTokens();
    }
  }, [currentSection, auditActionFilter, loadAuditLogs, loadApiTokens, loadDeliveries]);

  async function handleCopyText(key: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      toast.success(t("settings.mcpCopied"));
      window.setTimeout(() => {
        setCopiedKey((prev) => (prev === key ? null : prev));
      }, 2000);
    } catch {
      toast.error(t("toast.opFail", { err: "Clipboard unavailable" }));
    }
  }

  async function handleRotateWebhookSecret(repoId: string) {
    setRotatingWebhookRepoId(repoId);
    try {
      const res = await api.rotateRepoWebhookSecret(repoId, true);
      setRevealedWebhookSecret({ repoId, secret: res.webhook_secret });
      toast.success(t("toast.webhookSecretRotated"));
      if (onUpdateRepo) {
        // Trigger parent repository list refresh so `has_webhook_secret` & `webhook_enabled` stay in sync
        await onUpdateRepo(repoId, { webhook_enabled: true });
      }
    } catch (err) {
      toast.error(t("toast.opFail", { err: (err as Error).message }));
    } finally {
      setRotatingWebhookRepoId(null);
    }
  }

  async function handleCreateApiToken() {
    if (!newTokenName.trim()) return;
    setTokenBusy("create");
    try {
      const res = await api.createApiToken({
        name: newTokenName.trim(),
        expires_in_days: newTokenExpiry ? Number(newTokenExpiry) : null,
      });
      setRevealedToken(res.token);
      setNewTokenName("");
      toast.success(t("toast.apiTokenCreated"));
      await loadApiTokens();
      void loadAuditLogs(auditActionFilter);
    } catch (err) {
      toast.error(t("toast.opFail", { err: (err as Error).message }));
    } finally {
      setTokenBusy(null);
    }
  }

  async function handleRevokeApiToken(tokenId: string) {
    setTokenBusy(tokenId);
    try {
      await api.revokeApiToken(tokenId);
      toast.success(t("toast.apiTokenRevoked"));
      await loadApiTokens();
      void loadAuditLogs(auditActionFilter);
    } catch (err) {
      toast.error(t("toast.opFail", { err: (err as Error).message }));
    } finally {
      setTokenBusy(null);
    }
  }

  const workbenchOrigin =
    typeof window !== "undefined" ? window.location.origin : "http://localhost:3000";
  const mcpConfigJson = JSON.stringify(
    {
      mcpServers: {
        deepreviewer: {
          command: "deepreviewer",
          args: ["mcp"],
          env: {
            DEEPREVIEWER_URL: workbenchOrigin,
            DEEPREVIEWER_API_TOKEN: revealedToken || "<YOUR_DRV_TOKEN>",
          },
        },
      },
    },
    null,
    2
  );
  const installHookCommand = "deepreviewer install-hooks --hook pre-commit --fail-on p0";

  async function handlePruneRetention() {
    setPruningData(true);
    try {
      const res = await api.pruneRetentionData();
      const r = res.result;
      toast.success(
        t("settings.pruneDone", {
          traces: r.trace_events_deleted,
          deliveries: r.notification_deliveries_deleted,
          patrols: r.patrol_reports_deleted,
          diffs: r.review_diffs_cleared,
        })
      );
      void loadAuditLogs(auditActionFilter);
    } catch (err) {
      toast.error(t("toast.opFail", { err: (err as Error).message }));
    } finally {
      setPruningData(false);
    }
  }

  async function handleCreateChannel() {
    if (!newChName.trim() || !newChUrl.trim()) return;
    setChannelBusy("create");
    try {
      const res = await api.createNotificationChannel({
        name: newChName.trim(),
        channel_type: newChType,
        target_url: newChUrl.trim(),
        signing_secret: newChSecret.trim() || undefined,
      });
      setChannels((prev) => [res.channel, ...prev]);
      setNewChName("");
      setNewChUrl("");
      setNewChSecret("");
      toast.success(t("settings.channelAdded", { name: res.channel.name }));
    } catch (err) {
      toast.error(t("toast.addFail", { err: (err as Error).message }));
    } finally {
      setChannelBusy(null);
    }
  }

  async function handleTestChannel(channelId: string) {
    setChannelBusy(`test-${channelId}`);
    try {
      const res = await api.testNotificationChannel(channelId);
      if (res.ok) {
        toast.success(
          t("settings.channelTestOk", { status: res.delivery.http_status || 200 })
        );
      } else {
        toast.error(res.delivery.error_message || t("settings.channelTestFail"));
      }
      void loadDeliveries();
    } catch (err) {
      toast.error(t("toast.opFail", { err: (err as Error).message }));
    } finally {
      setChannelBusy(null);
    }
  }

  async function handleDeleteChannel(channelId: string) {
    setChannelBusy(`del-${channelId}`);
    try {
      await api.deleteNotificationChannel(channelId);
      setChannels((prev) => prev.filter((c) => c.id !== channelId));
      toast.success(t("settings.channelDeleted"));
    } catch (err) {
      toast.error(t("toast.deleteFail", { err: (err as Error).message }));
    } finally {
      setChannelBusy(null);
    }
  }

  useEffect(() => {
    if (settings) {
      setProviderPreset(settings.llm_provider_preset || "custom");
      setLlmTier(settings.llm_tier || "balanced");
      setLlmBaseUrl(settings.llm_base_url || settings.sub2api_base_url || "");
      setPatrolCron(settings.default_patrol_cron);
      setLangfuseEnabled(settings.langfuse_enabled);
      setLangsmithEnabled(settings.langsmith_enabled);
      setModelOverrides(settings.model_overrides || {});
      setDailyBudget(
        settings.daily_budget_usd != null ? String(settings.daily_budget_usd) : ""
      );
      setMonthlyBudget(
        settings.monthly_budget_usd != null ? String(settings.monthly_budget_usd) : ""
      );
      setContributorLimit(
        settings.contributor_daily_review_limit != null
          ? String(settings.contributor_daily_review_limit)
          : "3"
      );
      setFallbackPreset(settings.fallback_llm_provider_preset || "");
      setFallbackBaseUrl(settings.fallback_llm_base_url || "");
      setFallbackTier(settings.fallback_llm_tier || "balanced");
      setRetentionDays(
        settings.retention_days != null ? String(settings.retention_days) : "90"
      );
    }
  }, [settings]);

  const activeWorkspaces = workspaces.filter((w) => w.status !== "DESTROYED");

  function handleSelectPreset(id: string) {
    setProviderPreset(id);
    setLlmTestFeedback(null);
    const found = presets.find((p) => p.id === id);
    if (found) {
      if (found.default_base_url) setLlmBaseUrl(found.default_base_url);
      if (found.tiers?.[llmTier]) setModelOverrides(found.tiers[llmTier]);
    }
  }

  function handleSelectTier(tier: "economy" | "balanced" | "deep") {
    setLlmTier(tier);
    const found = presets.find((p) => p.id === providerPreset);
    if (found?.tiers?.[tier]) {
      setModelOverrides(found.tiers[tier]);
    }
  }

  async function handleTestConnectivity() {
    setTestingLlm(true);
    setLlmTestFeedback(null);
    try {
      const res = await api.testLLMConnectivity({
        provider_preset: providerPreset,
        base_url: llmBaseUrl.trim() || undefined,
        api_key: llmApiKey.trim(),
      });
      setLlmTestFeedback({
        ok: res.ok,
        text: res.ok
          ? t("onboarding.testSuccess", { ms: res.latency_ms })
          : res.detail,
      });
    } catch (e) {
      setLlmTestFeedback({ ok: false, text: (e as Error).message });
    } finally {
      setTestingLlm(false);
    }
  }

  const budget = settings?.budget_snapshot;

  const navItems: {
    id: SettingsSectionId;
    label: string;
    icon: typeof Cpu;
    badge?: number;
  }[] = [
    { id: "ai", label: t("settings.navAi"), icon: Cpu },
    {
      id: "repos",
      label: t("settings.navRepos"),
      icon: FolderGit2,
      badge: repositories.length,
    },
    {
      id: "notifications",
      label: t("settings.navNotifications"),
      icon: Bell,
      badge: channels.length || undefined,
    },
    {
      id: "sandboxes",
      label: t("settings.navSandboxes"),
      icon: Box,
      badge: activeWorkspaces.length || undefined,
    },
    {
      id: "packs",
      label: t("settings.navPacks"),
      icon: Layers,
      badge: packs.length || undefined,
    },
  ];

  return (
    <div className="mx-auto max-w-[1160px] px-6 py-7 lg:px-8">
      {/* Page Header */}
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-foreground">
          {t("settings.title")}
        </h1>
        {settings?.deployment_mode && (
          <QuietBadge tone="cobalt">
            {settings.deployment_mode === "solo"
              ? t("settings.modeSolo")
              : t("settings.modeCommunity")}
          </QuietBadge>
        )}
      </div>

      {/* 2-Column Sub-Navigated Settings Architecture */}
      <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
        <nav
          aria-label={t("settings.title")}
          className="flex shrink-0 gap-1 overflow-x-auto pb-1 lg:sticky lg:top-6 lg:w-52 lg:flex-col lg:overflow-visible lg:pb-0"
        >
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = currentSection === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setSection(item.id)}
                className={`flex h-9 shrink-0 items-center justify-between gap-2.5 rounded-lg px-3 text-[13.5px] font-medium transition-colors cursor-pointer lg:w-full ${
                  active
                    ? "bg-accent text-foreground"
                    : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon
                    className={`h-4 w-4 shrink-0 ${
                      active ? "text-foreground" : "text-muted-foreground"
                    }`}
                  />
                  <span className="whitespace-nowrap">{item.label}</span>
                </span>
                {typeof item.badge === "number" && (
                  <span className="font-mono-code tabular-nums text-xs text-muted-foreground">
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="min-w-0 flex-1 space-y-6">
          {/* SECTION 1: AI Models & Budgets */}
          {currentSection === "ai" && (
            <section className="surface-card space-y-5 rounded-xl p-6">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
                <div>
                  <h2 className="text-base font-semibold text-foreground">
                    {t("settings.llmSection")}
                  </h2>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {t("settings.sectionAiDesc")}
                  </p>
                </div>
                <QuietBadge
                  tone={
                    settings?.has_custom_llm_key || settings?.has_platform_sub2api_key
                      ? "emerald"
                      : "neutral"
                  }
                >
                  {settings?.has_custom_llm_key
                    ? t("settings.keyEncrypted")
                    : settings?.has_platform_sub2api_key
                      ? t("settings.keyEnv")
                      : t("settings.keyNone")}
                </QuietBadge>
              </div>

              {/* Provider Preset Pills */}
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
                {(presets.length > 0
                  ? presets
                  : [
                      { id: "openai", name: "OpenAI" },
                      { id: "anthropic", name: "Anthropic" },
                      { id: "gemini", name: "Gemini" },
                      { id: "deepseek", name: "DeepSeek" },
                      { id: "openrouter", name: "OpenRouter" },
                      { id: "ollama", name: "Ollama" },
                      { id: "custom", name: "Custom" },
                    ]
                ).map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => handleSelectPreset(p.id)}
                    className={`rounded-lg border px-2.5 py-2 text-center text-xs font-medium transition-colors cursor-pointer ${
                      providerPreset === p.id
                        ? "border-[var(--ai-accent)] bg-accent text-foreground"
                        : "border-border bg-card text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {p.name.split(" ")[0]}
                  </button>
                ))}
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                <div>
                  <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                    LLM Base URL
                  </label>
                  <Input
                    value={llmBaseUrl}
                    onChange={(e) => setLlmBaseUrl(e.target.value)}
                    placeholder="https://api.openai.com/v1"
                    className="h-9 font-mono-code text-[13px]"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                    API Key
                  </label>
                  <div className="flex gap-2">
                    <Input
                      type="password"
                      value={llmApiKey}
                      onChange={(e) => setLlmApiKey(e.target.value)}
                      placeholder={t("settings.apiKeyKeepPlaceholder")}
                      className="h-9 flex-1 font-mono-code text-[13px]"
                    />
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      disabled={testingLlm}
                      onClick={handleTestConnectivity}
                    >
                      <Zap className="h-3.5 w-3.5" />
                      <span>{testingLlm ? t("common.testing") : t("common.test")}</span>
                    </Button>
                  </div>
                </div>

                <div>
                  <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                    {t("settings.patrolCron")}
                  </label>
                  <Input
                    value={patrolCron}
                    onChange={(e) => setPatrolCron(e.target.value)}
                    className="h-9 font-mono-code text-[13px]"
                  />
                </div>
              </div>

              {llmTestFeedback && (
                <div
                  className={`rounded-lg border px-3 py-2 text-xs ${
                    llmTestFeedback.ok
                      ? "border-[var(--tone-emerald)]/40 text-[var(--tone-emerald-fg)]"
                      : "border-[var(--tone-rose)]/40 text-[var(--tone-rose-fg)]"
                  }`}
                >
                  {llmTestFeedback.text}
                </div>
              )}

              {/* 3-Tier Quick Routing Selector */}
              <div className="grid grid-cols-3 gap-2.5">
                {(
                  [
                    {
                      id: "economy",
                      label: t("onboarding.tierEconomy"),
                      hint: t("onboarding.tierEconomyHint"),
                    },
                    {
                      id: "balanced",
                      label: t("onboarding.tierBalanced"),
                      hint: t("onboarding.tierBalancedHint"),
                    },
                    {
                      id: "deep",
                      label: t("onboarding.tierDeep"),
                      hint: t("onboarding.tierDeepHint"),
                    },
                  ] as const
                ).map((tier) => (
                  <button
                    key={tier.id}
                    type="button"
                    onClick={() => handleSelectTier(tier.id)}
                    className={`rounded-lg border px-3 py-2.5 text-left transition-colors cursor-pointer ${
                      llmTier === tier.id
                        ? "border-[var(--ai-accent)] bg-accent"
                        : "border-border bg-card hover:bg-accent/50"
                    }`}
                  >
                    <div className="text-xs font-semibold text-foreground">
                      {tier.label}
                    </div>
                    <div className="mt-0.5 text-[11px] text-muted-foreground">
                      {tier.hint}
                    </div>
                  </button>
                ))}
              </div>

              {/* Budget & Contributor Quota Guardrails */}
              <div className="space-y-3 border-t border-border pt-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-[13px] font-medium text-foreground">
                    <DollarSign className="h-4 w-4 text-[var(--ai-accent)]" />
                    <span>{t("settings.budgetSection")}</span>
                  </div>
                  {budget && (
                    <span className="font-mono-code tabular-nums text-xs text-muted-foreground">
                      {t("settings.budgetSpentSummary", {
                        daily: budget.daily_spent_usd.toFixed(4),
                        monthly: budget.monthly_spent_usd.toFixed(4),
                      })}
                    </span>
                  )}
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div>
                    <label className="mb-1 block text-xs text-muted-foreground">
                      {t("settings.dailyBudget")}
                    </label>
                    <Input
                      value={dailyBudget}
                      onChange={(e) => setDailyBudget(e.target.value)}
                      placeholder={t("settings.dailyBudgetPlaceholder")}
                      className="h-8.5 font-mono-code text-xs"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-muted-foreground">
                      {t("settings.monthlyBudget")}
                    </label>
                    <Input
                      value={monthlyBudget}
                      onChange={(e) => setMonthlyBudget(e.target.value)}
                      placeholder={t("settings.monthlyBudgetPlaceholder")}
                      className="h-8.5 font-mono-code text-xs"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-muted-foreground">
                      {t("settings.contributorLimit")}
                    </label>
                    <Input
                      value={contributorLimit}
                      onChange={(e) => setContributorLimit(e.target.value)}
                      className="h-8.5 font-mono-code text-xs"
                    />
                  </div>
                </div>
              </div>

              {/* Secondary Fallback LLM Channel (Failover) */}
              <div className="space-y-3 border-t border-border pt-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2 text-[13px] font-medium text-foreground">
                      <ShieldCheck className="h-4 w-4 text-[var(--tone-emerald-fg)]" />
                      <span>{t("settings.fallbackTitle")}</span>
                    </div>
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      {t("settings.fallbackDesc")}
                    </p>
                  </div>
                  {settings?.has_fallback_llm_key && (
                    <QuietBadge tone="emerald">
                      {t("settings.fallbackKeySet")}
                    </QuietBadge>
                  )}
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  <label className="space-y-1">
                    <span className="block text-xs text-muted-foreground">
                      {t("settings.fallbackProvider")}
                    </span>
                    <select
                      value={fallbackPreset}
                      onChange={(e) => {
                        const val = e.target.value;
                        setFallbackPreset(val);
                        const found = presets.find((p) => p.id === val);
                        if (found?.default_base_url) {
                          setFallbackBaseUrl(found.default_base_url);
                        }
                      }}
                      className="h-8.5 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground"
                    >
                      <option value="">{t("settings.fallbackDisabled")}</option>
                      {(presets.length > 0
                        ? presets
                        : [
                            { id: "openai", name: "OpenAI" },
                            { id: "anthropic", name: "Anthropic" },
                            { id: "gemini", name: "Gemini" },
                            { id: "deepseek", name: "DeepSeek" },
                            { id: "openrouter", name: "OpenRouter" },
                            { id: "ollama", name: "Ollama" },
                            { id: "custom", name: "Custom" },
                          ]
                      ).map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name}
                        </option>
                      ))}
                    </select>
                  </label>

                  <label className="space-y-1">
                    <span className="block text-xs text-muted-foreground">
                      {t("settings.fallbackBaseUrl")}
                    </span>
                    <Input
                      disabled={!fallbackPreset}
                      value={fallbackBaseUrl}
                      onChange={(e) => setFallbackBaseUrl(e.target.value)}
                      placeholder="https://api.deepseek.com/v1"
                      className="h-8.5 font-mono-code text-xs"
                    />
                  </label>

                  <label className="space-y-1">
                    <span className="block text-xs text-muted-foreground">
                      {t("settings.fallbackApiKey")}
                    </span>
                    <Input
                      disabled={!fallbackPreset}
                      type="password"
                      value={fallbackApiKey}
                      onChange={(e) => setFallbackApiKey(e.target.value)}
                      placeholder={t("settings.fallbackKeyKeep")}
                      className="h-8.5 font-mono-code text-xs"
                    />
                  </label>

                  <label className="space-y-1">
                    <span className="block text-xs text-muted-foreground">
                      {t("settings.fallbackTier")}
                    </span>
                    <select
                      disabled={!fallbackPreset}
                      value={fallbackTier}
                      onChange={(e) =>
                        setFallbackTier(e.target.value as "economy" | "balanced" | "deep")
                      }
                      className="h-8.5 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground"
                    >
                      <option value="economy">{t("onboarding.tierEconomy")}</option>
                      <option value="balanced">{t("onboarding.tierBalanced")}</option>
                      <option value="deep">{t("onboarding.tierDeep")}</option>
                    </select>
                  </label>
                </div>
              </div>

              {/* Collapsible Advanced Per-Role Overrides */}
              <div>
                <button
                  type="button"
                  onClick={() => setShowAdvancedRoles((v) => !v)}
                  className="inline-flex items-center gap-1.5 text-[13px] font-medium text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  {showAdvancedRoles ? (
                    <ChevronDown className="h-4 w-4" />
                  ) : (
                    <ChevronRight className="h-4 w-4" />
                  )}
                  <span>
                    {showAdvancedRoles
                      ? t("settings.hideAdvancedRoles")
                      : t("settings.advancedRoles")}
                  </span>
                </button>

                {showAdvancedRoles && (
                  <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {AGENT_ROLE_KEYS.map((role) => (
                      <div key={role.key} className="space-y-1">
                        <label className="block text-xs text-muted-foreground">
                          {t(role.labelKey)}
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
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-4 border-t border-border pt-4">
                <div className="flex flex-wrap items-center gap-5 text-[13px]">
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <Checkbox
                      checked={langfuseEnabled}
                      onCheckedChange={(v) => setLangfuseEnabled(Boolean(v))}
                    />
                    <span>{t("settings.enableLangfuse")}</span>
                  </label>
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <Checkbox
                      checked={langsmithEnabled}
                      onCheckedChange={(v) => setLangsmithEnabled(Boolean(v))}
                    />
                    <span>{t("settings.enableLangsmith")}</span>
                  </label>
                </div>

                <Button
                  type="button"
                  variant="default"
                  disabled={busyAction === "save-settings"}
                  onClick={() => {
                    onSaveSettings({
                      llm_provider_preset: providerPreset,
                      llm_tier: llmTier,
                      llm_base_url: llmBaseUrl,
                      llm_api_key: llmApiKey.trim() || undefined,
                      default_patrol_cron: patrolCron,
                      model_overrides: modelOverrides,
                      daily_budget_usd: dailyBudget.trim() ? Number(dailyBudget) : 0,
                      monthly_budget_usd: monthlyBudget.trim()
                        ? Number(monthlyBudget)
                        : 0,
                      contributor_daily_review_limit: Number(contributorLimit || "3"),
                      fallback_llm_provider_preset: fallbackPreset,
                      fallback_llm_base_url: fallbackBaseUrl.trim() || undefined,
                      fallback_llm_api_key: fallbackApiKey.trim() || undefined,
                      fallback_llm_tier: fallbackTier,
                      retention_days: Math.max(7, Math.min(3650, Number(retentionDays || "90"))),
                      langfuse_enabled: langfuseEnabled,
                      langsmith_enabled: langsmithEnabled,
                    });
                    setLlmApiKey("");
                    setFallbackApiKey("");
                  }}
                >
                  {busyAction === "save-settings"
                    ? t("common.saving")
                    : t("settings.saveSettings")}
                </Button>
              </div>
            </section>
          )}

          {/* SECTION 2: Repositories Management (Structured 2-Tier Repo Cards) */}
          {currentSection === "repos" && (
            <section className="surface-card space-y-5 rounded-xl p-6">
              <div className="border-b border-border pb-4">
                <h2 className="text-base font-semibold text-foreground">
                  {t("settings.reposSection", { count: repositories.length })}
                </h2>
                <p className="mt-1 text-xs text-muted-foreground">
                  {t("settings.sectionReposDesc")}
                </p>
              </div>

              {/* Add Repository Bar (GitHub / GHES / GitLab CE/EE — clean 2-row grid, zero squeezed inputs) */}
              <div className="space-y-2.5 rounded-xl border border-border/70 bg-card/35 p-3.5">
                <div className="grid grid-cols-1 gap-2.5 md:grid-cols-12">
                  <select
                    aria-label="Forge Type"
                    value={newRepoForgeType}
                    onChange={(e) =>
                      setNewRepoForgeType(e.target.value as "github" | "gitlab")
                    }
                    className="h-9 rounded-md border border-border bg-background px-2.5 text-xs md:col-span-3"
                  >
                    <option value="github">{t("settings.forgeTypeGithub")}</option>
                    <option value="gitlab">{t("settings.forgeTypeGitlab")}</option>
                  </select>
                  <Input
                    value={newRepoName}
                    onChange={(e) => setNewRepoName(e.target.value)}
                    placeholder={
                      newRepoForgeType === "gitlab"
                        ? t("settings.gitlabRepoPlaceholder")
                        : t("settings.repoPlaceholder")
                    }
                    className="h-9 md:col-span-5"
                  />
                  <Input
                    value={newRepoForgeUrl}
                    onChange={(e) => setNewRepoForgeUrl(e.target.value)}
                    placeholder={
                      newRepoForgeType === "gitlab"
                        ? t("settings.gitlabUrlPlaceholder")
                        : t("settings.ghesPlaceholder")
                    }
                    className="h-9 font-mono-code text-xs md:col-span-4"
                  />
                </div>
                <div className="grid grid-cols-1 gap-2.5 md:grid-cols-12">
                  <select
                    value={newRepoReviewLang}
                    onChange={(e) =>
                      setNewRepoReviewLang(e.target.value as "auto" | "en" | "zh")
                    }
                    className="h-9 rounded-md border border-border bg-background px-2.5 text-xs md:col-span-4"
                  >
                    <option value="auto">{t("settings.reviewLangAutoLong")}</option>
                    <option value="en">{t("settings.reviewLangEnLong")}</option>
                    <option value="zh">{t("settings.reviewLangZhLong")}</option>
                  </select>
                  <select
                    value={newRepoSandboxMode}
                    onChange={(e) =>
                      setNewRepoSandboxMode(
                        e.target.value as "auto" | "custom_image" | "readonly_no_sandbox"
                      )
                    }
                    className="h-9 rounded-md border border-border bg-background px-2.5 text-xs md:col-span-5"
                  >
                    <option value="auto">{t("settings.sandboxAutoLong")}</option>
                    <option value="readonly_no_sandbox">
                      {t("settings.sandboxReadonlyLong")}
                    </option>
                    <option value="custom_image">{t("settings.sandboxCustomLong")}</option>
                  </select>
                  <Button
                    type="button"
                    variant="default"
                    className="h-9 md:col-span-3"
                    disabled={busyAction === "add-repo" || !newRepoName.trim()}
                    onClick={() => {
                      onAddRepo(newRepoName.trim(), {
                        forgeType: newRepoForgeType,
                        forgeApiBaseUrl: newRepoForgeUrl.trim() || undefined,
                        reviewLanguage: newRepoReviewLang,
                        sandboxMode: newRepoSandboxMode,
                      });
                      setNewRepoName("");
                      setNewRepoForgeUrl("");
                    }}
                  >
                    <Plus className="h-4 w-4" />
                    <span>{t("common.add")}</span>
                  </Button>
                </div>
              </div>

              {/* Structured Repository Rows */}
              <div className="divide-y divide-border overflow-hidden rounded-xl border border-border">
                {repositories.map((r) => (
                  <div key={r.id} className="space-y-3.5 px-5 py-4">
                    {/* Tier 1: Identity & Primary Actions */}
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex flex-wrap items-center gap-2.5">
                        <FolderGit2 className="h-4 w-4 text-[var(--ai-accent)]" />
                        <span className="font-mono-code text-sm font-semibold text-foreground">
                          {r.full_name}
                        </span>
                        <QuietBadge
                          tone={r.forge_type === "gitlab" ? "amber" : "neutral"}
                          className="font-mono-code uppercase"
                        >
                          {r.forge_type === "gitlab" ? "GitLab" : "GitHub"}
                        </QuietBadge>
                        <QuietBadge
                          tone={r.pack_id !== "generic" ? "cobalt" : "neutral"}
                          className="font-mono-code"
                        >
                          {r.pack_id}
                        </QuietBadge>
                        <span className="text-xs text-muted-foreground">
                          {t("settings.defaultBranch", { branch: r.default_branch })}
                        </span>
                      </div>

                      <div className="flex items-center gap-1.5">
                        {onUpdateRepo && (
                          <Button
                            type="button"
                            variant={
                              expandedRepoAdvancedId === r.id ? "secondary" : "outline"
                            }
                            size="xs"
                            aria-expanded={expandedRepoAdvancedId === r.id}
                            onClick={() => {
                              setExpandedRepoAdvancedId((prev) =>
                                prev === r.id ? null : r.id
                              );
                              setRepoQuotaDrafts((prev) => ({
                                ...prev,
                                [r.id]:
                                  prev[r.id] !== undefined
                                    ? prev[r.id]
                                    : r.contributor_daily_limit != null
                                      ? String(r.contributor_daily_limit)
                                      : "",
                              }));
                            }}
                          >
                            <Webhook className="h-3.5 w-3.5 text-muted-foreground" />
                            <span>{t("settings.repoAdvancedBtn")}</span>
                            {expandedRepoAdvancedId === r.id ? (
                              <ChevronDown className="h-3 w-3 text-muted-foreground" />
                            ) : (
                              <ChevronRight className="h-3 w-3 text-muted-foreground" />
                            )}
                          </Button>
                        )}

                        <Button
                          type="button"
                          variant="secondary"
                          size="xs"
                          onClick={() => {
                            if (onOpenRulesForRepo) {
                              onOpenRulesForRepo(r.id);
                            } else {
                              setEditingProfileRepo({ id: r.id, fullName: r.full_name });
                            }
                          }}
                        >
                          <BookOpen className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                          <span>{t("settings.repoConfigRules")}</span>
                        </Button>

                        {repositories.length > 1 && (
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            onClick={() => onDeleteRepo(r.id)}
                            aria-label={t("settings.removeRepoAria", {
                              repo: r.full_name,
                            })}
                          >
                            <Trash2 className="h-4 w-4 text-muted-foreground hover:text-[var(--tone-rose-fg)]" />
                          </Button>
                        )}
                      </div>
                    </div>

                    {/* Tier 2: Breathable 3-Column Controls Grid (zero select-label clipping) */}
                    {onUpdateRepo && (
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                        <label className="space-y-1">
                          <span className="block text-[11px] font-medium text-muted-foreground">
                            {t("settings.repoFieldLang")}
                          </span>
                          <select
                            value={r.review_language || "auto"}
                            onChange={(e) =>
                              onUpdateRepo(r.id, { review_language: e.target.value })
                            }
                            className="h-8 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground"
                          >
                            <option value="auto">{t("settings.reviewLangAuto")}</option>
                            <option value="en">{t("settings.reviewLangEn")}</option>
                            <option value="zh">{t("settings.reviewLangZh")}</option>
                          </select>
                        </label>

                        <label className="space-y-1">
                          <span className="block text-[11px] font-medium text-muted-foreground">
                            {t("settings.repoFieldSandbox")}
                          </span>
                          <select
                            value={r.sandbox_mode || "auto"}
                            onChange={(e) =>
                              onUpdateRepo(r.id, { sandbox_mode: e.target.value })
                            }
                            className="h-8 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground"
                          >
                            <option value="auto">{t("settings.sandboxAuto")}</option>
                            <option value="readonly_no_sandbox">
                              {t("settings.sandboxReadonly")}
                            </option>
                            <option value="custom_image">
                              {t("settings.sandboxCustom")}
                            </option>
                          </select>
                        </label>

                        <label className="space-y-1">
                          <span className="block text-[11px] font-medium text-muted-foreground">
                            {t("settings.repoFieldNetwork")}
                          </span>
                          <select
                            value={r.sandbox_network_mode || "bridge"}
                            onChange={(e) =>
                              onUpdateRepo(r.id, {
                                sandbox_network_mode: e.target.value,
                              })
                            }
                            className="h-8 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground"
                          >
                            <option value="bridge">
                              {t("settings.sandboxNetBridge")}
                            </option>
                            <option value="none">{t("settings.sandboxNetNone")}</option>
                          </select>
                        </label>

                        <label className="space-y-1">
                          <span className="block text-[11px] font-medium text-muted-foreground">
                            {t("settings.repoFieldCommitStatus")}
                          </span>
                          <select
                            aria-label={t("settings.repoFieldCommitStatus")}
                            value={r.commit_status_mode || "off"}
                            onChange={(e) =>
                              onUpdateRepo(r.id, {
                                commit_status_mode: e.target.value,
                              })
                            }
                            className="h-8 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground"
                          >
                            <option value="off">{t("settings.commitStatusOff")}</option>
                            <option value="on_publish">
                              {t("settings.commitStatusOnPublish")}
                            </option>
                            <option value="on_review">
                              {t("settings.commitStatusOnReview")}
                            </option>
                          </select>
                        </label>

                        <div className="space-y-1">
                          <span className="block text-[11px] font-medium text-muted-foreground">
                            {t("settings.repoFieldAutomation")}
                          </span>
                          <Button
                            type="button"
                            variant={r.webhook_enabled ? "secondary" : "outline"}
                            size="sm"
                            onClick={() =>
                              onUpdateRepo(r.id, {
                                webhook_enabled: !r.webhook_enabled,
                              })
                            }
                            className="h-8 w-full justify-start text-xs"
                          >
                            <Webhook className="h-3.5 w-3.5" />
                            <span>
                              {r.webhook_enabled
                                ? t("settings.webhookToggleOn")
                                : t("settings.webhookToggleOff")}
                            </span>
                          </Button>
                        </div>
                      </div>
                    )}

                    {/* Tier 3: Inline Collapsible Webhook & Quota Governance Drawer */}
                    {onUpdateRepo && expandedRepoAdvancedId === r.id && (
                      <div className="space-y-3.5 border-t border-border pt-3.5">
                        {/* Row A: Auto-Review & Contributor Daily Quota */}
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                          <div className="space-y-1">
                            <span className="block text-[11px] font-medium text-muted-foreground">
                              {t("settings.repoAutoReviewLabel")}
                            </span>
                            <Button
                              type="button"
                              variant={r.auto_review_enabled !== false ? "secondary" : "outline"}
                              size="sm"
                              onClick={() =>
                                onUpdateRepo(r.id, {
                                  auto_review_enabled: r.auto_review_enabled === false,
                                })
                              }
                              className="h-8 w-full justify-start text-xs"
                            >
                              <Zap className="h-3.5 w-3.5" />
                              <span>
                                {r.auto_review_enabled !== false
                                  ? t("settings.repoAutoReviewOn")
                                  : t("settings.repoAutoReviewOff")}
                              </span>
                            </Button>
                          </div>

                          <div className="space-y-1">
                            <span className="block text-[11px] font-medium text-muted-foreground">
                              {t("settings.repoQuotaLabel")}
                            </span>
                            <div className="flex items-center gap-1.5">
                              <Input
                                type="number"
                                min={0}
                                max={500}
                                aria-label={t("settings.repoQuotaLabel")}
                                value={
                                  repoQuotaDrafts[r.id] ??
                                  (r.contributor_daily_limit != null
                                    ? String(r.contributor_daily_limit)
                                    : "")
                                }
                                onChange={(e) =>
                                  setRepoQuotaDrafts((prev) => ({
                                    ...prev,
                                    [r.id]: e.target.value,
                                  }))
                                }
                                placeholder={t("settings.repoQuotaPlaceholder")}
                                className="h-8 font-mono-code text-xs"
                              />
                              <Button
                                type="button"
                                variant="secondary"
                                size="xs"
                                className="h-8 shrink-0"
                                onClick={() => {
                                  const raw = (repoQuotaDrafts[r.id] ?? "").trim();
                                  if (!raw) {
                                    onUpdateRepo(r.id, {
                                      clear_contributor_daily_limit: true,
                                    });
                                  } else {
                                    const parsed = Number(raw);
                                    if (!Number.isNaN(parsed) && parsed >= 0) {
                                      onUpdateRepo(r.id, {
                                        contributor_daily_limit: Math.min(500, Math.floor(parsed)),
                                      });
                                    }
                                  }
                                }}
                              >
                                {t("settings.repoQuotaSave")}
                              </Button>
                              {r.contributor_daily_limit != null && (
                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="xs"
                                  className="h-8 shrink-0 text-muted-foreground"
                                  onClick={() => {
                                    setRepoQuotaDrafts((prev) => ({ ...prev, [r.id]: "" }));
                                    onUpdateRepo(r.id, {
                                      clear_contributor_daily_limit: true,
                                    });
                                  }}
                                >
                                  {t("settings.repoQuotaClear")}
                                </Button>
                              )}
                            </div>
                          </div>
                        </div>

                        {/* Row B: Inbound Webhook Payload URL & Signing Secret */}
                        <div className="space-y-2.5 rounded-lg border border-border bg-secondary/20 p-3.5">
                          <div className="space-y-1">
                            <span className="block text-[11px] font-medium text-muted-foreground">
                              {t("settings.webhookUrlLabel")}
                            </span>
                            {(() => {
                              const whPath =
                                r.webhook_path ||
                                (r.forge_type === "gitlab"
                                  ? "/api/webhooks/gitlab"
                                  : "/api/webhooks/github");
                              const fullWebhookUrl =
                                typeof window !== "undefined"
                                  ? `${window.location.origin}${whPath}`
                                  : whPath;
                              return (
                                <div className="flex items-center gap-2">
                                  <code className="min-w-0 flex-1 truncate rounded-md border border-border bg-background px-2.5 py-1.5 font-mono-code text-xs text-foreground">
                                    {fullWebhookUrl}
                                  </code>
                                  <Button
                                    type="button"
                                    variant="outline"
                                    size="xs"
                                    className="h-8 shrink-0"
                                    onClick={() =>
                                      handleCopyText(`wh-url-${r.id}`, fullWebhookUrl)
                                    }
                                  >
                                    {copiedKey === `wh-url-${r.id}` ? (
                                      <Check className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                                    ) : (
                                      <Copy className="h-3.5 w-3.5" />
                                    )}
                                    <span>{t("common.copy")}</span>
                                  </Button>
                                </div>
                              );
                            })()}
                            <p className="text-[11px] text-muted-foreground">
                              {r.forge_type === "gitlab"
                                ? t("settings.webhookEventsGitlab")
                                : t("settings.webhookEventsGithub")}
                            </p>
                          </div>

                          <div className="space-y-2 border-t border-border pt-2.5">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex items-center gap-2">
                                <span className="text-[11px] font-medium text-muted-foreground">
                                  {t("settings.webhookSecretLabel")}
                                </span>
                                <QuietBadge tone={r.has_webhook_secret ? "emerald" : "neutral"}>
                                  {r.has_webhook_secret
                                    ? t("settings.webhookSecretSet")
                                    : t("settings.webhookSecretUnset")}
                                </QuietBadge>
                              </div>
                              <div className="flex items-center gap-1.5">
                                <Button
                                  type="button"
                                  variant="secondary"
                                  size="xs"
                                  disabled={rotatingWebhookRepoId === r.id}
                                  onClick={() => void handleRotateWebhookSecret(r.id)}
                                >
                                  <KeyRound className="h-3.5 w-3.5" />
                                  <span>
                                    {rotatingWebhookRepoId === r.id
                                      ? t("settings.webhookRotating")
                                      : t("settings.webhookRotateBtn")}
                                  </span>
                                </Button>
                                {r.has_webhook_secret && (
                                  <Button
                                    type="button"
                                    variant="ghost"
                                    size="xs"
                                    className="text-muted-foreground hover:text-[var(--tone-rose-fg)]"
                                    onClick={() => {
                                      setRevealedWebhookSecret((prev) =>
                                        prev?.repoId === r.id ? null : prev
                                      );
                                      onUpdateRepo(r.id, { clear_webhook_secret: true });
                                    }}
                                  >
                                    {t("settings.webhookClearSecret")}
                                  </Button>
                                )}
                              </div>
                            </div>

                            {revealedWebhookSecret?.repoId === r.id && (
                              <div className="space-y-1.5 rounded-md border border-[var(--tone-amber-border)] bg-[var(--tone-amber-bg)] p-2.5">
                                <p className="text-[11px] font-medium text-[var(--tone-amber-fg)]">
                                  {t("settings.webhookRevealHint")}
                                </p>
                                <div className="flex items-center gap-2">
                                  <code className="min-w-0 flex-1 truncate rounded bg-background/80 px-2 py-1 font-mono-code text-xs text-foreground">
                                    {revealedWebhookSecret.secret}
                                  </code>
                                  <Button
                                    type="button"
                                    variant="outline"
                                    size="xs"
                                    onClick={() =>
                                      handleCopyText(
                                        `wh-sec-${r.id}`,
                                        revealedWebhookSecret.secret
                                      )
                                    }
                                  >
                                    {copiedKey === `wh-sec-${r.id}` ? (
                                      <Check className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                                    ) : (
                                      <Copy className="h-3.5 w-3.5" />
                                    )}
                                    <span>{t("common.copy")}</span>
                                  </Button>
                                </div>
                              </div>
                            )}

                            <div className="flex items-center gap-2">
                              <Input
                                type="password"
                                autoComplete="new-password"
                                value={repoSecretDrafts[r.id] || ""}
                                onChange={(e) =>
                                  setRepoSecretDrafts((prev) => ({
                                    ...prev,
                                    [r.id]: e.target.value,
                                  }))
                                }
                                placeholder={t("settings.webhookManualPlaceholder")}
                                className="h-8 font-mono-code text-xs"
                              />
                              <Button
                                type="button"
                                variant="outline"
                                size="xs"
                                className="h-8 shrink-0"
                                disabled={!(repoSecretDrafts[r.id] || "").trim()}
                                onClick={() => {
                                  const sec = (repoSecretDrafts[r.id] || "").trim();
                                  if (!sec) return;
                                  onUpdateRepo(r.id, { webhook_secret: sec });
                                  setRepoSecretDrafts((prev) => ({ ...prev, [r.id]: "" }));
                                }}
                              >
                                {t("settings.webhookSaveSecret")}
                              </Button>
                            </div>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* SECTION 3: Outbound High-Signal Notifications */}
          {currentSection === "notifications" && (
            <section className="surface-card space-y-5 rounded-xl p-6">
              <div className="flex items-start justify-between gap-3 border-b border-border pb-4">
                <div>
                  <h2 className="text-base font-semibold text-foreground">
                    {t("settings.notificationsSection")}
                  </h2>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {t("settings.sectionNotifDesc")}
                  </p>
                </div>
                <QuietBadge tone="neutral">{channels.length}</QuietBadge>
              </div>

              <div className="grid grid-cols-1 gap-2 md:grid-cols-12">
                <Input
                  value={newChName}
                  onChange={(e) => setNewChName(e.target.value)}
                  placeholder={t("settings.channelNamePlaceholder")}
                  className="h-9 text-xs md:col-span-3"
                />
                <select
                  value={newChType}
                  onChange={(e) =>
                    setNewChType(
                      e.target.value as
                        | "slack"
                        | "discord"
                        | "feishu"
                        | "telegram"
                        | "webhook"
                    )
                  }
                  className="h-9 rounded-md border border-border bg-background px-2.5 text-xs md:col-span-2"
                >
                  <option value="slack">Slack</option>
                  <option value="discord">Discord</option>
                  <option value="feishu">{t("settings.channelFeishu")}</option>
                  <option value="telegram">Telegram</option>
                  <option value="webhook">JSON HMAC</option>
                </select>
                <Input
                  value={newChUrl}
                  onChange={(e) => setNewChUrl(e.target.value)}
                  placeholder={t("settings.channelUrlPlaceholder")}
                  className="h-9 font-mono-code text-xs md:col-span-3"
                />
                <Input
                  type="password"
                  value={newChSecret}
                  onChange={(e) => setNewChSecret(e.target.value)}
                  placeholder={t("settings.channelSecretPlaceholder")}
                  className="h-9 font-mono-code text-xs md:col-span-2"
                />
                <Button
                  type="button"
                  variant="default"
                  className="h-9 md:col-span-2"
                  disabled={
                    channelBusy === "create" || !newChName.trim() || !newChUrl.trim()
                  }
                  onClick={handleCreateChannel}
                >
                  <Plus className="h-4 w-4" />
                  <span>{t("settings.addChannel")}</span>
                </Button>
              </div>

              {channels.length === 0 ? (
                <div className="rounded-xl border border-dashed border-border py-10 text-center text-xs text-muted-foreground">
                  {t("settings.noChannels")}
                </div>
              ) : (
                <div className="divide-y divide-border overflow-hidden rounded-xl border border-border">
                  {channels.map((ch) => (
                    <div
                      key={ch.id}
                      className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5 text-sm"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-foreground">{ch.name}</span>
                        <QuietBadge tone="cobalt" className="font-mono-code uppercase">
                          {ch.channel_type}
                        </QuietBadge>
                        <span className="font-mono-code text-[11px] text-muted-foreground">
                          {ch.events.join(" · ")}
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <Button
                          type="button"
                          variant="secondary"
                          size="xs"
                          disabled={channelBusy === `test-${ch.id}`}
                          onClick={() => handleTestChannel(ch.id)}
                        >
                          <Send className="h-3 w-3" />
                          <span>{t("settings.testChannel")}</span>
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          disabled={channelBusy === `del-${ch.id}`}
                          onClick={() => handleDeleteChannel(ch.id)}
                          aria-label={t("common.delete")}
                        >
                          <Trash2 className="h-4 w-4 text-muted-foreground hover:text-[var(--tone-rose-fg)]" />
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {/* Recent Notification Deliveries & Failure Diagnostics */}
              <div className="space-y-3 border-t border-border pt-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-foreground">
                      {t("settings.deliveriesTitle")}
                    </h3>
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      {t("settings.deliveriesDesc")}
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    disabled={deliveriesLoading}
                    onClick={() => void loadDeliveries()}
                  >
                    <RefreshCw
                      className={`h-3.5 w-3.5 ${deliveriesLoading ? "animate-spin" : ""}`}
                    />
                  </Button>
                </div>

                {deliveries.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-border py-8 text-center text-xs text-muted-foreground">
                    {t("settings.deliveriesEmpty")}
                  </div>
                ) : (
                  <div className="overflow-x-auto rounded-xl border border-border">
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-border bg-rail/60 text-muted-foreground">
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.deliveriesColTime")}
                          </th>
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.deliveriesColChannel")}
                          </th>
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.deliveriesColEvent")}
                          </th>
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.deliveriesColStatus")}
                          </th>
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.deliveriesColDetail")}
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {deliveries.map((d) => (
                          <tr key={d.id} className="hover:bg-accent/30">
                            <td className="whitespace-nowrap px-3.5 py-2.5 font-mono-code text-[11px] text-muted-foreground">
                              {new Date(d.created_at).toLocaleString()}
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-2.5">
                              <span className="font-medium text-foreground">
                                {d.channel_name}
                              </span>
                              <span className="ml-1.5 font-mono-code text-[10px] uppercase text-muted-foreground">
                                {d.channel_type}
                              </span>
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-2.5 font-mono-code text-[11px] text-muted-foreground">
                              {d.event_type}
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-2.5">
                              <QuietBadge
                                tone={d.status === "SENT" ? "emerald" : "scarlet"}
                                dot
                              >
                                {d.http_status
                                  ? `${d.status} · ${d.http_status}`
                                  : d.status}
                              </QuietBadge>
                            </td>
                            <td className="max-w-xs truncate px-3.5 py-2.5 font-mono-code text-[11px] text-muted-foreground">
                              {d.error_message || "OK"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </section>
          )}

          {/* SECTION 4: Sandboxes, Data Retention & Security Audit Log */}
          {currentSection === "sandboxes" && (
            <div className="space-y-6">
              <section className="surface-card space-y-5 rounded-xl p-6">
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
                  <div>
                    <h2 className="text-base font-semibold text-foreground">
                      {t("settings.workspacesSection", {
                        count: activeWorkspaces.length,
                      })}
                    </h2>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {t("settings.sectionSandboxDesc")}
                    </p>
                  </div>

                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={onReapExpiredWorkspaces}
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    <span>{t("settings.reapExpired")}</span>
                  </Button>
                </div>

                {activeWorkspaces.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-border py-10 text-center text-sm text-muted-foreground">
                    {t("settings.noWorkspaces")}
                  </div>
                ) : (
                  <div className="divide-y divide-border overflow-hidden rounded-xl border border-border">
                    {activeWorkspaces.map((ws) => (
                      <div
                        key={ws.id}
                        className="flex items-center justify-between gap-3 px-4 py-3.5 text-sm"
                      >
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="font-mono-code font-medium text-foreground">
                              PR #{ws.pr_number}
                            </span>
                            <QuietBadge tone={workspaceTone(ws.status)} dot>
                              {ws.status}
                            </QuietBadge>
                            <span className="font-mono-code text-xs text-muted-foreground">
                              {ws.driver}
                            </span>
                          </div>
                          <div className="mt-1 font-mono-code text-xs text-muted-foreground">
                            {t("settings.remainingTtl", {
                              ttl: formatCountdown(ws.remaining_ttl_seconds, locale),
                            })}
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
                          <span>{t("studio.destroy")}</span>
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
              </section>

              {/* IDE & MCP Access (Personal API Tokens) */}
              <section className="surface-card space-y-5 rounded-xl p-6">
                <div className="border-b border-border pb-4">
                  <div className="flex items-center gap-2">
                    <KeyRound className="h-4 w-4 text-[var(--ai-accent)]" />
                    <h2 className="text-base font-semibold text-foreground">
                      {t("settings.mcpTitle")}
                    </h2>
                  </div>
                  <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                    {t("settings.mcpDesc")}
                  </p>
                </div>

                {/* Create token row */}
                <div className="flex flex-wrap items-end gap-3">
                  <label className="min-w-[220px] flex-1 space-y-1">
                    <span className="block text-xs text-muted-foreground">
                      {t("settings.mcpTokenNameLabel")}
                    </span>
                    <Input
                      value={newTokenName}
                      onChange={(e) => setNewTokenName(e.target.value)}
                      placeholder={t("settings.mcpTokenNamePlaceholder")}
                      className="h-8.5 text-xs"
                    />
                  </label>
                  <label className="w-40 space-y-1">
                    <span className="block text-xs text-muted-foreground">
                      {t("settings.mcpExpiryLabel")}
                    </span>
                    <select
                      value={newTokenExpiry}
                      onChange={(e) => setNewTokenExpiry(e.target.value)}
                      className="h-8.5 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground"
                    >
                      <option value="">{t("settings.mcpExpiryNever")}</option>
                      <option value="30">{t("settings.mcpExpiry30d")}</option>
                      <option value="90">{t("settings.mcpExpiry90d")}</option>
                      <option value="180">{t("settings.mcpExpiry180d")}</option>
                    </select>
                  </label>
                  <Button
                    type="button"
                    size="sm"
                    disabled={tokenBusy === "create" || !newTokenName.trim()}
                    onClick={handleCreateApiToken}
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>
                      {tokenBusy === "create"
                        ? t("settings.mcpGenerating")
                        : t("settings.mcpGenerateBtn")}
                    </span>
                  </Button>
                </div>

                {/* One-time plaintext secret reveal */}
                {revealedToken && (
                  <div className="space-y-2 rounded-xl border border-[var(--tone-emerald-border)] bg-[var(--tone-emerald-bg)] p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs font-medium text-[var(--tone-emerald-fg)]">
                        {t("settings.mcpRevealTitle")}
                      </span>
                      <Button
                        type="button"
                        variant="outline"
                        size="xs"
                        onClick={() => void handleCopyText("token", revealedToken)}
                      >
                        {copiedKey === "token" ? (
                          <Check className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                        <span>{t("settings.mcpCopyToken")}</span>
                      </Button>
                    </div>
                    <code className="block break-all rounded-md border border-border bg-background/90 px-3 py-2 font-mono-code text-xs text-foreground">
                      {revealedToken}
                    </code>
                  </div>
                )}

                {/* Existing tokens table */}
                {apiTokens.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-border py-7 text-center text-xs text-muted-foreground">
                    {t("settings.mcpTokensEmpty")}
                  </div>
                ) : (
                  <div className="overflow-x-auto rounded-xl border border-border">
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-border bg-rail/60 text-muted-foreground">
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.mcpColName")}
                          </th>
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.mcpColPrefix")}
                          </th>
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.mcpColScopes")}
                          </th>
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.mcpColLastUsed")}
                          </th>
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.mcpColStatus")}
                          </th>
                          <th className="px-3.5 py-2.5 text-right font-medium" />
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {apiTokens.map((tok) => (
                          <tr key={tok.id} className="hover:bg-accent/30">
                            <td className="px-3.5 py-2.5 font-medium text-foreground">
                              {tok.name}
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-2.5 font-mono-code text-muted-foreground">
                              {tok.token_prefix}...
                            </td>
                            <td className="px-3.5 py-2.5">
                              <div className="flex flex-wrap gap-1">
                                {tok.scopes.map((sc) => (
                                  <QuietBadge key={sc} tone="neutral" className="font-mono-code">
                                    {sc}
                                  </QuietBadge>
                                ))}
                              </div>
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-2.5 font-mono-code tabular-nums text-muted-foreground">
                              {tok.last_used_at
                                ? new Date(tok.last_used_at).toLocaleString()
                                : t("settings.mcpNeverUsed")}
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-2.5">
                              <QuietBadge tone={tok.active ? "emerald" : "scarlet"}>
                                {tok.active
                                  ? t("settings.mcpStatusActive")
                                  : t("settings.mcpStatusRevoked")}
                              </QuietBadge>
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-2.5 text-right">
                              {tok.active && (
                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="xs"
                                  disabled={tokenBusy === tok.id}
                                  onClick={() => void handleRevokeApiToken(tok.id)}
                                >
                                  <Trash2 className="h-3.5 w-3.5 text-muted-foreground hover:text-[var(--tone-rose-fg)]" />
                                  <span>{t("settings.mcpRevokeBtn")}</span>
                                </Button>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {/* One-click IDE MCP JSON & Git Hook snippets */}
                <div className="grid gap-4 border-t border-border pt-4 lg:grid-cols-2">
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5 text-xs font-medium text-foreground">
                        <Terminal className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                        <span>{t("settings.mcpSnippetTitle")}</span>
                      </span>
                      <Button
                        type="button"
                        variant="outline"
                        size="xs"
                        className="shrink-0"
                        onClick={() => void handleCopyText("mcp-json", mcpConfigJson)}
                      >
                        {copiedKey === "mcp-json" ? (
                          <Check className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                        <span>{t("settings.mcpCopyJson")}</span>
                      </Button>
                    </div>
                    <pre className="overflow-x-auto rounded-lg border border-border bg-rail/60 p-3 font-mono-code text-[11px] leading-relaxed text-foreground">
                      {mcpConfigJson}
                    </pre>
                  </div>

                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5 text-xs font-medium text-foreground">
                        <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                        <span>{t("settings.mcpHookTitle")}</span>
                      </span>
                      <Button
                        type="button"
                        variant="outline"
                        size="xs"
                        className="shrink-0"
                        onClick={() => void handleCopyText("git-hook", installHookCommand)}
                      >
                        {copiedKey === "git-hook" ? (
                          <Check className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                        <span>{t("settings.mcpCopyHook")}</span>
                      </Button>
                    </div>
                    <pre className="overflow-x-auto rounded-lg border border-border bg-rail/60 p-3 font-mono-code text-[11px] leading-relaxed text-foreground">
                      {installHookCommand}
                    </pre>
                  </div>
                </div>
              </section>

              {/* Data Retention & Pruning */}
              <section className="surface-card space-y-4 rounded-xl p-6">
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
                  <div>
                    <div className="flex items-center gap-2">
                      <Database className="h-4 w-4 text-[var(--ai-accent)]" />
                      <h2 className="text-base font-semibold text-foreground">
                        {t("settings.retentionTitle")}
                      </h2>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {t("settings.retentionDesc")}
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={pruningData}
                    onClick={handlePruneRetention}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    <span>
                      {pruningData ? t("settings.pruning") : t("settings.pruneNowBtn")}
                    </span>
                  </Button>
                </div>

                <div className="flex flex-wrap items-end gap-3">
                  <label className="w-60 space-y-1">
                    <span className="block text-xs text-muted-foreground">
                      {t("settings.retentionDaysLabel")}
                    </span>
                    <Input
                      type="number"
                      min={7}
                      max={3650}
                      value={retentionDays}
                      onChange={(e) => setRetentionDays(e.target.value)}
                      className="h-8.5 font-mono-code text-xs"
                    />
                  </label>
                  <Button
                    type="button"
                    size="sm"
                    disabled={busyAction === "save-settings"}
                    onClick={() =>
                      onSaveSettings({
                        retention_days: Math.max(
                          7,
                          Math.min(3650, Number(retentionDays || "90"))
                        ),
                      })
                    }
                  >
                    {busyAction === "save-settings"
                      ? t("common.saving")
                      : t("settings.saveSettings")}
                  </Button>
                </div>
              </section>

              {/* Security & Governance Audit Log */}
              <section className="surface-card space-y-4 rounded-xl p-6">
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
                  <div>
                    <div className="flex items-center gap-2">
                      <ShieldCheck className="h-4 w-4 text-[var(--tone-emerald-fg)]" />
                      <h2 className="text-base font-semibold text-foreground">
                        {t("settings.auditTitle")}
                      </h2>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {t("settings.auditDesc")}
                    </p>
                  </div>

                  <div className="flex items-center gap-2">
                    <select
                      aria-label={t("settings.auditColAction")}
                      value={auditActionFilter}
                      onChange={(e) => setAuditActionFilter(e.target.value)}
                      className="h-8 rounded-md border border-border bg-background px-2.5 text-xs text-foreground"
                    >
                      <option value="">{t("settings.auditAllActions")}</option>
                      <option value="SETTINGS_UPDATED">SETTINGS_UPDATED</option>
                      <option value="REPO_ADDED">REPO_ADDED</option>
                      <option value="USER_ROLE_UPDATED">USER_ROLE_UPDATED</option>
                      <option value="RETENTION_PRUNED">RETENTION_PRUNED</option>
                      <option value="PR_APPROVED">PR_APPROVED</option>
                      <option value="PR_MERGED">PR_MERGED</option>
                      <option value="api_token.create">api_token.create</option>
                      <option value="api_token.revoke">api_token.revoke</option>
                      <option value="auth.sso_login">auth.sso_login</option>
                      <option value="webhook.chatops">webhook.chatops</option>
                      <option value="review.cancelled">review.cancelled</option>
                    </select>
                    <Button
                      type="button"
                      variant="outline"
                      size="xs"
                      onClick={() => {
                        void api
                          .downloadAuditLogsExport("csv", auditActionFilter || null)
                          .catch((err) =>
                            toast.error(
                              t("settings.auditExportFail", {
                                err: (err as Error).message,
                              })
                            )
                          );
                      }}
                    >
                      <Download className="h-3 w-3" />
                      <span>{t("settings.auditExportCsv")}</span>
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="xs"
                      onClick={() => {
                        void api
                          .downloadAuditLogsExport("jsonl", auditActionFilter || null)
                          .catch((err) =>
                            toast.error(
                              t("settings.auditExportFail", {
                                err: (err as Error).message,
                              })
                            )
                          );
                      }}
                    >
                      <Download className="h-3 w-3" />
                      <span>{t("settings.auditExportJsonl")}</span>
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="xs"
                      disabled={auditLoading}
                      onClick={() => void loadAuditLogs(auditActionFilter)}
                    >
                      <RefreshCw
                        className={`h-3.5 w-3.5 ${auditLoading ? "animate-spin" : ""}`}
                      />
                    </Button>
                  </div>
                </div>

                {auditLogs.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-border py-10 text-center text-xs text-muted-foreground">
                    {t("settings.auditEmpty")}
                  </div>
                ) : (
                  <div className="overflow-x-auto rounded-xl border border-border">
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-border bg-rail/60 text-muted-foreground">
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.auditColTime")}
                          </th>
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.auditColActor")}
                          </th>
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.auditColAction")}
                          </th>
                          <th className="px-3.5 py-2.5 font-medium">
                            {t("settings.auditColSummary")}
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {auditLogs.map((row) => (
                          <tr key={row.id} className="hover:bg-accent/30">
                            <td className="whitespace-nowrap px-3.5 py-2.5 font-mono-code tabular-nums text-muted-foreground">
                              {new Date(row.created_at).toLocaleString()}
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-2.5 font-mono-code text-foreground">
                              @{row.actor_login}
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-2.5">
                              <QuietBadge tone="cobalt" className="font-mono-code">
                                {row.action}
                              </QuietBadge>
                            </td>
                            <td className="px-3.5 py-2.5 text-muted-foreground">
                              {row.summary}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </div>
          )}

          {/* SECTION 5: Built-In Skill Packs */}
          {currentSection === "packs" && (
            <section className="surface-card space-y-5 rounded-xl p-6">
              <div className="border-b border-border pb-4">
                <h2 className="text-base font-semibold text-foreground">
                  {t("settings.packsSection", { count: packs.length })}
                </h2>
                <p className="mt-1 text-xs text-muted-foreground">
                  {t("settings.sectionPacksDesc")}
                </p>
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
                            {t("settings.packMeta", {
                              skills: p.skills.length,
                              sidecars: p.sidecar_profiles.length,
                            })}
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
                          {isExpanded ? t("common.collapse") : t("settings.viewRules")}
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
          )}
        </div>
      </div>

      <RepoProfileEditor
        repoId={editingProfileRepo?.id || null}
        repoFullName={editingProfileRepo?.fullName || ""}
        onClose={() => setEditingProfileRepo(null)}
      />
    </div>
  );
}
