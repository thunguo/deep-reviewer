"use client";

import { useMemo, useState } from "react";
import {
  Activity,
  BookOpen,
  FolderGit2,
  GitBranch,
  GitMerge,
  GitPullRequest,
  GitPullRequestClosed,
  GitPullRequestDraft,
  RefreshCw,
  SlidersHorizontal,
  Trash2,
  Webhook,
} from "lucide-react";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { BreadcrumbItem, Breadcrumbs } from "@astryxdesign/core/Breadcrumbs";
import { Button } from "@astryxdesign/core/Button";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { Layout, LayoutContent, LayoutHeader } from "@astryxdesign/core/Layout";
import { Section } from "@astryxdesign/core/Section";
import { Selector } from "@astryxdesign/core/Selector";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Switch } from "@astryxdesign/core/Switch";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { api } from "@/lib/api";
import { formatPrNumber, getStageMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { useNotify } from "@/lib/notify";
import type { RepoWorkspaceTabId } from "@/lib/routes";
import type {
  AnalyticsSummaryData,
  PullRequestItem,
  RepositoryItem,
} from "@/lib/types";
import { AnalyticsDashboard } from "@/components/AnalyticsDashboard";
import { RepoProfileEditor } from "@/components/RepoProfileEditor";

interface RepositoryWorkspaceViewProps {
  repo: RepositoryItem;
  repositories: RepositoryItem[];
  prs: PullRequestItem[];
  activeTab: RepoWorkspaceTabId;
  onChangeTab: (tab: RepoWorkspaceTabId) => void;
  onBackToDirectory: () => void;
  onSwitchRepo: (repoId: string) => void;
  onOpenPr: (prId: string) => void;
  onSyncPrs: () => void;
  onUpdateRepo?: (repoId: string, payload: Record<string, unknown>) => void;
  onDeleteRepo?: (repoId: string) => void;
  analyticsData?: AnalyticsSummaryData;
  analyticsLoading: boolean;
  analyticsFetching: boolean;
  analyticsDays: number;
  onChangeAnalyticsDays: (days: number) => void;
  onRefreshAnalytics: () => void;
  isAdmin: boolean;
  busyAction: string | null;
}

export function RepositoryWorkspaceView({
  repo,
  repositories,
  prs,
  activeTab,
  onChangeTab,
  onBackToDirectory,
  onSwitchRepo,
  onOpenPr,
  onSyncPrs,
  onUpdateRepo,
  onDeleteRepo,
  analyticsData,
  analyticsLoading,
  analyticsFetching,
  analyticsDays,
  onChangeAnalyticsDays,
  onRefreshAnalytics,
  isAdmin,
  busyAction,
}: RepositoryWorkspaceViewProps) {
  const { locale, t } = useI18n();
  const notify = useNotify();
  const [quotaDraft, setQuotaDraft] = useState<string>(
    repo.contributor_daily_limit != null
      ? String(repo.contributor_daily_limit)
      : ""
  );
  const [secretDraft, setSecretDraft] = useState("");
  const [revealedSecret, setRevealedSecret] = useState<string | null>(null);
  const [rotatingSecret, setRotatingSecret] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);

  const repoPrs = useMemo(
    () => prs.filter((p) => p.repository_id === repo.id),
    [prs, repo.id]
  );

  const webhookUrl = useMemo(() => {
    const origin =
      typeof window !== "undefined"
        ? window.location.origin
        : "https://your-host";
    const path =
      repo.webhook_path ||
      (repo.forge_type === "gitlab"
        ? "/api/webhooks/gitlab"
        : "/api/webhooks/github");
    return `${origin}${path}`;
  }, [repo.webhook_path, repo.forge_type]);

  const handleRotateWebhookSecret = async () => {
    setRotatingSecret(true);
    try {
      const res = await api.rotateRepoWebhookSecret(repo.id);
      setRevealedSecret(res.webhook_secret);
      notify.success(t("toast.webhookSecretRotated"));
      onUpdateRepo?.(repo.id, {});
    } catch (err) {
      notify.error(t("toast.opFail", { err: (err as Error).message }));
    } finally {
      setRotatingSecret(false);
    }
  };

  return (
    <>
      <Layout
        height="fill"
        header={
          <LayoutHeader hasDivider padding={0}>
            <div className="bg-background">
              {/* Top Row: Astryx Breadcrumbs (with live repo switcher) + Sync */}
              <div className="flex flex-wrap items-center justify-between gap-3 px-6 py-3">
                <div className="flex items-center gap-2.5">
                  <Breadcrumbs>
                    <BreadcrumbItem onClick={onBackToDirectory}>
                      {t("v3.nav.repositories")}
                    </BreadcrumbItem>
                    <BreadcrumbItem
                      isCurrent
                      startIcon={
                        <FolderGit2 className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                      }
                      menu={repositories.map((r) => ({
                        id: r.id,
                        label: r.full_name,
                        onClick: () => onSwitchRepo(r.id),
                      }))}
                    >
                      {repo.full_name}
                    </BreadcrumbItem>
                  </Breadcrumbs>
                  <Badge
                    variant={
                      repo.forge_type === "gitlab" ? "warning" : "neutral"
                    }
                    label={repo.forge_type === "gitlab" ? "GitLab" : "GitHub"}
                  />
                  <span className="hidden items-center gap-1 font-mono-code text-xs text-muted-foreground sm:inline-flex">
                    <GitBranch className="h-3 w-3" />
                    <span>{repo.default_branch}</span>
                  </span>
                </div>

                <Button
                  size="sm"
                  variant="secondary"
                  label={t("prs.syncBtn")}
                  icon={
                    <RefreshCw
                      className={`h-3.5 w-3.5 ${busyAction === "sync-prs" ? "animate-spin" : ""}`}
                    />
                  }
                  isLoading={busyAction === "sync-prs"}
                  onClick={onSyncPrs}
                />
              </div>

              {/* Bottom Row: Unified Repository Entity Tabs */}
              <div className="border-t border-border/50 px-6">
                <TabList
                  value={activeTab}
                  onChange={(val) => onChangeTab(val as RepoWorkspaceTabId)}
                  size="sm"
                  edge="outsetStart"
                >
                  <Tab
                    value="prs"
                    label={t("v3.repos.tabPrs")}
                    icon={<GitPullRequest className="h-3.5 w-3.5" />}
                    endContent={
                      <span className="font-mono-code text-[11px] tabular-nums text-muted-foreground">
                        {repoPrs.length}
                      </span>
                    }
                  />
                  <Tab
                    value="rules"
                    label={t("v3.repos.tabRules")}
                    icon={<BookOpen className="h-3.5 w-3.5" />}
                  />
                  {isAdmin && (
                    <Tab
                      value="automation"
                      label={t("v3.repos.tabAutomation")}
                      icon={<SlidersHorizontal className="h-3.5 w-3.5" />}
                    />
                  )}
                  <Tab
                    value="health"
                    label={t("v3.repos.tabHealth")}
                    icon={<Activity className="h-3.5 w-3.5" />}
                  />
                </TabList>
              </div>
            </div>
          </LayoutHeader>
        }
        content={
          <LayoutContent padding={0}>
            <div className="h-full overflow-y-auto">
              {/* TAB 1: Scoped Pull Requests */}
              {activeTab === "prs" &&
                (repoPrs.length === 0 ? (
                  <div className="flex h-full items-center justify-center p-12">
                    <EmptyState
                      title={t("prs.emptyTitle")}
                      description={t("prs.emptyDesc")}
                      actions={
                        <Button
                          size="sm"
                          variant="secondary"
                          label={t("prs.syncBtn")}
                          icon={<RefreshCw className="h-3.5 w-3.5" />}
                          onClick={onSyncPrs}
                        />
                      }
                    />
                  </div>
                ) : (
                  <div className="divide-y divide-border/70">
                    {repoPrs.map((pr) => {
                      const sm = getStageMeta(pr.review_stage, locale);
                      const dotVar =
                        sm.tone === "emerald"
                          ? "success"
                          : sm.tone === "scarlet"
                            ? "error"
                            : sm.tone === "amber"
                              ? "warning"
                              : sm.tone === "cobalt"
                                ? "accent"
                                : "neutral";
                      return (
                        <div
                          key={pr.id}
                          onClick={() => onOpenPr(pr.id)}
                          className="flex cursor-pointer items-center justify-between gap-4 px-6 py-3 transition-colors hover:bg-accent/40"
                        >
                          <div className="flex min-w-0 items-center gap-3">
                            {pr.state === "merged" ? (
                              <GitMerge className="h-4 w-4 shrink-0 text-[var(--color-data-categorical-4,#8b5cf6)]" />
                            ) : pr.state === "closed" ? (
                              <GitPullRequestClosed className="h-4 w-4 shrink-0 text-[var(--tone-rose)]" />
                            ) : pr.draft ? (
                              <GitPullRequestDraft className="h-4 w-4 shrink-0 text-muted-foreground" />
                            ) : (
                              <GitPullRequest className="h-4 w-4 shrink-0 text-[var(--tone-emerald)]" />
                            )}
                            <div className="min-w-0">
                              <div className="flex items-center gap-2">
                                <span className="font-mono-code text-xs tabular-nums text-muted-foreground">
                                  {formatPrNumber(pr)}
                                </span>
                                <span className="truncate text-[13.5px] font-medium text-foreground">
                                  {pr.title}
                                </span>
                              </div>
                              <div className="mt-0.5 flex items-center gap-2 font-mono-code text-[11.5px] text-muted-foreground">
                                <span>@{pr.author_login}</span>
                                <span>·</span>
                                <span className="truncate">{pr.head_branch}</span>
                              </div>
                            </div>
                          </div>

                          <div className="flex shrink-0 items-center gap-4 text-xs">
                            <span className="inline-flex items-center gap-1.5">
                              <StatusDot variant={dotVar} label={sm.label} />
                              <span>{sm.label}</span>
                            </span>
                            <span className="font-mono-code tabular-nums">
                              <span className="text-[var(--tone-emerald-fg)]">
                                +{pr.additions}
                              </span>{" "}
                              <span className="text-[var(--tone-rose-fg)]">
                                -{pr.deletions}
                              </span>
                            </span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ))}

              {/* TAB 2: .deepreviewer/ Rules, Checks Dry-Run & Memory */}
              {activeTab === "rules" && (
                <div className="p-6">
                  <RepoProfileEditor
                    key={repo.id}
                    repoId={repo.id}
                    repoFullName={repo.full_name}
                    embedded
                  />
                </div>
              )}

              {/* TAB 3: Borderless Automation, Sandbox, Webhook & Quota (Strict Left-Label / Right-Control Order) */}
              {activeTab === "automation" && isAdmin && onUpdateRepo && (
                <div className="mx-auto max-w-[820px] px-6 py-4">
                  <Section variant="transparent" dividers={["bottom"]} padding={5}>
                    <div className="space-y-4">
                      <div>
                        <Heading level={4} weight="semibold">
                          {t("settings.repoFieldSandbox")} &{" "}
                          {t("settings.repoFieldLang")}
                        </Heading>
                        <Text
                          type="supporting"
                          color="secondary"
                          size="xsm"
                          display="block"
                        >
                          {t("settings.sectionReposDesc")}
                        </Text>
                      </div>

                      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                        <Selector
                          label={t("settings.repoFieldLang")}
                          size="sm"
                          value={repo.review_language || "auto"}
                          onChange={(val) =>
                            val && onUpdateRepo(repo.id, { review_language: val })
                          }
                          options={[
                            { value: "auto", label: t("settings.reviewLangAuto") },
                            { value: "en", label: t("settings.reviewLangEn") },
                            { value: "zh", label: t("settings.reviewLangZh") },
                          ]}
                        />
                        <Selector
                          label={t("settings.repoFieldSandbox")}
                          size="sm"
                          value={repo.sandbox_mode || "auto"}
                          onChange={(val) =>
                            val && onUpdateRepo(repo.id, { sandbox_mode: val })
                          }
                          options={[
                            { value: "auto", label: t("settings.sandboxAuto") },
                            {
                              value: "readonly_no_sandbox",
                              label: t("settings.sandboxReadonly"),
                            },
                            {
                              value: "custom_image",
                              label: t("settings.sandboxCustom"),
                            },
                          ]}
                        />
                        <Selector
                          label={t("settings.repoFieldNetwork")}
                          size="sm"
                          value={repo.sandbox_network_mode || "bridge"}
                          onChange={(val) =>
                            val &&
                            onUpdateRepo(repo.id, { sandbox_network_mode: val })
                          }
                          options={[
                            {
                              value: "bridge",
                              label: t("settings.sandboxNetBridge"),
                            },
                            {
                              value: "none",
                              label: t("settings.sandboxNetNone"),
                            },
                          ]}
                        />
                        <Selector
                          label={t("settings.repoFieldCommitStatus")}
                          size="sm"
                          value={repo.commit_status_mode || "off"}
                          onChange={(val) =>
                            val &&
                            onUpdateRepo(repo.id, { commit_status_mode: val })
                          }
                          options={[
                            {
                              value: "off",
                              label: t("settings.commitStatusOff"),
                            },
                            {
                              value: "on_publish",
                              label: t("settings.commitStatusOnPublish"),
                            },
                            {
                              value: "on_review",
                              label: t("settings.commitStatusOnReview"),
                            },
                          ]}
                        />
                      </div>
                    </div>
                  </Section>

                  <Section variant="transparent" dividers={["bottom"]} padding={5}>
                    <div className="space-y-4">
                      <Heading level={4} weight="semibold">
                        {t("settings.repoAdvancedBtn")}
                      </Heading>

                      {/* Consistent Left-Label / Right-Switch Row */}
                      <div className="divide-y divide-border/60">
                        <div className="flex items-center justify-between gap-4 py-3">
                          <div className="min-w-0">
                            <div className="text-[13px] font-medium text-foreground">
                              {t("settings.repoAutoReviewLabel")}
                            </div>
                            <div className="text-xs text-muted-foreground">
                              {repo.auto_review_enabled !== false
                                ? t("settings.repoAutoReviewOn")
                                : t("settings.repoAutoReviewOff")}
                            </div>
                          </div>
                          <Switch
                            label={t("settings.repoAutoReviewLabel")}
                            isLabelHidden
                            value={repo.auto_review_enabled !== false}
                            onChange={(checked) =>
                              onUpdateRepo(repo.id, {
                                auto_review_enabled: checked,
                              })
                            }
                          />
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-4 py-3">
                          <div className="min-w-0">
                            <div className="text-[13px] font-medium text-foreground">
                              {t("settings.repoQuotaLabel")}
                            </div>
                            <div className="text-xs text-muted-foreground">
                              {t("settings.repoQuotaPlaceholder")}
                            </div>
                          </div>
                          <div className="flex items-center gap-2">
                            <div className="w-32">
                              <TextInput
                                label={t("settings.repoQuotaLabel")}
                                isLabelHidden
                                size="sm"
                                value={quotaDraft}
                                onChange={setQuotaDraft}
                                placeholder={t("settings.repoQuotaPlaceholder")}
                                width="100%"
                              />
                            </div>
                            <Button
                              size="sm"
                              variant="secondary"
                              label={t("settings.repoQuotaSave")}
                              onClick={() => {
                                const trimmed = quotaDraft.trim();
                                if (!trimmed) {
                                  onUpdateRepo(repo.id, {
                                    clear_contributor_daily_limit: true,
                                  });
                                } else {
                                  onUpdateRepo(repo.id, {
                                    contributor_daily_limit: Math.max(
                                      0,
                                      Number(trimmed) || 0
                                    ),
                                  });
                                }
                              }}
                            />
                            {repo.contributor_daily_limit != null && (
                              <Button
                                size="sm"
                                variant="ghost"
                                label={t("settings.repoQuotaClear")}
                                onClick={() => {
                                  setQuotaDraft("");
                                  onUpdateRepo(repo.id, {
                                    clear_contributor_daily_limit: true,
                                  });
                                }}
                              />
                            )}
                          </div>
                        </div>
                      </div>
                    </div>
                  </Section>

                  <Section variant="transparent" dividers={["bottom"]} padding={5}>
                    <div className="space-y-4">
                      {/* Consistent Left-Label / Right-Switch Row */}
                      <div className="flex items-center justify-between gap-4">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <Webhook className="h-4 w-4 text-[var(--ai-accent)]" />
                            <Heading level={4} weight="semibold">
                              {t("settings.webhookUrlLabel")}
                            </Heading>
                          </div>
                          <div className="mt-0.5 text-xs text-muted-foreground">
                            {repo.webhook_enabled
                              ? t("settings.webhookToggleOn")
                              : t("settings.webhookToggleOff")}
                          </div>
                        </div>
                        <Switch
                          label={t("settings.webhookUrlLabel")}
                          isLabelHidden
                          value={Boolean(repo.webhook_enabled)}
                          onChange={(checked) =>
                            onUpdateRepo(repo.id, { webhook_enabled: checked })
                          }
                        />
                      </div>

                      <CodeBlock
                        language="plaintext"
                        code={webhookUrl}
                        hasCopyButton
                        hasLanguageLabel={false}
                      />

                      <Text
                        type="supporting"
                        color="secondary"
                        size="xsm"
                        display="block"
                      >
                        {repo.forge_type === "gitlab"
                          ? t("settings.webhookEventsGitlab")
                          : t("settings.webhookEventsGithub")}
                      </Text>

                      <div className="space-y-3 border-t border-border/60 pt-4">
                        <div className="flex flex-wrap items-center justify-between gap-3">
                          <div className="flex items-center gap-2 text-xs">
                            <span className="font-medium text-foreground">
                              {t("settings.webhookSecretLabel")}
                            </span>
                            <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                              <StatusDot
                                variant={
                                  repo.has_webhook_secret ? "success" : "neutral"
                                }
                                label={
                                  repo.has_webhook_secret
                                    ? t("settings.webhookSecretSet")
                                    : t("settings.webhookSecretUnset")
                                }
                              />
                              <span>
                                {repo.has_webhook_secret
                                  ? t("settings.webhookSecretSet")
                                  : t("settings.webhookSecretUnset")}
                              </span>
                            </span>
                          </div>
                          <Button
                            size="sm"
                            variant="secondary"
                            label={
                              rotatingSecret
                                ? t("settings.webhookRotating")
                                : t("settings.webhookRotateBtn")
                            }
                            isLoading={rotatingSecret}
                            onClick={() => void handleRotateWebhookSecret()}
                          />
                        </div>

                        {revealedSecret && (
                          <Banner
                            status="success"
                            title={t("settings.webhookRevealHint")}
                            description={revealedSecret}
                          />
                        )}

                        <div className="flex items-end gap-2">
                          <div className="flex-1">
                            <TextInput
                              label={t("settings.webhookSecretLabel")}
                              isLabelHidden
                              size="sm"
                              value={secretDraft}
                              onChange={setSecretDraft}
                              placeholder={t("settings.webhookManualPlaceholder")}
                              width="100%"
                            />
                          </div>
                          <Button
                            size="sm"
                            variant="secondary"
                            label={t("settings.webhookSaveSecret")}
                            isDisabled={!secretDraft.trim()}
                            onClick={() => {
                              onUpdateRepo(repo.id, {
                                webhook_secret: secretDraft.trim(),
                              });
                              setSecretDraft("");
                            }}
                          />
                          {repo.has_webhook_secret && (
                            <Button
                              size="sm"
                              variant="ghost"
                              label={t("settings.webhookClearSecret")}
                              onClick={() => {
                                setRevealedSecret(null);
                                onUpdateRepo(repo.id, {
                                  clear_webhook_secret: true,
                                });
                              }}
                            />
                          )}
                        </div>
                      </div>
                    </div>
                  </Section>

                  {onDeleteRepo && repositories.length > 1 && (
                    <Section variant="transparent" padding={5}>
                      <div className="flex items-center justify-between gap-4">
                        <div>
                          <Heading level={5} weight="semibold">
                            {t("settings.removeRepoAria", {
                              repo: repo.full_name,
                            })}
                          </Heading>
                          <Text type="supporting" color="secondary" size="xsm">
                            {repo.full_name}
                          </Text>
                        </div>
                        <Button
                          size="sm"
                          variant="destructive"
                          label={t("common.delete")}
                          icon={<Trash2 className="h-3.5 w-3.5" />}
                          onClick={() => setDeleteDialogOpen(true)}
                        />
                      </div>
                    </Section>
                  )}
                </div>
              )}

              {/* TAB 4: Scoped Repository Health & Insights */}
              {activeTab === "health" && (
                <AnalyticsDashboard
                  data={analyticsData}
                  isLoading={analyticsLoading}
                  isFetching={analyticsFetching}
                  repositories={[repo]}
                  selectedRepoId={repo.id}
                  windowDays={analyticsDays}
                  onSelectRepoId={() => {}}
                  onSelectWindowDays={onChangeAnalyticsDays}
                  onRefresh={onRefreshAnalytics}
                  onOpenPrs={() => onChangeTab("prs")}
                />
              )}
            </div>
          </LayoutContent>
        }
      />

      {onDeleteRepo && (
        <AlertDialog
          isOpen={deleteDialogOpen}
          onOpenChange={setDeleteDialogOpen}
          title={t("settings.removeRepoAria", { repo: repo.full_name })}
          description={repo.full_name}
          actionLabel={t("common.delete")}
          cancelLabel={t("common.cancel")}
          actionVariant="destructive"
          onAction={() => {
            setDeleteDialogOpen(false);
            onDeleteRepo(repo.id);
            onBackToDirectory();
          }}
        />
      )}
    </>
  );
}
