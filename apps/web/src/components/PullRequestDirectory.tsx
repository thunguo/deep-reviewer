"use client";

import { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  ExternalLink,
  FolderGit2,
  GitBranch,
  GitMerge,
  GitPullRequest,
  GitPullRequestClosed,
  GitPullRequestDraft,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  XCircle,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { Selector } from "@astryxdesign/core/Selector";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import type { PullRequestItem, RepositoryItem, UserProfile } from "@/lib/types";
import { formatPrNumber, getStageMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";

type StageFilter =
  | "ALL"
  | "DRAFT_READY"
  | "UNREVIEWED"
  | "AWAITING_RESOLUTION"
  | "READY_TO_MERGE"
  | "MERGED";

type SortMode = "updated" | "findings" | "diff";

interface PullRequestDirectoryProps {
  prs: PullRequestItem[];
  repositories: RepositoryItem[];
  selectedRepoId: string | null;
  onSelectRepoId: (repoId: string | null) => void;
  user?: UserProfile;
  isSyncing: boolean;
  isScanningAutoReview?: boolean;
  isBatchReviewing?: boolean;
  busyPrId: string | null;
  onSyncPullRequests: () => void;
  onTriggerAutoReviewScan?: () => void;
  onBatchReview?: (prIds: string[]) => Promise<void>;
  onOpenPullRequest: (prId: string) => void;
  onQuickStartReview: (prId: string) => void;
  onAddRepository?: () => void;
}

function stageBadgeVariant(
  tone: string
): "neutral" | "info" | "success" | "warning" | "error" {
  if (tone === "emerald") return "success";
  if (tone === "scarlet") return "error";
  if (tone === "amber") return "warning";
  if (tone === "cobalt") return "info";
  return "neutral";
}

export function PullRequestDirectory({
  prs,
  repositories,
  selectedRepoId,
  onSelectRepoId,
  user,
  isSyncing,
  isScanningAutoReview = false,
  isBatchReviewing = false,
  busyPrId,
  onSyncPullRequests,
  onTriggerAutoReviewScan,
  onBatchReview,
  onOpenPullRequest,
  onQuickStartReview,
  onAddRepository,
}: PullRequestDirectoryProps) {
  const { locale, t } = useI18n();
  const [stageFilter, setStageFilter] = useState<StageFilter>("ALL");
  const [query, setQuery] = useState("");
  const [onlyConflict, setOnlyConflict] = useState(false);
  const [onlyCiFail, setOnlyCiFail] = useState(false);
  const [onlyDraft, setOnlyDraft] = useState(false);
  const [labelFilter, setLabelFilter] = useState<string>("__all__");
  const [authorFilter, setAuthorFilter] = useState<string>("__all__");
  const [sortMode, setSortMode] = useState<SortMode>("updated");
  const [batchSelectedIds, setBatchSelectedIds] = useState<string[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  const role = user?.role || "contributor";
  const canBatchSelect = (role === "admin" || role === "maintainer") && Boolean(onBatchReview);
  const activeRepo =
    repositories.find((r) => r.id === selectedRepoId) || repositories[0] || null;

  const availableLabels = useMemo(() => {
    const set = new Set<string>();
    for (const p of prs) {
      for (const lbl of p.labels || []) {
        if (lbl) set.add(lbl);
      }
    }
    return Array.from(set).sort();
  }, [prs]);

  const availableAuthors = useMemo(() => {
    const set = new Set<string>();
    for (const p of prs) {
      if (p.author_login) set.add(p.author_login);
    }
    return Array.from(set).sort();
  }, [prs]);

  const counts = useMemo(() => {
    const isOpen = (p: PullRequestItem) => p.state === "open";
    return {
      all: prs.length,
      draftReady: prs.filter(
        (p) =>
          isOpen(p) &&
          p.has_unpublished_review_draft &&
          p.review_stage !== "UNREVIEWED"
      ).length,
      unreviewed: prs.filter((p) => isOpen(p) && p.review_stage === "UNREVIEWED").length,
      awaiting: prs.filter(
        (p) =>
          isOpen(p) &&
          (p.review_stage === "AWAITING_RESOLUTION" || p.open_findings_count > 0)
      ).length,
      readyToMerge: prs.filter(
        (p) =>
          isOpen(p) &&
          (p.review_stage === "READY_TO_MERGE" || p.can_merge)
      ).length,
      merged: prs.filter((p) => p.state === "merged").length,
    };
  }, [prs]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = prs.filter((p) => {
      if (stageFilter === "DRAFT_READY" && !p.has_unpublished_review_draft) return false;
      if (stageFilter === "UNREVIEWED" && (p.state !== "open" || p.review_stage !== "UNREVIEWED"))
        return false;
      if (
        stageFilter === "AWAITING_RESOLUTION" &&
        !(p.state === "open" && (p.review_stage === "AWAITING_RESOLUTION" || p.open_findings_count > 0))
      )
        return false;
      if (
        stageFilter === "READY_TO_MERGE" &&
        !(p.state === "open" && (p.review_stage === "READY_TO_MERGE" || p.can_merge))
      )
        return false;
      if (stageFilter === "MERGED" && p.state !== "merged") return false;
      if (onlyConflict && !p.has_conflict) return false;
      if (onlyCiFail && p.ci_status !== "failing" && p.ci_status !== "failure") return false;
      if (onlyDraft && !p.draft) return false;
      if (labelFilter !== "__all__" && !(p.labels || []).includes(labelFilter)) return false;
      if (authorFilter !== "__all__" && p.author_login !== authorFilter) return false;
      if (q) {
        const hay = `${p.pr_number} #${p.pr_number} !${p.pr_number} ${p.title} ${p.author_login} ${p.repository_full_name} ${p.head_branch}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const sorted = [...list];
    if (sortMode === "findings") {
      sorted.sort((a, b) => (b.open_findings_count || 0) - (a.open_findings_count || 0));
    } else if (sortMode === "diff") {
      sorted.sort(
        (a, b) =>
          (b.additions || 0) + (b.deletions || 0) - ((a.additions || 0) + (a.deletions || 0))
      );
    } else {
      sorted.sort((a, b) => (b.updated_at || "").localeCompare(a.updated_at || ""));
    }
    return sorted;
  }, [
    prs,
    stageFilter,
    query,
    onlyConflict,
    onlyCiFail,
    onlyDraft,
    labelFilter,
    authorFilter,
    sortMode,
  ]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pageItems = filtered.slice((safePage - 1) * pageSize, safePage * pageSize);

  useEffect(() => {
    setPage(1);
  }, [stageFilter, query, onlyConflict, onlyCiFail, onlyDraft, labelFilter, authorFilter, sortMode, selectedRepoId]);

  const toggleBatchItem = (id: string) => {
    setBatchSelectedIds((prev) =>
      prev.includes(id)
        ? prev.filter((x) => x !== id)
        : prev.length < 5
          ? [...prev, id]
          : prev
    );
  };

  const handleRunBatch = async () => {
    if (!onBatchReview || batchSelectedIds.length === 0) return;
    await onBatchReview(batchSelectedIds);
    setBatchSelectedIds([]);
  };

  const hasActiveFilters =
    stageFilter !== "ALL" ||
    Boolean(query.trim()) ||
    onlyConflict ||
    onlyCiFail ||
    onlyDraft ||
    labelFilter !== "__all__" ||
    authorFilter !== "__all__";

  return (
    <div className="mx-auto w-full max-w-[1280px] space-y-5 px-6 py-7 lg:px-8">
      {/* Row 1: Calm Header + Search + Primary Actions */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="space-y-0.5">
          <div className="flex items-center gap-2.5">
            <Heading level={2}>
              {role === "contributor" ? t("nav.myPrs") : t("nav.reviewQueue")}
            </Heading>
            <Badge variant="neutral" label={String(filtered.length)} />
          </div>
          {activeRepo && selectedRepoId && (
            <div className="flex items-center gap-2">
              <Text type="supporting" color="secondary">
                {activeRepo.full_name}
              </Text>
              <button
                type="button"
                onClick={() => onSelectRepoId(null)}
                className="text-xs font-medium text-[var(--ai-accent)] hover:underline cursor-pointer"
              >
                {t("nav.allRepos")}
              </button>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="w-64">
            <TextInput
              label={t("prs.searchPlaceholder")}
              isLabelHidden
              value={query}
              onChange={(val) => setQuery(val)}
              placeholder={t("prs.searchPlaceholder")}
              startIcon={<Search className="h-3.5 w-3.5" />}
              size="sm"
              hasClear
              width="100%"
            />
          </div>

          {onTriggerAutoReviewScan && (role === "admin" || role === "maintainer") && (
            <Button
              variant="secondary"
              size="sm"
              isLoading={isScanningAutoReview}
              icon={<Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
              label={t("prs.autoReviewBtn")}
              onClick={onTriggerAutoReviewScan}
            />
          )}

          <Button
            variant="secondary"
            size="sm"
            isLoading={isSyncing}
            icon={<RefreshCw className="h-3.5 w-3.5" />}
            label={t("prs.syncBtn")}
            onClick={onSyncPullRequests}
          />
        </div>
      </div>

      {/* Row 2: Astryx Stage Tabs */}
      <TabList
        value={stageFilter}
        onChange={(val) => setStageFilter(val as StageFilter)}
        size="sm"
        hasDivider
        edge="bleed"
      >
        <Tab
          value="ALL"
          label={t("prs.filterAll")}
          endContent={<Badge variant="neutral" label={String(counts.all)} />}
        />
        <Tab
          value="DRAFT_READY"
          label={t("prs.filterDraftReady")}
          endContent={
            counts.draftReady > 0 ? (
              <Badge variant="info" label={String(counts.draftReady)} />
            ) : undefined
          }
        />
        <Tab
          value="UNREVIEWED"
          label={t("prs.filterUnreviewed")}
          endContent={
            counts.unreviewed > 0 ? (
              <Badge variant="neutral" label={String(counts.unreviewed)} />
            ) : undefined
          }
        />
        <Tab
          value="AWAITING_RESOLUTION"
          label={t("prs.filterAwaiting")}
          endContent={
            counts.awaiting > 0 ? (
              <Badge variant="error" label={String(counts.awaiting)} />
            ) : undefined
          }
        />
        <Tab
          value="READY_TO_MERGE"
          label={t("prs.filterReady")}
          endContent={
            counts.readyToMerge > 0 ? (
              <Badge variant="success" label={String(counts.readyToMerge)} />
            ) : undefined
          }
        />
        <Tab
          value="MERGED"
          label={t("prs.filterMerged")}
          endContent={
            counts.merged > 0 ? (
              <Badge variant="neutral" label={String(counts.merged)} />
            ) : undefined
          }
        />
      </TabList>

      {/* Row 3: Refined Astryx Filter Strip (Zero Bare Native Selects) */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant={onlyConflict ? "primary" : "ghost"}
            size="sm"
            label={t("prs.filterConflict")}
            onClick={() => setOnlyConflict((v) => !v)}
          />
          <Button
            variant={onlyCiFail ? "primary" : "ghost"}
            size="sm"
            label={t("prs.filterCiFail")}
            onClick={() => setOnlyCiFail((v) => !v)}
          />
          <Button
            variant={onlyDraft ? "primary" : "ghost"}
            size="sm"
            label={t("prs.filterDraft")}
            onClick={() => setOnlyDraft((v) => !v)}
          />

          {availableLabels.length > 0 && (
            <div className="w-40">
              <Selector
                label={t("prs.filterAllLabels")}
                isLabelHidden
                size="sm"
                value={labelFilter}
                onChange={(val) => setLabelFilter(val || "__all__")}
                options={[
                  { value: "__all__", label: t("prs.filterAllLabels") },
                  ...availableLabels.map((lbl) => ({ value: lbl, label: lbl })),
                ]}
              />
            </div>
          )}

          {availableAuthors.length > 0 && (
            <div className="w-40">
              <Selector
                label={t("prs.filterAllAuthors")}
                isLabelHidden
                size="sm"
                value={authorFilter}
                onChange={(val) => setAuthorFilter(val || "__all__")}
                options={[
                  { value: "__all__", label: t("prs.filterAllAuthors") },
                  ...availableAuthors.map((a) => ({ value: a, label: `@${a}` })),
                ]}
              />
            </div>
          )}

          {hasActiveFilters && (
            <Button
              variant="ghost"
              size="sm"
              label={t("prs.clearFilters")}
              onClick={() => {
                setStageFilter("ALL");
                setQuery("");
                setOnlyConflict(false);
                setOnlyCiFail(false);
                setOnlyDraft(false);
                setLabelFilter("__all__");
                setAuthorFilter("__all__");
              }}
            />
          )}
        </div>

        <div className="w-44">
          <Selector
            label={t("prs.sortUpdated")}
            isLabelHidden
            size="sm"
            value={sortMode}
            onChange={(val) => setSortMode((val as SortMode) || "updated")}
            options={[
              { value: "updated", label: t("prs.sortUpdated") },
              { value: "findings", label: t("prs.sortFindings") },
              { value: "diff", label: t("prs.sortDiffSize") },
            ]}
          />
        </div>
      </div>

      {/* Batch Review Action Banner */}
      {canBatchSelect && batchSelectedIds.length > 0 && (
        <Banner
          status="info"
          title={t("prs.batchSelected", { count: batchSelectedIds.length })}
          endContent={
            <div className="flex items-center gap-2">
              <Button
                variant="ghost"
                size="sm"
                label={t("trace.dockClear")}
                onClick={() => setBatchSelectedIds([])}
              />
              <Button
                variant="primary"
                size="sm"
                isLoading={isBatchReviewing}
                icon={<Sparkles className="h-3.5 w-3.5" />}
                label={t("prs.batchReviewBtn", { count: batchSelectedIds.length })}
                onClick={() => void handleRunBatch()}
              />
            </div>
          }
        />
      )}

      {/* PR List Surface */}
      {repositories.length === 0 ? (
        <EmptyState
          title={t("prs.noReposTitle")}
          description={t("prs.noReposDesc")}
          actions={
            onAddRepository ? (
              <Button
                variant="primary"
                size="md"
                icon={<Plus className="h-4 w-4" />}
                label={t("prs.addFirstRepo")}
                onClick={onAddRepository}
              />
            ) : undefined
          }
        />
      ) : pageItems.length === 0 ? (
        <EmptyState
          title={t("prs.emptyTitle")}
          description={t("prs.emptyDesc")}
          actions={
            <Button
              variant="secondary"
              size="sm"
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              label={t("prs.syncBtn")}
              onClick={onSyncPullRequests}
            />
          }
        />
      ) : (
        <div className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
          {pageItems.map((pr) => {
            const sm = getStageMeta(pr.review_stage, locale);
            const isBusy = busyPrId === pr.id;
            const isSelected = batchSelectedIds.includes(pr.id);
            const isReviewed = pr.runs_count > 0 || Boolean(pr.latest_run_id);
            const ciOk = pr.ci_status === "passing" || pr.ci_status === "success";
            const ciFail = pr.ci_status === "failing" || pr.ci_status === "failure";
            const costUsd = pr.latest_token_usage?.estimated_cost_usd ?? 0;

            return (
              <div
                key={pr.id}
                className="group flex flex-wrap items-center justify-between gap-4 px-5 py-3.5 transition-colors hover:bg-accent/55"
              >
                {/* Left: Checkbox + State Icon + Title + Clean Metadata */}
                <div className="flex min-w-0 flex-1 items-start gap-3">
                  {canBatchSelect && (
                    <div className="pt-0.5">
                      <CheckboxInput
                        label={`Select ${formatPrNumber(pr)}`}
                        isLabelHidden
                        size="sm"
                        value={isSelected}
                        isDisabled={pr.state !== "open" || (!isSelected && batchSelectedIds.length >= 5)}
                        onChange={() => toggleBatchItem(pr.id)}
                      />
                    </div>
                  )}

                  <span className="mt-0.5 shrink-0">
                    {pr.state === "merged" ? (
                      <GitMerge className="h-4 w-4 text-[#a371f7]" />
                    ) : pr.state === "closed" ? (
                      <GitPullRequestClosed className="h-4 w-4 text-[var(--tone-rose)]" />
                    ) : pr.draft ? (
                      <GitPullRequestDraft className="h-4 w-4 text-muted-foreground" />
                    ) : (
                      <GitPullRequest className="h-4 w-4 text-[var(--tone-emerald)]" />
                    )}
                  </span>

                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex min-w-0 items-center gap-2">
                      <button
                        type="button"
                        onClick={() => onOpenPullRequest(pr.id)}
                        title={pr.title}
                        className="min-w-0 truncate text-left text-[14px] font-medium text-foreground transition-colors hover:text-[var(--ai-accent)] cursor-pointer"
                      >
                        {pr.title}
                      </button>

                      <div className="flex shrink-0 items-center gap-1.5">
                        <Badge
                          variant={stageBadgeVariant(sm.tone)}
                          label={
                            pr.open_findings_count > 0 && pr.total_findings_count > 0
                              ? `${sm.label} ${pr.open_findings_count}/${pr.total_findings_count}`
                              : sm.label
                          }
                        />

                        {pr.has_unpublished_review_draft && pr.state === "open" && (
                          <Badge variant="info" label={t("prs.draftPendingSubmit")} />
                        )}

                        {pr.has_conflict && pr.state === "open" && (
                          <Badge variant="error" label={t("prs.filterConflict")} />
                        )}

                        {pr.draft && <Badge variant="neutral" label="Draft" />}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono-code text-[12px] text-muted-foreground">
                      <span className="font-medium text-foreground/85">
                        {formatPrNumber(pr)}
                      </span>
                      {!selectedRepoId && (
                        <span className="inline-flex items-center gap-1">
                          <FolderGit2 className="h-3 w-3" />
                          {pr.repository_full_name}
                        </span>
                      )}
                      <span>@{pr.author_login}</span>
                      <span className="inline-flex items-center gap-1 truncate">
                        <GitBranch className="h-3 w-3" />
                        {pr.head_branch} → {pr.base_branch}
                      </span>
                    </div>
                  </div>
                </div>

                {/* Right: CI Indicator + Diff Stats + Cost + Primary Action */}
                <div className="flex shrink-0 items-center gap-3">
                  <div className="hidden items-center gap-3 font-mono-code text-xs tabular-nums sm:flex">
                    {ciOk ? (
                      <CheckCircle2 className="h-4 w-4 text-[var(--tone-emerald)]" />
                    ) : ciFail ? (
                      <XCircle className="h-4 w-4 text-[var(--tone-rose)]" />
                    ) : (
                      <Clock className="h-4 w-4 text-[var(--tone-amber)]" />
                    )}

                    {costUsd > 0 && (
                      <span className="text-muted-foreground">
                        ${costUsd.toFixed(3)}
                      </span>
                    )}

                    <span className="flex items-center gap-1">
                      <span className="text-[var(--tone-emerald-fg)]">+{pr.additions}</span>
                      <span className="text-[var(--tone-rose-fg)]">-{pr.deletions}</span>
                    </span>
                  </div>

                  {isReviewed ? (
                    <Button
                      variant="primary"
                      size="sm"
                      label={t("prs.reviewAndSubmit")}
                      onClick={() => onOpenPullRequest(pr.id)}
                    />
                  ) : (
                    <Button
                      variant="secondary"
                      size="sm"
                      isLoading={isBusy}
                      isDisabled={pr.draft || pr.state !== "open"}
                      icon={<Play className="h-3.5 w-3.5" />}
                      label={t("prs.startReview")}
                      onClick={() => onQuickStartReview(pr.id)}
                    />
                  )}

                  {pr.html_url && (
                    <Button
                      isIconOnly
                      variant="ghost"
                      size="sm"
                      href={pr.html_url}
                      target="_blank"
                      rel="noreferrer"
                      label="Open in Forge"
                      icon={<ExternalLink className="h-3.5 w-3.5" />}
                    />
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Calm Pagination Footer */}
      {filtered.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
          <div className="flex items-center gap-3">
            <Text type="supporting" color="secondary" hasTabularNumbers>
              {t("prs.paginationSummary", {
                start: (safePage - 1) * pageSize + 1,
                end: Math.min(safePage * pageSize, filtered.length),
                total: filtered.length,
              })}
            </Text>
            <div className="w-28">
              <Selector
                label="Page size"
                isLabelHidden
                size="sm"
                value={String(pageSize)}
                onChange={(val) => {
                  setPageSize(Number(val) || 10);
                  setPage(1);
                }}
                options={[10, 20, 50].map((n) => ({
                  value: String(n),
                  label: t("prs.perPage", { n }),
                }))}
              />
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            <Button
              variant="secondary"
              size="sm"
              isDisabled={safePage <= 1}
              icon={<ChevronLeft className="h-3.5 w-3.5" />}
              label={t("prs.prevPage")}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            />
            <span className="px-2 font-mono-code text-xs tabular-nums text-muted-foreground">
              {safePage} / {totalPages}
            </span>
            <Button
              variant="secondary"
              size="sm"
              isDisabled={safePage >= totalPages}
              endContent={<ChevronRight className="h-3.5 w-3.5" />}
              label={t("prs.nextPage")}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            />
          </div>
        </div>
      )}
    </div>
  );
}

export { StatusDot };
