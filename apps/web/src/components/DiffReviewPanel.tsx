"use client";

import { useEffect, useMemo, useState } from "react";
import { DiffModeEnum, DiffView } from "@git-diff-view/react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Columns2,
  Eye,
  FileCode2,
  Flag,
  FolderTree,
  KeyRound,
  Maximize2,
  MessageSquarePlus,
  MessageSquareReply,
  Minimize2,
  Pencil,
  RotateCcw,
  Rows3,
  Save,
  Send,
  X,
} from "lucide-react";
import type { FindingResolutionStatus, ReviewFindingItem } from "@/lib/types";
import { getResolutionMeta, severityTone } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { FloatingSelectionDock } from "@/components/beautifului/primitives";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Checkbox, Tooltip } from "@/components/ui/primitives";
import {
  InlineCodeTitle,
  MorphCopyButton,
  RichMarkdown,
} from "@/components/ui/rich-markdown";
import { SpringTabs } from "@/components/ui/spotlight";

export interface FilePatchSection {
  filePath: string;
  dirPath: string;
  baseName: string;
  lang: string;
  hunks: string[];
  additions: number;
  deletions: number;
  isNewFile: boolean;
  isDeletedFile: boolean;
}

export function splitMultiFileDiff(rawDiff: string): FilePatchSection[] {
  if (!rawDiff || !rawDiff.trim()) return [];
  const sections: FilePatchSection[] = [];
  const chunks = rawDiff.split(/^diff --git /m).filter((c) => c.trim().length > 0);
  for (const chunk of chunks) {
    const fullChunk = `diff --git ${chunk}`;
    const lines = fullChunk.split("\n");
    const headerMatch = lines[0]?.match(/^diff --git a\/(.+?) b\/(.+)$/);
    const filePath = headerMatch ? headerMatch[2] : "unknown";
    const parts = filePath.split("/");
    const baseName = parts[parts.length - 1] || filePath;
    const dirPath = parts.length > 1 ? parts.slice(0, -1).join("/") : "/";
    const ext = baseName.split(".").pop()?.toLowerCase() || "";
    const langMap: Record<string, string> = {
      go: "go",
      py: "python",
      ts: "typescript",
      tsx: "tsx",
      js: "javascript",
      yaml: "yaml",
      yml: "yaml",
      md: "markdown",
      sql: "sql",
      sh: "bash",
    };
    const firstHunkIdx = lines.findIndex((l) => l.startsWith("@@"));
    const headerLines = firstHunkIdx >= 0 ? lines.slice(0, firstHunkIdx) : lines;
    const isNewFile = headerLines.some(
      (l) => l.startsWith("new file mode ") || l.trim() === "--- /dev/null"
    );
    const isDeletedFile = headerLines.some(
      (l) => l.startsWith("deleted file mode ") || l.trim() === "+++ /dev/null"
    );
    if (firstHunkIdx >= 0) {
      let additions = 0;
      let deletions = 0;
      for (let i = firstHunkIdx + 1; i < lines.length; i++) {
        const line = lines[i];
        if (line.startsWith("+") && !line.startsWith("+++")) additions++;
        else if (line.startsWith("-") && !line.startsWith("---")) deletions++;
      }
      sections.push({
        filePath,
        dirPath,
        baseName,
        lang: langMap[ext] || "text",
        hunks: [fullChunk.trimEnd() + "\n"],
        additions,
        deletions,
        isNewFile,
        isDeletedFile,
      });
    }
  }
  return sections;
}

interface ParsedDiffRow {
  raw: string;
  oldLine: number | null;
  newLine: number | null;
}

function parseChunkRows(fullChunk: string): {
  header: string[];
  hunks: ParsedDiffRow[][];
  rightLines: number[];
  leftLines: number[];
} {
  const lines = fullChunk.split("\n");
  const firstHunkIdx = lines.findIndex((l) => l.startsWith("@@"));
  if (firstHunkIdx < 0) {
    return { header: lines, hunks: [], rightLines: [], leftLines: [] };
  }
  const header = lines.slice(0, firstHunkIdx);
  const hunks: ParsedDiffRow[][] = [];
  const rightLines: number[] = [];
  const leftLines: number[] = [];

  let currentRows: ParsedDiffRow[] = [];
  let oldLn = 0;
  let newLn = 0;

  for (let i = firstHunkIdx; i < lines.length; i++) {
    const line = lines[i];
    if (line.startsWith("@@")) {
      if (currentRows.length > 0) hunks.push(currentRows);
      currentRows = [];
      const m = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
      oldLn = m ? Number(m[1]) : 1;
      newLn = m ? Number(m[2]) : 1;
      continue;
    }
    if (line.startsWith("\\ No newline")) continue;
    if (i === lines.length - 1 && line === "") continue;

    if (line.startsWith("+")) {
      currentRows.push({ raw: line, oldLine: null, newLine: newLn });
      rightLines.push(newLn);
      newLn++;
    } else if (line.startsWith("-")) {
      currentRows.push({ raw: line, oldLine: oldLn, newLine: null });
      leftLines.push(oldLn);
      oldLn++;
    } else {
      currentRows.push({
        raw: line.startsWith(" ") ? line : ` ${line}`,
        oldLine: oldLn,
        newLine: newLn,
      });
      leftLines.push(oldLn);
      rightLines.push(newLn);
      oldLn++;
      newLn++;
    }
  }
  if (currentRows.length > 0) hunks.push(currentRows);
  return { header, hunks, rightLines, leftLines };
}

/**
 * Slice a file's unified diff chunk down to focused windows around commented lines
 * while preserving exact original line numbers for `@git-diff-view/react`.
 */
