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
import type { PullRequestItem, RepositoryItem, UserProfile } from "@/lib/types";
import { formatPrNumber, getStageMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox, Tooltip } from "@/components/ui/primitives";
import { Input } from "@/components/ui/input";
import { SpringTabs } from "@/components/ui/spotlight";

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
  const [labelFilter, setLabelFilter] = useState<string>("");
  const [authorFilter, setAuthorFilter] = useState<string>("");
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

  const hasFacetFilters =
    onlyConflict || onlyCiFail || onlyDraft || Boolean(labelFilter) || Boolean(authorFilter);

  const counts = useMemo(() => {
    const c = {
      ALL: prs.length,
      DRAFT_READY: 0,
      UNREVIEWED: 0,
      AWAITING_RESOLUTION: 0,
      READY_TO_MERGE: 0,
      MERGED: 0,
    };
    for (const p of prs) {
      if (p.state === "open" && p.has_unpublished_review_draft) c.DRAFT_READY++;
      if (p.review_stage === "UNREVIEWED") c.UNREVIEWED++;
      else if (
        p.review_stage === "AWAITING_RESOLUTION" ||
        p.review_stage === "READY_FOR_REREVIEW" ||
        p.review_stage === "REVIEW_FAILED"
      ) {
        c.AWAITING_RESOLUTION++;
      } else if (p.review_stage === "READY_TO_MERGE") c.READY_TO_MERGE++;
      else if (p.review_stage === "MERGED" || p.review_stage === "CLOSED") c.MERGED++;
    }
    return c;
  }, [prs]);

  const filteredPrs = useMemo(() => {
    const q = query.trim().toLowerCase();
    return prs.filter((p) => {
      if (
        stageFilter === "DRAFT_READY" &&
        !(p.state === "open" && p.has_unpublished_review_draft)
      )
        return false;
      if (stageFilter === "UNREVIEWED" && p.review_stage !== "UNREVIEWED")
        return false;
      if (
        stageFilter === "AWAITING_RESOLUTION" &&
        p.review_stage !== "AWAITING_RESOLUTION" &&
        p.review_stage !== "READY_FOR_REREVIEW" &&
        p.review_stage !== "REVIEW_FAILED"
      ) {
        return false;
      }
      if (stageFilter === "READY_TO_MERGE" && p.review_stage !== "READY_TO_MERGE")
        return false;
      if (
        stageFilter === "MERGED" &&
        p.review_stage !== "MERGED" &&
        p.review_stage !== "CLOSED"
      )
        return false;

      if (onlyConflict && !p.has_conflict) return false;
      if (onlyCiFail && p.ci_status !== "failing") return false;
      if (onlyDraft && !p.draft) return false;
      if (labelFilter && !(p.labels || []).includes(labelFilter)) return false;
      if (authorFilter && p.author_login !== authorFilter) return false;

      if (!q) return true;
      return (
        String(p.pr_number).includes(q) ||
        p.title.toLowerCase().includes(q) ||
        p.author_login.toLowerCase().includes(q) ||
        p.head_branch.toLowerCase().includes(q) ||
        (p.labels || []).some((lbl) => lbl.toLowerCase().includes(q))
      );
    }).sort((a, b) => {
      if (sortMode === "findings") {
        return (b.open_findings_count || 0) - (a.open_findings_count || 0);
      }
      if (sortMode === "diff") {
        return (b.additions + b.deletions) - (a.additions + a.deletions);
      }
      return (b.updated_at || "").localeCompare(a.updated_at || "");
    });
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

  useEffect(() => {
    setPage(1);
  }, [
    stageFilter,
    query,
    selectedRepoId,
    pageSize,
    onlyConflict,
    onlyCiFail,
    onlyDraft,
    labelFilter,
    authorFilter,
    sortMode,
  ]);

  const toggleBatchSelect = (prId: string) => {
    setBatchSelectedIds((prev) => {
      if (prev.includes(prId)) return prev.filter((id) => id !== prId);
      if (prev.length >= 5) return prev;
      return [...prev, prId];
    });
  };

  const totalPages = Math.max(1, Math.ceil(filteredPrs.length / pageSize));
  const currentPage = Math.min(page, totalPages);
  const startIndex = (currentPage - 1) * pageSize;
  const pagedPrs = filteredPrs.slice(startIndex, startIndex + pageSize);

  return (
    <div className="mx-auto max-w-[1200px] px-7 py-7">
      {/* Clean Single-Row Top Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 pb-6">
        <div className="flex items-center gap-3">
          <h1 className="text-xl font-semibold tracking-[-0.02em] text-foreground">
            {role === "contributor"
              ? t("prs.myPrsTitle")
              : selectedRepoId
                ? activeRepo?.full_name || t("prs.title")
                : t("prs.title")}
          </h1>

          {repositories.length > 1 && (
            <select
              aria-label={t("prs.switchRepo")}
              value={selectedRepoId || ""}
              onChange={(e) => onSelectRepoId(e.target.value || null)}
              className="h-8 rounded-lg border border-border bg-card px-2.5 text-[13px] text-foreground outline-none lg:hidden"
            >
              <option value="">{t("prs.allRepos")}</option>
              {repositories.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.full_name}
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="flex items-center gap-2.5">
          <div className="relative w-64">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t("prs.searchPlaceholder")}
              className="h-9 rounded-lg pl-9 text-[13px]"
            />
          </div>

          {(role === "admin" || role === "maintainer") && onTriggerAutoReviewScan && (
            <Tooltip content={t("prs.autoReviewTooltip")}>
              <Button
                type="button"
                variant="outline"
                size="default"
                onClick={onTriggerAutoReviewScan}
                disabled={isScanningAutoReview}
              >
                <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                <span>
                  {isScanningAutoReview
                    ? t("prs.autoReviewing")
                    : t("prs.autoReviewBtn")}
                </span>
              </Button>
            </Tooltip>
          )}

          <Button
            type="button"
            variant="secondary"
            size="default"
            onClick={onSyncPullRequests}
            disabled={isSyncing}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isSyncing ? "animate-spin" : ""}`} />
            <span>{isSyncing ? t("prs.syncing") : t("prs.syncBtn")}</span>
          </Button>
        </div>
      </div>

      {/* Filter Bar */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <SpringTabs<StageFilter>
          layoutId="pr-inbox-filter"
          value={stageFilter}
          onChange={setStageFilter}
          options={[
            { id: "ALL", label: t("prs.filterAll"), count: counts.ALL },
            { id: "DRAFT_READY", label: t("prs.filterDraftReady"), count: counts.DRAFT_READY },
            { id: "UNREVIEWED", label: t("prs.filterUnreviewed"), count: counts.UNREVIEWED },
            { id: "AWAITING_RESOLUTION", label: t("prs.filterAwaiting"), count: counts.AWAITING_RESOLUTION },
            { id: "READY_TO_MERGE", label: t("prs.filterReady"), count: counts.READY_TO_MERGE },
            { id: "MERGED", label: t("prs.filterMerged"), count: counts.MERGED },
          ]}
        />
      </div>

      {/* Multi-Facet Triage Row (Conflict / CI / Draft / Label / Author / Sort) */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setOnlyConflict((v) => !v)}
            className={`rounded-md border px-2.5 py-1 font-medium transition-colors cursor-pointer ${
              onlyConflict
                ? "border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] text-[var(--tone-rose-fg)]"
                : "border-border bg-card text-muted-foreground hover:text-foreground"
            }`}
          >
            {t("prs.filterConflict")}
          </button>
          <button
            type="button"
            onClick={() => setOnlyCiFail((v) => !v)}
            className={`rounded-md border px-2.5 py-1 font-medium transition-colors cursor-pointer ${
              onlyCiFail
                ? "border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] text-[var(--tone-rose-fg)]"
                : "border-border bg-card text-muted-foreground hover:text-foreground"
            }`}
          >
            {t("prs.filterCiFail")}
          </button>
          <button
            type="button"
            onClick={() => setOnlyDraft((v) => !v)}
            className={`rounded-md border px-2.5 py-1 font-medium transition-colors cursor-pointer ${
              onlyDraft
                ? "border-[var(--ai-accent-border)] bg-accent text-foreground"
                : "border-border bg-card text-muted-foreground hover:text-foreground"
            }`}
          >
            {t("prs.filterDraft")}
          </button>

          {availableLabels.length > 0 && (
            <select
              aria-label={t("prs.filterAllLabels")}
              value={labelFilter}
              onChange={(e) => setLabelFilter(e.target.value)}
              className="h-7 rounded-md border border-border bg-card px-2 text-xs text-foreground outline-none"
            >
              <option value="">{t("prs.filterAllLabels")}</option>
              {availableLabels.map((lbl) => (
                <option key={lbl} value={lbl}>
                  {lbl}
                </option>
              ))}
            </select>
          )}

          {availableAuthors.length > 1 && (
            <select
              aria-label={t("prs.filterAllAuthors")}
              value={authorFilter}
              onChange={(e) => setAuthorFilter(e.target.value)}
              className="h-7 rounded-md border border-border bg-card px-2 text-xs text-foreground outline-none"
            >
              <option value="">{t("prs.filterAllAuthors")}</option>
              {availableAuthors.map((auth) => (
                <option key={auth} value={auth}>
                  @{auth}
                </option>
              ))}
            </select>
          )}

          {hasFacetFilters && (
            <button
              type="button"
              onClick={() => {
                setOnlyConflict(false);
                setOnlyCiFail(false);
                setOnlyDraft(false);
                setLabelFilter("");
                setAuthorFilter("");
              }}
              className="px-2 py-1 text-muted-foreground hover:text-foreground hover:underline cursor-pointer"
            >
              {t("prs.clearFilters")}
            </button>
          )}
        </div>

        <select
          aria-label={t("prs.sortUpdated")}
          value={sortMode}
          onChange={(e) => setSortMode(e.target.value as SortMode)}
          className="h-7 rounded-md border border-border bg-card px-2 text-xs text-foreground outline-none"
        >
          <option value="updated">{t("prs.sortUpdated")}</option>
          <option value="findings">{t("prs.sortFindings")}</option>
          <option value="diff">{t("prs.sortDiffSize")}</option>
        </select>
      </div>

      {/* Maintainer Batch Review Action Bar */}
      {canBatchSelect && batchSelectedIds.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--ai-accent-border)] bg-accent/40 px-4 py-2.5 text-[13px]">
          <div className="flex items-center gap-3">
            <span className="font-medium text-foreground">
              {t("prs.batchSelected", { count: batchSelectedIds.length })}
            </span>
            <span className="text-xs text-muted-foreground">
              {t("prs.batchLimitHint")}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="ghost"
              size="xs"
              disabled={isBatchReviewing}
              onClick={() => setBatchSelectedIds([])}
            >
              {t("common.cancel")}
            </Button>
            <Button
              type="button"
              size="xs"
              disabled={isBatchReviewing}
              onClick={async () => {
                if (!onBatchReview) return;
                await onBatchReview(batchSelectedIds);
                setBatchSelectedIds([]);
              }}
            >
              <Sparkles className="h-3.5 w-3.5" />
              <span>
                {isBatchReviewing
                  ? t("prs.batchReviewing")
                  : t("prs.batchReviewBtn", { count: batchSelectedIds.length })}
              </span>
            </Button>
          </div>
        </div>
      )}

      {/* Focused PR Inbox List */}
      <div className="surface-card divide-y divide-border overflow-hidden rounded-xl">
        {pagedPrs.length === 0 ? (
          repositories.length === 0 ? (
            <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
              <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-border bg-card text-muted-foreground">
                <FolderGit2 className="h-5 w-5" />
              </div>
              <h2 className="mt-4 text-base font-semibold text-foreground">
                {t("empty.prsNoReposTitle")}
              </h2>
              <p className="mt-1.5 max-w-md text-sm text-muted-foreground">
                {t("empty.prsNoReposDesc")}
              </p>
              {onAddRepository && (
                <Button
                  type="button"
                  size="sm"
                  className="mt-5"
                  onClick={onAddRepository}
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>{t("empty.prsNoReposCta")}</span>
                </Button>
              )}
            </div>
          ) : prs.length === 0 ? (
            <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
              <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-border bg-card text-muted-foreground">
                <GitPullRequest className="h-5 w-5" />
              </div>
              <h2 className="mt-4 text-base font-semibold text-foreground">
                {t("empty.prsNoneTitle")}
              </h2>
              <p className="mt-1.5 max-w-md text-sm text-muted-foreground">
                {t("empty.prsNoneDesc")}
              </p>
              <Button
                type="button"
                size="sm"
                className="mt-5"
                disabled={isSyncing}
                onClick={onSyncPullRequests}
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${isSyncing ? "animate-spin" : ""}`}
                />
                <span>{t("empty.prsNoneCta")}</span>
              </Button>
            </div>
          ) : (
            <div className="py-16 text-center text-sm text-muted-foreground">
              {t("prs.emptyTitle")}
            </div>
          )
        ) : (
          pagedPrs.map((pr) => {
            const stageMeta = getStageMeta(pr.review_stage, locale);
            const isBusy = busyPrId === pr.id;

            return (
              <div
                key={pr.id}
                onClick={() => onOpenPullRequest(pr.id)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onOpenPullRequest(pr.id);
                  }
                }}
                className="group flex items-center justify-between gap-4 px-5 py-4 transition-colors hover:bg-accent/40 cursor-pointer"
              >
                {/* Left: Batch Checkbox + Icon + Title + Concise Metadata */}
                <div className="flex min-w-0 flex-1 items-start gap-3.5">
                  {canBatchSelect && (
                    <div
                      className="mt-1 shrink-0"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <Checkbox
                        aria-label={t("prs.batchSelectAria", { number: pr.pr_number })}
                        checked={batchSelectedIds.includes(pr.id)}
                        disabled={
                          pr.state !== "open" ||
                          pr.draft ||
                          (!pr.can_start_review && !pr.can_re_review) ||
                          (!batchSelectedIds.includes(pr.id) && batchSelectedIds.length >= 5)
                        }
                        onCheckedChange={() => toggleBatchSelect(pr.id)}
                      />
                    </div>
                  )}
                  <div className="mt-1 shrink-0">
                    {pr.state === "merged" ? (
                      <Tooltip content={t("prs.stateMerged")}>
                        <span className="inline-flex">
                          <GitMerge className="h-4 w-4 text-[#a371f7]" />
                        </span>
                      </Tooltip>
                    ) : pr.state === "closed" ? (
                      <Tooltip content={t("prs.stateClosed")}>
                        <span className="inline-flex">
                          <GitPullRequestClosed className="h-4 w-4 text-[var(--tone-rose)]" />
                        </span>
                      </Tooltip>
                    ) : pr.draft ? (
                      <Tooltip content={t("prs.stateDraft")}>
                        <span className="inline-flex">
                          <GitPullRequestDraft className="h-4 w-4 text-muted-foreground" />
                        </span>
                      </Tooltip>
                    ) : (
                      <Tooltip content={t("prs.stateOpen")}>
                        <span className="inline-flex">
                          <GitPullRequest className="h-4 w-4 text-[var(--tone-emerald)]" />
                        </span>
                      </Tooltip>
                    )}
                  </div>

                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[15px] font-medium leading-snug text-foreground group-hover:text-[var(--ai-accent)]">
                        {pr.title}
                      </span>

                      <QuietBadge
                        tone={stageMeta.tone}
                        dot
                        pulse={pr.review_stage === "REVIEWING"}
                      >
                        {pr.review_stage === "AWAITING_RESOLUTION"
                          ? t("prs.awaitingCount", {
                              open: pr.open_findings_count,
                              total: pr.total_findings_count,
                            })
                          : stageMeta.shortLabel}
                      </QuietBadge>

                      {pr.has_unpublished_review_draft && pr.state === "open" && (
                        <QuietBadge tone="cobalt">
                          {pr.latest_trigger_source?.startsWith("auto_")
                            ? t("prs.autoDraftReady")
                            : t("prs.draftPendingSubmit")}
                        </QuietBadge>
                      )}

                      {!pr.has_unpublished_review_draft &&
                        pr.latest_published_by_login &&
                        pr.state === "open" && (
                          <span className="text-xs text-muted-foreground">
                            {t("prs.submittedBy", {
                              login: pr.latest_published_by_login,
                            })}
                          </span>
                        )}

                      {pr.has_conflict && pr.state === "open" && (
                        <QuietBadge tone="scarlet">{t("prs.conflictTag")}</QuietBadge>
                      )}

                      {pr.draft && <QuietBadge tone="neutral">Draft</QuietBadge>}
                    </div>

                    <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-muted-foreground">
                      <span className="font-mono-code font-medium text-foreground/85">
                        {formatPrNumber(pr)}
                      </span>
                      <span>@{pr.author_login}</span>
                      <span className="inline-flex items-center gap-1 font-mono-code text-xs">
                        <GitBranch className="h-3.5 w-3.5" />
                        {pr.head_branch} → {pr.base_branch}
                      </span>
                      {pr.state === "merged" && pr.merged_by_login && (
                        <span className="text-[var(--tone-emerald-fg)]">
                          {t("prs.mergedBy", { login: pr.merged_by_login })}
                        </span>
                      )}
                    </div>
                  </div>
                </div>

                {/* Right: Visual CI Indicator + Diff Stats + Single Action */}
                <div
                  className="flex shrink-0 items-center gap-4"
                  onClick={(e) => e.stopPropagation()}
                >
                  <div className="hidden items-center gap-3 sm:flex">
                    <CIIcon status={pr.ci_status} />

                    {pr.latest_token_usage && (pr.latest_token_usage.total_tokens || 0) > 0 && (
                      <Tooltip
                        content={t("prs.tokenUsageTooltip", {
                          kTokens: Math.round((pr.latest_token_usage.total_tokens || 0) / 1000),
                          calls: pr.latest_token_usage.total_calls || 0,
                          cachePct: Math.round((pr.latest_token_usage.cache_hit_rate || 0) * 100),
                          usd: (pr.latest_token_usage.estimated_cost_usd || 0).toFixed(3),
                          cny: (pr.latest_token_usage.estimated_cost_cny || 0).toFixed(2),
                        })}
                      >
                        <span className="rounded-md bg-secondary/70 px-1.5 py-0.5 font-mono-code tabular-nums text-[11px] text-muted-foreground">
                          {locale === "en-US"
                            ? `$${(pr.latest_token_usage.estimated_cost_usd || 0).toFixed(3)}`
                            : `¥${(pr.latest_token_usage.estimated_cost_cny || 0).toFixed(2)}`}
                        </span>
                      </Tooltip>
                    )}

                    {(pr.additions > 0 || pr.deletions > 0) && (
                      <span className="font-mono-code tabular-nums text-xs">
                        <span className="text-[var(--tone-emerald-fg)]">+{pr.additions}</span>{" "}
                        <span className="text-[var(--tone-rose-fg)]">-{pr.deletions}</span>
                      </span>
                    )}
                  </div>

                  {pr.draft && pr.state === "open" ? (
                    <Tooltip content={t("prs.draftDisabledTooltip")}>
                      <span>
                        <Button type="button" variant="secondary" size="sm" disabled>
                          <Play className="h-3.5 w-3.5" />
                          <span>{t("prs.startReview")}</span>
                        </Button>
                      </span>
                    </Tooltip>
                  ) : pr.can_start_review ? (
                    <Button
                      type="button"
                      variant="default"
                      size="sm"
                      disabled={isBusy}
                      onClick={() => onQuickStartReview(pr.id)}
                    >
                      <Play className="h-3.5 w-3.5" />
                      <span>{isBusy ? t("prs.reviewing") : t("prs.startReview")}</span>
                    </Button>
                  ) : (
                    <Button
                      type="button"
                      variant={
                        pr.has_unpublished_review_draft
                          ? "default"
                          : pr.can_merge
                            ? "emerald"
                            : pr.can_re_review
                              ? "default"
                              : "secondary"
                      }
                      size="sm"
                      onClick={() => onOpenPullRequest(pr.id)}
                    >
                      <span>
                        {pr.review_stage === "REVIEWING"
                          ? t("prs.viewProgress")
                          : pr.review_stage === "REVIEW_FAILED"
                            ? t("prs.reReview")
                            : pr.has_unpublished_review_draft
                              ? t("prs.reviewAndSubmit")
                              : pr.can_merge
                                ? t("prs.readyToMerge")
                                : pr.can_re_review
                                  ? t("prs.reReview")
                                  : t("prs.viewDetail")}
                      </span>
                    </Button>
                  )}

                  {pr.html_url && (
                    <a
                      href={pr.html_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                      title={t("prs.openOnGithub")}
                    >
                      <ExternalLink className="h-4 w-4" />
                    </a>
                  )}
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* Pagination Bar */}
      {filteredPrs.length > 0 && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 text-[13px] text-muted-foreground">
          <div className="flex items-center gap-3">
            <span className="tabular-nums">
              {t("prs.paginationSummary", {
                start: startIndex + 1,
                end: Math.min(startIndex + pageSize, filteredPrs.length),
                total: filteredPrs.length,
              })}
            </span>

            <select
              aria-label={t("prs.pageSizeLabel")}
              value={pageSize}
              onChange={(e) => setPageSize(Number(e.target.value))}
              className="h-8 rounded-lg border border-border bg-card px-2 text-xs text-foreground outline-none cursor-pointer"
            >
              <option value={10}>{t("prs.perPage", { n: 10 })}</option>
              <option value={20}>{t("prs.perPage", { n: 20 })}</option>
              <option value={50}>{t("prs.perPage", { n: 50 })}</option>
            </select>
          </div>

          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={currentPage <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              <span>{t("common.prevPage")}</span>
            </Button>

            {Array.from({ length: totalPages }, (_, i) => i + 1)
              .filter(
                (p) =>
                  p === 1 ||
                  p === totalPages ||
                  Math.abs(p - currentPage) <= 1
              )
              .reduce<(number | "ellipsis")[]>((acc, p, idx, arr) => {
                if (idx > 0 && p - arr[idx - 1] > 1) acc.push("ellipsis");
                acc.push(p);
                return acc;
              }, [])
              .map((item, idx) =>
                item === "ellipsis" ? (
                  <span key={`el-${idx}`} className="px-1.5 text-muted-foreground">
                    …
                  </span>
                ) : (
                  <button
                    key={item}
                    type="button"
                    onClick={() => setPage(item)}
                    className={`inline-flex h-8 min-w-8 items-center justify-center rounded-lg px-2.5 font-mono-code tabular-nums text-xs font-medium transition-colors cursor-pointer ${
                      item === currentPage
                        ? "bg-primary text-primary-foreground"
                        : "border border-border bg-card text-foreground hover:bg-accent"
                    }`}
                  >
                    {item}
                  </button>
                )
              )}

            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={currentPage >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            >
              <span>{t("common.nextPage")}</span>
              <ChevronRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

function CIIcon({ status }: { status?: string | null }) {
  const { t } = useI18n();
  const s = (status || "").toLowerCase();
  if (["success", "passing", "passed"].includes(s)) {
    return (
      <Tooltip content={t("prs.ciPassed")}>
        <span className="inline-flex items-center text-[var(--tone-emerald-fg)]">
          <CheckCircle2 className="h-4 w-4" />
        </span>
      </Tooltip>
    );
  }
  if (["failure", "failing", "failed", "error"].includes(s)) {
    return (
      <Tooltip content={t("prs.ciFailed")}>
        <span className="inline-flex items-center text-[var(--tone-rose-fg)]">
          <XCircle className="h-4 w-4" />
        </span>
      </Tooltip>
    );
  }
  return (
    <Tooltip content={t("prs.ciPending")}>
      <span className="inline-flex items-center text-[var(--tone-amber-fg)]">
        <Clock className="h-4 w-4" />
      </span>
    </Tooltip>
  );
}
