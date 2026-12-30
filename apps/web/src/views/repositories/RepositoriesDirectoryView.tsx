"use client";

import { useMemo, useState } from "react";
import {
  ChevronRight,
  FolderGit2,
  GitBranch,
  Plus,
  Search,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { Layout, LayoutContent, LayoutHeader } from "@astryxdesign/core/Layout";
import { Selector } from "@astryxdesign/core/Selector";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useI18n } from "@/lib/i18n";
import type { PullRequestItem, RepositoryItem } from "@/lib/types";

interface RepositoriesDirectoryViewProps {
  repositories: RepositoryItem[];
  prs: PullRequestItem[];
  canAddRepo: boolean;
  busyAction: string | null;
  onSelectRepo: (repoId: string) => void;
  onAddRepo: (
    fullName: string,
    options?: {
      forgeType?: "github" | "gitlab";
      forgeApiBaseUrl?: string;
      reviewLanguage?: "auto" | "en" | "zh";
      sandboxMode?: "auto" | "custom_image" | "readonly_no_sandbox";
    }
  ) => void;
}

export function RepositoriesDirectoryView({
  repositories,
  prs,
  canAddRepo,
  busyAction,
  onSelectRepo,
  onAddRepo,
}: RepositoriesDirectoryViewProps) {
  const { t } = useI18n();
  const [query, setQuery] = useState("");
  const [connectOpen, setConnectOpen] = useState(false);

  const [forgeType, setForgeType] = useState<"github" | "gitlab">("github");
  const [repoName, setRepoName] = useState("");
  const [forgeUrl, setForgeUrl] = useState("");
  const [reviewLang, setReviewLang] = useState<"auto" | "en" | "zh">("auto");
  const [sandboxMode, setSandboxMode] = useState<
    "auto" | "custom_image" | "readonly_no_sandbox"
  >("auto");

  const statsByRepo = useMemo(() => {
    const map = new Map<string, { open: number; findings: number; conflicts: number }>();
    for (const p of prs) {
      const cur = map.get(p.repository_id) || { open: 0, findings: 0, conflicts: 0 };
      if (p.state === "open") {
        cur.open += 1;
        cur.findings += p.open_findings_count || 0;
        if (p.has_conflict) cur.conflicts += 1;
      }
      map.set(p.repository_id, cur);
    }
    return map;
  }, [prs]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return repositories;
    return repositories.filter(
      (r) =>
        r.full_name.toLowerCase().includes(q) ||
        (r.pack_id || "").toLowerCase().includes(q) ||
        (r.forge_type || "github").toLowerCase().includes(q)
    );
  }, [repositories, query]);

  const handleSubmitConnect = () => {
    if (!repoName.trim()) return;
    onAddRepo(repoName.trim(), {
      forgeType,
      forgeApiBaseUrl: forgeUrl.trim() || undefined,
      reviewLanguage: reviewLang,
      sandboxMode,
    });
    setRepoName("");
    setForgeUrl("");
    setConnectOpen(false);
  };

  return (
    <>
      <Layout
        height="fill"
        header={
          <LayoutHeader hasDivider padding={0}>
            <div className="flex flex-wrap items-center justify-between gap-3 bg-background px-6 py-3">
              <div className="flex items-center gap-2.5">
                <Heading level={3} weight="semibold">
                  {t("v3.nav.repositories")}
                </Heading>
                <Text type="code" size="xsm" color="secondary" hasTabularNumbers>
                  {repositories.length}
                </Text>
              </div>

              <div className="flex items-center gap-2">
                <div className="w-60">
                  <TextInput
                    label={t("common.search")}
                    isLabelHidden
                    size="sm"
                    value={query}
                    onChange={setQuery}
                    placeholder={t("settings.repoPlaceholder")}
                    startIcon={<Search className="h-3.5 w-3.5" />}
                    hasClear
                    width="100%"
                  />
                </div>
                {canAddRepo && (
                  <Button
                    size="sm"
                    variant="primary"
                    label={t("v3.repos.connectBtn")}
                    icon={<Plus className="h-3.5 w-3.5" />}
                    onClick={() => setConnectOpen(true)}
                  />
                )}
              </div>
            </div>
          </LayoutHeader>
        }
        content={
          <LayoutContent padding={0}>
            {filtered.length === 0 ? (
              <div className="flex h-full items-center justify-center p-12">
                <EmptyState
                  title={t("prs.noReposTitle")}
                  description={t("prs.noReposDesc")}
                  icon={<FolderGit2 className="h-6 w-6" />}
                  actions={
                    canAddRepo ? (
                      <Button
                        size="md"
                        variant="primary"
                        label={t("v3.repos.connectBtn")}
                        icon={<Plus className="h-4 w-4" />}
                        onClick={() => setConnectOpen(true)}
                      />
                    ) : undefined
                  }
                />
              </div>
            ) : (
              <div className="h-full overflow-y-auto">
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr className="border-b border-border/70 bg-rail/30 text-[11.5px] font-medium text-muted-foreground">
                      <th className="px-6 py-2.5">{t("analytics.colRepo")}</th>
                      <th className="px-4 py-2.5">PRs</th>
                      <th className="px-4 py-2.5">Skill Pack</th>
                      <th className="px-4 py-2.5">{t("settings.repoFieldSandbox")}</th>
                      <th className="px-4 py-2.5">{t("settings.repoFieldAutomation")}</th>
                      <th className="w-10 px-6 py-2.5" />
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/70">
                    {filtered.map((repo) => {
                      const st = statsByRepo.get(repo.id) || {
                        open: 0,
                        findings: 0,
                        conflicts: 0,
                      };
                      return (
                        <tr
                          key={repo.id}
                          data-repo-row={repo.id}
                          onClick={() => onSelectRepo(repo.id)}
                          className="cursor-pointer transition-colors hover:bg-accent/40"
                        >
                          <td className="px-6 py-3.5">
                            <div className="flex items-center gap-3">
                              <FolderGit2 className="h-4 w-4 shrink-0 text-[var(--ai-accent)]" />
                              <div className="min-w-0">
                                <div className="flex items-center gap-2">
                                  <span className="font-mono-code text-[13.5px] font-medium text-foreground">
                                    {repo.full_name}
                                  </span>
                                  <Badge
                                    variant={repo.forge_type === "gitlab" ? "warning" : "neutral"}
                                    label={repo.forge_type === "gitlab" ? "GitLab" : "GitHub"}
                                  />
                                </div>
                                <div className="mt-0.5 flex items-center gap-2 font-mono-code text-[11.5px] text-muted-foreground">
                                  <span className="inline-flex items-center gap-1">
                                    <GitBranch className="h-3 w-3" />
                                    {repo.default_branch}
                                  </span>
                                  <span>·</span>
                                  <span>{repo.review_language || "auto"}</span>
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className="px-4 py-3.5">
                            <div className="flex items-center gap-2.5 font-mono-code text-xs tabular-nums">
                              <span className="inline-flex items-center gap-1.5 text-foreground">
                                <StatusDot
                                  variant={
                                    st.conflicts > 0
                                      ? "error"
                                      : st.findings > 0
                                        ? "warning"
                                        : "success"
                                  }
                                  label={`${st.open} open`}
                                />
                                <span>{st.open} open</span>
                              </span>
                              {st.findings > 0 && (
                                <span className="text-muted-foreground">
                                  · {st.findings} findings
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="px-4 py-3.5">
                            <span className="font-mono-code text-xs text-muted-foreground">
                              {repo.pack_id}
                            </span>
                          </td>
                          <td className="px-4 py-3.5 font-mono-code text-xs text-muted-foreground">
                            {repo.sandbox_mode || "auto"} · {repo.sandbox_network_mode || "bridge"}
                          </td>
                          <td className="px-4 py-3.5">
                            <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                              <StatusDot
                                variant={repo.webhook_enabled ? "accent" : "neutral"}
                                label={repo.webhook_enabled ? "Webhook" : "Zero-Webhook"}
                              />
                              <span>
                                {repo.webhook_enabled
                                  ? t("settings.webhookToggleOn")
                                  : t("settings.webhookToggleOff")}
                              </span>
                            </span>
                          </td>
                          <td className="px-6 py-3.5 text-right text-muted-foreground">
                            <ChevronRight className="inline h-4 w-4" />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </LayoutContent>
        }
      />

      {/* Connect Repository Astryx Dialog */}
      <Dialog
        isOpen={connectOpen}
        onOpenChange={setConnectOpen}
        width={520}
      >
        <div className="space-y-4">
          <DialogHeader
            title={t("v3.repos.connectBtn")}
            onOpenChange={setConnectOpen}
          />
          <div className="space-y-3">
            <Selector
              label="Forge"
              size="sm"
              value={forgeType}
              onChange={(val) => {
                if (val === "github" || val === "gitlab") setForgeType(val);
              }}
              options={[
                { value: "github", label: t("settings.forgeTypeGithub") },
                { value: "gitlab", label: t("settings.forgeTypeGitlab") },
              ]}
            />
            <TextInput
              label={t("analytics.colRepo")}
              size="sm"
              value={repoName}
              onChange={setRepoName}
              placeholder={
                forgeType === "gitlab"
                  ? t("settings.gitlabRepoPlaceholder")
                  : t("settings.repoPlaceholder")
              }
              width="100%"
            />
            <TextInput
              label="Forge API Base URL"
              size="sm"
              value={forgeUrl}
              onChange={setForgeUrl}
              placeholder={
                forgeType === "gitlab"
                  ? t("settings.gitlabUrlPlaceholder")
                  : t("settings.ghesPlaceholder")
              }
              width="100%"
            />
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Selector
                label={t("settings.repoFieldLang")}
                size="sm"
                value={reviewLang}
                onChange={(val) => {
                  if (val === "auto" || val === "en" || val === "zh") setReviewLang(val);
                }}
                options={[
                  { value: "auto", label: t("settings.reviewLangAuto") },
                  { value: "en", label: t("settings.reviewLangEn") },
                  { value: "zh", label: t("settings.reviewLangZh") },
                ]}
              />
              <Selector
                label={t("settings.repoFieldSandbox")}
                size="sm"
                value={sandboxMode}
                onChange={(val) => {
                  if (
                    val === "auto" ||
                    val === "custom_image" ||
                    val === "readonly_no_sandbox"
                  ) {
                    setSandboxMode(val);
                  }
                }}
                options={[
                  { value: "auto", label: t("settings.sandboxAuto") },
                  { value: "readonly_no_sandbox", label: t("settings.sandboxReadonly") },
                  { value: "custom_image", label: t("settings.sandboxCustom") },
                ]}
              />
            </div>
          </div>
          <div className="flex items-center justify-end gap-2 pt-2">
            <Button
              size="sm"
              variant="ghost"
              label={t("common.cancel")}
              onClick={() => setConnectOpen(false)}
            />
            <Button
              size="sm"
              variant="primary"
              label={t("common.add")}
              icon={<Plus className="h-3.5 w-3.5" />}
              isLoading={busyAction === "add-repo"}
              isDisabled={!repoName.trim()}
              onClick={handleSubmitConnect}
            />
          </div>
        </div>
      </Dialog>
    </>
  );
}
