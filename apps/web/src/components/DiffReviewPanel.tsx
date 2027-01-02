"use client";

import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Columns2,
  Eye,
  FileCode2,
  Flag,
  FlaskConical,
  FolderTree,
  MessageSquarePlus,
  MessageSquareReply,
  Pencil,
  RotateCcw,
  Rows3,
  Save,
  Send,
  X,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { CodeDiff, type CodeDiffLineRef } from "@astryxdesign/core/CodeDiff";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import type { FindingResolutionStatus, ReviewFindingItem } from "@/lib/types";
import { getResolutionMeta } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { InlineCodeTitle, RichMarkdown } from "@/components/ui/rich-markdown";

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
      jsx: "jsx",
      rs: "rust",
      java: "java",
      yaml: "yaml",
      yml: "yaml",
      json: "json",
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
        lang: langMap[ext] || "plaintext",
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

function severityBadgeVariant(
  severity: string
): "error" | "warning" | "info" | "neutral" {
  const s = (severity || "").toUpperCase();
  if (s === "P0") return "error";
  if (s === "P1") return "warning";
  if (s === "P2") return "info";
  return "neutral";
}

interface FindingCardProps {
  finding: ReviewFindingItem;
  selected: boolean;
  focused?: boolean;
  compact?: boolean;
  showFileLink?: boolean;
  canMarkFalsePositive: boolean;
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
  onVerifyFix?: (findingId: string) => void;
  onJumpToFile?: (filePath: string) => void;
}

