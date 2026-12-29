"use client";

import { useEffect, useState } from "react";
import {
  Download,
  FileCode2,
  Plus,
  Save,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import type { RepoSkillEntry, RepoSkillProfileData } from "@/lib/types";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

interface RepoProfileEditorProps {
  repoId: string | null;
  repoFullName: string;
  onClose: () => void;
}

type EditorTab = "skills" | "rubric" | "pack";

export function RepoProfileEditor({
  repoId,
  repoFullName,
  onClose,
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
  const [skills, setSkills] = useState<RepoSkillEntry[]>([]);
  const [selectedSkillIdx, setSelectedSkillIdx] = useState(0);

  useEffect(() => {
    if (!repoId) return;
    setLoading(true);
    api
      .getRepoProfile(repoId)
      .then((res) => {
        setProfile(res.profile);
        setPackYaml(res.profile.pack_yaml || "");
        setRubricMd(res.profile.rubric_md || "");
        setSkills(res.profile.skills_json || []);
        setSelectedSkillIdx(0);
      })
      .catch((err) => {
        toast.error(`加载仓库规范失败: ${(err as Error).message}`);
      })
      .finally(() => setLoading(false));
  }, [repoId]);

  if (!repoId) return null;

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
      toast.success("AI 自动建档完成", {
        description: res.summary,
      });
    } catch (err) {
      toast.error(`自动建档失败: ${(err as Error).message}`);
    } finally {
      setBootstrapping(false);
    }
  }

  async function handleSave() {
    if (!repoId) return;
    setSaving(true);
    try {
      const res = await api.updateRepoProfile(repoId, {
        pack_yaml: packYaml,
        rubric_md: rubricMd,
        skills_json: skills,
      });
      setProfile(res.profile);
      toast.success("仓库审查规范已保存并即时生效");
    } catch (err) {
      toast.error(`保存失败: ${(err as Error).message}`);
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
      toast.success("已导出 .deepreviewer.zip，可直接解压提交至仓库根目录");
    } catch (err) {
      toast.error(`导出失败: ${(err as Error).message}`);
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

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs">
      <div className="flex max-h-[88vh] w-full max-w-[960px] flex-col overflow-hidden rounded-xl border border-border bg-background shadow-2xl">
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
            <Button
              type="button"
              variant="ghost"
              size="icon"
              onClick={onClose}
              aria-label={t("common.close")}
            >
              <X className="h-4 w-4" />
            </Button>
          </div>
        </div>

        {/* Tabs */}
        <div className="flex items-center justify-between border-b border-border bg-card/40 px-6 py-2">
          <div className="flex items-center gap-1.5">
            {(
              [
                { id: "skills", label: `Skills (${skills.length})` },
                { id: "rubric", label: "rubric.md" },
                { id: "pack", label: "pack.yaml" },
              ] as const
            ).map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                  tab === t.id
                    ? "bg-accent text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {t.label}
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
              正在读取仓库规范配置...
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
                          aria-label={`删除 ${sk.name}`}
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
                          Skill 名称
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
                          路径触发规则 (逗号分隔 glob)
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
                        SKILL.md 内容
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
                    选择左侧 Skill 或点击「一键 AI 自动建档」开始编辑。
                  </div>
                )}
              </div>
            </div>
          ) : tab === "rubric" ? (
            <div>
              <label className="mb-1.5 block text-xs text-muted-foreground">
                rubric.md — 评分维度与误报抑制规则
              </label>
              <textarea
                value={rubricMd}
                onChange={(e) => setRubricMd(e.target.value)}
                rows={16}
                placeholder="# Review Rubric..."
                className="w-full rounded-lg border border-border bg-card p-3 font-mono-code text-xs text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
              />
            </div>
          ) : (
            <div>
              <label className="mb-1.5 block text-xs text-muted-foreground">
                pack.yaml — 声明式语言、沙箱与规范清单
              </label>
              <textarea
                value={packYaml}
                onChange={(e) => setPackYaml(e.target.value)}
                rows={16}
                placeholder="id: my-repo&#10;name: My Repo Pack..."
                className="w-full rounded-lg border border-border bg-card p-3 font-mono-code text-xs text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
              />
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-border px-6 py-3.5">
          <span className="text-xs text-muted-foreground">
            {profile?.bootstrapped_at
              ? `上次建档: ${new Date(profile.bootstrapped_at).toLocaleString()}`
              : "尚未生成自定义建档"}
          </span>
          <div className="flex items-center gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={onClose}>
              {t("common.cancel")}
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={saving}
              onClick={handleSave}
            >
              <Save className="h-3.5 w-3.5" />
              <span>{saving ? t("common.saving") : t("profile.saveProfile")}</span>
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
