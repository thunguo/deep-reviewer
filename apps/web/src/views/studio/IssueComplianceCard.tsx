"use client";

import { useMemo, useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  ListChecks,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { useI18n } from "@/lib/i18n";
import type { IssueComplianceItem } from "@/lib/types";

interface IssueComplianceCardProps {
  items: IssueComplianceItem[];
  onJumpToFile?: (filePath: string) => void;
}

export function IssueComplianceCard({
  items,
  onJumpToFile,
}: IssueComplianceCardProps) {
  const { t } = useI18n();
  const [expanded, setExpanded] = useState(true);

  const stats = useMemo(() => {
    let met = 0;
    let partial = 0;
    let missing = 0;
    for (const it of items) {
      if (it.status === "MET") met += 1;
      else if (it.status === "PARTIAL") partial += 1;
      else missing += 1;
    }
    return { met, partial, missing };
  }, [items]);

  if (!items.length) return null;

  const badgeForStatus = (status: IssueComplianceItem["status"]) => {
    if (status === "MET") {
      return <Badge variant="success" label={t("v5.studio.issueMet")} />;
    }
    if (status === "PARTIAL") {
      return <Badge variant="warning" label={t("v5.studio.issuePartial")} />;
    }
    return <Badge variant="error" label={t("v5.studio.issueMissing")} />;
  };

  return (
    <div
      data-issue-compliance-card="true"
      className="border-b border-border/80 bg-rail/20 px-6 py-3"
    >
      <div className="mx-auto max-w-[1060px]">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="flex w-full cursor-pointer flex-wrap items-center justify-between gap-2 text-left text-xs"
        >
          <span className="flex min-w-0 items-center gap-2">
            {expanded ? (
              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            )}
            <ListChecks className="h-3.5 w-3.5 shrink-0 text-[var(--ai-accent)]" />
            <span className="shrink-0 whitespace-nowrap font-semibold text-foreground">
              {t("v5.studio.issueComplianceTitle")}
            </span>
            <span className="text-muted-foreground">·</span>
            <span className="tabular-nums text-muted-foreground">
              {t("v5.studio.issueCounts", {
                met: stats.met,
                partial: stats.partial,
                missing: stats.missing,
              })}
            </span>
          </span>
          {stats.missing === 0 && (
            <span className="inline-flex items-center gap-1 font-medium text-[var(--tone-emerald-fg)]">
              <CheckCircle2 className="h-3.5 w-3.5" />
            </span>
          )}
        </button>

        {expanded && (
          <div className="mt-2.5 divide-y divide-border/60 rounded-xl border border-border/80 bg-card">
            {items.map((item, idx) => (
              <div
                key={`${item.issue_number}-${idx}`}
                className="flex flex-wrap items-start justify-between gap-3 px-3.5 py-2.5 text-xs"
              >
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {badgeForStatus(item.status)}
                    {item.issue_url ? (
                      <a
                        href={item.issue_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 font-mono-code text-[11px] text-[var(--ai-accent)] hover:underline"
                      >
                        <span>#{item.issue_number}</span>
                        <ExternalLink className="h-2.5 w-2.5" />
                      </a>
                    ) : (
                      <span className="font-mono-code text-[11px] text-muted-foreground">
                        #{item.issue_number}
                      </span>
                    )}
                    <span className="font-medium text-foreground">
                      {item.criterion}
                    </span>
                  </div>
                  {item.evidence && (
                    <p className="text-[12px] leading-snug text-muted-foreground">
                      {item.evidence}
                    </p>
                  )}
                </div>
                {item.related_files &&
                  item.related_files.length > 0 &&
                  onJumpToFile && (
                    <div className="flex shrink-0 flex-wrap items-center gap-1">
                      {item.related_files.slice(0, 2).map((fp) => (
                        <button
                          key={fp}
                          type="button"
                          onClick={() => onJumpToFile(fp)}
                          className="cursor-pointer rounded border border-border/80 bg-secondary/40 px-1.5 py-0.5 font-mono-code text-[10.5px] text-muted-foreground hover:text-foreground"
                        >
                          {fp.split("/").pop() || fp}
                        </button>
                      ))}
                    </div>
                  )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
