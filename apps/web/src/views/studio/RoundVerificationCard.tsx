"use client";

import { useMemo, useState } from "react";
import {
  Check,
  CheckCheck,
  ChevronDown,
  ChevronRight,
  FileCode2,
  GitCompareArrows,
  MessageSquareOff,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { useI18n } from "@/lib/i18n";
import type { PriorFindingVerificationItem } from "@/lib/types";

interface RoundVerificationCardProps {
  previousHeadSha?: string | null;
  currentHeadSha?: string | null;
  verifications: PriorFindingVerificationItem[];
  isAccepting: boolean;
  onAcceptFindings: (findingIds: string[]) => Promise<void>;
  onResolveThread?: (threadId: string, resolved: boolean) => Promise<void>;
  onJumpToFile: (filePath: string) => void;
}

export function RoundVerificationCard({
  previousHeadSha,
  currentHeadSha,
  verifications,
  isAccepting,
  onAcceptFindings,
  onResolveThread,
  onJumpToFile,
}: RoundVerificationCardProps) {
  const { t } = useI18n();
  const [expanded, setExpanded] = useState(true);
  const [resolvingThreadId, setResolvingThreadId] = useState<string | null>(null);

  const stats = useMemo(() => {
    let fixed = 0;
    let partial = 0;
    let stillOpen = 0;
    const acceptableIds: string[] = [];
    for (const v of verifications) {
      if (v.status === "VERIFIED_FIXED" || v.status === "OUTDATED_REMOVED") {
        fixed += 1;
        if ((v.prior_resolution_status || "OPEN").toUpperCase() === "OPEN") {
          acceptableIds.push(v.prior_finding_id);
        }
      } else if (v.status === "PARTIALLY_ADDRESSED") {
        partial += 1;
      } else {
        stillOpen += 1;
      }
    }
    return { fixed, partial, stillOpen, acceptableIds };
  }, [verifications]);

  if (verifications.length === 0) return null;

  const statusBadge = (status: PriorFindingVerificationItem["status"]) => {
    if (status === "VERIFIED_FIXED") {
      return <Badge variant="success" label={t("v4.round.statusFixed")} />;
    }
    if (status === "PARTIALLY_ADDRESSED") {
      return <Badge variant="warning" label={t("v4.round.statusPartial")} />;
    }
    if (status === "OUTDATED_REMOVED") {
      return <Badge variant="neutral" label={t("v4.round.statusRemoved")} />;
    }
    return <Badge variant="error" label={t("v4.round.statusStillOpen")} />;
  };

  return (
    <div
      data-round-verification-card="true"
      className="border-b border-border/80 bg-rail/25 px-6 py-3"
    >
      <div className="mx-auto max-w-[1060px]">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="flex min-w-0 cursor-pointer items-center gap-2 text-left text-xs"
          >
            {expanded ? (
              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            )}
            <GitCompareArrows className="h-3.5 w-3.5 shrink-0 text-[var(--ai-accent)]" />
            <span className="shrink-0 whitespace-nowrap font-semibold text-foreground">
              {t("v4.round.matrixTitle")}
            </span>
            {previousHeadSha && currentHeadSha && (
              <span className="hidden font-mono-code text-[11px] text-muted-foreground sm:inline">
                {previousHeadSha.slice(0, 7)}..{currentHeadSha.slice(0, 7)}
              </span>
            )}
            <span className="text-muted-foreground">·</span>
            <span className="tabular-nums text-muted-foreground">
              {t("v4.round.summaryCounts", {
                fixed: stats.fixed,
                partial: stats.partial,
                open: stats.stillOpen,
              })}
            </span>
          </button>

          {stats.acceptableIds.length > 0 && (
            <Button
              size="sm"
              variant="secondary"
              label={t("v4.round.acceptAllFixed", {
                count: stats.acceptableIds.length,
              })}
              icon={<CheckCheck className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />}
              isLoading={isAccepting}
              onClick={() => void onAcceptFindings(stats.acceptableIds)}
            />
          )}
        </div>

        {expanded && (
          <div className="mt-2.5 divide-y divide-border/60 rounded-xl border border-border/80 bg-card">
            {verifications.map((item) => {
              const isAddressed =
                (item.prior_resolution_status || "OPEN").toUpperCase() ===
                "ADDRESSED";
              const targetFile = item.current_file_path || item.file_path;
              const targetLine = item.current_line_start || item.line_start;
              const canAcceptSingle =
                !isAddressed &&
                (item.status === "VERIFIED_FIXED" ||
                  item.status === "OUTDATED_REMOVED");

              return (
                <div
                  key={item.prior_finding_id}
                  className="flex flex-wrap items-start justify-between gap-3 px-3.5 py-2.5 text-xs"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {statusBadge(item.status)}
                      <Badge variant="neutral" label={item.severity} />
                      <span className="font-medium text-foreground">
                        {item.title}
                      </span>
                      {targetFile && (
                        <button
                          type="button"
                          onClick={() => onJumpToFile(targetFile)}
                          className="inline-flex cursor-pointer items-center gap-1 font-mono-code text-[11px] text-[var(--ai-accent)] hover:underline"
                        >
                          <FileCode2 className="h-3 w-3" />
                          <span>
                            {targetFile}
                            {targetLine ? `:L${targetLine}` : ""}
                          </span>
                        </button>
                      )}
                      {isAddressed && (
                        <Badge
                          variant="success"
                          label={t("v4.round.addressedBadge")}
                        />
                      )}
                    </div>
                    {item.evidence_summary && (
                      <p className="text-[12px] leading-snug text-muted-foreground">
                        {item.evidence_summary}
                      </p>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    {canAcceptSingle && (
                      <Button
                        size="sm"
                        variant="ghost"
                        label={t("v4.round.markAddressed")}
                        icon={
                          <Check className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                        }
                        isDisabled={isAccepting}
                        onClick={() =>
                          void onAcceptFindings([item.prior_finding_id])
                        }
                      />
                    )}
                    {item.matched_thread_id &&
                      onResolveThread &&
                      (item.matched_thread_resolved ? (
                        <Badge
                          variant="neutral"
                          label={t("v4.round.threadResolved")}
                        />
                      ) : (
                        <Button
                          size="sm"
                          variant="ghost"
                          label={t("v4.round.resolveThread")}
                          icon={<MessageSquareOff className="h-3.5 w-3.5" />}
                          isLoading={resolvingThreadId === item.matched_thread_id}
                          onClick={async () => {
                            if (!item.matched_thread_id) return;
                            setResolvingThreadId(item.matched_thread_id);
                            try {
                              await onResolveThread(item.matched_thread_id, true);
                            } finally {
                              setResolvingThreadId(null);
                            }
                          }}
                        />
                      ))}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
