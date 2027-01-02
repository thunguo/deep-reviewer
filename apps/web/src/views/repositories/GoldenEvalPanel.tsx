"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Database,
  Gauge,
  Pin,
  PinOff,
  Play,
  Sparkles,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Text } from "@astryxdesign/core/Text";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useNotify } from "@/lib/notify";
import type { GoldenEvalCaseItem, GoldenEvalRunItem } from "@/lib/types";

interface GoldenEvalPanelProps {
  repoId: string | null;
}

function formatDelta(val?: number | null): string | null {
  if (typeof val !== "number" || Number.isNaN(val)) return null;
  const pct = (val * 100).toFixed(1);
  return val >= 0 ? `+${pct}%` : `${pct}%`;
}

export function GoldenEvalPanel({ repoId }: GoldenEvalPanelProps) {
  const { t } = useI18n();
  const notify = useNotify();
  const [cases, setCases] = useState<GoldenEvalCaseItem[]>([]);
  const [runs, setRuns] = useState<GoldenEvalRunItem[]>([]);
  const [curating, setCurating] = useState(false);
  const [runningMode, setRunningMode] = useState<string | null>(null);
  const [pinBusyId, setPinBusyId] = useState<string | null>(null);

  const loadEval = useCallback(async () => {
    if (!repoId || repoId === "__all__") {
      setCases([]);
      setRuns([]);
      return;
    }
    try {
      const [cRes, rRes] = await Promise.all([
        api.listGoldenEvalCases(repoId),
        api.listGoldenEvalRuns(repoId),
      ]);
      setCases(cRes.cases || []);
      setRuns(rRes.runs || []);
    } catch {
      setCases([]);
      setRuns([]);
    }
  }, [repoId]);

  useEffect(() => {
    void loadEval();
  }, [loadEval]);

  if (!repoId || repoId === "__all__") {
    return (
      <div
        data-golden-eval-panel="true"
        className="rounded-xl border border-border bg-card p-5"
      >
        <div className="flex items-center gap-2">
          <Gauge className="h-4 w-4 text-[var(--ai-accent)]" />
          <Text type="label" weight="semibold">
            {t("v5.eval.title")}
          </Text>
        </div>
        <p className="mt-1.5 text-xs text-muted-foreground">
          {t("v5.eval.selectRepoHint")}
        </p>
      </div>
    );
  }

  const latestRun = runs[0] || null;

  const handleCurate = async () => {
    setCurating(true);
    try {
      const res = await api.curateGoldenEvalCases(repoId);
      setCases(res.cases || []);
      notify.success(t("v5.eval.curatedToast", { count: res.curated_count }));
    } catch (err) {
      notify.error(err instanceof Error ? err.message : "Curate failed");
    } finally {
      setCurating(false);
    }
  };

  const handleRunEval = async (mode: "policy_zero_cost" | "llm_replay") => {
    setRunningMode(mode);
    try {
      const res = await api.runGoldenEval(repoId, {
        mode,
        candidate_label:
          mode === "policy_zero_cost"
            ? "Current $0 Policy"
            : "LLM Replay (Balanced)",
        max_budget_usd: 0.5,
        max_cases: 5,
      });
      setRuns((prev) => [res.run, ...prev]);
      notify.success(
        t("v5.eval.runCompleteToast", {
          f1: (res.run.f1_score * 100).toFixed(1),
          count: res.run.case_count,
        })
      );
    } catch (err) {
      notify.error(err instanceof Error ? err.message : "Eval run failed");
    } finally {
      setRunningMode(null);
    }
  };

  const handleTogglePin = async (c: GoldenEvalCaseItem) => {
    setPinBusyId(c.id);
    try {
      const res = await api.updateGoldenEvalCase(repoId, c.id, !c.is_pinned);
      setCases((prev) => prev.map((x) => (x.id === c.id ? res.case : x)));
    } finally {
      setPinBusyId(null);
    }
  };

  return (
    <div
      data-golden-eval-panel="true"
      className="space-y-4 rounded-xl border border-border bg-card p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex items-center gap-2">
            <Gauge className="h-4 w-4 text-[var(--ai-accent)]" />
            <Text type="label" weight="semibold">
              {t("v5.eval.title")}
            </Text>
          </div>
          <p className="text-xs leading-relaxed text-muted-foreground">
            {t("v5.eval.subtitle")}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="ghost"
            label={t("v5.eval.curateBtn")}
            icon={<Database className="h-3.5 w-3.5" />}
            isLoading={curating}
            onClick={() => void handleCurate()}
          />
          <Button
            size="sm"
            variant="primary"
            label={t("v5.eval.runPolicyBtn")}
            icon={<Play className="h-3.5 w-3.5" />}
            isLoading={runningMode === "policy_zero_cost"}
            isDisabled={Boolean(runningMode)}
            onClick={() => void handleRunEval("policy_zero_cost")}
          />
          <Button
            size="sm"
            variant="secondary"
            label={t("v5.eval.runLlmBtn")}
            icon={<Sparkles className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
            isLoading={runningMode === "llm_replay"}
            isDisabled={Boolean(runningMode)}
            onClick={() => void handleRunEval("llm_replay")}
          />
        </div>
      </div>

      {/* KPI Delta Strip */}
      {latestRun && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {[
            {
              label: t("v5.eval.precision"),
              value: `${(latestRun.precision * 100).toFixed(1)}%`,
              delta: formatDelta(latestRun.delta_precision),
              rawDelta: latestRun.delta_precision,
            },
            {
              label: t("v5.eval.recall"),
              value: `${(latestRun.recall * 100).toFixed(1)}%`,
              delta: formatDelta(latestRun.delta_recall),
              rawDelta: latestRun.delta_recall,
            },
            {
              label: t("v5.eval.f1"),
              value: `${(latestRun.f1_score * 100).toFixed(1)}%`,
              delta: formatDelta(latestRun.delta_f1),
              rawDelta: latestRun.delta_f1,
            },
            {
              label: t("v5.eval.casesCount"),
              value: `${latestRun.case_count}`,
              delta: `$${latestRun.estimated_cost_usd.toFixed(3)}`,
              rawDelta: null,
            },
          ].map((kpi) => (
            <div
              key={kpi.label}
              className="rounded-lg border border-border/80 bg-background px-3.5 py-2.5"
            >
              <div className="text-[11px] text-muted-foreground">{kpi.label}</div>
              <div className="mt-1 flex items-baseline gap-2">
                <span className="font-mono-code text-lg font-semibold tabular-nums text-foreground">
                  {kpi.value}
                </span>
                {kpi.delta && (
                  <span
                    className={`font-mono-code text-[11px] font-medium tabular-nums ${
                      typeof kpi.rawDelta === "number"
                        ? kpi.rawDelta >= 0
                          ? "text-[var(--tone-emerald-fg)]"
                          : "text-[var(--tone-rose-fg)]"
                        : "text-muted-foreground"
                    }`}
                  >
                    {kpi.delta}
                  </span>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Golden Cases List */}
      {cases.length === 0 ? (
        <EmptyState title={t("v5.eval.empty")} />
      ) : (
        <div className="divide-y divide-border/70 rounded-lg border border-border/80 bg-background">
          {cases.slice(0, 8).map((c) => (
            <div
              key={c.id}
              className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-xs"
            >
              <div className="flex min-w-0 flex-1 items-center gap-2">
                <span className="font-mono-code text-muted-foreground">
                  #{c.pr_number}
                </span>
                <span className="truncate font-medium text-foreground">
                  {c.pr_title}
                </span>
                {c.is_pinned && (
                  <Badge variant="info" label={t("v5.eval.pinnedBadge")} />
                )}
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <span className="font-mono-code text-[11px] tabular-nums text-muted-foreground">
                  TP:{c.expected_tp_count} · FP:{c.expected_fp_count}
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  label={c.is_pinned ? t("v5.eval.unpinBtn") : t("v5.eval.pinBtn")}
                  icon={
                    c.is_pinned ? (
                      <PinOff className="h-3 w-3" />
                    ) : (
                      <Pin className="h-3 w-3" />
                    )
                  }
                  isLoading={pinBusyId === c.id}
                  onClick={() => void handleTogglePin(c)}
                />
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