function sliceFocusedDiffChunk(
  fullChunk: string,
  fileFindings: ReviewFindingItem[],
  contextRadius = 6
): { focusedChunk: string; wasSliced: boolean } {
  const ranges: [number, number][] = [];
  for (const f of fileFindings) {
    if (f.line_start) {
      const start = Math.max(1, f.line_start - contextRadius);
      const end = (f.line_end && f.line_end >= f.line_start ? f.line_end : f.line_start) + contextRadius;
      ranges.push([start, end]);
    }
  }
  if (ranges.length === 0) {
    return { focusedChunk: fullChunk, wasSliced: false };
  }

  const { header, hunks } = parseChunkRows(fullChunk);
  const totalRows = hunks.reduce((sum, h) => sum + h.length, 0);
  if (totalRows <= 40) {
    return { focusedChunk: fullChunk, wasSliced: false };
  }

  const isInRange = (row: ParsedDiffRow) => {
    const ln = row.newLine ?? row.oldLine;
    if (ln == null) return false;
    return ranges.some(([s, e]) => ln >= s && ln <= e);
  };

  const outHunks: string[] = [];
  let keptRows = 0;

  for (const rows of hunks) {
    let seg: ParsedDiffRow[] = [];
    const flushSeg = () => {
      if (seg.length === 0) return;
      const oldRows = seg.filter((r) => r.oldLine !== null);
      const newRows = seg.filter((r) => r.newLine !== null);
      const oldStart = oldRows.length > 0 ? oldRows[0].oldLine! : 0;
      const newStart = newRows.length > 0 ? newRows[0].newLine! : 0;
      outHunks.push(
        `@@ -${oldStart},${oldRows.length} +${newStart},${newRows.length} @@`
      );
      for (const r of seg) outHunks.push(r.raw);
      keptRows += seg.length;
      seg = [];
    };

    for (const r of rows) {
      if (isInRange(r)) {
        seg.push(r);
      } else {
        flushSeg();
      }
    }
    flushSeg();
  }

  if (outHunks.length === 0 || keptRows >= totalRows - 4) {
    return { focusedChunk: fullChunk, wasSliced: false };
  }

  return {
    focusedChunk: `${header.join("\n")}\n${outHunks.join("\n")}\n`,
    wasSliced: true,
  };
}

function buildInlineExtendData(
  diffChunk: string,
  fileFindings: ReviewFindingItem[]
): {
  extendData: {
    oldFile: Record<string, { data: ReviewFindingItem[] }>;
    newFile: Record<string, { data: ReviewFindingItem[] }>;
  };
  unanchored: ReviewFindingItem[];
} {
  const { rightLines, leftLines } = parseChunkRows(diffChunk);
  const rightSet = new Set(rightLines);
  const leftSet = new Set(leftLines);
  const oldFile: Record<string, { data: ReviewFindingItem[] }> = {};
  const newFile: Record<string, { data: ReviewFindingItem[] }> = {};
  const unanchored: ReviewFindingItem[] = [];

  for (const f of fileFindings) {
    if (!f.line_start) {
      unanchored.push(f);
      continue;
    }
    const preferred =
      f.line_end && f.line_end >= f.line_start ? f.line_end : f.line_start;

    if (f.side === "LEFT" && leftLines.length > 0) {
      const target = leftSet.has(preferred)
        ? preferred
        : leftSet.has(f.line_start)
          ? f.line_start
          : leftLines.reduce((best, cur) =>
              Math.abs(cur - preferred) < Math.abs(best - preferred) ? cur : best
            );
      const key = String(target);
      if (!oldFile[key]) oldFile[key] = { data: [] };
      oldFile[key].data.push(f);
    } else if (rightLines.length > 0) {
      const target = rightSet.has(preferred)
        ? preferred
        : rightSet.has(f.line_start)
          ? f.line_start
          : rightLines.reduce((best, cur) =>
              Math.abs(cur - preferred) < Math.abs(best - preferred) ? cur : best
            );
      const key = String(target);
      if (!newFile[key]) newFile[key] = { data: [] };
      newFile[key].data.push(f);
    } else {
      unanchored.push(f);
    }
  }

  return { extendData: { oldFile, newFile }, unanchored };
}

type SeverityFilter = "ALL" | "P0" | "P1" | "P2";
type DiffScopeMode = "focused" | "all";

interface DiffReviewPanelProps {
  rawDiff: string;
  findings: ReviewFindingItem[];
  selectedIds: string[];
  viewerLogin?: string;
  hasPersonalPat?: boolean;
  summaryPublished?: boolean;
  publishedByLogin?: string | null;
  canMarkFalsePositive?: boolean;
  readOnlyPreview?: boolean;
  onToggleSelect: (id: string) => void;
  onSelectBatch: (ids: string[]) => void;
  onPublishSelected: (event: "COMMENT" | "REQUEST_CHANGES") => void;
  onOpenPatDialog?: () => void;
  onResolveFinding?: (
    findingId: string,
    status: FindingResolutionStatus,
    note?: string
  ) => void;
  onEditFinding?: (
    findingId: string,
    payload: {
      title: string;
      body_markdown: string;
      suggested_code: string;
      severity: "P0" | "P1" | "P2";
    }
  ) => Promise<void> | void;
  onCreateManualFinding?: (payload: {
    file_path: string;
    line_start: number;
    line_end?: number;
    severity: "P0" | "P1" | "P2";
    title: string;
    body_markdown: string;
    suggested_code?: string;
  }) => Promise<void> | void;
  isPublishing: boolean;
  darkTheme: boolean;
  focusFile?: string | null;
}

