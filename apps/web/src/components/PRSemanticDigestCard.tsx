"use client";

import {
  Compass,
  EyeOff,
  FileCode2,
  Layers,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Heading } from "@astryxdesign/core/Heading";
import { Text } from "@astryxdesign/core/Text";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { useI18n, type I18nKey } from "@/lib/i18n";
import type { PRSemanticDigest } from "@/lib/types";

const SCOPE_META: Record<
  string,
  { key: I18nKey; variant: "success" | "info" | "warning" | "error" | "neutral" }
> = {
  bugfix: { key: "digest.scope.bugfix", variant: "warning" },
  feature: { key: "digest.scope.feature", variant: "info" },
  refactor: { key: "digest.scope.refactor", variant: "info" },
  perf: { key: "digest.scope.perf", variant: "success" },
  benchmark: { key: "digest.scope.benchmark", variant: "info" },
  test: { key: "digest.scope.test", variant: "success" },
  docs: { key: "digest.scope.docs", variant: "neutral" },
  ci: { key: "digest.scope.ci", variant: "neutral" },
  chore: { key: "digest.scope.chore", variant: "neutral" },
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
    <section className="rounded-xl bg-card p-5 ring-1 ring-border/60">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-border/60 pb-3">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-[var(--ai-accent)]" />
          <Heading level={5} weight="semibold">
            {t("digest.title")}
          </Heading>
          {hasContent && (
            <Badge variant={scopeMeta.variant} label={t(scopeMeta.key)} />
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <Tooltip content={t("digest.internalOnlyTooltip")}>
            <span className="inline-flex items-center gap-1 rounded-md bg-secondary/70 px-2 py-0.5 text-[11px] text-muted-foreground">
              <EyeOff className="h-3 w-3" />
              <span>{t("digest.internalOnly")}</span>
            </span>
          </Tooltip>

          {onRefresh && (
            <Button
              size="sm"
              variant="ghost"
              isIconOnly
              label={t("digest.refreshAria")}
              tooltip={t("digest.refreshTooltip")}
              isDisabled={isLoading}
              icon={<RefreshCw className={`h-3.5 w-3.5 ${isLoading ? "animate-spin" : ""}`} />}
              onClick={onRefresh}
            />
          )}
        </div>
      </div>

      {isLoading ? (
        <div className="flex items-center gap-2.5 py-2 text-xs text-muted-foreground">
          <span className="h-2 w-2 animate-pulse rounded-full bg-[var(--ai-accent)]" />
          <Text type="supporting" color="secondary" size="sm">
            {t("digest.loading")}
          </Text>
        </div>
      ) : (
        <div className="space-y-4">
          {digest?.intent && (
            <div className="space-y-1.5">
              <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Compass className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                <span>{t("digest.intent")}</span>
              </div>
              <p className="text-[13.5px] leading-relaxed text-foreground">
                {digest.intent}
              </p>
            </div>
          )}

          {digest?.changes && digest.changes.length > 0 && (
            <div className="space-y-2">
              <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Layers className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                <span>{t("digest.changes")}</span>
              </div>
              <ul className="space-y-2">
                {digest.changes.map((item, idx) => (
                  <li
                    key={`${item.area}-${idx}`}
                    className="rounded-lg bg-rail/55 px-3.5 py-2.5"
                  >
                    <div className="flex items-start gap-2.5">
                      <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-secondary font-mono-code text-[11px] font-semibold text-foreground">
                        {idx + 1}
                      </span>
                      <div className="min-w-0 flex-1 space-y-1.5">
                        <div className="text-[13px] leading-snug text-foreground">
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
                                  className="inline-flex cursor-pointer items-center gap-1 rounded-md bg-background/80 px-2 py-0.5 font-mono-code text-[11px] text-muted-foreground ring-1 ring-border/60 transition-colors hover:text-foreground"
                                >
                                  <FileCode2 className="h-3 w-3 shrink-0" />
                                  <span>{shortName}</span>
                                </button>
                              ) : (
                                <span
                                  key={fp}
                                  title={fp}
                                  className="inline-flex items-center gap-1 rounded-md bg-background/80 px-2 py-0.5 font-mono-code text-[11px] text-muted-foreground ring-1 ring-border/60"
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

          {digest?.impact_note && (
            <div className="rounded-lg bg-secondary/45 px-3.5 py-2 text-[12.5px] leading-relaxed text-muted-foreground">
              {digest.impact_note}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
