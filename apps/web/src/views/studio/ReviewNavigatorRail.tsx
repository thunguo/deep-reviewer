"use client";

import { useMemo, useState } from "react";
import { Check, CheckCircle2, FileCode2 } from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import type { FilePatchSection } from "@/components/DiffReviewPanel";
import { useI18n } from "@/lib/i18n";
import type { ReviewFindingItem } from "@/lib/types";

interface ReviewNavigatorRailProps {
  findings: ReviewFindingItem[];
  selectedFindingIds: string[];
  sections: FilePatchSection[];
  activeFilePath: string | null;
  focusedFindingId: string | null;
  viewedFiles: Record<string, boolean>;
  scopeMode: "focused" | "all";
  onToggleScopeMode: () => void;
  onSelectFinding: (finding: ReviewFindingItem) => void;
  onSelectFile: (filePath: string) => void;
}

type FindingFilter = "all" | "p0" | "open";

function sevDotVariant(sev: string): "error" | "warning" | "accent" | "neutral" {
  if (sev === "P0") return "error";
  if (sev === "P1") return "warning";
  if (sev === "P2") return "accent";
  return "neutral";
}

export function ReviewNavigatorRail({
  findings,
  selectedFindingIds,
  sections,
  activeFilePath,
  focusedFindingId,
  viewedFiles,
  scopeMode,
  onToggleScopeMode,
  onSelectFinding,
  onSelectFile,
}: ReviewNavigatorRailProps) {
  const { t } = useI18n();
  const [findingFilter, setFindingFilter] = useState<FindingFilter>("all");

  const selectedSet = useMemo(
    () => new Set(selectedFindingIds),
    [selectedFindingIds]
  );

  const filteredFindings = useMemo(() => {
    if (findingFilter === "p0") {
      return findings.filter((f) => f.severity === "P0");
    }
    if (findingFilter === "open") {
      return findings.filter(
        (f) => !f.resolution_status || f.resolution_status === "OPEN"
      );
    }
    return findings;
  }, [findings, findingFilter]);

  const findingsByFile = useMemo(() => {
    const map = new Map<string, ReviewFindingItem[]>();
    for (const f of findings) {
      if (!f.file_path) continue;
      const arr = map.get(f.file_path) || [];
      arr.push(f);
      map.set(f.file_path, arr);
    }
    return map;
  }, [findings]);

  const viewedCount = useMemo(
    () => sections.filter((s) => Boolean(viewedFiles[s.filePath])).length,
    [sections, viewedFiles]
  );

  return (
    <div className="flex h-full min-h-0 flex-col bg-rail/30">
      {/* Top Half: Findings Jump List with Severity/Status Filter */}
      {findings.length > 0 && (
        <div className="flex max-h-[48%] min-h-0 flex-col border-b border-border/70">
          <div className="flex shrink-0 items-center justify-between gap-2 px-3 pt-2.5 pb-1.5">
            <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
              {t("v3.studio.navigatorFindings")}
            </span>
            <span className="font-mono-code text-[11px] tabular-nums text-muted-foreground">
              {filteredFindings.length}/{findings.length}
            </span>
          </div>

          <div className="flex shrink-0 items-center gap-1 px-2.5 pb-2">
            {(
              [
                { id: "all", label: t("v31.studio.filterAll") },
                { id: "p0", label: t("v31.studio.filterP0") },
                { id: "open", label: t("v31.studio.filterOpen") },
              ] as const
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setFindingFilter(opt.id)}
                className={`cursor-pointer rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors ${
                  findingFilter === opt.id
                    ? "bg-accent text-foreground"
                    : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-2.5">
            {filteredFindings.map((f) => {
              const isFocused = focusedFindingId === f.id;
              const isSelectedForPublish = selectedSet.has(f.id);
              const isResolved =
                f.resolution_status && f.resolution_status !== "OPEN";
              return (
                <button
                  key={f.id}
                  type="button"
                  data-finding-nav={f.id}
                  onClick={() => onSelectFinding(f)}
                  className={`flex w-full cursor-pointer items-start gap-2 rounded-lg px-2 py-1.5 text-left transition-colors ${
                    isFocused
                      ? "bg-accent text-foreground"
                      : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                  } ${isResolved ? "opacity-55" : ""}`}
                >
                  <span className="mt-1 shrink-0">
                    <StatusDot
                      variant={sevDotVariant(f.severity)}
                      label={f.severity}
                    />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-1.5">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <span className="shrink-0 font-mono-code text-[10.5px] font-semibold">
                          {f.severity}
                        </span>
                        <span className="truncate text-xs font-medium text-foreground">
                          {f.title}
                        </span>
                      </div>
                      {isSelectedForPublish && (
                        <Check
                          className="h-3 w-3 shrink-0 text-[var(--ai-accent)]"
                          aria-label="Selected for publish"
                        />
                      )}
                    </div>
                    {f.file_path && (
                      <div className="truncate font-mono-code text-[10.5px] tabular-nums text-muted-foreground">
                        {f.file_path.split("/").pop()}
                        {f.line_start ? `:L${f.line_start}` : ""}
                      </div>
                    )}
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Bottom Half: Changed Files Tree with Directory Context & Viewed Progress */}
      <div className="flex min-h-0 flex-1 flex-col">
        <div className="flex shrink-0 items-center justify-between gap-2 px-3 pt-2.5 pb-1.5">
          <div className="min-w-0">
            <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
              {t("v3.studio.navigatorFiles")} ({sections.length})
            </div>
            {sections.length > 0 && (
              <div className="mt-0.5 font-mono-code text-[10.5px] tabular-nums text-muted-foreground">
                {t("v31.studio.viewedProgress", {
                  viewed: viewedCount,
                  total: sections.length,
                })}
              </div>
            )}
          </div>
          {findingsByFile.size > 0 && (
            <button
              type="button"
              onClick={onToggleScopeMode}
              className="shrink-0 cursor-pointer text-[11px] font-medium text-[var(--ai-accent)] hover:underline"
            >
              {scopeMode === "focused"
                ? t("diff.scopeAll")
                : t("diff.scopeFocused")}
            </button>
          )}
        </div>

        <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-4">
          {sections.map((sec) => {
            const fList = findingsByFile.get(sec.filePath) || [];
            const hasP0 = fList.some((f) => f.severity === "P0");
            const isViewed = Boolean(viewedFiles[sec.filePath]);
            const isActive = activeFilePath === sec.filePath;
            const showDir = sec.dirPath && sec.dirPath !== "/";
            return (
              <button
                key={sec.filePath}
                type="button"
                title={sec.filePath}
                onClick={() => onSelectFile(sec.filePath)}
                className={`flex w-full cursor-pointer items-start justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition-colors ${
                  isActive
                    ? "bg-accent font-medium text-foreground"
                    : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                } ${isViewed ? "opacity-55" : ""}`}
              >
                <span className="flex min-w-0 items-start gap-1.5">
                  <FileCode2 className="mt-0.5 h-3.5 w-3.5 shrink-0 opacity-75" />
                  <span className="min-w-0">
                    <span className="block truncate font-mono-code text-[12px] text-foreground">
                      {sec.baseName}
                    </span>
                    {showDir && (
                      <span className="block truncate font-mono-code text-[10.5px] text-muted-foreground/80">
                        {sec.dirPath}
                      </span>
                    )}
                  </span>
                </span>
                <span className="mt-0.5 flex shrink-0 items-center gap-1.5 font-mono-code text-[10.5px] tabular-nums">
                  {fList.length > 0 && (
                    <Badge
                      variant={hasP0 ? "error" : "warning"}
                      label={String(fList.length)}
                    />
                  )}
                  {isViewed && (
                    <CheckCircle2 className="h-3 w-3 text-[var(--tone-emerald)]" />
                  )}
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
