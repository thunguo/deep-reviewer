"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Archive,
  Check,
  FlaskConical,
  Pickaxe,
  RotateCcw,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import {
  SegmentedControl,
  SegmentedControlItem,
} from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useNotify } from "@/lib/notify";
import type { TeamMemoryEntryItem } from "@/lib/types";

interface TeamMemoryPanelProps {
  repoId: string;
  onPromotedCheckYaml?: (newChecksYaml: string) => void;
  onMemorySynced?: () => void;
}

type MemoryStatusTab = "PROPOSED" | "ACTIVE" | "PROMOTED_TO_CHECK" | "ARCHIVED";

export function TeamMemoryPanel({
  repoId,
  onPromotedCheckYaml,
  onMemorySynced,
}: TeamMemoryPanelProps) {
  const { t } = useI18n();
  const notify = useNotify();
  const [entries, setEntries] = useState<TeamMemoryEntryItem[]>([]);
  const [counts, setCounts] = useState({
    proposed: 0,
    active: 0,
    promoted: 0,
    archived: 0,
  });
  const [loading, setLoading] = useState(false);
  const [mining, setMining] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [statusTab, setStatusTab] = useState<MemoryStatusTab>("PROPOSED");

  // Promotion Dry-Run Dialog State
  const [promoteEntry, setPromoteEntry] = useState<TeamMemoryEntryItem | null>(
    null
  );
  const [promoteYaml, setPromoteYaml] = useState("");
  const [previewing, setPreviewing] = useState(false);
  const [promoting, setPromoting] = useState(false);
  const [previewResult, setPreviewResult] = useState<{
    valid_yaml: boolean;
    validation_error: string | null;
    parsed_rule_id: string | null;
    prs_scanned: number;
    matched_prs_count: number;
    total_matches: number;
    sample_matches: {
      pr_number: number;
      pr_title: string;
      file_path: string;
      line: number;
      title: string;
    }[];
  } | null>(null);

  const loadEntries = useCallback(async () => {
    if (!repoId) return;
    setLoading(true);
    try {
      const res = await api.listTeamMemoryEntries(repoId);
      setEntries(res.entries || []);
      setCounts(
        res.counts || { proposed: 0, active: 0, promoted: 0, archived: 0 }
      );
    } catch {
      setEntries([]);
    } finally {
      setLoading(false);
    }
  }, [repoId]);

  useEffect(() => {
    void loadEntries();
  }, [loadEntries]);

  const filtered = useMemo(
    () => entries.filter((e) => e.status === statusTab),
    [entries, statusTab]
  );

  const handleMine = async () => {
    setMining(true);
    try {
      const res = await api.mineMergedPrsForMemory(repoId);
      notify.success(t("v5.memory.minedToast", { count: res.mined_count }), {
        uniqueID: "memory-mine",
      });
      await loadEntries();
      setStatusTab("PROPOSED");
    } catch (err) {
      notify.error(err instanceof Error ? err.message : "Mining failed");
    } finally {
      setMining(false);
    }
  };

  const handleReviewAction = async (
    entryId: string,
    action: "approve" | "archive" | "reopen"
  ) => {
    setBusyId(entryId);
    try {
      const res = await api.reviewTeamMemoryEntry(repoId, entryId, { action });
      if (action === "approve") {
        notify.success(
          t("v5.memory.approvedToast", { chars: res.rendered_agents_md_chars })
        );
      } else if (action === "archive") {
        notify.success(t("v5.memory.archivedToast"));
      }
      await loadEntries();
      onMemorySynced?.();
    } catch (err) {
      notify.error(err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusyId(null);
    }
  };

  const openPromoteDialog = (entry: TeamMemoryEntryItem) => {
    setPromoteEntry(entry);
    setPromoteYaml(entry.candidate_check_yaml || "");
    setPreviewResult(null);
  };

  const handleRunDryRun = async () => {
    if (!promoteEntry) return;
    setPreviewing(true);
    try {
      const res = await api.previewMemoryPromotion(
        repoId,
        promoteEntry.id,
        promoteYaml
      );
      setPreviewResult(res);
      if (res.valid_yaml && res.normalized_rule_yaml) {
        setPromoteYaml(res.normalized_rule_yaml);
      }
    } catch (err) {
      notify.error(err instanceof Error ? err.message : "Dry-run failed");
    } finally {
      setPreviewing(false);
    }
  };

  const handleConfirmPromote = async () => {
    if (!promoteEntry) return;
    setPromoting(true);
    try {
      const res = await api.promoteMemoryToCheck(
        repoId,
        promoteEntry.id,
        promoteYaml
      );
      notify.success(
        t("v5.memory.promotedToast", { id: res.promoted_check_id })
      );
      onPromotedCheckYaml?.(res.checks_yaml);
      onMemorySynced?.();
      setPromoteEntry(null);
      await loadEntries();
      setStatusTab("PROMOTED_TO_CHECK");
    } catch (err) {
      notify.error(err instanceof Error ? err.message : "Promotion failed");
    } finally {
      setPromoting(false);
    }
  };

  const kindBadge = (kind: string) => {
    if (kind === "suppress_fp") return <Badge variant="warning" label="FP Guard" />;
    if (kind === "security_invariant")
      return <Badge variant="error" label="Security" />;
    return <Badge variant="info" label="Convention" />;
  };

  return (
    <div
      data-team-memory-panel="true"
      className="space-y-4 rounded-xl border border-border bg-card p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-[var(--ai-accent)]" />
            <Text type="label" weight="semibold">
              {t("v5.memory.title")}
            </Text>
          </div>
          <p className="text-xs leading-relaxed text-muted-foreground">
            {t("v5.memory.subtitle")}
          </p>
        </div>
        <Button
          size="sm"
          variant="secondary"
          label={t("v5.memory.mineBtn")}
          icon={<Pickaxe className="h-3.5 w-3.5" />}
          isLoading={mining}
          onClick={() => void handleMine()}
        />
      </div>

      <SegmentedControl
        label="Memory Status"
        size="sm"
        value={statusTab}
        onChange={(v) => setStatusTab(v as MemoryStatusTab)}
      >
        <SegmentedControlItem
          value="PROPOSED"
          label={t("v5.memory.tabProposed", { count: counts.proposed })}
        />
        <SegmentedControlItem
          value="ACTIVE"
          label={t("v5.memory.tabActive", { count: counts.active })}
        />
        <SegmentedControlItem
          value="PROMOTED_TO_CHECK"
          label={t("v5.memory.tabPromoted", { count: counts.promoted })}
        />
        <SegmentedControlItem
          value="ARCHIVED"
          label={t("v5.memory.tabArchived", { count: counts.archived })}
        />
      </SegmentedControl>

      {filtered.length === 0 ? (
        <div className="py-4">
          <EmptyState
            title={loading ? t("brand.loading") : t("v5.memory.empty")}
          />
        </div>
      ) : (
        <div className="divide-y divide-border/70 rounded-lg border border-border/80 bg-background">
          {filtered.map((entry) => (
            <div
              key={entry.id}
              className="flex flex-wrap items-start justify-between gap-3 px-3.5 py-3 text-xs"
            >
              <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  {kindBadge(entry.kind)}
                  <span className="font-medium text-foreground">
                    {entry.title}
                  </span>
                  <span className="rounded bg-secondary/70 px-1.5 py-0.5 font-mono-code text-[10.5px] text-muted-foreground">
                    {entry.path_glob}
                  </span>
                  <Badge
                    variant="neutral"
                    label={t("v5.memory.evidenceCount", {
                      count: entry.evidence_count,
                    })}
                  />
                  {entry.promoted_check_id && (
                    <Badge
                      variant="success"
                      label={`check: ${entry.promoted_check_id}`}
                    />
                  )}
                </div>
                <p className="text-[12px] leading-relaxed text-muted-foreground">
                  {entry.rule_summary}
                </p>
              </div>

              <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                {entry.status === "PROPOSED" && (
                  <Button
                    size="sm"
                    variant="primary"
                    label={t("v5.memory.approveBtn")}
                    icon={<Check className="h-3.5 w-3.5" />}
                    isLoading={busyId === entry.id}
                    onClick={() => void handleReviewAction(entry.id, "approve")}
                  />
                )}
                {(entry.status === "PROPOSED" || entry.status === "ACTIVE") &&
                  entry.kind !== "suppress_fp" && (
                    <Button
                      size="sm"
                      variant="secondary"
                      label={t("v5.memory.promoteBtn")}
                      icon={<FlaskConical className="h-3.5 w-3.5 text-[var(--ai-accent)]" />}
                      onClick={() => openPromoteDialog(entry)}
                    />
                  )}
                {entry.status !== "ARCHIVED" ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    label={t("v5.memory.archiveBtn")}
                    icon={<Archive className="h-3.5 w-3.5" />}
                    isLoading={busyId === entry.id}
                    onClick={() => void handleReviewAction(entry.id, "archive")}
                  />
                ) : (
                  <Button
                    size="sm"
                    variant="ghost"
                    label={t("v5.memory.reopenBtn")}
                    icon={<RotateCcw className="h-3.5 w-3.5" />}
                    isLoading={busyId === entry.id}
                    onClick={() => void handleReviewAction(entry.id, "reopen")}
                  />
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Dry-Run Preview & Promote to $0 checks.yaml Dialog */}
      <Dialog
        isOpen={Boolean(promoteEntry)}
        onOpenChange={(next) => {
          if (!next) setPromoteEntry(null);
        }}
        width={620}
        padding={5}
      >
        <div className="space-y-4">
          <DialogHeader title={t("v5.memory.promoteDialogTitle")} />
          <TextArea
            label={t("v5.memory.promoteYamlLabel")}
            value={promoteYaml}
            onChange={setPromoteYaml}
            rows={10}
            size="sm"
            width="100%"
          />

          {previewResult && (
            <div className="space-y-2">
              {!previewResult.valid_yaml ? (
                <Banner
                  status="error"
                  title={previewResult.validation_error || "Invalid YAML"}
                />
              ) : (
                <Banner
                  status="info"
                  title={t("v5.memory.dryRunSummary", {
                    prs: previewResult.prs_scanned,
                    matched: previewResult.matched_prs_count,
                    total: previewResult.total_matches,
                  })}
                />
              )}
              {previewResult.sample_matches.length > 0 && (
                <div className="max-h-36 space-y-1 overflow-y-auto rounded-lg border border-border/70 bg-secondary/30 p-2.5 font-mono-code text-[11px]">
                  {previewResult.sample_matches.map((m, i) => (
                    <div key={`${m.pr_number}-${m.line}-${i}`} className="truncate">
                      #{m.pr_number} · {m.file_path}:L{m.line} — {m.title}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="flex items-center justify-between gap-2 pt-1">
            <Button
              size="sm"
              variant="secondary"
              label={t("v5.memory.runDryRunBtn")}
              icon={<FlaskConical className="h-3.5 w-3.5" />}
              isLoading={previewing}
              onClick={() => void handleRunDryRun()}
            />
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="ghost"
                label={t("common.cancel")}
                onClick={() => setPromoteEntry(null)}
              />
              <Button
                size="sm"
                variant="primary"
                label={t("v5.memory.confirmPromoteBtn")}
                icon={<ShieldCheck className="h-3.5 w-3.5" />}
                isLoading={promoting}
                isDisabled={!promoteYaml.trim()}
                onClick={() => void handleConfirmPromote()}
              />
            </div>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
