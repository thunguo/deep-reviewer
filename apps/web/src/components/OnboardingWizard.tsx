"use client";

import { useEffect, useState } from "react";
import {
  ArrowRight,
  CheckCircle2,
  Cpu,
  Globe,
  KeyRound,
  Lock,
  Moon,
  ShieldCheck,
  Sparkles,
  Sun,
  Zap,
} from "lucide-react";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import type { LLMProviderPresetItem } from "@/lib/types";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

interface OnboardingWizardProps {
  darkTheme: boolean;
  onToggleTheme: () => void;
  onCompleted: (accessToken: string) => void;
}

export function OnboardingWizard({
  darkTheme,
  onToggleTheme,
  onCompleted,
}: OnboardingWizardProps) {
  const { locale, toggleLocale, t } = useI18n();
  const [presets, setPresets] = useState<LLMProviderPresetItem[]>([]);
  const [setupToken, setSetupToken] = useState("");
  const [adminPassword, setAdminPassword] = useState("");
  const [githubPat, setGithubPat] = useState("");
  const [forgeBaseUrl, setForgeBaseUrl] = useState("");
  const [providerPreset, setProviderPreset] = useState("openai");
  const [llmBaseUrl, setLlmBaseUrl] = useState("https://api.openai.com/v1");
  const [llmApiKey, setLlmApiKey] = useState("");
  const [llmTier, setLlmTier] = useState<"economy" | "balanced" | "deep">("balanced");
  const [firstRepo, setFirstRepo] = useState("");
  const [testingLlm, setTestingLlm] = useState(false);
  const [llmTestResult, setLlmTestResult] = useState<{
    ok: boolean;
    message: string;
  } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    api
      .listLLMPresets()
      .then((res) => {
        setPresets(res.presets);
      })
      .catch(() => {
        // Fallback silently if presets endpoint temporarily unreachable
      });
  }, []);

  const activePreset = presets.find((p) => p.id === providerPreset);

  function selectPreset(id: string) {
    setProviderPreset(id);
    setLlmTestResult(null);
    const found = presets.find((p) => p.id === id);
    if (found) {
      setLlmBaseUrl(found.default_base_url);
    }
  }

  async function handleTestLLM() {
    setTestingLlm(true);
    setLlmTestResult(null);
    try {
      const res = await api.testLLMConnectivity({
        provider_preset: providerPreset,
        base_url: llmBaseUrl.trim() || undefined,
        api_key: llmApiKey.trim(),
      });
      setLlmTestResult({
        ok: res.ok,
        message: res.ok
          ? `连接成功 (${res.latency_ms}ms)`
          : res.detail || "连接失败",
      });
    } catch (err) {
      setLlmTestResult({
        ok: false,
        message: err instanceof Error ? err.message : "连接测试失败",
      });
    } finally {
      setTestingLlm(false);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setErrorMsg(null);
    if (!setupToken.trim()) {
      setErrorMsg("请填入 API 启动日志中打印的一次性 Setup Token。");
      return;
    }
    if (adminPassword.length < 8) {
      setErrorMsg("管理员密码至少需要 8 位字符。");
      return;
    }
    if (!githubPat.trim()) {
      setErrorMsg("请粘贴您的 GitHub Personal Access Token。");
      return;
    }
    if (activePreset?.requires_api_key !== false && !llmApiKey.trim()) {
      setErrorMsg("请填入所选模型厂商的 API Key。");
      return;
    }

    setSubmitting(true);
    try {
      const res = await api.initSoloInstance({
        setup_token: setupToken.trim(),
        admin_password: adminPassword,
        github_pat: githubPat.trim(),
        forge_api_base_url: forgeBaseUrl.trim() || undefined,
        llm_provider_preset: providerPreset,
        llm_base_url: llmBaseUrl.trim() || undefined,
        llm_api_key: llmApiKey.trim(),
        llm_tier: llmTier,
        first_repo_full_name: firstRepo.trim() || undefined,
      });
      onCompleted(res.access_token);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "初始化失败");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="relative flex min-h-screen flex-col items-center justify-center bg-shell px-4 py-10 text-foreground">
      <div className="fixed right-5 top-5 flex items-center gap-1.5">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={toggleLocale}
          className="gap-1.5 font-mono-code text-xs"
          aria-label={t("common.language")}
        >
          <Globe className="h-3.5 w-3.5" />
          <span>{locale === "zh-CN" ? "EN" : "中文"}</span>
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          onClick={onToggleTheme}
          aria-label={darkTheme ? t("common.lightTheme") : t("common.darkTheme")}
        >
          {darkTheme ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </Button>
      </div>

      <main className="w-full max-w-[680px]">
        <div className="rounded-2xl border border-border bg-background p-7 shadow-xl">
          <div className="flex items-start justify-between gap-4 border-b border-border pb-5">
            <div>
              <div className="flex items-center gap-2">
                <Sparkles className="h-5 w-5 text-[var(--ai-accent)]" />
                <h1 className="text-xl font-semibold tracking-[-0.02em]">
                  {t("onboarding.title")}
                </h1>
              </div>
              <p className="mt-1.5 text-sm text-muted-foreground">
                {t("onboarding.subtitle")}
              </p>
            </div>
            <QuietBadge tone="emerald">Self-Hosted v1.0</QuietBadge>
          </div>

          <form onSubmit={handleSubmit} className="mt-6 space-y-6">
            {/* Step 1: Instance Security */}
            <div className="space-y-3">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                <Lock className="h-3.5 w-3.5" />
                <span>1. 实例安全锁</span>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs font-medium text-foreground">
                    一次性 Setup Token（见 API 启动日志）
                  </label>
                  <Input
                    value={setupToken}
                    onChange={(e) => setSetupToken(e.target.value)}
                    placeholder="dr_setup_..."
                    className="h-9 font-mono-code text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-foreground">
                    设置管理员登录密码（≥ 8 位）
                  </label>
                  <Input
                    type="password"
                    value={adminPassword}
                    onChange={(e) => setAdminPassword(e.target.value)}
                    placeholder="用于后续登录本实例"
                    className="h-9 text-xs"
                  />
                </div>
              </div>
            </div>

            {/* Step 2: GitHub Identity */}
            <div className="space-y-3 border-t border-border pt-5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  <KeyRound className="h-3.5 w-3.5" />
                  <span>2. GitHub 本人身份凭据（AES-256-GCM 加密存储）</span>
                </div>
                <a
                  href="https://github.com/settings/tokens/new?scopes=public_repo,workflow&description=DeepReviewer"
                  target="_blank"
                  rel="noreferrer"
                  className="text-xs text-[var(--ai-accent)] hover:underline"
                >
                  生成 Classic PAT →
                </a>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs font-medium text-foreground">
                    GitHub Personal Access Token
                  </label>
                  <Input
                    type="password"
                    value={githubPat}
                    onChange={(e) => setGithubPat(e.target.value)}
                    placeholder="ghp_..."
                    className="h-9 font-mono-code text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-foreground">
                    可选：GitHub Enterprise API 地址
                  </label>
                  <Input
                    value={forgeBaseUrl}
                    onChange={(e) => setForgeBaseUrl(e.target.value)}
                    placeholder="留空默认 github.com"
                    className="h-9 font-mono-code text-xs"
                  />
                </div>
              </div>
            </div>

            {/* Step 3: LLM Provider */}
            <div className="space-y-3 border-t border-border pt-5">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                <Cpu className="h-3.5 w-3.5" />
                <span>3. 模型厂商与预算档位</span>
              </div>

              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {(presets.length > 0
                  ? presets
                  : [
                      { id: "openai", name: "OpenAI" },
                      { id: "anthropic", name: "Anthropic" },
                      { id: "gemini", name: "Gemini" },
                      { id: "deepseek", name: "DeepSeek" },
                      { id: "openrouter", name: "OpenRouter" },
                      { id: "ollama", name: "Ollama" },
                      { id: "custom", name: "Custom Gateway" },
                    ]
                ).map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => selectPreset(p.id)}
                    className={`rounded-lg border px-2.5 py-2 text-left text-xs font-medium transition-colors cursor-pointer ${
                      providerPreset === p.id
                        ? "border-[var(--ai-accent)] bg-accent text-foreground"
                        : "border-border bg-card text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {p.name}
                  </button>
                ))}
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs font-medium text-foreground">
                    API Base URL
                  </label>
                  <Input
                    value={llmBaseUrl}
                    onChange={(e) => setLlmBaseUrl(e.target.value)}
                    placeholder="https://api.openai.com/v1"
                    className="h-9 font-mono-code text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-foreground">
                    API Key {activePreset?.requires_api_key === false ? "(Ollama 可留空)" : ""}
                  </label>
                  <div className="flex gap-2">
                    <Input
                      type="password"
                      value={llmApiKey}
                      onChange={(e) => setLlmApiKey(e.target.value)}
                      placeholder="sk-..."
                      className="h-9 flex-1 font-mono-code text-xs"
                    />
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      disabled={testingLlm}
                      onClick={handleTestLLM}
                    >
                      <Zap className="h-3.5 w-3.5" />
                      <span>{testingLlm ? "测速..." : "测试"}</span>
                    </Button>
                  </div>
                </div>
              </div>

              {llmTestResult && (
                <div
                  className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-xs ${
                    llmTestResult.ok
                      ? "border-[var(--tone-emerald)]/40 text-[var(--tone-emerald-fg)]"
                      : "border-[var(--tone-rose)]/40 text-[var(--tone-rose-fg)]"
                  }`}
                >
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                  <span>{llmTestResult.message}</span>
                </div>
              )}

              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { id: "economy", title: "省钱档", desc: "轻量快模型优先" },
                    { id: "balanced", title: "均衡档 (推荐)", desc: "深度不变量与成本兼顾" },
                    { id: "deep", title: "极致深度", desc: "旗舰推理模型拉满" },
                  ] as const
                ).map((tier) => (
                  <button
                    key={tier.id}
                    type="button"
                    onClick={() => setLlmTier(tier.id)}
                    className={`rounded-lg border p-2.5 text-left transition-colors cursor-pointer ${
                      llmTier === tier.id
                        ? "border-[var(--ai-accent)] bg-accent"
                        : "border-border bg-card hover:bg-accent/50"
                    }`}
                  >
                    <div className="text-xs font-semibold text-foreground">{tier.title}</div>
                    <div className="mt-0.5 text-[11px] text-muted-foreground">{tier.desc}</div>
                  </button>
                ))}
              </div>
            </div>

            {/* Optional Step 4: First Repo */}
            <div className="space-y-2 border-t border-border pt-5">
              <label className="block text-xs font-medium text-foreground">
                可选：立即接入第一个 GitHub 仓库（owner/repo）
              </label>
              <Input
                value={firstRepo}
                onChange={(e) => setFirstRepo(e.target.value)}
                placeholder="例如 owner/my-oss-project（也可进入工作台后再添加）"
                className="h-9 font-mono-code text-xs"
              />
            </div>

            {errorMsg && (
              <div className="rounded-lg border border-[var(--tone-rose)]/50 bg-card px-3.5 py-2.5 text-xs text-[var(--tone-rose-fg)]">
                {errorMsg}
              </div>
            )}

            <div className="flex items-center justify-between gap-4 border-t border-border pt-4">
              <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <ShieldCheck className="h-4 w-4 text-[var(--tone-emerald)]" />
                <span>AI 物理禁止自动合并 · 凭据仅加密存于本机数据库</span>
              </div>
              <Button type="submit" disabled={submitting} className="gap-1.5">
                <span>{submitting ? "正在初始化..." : "完成初始化并进入工作台"}</span>
                <ArrowRight className="h-4 w-4" />
              </Button>
            </div>
          </form>
        </div>
      </main>
    </div>
  );
}
