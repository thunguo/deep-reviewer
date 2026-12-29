"use client";

import {
  Compass,
  EyeOff,
  FileCode2,
  Layers,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import { useI18n, type I18nKey } from "@/lib/i18n";
import type { PRSemanticDigest } from "@/lib/types";
import { MatrixLoader } from "@/components/beautifului/primitives";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/primitives";

const SCOPE_META: Record<
  string,
  { key: I18nKey; tone: "emerald" | "cobalt" | "amber" | "scarlet" | "neutral" }
> = {
  bugfix: { key: "digest.scope.bugfix", tone: "amber" },
  feature: { key: "digest.scope.feature", tone: "cobalt" },
  refactor: { key: "digest.scope.refactor", tone: "cobalt" },
  perf: { key: "digest.scope.perf", tone: "emerald" },
  benchmark: { key: "digest.scope.benchmark", tone: "cobalt" },
  test: { key: "digest.scope.test", tone: "emerald" },
  docs: { key: "digest.scope.docs", tone: "neutral" },
  ci: { key: "digest.scope.ci", tone: "neutral" },
  chore: { key: "digest.scope.chore", tone: "neutral" },
};

interface PRSemanticDigestCardProps {
  digest?: PRSemanticDigest | null;
  isRefreshing?: boolean;
  onRefresh?: () => void;
  onJumpToFile?: (filePath: string) => void;
}

export function PRSemanticDigestCard({
  digest,
  isRefreshing = false,
  onRefresh,
  onJumpToFile,
}: PRSemanticDigestCardProps) {
  const { t } = useI18n();
  const isLoading = isRefreshing || digest?.status === "RUNNING";
  const hasContent = Boolean(
    digest &&
      digest.status === "COMPLETED" &&
      (digest.intent || (digest.changes && digest.changes.length > 0))
  );

  if (!isLoading && !hasContent) {
    return null;
  }

  const scopeMeta = SCOPE_META[digest?.scope_tag || "chore"] || SCOPE_META.chore;

  return (
    <section className="surface-card rounded-xl border-[var(--ai-accent-border)]/70 p-5">
      {/* Header: Title + Scope Pill + Internal-Only Boundary Indicator */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-[var(--ai-accent)]" />
          <h2 className="text-[15px] font-semibold text-foreground">
            {t("digest.title")}
          </h2>
          {hasContent && (
            <QuietBadge tone={scopeMeta.tone}>{t(scopeMeta.key)}</QuietBadge>
          )}
        </div>

        <div className="flex items-center gap-2">
          <Tooltip content={t("digest.internalOnlyTooltip")}>
            <span className="inline-flex items-center gap-1 rounded-md bg-secondary/70 px-2 py-0.5 text-[11px] text-muted-foreground">
              <EyeOff className="h-3 w-3" />
              <span>{t("digest.internalOnly")}</span>
            </span>
          </Tooltip>

          {onRefresh && (
            <Tooltip content={t("digest.refreshTooltip")}>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="h-7 w-7"
                disabled={isLoading}
                onClick={onRefresh}
                aria-label={t("digest.refreshAria")}
              >
                <RefreshCw className={`h-3.5 w-3.5 ${isLoading ? "animate-spin" : ""}`} />
              </Button>
            </Tooltip>
          )}
        </div>
      </div>

      {isLoading ? (
        <div className="py-3">
          <MatrixLoader label={t("digest.loading")} />
        </div>
      ) : (
        <div className="space-y-4">
          {/* 1. Why: Intent */}
          {digest?.intent && (
            <div className="space-y-1.5">
              <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Compass className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                <span>{t("digest.intent")}</span>
              </div>
              <p className="text-[14px] leading-relaxed text-foreground">
                {digest.intent}
              </p>
            </div>
          )}

          {/* 2. What: Semantic Changes */}
          {digest?.changes && digest.changes.length > 0 && (
            <div className="space-y-2">
              <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Layers className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                <span>{t("digest.changes")}</span>
              </div>
              <ul className="space-y-2.5">
                {digest.changes.map((item, idx) => (
                  <li
                    key={`${item.area}-${idx}`}
                    className="rounded-lg border border-border/75 bg-muted/25 px-3.5 py-2.5"
                  >
                    <div className="flex items-start gap-2.5">
                      <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-[var(--ai-accent-soft)] font-mono-code text-[11px] font-semibold text-[var(--ai-accent)]">
                        {idx + 1}
                      </span>
                      <div className="min-w-0 flex-1 space-y-1.5">
                        <div className="text-[13.5px] leading-snug text-foreground">
                          <span className="mr-1.5 font-mono-code text-xs font-semibold text-foreground/90">
                            {item.area}
                          </span>
                          <span className="text-foreground/90">{item.summary}</span>
                        </div>
                        {item.files && item.files.length > 0 && (
                          <div className="flex flex-wrap gap-1.5">
                            {item.files.map((fp) => {
                              const shortName = fp.split("/").pop() || fp;
                              return onJumpToFile ? (
                                <button
                                  key={fp}
                                  type="button"
                                  onClick={() => onJumpToFile(fp)}
                                  title={t("digest.jumpDiff", { file: fp })}
                                  className="inline-flex items-center gap-1 rounded-md border border-border bg-background/80 px-2 py-0.5 font-mono-code text-[11px] text-muted-foreground transition-colors hover:border-[var(--ai-accent-border)] hover:text-foreground cursor-pointer"
                                >
                                  <FileCode2 className="h-3 w-3 shrink-0" />
                                  <span>{shortName}</span>
                                </button>
                              ) : (
                                <span
                                  key={fp}
                                  title={fp}
                                  className="inline-flex items-center gap-1 rounded-md border border-border bg-background/80 px-2 py-0.5 font-mono-code text-[11px] text-muted-foreground"
                                >
                                  <FileCode2 className="h-3 w-3 shrink-0" />
                                  <span>{shortName}</span>
                                </span>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* 3. Impact Note */}
          {digest?.impact_note && (
            <div className="rounded-lg border border-border/70 bg-secondary/45 px-3.5 py-2 text-[12.5px] leading-relaxed text-muted-foreground">
              {digest.impact_note}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