export function FindingCard({
  finding,
  selected,
  focused = false,
  compact = false,
  canMarkFalsePositive,
  onToggleSelect,
  onResolveFinding,
  onEditFinding,
  onVerifyFix,
  onJumpToFile,
}: FindingCardProps) {
  const { locale, t } = useI18n();
  const [editing, setEditing] = useState(false);
  const [draftTitle, setDraftTitle] = useState(finding.title);
  const [draftBody, setDraftBody] = useState(finding.body_markdown);
  const [draftCode, setDraftCode] = useState(finding.suggested_code || "");
  const [savingEdit, setSavingEdit] = useState(false);

  const isPending = finding.status === "PENDING";
  const isPublished = finding.status === "PUBLISHED";
  const isExternalAlert = (finding.source_agent || "").startsWith("external:");
  const externalToolName = isExternalAlert
    ? (finding.source_agent || "").slice("external:".length) || "CI"
    : "";
  const resStatus: FindingResolutionStatus =
    (finding.resolution_status as FindingResolutionStatus) || "OPEN";
  const resMeta = getResolutionMeta(resStatus, locale);
  const isResolved = resStatus !== "OPEN";

  const handleSaveEdit = async () => {
    if (!onEditFinding) return;
    setSavingEdit(true);
    try {
      const sev =
        finding.severity === "P0" || finding.severity === "P1" || finding.severity === "P2"
          ? finding.severity
          : "P1";
      await onEditFinding(finding.id, {
        title: draftTitle.trim() || finding.title,
        body_markdown: draftBody,
        suggested_code: draftCode,
        severity: sev,
      });
      setEditing(false);
    } finally {
      setSavingEdit(false);
    }
  };

  return (
    <div
      data-finding-id={finding.id}
      className={`rounded-xl border bg-card transition-colors ${
        focused
          ? "border-[var(--ai-accent)] ring-1 ring-[var(--ai-accent-border)]"
          : selected
            ? "border-[var(--border-strong)]"
            : "border-border"
      } ${isResolved ? "opacity-75" : ""} ${compact ? "max-w-[760px] px-3.5 py-2.5" : "p-4"}`}
    >
      {/* Header Row */}
      <div className="flex items-start justify-between gap-2.5">
        <div className="flex min-w-0 flex-1 items-start gap-2.5">
          {isPending && (
            <div className="pt-0.5">
              <CheckboxInput
                label={`Select finding ${finding.rule_id}`}
                isLabelHidden
                size="sm"
                value={selected}
                onChange={() => onToggleSelect()}
              />
            </div>
          )}

          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant={severityBadgeVariant(finding.severity)} label={finding.severity} />
              <span className="font-mono-code text-[11px] text-muted-foreground">
                {finding.rule_id}
              </span>
              {compact ? (
                finding.line_start ? (
                  <span className="font-mono-code text-[11px] tabular-nums text-muted-foreground">
                    L{finding.line_start}
                  </span>
                ) : null
              ) : (
                finding.file_path && (
                  <button
                    type="button"
                    onClick={() => onJumpToFile && onJumpToFile(finding.file_path!)}
                    className="truncate font-mono-code text-[11.5px] tabular-nums text-[var(--ai-accent)] hover:underline cursor-pointer"
                  >
                    {finding.file_path}
                    {finding.line_start ? `:L${finding.line_start}` : ""}
                  </button>
                )
              )}
              {isPublished && (
                <Badge variant="success" label={t("finding.published")} />
              )}
              {isExternalAlert && (
                <span
                  title={t("v5.studio.externalNoSpamHint")}
                  className="inline-flex items-center rounded border border-border/80 bg-secondary/70 px-1.5 py-0.5 font-mono-code text-[10.5px] text-muted-foreground"
                >
                  {t("v5.studio.externalToolBadge", { tool: externalToolName })}
                </span>
              )}
              {finding.suggestion_verified && (
                <span
                  title={
                    finding.suggestion_verification_summary ||
                    t("v4.autofix.verifiedBadge")
                  }
                  className="inline-flex items-center gap-1 rounded-full bg-[var(--tone-emerald-bg)] px-1.5 py-0.5 text-[10.5px] font-medium text-[var(--tone-emerald-fg)]"
                >
                  <CheckCircle2 className="h-3 w-3" />
                  <span>{t("v4.autofix.verifiedBadge")}</span>
                </span>
              )}
              {isResolved && (
                <Badge
                  variant={resStatus === "ADDRESSED" ? "success" : "neutral"}
                  label={resMeta.label}
                />
              )}
            </div>

            {!editing && (
              <div className="text-[13px] font-medium leading-snug text-foreground">
                <InlineCodeTitle text={finding.title} />
              </div>
            )}
          </div>
        </div>

        {/* Compact Inline Triage Controls (top-right icon row with Tooltips) */}
        {compact && !editing && (
          <div className="flex shrink-0 items-center gap-0.5">
            {onResolveFinding && (
              <>
                {resStatus !== "ADDRESSED" ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    isIconOnly
                    icon={<Check className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />}
                    label={t("finding.markAddressed")}
                    tooltip={t("finding.markAddressed")}
                    onClick={() => onResolveFinding(finding.id, "ADDRESSED")}
                  />
                ) : (
                  <Button
                    variant="ghost"
                    size="sm"
                    isIconOnly
                    icon={<RotateCcw className="h-3.5 w-3.5" />}
                    label={t("finding.reopen")}
                    tooltip={t("finding.reopen")}
                    onClick={() => onResolveFinding(finding.id, "OPEN")}
                  />
                )}
                {resStatus !== "WONT_FIX" && (
                  <Button
                    variant="ghost"
                    size="sm"
                    isIconOnly
                    icon={<MessageSquareReply className="h-3.5 w-3.5" />}
                    label={t("finding.markWontFix")}
                    tooltip={t("finding.markWontFix")}
                    onClick={() => onResolveFinding(finding.id, "WONT_FIX")}
                  />
                )}
                {canMarkFalsePositive && resStatus !== "FALSE_POSITIVE" && (
                  <Button
                    variant="ghost"
                    size="sm"
                    isIconOnly
                    icon={<Flag className="h-3.5 w-3.5" />}
                    label={t("finding.markFp")}
                    tooltip={t("finding.markFp")}
                    onClick={() => onResolveFinding(finding.id, "FALSE_POSITIVE")}
                  />
                )}
              </>
            )}
            {onVerifyFix && finding.file_path && !isResolved && (
              <Button
                variant="ghost"
                size="sm"
                isIconOnly
                icon={<FlaskConical className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
                label={t("v4.autofix.verifyBtn")}
                tooltip={t("v4.autofix.verifyBtn")}
                onClick={() => onVerifyFix(finding.id)}
              />
            )}
            {onEditFinding && isPending && (
              <Button
                variant="ghost"
                size="sm"
                isIconOnly
                icon={<Pencil className="h-3.5 w-3.5" />}
                label={t("common.edit")}
                tooltip={t("common.edit")}
                onClick={() => {
                  setDraftTitle(finding.title);
                  setDraftBody(finding.body_markdown);
                  setDraftCode(finding.suggested_code || "");
                  setEditing(true);
                }}
              />
            )}
          </div>
        )}
      </div>

      {/* Body or Inline Editor */}
      {editing ? (
        <div className="mt-3 space-y-3">
          <TextInput
            label={t("finding.editTitleLabel")}
            value={draftTitle}
            onChange={(val) => setDraftTitle(val)}
            size="sm"
            width="100%"
          />
          <TextArea
            label={t("finding.editBodyLabel")}
            value={draftBody}
            onChange={(val) => setDraftBody(val)}
            rows={4}
            size="sm"
            width="100%"
          />
          <TextArea
            label={t("finding.editSuggestionLabel")}
            value={draftCode}
            onChange={(val) => setDraftCode(val)}
            rows={3}
            size="sm"
            width="100%"
          />
          <div className="flex items-center justify-end gap-2">
            <Button
              variant="ghost"
              size="sm"
              icon={<X className="h-3.5 w-3.5" />}
              label={t("common.cancel")}
              onClick={() => setEditing(false)}
            />
            <Button
              variant="primary"
              size="sm"
              isLoading={savingEdit}
              icon={<Save className="h-3.5 w-3.5" />}
              label={t("common.save")}
              onClick={() => void handleSaveEdit()}
            />
          </div>
        </div>
      ) : (
        <>
          <div className="mt-2 text-[12.5px] leading-relaxed text-muted-foreground">
            <RichMarkdown content={finding.body_markdown} />
          </div>

          {finding.suggested_code && finding.suggested_code.trim() && (
            <div className="mt-2.5">
              <CodeBlock
                title={t("finding.suggestedFixTitle")}
                code={finding.suggested_code.trim()}
                hasCopyButton
                hasLanguageLabel={false}
              />
            </div>
          )}

          {/* Resolution & Edit Actions (only expanded for non-compact PR-level cards) */}
          {!compact && (
            <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-border pt-2.5">
              {onResolveFinding && (
                <>
                  {resStatus !== "ADDRESSED" ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      icon={<Check className="h-3.5 w-3.5 text-[var(--tone-emerald-fg)]" />}
                      label={t("finding.markAddressed")}
                      onClick={() => onResolveFinding(finding.id, "ADDRESSED")}
                    />
                  ) : (
                    <Button
                      variant="ghost"
                      size="sm"
                      icon={<RotateCcw className="h-3.5 w-3.5" />}
                      label={t("finding.reopen")}
                      onClick={() => onResolveFinding(finding.id, "OPEN")}
                    />
                  )}

                  {resStatus !== "WONT_FIX" && (
                    <Button
                      variant="ghost"
                      size="sm"
                      icon={<MessageSquareReply className="h-3.5 w-3.5" />}
                      label={t("finding.markWontFix")}
                      onClick={() => onResolveFinding(finding.id, "WONT_FIX")}
                    />
                  )}

                  {canMarkFalsePositive && resStatus !== "FALSE_POSITIVE" && (
                    <Button
                    variant="ghost"
                    size="sm"
                    icon={<Flag className="h-3.5 w-3.5" />}
                    label={t("finding.markFp")}
                    onClick={() => onResolveFinding(finding.id, "FALSE_POSITIVE")}
                  />
                )}
              </>
            )}

            {onVerifyFix && finding.file_path && !isResolved && (
              <Button
                variant="ghost"
                size="sm"
                isIconOnly
                icon={<FlaskConical className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
                label={t("v4.autofix.verifyBtn")}
                tooltip={t("v4.autofix.verifyBtn")}
                onClick={() => onVerifyFix(finding.id)}
              />
            )}
            {onEditFinding && isPending && (
              <Button
                variant="ghost"
                size="sm"
                icon={<Pencil className="h-3.5 w-3.5" />}
                label={t("common.edit")}
                onClick={() => {
                  setDraftTitle(finding.title);
                  setDraftBody(finding.body_markdown);
                  setDraftCode(finding.suggested_code || "");
                  setEditing(true);
                }}
              />
            )}
          </div>
          )}
        </>
      )}
    </div>
  );
}

