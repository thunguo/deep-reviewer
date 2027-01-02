"use client";

import { useEffect, useState } from "react";
import {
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
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { Section } from "@astryxdesign/core/Section";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { api } from "@/lib/api";
import { formatPrNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { useNotify } from "@/lib/notify";
import { TeamMemoryPanel } from "@/views/repositories/TeamMemoryPanel";
import type {
  PullRequestItem,
  RepoSkillEntry,
  RepoSkillProfileData,
} from "@/lib/types";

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
  const notify = useNotify();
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
  const [dryRunResult, setDryRunResult] = useState<DryRunResultState | null>(
    null
  );

  useEffect(() => {
    if (!repoId) return;
    setLoading(true);
    setDryRunResult(null);
    Promise.all([
      api.getRepoProfile(repoId),
      api.getRepoMemory(repoId).catch(() => ({ content: "" })),
      api
        .listPullRequests(repoId)
        .catch(() => ({ prs: [] as PullRequestItem[] })),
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
        notify.error(t("profile.toastLoadErr", { err: (err as Error).message }));
      })
      .finally(() => setLoading(false));
  }, [repoId, t, notify]);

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
      notify.error(t("profile.dryRunErr", { err: (err as Error).message }));
    } finally {
      setDryRunning(false);
    }
  }

  async function handleBootstrap() {
    if (!repoId) return;
    setBootstrapping(true);
    try {
      const res = await api.bootstrapRepoProfile(repoId, {
        use_live_llm: true,
      });
      setProfile(res.profile);
      setPackYaml(res.profile.pack_yaml);
      setRubricMd(res.profile.rubric_md);
      setSkills(res.profile.skills_json);
      setSelectedSkillIdx(0);
      notify.success(t("profile.toastBootstrapOk"), {
        description: res.summary,
      });
    } catch (err) {
      notify.error(
        t("profile.toastBootstrapErr", { err: (err as Error).message })
      );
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
        notify.success(t("profile.memorySaved"));
      } else {
        const res = await api.updateRepoProfile(repoId, {
          pack_yaml: packYaml,
          rubric_md: rubricMd,
          checks_yaml: checksYaml,
          skills_json: skills,
        });
        setProfile(res.profile);
        setChecksYaml(res.profile.checks_yaml || "");
        notify.success(t("profile.toastSaveOk"));
      }
    } catch (err) {
      notify.error(t("profile.toastSaveErr", { err: (err as Error).message }));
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
      notify.success(t("profile.toastExportOk"));
    } catch (err) {
      notify.error(t("profile.toastExportErr", { err: (err as Error).message }));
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
          ? "flex min-h-[600px] w-full flex-col overflow-hidden rounded-xl border border-border bg-background"
          : "flex max-h-[88vh] w-full max-w-[960px] flex-col overflow-hidden rounded-xl border border-border bg-background shadow-2xl"
      }
    >
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-6 py-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <FileCode2 className="h-4 w-4 text-[var(--ai-accent)]" />
            <Heading level={4} weight="semibold" maxLines={1} hasTruncateTooltip>
              {t("profile.title", { repo: repoFullName })}
            </Heading>
            {profile && (
              <Badge variant="neutral" label={profile.effective_pack_source} />
            )}
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {t("profile.priorityHint")}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            isLoading={bootstrapping}
            icon={<Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
            label={
              bootstrapping
                ? t("profile.bootstrapping")
                : t("profile.bootstrapBtn")
            }
            onClick={() => void handleBootstrap()}
          />
          <Button
            variant="secondary"
            size="sm"
            isLoading={exporting}
            icon={<Download className="h-3.5 w-3.5" />}
            label={t("profile.exportZip")}
            onClick={() => void handleExportZip()}
          />
          {!embedded && onClose && (
            <Button
              variant="ghost"
              size="sm"
              isIconOnly
              label={t("common.close")}
              icon={<X className="h-4 w-4" />}
              onClick={onClose}
            />
          )}
        </div>
      </div>

      {/* Native Astryx Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-rail/30 px-6 pt-1">
        <TabList
          value={tab}
          onChange={(val) => setTab(val as EditorTab)}
          size="sm"
          edge="outsetStart"
        >
          <Tab value="skills" label={`Skills (${skills.length})`} />
          <Tab value="rubric" label="rubric.md" />
          <Tab value="pack" label="pack.yaml" />
          <Tab
            value="checks"
            label={t("profile.tabChecks")}
            icon={
              <ShieldCheck className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
            }
          />
          <Tab
            value="memory"
            label={t("profile.tabMemory")}
            icon={<Brain className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
          />
        </TabList>

        {profile?.detected_toolchain && (
          <span className="pb-1 font-mono-code text-[11px] text-muted-foreground">
            {t("profile.recommendedSandbox", {
              image: profile.detected_toolchain,
            })}
          </span>
        )}
      </div>

      {/* Body */}
      <div className="flex-1 overflow-y-auto p-6">
        {loading ? (
          <div className="space-y-3 py-4">
            <Skeleton width={180} height={18} index={0} />
            <Skeleton width="100%" height={42} index={1} />
            <Skeleton width="100%" height={220} index={2} />
          </div>
        ) : tab === "skills" ? (
          <div className="grid grid-cols-1 gap-5 md:grid-cols-12">
            <div className="space-y-2 md:col-span-4">
              <div className="flex items-center justify-between">
                <Text type="label" color="secondary">
                  {t("profile.skillsList")}
                </Text>
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<Plus className="h-3.5 w-3.5" />}
                  label={t("profile.addSkill")}
                  onClick={handleAddSkill}
                />
              </div>

              {skills.length === 0 ? (
                <EmptyState title={t("profile.noSkills")} isCompact />
              ) : (
                <div className="space-y-1">
                  {skills.map((sk, idx) => (
                    <div
                      key={`${sk.name}-${idx}`}
                      className={`flex items-center justify-between rounded-lg border px-3 py-2 text-xs transition-colors ${
                        idx === selectedSkillIdx
                          ? "border-foreground/50 bg-accent text-foreground"
                          : "border-border/70 bg-transparent text-muted-foreground hover:bg-accent/40 hover:text-foreground"
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => setSelectedSkillIdx(idx)}
                        className="min-w-0 flex-1 cursor-pointer truncate text-left font-mono-code"
                      >
                        {sk.name}
                      </button>
                      <Button
                        variant="ghost"
                        size="sm"
                        isIconOnly
                        label={`${t("common.delete")} ${sk.name}`}
                        icon={<Trash2 className="h-3.5 w-3.5" />}
                        onClick={() => removeSkill(idx)}
                      />
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="space-y-3 md:col-span-8">
              {activeSkill ? (
                <>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <TextInput
                      label={t("profile.skillName")}
                      size="sm"
                      value={activeSkill.name}
                      onChange={(val) => updateCurrentSkill({ name: val })}
                      width="100%"
                    />
                    <TextInput
                      label={t("profile.pathTriggers")}
                      size="sm"
                      value={(activeSkill.path_triggers || []).join(", ")}
                      onChange={(val) =>
                        updateCurrentSkill({
                          path_triggers: val
                            .split(",")
                            .map((s) => s.trim())
                            .filter(Boolean),
                        })
                      }
                      width="100%"
                    />
                  </div>
                  <TextArea
                    label={t("profile.skillContent")}
                    value={activeSkill.content}
                    onChange={(val) => updateCurrentSkill({ content: val })}
                    rows={13}
                    size="sm"
                    width="100%"
                  />
                </>
              ) : (
                <div className="flex h-full items-center justify-center p-8">
                  <EmptyState title={t("profile.selectSkillHint")} isCompact />
                </div>
              )}
            </div>
          </div>
        ) : tab === "rubric" ? (
          <TextArea
            label={t("profile.rubricDesc")}
            value={rubricMd}
            onChange={setRubricMd}
            rows={16}
            placeholder="# Review Rubric..."
            width="100%"
          />
        ) : tab === "pack" ? (
          <TextArea
            label={t("profile.packDesc")}
            value={packYaml}
            onChange={setPackYaml}
            rows={16}
            placeholder="id: my-repo&#10;name: My Repo Pack..."
            width="100%"
          />
        ) : tab === "checks" ? (
          <div className="space-y-5">
            <div className="space-y-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <Text type="supporting" color="secondary" size="xsm">
                  {t("profile.checksDesc")}
                </Text>
                <Button
                  variant="secondary"
                  size="sm"
                  icon={
                    <ShieldCheck className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                  }
                  label={t("profile.checksInsertTemplate")}
                  onClick={() => {
                    if (profile?.default_checks_yaml_template) {
                      setChecksYaml(profile.default_checks_yaml_template);
                    }
                  }}
                />
              </div>
              <TextArea
                label={t("profile.tabChecks")}
                isLabelHidden
                value={checksYaml}
                onChange={setChecksYaml}
                rows={12}
                placeholder={t("profile.checksPlaceholder")}
                width="100%"
              />
            </div>

            {/* $0 Interactive Checks Dry-Run Sandbox */}
            <Section variant="muted" padding={4}>
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <Heading level={5} weight="semibold">
                      {t("profile.dryRunTitle")}
                    </Heading>
                    <Text
                      type="supporting"
                      color="secondary"
                      size="xsm"
                      display="block"
                    >
                      {t("profile.dryRunDesc")}
                    </Text>
                  </div>
                  <div className="flex items-center gap-2">
                    <SegmentedControl
                      label="Dry Run Source"
                      size="sm"
                      value={dryRunMode}
                      onChange={(val) => setDryRunMode(val as "pr" | "diff")}
                    >
                      <SegmentedControlItem
                        value="pr"
                        label={t("profile.dryRunModePr")}
                      />
                      <SegmentedControlItem
                        value="diff"
                        label={t("profile.dryRunModeDiff")}
                      />
                    </SegmentedControl>
                    <Button
                      variant="primary"
                      size="sm"
                      isLoading={dryRunning}
                      icon={<Play className="h-3 w-3" />}
                      label={
                        dryRunning
                          ? t("profile.dryRunning")
                          : t("profile.dryRunBtn")
                      }
                      onClick={() => void handleDryRunChecks()}
                    />
                  </div>
                </div>

                {dryRunMode === "pr" ? (
                  repoPrs.length > 0 ? (
                    <Selector
                      label={t("profile.dryRunModePr")}
                      isLabelHidden
                      size="sm"
                      value={dryRunPrId}
                      onChange={(val) => {
                        if (val) setDryRunPrId(val);
                      }}
                      options={repoPrs.map((pr) => ({
                        value: pr.id,
                        label: `${formatPrNumber(pr)} · ${pr.title} (@${pr.author_login})`,
                      }))}
                    />
                  ) : (
                    <Text type="supporting" color="secondary" size="xsm">
                      {t("profile.dryRunNoPrs")}
                    </Text>
                  )
                ) : (
                  <div className="space-y-2">
                    <div className="flex justify-end">
                      <Button
                        variant="ghost"
                        size="sm"
                        label={t("profile.dryRunInsertSample")}
                        onClick={() => setDryRunDiff(SAMPLE_DRY_RUN_DIFF)}
                      />
                    </div>
                    <TextArea
                      label="Diff"
                      isLabelHidden
                      value={dryRunDiff}
                      onChange={setDryRunDiff}
                      rows={6}
                      placeholder={t("profile.dryRunDiffPlaceholder")}
                      width="100%"
                    />
                  </div>
                )}

                {dryRunResult && (
                  <div className="space-y-2.5 border-t border-border/70 pt-3">
                    {!dryRunResult.valid_yaml ? (
                      <Banner
                        status="error"
                        title={
                          dryRunResult.validation_error || "Invalid YAML"
                        }
                      />
                    ) : (
                      <>
                        <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
                          <span className="inline-flex items-center gap-1.5 font-mono-code tabular-nums">
                            <StatusDot variant="success" label="Valid YAML" />
                            <span>
                              {t("profile.dryRunValidYaml", {
                                rules: dryRunResult.rules_count,
                                files: dryRunResult.files_scanned,
                              })}
                            </span>
                          </span>
                          <Badge
                            variant={
                              dryRunResult.findings.length > 0
                                ? "warning"
                                : "neutral"
                            }
                            label={t("profile.dryRunMatchedCount", {
                              count: dryRunResult.findings.length,
                            })}
                          />
                          {dryRunResult.suppressed_count > 0 && (
                            <Badge
                              variant="info"
                              label={t("profile.dryRunSuppressedCount", {
                                count: dryRunResult.suppressed_count,
                              })}
                            />
                          )}
                        </div>

                        {dryRunResult.findings.length === 0 ? (
                          <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                            <CheckCircle2 className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                            <span>{t("profile.dryRunClean")}</span>
                          </div>
                        ) : (
                          <div className="max-h-48 divide-y divide-border/70 overflow-y-auto rounded-lg border border-border bg-background">
                            {dryRunResult.findings.map((f, idx) => (
                              <div
                                key={`${f.rule_id}-${f.file_path}-${f.line}-${idx}`}
                                className="px-3 py-2 text-xs"
                              >
                                <div className="flex flex-wrap items-center gap-2">
                                  <Badge
                                    variant={
                                      f.severity === "P0"
                                        ? "error"
                                        : f.severity === "P1"
                                          ? "warning"
                                          : "neutral"
                                    }
                                    label={f.severity}
                                  />
                                  <span className="font-mono-code text-[11px] text-muted-foreground">
                                    {f.rule_id}
                                  </span>
                                  <span className="font-mono-code text-[11px] tabular-nums text-foreground">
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
            </Section>
          </div>
        ) : (
          <div className="space-y-5">
            <TeamMemoryPanel
              repoId={repoId}
              onPromotedCheckYaml={(newYaml) => setChecksYaml(newYaml)}
              onMemorySynced={() => {
                void api
                  .getRepoMemory(repoId)
                  .then((m) => setMemoryMd(m.content || ""))
                  .catch(() => {});
              }}
            />
            <TextArea
              label={t("profile.memoryDesc")}
              value={memoryMd}
              onChange={setMemoryMd}
              rows={12}
              placeholder={t("profile.memoryPlaceholder")}
              width="100%"
            />
          </div>
        )}
      </div>

      {/* Footer */}
      <div className="flex items-center justify-between border-t border-border px-6 py-3">
        <span className="text-xs text-muted-foreground">
          {profile?.bootstrapped_at
            ? t("profile.lastBootstrapped", {
                time: new Date(profile.bootstrapped_at).toLocaleString(),
              })
            : t("profile.notBootstrapped")}
        </span>
        <div className="flex items-center gap-2">
          {!embedded && onClose && (
            <Button
              variant="ghost"
              size="sm"
              label={t("common.cancel")}
              onClick={onClose}
            />
          )}
          <Button
            variant="primary"
            size="sm"
            isLoading={saving}
            icon={<Save className="h-3.5 w-3.5" />}
            label={
              saving
                ? t("common.saving")
                : tab === "memory"
                  ? t("profile.saveMemory")
                  : t("profile.saveProfile")
            }
            onClick={() => void handleSave()}
          />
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
