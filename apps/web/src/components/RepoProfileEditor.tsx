"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Brain,
  CheckCircle2,
  Download,
  FileCode2,
  Play,
  Plus,
  Save,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { formatPrNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import type {
  PullRequestItem,
  RepoSkillEntry,
  RepoSkillProfileData,
} from "@/lib/types";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

interface RepoProfileEditorProps {
  repoId: string | null;
  repoFullName: string;
  onClose?: () => void;
  embedded?: boolean;
}

type EditorTab = "skills" | "rubric" | "pack" | "checks" | "memory";

const SAMPLE_DRY_RUN_DIFF = `diff --git a/pkg/service/order.go b/pkg/service/order.go
index 1111111..2222222 100644
--- a/pkg/service/order.go
+++ b/pkg/service/order.go
@@ -10,3 +10,6 @@ func ProcessOrder(id string) {
 \t// debug output flagged by checks.yaml:
+\tfmt.Println("processing order:", id)
+\t// intentionally suppressed line:
+\tfmt.Println("cli banner") // deepreviewer-ignore: no-debug-print
 }
`;

interface DryRunResultState {
  ok: boolean;
  valid_yaml: boolean;
  validation_error: string | null;
  rules_count: number;
  files_scanned: number;
  source_label: string;
  findings: {
    rule_id: string;
    severity: string;
    category: string;
    title: string;
    message: string;
    file_path: string;
    line: number;
    suggestion?: string | null;
  }[];
  suppressed_count: number;
}

export function RepoProfileEditor({
  repoId,
  repoFullName,
  onClose,
  embedded = false,
}: RepoProfileEditorProps) {
  const { t } = useI18n();
  const [loading, setLoading] = useState(false);
  const [bootstrapping, setBootstrapping] = useState(false);
  const [saving, setSaving] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [tab, setTab] = useState<EditorTab>("skills");
  const [profile, setProfile] = useState<RepoSkillProfileData | null>(null);
  const [packYaml, setPackYaml] = useState("");
  const [rubricMd, setRubricMd] = useState("");
  const [checksYaml, setChecksYaml] = useState("");
  const [skills, setSkills] = useState<RepoSkillEntry[]>([]);
  const [memoryMd, setMemoryMd] = useState("");
  const [selectedSkillIdx, setSelectedSkillIdx] = useState(0);
  const [repoPrs, setRepoPrs] = useState<PullRequestItem[]>([]);
  const [dryRunMode, setDryRunMode] = useState<"pr" | "diff">("diff");
  const [dryRunPrId, setDryRunPrId] = useState("");
  const [dryRunDiff, setDryRunDiff] = useState("");
  const [dryRunning, setDryRunning] = useState(false);
  const [dryRunResult, setDryRunResult] = useState<DryRunResultState | null>(null);

  useEffect(() => {
    if (!repoId) return;
    setLoading(true);
    setDryRunResult(null);
    Promise.all([
      api.getRepoProfile(repoId),
      api.getRepoMemory(repoId).catch(() => ({ content: "" })),
      api.listPullRequests(repoId).catch(() => ({ prs: [] as PullRequestItem[] })),
    ])
      .then(([res, mem, prList]) => {
        setProfile(res.profile);
        setPackYaml(res.profile.pack_yaml || "");
        setRubricMd(res.profile.rubric_md || "");
        setChecksYaml(res.profile.checks_yaml || "");
        setSkills(res.profile.skills_json || []);
        setMemoryMd(mem.content || "");
        setSelectedSkillIdx(0);
        const synced = prList.prs || [];
        setRepoPrs(synced);
        if (synced.length > 0) {
          setDryRunPrId(synced[0].id);
          setDryRunMode("pr");
        } else {
          setDryRunPrId("");
          setDryRunMode("diff");
        }
      })
      .catch((err) => {
        toast.error(t("profile.toastLoadErr", { err: (err as Error).message }));
      })
      .finally(() => setLoading(false));
  }, [repoId, t]);

  if (!repoId) return null;

  async function handleDryRunChecks() {
    if (!repoId) return;
    setDryRunning(true);
    try {
      const payload =
        dryRunMode === "pr" && dryRunPrId
          ? { checks_yaml: checksYaml, pr_id: dryRunPrId }
          : { checks_yaml: checksYaml, diff_text: dryRunDiff };
      const res = await api.dryRunRepoChecks(repoId, payload);
      setDryRunResult(res);
    } catch (err) {
      toast.error(t("profile.dryRunErr", { err: (err as Error).message }));
    } finally {
      setDryRunning(false);
    }
  }

  async function handleBootstrap() {
    if (!repoId) return;
    setBootstrapping(true);
    try {
      const res = await api.bootstrapRepoProfile(repoId, { use_live_llm: true });
      setProfile(res.profile);
      setPackYaml(res.profile.pack_yaml);
      setRubricMd(res.profile.rubric_md);
      setSkills(res.profile.skills_json);
      setSelectedSkillIdx(0);
      toast.success(t("profile.toastBootstrapOk"), {
        description: res.summary,
      });
    } catch (err) {
      toast.error(t("profile.toastBootstrapErr", { err: (err as Error).message }));
    } finally {
      setBootstrapping(false);
    }
  }

  async function handleSave() {
    if (!repoId) return;
    setSaving(true);
    try {
      if (tab === "memory") {
        await api.updateRepoMemory(repoId, memoryMd);
        toast.success(t("profile.memorySaved"));
      } else {
        const res = await api.updateRepoProfile(repoId, {
          pack_yaml: packYaml,
          rubric_md: rubricMd,
          checks_yaml: checksYaml,
          skills_json: skills,
        });
        setProfile(res.profile);
        setChecksYaml(res.profile.checks_yaml || "");
        toast.success(t("profile.toastSaveOk"));
      }
    } catch (err) {
      toast.error(t("profile.toastSaveErr", { err: (err as Error).message }));
    } finally {
      setSaving(false);
    }
  }

  async function handleExportZip() {
    if (!repoId) return;
    setExporting(true);
    try {
      const safeName = repoFullName.replace("/", "-");
      await api.downloadRepoProfileZip(repoId, `${safeName}-deepreviewer.zip`);
      toast.success(t("profile.toastExportOk"));
    } catch (err) {
      toast.error(t("profile.toastExportErr", { err: (err as Error).message }));
    } finally {
      setExporting(false);
    }
  }

  function handleAddSkill() {
    const nextIdx = skills.length + 1;
    const newEntry: RepoSkillEntry = {
      name: `custom-rule-${nextIdx}`,
      description: `Custom review rule for ${repoFullName}`,
      path_triggers: ["**/*"],
      content: `---\nname: custom-rule-${nextIdx}\ndescription: Custom review rule for ${repoFullName}\nmetadata:\n  path_triggers:\n    - "**/*"\n---\n\n# Custom Review Checklist\n\n- Add project-specific invariants here.\n`,
    };
    const next = [...skills, newEntry];
    setSkills(next);
    setSelectedSkillIdx(next.length - 1);
    setTab("skills");
  }

  function updateCurrentSkill(patch: Partial<RepoSkillEntry>) {
    setSkills((prev) =>
      prev.map((item, idx) =>
        idx === selectedSkillIdx ? { ...item, ...patch } : item
      )
    );
  }

  function removeSkill(idx: number) {
    setSkills((prev) => prev.filter((_, i) => i !== idx));
    setSelectedSkillIdx((cur) => Math.max(0, cur - 1));
  }

  const activeSkill = skills[selectedSkillIdx] || null;

  const inner = (
    <div
      className={
        embedded
          ? "flex min-h-[600px] w-full flex-col overflow-hidden rounded-xl border border-border bg-card/30"
          : "flex max-h-[88vh] w-full max-w-[960px] flex-col overflow-hidden rounded-xl border border-border bg-background shadow-2xl"
      }
    >
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-6 py-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <FileCode2 className="h-4 w-4 text-[var(--ai-accent)]" />
            <h2 className="truncate text-base font-semibold text-foreground">
              {t("profile.title", { repo: repoFullName })}
            </h2>
            {profile && (
              <QuietBadge tone="cobalt" className="font-mono-code">
                {profile.effective_pack_source}
              </QuietBadge>
            )}
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {t("profile.priorityHint")}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={bootstrapping}
            onClick={handleBootstrap}
          >
            <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
            <span>
              {bootstrapping ? t("profile.bootstrapping") : t("profile.bootstrapBtn")}
            </span>
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={exporting}
            onClick={handleExportZip}
          >
            <Download className="h-3.5 w-3.5" />
            <span>{t("profile.exportZip")}</span>
          </Button>
          {!embedded && onClose && (
            <Button
              type="button"
              variant="ghost"
              size="icon"
              onClick={onClose}
              aria-label={t("common.close")}
            >
              <X className="h-4 w-4" />
            </Button>
          )}
        </div>
      </div>

        {/* Tabs */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-card/40 px-6 py-2">
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                { id: "skills", label: `Skills (${skills.length})` },
                { id: "rubric", label: "rubric.md" },
                { id: "pack", label: "pack.yaml" },
                { id: "checks", label: t("profile.tabChecks") },
                { id: "memory", label: t("profile.tabMemory") },
              ] as const
            ).map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                  tab === item.id
                    ? "bg-accent text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {item.id === "checks" && <ShieldCheck className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />}
                {item.id === "memory" && <Brain className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
                <span>{item.label}</span>
              </button>
            ))}
          </div>

          {profile?.detected_toolchain && (
            <span className="font-mono-code text-[11px] text-muted-foreground">
              {t("profile.recommendedSandbox", { image: profile.detected_toolchain })}
            </span>
          )}
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-6">
          {loading ? (
            <div className="py-12 text-center text-sm text-muted-foreground">
              {t("profile.loading")}
            </div>
          ) : tab === "skills" ? (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
              <div className="space-y-2 md:col-span-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-muted-foreground">
                    {t("profile.skillsList")}
                  </span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    onClick={handleAddSkill}
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>{t("profile.addSkill")}</span>
                  </Button>
                </div>

                {skills.length === 0 ? (
                  <div className="rounded-lg border border-dashed border-border p-4 text-xs text-muted-foreground">
                    {t("profile.noSkills")}
                  </div>
                ) : (
                  <div className="space-y-1.5">
                    {skills.map((sk, idx) => (
                      <div
                        key={`${sk.name}-${idx}`}
                        className={`flex items-center justify-between rounded-lg border px-3 py-2 text-xs transition-colors ${
                          idx === selectedSkillIdx
                            ? "border-[var(--ai-accent)] bg-accent text-foreground"
                            : "border-border bg-card text-muted-foreground hover:text-foreground"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => setSelectedSkillIdx(idx)}
                          className="min-w-0 flex-1 truncate text-left font-mono-code cursor-pointer"
                        >
                          {sk.name}
                        </button>
                        <button
                          type="button"
                          onClick={() => removeSkill(idx)}
                          className="ml-2 text-muted-foreground hover:text-[var(--tone-rose-fg)] cursor-pointer"
                          aria-label={`${t("common.delete")} ${sk.name}`}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="space-y-3 md:col-span-8">
                {activeSkill ? (
                  <>
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <div>
                        <label className="mb-1 block text-xs text-muted-foreground">
                          {t("profile.skillName")}
                        </label>
                        <Input
                          value={activeSkill.name}
                          onChange={(e) =>
                            updateCurrentSkill({ name: e.target.value })
                          }
                          className="h-8 font-mono-code text-xs"
                        />
                      </div>
                      <div>
                        <label className="mb-1 block text-xs text-muted-foreground">
                          {t("profile.pathTriggers")}
                        </label>
                        <Input
                          value={(activeSkill.path_triggers || []).join(", ")}
                          onChange={(e) =>
                            updateCurrentSkill({
                              path_triggers: e.target.value
                                .split(",")
                                .map((s) => s.trim())
                                .filter(Boolean),
                            })
                          }
                          className="h-8 font-mono-code text-xs"
                        />
                      </div>
                    </div>
                    <div>
                      <label className="mb-1 block text-xs text-muted-foreground">
                        {t("profile.skillContent")}
                      </label>
                      <textarea
                        value={activeSkill.content}
                        onChange={(e) =>
                          updateCurrentSkill({ content: e.target.value })
                        }
                        rows={13}
                        className="w-full rounded-lg border border-border bg-card p-3 font-mono-code text-xs text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
                      />
                    </div>
                  </>
                ) : (
                  <div className="flex h-full items-center justify-center rounded-lg border border-dashed border-border p-8 text-xs text-muted-foreground">
                    {t("profile.selectSkillHint")}
                  </div>
                )}
              </div>
            </div>
          ) : tab === "rubric" ? (
            <div>
              <label className="mb-1.5 block text-xs text-muted-foreground">
                {t("profile.rubricDesc")}
              </label>
              <textarea
                value={rubricMd}
                onChange={(e) => setRubricMd(e.target.value)}
                rows={16}
                placeholder="# Review Rubric..."
                className="w-full rounded-lg border border-border bg-card p-3 font-mono-code text-xs text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
              />
            </div>
          ) : tab === "pack" ? (
            <div>
              <label className="mb-1.5 block text-xs text-muted-foreground">
                {t("profile.packDesc")}
              </label>
              <textarea
                value={packYaml}
                onChange={(e) => setPackYaml(e.target.value)}
                rows={16}
                placeholder="id: my-repo&#10;name: My Repo Pack..."
                className="w-full rounded-lg border border-border bg-card p-3 font-mono-code text-xs text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
              />
            </div>
          ) : tab === "checks" ? (
            <div className="space-y-4">
              <div className="space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <label className="max-w-2xl text-xs leading-relaxed text-muted-foreground">
                    {t("profile.checksDesc")}
                  </label>
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    onClick={() => {
                      if (profile?.default_checks_yaml_template) {
                        setChecksYaml(profile.default_checks_yaml_template);
                      }
                    }}
                  >
                    <ShieldCheck className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                    <span>{t("profile.checksInsertTemplate")}</span>
                  </Button>
                </div>
                <textarea
                  value={checksYaml}
                  onChange={(e) => setChecksYaml(e.target.value)}
                  rows={12}
                  placeholder={t("profile.checksPlaceholder")}
                  className="w-full rounded-lg border border-border bg-card p-3 font-mono-code text-xs text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
                />
              </div>

              {/* $0 Interactive Checks Dry-Run Sandbox */}
              <div className="space-y-3 rounded-xl border border-border bg-rail/40 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-xs font-semibold text-foreground">
                      {t("profile.dryRunTitle")}
                    </div>
                    <p className="mt-0.5 text-[11px] text-muted-foreground">
                      {t("profile.dryRunDesc")}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <div className="inline-flex rounded-md border border-border bg-background p-0.5 text-[11px]">
                      <button
                        type="button"
                        onClick={() => setDryRunMode("pr")}
                        className={`rounded px-2.5 py-1 font-medium transition-colors cursor-pointer ${
                          dryRunMode === "pr"
                            ? "bg-accent text-foreground"
                            : "text-muted-foreground hover:text-foreground"
                        }`}
                      >
                        {t("profile.dryRunModePr")}
                      </button>
                      <button
                        type="button"
                        onClick={() => setDryRunMode("diff")}
                        className={`rounded px-2.5 py-1 font-medium transition-colors cursor-pointer ${
                          dryRunMode === "diff"
                            ? "bg-accent text-foreground"
                            : "text-muted-foreground hover:text-foreground"
                        }`}
                      >
                        {t("profile.dryRunModeDiff")}
                      </button>
                    </div>
                    <Button
                      type="button"
                      variant="secondary"
                      size="xs"
                      disabled={dryRunning}
                      onClick={handleDryRunChecks}
                    >
                      <Play className="h-3 w-3" />
                      <span>
                        {dryRunning ? t("profile.dryRunning") : t("profile.dryRunBtn")}
                      </span>
                    </Button>
                  </div>
                </div>

                {dryRunMode === "pr" ? (
                  <div className="flex items-center gap-2">
                    {repoPrs.length > 0 ? (
                      <select
                        aria-label={t("profile.dryRunModePr")}
                        value={dryRunPrId}
                        onChange={(e) => setDryRunPrId(e.target.value)}
                        className="h-8.5 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground"
                      >
                        {repoPrs.map((pr) => (
                          <option key={pr.id} value={pr.id}>
                            {`${formatPrNumber(pr)} · ${pr.title} (@${pr.author_login})`}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <p className="text-xs text-muted-foreground">
                        {t("profile.dryRunNoPrs")}
                      </p>
                    )}
                  </div>
                ) : (
                  <div className="space-y-2">
                    <div className="flex justify-end">
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        onClick={() => setDryRunDiff(SAMPLE_DRY_RUN_DIFF)}
                      >
                        <span>{t("profile.dryRunInsertSample")}</span>
                      </Button>
                    </div>
                    <textarea
                      value={dryRunDiff}
                      onChange={(e) => setDryRunDiff(e.target.value)}
                      rows={6}
                      placeholder={t("profile.dryRunDiffPlaceholder")}
                      className="w-full rounded-lg border border-border bg-background p-2.5 font-mono-code text-[11px] text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
                    />
                  </div>
                )}

                {dryRunResult && (
                  <div className="space-y-2.5 border-t border-border/70 pt-3">
                    {!dryRunResult.valid_yaml ? (
                      <div className="flex items-start gap-2 rounded-lg border border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] px-3 py-2 text-xs text-[var(--tone-rose-fg)]">
                        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                        <div className="min-w-0 font-mono-code">
                          {dryRunResult.validation_error}
                        </div>
                      </div>
                    ) : (
                      <>
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <QuietBadge tone="emerald" dot>
                            {t("profile.dryRunValidYaml", {
                              rules: dryRunResult.rules_count,
                              files: dryRunResult.files_scanned,
                            })}
                          </QuietBadge>
                          <QuietBadge
                            tone={dryRunResult.findings.length > 0 ? "amber" : "neutral"}
                          >
                            {t("profile.dryRunMatchedCount", {
                              count: dryRunResult.findings.length,
                            })}
                          </QuietBadge>
                          {dryRunResult.suppressed_count > 0 && (
                            <QuietBadge tone="cobalt">
                              {t("profile.dryRunSuppressedCount", {
                                count: dryRunResult.suppressed_count,
                              })}
                            </QuietBadge>
                          )}
                        </div>

                        {dryRunResult.findings.length === 0 ? (
                          <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                            <CheckCircle2 className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                            <span>{t("profile.dryRunClean")}</span>
                          </div>
                        ) : (
                          <div className="max-h-48 space-y-1.5 overflow-y-auto">
                            {dryRunResult.findings.map((f, idx) => (
                              <div
                                key={`${f.rule_id}-${f.file_path}-${f.line}-${idx}`}
                                className="rounded-lg border border-border bg-background px-3 py-2 text-xs"
                              >
                                <div className="flex flex-wrap items-center gap-2">
                                  <QuietBadge
                                    tone={
                                      f.severity === "P0"
                                        ? "scarlet"
                                        : f.severity === "P1"
                                          ? "amber"
                                          : "neutral"
                                    }
                                  >
                                    {f.severity}
                                  </QuietBadge>
                                  <span className="font-mono-code text-[11px] text-muted-foreground">
                                    {f.rule_id}
                                  </span>
                                  <span className="font-mono-code text-[11px] text-foreground">
                                    {`${f.file_path}:${f.line}`}
                                  </span>
                                </div>
                                <div className="mt-1 font-medium text-foreground">
                                  {f.title}
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </>
                    )}
                  </div>
                )}
              </div>
            </div>
          ) : (
            <div>
              <label className="mb-1.5 block text-xs text-muted-foreground">
                {t("profile.memoryDesc")}
              </label>
              <textarea
                value={memoryMd}
                onChange={(e) => setMemoryMd(e.target.value)}
                rows={16}
                placeholder={t("profile.memoryPlaceholder")}
                className="w-full rounded-lg border border-border bg-card p-3 font-mono-code text-xs text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
              />
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-border px-6 py-3.5">
          <span className="text-xs text-muted-foreground">
            {profile?.bootstrapped_at
              ? t("profile.lastBootstrapped", {
                  time: new Date(profile.bootstrapped_at).toLocaleString(),
                })
              : t("profile.notBootstrapped")}
          </span>
          <div className="flex items-center gap-2">
            {!embedded && onClose && (
              <Button type="button" variant="ghost" size="sm" onClick={onClose}>
                {t("common.cancel")}
              </Button>
            )}
            <Button
              type="button"
              size="sm"
              disabled={saving}
              onClick={handleSave}
            >
              <Save className="h-3.5 w-3.5" />
              <span>
                {saving
                  ? t("common.saving")
                  : tab === "memory"
                    ? t("profile.saveMemory")
                    : t("profile.saveProfile")}
              </span>
            </Button>
          </div>
        </div>
      </div>
  );

  if (embedded) return inner;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs">
      {inner}
    </div>
  );
}
