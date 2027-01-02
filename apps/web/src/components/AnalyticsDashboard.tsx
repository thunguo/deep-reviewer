"use client";

import { useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Coins,
  Download,
  FileText,
  GitPullRequest,
  RefreshCw,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { Text } from "@astryxdesign/core/Text";
import type { AnalyticsSummaryData, RepositoryItem } from "@/lib/types";
import { getVerdictMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { GoldenEvalPanel } from "@/views/repositories/GoldenEvalPanel";
import { useNotify } from "@/lib/notify";

interface AnalyticsDashboardProps {
  data?: AnalyticsSummaryData;
  isLoading: boolean;
  isFetching: boolean;
  repositories: RepositoryItem[];
  selectedRepoId: string | null;
  windowDays: number;
  onSelectRepoId: (repoId: string | null) => void;
  onSelectWindowDays: (days: number) => void;
  onRefresh: () => void;
  onOpenPrs?: () => void;
}

function formatDuration(sec: number): string {
  if (!sec || sec <= 0) return "0s";
  if (sec < 60) return `${Math.round(sec)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return s > 0 ? `${m}m ${s}s` : `${m}m`;
}

function formatPct(ratio: number): string {
  return `${Math.round((ratio || 0) * 100)}%`;
}

function triggerTextDownload(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function AnalyticsDashboard({
  data,
  isLoading,
  isFetching,
  repositories,
  selectedRepoId,
  windowDays,
  onSelectRepoId,
  onSelectWindowDays,
  onRefresh,
  onOpenPrs,
}: AnalyticsDashboardProps) {
  const { locale, t } = useI18n();
  const toast = useNotify();
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  const series = useMemo(() => data?.daily_series || [], [data?.daily_series]);
  const hasSeriesActivity = useMemo(
    () => series.some((d) => d.reviews > 0 || d.cost_usd > 0),
    [series]
  );

  // Native SVG chart geometry using Astryx data-visualization CSS custom properties
  const chartW = 960;
  const chartH = 224;
  const padL = 36;
  const padR = 54;
  const padT = 18;
  const padB = 28;
  const innerW = chartW - padL - padR;
  const innerH = chartH - padT - padB;

  const maxReviews = useMemo(
    () => Math.max(4, Math.ceil(Math.max(1, ...series.map((d) => d.reviews)) / 4) * 4),
    [series]
  );
  const maxCost = useMemo(
    () => Math.max(0.04, ...series.map((d) => d.cost_usd)),
    [series]
  );

  const costPoints = useMemo(() => {
    if (series.length === 0) return "";
    const step = innerW / Math.max(1, series.length);
    return series
      .map((d, i) => {
        const x = padL + i * step + step / 2;
        const y = padT + innerH - (d.cost_usd / maxCost) * innerH;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
  }, [series, innerW, innerH, maxCost]);

  const verdictEntries = useMemo(() => {
    const vc = data?.verdict_counts || {};
    return Object.entries(vc).sort((a, b) => b[1] - a[1]);
  }, [data?.verdict_counts]);

  const totalVerdicts = useMemo(
    () => verdictEntries.reduce((sum, [, c]) => sum + c, 0),
    [verdictEntries]
  );

  const sevCounts = data?.severity_counts || { P0: 0, P1: 0, P2: 0 };
  const totalSev = (sevCounts.P0 || 0) + (sevCounts.P1 || 0) + (sevCounts.P2 || 0);
  const fs = data?.findings_summary;

  const handleExportMarkdown = () => {
    if (!data) return;
    const repoLabel =
      repositories.find((r) => r.id === selectedRepoId)?.full_name || "All Repositories";
    const lines = [
      `# DeepReviewer Analytics Report (${repoLabel} · Last ${data.window_days}d)`,
      "",
      "## Summary KPIs",
      `- Total Reviews: ${data.total_reviews} (completed: ${data.completed_reviews}, avg duration: ${formatDuration(data.avg_duration_seconds)})`,
      `- Total API Spend: $${data.total_cost_usd.toFixed(4)} (avg $${data.avg_cost_per_review_usd.toFixed(4)}/review, cache hit: ${formatPct(data.avg_cache_hit_rate)})`,
      `- Findings: ${data.findings_summary.total} (adoption: ${formatPct(data.findings_summary.adoption_rate)}, FP rate: ${formatPct(data.findings_summary.false_positive_rate)}, AI: ${data.findings_summary.ai_generated}, Manual: ${data.findings_summary.human_manual})`,
      "",
      "## Rule Signal Leaderboard",
      "| Rule ID | Category | Total | Published | Addressed | FP | FP Rate |",
      "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
      ...data.rule_leaderboard.map(
        (r) =>
          `| \`${r.rule_id}\` | ${r.category} | ${r.total} | ${r.published} | ${r.addressed} | ${r.false_positive} | ${formatPct(r.fp_rate)} |`
      ),
      "",
      "## By Repository",
      "| Repository | Reviews | Findings | FP Rate | Total Cost (USD) |",
      "| --- | ---: | ---: | ---: | ---: |",
      ...data.by_repository.map(
        (rp) =>
          `| \`${rp.full_name}\` | ${rp.reviews} | ${rp.findings} | ${formatPct(rp.false_positive_rate)} | $${rp.cost_usd.toFixed(4)} |`
      ),
    ];
    triggerTextDownload(
      `deepreviewer-analytics-${data.window_days}d.md`,
      lines.join("\n") + "\n",
      "text/markdown;charset=utf-8"
    );
    toast.success(t("toast.exportDone"));
  };

  const handleExportCsv = () => {
    if (!data) return;
    const header = "date,reviews,findings,cost_usd";
    const rows = data.daily_series.map(
      (d) => `${d.date},${d.reviews},${d.findings},${d.cost_usd.toFixed(4)}`
    );
    triggerTextDownload(
      `deepreviewer-daily-${data.window_days}d.csv`,
      [header, ...rows].join("\n") + "\n",
      "text/csv;charset=utf-8"
    );
    toast.success(t("toast.exportDone"));
  };

  const repoSelectorOptions = useMemo(
    () => [
      { value: "__all__", label: t("analytics.allRepos") },
      ...repositories.map((repo) => ({
        value: repo.id,
        label: repo.full_name,
      })),
    ],
    [repositories, t]
  );

  return (
    <div className="mx-auto max-w-[1200px] space-y-6 px-6 py-7 lg:px-8">
      {/* Header & Controls */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2.5">
            <BarChart3 className="h-5 w-5 text-[var(--color-data-categorical-blue,var(--ai-accent))]" />
            <Heading level={2} weight="semibold">
              {t("analytics.title")}
            </Heading>
          </div>
          <Text type="supporting" color="secondary" size="sm" display="block">
            {t("analytics.subtitle")}
          </Text>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="w-52">
            <Selector
              label={t("analytics.colRepo")}
              isLabelHidden
              size="sm"
              value={selectedRepoId || "__all__"}
              onChange={(val) => onSelectRepoId(!val || val === "__all__" ? null : val)}
              options={repoSelectorOptions}
            />
          </div>

          <SegmentedControl
            label="Time Window"
            size="sm"
            value={String(windowDays)}
            onChange={(val) => onSelectWindowDays(Number(val) || 30)}
          >
            {[7, 30, 90].map((days) => (
              <SegmentedControlItem
                key={days}
                value={String(days)}
                label={t("analytics.windowDays", { days })}
              />
            ))}
          </SegmentedControl>

          <Button
            size="sm"
            variant="secondary"
            label={t("analytics.exportMd")}
            icon={<FileText className="h-3.5 w-3.5" />}
            isDisabled={!data}
            onClick={handleExportMarkdown}
          />

          <Button
            size="sm"
            variant="secondary"
            label={t("analytics.exportCsv")}
            icon={<Download className="h-3.5 w-3.5" />}
            isDisabled={!data}
            onClick={handleExportCsv}
          />

          <Button
            size="sm"
            variant="ghost"
            label={t("analytics.refresh")}
            icon={<RefreshCw className={`h-3.5 w-3.5 ${isFetching ? "animate-spin" : ""}`} />}
            isLoading={isFetching}
            onClick={onRefresh}
          />
        </div>
      </div>

      {isLoading && !data ? (
        <div className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {[0, 1, 2, 3].map((i) => (
              <div
                key={i}
                className="space-y-2.5 rounded-xl border border-border bg-card p-5"
              >
                <Skeleton width={96} height={14} index={i} />
                <Skeleton width={72} height={28} index={i + 1} />
                <Skeleton width="85%" height={12} index={i + 2} />
              </div>
            ))}
          </div>
          <div className="rounded-xl border border-border bg-card p-5">
            <Skeleton width="100%" height={220} index={4} />
          </div>
        </div>
      ) : data && data.total_reviews === 0 ? (
        <div className="rounded-xl bg-card py-12 ring-1 ring-border/60">
          <EmptyState
            title={t("empty.analyticsTitle")}
            description={t("empty.analyticsDesc")}
            icon={<BarChart3 className="h-6 w-6" />}
            actions={
              onOpenPrs ? (
                <Button
                  size="sm"
                  variant="primary"
                  label={t("empty.analyticsCta")}
                  icon={<GitPullRequest className="h-3.5 w-3.5" />}
                  onClick={onOpenPrs}
                />
              ) : undefined
            }
          />
        </div>
      ) : (
        <>
          {/* 4 KPI Strip */}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <div className="rounded-xl bg-card p-5 ring-1 ring-border/60">
              <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
                <span>{t("analytics.kpiReviews")}</span>
                <Activity className="h-4 w-4 text-[var(--color-data-categorical-blue,var(--ai-accent))]" />
              </div>
              <div className="mt-2 font-mono-code text-[26px] font-semibold tracking-tight tabular-nums text-foreground">
                {data?.total_reviews ?? 0}
              </div>
              <Text type="supporting" size="xsm" color="secondary" display="block">
                {t("analytics.kpiReviewsSub", {
                  completed: data?.completed_reviews ?? 0,
                  duration: formatDuration(data?.avg_duration_seconds ?? 0),
                })}
              </Text>
            </div>

            <div className="rounded-xl bg-card p-5 ring-1 ring-border/60">
              <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
                <span>{t("analytics.kpiCost")}</span>
                <Coins className="h-4 w-4 text-[var(--color-data-categorical-orange,var(--tone-amber-fg))]" />
              </div>
              <div className="mt-2 font-mono-code text-[26px] font-semibold tracking-tight tabular-nums text-foreground">
                ${(data?.total_cost_usd ?? 0).toFixed(3)}
              </div>
              <Text type="supporting" size="xsm" color="secondary" display="block">
                {t("analytics.kpiCostSub", {
                  avg: (data?.avg_cost_per_review_usd ?? 0).toFixed(3),
                  cache: Math.round((data?.avg_cache_hit_rate ?? 0) * 100),
                })}
              </Text>
            </div>

            <div className="rounded-xl bg-card p-5 ring-1 ring-border/60">
              <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
                <span>{t("analytics.kpiAdoption")}</span>
                <CheckCircle2 className="h-4 w-4 text-[var(--color-data-categorical-green,var(--tone-emerald-fg))]" />
              </div>
              <div className="mt-2 font-mono-code text-[26px] font-semibold tracking-tight tabular-nums text-foreground">
                {formatPct(fs?.adoption_rate ?? 0)}
              </div>
              <Text type="supporting" size="xsm" color="secondary" display="block">
                {t("analytics.kpiAdoptionSub", {
                  pub: fs?.published ?? 0,
                  addr: fs?.addressed ?? 0,
                  total: fs?.total ?? 0,
                })}
              </Text>
            </div>

            <div className="rounded-xl bg-card p-5 ring-1 ring-border/60">
              <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
                <span>{t("analytics.kpiFpRate")}</span>
                <AlertTriangle
                  className={`h-4 w-4 ${
                    (fs?.false_positive_rate ?? 0) >= 0.25
                      ? "text-[var(--color-data-categorical-red,var(--tone-rose-fg))]"
                      : "text-muted-foreground"
                  }`}
                />
              </div>
              <div className="mt-2 font-mono-code text-[26px] font-semibold tracking-tight tabular-nums text-foreground">
                {formatPct(fs?.false_positive_rate ?? 0)}
              </div>
              <Text type="supporting" size="xsm" color="secondary" display="block">
                {t("analytics.kpiFpRateSub", {
                  fp: fs?.false_positive ?? 0,
                  ai: fs?.ai_generated ?? 0,
                  human: fs?.human_manual ?? 0,
                })}
              </Text>
            </div>
          </div>

          {/* Daily Activity & Cost SVG Chart (Astryx --color-data-categorical-* tokens) */}
          <section className="rounded-xl bg-card p-5 ring-1 ring-border/60">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
              <div>
                <Heading level={4} weight="semibold">
                  {t("analytics.chartTitle")}
                </Heading>
                <Text type="supporting" size="xsm" color="secondary" display="block">
                  {t("analytics.chartSub")}
                </Text>
              </div>
              <div className="flex items-center gap-4 text-xs text-muted-foreground">
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2.5 w-2.5 rounded-xs"
                    style={{ background: "var(--color-data-categorical-blue, var(--ai-accent))" }}
                  />
                  <span>{t("analytics.legendReviews")}</span>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ background: "var(--color-data-categorical-orange, var(--tone-amber-fg))" }}
                  />
                  <span>{t("analytics.legendCost")}</span>
                </span>
              </div>
            </div>

            {!hasSeriesActivity ? (
              <div className="rounded-lg border border-dashed border-border py-12 text-center text-sm text-muted-foreground">
                {t("analytics.chartEmpty")}
              </div>
            ) : (
              <div className="relative w-full overflow-x-auto">
                <svg
                  viewBox={`0 0 ${chartW} ${chartH}`}
                  className="h-auto w-full min-w-[540px]"
                  role="img"
                  aria-label={t("analytics.chartTitle")}
                >
                  {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
                    const y = padT + innerH * (1 - frac);
                    return (
                      <g key={frac}>
                        <line
                          x1={padL}
                          x2={chartW - padR}
                          y1={y}
                          y2={y}
                          stroke="currentColor"
                          strokeOpacity={0.09}
                          strokeDasharray={frac === 0 ? undefined : "3 3"}
                        />
                        <text
                          x={padL - 8}
                          y={y + 3.5}
                          textAnchor="end"
                          fill="currentColor"
                          fillOpacity={0.5}
                          fontSize={10}
                        >
                          {Math.round(maxReviews * frac)}
                        </text>
                        <text
                          x={chartW - padR + 8}
                          y={y + 3.5}
                          textAnchor="start"
                          fill="currentColor"
                          fillOpacity={0.5}
                          fontSize={10}
                        >
                          ${(maxCost * frac).toFixed(2)}
                        </text>
                      </g>
                    );
                  })}

                  {series.map((d, i) => {
                    const step = innerW / Math.max(1, series.length);
                    const barW = Math.max(6, Math.min(22, step * 0.58));
                    const x = padL + i * step + (step - barW) / 2;
                    const barH = (d.reviews / maxReviews) * innerH;
                    const y = padT + innerH - barH;
                    const isHovered = hoveredIdx === i;
                    const showLabel =
                      series.length <= 10 ||
                      i === 0 ||
                      i === series.length - 1 ||
                      i % Math.ceil(series.length / 6) === 0;
                    return (
                      <g
                        key={d.date}
                        onMouseEnter={() => setHoveredIdx(i)}
                        onMouseLeave={() => setHoveredIdx(null)}
                        className="cursor-pointer"
                      >
                        <rect
                          x={padL + i * step}
                          y={padT}
                          width={step}
                          height={innerH}
                          fill="transparent"
                        />
                        <rect
                          x={x}
                          y={y}
                          width={barW}
                          height={Math.max(0, barH)}
                          rx={3}
                          fill="var(--color-data-categorical-blue, var(--ai-accent))"
                          fillOpacity={isHovered ? 0.96 : 0.72}
                        />
                        {showLabel && (
                          <text
                            x={padL + i * step + step / 2}
                            y={chartH - 8}
                            textAnchor="middle"
                            fill="currentColor"
                            fillOpacity={0.55}
                            fontSize={10}
                          >
                            {d.date.slice(5)}
                          </text>
                        )}
                      </g>
                    );
                  })}

                  {costPoints && (
                    <polyline
                      fill="none"
                      stroke="var(--color-data-categorical-orange, var(--tone-amber-fg))"
                      strokeWidth={2}
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      points={costPoints}
                    />
                  )}
                  {series.map((d, i) => {
                    if (d.cost_usd <= 0 && hoveredIdx !== i) return null;
                    const step = innerW / Math.max(1, series.length);
                    const cx = padL + i * step + step / 2;
                    const cy = padT + innerH - (d.cost_usd / maxCost) * innerH;
                    return (
                      <circle
                        key={`pt-${d.date}`}
                        cx={cx}
                        cy={cy}
                        r={hoveredIdx === i ? 4 : 2.6}
                        fill="var(--color-data-categorical-orange, var(--tone-amber-fg))"
                      />
                    );
                  })}
                </svg>

                {hoveredIdx !== null && series[hoveredIdx] && (
                  <div className="mt-2 flex flex-wrap items-center justify-end gap-4 text-xs text-muted-foreground">
                    <span className="font-mono-code font-medium text-foreground">
                      {series[hoveredIdx].date}
                    </span>
                    <span>
                      {t("analytics.legendReviews")}:{" "}
                      <strong className="font-mono-code text-foreground">
                        {series[hoveredIdx].reviews}
                      </strong>
                    </span>
                    <span>
                      {t("analytics.colFindings")}:{" "}
                      <strong className="font-mono-code text-foreground">
                        {series[hoveredIdx].findings}
                      </strong>
                    </span>
                    <span>
                      {t("analytics.legendCost")}:{" "}
                      <strong className="font-mono-code text-foreground">
                        ${series[hoveredIdx].cost_usd.toFixed(4)}
                      </strong>
                    </span>
                  </div>
                )}
              </div>
            )}
          </section>

          {/* Verdict & Severity Split */}
          <div className="grid gap-4 lg:grid-cols-2">
            <section className="space-y-3.5 rounded-xl bg-card p-5 ring-1 ring-border/60">
              <Heading level={4} weight="semibold">
                {t("analytics.verdictTitle")}
              </Heading>

              {verdictEntries.length === 0 ? (
                <Text type="supporting" color="secondary" size="xsm" display="block">
                  {t("analytics.chartEmpty")}
                </Text>
              ) : (
                <div className="space-y-3">
                  {verdictEntries.map(([verdictKey, count]) => {
                    const vm = getVerdictMeta(verdictKey, locale);
                    const pct = totalVerdicts ? Math.round((count / totalVerdicts) * 100) : 0;
                    const barFill =
                      vm.tone === "emerald"
                        ? "var(--color-data-categorical-green, var(--tone-emerald-fg))"
                        : vm.tone === "amber"
                          ? "var(--color-data-categorical-orange, var(--tone-amber-fg))"
                          : vm.tone === "scarlet"
                            ? "var(--color-data-categorical-red, var(--tone-rose-fg))"
                            : "var(--color-data-categorical-blue, var(--ai-accent))";
                    return (
                      <div key={verdictKey} className="space-y-1.5">
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-medium text-foreground">{vm.label}</span>
                          <span className="font-mono-code tabular-nums text-muted-foreground">
                            {count} ({pct}%)
                          </span>
                        </div>
                        <div className="h-2 w-full overflow-hidden rounded-full bg-secondary">
                          <div
                            className="h-full rounded-full"
                            style={{
                              width: `${Math.max(4, pct)}%`,
                              background: barFill,
                            }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>

            <section className="space-y-4 rounded-xl bg-card p-5 ring-1 ring-border/60">
              <Heading level={4} weight="semibold">
                {t("analytics.severityTitle")}
              </Heading>

              <div className="grid grid-cols-3 gap-3">
                {(
                  [
                    { key: "P0", variant: "error" as const },
                    { key: "P1", variant: "warning" as const },
                    { key: "P2", variant: "info" as const },
                  ] as const
                ).map((item) => {
                  const val = sevCounts[item.key] || 0;
                  const pct = totalSev ? Math.round((val / totalSev) * 100) : 0;
                  return (
                    <div
                      key={item.key}
                      className="rounded-lg bg-rail/60 p-3.5 ring-1 ring-border/50"
                    >
                      <Badge variant={item.variant} label={item.key} />
                      <div className="mt-2 font-mono-code text-xl font-semibold tabular-nums text-foreground">
                        {val}
                      </div>
                      <div className="text-xs text-muted-foreground">{pct}%</div>
                    </div>
                  );
                })}
              </div>

              <div className="space-y-2 border-t border-border/60 pt-3.5">
                <div className="flex items-center justify-between text-xs">
                  <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                    <Sparkles className="h-3.5 w-3.5 text-[var(--color-data-categorical-blue,var(--ai-accent))]" />
                    <span>
                      {t("analytics.severityAi")}:{" "}
                      <strong className="font-mono-code text-foreground">
                        {fs?.ai_generated ?? 0}
                      </strong>
                    </span>
                  </span>
                  <span className="text-muted-foreground">
                    {t("analytics.severityHuman")}:{" "}
                    <strong className="font-mono-code text-foreground">
                      {fs?.human_manual ?? 0}
                    </strong>
                  </span>
                </div>
                <div className="flex h-2 w-full overflow-hidden rounded-full bg-secondary">
                  {fs && fs.total > 0 && (
                    <>
                      <div
                        className="h-full"
                        style={{
                          width: `${Math.round((fs.ai_generated / fs.total) * 100)}%`,
                          background: "var(--color-data-categorical-blue, var(--ai-accent))",
                        }}
                      />
                      <div
                        className="h-full"
                        style={{
                          width: `${Math.round((fs.human_manual / fs.total) * 100)}%`,
                          background: "var(--color-data-categorical-green, var(--tone-emerald-fg))",
                        }}
                      />
                    </>
                  )}
                </div>
              </div>
            </section>
          </div>

          {/* Rule Signal Leaderboard */}
          <section className="overflow-hidden rounded-xl bg-card ring-1 ring-border/60">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 px-5 py-4">
              <div>
                <div className="flex items-center gap-2">
                  <ShieldAlert className="h-4 w-4 text-[var(--color-data-categorical-blue,var(--ai-accent))]" />
                  <Heading level={4} weight="semibold">
                    {t("analytics.rulesTitle")}
                  </Heading>
                </div>
                <Text type="supporting" size="xsm" color="secondary" display="block">
                  {t("analytics.rulesHint")}
                </Text>
              </div>
            </div>

            {!data?.rule_leaderboard?.length ? (
              <div className="py-10 text-center text-sm text-muted-foreground">
                {t("analytics.rulesEmpty")}
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[13px]">
                  <thead className="border-b border-border/60 bg-rail/60 text-xs text-muted-foreground">
                    <tr>
                      <th className="px-5 py-2.5 font-medium">{t("analytics.colRule")}</th>
                      <th className="px-4 py-2.5 font-medium">{t("analytics.colCategory")}</th>
                      <th className="px-4 py-2.5 text-right font-medium">{t("analytics.colTotal")}</th>
                      <th className="px-4 py-2.5 text-right font-medium">{t("analytics.colPublished")}</th>
                      <th className="px-4 py-2.5 text-right font-medium">{t("analytics.colAddressed")}</th>
                      <th className="px-4 py-2.5 text-right font-medium">{t("analytics.colFp")}</th>
                      <th className="px-5 py-2.5 text-right font-medium">{t("analytics.colFpRate")}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {data.rule_leaderboard.map((row) => {
                      const highFp = row.fp_rate >= 0.25 && row.false_positive > 0;
                      return (
                        <tr key={row.rule_id} className="hover:bg-accent/30">
                          <td className="px-5 py-3 font-mono-code text-xs font-medium text-foreground">
                            {row.rule_id}
                          </td>
                          <td className="px-4 py-3 text-xs text-muted-foreground">
                            {row.category}
                          </td>
                          <td className="px-4 py-3 text-right font-mono-code tabular-nums">
                            {row.total}
                          </td>
                          <td className="px-4 py-3 text-right font-mono-code tabular-nums">
                            {row.published}
                          </td>
                          <td className="px-4 py-3 text-right font-mono-code tabular-nums">
                            {row.addressed}
                          </td>
                          <td className="px-4 py-3 text-right font-mono-code tabular-nums">
                            {row.false_positive}
                          </td>
                          <td className="px-5 py-3 text-right">
                            <Badge
                              variant={highFp ? "error" : "success"}
                              label={formatPct(row.fp_rate)}
                            />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Golden Eval Regression Benchmark (v5.0) */}
          <GoldenEvalPanel
            repoId={selectedRepoId && selectedRepoId !== "__all__" ? selectedRepoId : null}
          />

          {/* By Repository Table */}
          {data?.by_repository && data.by_repository.length > 0 && (
            <section className="overflow-hidden rounded-xl bg-card ring-1 ring-border/60">
              <div className="border-b border-border/60 px-5 py-3.5">
                <Heading level={4} weight="semibold">
                  {t("analytics.reposTitle")}
                </Heading>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[13px]">
                  <thead className="border-b border-border/60 bg-rail/60 text-xs text-muted-foreground">
                    <tr>
                      <th className="px-5 py-2.5 font-medium">{t("analytics.colRepo")}</th>
                      <th className="px-4 py-2.5 text-right font-medium">{t("analytics.colReviews")}</th>
                      <th className="px-4 py-2.5 text-right font-medium">{t("analytics.colFindings")}</th>
                      <th className="px-4 py-2.5 text-right font-medium">{t("analytics.colFpRate")}</th>
                      <th className="px-5 py-2.5 text-right font-medium">{t("analytics.colCost")}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {data.by_repository.map((repo) => (
                      <tr key={repo.repository_id} className="hover:bg-accent/30">
                        <td className="px-5 py-3 font-mono-code text-xs font-medium text-foreground">
                          {repo.full_name}
                        </td>
                        <td className="px-4 py-3 text-right font-mono-code tabular-nums">
                          {repo.reviews}
                        </td>
                        <td className="px-4 py-3 text-right font-mono-code tabular-nums">
                          {repo.findings}
                        </td>
                        <td className="px-4 py-3 text-right font-mono-code tabular-nums">
                          {formatPct(repo.false_positive_rate)}
                        </td>
                        <td className="px-5 py-3 text-right font-mono-code tabular-nums">
                          ${repo.cost_usd.toFixed(3)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}