interface DiffReviewPanelProps {
  rawDiff: string;
  findings: ReviewFindingItem[];
  selectedIds: string[];
  viewerLogin?: string;
  hasPersonalPat?: boolean;
  summaryPublished?: boolean;
  publishedByLogin?: string | null;
  publishLanguageHint?: string;
  canMarkFalsePositive: boolean;
  readOnlyPreview?: boolean;
  focusFile?: string | null;
  focusedFindingId?: string | null;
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
  }) => Promise<void>;
  isPublishing: boolean;
  darkTheme: boolean;
}

export function DiffReviewPanel({
  rawDiff,
  findings,
  selectedIds,
  viewerLogin,
  publishLanguageHint,
  canMarkFalsePositive,
  readOnlyPreview = false,
  focusFile,
  focusedFindingId,
  onToggleSelect,
  onSelectBatch,
  onPublishSelected,
  onResolveFinding,
  onEditFinding,
  onCreateManualFinding,
  isPublishing,
}: DiffReviewPanelProps) {
  const { t } = useI18n();
  const [diffMode, setDiffMode] = useState<"split" | "unified">("unified");
  const [scopeMode, setScopeMode] = useState<"focused" | "all">("all");
  const [activeFilePath, setActiveFilePath] = useState<string | null>(null);
  const [viewedFiles, setViewedFiles] = useState<Record<string, boolean>>({});
  const [composerAnchor, setComposerAnchor] = useState<{
    filePath: string;
    lineNumber: number;
  } | null>(null);
  const [manualTitle, setManualTitle] = useState("");
  const [manualBody, setManualBody] = useState("");
  const [manualSeverity, setManualSeverity] = useState<"P0" | "P1" | "P2">("P1");
  const [submittingManual, setSubmittingManual] = useState(false);

  const fileSections = useMemo(() => splitMultiFileDiff(rawDiff), [rawDiff]);

  const findingsByFile = useMemo(() => {
    const map = new Map<string, ReviewFindingItem[]>();
    for (const f of findings) {
      if (!f.file_path) continue;
      const list = map.get(f.file_path) || [];
      list.push(f);
      map.set(f.file_path, list);
    }
    return map;
  }, [findings]);

  const prLevelFindings = useMemo(
    () => findings.filter((f) => !f.file_path),
    [findings]
  );

  useEffect(() => {
    if (focusFile) {
      setActiveFilePath(focusFile);
      const el = document.querySelector(`[data-diff-file="${CSS.escape(focusFile)}"]`);
      el?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, [focusFile]);

  const displayedSections = useMemo(() => {
    if (scopeMode === "focused" && findingsByFile.size > 0) {
      return fileSections.filter((s) => (findingsByFile.get(s.filePath)?.length || 0) > 0);
    }
    return fileSections;
  }, [fileSections, scopeMode, findingsByFile]);

  const pendingIds = useMemo(
    () => findings.filter((f) => f.status === "PENDING").map((f) => f.id),
    [findings]
  );

  const handleSubmitManual = async () => {
    if (!composerAnchor || !onCreateManualFinding || !manualTitle.trim()) return;
    setSubmittingManual(true);
    try {
      await onCreateManualFinding({
        file_path: composerAnchor.filePath,
        line_start: composerAnchor.lineNumber,
        line_end: composerAnchor.lineNumber,
        severity: manualSeverity,
        title: manualTitle.trim(),
        body_markdown: manualBody.trim() || manualTitle.trim(),
      });
      setManualTitle("");
      setManualBody("");
      setComposerAnchor(null);
    } finally {
      setSubmittingManual(false);
    }
  };

  return (
    <div className="relative flex min-h-0 flex-1 overflow-hidden">
      {/* Left Pane: File Tree Navigation */}
      {fileSections.length > 0 && (
        <aside className="hidden w-64 shrink-0 flex-col border-r border-border bg-rail/60 lg:flex">
          <div className="flex items-center justify-between border-b border-border px-3.5 py-2.5">
            <span className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
              <FolderTree className="h-3.5 w-3.5" />
              <span>{t("diff.filesCount", { count: fileSections.length })}</span>
            </span>
            {findingsByFile.size > 0 && (
              <button
                type="button"
                onClick={() =>
                  setScopeMode((m) => (m === "focused" ? "all" : "focused"))
                }
                className="text-[11px] font-medium text-[var(--ai-accent)] hover:underline cursor-pointer"
              >
                {scopeMode === "focused" ? t("diff.scopeAll") : t("diff.scopeFocused")}
              </button>
            )}
          </div>

          <div className="flex-1 space-y-0.5 overflow-y-auto p-2">
            {displayedSections.map((sec) => {
              const fList = findingsByFile.get(sec.filePath) || [];
              const hasP0 = fList.some((f) => f.severity === "P0");
              const isViewed = Boolean(viewedFiles[sec.filePath]);
              const isActive = activeFilePath === sec.filePath;

              return (
                <button
                  key={sec.filePath}
                  type="button"
                  onClick={() => {
                    setActiveFilePath(sec.filePath);
                    const el = document.querySelector(
                      `[data-diff-file="${CSS.escape(sec.filePath)}"]`
                    );
                    el?.scrollIntoView({ behavior: "smooth", block: "start" });
                  }}
                  className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors cursor-pointer ${
                    isActive
                      ? "bg-accent text-foreground font-medium"
                      : "text-muted-foreground hover:bg-accent/60 hover:text-foreground"
                  } ${isViewed ? "opacity-55" : ""}`}
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <FileCode2 className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate font-mono-code">{sec.baseName}</span>
                  </span>
                  <span className="flex shrink-0 items-center gap-1.5 font-mono-code text-[11px] tabular-nums">
                    {fList.length > 0 && (
                      <StatusDot
                        variant={hasP0 ? "error" : "warning"}
                        label={`${fList.length} findings`}
                      />
                    )}
                    {isViewed && <CheckCircle2 className="h-3 w-3 text-[var(--tone-emerald)]" />}
                  </span>
                </button>
              );
            })}
          </div>
        </aside>
      )}

      {/* Center Pane: Astryx CodeDiff Workspace */}
      <div className="flex min-w-0 flex-1 flex-col overflow-y-auto">
        {/* Sticky Diff Toolbar */}
        <div className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-3 border-b border-border bg-background/95 px-5 py-2.5 backdrop-blur-xs">
          <div className="flex items-center gap-2.5">
            {!readOnlyPreview && pendingIds.length > 0 && (
              <Button
                variant="ghost"
                size="sm"
                label={
                  selectedIds.length === pendingIds.length
                    ? t("diff.deselectAll")
                    : t("diff.selectAllInline", { count: pendingIds.length })
                }
                onClick={() =>
                  onSelectBatch(
                    selectedIds.length === pendingIds.length ? [] : pendingIds
                  )
                }
              />
            )}
            <Text type="supporting" color="secondary">
              {t("diff.clickLineHint")}
            </Text>
          </div>

          <div className="flex items-center gap-2">
            <SegmentedControl
              label="Diff View Mode"
              value={diffMode}
              onChange={(val) => setDiffMode(val as "split" | "unified")}
              size="sm"
            >
              <SegmentedControlItem
                value="unified"
                label={t("diff.modeUnified")}
                icon={<Rows3 className="h-3.5 w-3.5" />}
              />
              <SegmentedControlItem
                value="split"
                label={t("diff.modeSplit")}
                icon={<Columns2 className="h-3.5 w-3.5" />}
              />
            </SegmentedControl>
          </div>
        </div>

        {/* PR-Level Findings */}
        {!readOnlyPreview && prLevelFindings.length > 0 && (
          <div className="space-y-3 border-b border-border bg-rail/30 px-6 py-4">
            <Text type="label" display="block">
              {t("diff.prLevelFindings", { count: prLevelFindings.length })}
            </Text>
            {prLevelFindings.map((f) => (
              <FindingCard
                key={f.id}
                finding={f}
                selected={selectedIds.includes(f.id)}
                focused={focusedFindingId === f.id}
                canMarkFalsePositive={canMarkFalsePositive}
                onToggleSelect={() => onToggleSelect(f.id)}
                onResolveFinding={onResolveFinding}
                onEditFinding={onEditFinding}
              />
            ))}
          </div>
        )}

        {/* Native Astryx CodeDiff per file */}
        {displayedSections.length === 0 ? (
          <div className="p-12">
            <EmptyState title={t("diff.empty")} />
          </div>
        ) : (
          <div className="space-y-5 p-5 pb-28">
            {displayedSections.map((sec) => {
              const fileFindings = findingsByFile.get(sec.filePath) || [];
              const patch = sec.hunks[0] || "";
              const findingsByLine = new Map<number, ReviewFindingItem[]>();
              const fileTopFindings: ReviewFindingItem[] = [];

              for (const f of fileFindings) {
                if (f.line_start && f.line_start > 0) {
                  const arr = findingsByLine.get(f.line_start) || [];
                  arr.push(f);
                  findingsByLine.set(f.line_start, arr);
                } else {
                  fileTopFindings.push(f);
                }
              }

              const renderLineAnnotation = (ref: CodeDiffLineRef) => {
                const lineFindings =
                  ref.side === "new" ? findingsByLine.get(ref.lineNumber) || [] : [];
                const isComposerHere =
                  ref.side === "new" &&
                  composerAnchor?.filePath === sec.filePath &&
                  composerAnchor?.lineNumber === ref.lineNumber;

                if (lineFindings.length === 0 && !isComposerHere) return null;

                return (
                  <div className="space-y-3 bg-shell/60 px-4 py-3">
                    {lineFindings.map((f) => (
                      <FindingCard
                        key={f.id}
                        finding={f}
                        compact
                        selected={selectedIds.includes(f.id)}
                        focused={focusedFindingId === f.id}
                        canMarkFalsePositive={canMarkFalsePositive}
                        onToggleSelect={() => onToggleSelect(f.id)}
                        onResolveFinding={onResolveFinding}
                        onEditFinding={onEditFinding}
                      />
                    ))}

                    {isComposerHere && onCreateManualFinding && (
                      <div className="space-y-3 rounded-xl border border-border bg-card p-4">
                        <div className="flex items-center justify-between gap-2">
                          <span className="flex items-center gap-1.5 text-xs font-medium text-foreground">
                            <MessageSquarePlus className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                            <span>
                              {sec.filePath}:L{ref.lineNumber}
                            </span>
                          </span>
                          <SegmentedControl
                            label="Severity"
                            value={manualSeverity}
                            onChange={(v) => setManualSeverity(v as "P0" | "P1" | "P2")}
                            size="sm"
                          >
                            <SegmentedControlItem value="P0" label="P0" />
                            <SegmentedControlItem value="P1" label="P1" />
                            <SegmentedControlItem value="P2" label="P2" />
                          </SegmentedControl>
                        </div>
                        <TextInput
                          label={t("finding.editTitleLabel")}
                          value={manualTitle}
                          onChange={(val) => setManualTitle(val)}
                          placeholder={t("diff.commentTitlePlaceholder")}
                          size="sm"
                          width="100%"
                        />
                        <TextArea
                          label={t("finding.editBodyLabel")}
                          value={manualBody}
                          onChange={(val) => setManualBody(val)}
                          placeholder={t("diff.commentBodyPlaceholder")}
                          rows={3}
                          size="sm"
                          width="100%"
                        />
                        <div className="flex items-center justify-end gap-2">
                          <Button
                            variant="ghost"
                            size="sm"
                            label={t("common.cancel")}
                            onClick={() => setComposerAnchor(null)}
                          />
                          <Button
                            variant="primary"
                            size="sm"
                            isLoading={submittingManual}
                            isDisabled={!manualTitle.trim()}
                            label={t("diff.createCommentBtn")}
                            onClick={() => void handleSubmitManual()}
                          />
                        </div>
                      </div>
                    )}
                  </div>
                );
              };

              return (
                <div
                  key={sec.filePath}
                  data-diff-file={sec.filePath}
                  className="space-y-2.5"
                >
                  {fileTopFindings.length > 0 && !readOnlyPreview && (
                    <div className="space-y-2">
                      {fileTopFindings.map((f) => (
                        <FindingCard
                          key={f.id}
                          finding={f}
                          compact
                          selected={selectedIds.includes(f.id)}
                          focused={focusedFindingId === f.id}
                          canMarkFalsePositive={canMarkFalsePositive}
                          onToggleSelect={() => onToggleSelect(f.id)}
                          onResolveFinding={onResolveFinding}
                          onEditFinding={onEditFinding}
                        />
                      ))}
                    </div>
                  )}

                  <CodeDiff
                    source={{ patch, path: sec.filePath }}
                    language={sec.lang}
                    viewMode={diffMode}
                    changeIndicator="bars"
                    inlineHighlight="word"
                    hasChangeBackground
                    hasLineNumbers
                    collapsible={{ defaultIsOpen: !viewedFiles[sec.filePath] }}
                    renderLineAnnotation={!readOnlyPreview ? renderLineAnnotation : undefined}
                    onLineNumberClick={
                      !readOnlyPreview && onCreateManualFinding
                        ? (ref) => {
                            if (ref.side === "new") {
                              setComposerAnchor({
                                filePath: sec.filePath,
                                lineNumber: ref.lineNumber,
                              });
                            }
                          }
                        : undefined
                    }
                    endContent={
                      <div className="flex items-center gap-2">
                        {fileFindings.length > 0 && (
                          <Badge
                            variant={
                              fileFindings.some((f) => f.severity === "P0")
                                ? "error"
                                : "warning"
                            }
                            label={`${fileFindings.length}`}
                          />
                        )}
                        <Button
                          variant={viewedFiles[sec.filePath] ? "secondary" : "ghost"}
                          size="sm"
                          icon={<Eye className="h-3.5 w-3.5" />}
                          label={t("diff.viewed")}
                          onClick={() =>
                            setViewedFiles((prev) => ({
                              ...prev,
                              [sec.filePath]: !prev[sec.filePath],
                            }))
                          }
                        />
                      </div>
                    }
                  />
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Floating Bottom Publish Bar */}
      {!readOnlyPreview && selectedIds.length > 0 && (
        <div className="surface-floating fixed bottom-5 left-1/2 z-30 flex -translate-x-1/2 flex-wrap items-center gap-3 rounded-2xl border border-[var(--border-strong)] px-4 py-2.5">
          <div className="flex items-center gap-2 text-xs">
            <Badge variant="info" label={String(selectedIds.length)} />
            <span className="font-medium text-foreground">
              {t("diff.selectedCount", { count: selectedIds.length })}
              {viewerLogin ? ` · @${viewerLogin}` : ""}
            </span>
            {publishLanguageHint && (
              <span className="hidden text-muted-foreground sm:inline">
                · {publishLanguageHint}
              </span>
            )}
          </div>

          <div className="flex items-center gap-1.5">
            <Button
              variant="primary"
              size="sm"
              isLoading={isPublishing}
              icon={<Send className="h-3.5 w-3.5" />}
              label={t("trace.dockCommentBtn")}
              onClick={() => onPublishSelected("COMMENT")}
            />
            <Button
              variant="secondary"
              size="sm"
              isDisabled={isPublishing}
              icon={<AlertTriangle className="h-3.5 w-3.5 text-[var(--tone-amber-fg)]" />}
              label={t("diff.requestChanges")}
              onClick={() => onPublishSelected("REQUEST_CHANGES")}
            />
            <Button
              isIconOnly
              variant="ghost"
              size="sm"
              label={t("trace.dockClear")}
              icon={<X className="h-3.5 w-3.5" />}
              onClick={() => onSelectBatch([])}
            />
          </div>
        </div>
      )}
    </div>
  );
}
