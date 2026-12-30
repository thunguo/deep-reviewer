"use client";

import { useEffect, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  FolderGit2,
  Globe,
  KeyRound,
  Lock,
  Moon,
  Sparkles,
  Sun,
  Zap,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Divider } from "@astryxdesign/core/Divider";
import { Heading } from "@astryxdesign/core/Heading";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Step, Stepper } from "@astryxdesign/core/Stepper";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useNotify } from "@/lib/notify";
import type { LLMProviderPresetItem, SetupStatusData } from "@/lib/types";
import { DeepReviewerLogoMark } from "@/shell/ReviewOSShell";

interface OnboardingWizardProps {
  darkTheme: boolean;
  setupStatus?: SetupStatusData;
  onToggleTheme: () => void;
  onCompleted: (accessToken: string) => void;
}

type StepNumber = 1 | 2 | 3 | 4;

export function OnboardingWizard({
  darkTheme,
  setupStatus,
  onToggleTheme,
  onCompleted,
}: OnboardingWizardProps) {
  const { locale, toggleLocale, t } = useI18n();
  const notify = useNotify();
  const [step, setStep] = useState<StepNumber>(1);
  const [presets, setPresets] = useState<LLMProviderPresetItem[]>([]);
  const [setupToken, setSetupToken] = useState("");
  const [adminPassword, setAdminPassword] = useState("");
  const [forgeType, setForgeType] = useState<"github" | "gitlab">("github");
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
      .then((res) => setPresets(res.presets))
      .catch(() => {});
  }, []);

  const activePreset = presets.find((p) => p.id === providerPreset);
  const versionLabel = `v${setupStatus?.version || "3.1.0"}`;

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
      const msg = res.ok
        ? t("onboarding.testSuccess", { ms: res.latency_ms })
        : res.detail || t("onboarding.testFailed");
      setLlmTestResult({ ok: res.ok, message: msg });
      if (res.ok) notify.success(msg, { uniqueID: "onboarding-llm-test" });
      else notify.error(msg, { uniqueID: "onboarding-llm-test" });
    } catch (err) {
      const msg = err instanceof Error ? err.message : t("onboarding.testFailed");
      setLlmTestResult({ ok: false, message: msg });
      notify.error(msg, { uniqueID: "onboarding-llm-test" });
    } finally {
      setTestingLlm(false);
    }
  }

  function canProceedStep(current: StepNumber): boolean {
    if (current === 1) {
      return Boolean(setupToken.trim() && adminPassword.length >= 8);
    }
    if (current === 2) {
      return Boolean(githubPat.trim());
    }
    if (current === 3) {
      if (activePreset && !activePreset.requires_api_key) return true;
      return Boolean(llmApiKey.trim());
    }
    return true;
  }

  async function handleFinish(e: React.FormEvent) {
    e.preventDefault();
    setErrorMsg(null);
    setSubmitting(true);
    try {
      const res = await api.initSoloInstance({
        setup_token: setupToken.trim(),
        admin_password: adminPassword,
        forge_type: forgeType,
        github_pat: githubPat.trim(),
        forge_api_base_url: forgeBaseUrl.trim() || undefined,
        llm_provider_preset: providerPreset,
        llm_base_url: llmBaseUrl.trim() || undefined,
        llm_api_key: llmApiKey.trim(),
        llm_tier: llmTier,
        first_repo_full_name: firstRepo.trim() || undefined,
        default_ui_language: locale,
      });
      onCompleted(res.access_token);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : t("onboarding.errInitFailed"));
    } finally {
      setSubmitting(false);
    }
  }

  const presetOptions = presets.map((p) => ({
    value: p.id,
    label: p.name,
    description: p.default_base_url || undefined,
  }));

  return (
    <div className="min-h-screen bg-shell px-4 py-10 text-foreground">
      {/* Top Bar */}
      <div className="mx-auto mb-8 flex max-w-2xl items-center justify-between">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-border bg-card">
            <DeepReviewerLogoMark size={18} />
          </div>
          <div className="flex items-center gap-2">
            <Heading level={4}>{t("brand.name")}</Heading>
            <Badge variant="neutral" label={versionLabel} />
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          <Button
            variant="ghost"
            size="sm"
            label={locale === "zh-CN" ? "EN" : "中文"}
            icon={<Globe className="h-3.5 w-3.5" />}
            onClick={toggleLocale}
          />
          <Button
            isIconOnly
            variant="ghost"
            size="sm"
            label={darkTheme ? t("common.lightTheme") : t("common.darkTheme")}
            icon={darkTheme ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            onClick={onToggleTheme}
          />
        </div>
      </div>

      {/* Main Centered Onboarding Card */}
      <main className="mx-auto max-w-2xl space-y-6">
        <div className="space-y-1.5 text-center">
          <Heading level={1}>{t("onboarding.title")}</Heading>
          <Text type="supporting" color="secondary" display="block">
            {t("onboarding.subtitle")}
          </Text>
        </div>

        <Stepper
          activeStep={step - 1}
          onStepClick={(idx) => {
            const target = (idx + 1) as StepNumber;
            if (target < step) setStep(target);
          }}
        >
          <Step step={0} label={t("onboarding.step1Short")} />
          <Step step={1} label={t("onboarding.step2Short")} />
          <Step step={2} label={t("onboarding.step3Short")} />
          <Step step={3} label={t("onboarding.step4Short")} />
        </Stepper>

        <Card elevation="low" padding={6}>
          <form onSubmit={handleFinish} className="space-y-5">
            {step === 1 && (
              <div className="space-y-4">
                <div>
                  <Heading level={3}>{t("onboarding.step1Short")}</Heading>
                  <Text type="supporting" color="secondary" display="block">
                    {t("onboarding.step1Hint")}
                  </Text>
                </div>
                <TextInput
                  label={t("onboarding.setupTokenLabel")}
                  value={setupToken}
                  onChange={(val) => setSetupToken(val)}
                  placeholder="dr_setup_..."
                  startIcon={<KeyRound className="h-4 w-4" />}
                  isRequired
                  width="100%"
                />
                <TextInput
                  type="password"
                  label={t("onboarding.passwordLabel")}
                  value={adminPassword}
                  onChange={(val) => setAdminPassword(val)}
                  placeholder={t("onboarding.passwordPlaceholder")}
                  startIcon={<Lock className="h-4 w-4" />}
                  isRequired
                  width="100%"
                />
              </div>
            )}

            {step === 2 && (
              <div className="space-y-4">
                <div>
                  <Heading level={3}>{t("onboarding.step2Short")}</Heading>
                  <Text type="supporting" color="secondary" display="block">
                    {t("onboarding.step2Hint")}
                  </Text>
                </div>

                <SegmentedControl
                  label="Forge"
                  value={forgeType}
                  onChange={(val) => setForgeType(val as "github" | "gitlab")}
                  layout="fill"
                  size="sm"
                >
                  <SegmentedControlItem value="github" label="GitHub / GHES" />
                  <SegmentedControlItem value="gitlab" label="GitLab.com / Self-Hosted" />
                </SegmentedControl>

                <TextInput
                  type="password"
                  label={
                    forgeType === "gitlab"
                      ? t("onboarding.gitlabPatLabel")
                      : t("onboarding.patLabel")
                  }
                  value={githubPat}
                  onChange={(val) => setGithubPat(val)}
                  placeholder={
                    forgeType === "gitlab" ? "glpat-..." : "ghp_..."
                  }
                  startIcon={<KeyRound className="h-4 w-4" />}
                  isRequired
                  width="100%"
                />
                <TextInput
                  label={
                    forgeType === "gitlab"
                      ? t("onboarding.gitlabForgeUrlLabel")
                      : t("onboarding.forgeUrlLabel")
                  }
                  value={forgeBaseUrl}
                  onChange={(val) => setForgeBaseUrl(val)}
                  placeholder={
                    forgeType === "gitlab"
                      ? "https://gitlab.com"
                      : "https://api.github.com"
                  }
                  isOptional
                  width="100%"
                />
              </div>
            )}

            {step === 3 && (
              <div className="space-y-4">
                <div>
                  <Heading level={3}>{t("onboarding.step3Short")}</Heading>
                  <Text type="supporting" color="secondary" display="block">
                    {t("onboarding.step3Hint")}
                  </Text>
                </div>

                {presetOptions.length > 0 && (
                  <Selector
                    label={t("onboarding.step3Title")}
                    options={presetOptions}
                    value={providerPreset}
                    onChange={(val) => {
                      if (val) selectPreset(val);
                    }}
                  />
                )}

                <TextInput
                  label={t("onboarding.baseUrlLabel")}
                  value={llmBaseUrl}
                  onChange={(val) => setLlmBaseUrl(val)}
                  placeholder="https://api.openai.com/v1"
                  width="100%"
                />

                <TextInput
                  type="password"
                  label={t("onboarding.apiKeyLabel")}
                  value={llmApiKey}
                  onChange={(val) => setLlmApiKey(val)}
                  placeholder="sk-..."
                  isRequired={activePreset ? activePreset.requires_api_key : true}
                  width="100%"
                />

                <div className="space-y-1.5">
                  <Text type="label" display="block">
                    {t("onboarding.step3Title")}
                  </Text>
                  <SegmentedControl
                    label={t("onboarding.step3Title")}
                    value={llmTier}
                    onChange={(val) =>
                      setLlmTier(val as "economy" | "balanced" | "deep")
                    }
                    layout="fill"
                    size="sm"
                  >
                    <SegmentedControlItem value="economy" label={t("onboarding.tierEconomy")} />
                    <SegmentedControlItem value="balanced" label={t("onboarding.tierBalanced")} />
                    <SegmentedControlItem value="deep" label={t("onboarding.tierDeep")} />
                  </SegmentedControl>
                </div>

                <div className="flex items-center gap-3">
                  <Button
                    variant="secondary"
                    size="sm"
                    isLoading={testingLlm}
                    icon={<Zap className="h-3.5 w-3.5" />}
                    label={testingLlm ? t("common.testing") : t("common.test")}
                    onClick={() => void handleTestLLM()}
                  />
                </div>

                {llmTestResult && (
                  <Banner
                    status={llmTestResult.ok ? "success" : "error"}
                    title={llmTestResult.message}
                  />
                )}
              </div>
            )}

            {step === 4 && (
              <div className="space-y-4">
                <div>
                  <Heading level={3}>{t("onboarding.step4Short")}</Heading>
                  <Text type="supporting" color="secondary" display="block">
                    {t("onboarding.step4Hint")}
                  </Text>
                </div>

                <TextInput
                  label={t("onboarding.firstRepoLabel")}
                  value={firstRepo}
                  onChange={(val) => setFirstRepo(val)}
                  placeholder={
                    forgeType === "gitlab" ? "group/subgroup/project" : "owner/repo"
                  }
                  startIcon={<FolderGit2 className="h-4 w-4" />}
                  isOptional
                  width="100%"
                />
              </div>
            )}

            {errorMsg && <Banner status="error" title={errorMsg} />}

            <Divider />

            <div className="flex items-center justify-between gap-3">
              <div>
                {step > 1 && (
                  <Button
                    variant="ghost"
                    size="md"
                    icon={<ArrowLeft className="h-4 w-4" />}
                    label={t("onboarding.prevStep")}
                    onClick={() => setStep((s) => Math.max(1, s - 1) as StepNumber)}
                  />
                )}
              </div>

              <div>
                {step < 4 ? (
                  <Button
                    variant="primary"
                    size="md"
                    isDisabled={!canProceedStep(step)}
                    endContent={<ArrowRight className="h-4 w-4" />}
                    label={t("onboarding.nextStep")}
                    onClick={() => setStep((s) => Math.min(4, s + 1) as StepNumber)}
                  />
                ) : (
                  <Button
                    type="submit"
                    variant="primary"
                    size="md"
                    isLoading={submitting}
                    icon={<Sparkles className="h-4 w-4" />}
                    label={submitting ? t("onboarding.submitting") : t("onboarding.submitBtn")}
                  />
                )}
              </div>
            </div>
          </form>
        </Card>
      </main>
    </div>
  );
}
