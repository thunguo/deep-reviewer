"use client";

import { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  Clock,
  GitBranch,
  GitMerge,
  GitPullRequest,
  GitPullRequestClosed,
  GitPullRequestDraft,
  MoreHorizontal,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  XCircle,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import {
  DropdownMenu,
  DropdownMenuItem,
} from "@astryxdesign/core/DropdownMenu";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import {
  Layout,
  LayoutContent,
  LayoutHeader,
  LayoutPanel,
} from "@astryxdesign/core/Layout";
import { Popover } from "@astryxdesign/core/Popover";
import { ResizeHandle, useResizable } from "@astryxdesign/core/Resizable";
import { Selector } from "@astryxdesign/core/Selector";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { formatPrNumber, getStageMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import type { InboxQueueId } from "@/lib/routes";
import type {
  PatrolReportItem,
  PullRequestItem,
  RepositoryItem,
  UserProfile,
} from "@/lib/types";
import { InboxInspectorPanel } from "@/views/inbox/InboxInspectorPanel";

interface DecisionInboxViewProps {
  prs: PullRequestItem[];
  repositories: RepositoryItem[];
  patrolReports: PatrolReportItem[];
  selectedRepoId: string | null;
  onSelectRepoId: (repoId: string | null) => void;
  activeQueue: InboxQueueId;
  onChangeQueue: (queue: InboxQueueId) => void;
  user?: UserProfile;
  busyAction: string | null;
  onSyncPullRequests: () => void;
  onTriggerAutoReviewScan?: () => void;
  onRunPatrol?: (repoId: string) => void;
  onBatchReview?: (prIds: string[]) => Promise<void>;
  onOpenDeepReview: (prId: string, focusFile?: string) => void;
  onQuickStartReview: (prId: string) => void;
  onApprovePr: (prId: string) => void;
  onMergePr: (prId: string, method: "squash" | "merge" | "rebase") => void;
  onConnectRepository?: () => void;
}

type SortMode = "updated" | "findings" | "diff";

function stageDotVariant(
  tone: string
): "success" | "warning" | "error" | "accent" | "neutral" {
  if (tone === "emerald") return "success";
  if (tone === "scarlet" || tone === "rose") return "error";
  if (tone === "amber") return "warning";
  if (tone === "cobalt" || tone === "info") return "accent";
  return "neutral";
}

function isPrNeedsAction(p: PullRequestItem): boolean {
  return (
    p.state === "open" &&
    (Boolean(p.has_unpublished_review_draft) ||
      p.open_findings_count > 0 ||
      p.can_merge ||
      p.has_conflict)
  );
}

function isPrPatrolRisk(
  p: PullRequestItem,
  flaggedPrNumbers: Set<number>
): boolean {
  if (p.state !== "open") return false;
  return (
    p.has_conflict ||
    p.ci_status === "failing" ||
    p.ci_status === "failure" ||
    flaggedPrNumbers.has(p.pr_number)
  );
}

export function DecisionInboxView({
  prs,
  repositories,
  patrolReports,
  selectedRepoId,
  onSelectRepoId,
  activeQueue,
  onChangeQueue,
  user,
  busyAction,
  onSyncPullRequests,
  onTriggerAutoReviewScan,
  onRunPatrol,
  onBatchReview,
  onOpenDeepReview,
  onQuickStartReview,
  onApprovePr,
  onMergePr,
  onConnectRepository,
}: DecisionInboxViewProps) {
  const { locale, t } = useI18n();
  const role = user?.role || "contributor";
  const isMaintainerOrAdmin = role === "admin" || role === "maintainer";
  const canBatchSelect = isMaintainerOrAdmin && Boolean(onBatchReview);

  const [query, setQuery] = useState("");
  const [onlyOwnedByMe, setOnlyOwnedByMe] = useState(false);
  const [onlyConflict, setOnlyConflict] = useState(false);
  const [onlyCiFail, setOnlyCiFail] = useState(false);
  const [onlyDraft, setOnlyDraft] = useState(false);
  const [sortMode, setSortMode] = useState<SortMode>("updated");
  const [batchSelectedIds, setBatchSelectedIds] = useState<string[]>([]);
  const [inspectedPrId, setInspectedPrId] = useState<string | null>(null);
  const [isWideDesktop, setIsWideDesktop] = useState(true);
  const [filterPopoverOpen, setFilterPopoverOpen] = useState(false);

  const inspectorPane = useResizable({
    defaultSize: 420,
    minSize: 340,
    maxSize: 560,
    autoSaveId: "deepreviewer-inbox-inspector-width",
  });

  useEffect(() => {
    if (typeof window === "undefined") return;
    const mq = window.matchMedia("(min-width: 1120px)");
    const sync = () => setIsWideDesktop(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  const latestPatrol = useMemo(() => {
    if (!patrolReports.length) return null;
    if (selectedRepoId) {
      return patrolReports.find((r) => r.repository_id === selectedRepoId) || null;
    }
    return patrolReports[0] || null;
  }, [patrolReports, selectedRepoId]);

  const patrolRiskNumbers = useMemo(() => {
    const set = new Set<number>();
    for (const rep of patrolReports) {
      if (selectedRepoId && rep.repository_id !== selectedRepoId) continue;
      for (const it of rep.items || []) {
        if (it.risk_flags && it.risk_flags.length > 0) set.add(it.pr_number);
      }
    }
    return set;
  }, [patrolReports, selectedRepoId]);

  const counts = useMemo(() => {
    const isOpen = (p: PullRequestItem) => p.state === "open";
    return {
      needsAction: prs.filter(isPrNeedsAction).length,
      draftReady: prs.filter(
        (p) =>
          isOpen(p) &&
          p.has_unpublished_review_draft &&
          p.review_stage !== "UNREVIEWED"
      ).length,
      openIssues: prs.filter(
        (p) =>
          isOpen(p) &&
          (p.review_stage === "AWAITING_RESOLUTION" ||
            p.open_findings_count > 0)
      ).length,
      mergeable: prs.filter(
        (p) => isOpen(p) && (p.review_stage === "READY_TO_MERGE" || p.can_merge)
      ).length,
      patrol: prs.filter((p) => isPrPatrolRisk(p, patrolRiskNumbers)).length,
      all: prs.length,
      merged: prs.filter((p) => p.state === "merged").length,
    };
  }, [prs, patrolRiskNumbers]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = prs.filter((p) => {
      if (activeQueue === "needs_action" && !isPrNeedsAction(p)) return false;
      if (activeQueue === "draft_ready" && !p.has_unpublished_review_draft)
        return false;
      if (
        activeQueue === "unreviewed" &&
        (p.state !== "open" || p.review_stage !== "UNREVIEWED")
      )
        return false;
      if (
        activeQueue === "open_issues" &&
        !(
          p.state === "open" &&
          (p.review_stage === "AWAITING_RESOLUTION" ||
            p.open_findings_count > 0)
        )
      )
        return false;
      if (
        activeQueue === "mergeable" &&
        !(
          p.state === "open" &&
          (p.review_stage === "READY_TO_MERGE" || p.can_merge)
        )
      )
        return false;
      if (activeQueue === "patrol" && !isPrPatrolRisk(p, patrolRiskNumbers))
        return false;
      if (activeQueue === "merged" && p.state !== "merged") return false;
      if (onlyOwnedByMe && !p.owned_by_viewer) return false;
      if (onlyConflict && !p.has_conflict) return false;
      if (onlyCiFail && p.ci_status !== "failing" && p.ci_status !== "failure")
        return false;
      if (onlyDraft && !p.draft) return false;
      if (q) {
        const hay =
          `${p.pr_number} #${p.pr_number} !${p.pr_number} ${p.title} ${p.author_login} ${p.repository_full_name} ${p.head_branch}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const sorted = [...list];
    if (sortMode === "findings") {
      sorted.sort(
        (a, b) => (b.open_findings_count || 0) - (a.open_findings_count || 0)
      );
    } else if (sortMode === "diff") {
      sorted.sort(
        (a, b) =>
          (b.additions || 0) +
          (b.deletions || 0) -
          ((a.additions || 0) + (a.deletions || 0))
      );
    } else {
      sorted.sort((a, b) =>
        (b.updated_at || "").localeCompare(a.updated_at || "")
      );
    }
    return sorted;
  }, [
    prs,
    activeQueue,
    patrolRiskNumbers,
    onlyOwnedByMe,
    onlyConflict,
    onlyCiFail,
    onlyDraft,
    query,
    sortMode,
  ]);

  const effectiveInspectedPr = useMemo(() => {
    if (filtered.length === 0) return null;
    return filtered.find((p) => p.id === inspectedPrId) || filtered[0];
  }, [filtered, inspectedPrId]);

  const toggleBatch = (id: string) => {
    setBatchSelectedIds((prev) =>
      prev.includes(id)
        ? prev.filter((x) => x !== id)
        : prev.length < 5
          ? [...prev, id]
          : prev
    );
  };

  // Superhuman / Linear Keyboard Triage (j / k / Enter / x)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey || filtered.length === 0) return;

      const curIdx = effectiveInspectedPr
        ? filtered.findIndex((p) => p.id === effectiveInspectedPr.id)
        : -1;

      if (e.key === "j" || e.key === "ArrowDown") {
        e.preventDefault();
        const nextIdx = curIdx < filtered.length - 1 ? curIdx + 1 : 0;
        setInspectedPrId(filtered[nextIdx].id);
      } else if (e.key === "k" || e.key === "ArrowUp") {
        e.preventDefault();
        const prevIdx = curIdx > 0 ? curIdx - 1 : filtered.length - 1;
        setInspectedPrId(filtered[prevIdx].id);
      } else if (e.key === "Enter" && effectiveInspectedPr) {
        e.preventDefault();
        onOpenDeepReview(effectiveInspectedPr.id);
      } else if (e.key === "x" && effectiveInspectedPr && canBatchSelect) {
        if (effectiveInspectedPr.state === "open") {
          e.preventDefault();
          toggleBatch(effectiveInspectedPr.id);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [filtered, effectiveInspectedPr, onOpenDeepReview, canBatchSelect]);

  const primaryRepoForPatrol =
    repositories.find((r) => r.id === selectedRepoId) ||
    repositories[0] ||
    null;
  const isPatrolBusy = Boolean(
    primaryRepoForPatrol && busyAction === `patrol-${primaryRepoForPatrol.id}`
  );
  const isSyncing = busyAction === "sync-prs";
  const isScanningAuto = busyAction === "auto-review-scan";
  const isBatchReviewing = busyAction === "batch-review";

  const activeFilterCount =
    (onlyConflict ? 1 : 0) + (onlyCiFail ? 1 : 0) + (onlyDraft ? 1 : 0);
  const hasSecondaryActions =
    isMaintainerOrAdmin &&
    (Boolean(onTriggerAutoReviewScan) ||
      Boolean(onRunPatrol && primaryRepoForPatrol));

  const headerSlot = (
    <LayoutHeader hasDivider padding={0}>
      <div className="bg-background">
        {/* Bar 1: Calm Title + Repo Scope + Search + 1 Primary CTA + MoreMenu */}
        <div className="flex items-center justify-between gap-3 px-6 py-2.5">
          <div className="flex min-w-0 items-center gap-3">
            <Heading level={3} weight="semibold">
              {role === "contributor" ? t("nav.myPrs") : t("v3.nav.inbox")}
            </Heading>
            <Text type="code" size="xsm" color="secondary" hasTabularNumbers>
              {filtered.length}
            </Text>

            {repositories.length > 0 && (
              <div className="w-44 shrink-0">
                <Selector
                  label={t("nav.allRepos")}
                  isLabelHidden
                  size="sm"
                  value={selectedRepoId || "__all__"}
                  onChange={(val) =>
                    onSelectRepoId(!val || val === "__all__" ? null : val)
                  }
                  options={[
                    { value: "__all__", label: t("nav.allRepos") },
                    ...repositories.map((r) => ({
                      value: r.id,
                      label: r.full_name,
                    })),
                  ]}
                />
              </div>
            )}
          </div>

          <div className="flex shrink-0 items-center gap-2">
            <div className="w-52 lg:w-60">
              <TextInput
                label={t("prs.searchPlaceholder")}
                isLabelHidden
                size="sm"
                value={query}
                onChange={(val) => setQuery(val)}
                placeholder={t("prs.searchPlaceholder")}
                startIcon={<Search className="h-3.5 w-3.5" />}
                hasClear
                width="100%"
              />
            </div>

            <Button
              size="sm"
              variant="secondary"
              label={t("prs.syncBtn")}
              icon={
                <RefreshCw
                  className={`h-3.5 w-3.5 ${isSyncing ? "animate-spin" : ""}`}
                />
              }
              isLoading={isSyncing}
              onClick={onSyncPullRequests}
            />

            {hasSecondaryActions && (
              <DropdownMenu
                placement="below"
                alignment="end"
                menuWidth={224}
                renderTrigger={(triggerProps) => (
                  <Button
                    {...triggerProps}
                    size="sm"
                    variant="ghost"
                    isIconOnly
                    label={t("v31.inbox.moreActions")}
                    tooltip={t("v31.inbox.moreActions")}
                    icon={<MoreHorizontal className="h-4 w-4" />}
                  />
                )}
              >
                {onTriggerAutoReviewScan && (
                  <DropdownMenuItem
                    label={t("prs.autoReviewBtn")}
                    icon={
                      <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                    }
                    isDisabled={isScanningAuto}
                    onClick={onTriggerAutoReviewScan}
                  />
                )}
                {onRunPatrol && primaryRepoForPatrol && (
                  <DropdownMenuItem
                    label={t("v3.inbox.runPatrol")}
                    icon={<ShieldAlert className="h-3.5 w-3.5" />}
                    isDisabled={isPatrolBusy}
                    onClick={() => onRunPatrol(primaryRepoForPatrol.id)}
                  />
                )}
              </DropdownMenu>
            )}
          </div>
        </div>

        {/* Bar 2: Unified Single-Row Smart Queues + Compact Filter Popover & Sort */}
        <div className="flex items-center justify-between gap-3 border-t border-border/60 px-6">
          <div className="min-w-0 flex-1 overflow-x-auto">
            <TabList
              value={activeQueue}
              onChange={(val) => onChangeQueue(val as InboxQueueId)}
              size="sm"
              edge="outsetStart"
            >
              <Tab
                value="all"
                label={t("prs.filterAll")}
                endContent={
                  <span className="font-mono-code text-[11px] tabular-nums text-muted-foreground">
                    {counts.all}
                  </span>
                }
              />
              <Tab
                value="needs_action"
                label={t("v3.inbox.queueNeedsAction")}
                endContent={
                  counts.needsAction > 0 ? (
                    <span className="font-mono-code text-[11px] tabular-nums text-foreground">
                      {counts.needsAction}
                    </span>
                  ) : undefined
                }
              />
              <Tab
                value="draft_ready"
                label={t("prs.filterDraftReady")}
                endContent={
                  counts.draftReady > 0 ? (
                    <span className="font-mono-code text-[11px] tabular-nums text-muted-foreground">
                      {counts.draftReady}
                    </span>
                  ) : undefined
                }
              />
              <Tab
                value="open_issues"
                label={t("prs.filterAwaiting")}
                endContent={
                  counts.openIssues > 0 ? (
                    <span className="font-mono-code text-[11px] tabular-nums text-[var(--tone-rose-fg)]">
                      {counts.openIssues}
                    </span>
                  ) : undefined
                }
              />
              <Tab
                value="mergeable"
                label={t("prs.filterReady")}
                endContent={
                  counts.mergeable > 0 ? (
                    <span className="font-mono-code text-[11px] tabular-nums text-[var(--tone-emerald-fg)]">
                      {counts.mergeable}
                    </span>
                  ) : undefined
                }
              />
              <Tab
                value="patrol"
                label={t("v3.inbox.queuePatrol")}
                endContent={
                  counts.patrol > 0 ? (
                    <span className="font-mono-code text-[11px] tabular-nums text-[var(--tone-amber-fg)]">
                      {counts.patrol}
                    </span>
                  ) : undefined
                }
              />
              <Tab value="merged" label={t("prs.filterMerged")} />
            </TabList>
          </div>

          <div className="flex shrink-0 items-center gap-1.5 py-1">
            <Button
              size="sm"
              variant={onlyOwnedByMe ? "secondary" : "ghost"}
              label={t("v5.inbox.ownedByMe")}
              onClick={() => setOnlyOwnedByMe((v) => !v)}
            />
            <Popover
              label={t("v31.inbox.filters")}
              isOpen={filterPopoverOpen}
              onOpenChange={setFilterPopoverOpen}
              placement="below"
              alignment="end"
              width={220}
              padding={3}
              content={
                <div className="space-y-2.5">
                  <div className="flex items-center justify-between">
                    <Text type="label" color="secondary">
                      {t("v31.inbox.filters")}
                    </Text>
                    {activeFilterCount > 0 && (
                      <Button
                        size="sm"
                        variant="ghost"
                        label={t("v31.inbox.clearFilters")}
                        onClick={() => {
                          setOnlyConflict(false);
                          setOnlyCiFail(false);
                          setOnlyDraft(false);
                        }}
                      />
                    )}
                  </div>
                  <div className="space-y-2">
                    <CheckboxInput
                      label={t("prs.filterConflict")}
                      size="sm"
                      value={onlyConflict}
                      onChange={(v) => setOnlyConflict(Boolean(v))}
                    />
                    <CheckboxInput
                      label={t("prs.filterCiFail")}
                      size="sm"
                      value={onlyCiFail}
                      onChange={(v) => setOnlyCiFail(Boolean(v))}
                    />
                    <CheckboxInput
                      label={t("prs.filterDraft")}
                      size="sm"
                      value={onlyDraft}
                      onChange={(v) => setOnlyDraft(Boolean(v))}
                    />
                  </div>
                </div>
              }
            >
              <Button
                size="sm"
                variant={activeFilterCount > 0 ? "secondary" : "ghost"}
                label={
                  activeFilterCount > 0
                    ? `${t("v31.inbox.filters")} (${activeFilterCount})`
                    : t("v31.inbox.filters")
                }
                icon={<SlidersHorizontal className="h-3.5 w-3.5" />}
              />
            </Popover>

            <div className="w-36">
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
        </div>
      </div>
    </LayoutHeader>
  );

  const listSlot = (
    <LayoutContent padding={0}>
      <div className="flex h-full min-h-0 flex-col">
        {/* Patrol Pulse Strip (shown on Patrol Risks queue) */}
        {activeQueue === "patrol" && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 bg-rail/40 px-6 py-2 text-xs text-muted-foreground">
            <span>
              {latestPatrol
                ? t("v3.inbox.patrolSummary", {
                    date: latestPatrol.patrol_date,
                    open: latestPatrol.total_open_prs,
                    conflicts: latestPatrol.conflicted_prs_count,
                    ci: latestPatrol.ci_failing_prs_count,
                    rn: latestPatrol.missing_release_note_count,
                  })
                : t("v3.inbox.patrolEmpty")}
            </span>
          </div>
        )}

        {/* Batch Review Bar */}
        {canBatchSelect && batchSelectedIds.length > 0 && (
          <div className="border-b border-border/70 px-6 py-2">
            <Banner
              status="info"
              title={t("prs.batchSelected", { count: batchSelectedIds.length })}
              endContent={
                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="ghost"
                    label={t("trace.dockClear")}
                    onClick={() => setBatchSelectedIds([])}
                  />
                  <Button
                    size="sm"
                    variant="primary"
                    label={t("prs.batchReviewBtn", {
                      count: batchSelectedIds.length,
                    })}
                    icon={<Sparkles className="h-3.5 w-3.5" />}
                    isLoading={isBatchReviewing}
                    onClick={async () => {
                      if (!onBatchReview) return;
                      await onBatchReview(batchSelectedIds);
                      setBatchSelectedIds([]);
                    }}
                  />
                </div>
              }
            />
          </div>
        )}

        {/* Edge-to-Edge Disciplined 2-Line PR Triage Stream */}
        <div className="min-h-0 flex-1 overflow-y-auto">
          {repositories.length === 0 ? (
            <div className="flex h-full items-center justify-center p-10">
              <EmptyState
                title={t("prs.noReposTitle")}
                description={t("prs.noReposDesc")}
                actions={
                  onConnectRepository ? (
                    <Button
                      size="md"
                      variant="primary"
                      label={t("v3.repos.connectBtn")}
                      icon={<Plus className="h-4 w-4" />}
                      onClick={onConnectRepository}
                    />
                  ) : undefined
                }
              />
            </div>
          ) : filtered.length === 0 ? (
            <div className="flex h-full items-center justify-center p-10">
              <EmptyState
                title={t("prs.emptyTitle")}
                description={t("prs.emptyDesc")}
                actions={
                  <Button
                    size="sm"
                    variant="secondary"
                    label={t("prs.syncBtn")}
                    icon={<RefreshCw className="h-3.5 w-3.5" />}
                    onClick={onSyncPullRequests}
                  />
                }
              />
            </div>
          ) : (
            <div className="divide-y divide-border/70">
              {filtered.map((pr) => {
                const sm = getStageMeta(pr.review_stage, locale);
                const isActive =
                  effectiveInspectedPr?.id === pr.id && isWideDesktop;
                const isSelected = batchSelectedIds.includes(pr.id);
                const ciOk =
                  pr.ci_status === "passing" || pr.ci_status === "success";
                const ciFail =
                  pr.ci_status === "failing" || pr.ci_status === "failure";
                const costUsd = pr.latest_token_usage?.estimated_cost_usd ?? 0;

                const statusText =
                  pr.open_findings_count > 0
                    ? t("v31.inbox.findingsCount", {
                        count: pr.open_findings_count,
                      })
                    : sm.label;

                return (
                  <div
                    key={pr.id}
                    data-pr-row={pr.id}
                    onClick={() => {
                      setInspectedPrId(pr.id);
                      if (!isWideDesktop) {
                        onOpenDeepReview(pr.id);
                      }
                    }}
                    onDoubleClick={() => onOpenDeepReview(pr.id)}
                    className={`group flex cursor-pointer items-center gap-3 px-6 py-3 transition-colors ${
                      isActive ? "bg-accent/70" : "hover:bg-accent/35"
                    }`}
                  >
                    {canBatchSelect && (
                      <div
                        className="shrink-0"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <CheckboxInput
                          label={`Select ${formatPrNumber(pr)}`}
                          isLabelHidden
                          size="sm"
                          value={isSelected}
                          isDisabled={
                            pr.state !== "open" ||
                            (!isSelected && batchSelectedIds.length >= 5)
                          }
                          onChange={() => toggleBatch(pr.id)}
                        />
                      </div>
                    )}

                    <span className="shrink-0">
                      {pr.state === "merged" ? (
                        <GitMerge className="h-4 w-4 text-[var(--color-data-categorical-4,#8b5cf6)]" />
                      ) : pr.state === "closed" ? (
                        <GitPullRequestClosed className="h-4 w-4 text-[var(--tone-rose)]" />
                      ) : pr.draft ? (
                        <GitPullRequestDraft className="h-4 w-4 text-muted-foreground" />
                      ) : (
                        <GitPullRequest className="h-4 w-4 text-[var(--tone-emerald)]" />
                      )}
                    </span>

                    {/* Disciplined 2-Line Main Column */}
                    <div className="min-w-0 flex-1 space-y-1">
                      {/* Line 1: #num + Title + at most 1 subtle exception tag */}
                      <div className="flex min-w-0 items-center justify-between gap-3">
                        <div className="flex min-w-0 flex-1 items-center gap-2">
                          <span className="shrink-0 font-mono-code text-xs tabular-nums text-muted-foreground">
                            {formatPrNumber(pr)}
                          </span>
                          <span
                            title={pr.title}
                            className="min-w-0 truncate text-[13.5px] font-medium text-foreground"
                          >
                            {pr.title}
                          </span>
                          {pr.has_conflict && pr.state === "open" ? (
                            <span className="shrink-0">
                              <Badge
                                variant="error"
                                label={t("prs.filterConflict")}
                              />
                            </span>
                          ) : pr.draft ? (
                            <span className="shrink-0">
                              <Badge variant="neutral" label="Draft" />
                            </span>
                          ) : null}
                        </div>

                        <span className="inline-flex shrink-0 items-center gap-1.5 text-xs">
                          <StatusDot
                            variant={stageDotVariant(sm.tone)}
                            label={sm.label}
                          />
                          <span className="whitespace-nowrap font-medium tabular-nums text-foreground/90">
                            {statusText}
                          </span>
                        </span>
                      </div>

                      {/* Line 2: Single-line metadata left + tabular diff/CI/cost right */}
                      <div className="flex min-w-0 items-center justify-between gap-3 font-mono-code text-[11.5px] text-muted-foreground">
                        <div className="flex min-w-0 flex-1 items-center gap-2 truncate">
                          {!selectedRepoId && (
                            <span className="truncate">
                              {pr.repository_full_name}
                            </span>
                          )}
                          <span className="shrink-0">@{pr.author_login}</span>
                          <span className="hidden min-w-0 items-center gap-1 truncate lg:inline-flex">
                            <GitBranch className="h-3 w-3 shrink-0 opacity-65" />
                            <span className="truncate">{pr.head_branch}</span>
                          </span>
                        </div>

                        <div className="flex shrink-0 items-center gap-2.5 tabular-nums">
                          <span title={`CI: ${pr.ci_status}`}>
                            {ciOk ? (
                              <CheckCircle2 className="h-3.5 w-3.5 text-[var(--tone-emerald)]" />
                            ) : ciFail ? (
                              <XCircle className="h-3.5 w-3.5 text-[var(--tone-rose)]" />
                            ) : (
                              <Clock className="h-3.5 w-3.5 text-[var(--tone-amber)]" />
                            )}
                          </span>
                          {costUsd > 0 && <span>${costUsd.toFixed(3)}</span>}
                          <span>
                            <span className="text-[var(--tone-emerald-fg)]">
                              +{pr.additions}
                            </span>{" "}
                            <span className="text-[var(--tone-rose-fg)]">
                              -{pr.deletions}
                            </span>
                          </span>
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Quiet Keyboard Triage Hint Footer */}
        {filtered.length > 0 && (
          <div className="flex shrink-0 items-center justify-between border-t border-border/60 px-6 py-2 text-[11px] text-muted-foreground">
            <span>{t("v3.inbox.keyboardHint")}</span>
            <span className="font-mono-code tabular-nums">
              {filtered.length} PR(s)
            </span>
          </div>
        )}
      </div>
    </LayoutContent>
  );

  return (
    <Layout
      height="fill"
      header={headerSlot}
      content={listSlot}
      end={
        isWideDesktop ? (
          <>
            <ResizeHandle
              direction="horizontal"
              isReversed
              hasDivider
              pillPlacement="end"
              resizable={inspectorPane.props}
              label={t("v31.inbox.resizeInspector")}
            />
            <LayoutPanel
              resizable={inspectorPane.props}
              isScrollable={false}
              padding={0}
              role="complementary"
              label="Pull Request Triage Inspector"
            >
              <InboxInspectorPanel
                pr={effectiveInspectedPr}
                user={user}
                busyAction={busyAction}
                onOpenDeepReview={onOpenDeepReview}
                onQuickStartReview={onQuickStartReview}
                onApprovePr={onApprovePr}
                onMergePr={onMergePr}
              />
            </LayoutPanel>
          </>
        ) : undefined
      }
    />
  );
}