export function DiffReviewPanel({
  rawDiff,
  findings,
  selectedIds,
  viewerLogin,
  hasPersonalPat = false,
  summaryPublished = false,
  publishedByLogin = null,
  canMarkFalsePositive = false,
  readOnlyPreview = false,
  onToggleSelect,
  onSelectBatch,
  onPublishSelected,
  onOpenPatDialog,
  onResolveFinding,
  onEditFinding,
  onCreateManualFinding,
  isPublishing,
  darkTheme,
  focusFile,
}: DiffReviewPanelProps) {
  const { t } = useI18n();
  const [diffMode, setDiffMode] = useState<"split" | "unified">("split");
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>("ALL");
  const [scopeMode, setScopeMode] = useState<DiffScopeMode>(() =>
    !readOnlyPreview && findings.some((f) => Boolean(f.file_path && f.line_start))
      ? "focused"
      : "all"
  );
  const [expandedFullFiles, setExpandedFullFiles] = useState<Record<string, boolean>>({});
  const [collapsedFiles, setCollapsedFiles] = useState<Record<string, boolean>>({});
  const [treeOpen, setTreeOpen] = useState(true);
  const [activeFilePath, setActiveFilePath] = useState<string | null>(null);
  const [composerFile, setComposerFile] = useState<string | null>(null);
  const [manualLineStart, setManualLineStart] = useState("1");
  const [manualLineEnd, setManualLineEnd] = useState("");
  const [manualSeverity, setManualSeverity] = useState<"P0" | "P1" | "P2">("P1");
  const [manualTitle, setManualTitle] = useState("");
  const [manualBody, setManualBody] = useState("");
  const [manualSuggestion, setManualSuggestion] = useState("");
  const [manualSaving, setManualSaving] = useState(false);

  const hasFileFindings = useMemo(
    () => !readOnlyPreview && findings.some((f) => Boolean(f.file_path)),
    [readOnlyPreview, findings]
  );

  // Automatically default to Focused Mode when findings load for a reviewed PR
  useEffect(() => {
    if (hasFileFindings) {
      setScopeMode("focused");
    } else {
      setScopeMode("all");
    }
  }, [hasFileFindings]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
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
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "s") setDiffMode("split");
      else if (e.key === "u") setDiffMode("unified");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const sections = useMemo(() => splitMultiFileDiff(rawDiff), [rawDiff]);

  useEffect(() => {
    if (focusFile) {
      setActiveFilePath(focusFile);
      setCollapsedFiles((prev) => ({ ...prev, [focusFile]: false }));
      const id = `file-${encodeURIComponent(focusFile)}`;
      setTimeout(() => {
        document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 60);
    }
  }, [focusFile]);

  const counts = useMemo(() => {
    const c = { ALL: findings.length, P0: 0, P1: 0, P2: 0 };
    for (const f of findings) {
      if (f.severity === "P0") c.P0++;
      else if (f.severity === "P1") c.P1++;
      else if (f.severity === "P2") c.P2++;
    }
    return c;
  }, [findings]);

  const visibleFindings = useMemo(() => {
    if (severityFilter === "ALL") return findings;
    return findings.filter((f) => f.severity === severityFilter);
  }, [findings, severityFilter]);

  const findingsByFile = useMemo(() => {
    const map = new Map<string, ReviewFindingItem[]>();
    for (const f of visibleFindings) {
      const key = f.file_path || "__pr_level__";
      const list = map.get(key) || [];
      list.push(f);
      map.set(key, list);
    }
    return map;
  }, [visibleFindings]);

  const prLevelFindings = findingsByFile.get("__pr_level__") || [];
  const pendingIds = useMemo(
    () =>
      findings
        .filter((f) => f.status === "PENDING" && f.resolution_status !== "FALSE_POSITIVE")
        .map((f) => f.id),
    [findings]
  );

  const displayedSections = useMemo(() => {
    if (scopeMode === "focused" && hasFileFindings) {
      const commented = sections.filter(
        (sec) => (findingsByFile.get(sec.filePath)?.length || 0) > 0
      );
      if (commented.length > 0) return commented;
    }
    return sections;
  }, [sections, scopeMode, hasFileFindings, findingsByFile]);

  const hiddenUncommentedCount = Math.max(0, sections.length - displayedSections.length);

  const jumpToFile = (filePath: string) => {
    const isHiddenInFocused =
      scopeMode === "focused" &&
      !displayedSections.some((s) => s.filePath === filePath);
    if (isHiddenInFocused) {
      setScopeMode("all");
    }
    setActiveFilePath(filePath);
    setCollapsedFiles((prev) => ({ ...prev, [filePath]: false }));
    const id = `file-${encodeURIComponent(filePath)}`;
    setTimeout(() => {
      document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 40);
  };

  return (
    <div className="relative flex min-h-full flex-1 items-start">
      {/* Left File Tree (xl+) */}
      {treeOpen && sections.length > 1 && (
        <aside className="sticky top-0 hidden max-h-[calc(100vh-140px)] w-[228px] shrink-0 flex-col border-r border-border bg-rail/40 xl:flex">
          <div className="flex items-center justify-between border-b border-border px-4 py-3">
            <span className="inline-flex items-center gap-2 text-[13px] font-medium text-foreground">
              <FolderTree className="h-4 w-4 text-muted-foreground" />
              <span>{t("diff.changedFiles")}</span>
            </span>
            <span className="font-mono-code tabular-nums text-xs text-muted-foreground">
              {sections.length}
            </span>
          </div>

          <div className="flex-1 space-y-1 overflow-y-auto p-2">
            {sections.map((sec) => {
              const fileFindings = findingsByFile.get(sec.filePath) || [];
              const hasP0 = fileFindings.some((f) => f.severity === "P0");
              const isCurrent =
                (activeFilePath || displayedSections[0]?.filePath) === sec.filePath;
              return (
                <button
                  key={sec.filePath}
                  type="button"
                  onClick={() => jumpToFile(sec.filePath)}
                  title={sec.filePath}
                  className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left transition-colors cursor-pointer ${
                    isCurrent ? "bg-accent text-foreground" : "hover:bg-accent/50"
                  }`}
                >
                  <span className="flex min-w-0 items-center gap-2 font-mono-code text-xs font-medium text-foreground">
                    <FileCode2 className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    <span className="truncate">{sec.baseName}</span>
                  </span>
                  {fileFindings.length > 0 && (
                    <span
                      className={`shrink-0 rounded-full px-1.5 py-0.5 font-mono-code tabular-nums text-[11px] font-medium ${
                        hasP0
                          ? "bg-[var(--tone-rose-bg)] text-[var(--tone-rose-fg)]"
                          : "bg-[var(--tone-amber-bg)] text-[var(--tone-amber-fg)]"
                      }`}
                    >
                      {fileFindings.length}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </aside>
      )}

      {/* Main Diff Stream */}
      <div className="min-w-0 flex-1 pb-8">
        {/* Sticky Diff Toolbar */}
        <div className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-3 border-b border-border bg-background/95 px-6 py-3 backdrop-blur-md">
          <div className="flex flex-wrap items-center gap-2.5">
            {sections.length > 1 && (
              <Button
                type="button"
                variant="ghost"
                size="xs"
                onClick={() => setTreeOpen((v) => !v)}
                className="hidden xl:inline-flex"
              >
                <FolderTree className="h-3.5 w-3.5" />
                <span>{treeOpen ? t("diff.hideTree") : t("diff.showTree")}</span>
              </Button>
            )}

            {hasFileFindings && (
              <SpringTabs<DiffScopeMode>
                layoutId="diff-scope-mode"
                value={scopeMode}
                onChange={setScopeMode}
                options={[
                  {
                    id: "focused",
                    label: t("diff.scopeFocused"),
                    count: displayedSections.length,
                    icon: <Eye className="h-3.5 w-3.5" />,
                  },
                  {
                    id: "all",
                    label: t("diff.scopeAll"),
                    count: sections.length,
                  },
                ]}
              />
            )}

            {!readOnlyPreview ? (
              <>
                <SpringTabs<SeverityFilter>
                  layoutId="diff-severity-filter"
                  value={severityFilter}
                  onChange={setSeverityFilter}
                  options={[
                    { id: "ALL", label: t("diff.allFindings"), count: counts.ALL },
                    { id: "P0", label: "P0", count: counts.P0 },
                    { id: "P1", label: "P1", count: counts.P1 },
                    { id: "P2", label: "P2", count: counts.P2 },
                  ]}
                />

                {pendingIds.length > 0 && (
                  <button
                    type="button"
                    onClick={() =>
                      onSelectBatch(
                        selectedIds.length === pendingIds.length ? [] : pendingIds
                      )
                    }
                    className="ml-1 text-[13px] text-muted-foreground transition-colors hover:text-foreground cursor-pointer"
                  >
                    {selectedIds.length === pendingIds.length
                      ? t("diff.deselectAll")
                      : t("diff.selectAllInline", { count: pendingIds.length })}
                  </button>
                )}
              </>
            ) : (
              <span className="text-[13px] text-muted-foreground">
                {t("diff.filesCount", { count: sections.length })}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {!readOnlyPreview && (
              <>
                {!hasPersonalPat && onOpenPatDialog && (
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    onClick={onOpenPatDialog}
                    title={t("diff.patHint")}
                  >
                    <KeyRound className="h-3.5 w-3.5 text-[var(--tone-amber-fg)]" />
                    <span>{t("diff.bindPatToSubmit")}</span>
                  </Button>
                )}

                <Tooltip
                  content={
                    summaryPublished && selectedIds.length === 0
                      ? t("diff.alreadySubmittedTooltip", {
                          login: publishedByLogin || viewerLogin || "maintainer",
                        })
                      : t("diff.submitTooltip", { login: viewerLogin || "me" })
                  }
                >
                  <span>
                    <Button
                      type="button"
                      variant={
                        summaryPublished && selectedIds.length === 0
                          ? "secondary"
                          : "default"
                      }
                      size="sm"
                      disabled={
                        isPublishing || (summaryPublished && selectedIds.length === 0)
                      }
                      onClick={() => onPublishSelected("COMMENT")}
                    >
                      {summaryPublished && selectedIds.length === 0 ? (
                        <>
                          <CheckCircle2 className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                          <span>
                            {publishedByLogin
                              ? t("diff.submittedBy", { login: publishedByLogin })
                              : t("diff.submittedToGithub")}
                          </span>
                        </>
                      ) : (
                        <>
                          <Send className="h-3.5 w-3.5" />
                          <span>
                            {summaryPublished && selectedIds.length > 0
                              ? t("diff.submitAdditional", {
                                  login: viewerLogin || "me",
                                  count: selectedIds.length,
                                })
                              : selectedIds.length > 0
                                ? t("diff.submitWithInline", {
                                    login: viewerLogin || "me",
                                    count: selectedIds.length,
                                  })
                                : t("diff.submitSummaryOnly", {
                                    login: viewerLogin || "me",
                                  })}
                          </span>
                        </>
                      )}
                    </Button>
                  </span>
                </Tooltip>

                {selectedIds.length > 0 && (
                  <Button
                    type="button"
                    variant="amber"
                    size="sm"
                    disabled={isPublishing}
                    onClick={() => onPublishSelected("REQUEST_CHANGES")}
                  >
                    <AlertTriangle className="h-3.5 w-3.5" />
                    <span>Request Changes</span>
                  </Button>
                )}
              </>
            )}

            <SpringTabs<"split" | "unified">
              layoutId="diff-split-mode"
              value={diffMode}
              onChange={setDiffMode}
              options={[
                {
                  id: "split",
                  label: t("diff.modeSplit"),
                  icon: <Columns2 className="h-3.5 w-3.5" />,
                },
                {
                  id: "unified",
                  label: t("diff.modeUnified"),
                  icon: <Rows3 className="h-3.5 w-3.5" />,
                },
              ]}
            />
          </div>
        </div>

        {/* PR-Level Findings */}
        {!readOnlyPreview && prLevelFindings.length > 0 && (
          <div className="border-b border-border bg-rail/25 px-6 py-5">
            <div className="mb-3 text-[13px] font-semibold text-foreground">
              {t("diff.prLevelFindings", { count: prLevelFindings.length })}
            </div>
            <div className="space-y-3">
              {prLevelFindings.map((f) => (
                <FindingCard
                  key={f.id}
                  finding={f}
                  selected={selectedIds.includes(f.id)}
                  canMarkFalsePositive={canMarkFalsePositive}
                  onToggleSelect={() => onToggleSelect(f.id)}
                  onResolveFinding={onResolveFinding}
                  onEditFinding={onEditFinding}
                />
              ))}
            </div>
          </div>
        )}

        {/* Per-File Diff Cards with TRUE Inline Line-Anchored Comments */}
        {displayedSections.length === 0 ? (
          <div className="px-6 py-20 text-center text-sm text-muted-foreground">
            {t("diff.empty")}
          </div>
        ) : (
          <div className="space-y-6 p-6">
            {displayedSections.map((sec) => {
              const fileFindings = findingsByFile.get(sec.filePath) || [];
              const isCollapsed = Boolean(collapsedFiles[sec.filePath]);
              const isFullExpanded =
                scopeMode === "all" || Boolean(expandedFullFiles[sec.filePath]);

              const rawChunk = sec.hunks[0] || "";
              const { focusedChunk, wasSliced } =
                !isFullExpanded && fileFindings.length > 0
                  ? sliceFocusedDiffChunk(rawChunk, fileFindings, 6)
                  : { focusedChunk: rawChunk, wasSliced: false };

              const activeChunk = isFullExpanded ? rawChunk : focusedChunk;
              const { extendData, unanchored } = !readOnlyPreview
                ? buildInlineExtendData(activeChunk, fileFindings)
                : { extendData: { oldFile: {}, newFile: {} }, unanchored: [] };

              const openManualComposer = () => {
                const { rightLines } = parseChunkRows(rawChunk);
                setManualLineStart(String(rightLines[0] || 1));
                setManualLineEnd("");
                setManualSeverity("P1");
                setManualTitle("");
                setManualBody("");
                setManualSuggestion("");
                setComposerFile(
                  composerFile === sec.filePath ? null : sec.filePath
                );
              };

              return (
                <article
                  key={`${sec.filePath}-${isFullExpanded ? "full" : "focus"}`}
                  id={`file-${encodeURIComponent(sec.filePath)}`}
                  className="surface-card scroll-mt-16 overflow-hidden rounded-xl"
                >
                  <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-rail/60 px-4 py-3">
                    <button
                      type="button"
                      onClick={() =>
                        setCollapsedFiles((prev) => ({
                          ...prev,
                          [sec.filePath]: !prev[sec.filePath],
                        }))
                      }
                      className="flex min-w-0 items-center gap-2.5 text-left cursor-pointer"
                    >
                      {isCollapsed ? (
                        <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" />
                      ) : (
                        <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground" />
                      )}
                      <FileCode2 className="h-4 w-4 shrink-0 text-muted-foreground" />
                      <span className="truncate font-mono-code text-[13px] font-medium text-foreground">
                        {sec.filePath}
                      </span>
                      {sec.isNewFile && (
                        <QuietBadge tone="emerald">{t("diff.newFile")}</QuietBadge>
                      )}
                      {sec.isDeletedFile && (
                        <QuietBadge tone="scarlet">{t("diff.deletedFile")}</QuietBadge>
                      )}
                      <span className="shrink-0 font-mono-code tabular-nums text-xs text-[var(--tone-emerald-fg)]">
                        +{sec.additions}
                      </span>
                      <span className="shrink-0 font-mono-code tabular-nums text-xs text-[var(--tone-rose-fg)]">
                        -{sec.deletions}
                      </span>
                    </button>

                    <div className="flex shrink-0 items-center gap-2">
                      {!readOnlyPreview && fileFindings.length > 0 && (
                        <QuietBadge
                          tone={
                            fileFindings.some((f) => f.severity === "P0")
                              ? "scarlet"
                              : "amber"
                          }
                          dot
                        >
                          {t("diff.inlineCount", { count: fileFindings.length })}
                        </QuietBadge>
                      )}

                      {canMarkFalsePositive && onCreateManualFinding && (
                        <Button
                          type="button"
                          variant={composerFile === sec.filePath ? "default" : "outline"}
                          size="xs"
                          onClick={openManualComposer}
                        >
                          <MessageSquarePlus className="h-3 w-3" />
                          <span>{t("diff.addManualComment")}</span>
                        </Button>
                      )}

                      {!readOnlyPreview &&
                        fileFindings.length > 0 &&
                        (wasSliced || Boolean(expandedFullFiles[sec.filePath])) &&
                        scopeMode === "focused" && (
                          <Button
                            type="button"
                            variant="outline"
                            size="xs"
                            onClick={() =>
                              setExpandedFullFiles((prev) => ({
                                ...prev,
                                [sec.filePath]: !prev[sec.filePath],
                              }))
                            }
                          >
                            {isFullExpanded ? (
                              <>
                                <Minimize2 className="h-3 w-3" />
                                <span>{t("diff.onlyCommentRange")}</span>
                              </>
                            ) : (
                              <>
                                <Maximize2 className="h-3 w-3" />
                                <span>{t("diff.expandFullFile")}</span>
                              </>
                            )}
                          </Button>
                        )}

                      <MorphCopyButton
                        text={sec.filePath}
                        label={t("diff.copyPath")}
                        copiedLabel={t("common.copied")}
                        className="hidden sm:inline-flex"
                      />
                    </div>
                  </div>

                  {composerFile === sec.filePath && onCreateManualFinding && (
                    <form
                      onSubmit={async (e) => {
                        e.preventDefault();
                        const start = Number(manualLineStart);
                        if (!start || start < 1 || !manualTitle.trim() || !manualBody.trim()) {
                          return;
                        }
                        const endVal = manualLineEnd.trim() ? Number(manualLineEnd) : undefined;
                        setManualSaving(true);
                        try {
                          await onCreateManualFinding({
                            file_path: sec.filePath,
                            line_start: start,
                            line_end: endVal && endVal >= start ? endVal : undefined,
                            severity: manualSeverity,
                            title: manualTitle.trim(),
                            body_markdown: manualBody.trim(),
                            suggested_code: manualSuggestion.trim() || undefined,
                          });
                          setComposerFile(null);
                        } finally {
                          setManualSaving(false);
                        }
                      }}
                      className="space-y-3 border-b border-border bg-accent/25 px-4 py-4"
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-foreground">
                          {t("diff.manualTitle", { file: sec.baseName })}
                        </span>
                        <button
                          type="button"
                          onClick={() => setComposerFile(null)}
                          className="text-muted-foreground hover:text-foreground cursor-pointer"
                          aria-label={t("common.close")}
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>

                      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-12">
                        <div className="sm:col-span-2">
                          <label className="mb-1 block text-[11px] text-muted-foreground">
                            {t("diff.lineStart")}
                          </label>
                          <Input
                            type="number"
                            min={1}
                            value={manualLineStart}
                            onChange={(e) => setManualLineStart(e.target.value)}
                            className="h-8 font-mono-code text-xs"
                          />
                        </div>
                        <div className="sm:col-span-2">
                          <label className="mb-1 block text-[11px] text-muted-foreground">
                            {t("diff.lineEnd")}
                          </label>
                          <Input
                            type="number"
                            min={1}
                            value={manualLineEnd}
                            onChange={(e) => setManualLineEnd(e.target.value)}
                            placeholder="—"
                            className="h-8 font-mono-code text-xs"
                          />
                        </div>
                        <div className="sm:col-span-2">
                          <label className="mb-1 block text-[11px] text-muted-foreground">
                            {t("diff.severity")}
                          </label>
                          <select
                            value={manualSeverity}
                            onChange={(e) =>
                              setManualSeverity(e.target.value as "P0" | "P1" | "P2")
                            }
                            className="h-8 w-full rounded-md border border-border bg-background px-2 font-mono-code text-xs"
                          >
                            <option value="P0">P0</option>
                            <option value="P1">P1</option>
                            <option value="P2">P2</option>
                          </select>
                        </div>
                        <div className="sm:col-span-6">
                          <label className="mb-1 block text-[11px] text-muted-foreground">
                            {t("finding.editTitleLabel")}
                          </label>
                          <Input
                            value={manualTitle}
                            onChange={(e) => setManualTitle(e.target.value)}
                            placeholder={t("diff.commentTitlePlaceholder")}
                            className="h-8 text-xs"
                          />
                        </div>
                      </div>

                      <textarea
                        rows={3}
                        value={manualBody}
                        onChange={(e) => setManualBody(e.target.value)}
                        placeholder={t("diff.commentBodyPlaceholder")}
                        className="w-full rounded-lg border border-border bg-background p-2.5 text-xs text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
                      />

                      <textarea
                        rows={2}
                        value={manualSuggestion}
                        onChange={(e) => setManualSuggestion(e.target.value)}
                        placeholder={t("diff.suggestionPlaceholder")}
                        className="w-full rounded-lg border border-border bg-code-bg p-2.5 font-mono-code text-xs text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
                      />

                      <div className="flex items-center justify-end gap-2">
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          onClick={() => setComposerFile(null)}
                        >
                          {t("common.cancel")}
                        </Button>
                        <Button
                          type="submit"
                          variant="default"
                          size="xs"
                          disabled={
                            manualSaving || !manualTitle.trim() || !manualBody.trim()
                          }
                        >
                          <Save className="h-3 w-3" />
                          <span>
                            {manualSaving
                              ? t("diff.creatingComment")
                              : t("diff.createCommentBtn")}
                          </span>
                        </Button>
                      </div>
                    </form>
                  )}

                  {!isCollapsed && (
                    <>
                      {!readOnlyPreview && unanchored.length > 0 && (
                        <div className="space-y-3 border-b border-border bg-rail/35 p-4">
                          {unanchored.map((f) => (
                            <FindingCard
                              key={f.id}
                              finding={f}
                              selected={selectedIds.includes(f.id)}
                              canMarkFalsePositive={canMarkFalsePositive}
                              onToggleSelect={() => onToggleSelect(f.id)}
                              onResolveFinding={onResolveFinding}
                              onEditFinding={onEditFinding}
                            />
                          ))}
                        </div>
                      )}

                      <div className="dr-diff-host overflow-x-auto text-[13px]">
                        <DiffView<ReviewFindingItem[]>
                          data={{
                            oldFile: { fileName: sec.filePath, fileLang: sec.lang },
                            newFile: { fileName: sec.filePath, fileLang: sec.lang },
                            hunks: [activeChunk],
                          }}
                          extendData={extendData}
                          renderExtendLine={({ data }) => {
                            if (!Array.isArray(data) || data.length === 0) return null;
                            return (
                              <div className="space-y-2.5 border-y border-[var(--ai-accent-border)]/55 bg-rail/85 px-4 py-3 font-sans whitespace-normal">
                                {data.map((f) => (
                                  <FindingCard
                                    key={f.id}
                                    finding={f}
                                    selected={selectedIds.includes(f.id)}
                                    canMarkFalsePositive={canMarkFalsePositive}
                                    onToggleSelect={() => onToggleSelect(f.id)}
                                    onResolveFinding={onResolveFinding}
                                    onEditFinding={onEditFinding}
                                  />
                                ))}
                              </div>
                            );
                          }}
                          diffViewMode={
                            sec.isNewFile || sec.isDeletedFile
                              ? DiffModeEnum.Unified
                              : diffMode === "split"
                                ? DiffModeEnum.Split
                                : DiffModeEnum.Unified
                          }
                          diffViewTheme={darkTheme ? "dark" : "light"}
                          diffViewHighlight={true}
                          diffViewFontSize={13}
                        />
                      </div>

                      {!isFullExpanded && wasSliced && (
                        <div className="flex items-center justify-between border-t border-border bg-rail/50 px-4 py-2 text-xs text-muted-foreground">
                          <span>{t("diff.focusedNotice")}</span>
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedFullFiles((prev) => ({
                                ...prev,
                                [sec.filePath]: true,
                              }))
                            }
                            className="inline-flex items-center gap-1 font-medium text-[var(--ai-accent)] hover:underline cursor-pointer"
                          >
                            <Maximize2 className="h-3 w-3" />
                            <span>{t("diff.expandThisFile")}</span>
                          </button>
                        </div>
                      )}
                    </>
                  )}
                </article>
              );
            })}

            {scopeMode === "focused" && hiddenUncommentedCount > 0 && (
              <div className="flex items-center justify-center rounded-xl border border-dashed border-border py-4">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => setScopeMode("all")}
                >
                  <Maximize2 className="h-3.5 w-3.5" />
                  <span>
                    {t("diff.expandRemainingFiles", {
                      count: hiddenUncommentedCount,
                    })}
                  </span>
                </Button>
              </div>
            )}
          </div>
        )}

        {!readOnlyPreview && (
          <FloatingSelectionDock
            selectedCount={selectedIds.length}
            viewerLogin={viewerLogin}
            isPublishing={isPublishing}
            onPublishComment={() => onPublishSelected("COMMENT")}
            onRequestChanges={() => onPublishSelected("REQUEST_CHANGES")}
            onClear={() => onSelectBatch([])}
          />
        )}
      </div>
    </div>
  );
}

export function FindingCard({
  finding,
  selected,
  canMarkFalsePositive,
  showFileLink = false,
  onJumpToFile,
  onToggleSelect,
  onResolveFinding,
  onEditFinding,
}: {
  finding: ReviewFindingItem;
  selected: boolean;
  canMarkFalsePositive: boolean;
  showFileLink?: boolean;
  onJumpToFile?: (filePath?: string | null) => void;
  onToggleSelect: () => void;
  onResolveFinding?: (
    findingId: string,
    status: FindingResolutionStatus,
    note?: string
  ) => void;
  onEditFinding?: (
    findingId: string,
    payload: {
      title: string;
      body_markdown: string;
      suggested_code: string;
      severity: "P0" | "P1" | "P2";
    }
  ) => Promise<void> | void;
}) {
  const { locale, t } = useI18n();
  const [showWontFixInput, setShowWontFixInput] = useState(false);
  const [noteDraft, setNoteDraft] = useState(finding.resolution_note || "");
  const [editing, setEditing] = useState(false);
  const [editSaving, setEditSaving] = useState(false);
  const [editSeverity, setEditSeverity] = useState<"P0" | "P1" | "P2">(
    (finding.severity as "P0" | "P1" | "P2") || "P1"
  );
  const [editTitle, setEditTitle] = useState(finding.title);
  const [editBody, setEditBody] = useState(finding.body_markdown);
  const [editSuggestion, setEditSuggestion] = useState(finding.suggested_code || "");

  const isPublished = finding.status === "PUBLISHED";
  const isHumanManual =
    finding.rule_id === "HUMAN-REVIEW" ||
    Boolean(finding.source_agent?.startsWith("human:"));
  const resStatus: FindingResolutionStatus = finding.resolution_status || "OPEN";
  const isFP = finding.status === "FALSE_POSITIVE" || resStatus === "FALSE_POSITIVE";
  const resMeta = getResolutionMeta(resStatus, locale);
  const tone = severityTone(finding.severity);

  const openEdit = () => {
    setEditSeverity((finding.severity as "P0" | "P1" | "P2") || "P1");
    setEditTitle(finding.title);
    setEditBody(finding.body_markdown);
    setEditSuggestion(finding.suggested_code || "");
    setEditing(true);
  };

  return (
    <div
      className={`rounded-xl border p-4 transition-colors ${
        isFP
          ? "border-border bg-card/45 opacity-65"
          : resStatus !== "OPEN"
            ? "border-[var(--tone-emerald-border)] bg-card"
            : selected
              ? "border-[var(--ai-accent-border)] bg-card"
              : "border-border bg-card hover:border-[var(--border-strong)]"
      }`}
    >
      <div className="flex items-start gap-3">
        <div className="mt-1">
          <Checkbox
            checked={selected}
            disabled={isFP || isPublished}
            onCheckedChange={() => onToggleSelect()}
          />
        </div>

        <div className="min-w-0 flex-1">
          {/* Clean Header Row */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <QuietBadge tone={tone} dot className="font-mono-code font-semibold">
                {finding.severity}
              </QuietBadge>

              {isHumanManual && (
                <QuietBadge tone="cobalt">{t("finding.humanBadge")}</QuietBadge>
              )}

              {finding.has_existing_github_thread && !isPublished && (
                <Tooltip content={t("finding.existingThreadTooltip")}>
                  <span>
                    <QuietBadge tone="amber">{t("finding.existingThreadBadge")}</QuietBadge>
                  </span>
                </Tooltip>
              )}

              {showFileLink && finding.file_path ? (
                <button
                  type="button"
                  onClick={() => onJumpToFile?.(finding.file_path)}
                  className="font-mono-code text-[13px] text-[var(--ai-accent)] hover:underline cursor-pointer"
                >
                  {finding.file_path}
                  {finding.line_start
                    ? `:${finding.line_start}${
                        finding.line_end && finding.line_end !== finding.line_start
                          ? `-${finding.line_end}`
                          : ""
                      }`
                    : ""}
                </button>
              ) : finding.line_start ? (
                <span className="rounded bg-secondary px-1.5 py-0.5 font-mono-code text-xs text-foreground">
                  L{finding.line_start}
                  {finding.line_end && finding.line_end !== finding.line_start
                    ? `–L${finding.line_end}`
                    : ""}
                </span>
              ) : null}

              <span className="font-mono-code text-xs text-muted-foreground">
                {finding.rule_id}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {resStatus !== "OPEN" && (
                <QuietBadge tone={resMeta.tone} dot>
                  {resMeta.label}
                </QuietBadge>
              )}

              {isPublished && (
                <QuietBadge tone="emerald">
                  <CheckCircle2 className="h-3.5 w-3.5" /> {t("finding.published")}
                </QuietBadge>
              )}
            </div>
          </div>

          {editing && onEditFinding ? (
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (!editTitle.trim() || !editBody.trim()) return;
                setEditSaving(true);
                try {
                  await onEditFinding(finding.id, {
                    title: editTitle.trim(),
                    body_markdown: editBody.trim(),
                    suggested_code: editSuggestion,
                    severity: editSeverity,
                  });
                  setEditing(false);
                } finally {
                  setEditSaving(false);
                }
              }}
              className="mt-3 space-y-2.5 rounded-lg border border-[var(--ai-accent-border)] bg-rail/60 p-3"
            >
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-12">
                <div className="sm:col-span-3">
                  <label className="mb-1 block text-[11px] text-muted-foreground">
                    {t("diff.severity")}
                  </label>
                  <select
                    value={editSeverity}
                    onChange={(e) =>
                      setEditSeverity(e.target.value as "P0" | "P1" | "P2")
                    }
                    className="h-8 w-full rounded-md border border-border bg-background px-2 font-mono-code text-xs"
                  >
                    <option value="P0">P0</option>
                    <option value="P1">P1</option>
                    <option value="P2">P2</option>
                  </select>
                </div>
                <div className="sm:col-span-9">
                  <label className="mb-1 block text-[11px] text-muted-foreground">
                    {t("finding.editTitleLabel")}
                  </label>
                  <Input
                    value={editTitle}
                    onChange={(e) => setEditTitle(e.target.value)}
                    className="h-8 text-xs"
                  />
                </div>
              </div>

              <div>
                <label className="mb-1 block text-[11px] text-muted-foreground">
                  {t("finding.editBodyLabel")}
                </label>
                <textarea
                  rows={4}
                  value={editBody}
                  onChange={(e) => setEditBody(e.target.value)}
                  className="w-full rounded-lg border border-border bg-background p-2.5 text-xs text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
                />
              </div>

              <div>
                <label className="mb-1 block text-[11px] text-muted-foreground">
                  {t("finding.editSuggestionLabel")}
                </label>
                <textarea
                  rows={3}
                  value={editSuggestion}
                  onChange={(e) => setEditSuggestion(e.target.value)}
                  className="w-full rounded-lg border border-border bg-code-bg p-2.5 font-mono-code text-xs text-foreground focus:border-[var(--ai-accent)] focus:outline-none"
                />
              </div>

              <div className="flex items-center justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="xs"
                  onClick={() => setEditing(false)}
                >
                  {t("common.cancel")}
                </Button>
                <Button
                  type="submit"
                  variant="default"
                  size="xs"
                  disabled={editSaving || !editTitle.trim() || !editBody.trim()}
                >
                  <Save className="h-3 w-3" />
                  <span>{editSaving ? t("common.saving") : t("common.save")}</span>
                </Button>
              </div>
            </form>
          ) : (
            <>
              {/* Readable Finding Title */}
              <h4 className="mt-2 text-[14.5px] font-semibold leading-snug text-foreground">
                <InlineCodeTitle text={finding.title} />
              </h4>

              {/* Readable Body */}
              <div className="mt-1.5 text-[13.5px]">
                <RichMarkdown content={finding.body_markdown} />
              </div>

              {/* Suggested Code Fix */}
              {finding.suggested_code && (
                <div className="mt-3 overflow-hidden rounded-lg border border-[var(--tone-emerald-border)] bg-code-bg">
                  <div className="flex items-center justify-between border-b border-[var(--tone-emerald-border)] bg-[var(--tone-emerald-bg)] px-3.5 py-1.5">
                    <span className="text-xs font-medium text-[var(--tone-emerald-fg)]">
                      {t("finding.suggestedFixTitle")}
                    </span>
                    <MorphCopyButton
                      text={finding.suggested_code}
                      label={t("finding.copyCode")}
                      copiedLabel={t("common.copied")}
                    />
                  </div>
                  <pre className="overflow-x-auto p-3 font-mono-code text-[12.5px] leading-relaxed text-foreground">
                    {finding.suggested_code}
                  </pre>
                </div>
              )}
            </>
          )}

          {/* Resolution State or Action Controls */}
          {resStatus !== "OPEN" ? (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-secondary/40 px-3.5 py-2 text-[13px]">
              <div className="text-muted-foreground">
                <strong className="font-mono-code text-foreground">
                  @{finding.resolved_by_login}
                </strong>{" "}
                {t("finding.markedAs")}{" "}
                <strong className="text-foreground">{resMeta.label}</strong>
                {finding.resolution_note ? ` · ${finding.resolution_note}` : ""}
              </div>
              {onResolveFinding && (
                <button
                  type="button"
                  onClick={() => onResolveFinding(finding.id, "OPEN", "")}
                  className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground cursor-pointer"
                >
                  <RotateCcw className="h-3.5 w-3.5" /> {t("common.undo")}
                </button>
              )}
            </div>
          ) : (
            (onResolveFinding || (canMarkFalsePositive && onEditFinding && !isPublished)) && (
              <div className="mt-3 space-y-2.5 border-t border-border pt-3">
                <div className="flex flex-wrap items-center gap-2">
                  {onResolveFinding && (
                    <>
                      <Button
                        type="button"
                        variant="secondary"
                        size="xs"
                        onClick={() =>
                          onResolveFinding(
                            finding.id,
                            "ADDRESSED",
                            t("finding.addressedDefaultNote")
                          )
                        }
                      >
                        <Check className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />
                        <span>{t("finding.markAddressed")}</span>
                      </Button>

                      <Button
                        type="button"
                        variant="outline"
                        size="xs"
                        onClick={() => setShowWontFixInput((v) => !v)}
                      >
                        <MessageSquareReply className="h-3.5 w-3.5" />
                        <span>{t("finding.markWontFix")}</span>
                      </Button>

                      {canMarkFalsePositive && (
                        <Tooltip content={t("finding.fpTooltip")}>
                          <Button
                            type="button"
                            variant="ghost"
                            size="xs"
                            onClick={() =>
                              onResolveFinding(
                                finding.id,
                                "FALSE_POSITIVE",
                                t("finding.fpDefaultNote")
                              )
                            }
                          >
                            <Flag className="h-3.5 w-3.5" />
                            <span>{t("finding.markFp")}</span>
                          </Button>
                        </Tooltip>
                      )}
                    </>
                  )}

                  {canMarkFalsePositive && onEditFinding && !isPublished && !editing && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="xs"
                      onClick={openEdit}
                    >
                      <Pencil className="h-3.5 w-3.5" />
                      <span>{t("finding.editBtn")}</span>
                    </Button>
                  )}
                </div>

                {showWontFixInput && onResolveFinding && (
                  <div className="flex items-center gap-2">
                    <Input
                      value={noteDraft}
                      onChange={(e) => setNoteDraft(e.target.value)}
                      placeholder={t("finding.wontFixPlaceholder")}
                      className="h-8 text-[13px]"
                    />
                    <Button
                      type="button"
                      variant="default"
                      size="xs"
                      onClick={() => {
                        onResolveFinding(
                          finding.id,
                          "WONT_FIX",
                          noteDraft.trim() || t("finding.wontFixDefaultNote")
                        );
                        setShowWontFixInput(false);
                      }}
                    >
                      {t("common.confirm")}
                    </Button>
                  </div>
                )}
              </div>
            )
          )}
        </div>
      </div>
    </div>
  );
}
