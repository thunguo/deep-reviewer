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
import { toast } from "sonner";
import type { AnalyticsSummaryData, RepositoryItem } from "@/lib/types";
import { getVerdictMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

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
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  const series = useMemo(() => data?.daily_series || [], [data?.daily_series]);
  const hasSeriesActivity = useMemo(
    () => series.some((d) => d.reviews > 0 || d.cost_usd > 0),
    [series]
  );

  // Native SVG chart geometry (full-width 960x220 aspect ratio)
  const chartW = 960;
  const chartH = 220;
  const padL = 36;
  const padR = 52;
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

  return (
    <div className="mx-auto max-w-[1160px] space-y-6 px-6 py-7 lg:px-8">
      {/* Header & Controls */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2.5">
            <BarChart3 className="h-5 w-5 text-[var(--ai-accent)]" />
            <h1 className="text-[20px] font-semibold tracking-[-0.02em] text-foreground">
              {t("analytics.title")}
            </h1>
          </div>
          <p className="text-[13.5px] text-muted-foreground">
            {t("analytics.subtitle")}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label={t("analytics.colRepo")}
            value={selectedRepoId || ""}
            onChange={(e) => onSelectRepoId(e.target.value || null)}
            className="h-8.5 rounded-lg border border-border bg-card px-3 pr-7 text-[13px] text-foreground outline-none focus:border-[var(--border-strong)]"
          >
            <option value="">{t("analytics.allRepos")}</option>
            {repositories.map((repo) => (
              <option key={repo.id} value={repo.id}>
                {repo.full_name}
              </option>
            ))}
          </select>

          <div className="inline-flex rounded-lg border border-border bg-rail p-0.5">
            {[7, 30, 90].map((days) => (
              <button
                key={days}
                type="button"
                onClick={() => onSelectWindowDays(days)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer ${
                  windowDays === days
                    ? "bg-card text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {t("analytics.windowDays", { days })}
              </button>
            ))}
          </div>

          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!data}
            onClick={handleExportMarkdown}
          >
            <FileText className="h-3.5 w-3.5" />
            <span>{t("analytics.exportMd")}</span>
          </Button>

          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!data}
            onClick={handleExportCsv}
          >
            <Download className="h-3.5 w-3.5" />
            <span>{t("analytics.exportCsv")}</span>
          </Button>

          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isFetching}
            onClick={onRefresh}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? "animate-spin" : ""}`} />
            <span>{t("analytics.refresh")}</span>
          </Button>
        </div>
      </div>

      {isLoading && !data ? (
        <div className="surface-card rounded-xl py-16 text-center text-sm text-muted-foreground">
          {t("analytics.loading")}
        </div>
      ) : data && data.total_reviews === 0 ? (
        <div className="surface-card flex flex-col items-center justify-center rounded-xl px-6 py-16 text-center">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-border bg-card text-muted-foreground">
            <BarChart3 className="h-5 w-5" />
          </div>
          <h2 className="mt-4 text-base font-semibold text-foreground">
            {t("empty.analyticsTitle")}
          </h2>
          <p className="mt-1.5 max-w-md text-sm text-muted-foreground">
            {t("empty.analyticsDesc")}
          </p>
          {onOpenPrs && (
            <Button
              type="button"
              size="sm"
              className="mt-5"
              onClick={onOpenPrs}
            >
              <GitPullRequest className="h-3.5 w-3.5" />
              <span>{t("empty.analyticsCta")}</span>
            </Button>
          )}
        </div>
      ) : (
        <>
          {/* 4 KPI Cards */}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <div className="surface-card rounded-xl p-5">
              <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
                <span>{t("analytics.kpiReviews")}</span>
                <Activity className="h-4 w-4 text-[var(--ai-accent)]" />
              </div>
              <div className="mt-2 font-mono-code tabular-nums text-[26px] font-semibold tracking-tight text-foreground">
                {data?.total_reviews ?? 0}
              </div>
              <div className="mt-1.5 text-xs text-muted-foreground">
                {t("analytics.kpiReviewsSub", {
                  completed: data?.completed_reviews ?? 0,
                  duration: formatDuration(data?.avg_duration_seconds ?? 0),
                })}
              </div>
            </div>

            <div className="surface-card rounded-xl p-5">
              <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
                <span>{t("analytics.kpiCost")}</span>
                <Coins className="h-4 w-4 text-[var(--tone-amber-fg)]" />
              </div>
              <div className="mt-2 font-mono-code tabular-nums text-[26px] font-semibold tracking-tight text-foreground">
                ${(data?.total_cost_usd ?? 0).toFixed(3)}
              </div>
              <div className="mt-1.5 text-xs text-muted-foreground">
                {t("analytics.kpiCostSub", {
                  avg: (data?.avg_cost_per_review_usd ?? 0).toFixed(3),
                  cache: Math.round((data?.avg_cache_hit_rate ?? 0) * 100),
                })}
              </div>
            </div>

            <div className="surface-card rounded-xl p-5">
              <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
                <span>{t("analytics.kpiAdoption")}</span>
                <CheckCircle2 className="h-4 w-4 text-[var(--tone-emerald-fg)]" />
              </div>
              <div className="mt-2 font-mono-code tabular-nums text-[26px] font-semibold tracking-tight text-foreground">
                {formatPct(fs?.adoption_rate ?? 0)}
              </div>
              <div className="mt-1.5 text-xs text-muted-foreground">
                {t("analytics.kpiAdoptionSub", {
                  pub: fs?.published ?? 0,
                  addr: fs?.addressed ?? 0,
                  total: fs?.total ?? 0,
                })}
              </div>
            </div>

            <div className="surface-card rounded-xl p-5">
              <div className="flex items-center justify-between text-xs font-medium text-muted-foreground">
                <span>{t("analytics.kpiFpRate")}</span>
                <AlertTriangle
                  className={`h-4 w-4 ${
                    (fs?.false_positive_rate ?? 0) >= 0.25
                      ? "text-[var(--tone-rose-fg)]"
                      : "text-muted-foreground"
                  }`}
                />
              </div>
              <div className="mt-2 font-mono-code tabular-nums text-[26px] font-semibold tracking-tight text-foreground">
                {formatPct(fs?.false_positive_rate ?? 0)}
              </div>
              <div className="mt-1.5 text-xs text-muted-foreground">
                {t("analytics.kpiFpRateSub", {
                  fp: fs?.false_positive ?? 0,
                  ai: fs?.ai_generated ?? 0,
                  human: fs?.human_manual ?? 0,
                })}
              </div>
            </div>
          </div>

          {/* Daily Activity & Cost SVG Chart */}
          <section className="surface-card rounded-xl p-5">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-[15px] font-semibold text-foreground">
                  {t("analytics.chartTitle")}
                </h2>
                <p className="text-xs text-muted-foreground">
                  {t("analytics.chartSub")}
                </p>
              </div>
              <div className="flex items-center gap-4 text-xs text-muted-foreground">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2.5 w-2.5 rounded-xs bg-[var(--ai-accent)]/75" />
                  <span>{t("analytics.legendReviews")}</span>
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-[var(--tone-amber-fg)]" />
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
                  {/* Subtle horizontal gridlines */}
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

                  {/* Bars for daily reviews */}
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
                          fill="var(--ai-accent)"
                          fillOpacity={isHovered ? 0.95 : 0.65}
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

                  {/* Line for daily API spend */}
                  {costPoints && (
                    <polyline
                      fill="none"
                      stroke="var(--tone-amber-fg)"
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
                        fill="var(--tone-amber-fg)"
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
            {/* Merge Verdict Distribution */}
            <section className="surface-card rounded-xl p-5 space-y-3.5">
              <h2 className="text-[15px] font-semibold text-foreground">
                {t("analytics.verdictTitle")}
              </h2>

              {verdictEntries.length === 0 ? (
                <p className="py-6 text-center text-xs text-muted-foreground">
                  {t("analytics.chartEmpty")}
                </p>
              ) : (
                <div className="space-y-3">
                  {verdictEntries.map(([verdictKey, count]) => {
                    const vm = getVerdictMeta(verdictKey, locale);
                    const pct = totalVerdicts ? Math.round((count / totalVerdicts) * 100) : 0;
                    const barColor =
                      vm.tone === "emerald"
                        ? "bg-[var(--tone-emerald-fg)]"
                        : vm.tone === "amber"
                          ? "bg-[var(--tone-amber-fg)]"
                          : vm.tone === "scarlet"
                            ? "bg-[var(--tone-rose-fg)]"
                            : "bg-[var(--ai-accent)]";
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
                            className={`h-full rounded-full ${barColor}`}
                            style={{ width: `${Math.max(4, pct)}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>

            {/* Severity & Human Collaboration */}
            <section className="surface-card rounded-xl p-5 space-y-4">
              <h2 className="text-[15px] font-semibold text-foreground">
                {t("analytics.severityTitle")}
              </h2>

              <div className="grid grid-cols-3 gap-3">
                {(
                  [
                    { key: "P0", tone: "scarlet" as const },
                    { key: "P1", tone: "amber" as const },
                    { key: "P2", tone: "cobalt" as const },
                  ] as const
                ).map((item) => {
                  const val = sevCounts[item.key] || 0;
                  const pct = totalSev ? Math.round((val / totalSev) * 100) : 0;
                  return (
                    <div
                      key={item.key}
                      className="rounded-lg border border-border bg-rail/60 p-3.5"
                    >
                      <QuietBadge tone={item.tone}>{item.key}</QuietBadge>
                      <div className="mt-2 font-mono-code tabular-nums text-xl font-semibold text-foreground">
                        {val}
                      </div>
                      <div className="text-xs text-muted-foreground">{pct}%</div>
                    </div>
                  );
                })}
              </div>

              <div className="space-y-2 border-t border-border pt-3.5">
                <div className="flex items-center justify-between text-xs">
                  <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                    <Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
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
                        className="h-full bg-[var(--ai-accent)]"
                        style={{
                          width: `${Math.round((fs.ai_generated / fs.total) * 100)}%`,
                        }}
                      />
                      <div
                        className="h-full bg-[var(--tone-emerald-fg)]"
                        style={{
                          width: `${Math.round((fs.human_manual / fs.total) * 100)}%`,
                        }}
                      />
                    </>
                  )}
                </div>
              </div>
            </section>
          </div>

          {/* Rule Signal Leaderboard */}
          <section className="surface-card overflow-hidden rounded-xl">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-5 py-4">
              <div>
                <h2 className="flex items-center gap-2 text-[15px] font-semibold text-foreground">
                  <ShieldAlert className="h-4 w-4 text-[var(--ai-accent)]" />
                  <span>{t("analytics.rulesTitle")}</span>
                </h2>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {t("analytics.rulesHint")}
                </p>
              </div>
            </div>

            {!data?.rule_leaderboard?.length ? (
              <div className="py-10 text-center text-sm text-muted-foreground">
                {t("analytics.rulesEmpty")}
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[13px]">
                  <thead className="border-b border-border bg-rail/60 text-xs text-muted-foreground">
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
                  <tbody className="divide-y divide-border">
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
                            <QuietBadge tone={highFp ? "scarlet" : "emerald"}>
                              {formatPct(row.fp_rate)}
                            </QuietBadge>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* By Repository Table */}
          {data?.by_repository && data.by_repository.length > 0 && (
            <section className="surface-card overflow-hidden rounded-xl">
              <div className="border-b border-border px-5 py-3.5">
                <h2 className="text-[15px] font-semibold text-foreground">
                  {t("analytics.reposTitle")}
                </h2>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[13px]">
                  <thead className="border-b border-border bg-rail/60 text-xs text-muted-foreground">
                    <tr>
                      <th className="px-5 py-2.5 font-medium">{t("analytics.colRepo")}</th>
                      <th className="px-4 py-2.5 text-right font-medium">{t("analytics.colReviews")}</th>
                      <th className="px-4 py-2.5 text-right font-medium">{t("analytics.colFindings")}</th>
                      <th className="px-4 py-2.5 text-right font-medium">{t("analytics.colFpRate")}</th>
                      <th className="px-5 py-2.5 text-right font-medium">{t("analytics.colCost")}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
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
