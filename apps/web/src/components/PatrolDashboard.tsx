"use client";

import { useState } from "react";
import { ArrowRight, CheckCircle2, Clock, RefreshCw, ShieldCheck, XCircle } from "lucide-react";
import { useI18n, type I18nKey } from "@/lib/i18n";
import type { PatrolReportItem, RepositoryItem } from "@/lib/types";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SpringTabs } from "@/components/ui/spotlight";

interface PatrolDashboardProps {
  reports: PatrolReportItem[];
  repositories: RepositoryItem[];
  busyAction: string | null;
  onRunPatrol: (repoId: string) => void;
  onOpenPrByNumber: (prNumber: number) => void;
}

type RiskFilter = "ALL" | "RISK" | "CONFLICT" | "CI" | "RELEASE_NOTE";

const FLAG_META: Record<string, { key?: I18nKey; raw?: string; tone: "scarlet" | "amber" }> = {
  MERGE_CONFLICT: { key: "patrol.filterConflict", tone: "scarlet" },
  CI_FAILING: { key: "patrol.filterCi", tone: "scarlet" },
  MISSING_RELEASE_NOTE: { key: "patrol.filterReleaseNote", tone: "amber" },
  WIP_BLOCKED: { raw: "WIP", tone: "amber" },
};

export function PatrolDashboard({
  reports,
  repositories,
  busyAction,
  onRunPatrol,
  onOpenPrByNumber,
}: PatrolDashboardProps) {
  const { t } = useI18n();
  const [riskFilter, setRiskFilter] = useState<RiskFilter>("ALL");
  const latestReport = reports[0] || null;
  const primaryRepo = repositories[0] || null;

  const items = (latestReport?.items || []).filter((it) => {
    if (riskFilter === "ALL") return true;
    if (riskFilter === "RISK") return it.risk_flags.length > 0;
    if (riskFilter === "CONFLICT") return it.has_conflict;
    if (riskFilter === "CI")
      return ["failure", "failing", "failed", "error"].includes(
        (it.ci_status || "").toLowerCase()
      );
    return it.missing_release_note;
  });

  return (
    <div className="mx-auto max-w-[1160px] space-y-6 px-7 py-7">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <h1 className="text-xl font-semibold tracking-[-0.02em] text-foreground">
            {t("patrol.title")}
          </h1>
          {latestReport && (
            <span className="font-mono-code text-xs text-muted-foreground">
              {latestReport.repository_full_name} · {latestReport.patrol_date}
            </span>
          )}
        </div>

        {primaryRepo && (
          <Button
            type="button"
            variant="default"
            size="default"
            onClick={() => onRunPatrol(primaryRepo.id)}
            disabled={busyAction === `patrol-${primaryRepo.id}`}
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${
                busyAction === `patrol-${primaryRepo.id}` ? "animate-spin" : ""
              }`}
            />
            <span>{t("patrol.runNow")}</span>
          </Button>
        )}
      </div>

      {latestReport && (
        <SpringTabs<RiskFilter>
          layoutId="patrol-risk-filter"
          value={riskFilter}
          onChange={setRiskFilter}
          options={[
            { id: "ALL", label: t("patrol.filterAll"), count: latestReport.total_open_prs },
            {
              id: "RISK",
              label: t("patrol.filterRisk"),
              count: latestReport.items.filter((i) => i.risk_flags.length > 0).length,
            },
            {
              id: "CONFLICT",
              label: t("patrol.filterConflict"),
              count: latestReport.conflicted_prs_count,
            },
            {
              id: "CI",
              label: t("patrol.filterCi"),
              count: latestReport.ci_failing_prs_count,
            },
            {
              id: "RELEASE_NOTE",
              label: t("patrol.filterReleaseNote"),
              count: latestReport.missing_release_note_count,
            },
          ]}
        />
      )}

      {!latestReport ? (
        <div className="surface-card flex flex-col items-center justify-center rounded-xl px-6 py-16 text-center">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-border bg-card text-muted-foreground">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <h2 className="mt-4 text-base font-semibold text-foreground">
            {t("empty.patrolTitle")}
          </h2>
          <p className="mt-1.5 max-w-md text-sm text-muted-foreground">
            {t("empty.patrolDesc")}
          </p>
          {primaryRepo && (
            <Button
              type="button"
              size="sm"
              className="mt-5"
              onClick={() => onRunPatrol(primaryRepo.id)}
              disabled={busyAction === `patrol-${primaryRepo.id}`}
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${
                  busyAction === `patrol-${primaryRepo.id}` ? "animate-spin" : ""
                }`}
              />
              <span>{t("empty.patrolCta")}</span>
            </Button>
          )}
        </div>
      ) : (
        <section className="surface-card overflow-hidden rounded-xl">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-border bg-rail/60 text-xs font-medium text-muted-foreground">
                  <th className="w-24 px-5 py-3">PR</th>
                  <th className="px-4 py-3">{t("patrol.colTitle")}</th>
                  <th className="w-36 px-4 py-3">{t("patrol.colAuthor")}</th>
                  <th className="w-24 px-4 py-3">CI</th>
                  <th className="px-4 py-3">{t("patrol.colStatus")}</th>
                  <th className="w-28 px-5 py-3 text-right">{t("patrol.colAction")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {items.length === 0 ? (
                  <tr>
                    <td
                      colSpan={6}
                      className="px-5 py-12 text-center text-sm text-muted-foreground"
                    >
                      {t("patrol.noMatches")}
                    </td>
                  </tr>
                ) : (
                  items.map((item) => {
                    const ciLower = (item.ci_status || "").toLowerCase();
                    return (
                      <tr
                        key={item.pr_number}
                        onClick={() => onOpenPrByNumber(item.pr_number)}
                        className="transition-colors hover:bg-accent/35 cursor-pointer"
                      >
                        <td className="px-5 py-3.5 font-mono-code font-medium text-foreground">
                          #{item.pr_number}
                        </td>
                        <td className="px-4 py-3.5 font-medium text-foreground">
                          {item.title}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3.5 font-mono-code text-[13px] text-muted-foreground">
                          @{item.author}
                        </td>
                        <td className="px-4 py-3.5">
                          {["passing", "success", "passed"].includes(ciLower) ? (
                            <CheckCircle2 className="h-4 w-4 text-[var(--tone-emerald-fg)]" />
                          ) : ["failing", "failure", "failed"].includes(ciLower) ? (
                            <XCircle className="h-4 w-4 text-[var(--tone-rose-fg)]" />
                          ) : (
                            <Clock className="h-4 w-4 text-[var(--tone-amber-fg)]" />
                          )}
                        </td>
                        <td className="px-4 py-3.5">
                          <div className="flex flex-wrap gap-1.5">
                            {item.risk_flags.length === 0 ? (
                              <QuietBadge tone="emerald" dot>
                                {t("patrol.healthy")}
                              </QuietBadge>
                            ) : (
                              item.risk_flags.map((flag) => {
                                const fm = FLAG_META[flag];
                                return (
                                  <QuietBadge key={flag} tone={fm?.tone || "amber"}>
                                    {fm?.key ? t(fm.key) : fm?.raw || flag}
                                  </QuietBadge>
                                );
                              })
                            )}
                          </div>
                        </td>
                        <td
                          className="px-5 py-3.5 text-right"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <Button
                            type="button"
                            variant="ghost"
                            size="xs"
                            onClick={() => onOpenPrByNumber(item.pr_number)}
                          >
                            <span>{t("common.view")}</span>
                            <ArrowRight className="h-3.5 w-3.5" />
                          </Button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
