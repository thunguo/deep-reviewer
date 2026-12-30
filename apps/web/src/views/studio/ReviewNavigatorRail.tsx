"use client";

import { CheckCircle2, FileCode2 } from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import type { FilePatchSection } from "@/components/DiffReviewPanel";
import { useI18n } from "@/lib/i18n";
import type { ReviewFindingItem } from "@/lib/types";

interface ReviewNavigatorRailProps {
  findings: ReviewFindingItem[];
  sections: FilePatchSection[];
  activeFilePath: string | null;
  focusedFindingId: string | null;
  viewedFiles: Record<string, boolean>;
  scopeMode: "focused" | "all";
  onToggleScopeMode: () => void;
  onSelectFinding: (finding: ReviewFindingItem) => void;
  onSelectFile: (filePath: string) => void;
}

function sevDotVariant(sev: string): "error" | "warning" | "accent" | "neutral" {
  if (sev === "P0") return "error";
  if (sev === "P1") return "warning";
  if (sev === "P2") return "accent";
  return "neutral";
}

export function ReviewNavigatorRail({
  findings,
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

  const findingsByFile = new Map<string, ReviewFindingItem[]>();
  for (const f of findings) {
    if (!f.file_path) continue;
    const arr = findingsByFile.get(f.file_path) || [];
    arr.push(f);
    findingsByFile.set(f.file_path, arr);
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-rail/30">
      {/* Top Half: Findings Jump List */}
      {findings.length > 0 && (
        <div className="flex max-h-[46%] min-h-0 flex-col border-b border-border/70">
          <div className="flex shrink-0 items-center justify-between px-3.5 py-2.5 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
            <span>{t("v3.studio.navigatorFindings")}</span>
            <span className="font-mono-code tabular-nums">{findings.length}</span>
          </div>
          <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-2.5">
            {findings.map((f) => {
              const isFocused = focusedFindingId === f.id;
              const isResolved =
                f.resolution_status && f.resolution_status !== "OPEN";
              return (
                <button
                  key={f.id}
                  type="button"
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
                    <div className="flex items-center gap-1.5">
                      <span className="shrink-0 font-mono-code text-[10.5px] font-semibold">
                        {f.severity}
                      </span>
                      <span className="truncate text-xs font-medium text-foreground">
                        {f.title}
                      </span>
                    </div>
                    {f.file_path && (
                      <div className="truncate font-mono-code text-[10.5px] text-muted-foreground">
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

      {/* Bottom Half: Changed Files Tree */}
      <div className="flex min-h-0 flex-1 flex-col">
        <div className="flex shrink-0 items-center justify-between gap-2 px-3.5 py-2.5 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
          <span>
            {t("v3.studio.navigatorFiles")} ({sections.length})
          </span>
          {findingsByFile.size > 0 && (
            <button
              type="button"
              onClick={onToggleScopeMode}
              className="cursor-pointer normal-case tracking-normal text-[11px] font-medium text-[var(--ai-accent)] hover:underline"
            >
              {scopeMode === "focused" ? t("diff.scopeAll") : t("diff.scopeFocused")}
            </button>
          )}
        </div>

        <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-4">
          {sections.map((sec) => {
            const fList = findingsByFile.get(sec.filePath) || [];
            const hasP0 = fList.some((f) => f.severity === "P0");
            const isViewed = Boolean(viewedFiles[sec.filePath]);
            const isActive = activeFilePath === sec.filePath;
            return (
              <button
                key={sec.filePath}
                type="button"
                title={sec.filePath}
                onClick={() => onSelectFile(sec.filePath)}
                className={`flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition-colors ${
                  isActive
                    ? "bg-accent font-medium text-foreground"
                    : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                } ${isViewed ? "opacity-55" : ""}`}
              >
                <span className="flex min-w-0 items-center gap-1.5">
                  <FileCode2 className="h-3.5 w-3.5 shrink-0 opacity-75" />
                  <span className="truncate font-mono-code text-[12px]">
                    {sec.baseName}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-1.5 font-mono-code text-[10.5px] tabular-nums">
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
