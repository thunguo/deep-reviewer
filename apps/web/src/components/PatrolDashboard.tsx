"use client";

import { useState } from "react";
import { ArrowRight, CheckCircle2, Clock, RefreshCw, ShieldCheck, XCircle } from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { useI18n, type I18nKey } from "@/lib/i18n";
import type { PatrolReportItem, RepositoryItem } from "@/lib/types";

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
          <Heading level={2} weight="semibold">
            {t("patrol.title")}
          </Heading>
          {latestReport && (
            <span className="font-mono-code text-xs text-muted-foreground">
              {latestReport.repository_full_name} · {latestReport.patrol_date}
            </span>
          )}
        </div>

        {primaryRepo && (
          <Button
            size="sm"
            variant="primary"
            label={t("patrol.runNow")}
            icon={
              <RefreshCw
                className={`h-3.5 w-3.5 ${
                  busyAction === `patrol-${primaryRepo.id}` ? "animate-spin" : ""
                }`}
              />
            }
            isLoading={busyAction === `patrol-${primaryRepo.id}`}
            onClick={() => onRunPatrol(primaryRepo.id)}
          />
        )}
      </div>

      {latestReport && (
        <TabList
          value={riskFilter}
          onChange={(val) => setRiskFilter(val as RiskFilter)}
          size="sm"
          hasDivider
          edge="bleed"
        >
          <Tab
            value="ALL"
            label={t("patrol.filterAll")}
            endContent={<Badge variant="neutral" label={String(latestReport.total_open_prs)} />}
          />
          <Tab
            value="RISK"
            label={t("patrol.filterRisk")}
            endContent={
              <Badge
                variant="warning"
                label={String(latestReport.items.filter((i) => i.risk_flags.length > 0).length)}
              />
            }
          />
          <Tab
            value="CONFLICT"
            label={t("patrol.filterConflict")}
            endContent={
              <Badge variant="error" label={String(latestReport.conflicted_prs_count)} />
            }
          />
          <Tab
            value="CI"
            label={t("patrol.filterCi")}
            endContent={
              <Badge variant="error" label={String(latestReport.ci_failing_prs_count)} />
            }
          />
          <Tab
            value="RELEASE_NOTE"
            label={t("patrol.filterReleaseNote")}
            endContent={
              <Badge variant="neutral" label={String(latestReport.missing_release_note_count)} />
            }
          />
        </TabList>
      )}

      {!latestReport ? (
        <div className="rounded-xl bg-card py-12 ring-1 ring-border/60">
          <EmptyState
            title={t("empty.patrolTitle")}
            description={t("empty.patrolDesc")}
            icon={<ShieldCheck className="h-6 w-6" />}
            actions={
              primaryRepo ? (
                <Button
                  size="sm"
                  variant="primary"
                  label={t("empty.patrolCta")}
                  icon={
                    <RefreshCw
                      className={`h-3.5 w-3.5 ${
                        busyAction === `patrol-${primaryRepo.id}` ? "animate-spin" : ""
                      }`}
                    />
                  }
                  isLoading={busyAction === `patrol-${primaryRepo.id}`}
                  onClick={() => onRunPatrol(primaryRepo.id)}
                />
              ) : undefined
            }
          />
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
                              <Badge variant="success" label={t("patrol.healthy")} />
                            ) : (
                              item.risk_flags.map((flag) => {
                                const fm = FLAG_META[flag];
                                return (
                                  <Badge
                                    key={flag}
                                    variant={fm?.tone === "scarlet" ? "error" : "warning"}
                                    label={fm?.key ? t(fm.key) : fm?.raw || flag}
                                  />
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
                            size="sm"
                            variant="ghost"
                            label={t("common.view")}
                            endContent={<ArrowRight className="h-3.5 w-3.5" />}
                            onClick={() => onOpenPrByNumber(item.pr_number)}
                          />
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
