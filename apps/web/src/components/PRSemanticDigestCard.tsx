"use client";

import {
  Compass,
  EyeOff,
  FileCode2,
  Layers,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import type { PRSemanticDigest } from "@/lib/types";
import { MatrixLoader } from "@/components/beautifului/primitives";
import { QuietBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/primitives";

const SCOPE_LABELS: Record<
  string,
  { label: string; tone: "emerald" | "cobalt" | "amber" | "scarlet" | "neutral" }
> = {
  bugfix: { label: "缺陷修复", tone: "amber" },
  feature: { label: "功能增强", tone: "cobalt" },
  refactor: { label: "代码重构", tone: "cobalt" },
  perf: { label: "性能优化", tone: "emerald" },
  benchmark: { label: "性能基准", tone: "cobalt" },
  test: { label: "测试补充", tone: "emerald" },
  docs: { label: "文档更新", tone: "neutral" },
  ci: { label: "CI / 构建", tone: "neutral" },
  chore: { label: "工程维护", tone: "neutral" },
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
  const isLoading = isRefreshing || digest?.status === "RUNNING";
  const hasContent = Boolean(
    digest &&
      digest.status === "COMPLETED" &&
      (digest.intent || (digest.changes && digest.changes.length > 0))
  );

  if (!isLoading && !hasContent) {
    return null;
  }

  const scopeMeta = SCOPE_LABELS[digest?.scope_tag || "chore"] || SCOPE_LABELS.chore;

  return (
    <section className="surface-card rounded-xl border-[var(--ai-accent-border)]/70 p-5">
      {/* Header: Title + Scope Pill + Internal-Only Boundary Indicator */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-[var(--ai-accent)]" />
          <h2 className="text-[15px] font-semibold text-foreground">AI 变更导读</h2>
          {hasContent && <QuietBadge tone={scopeMeta.tone}>{scopeMeta.label}</QuietBadge>}
        </div>

        <div className="flex items-center gap-2">
          <Tooltip content="该语义导读仅在平台内辅助维护者快速理解 PR 意图与改动，绝不会随 Review 提交到 GitHub">
            <span className="inline-flex items-center gap-1 rounded-md bg-secondary/70 px-2 py-0.5 text-[11px] text-muted-foreground">
              <EyeOff className="h-3 w-3" />
              <span>仅内部参考</span>
            </span>
          </Tooltip>

          {onRefresh && (
            <Tooltip content="重新提炼修改意图与核心改动">
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="h-7 w-7"
                disabled={isLoading}
                onClick={onRefresh}
                aria-label="刷新变更导读"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${isLoading ? "animate-spin" : ""}`} />
              </Button>
            </Tooltip>
          )}
        </div>
      </div>

      {isLoading ? (
        <div className="py-3">
          <MatrixLoader label="正在提炼 PR 修改意图与核心改动..." />
        </div>
      ) : (
        <div className="space-y-4">
          {/* 1. Why: Intent */}
          {digest?.intent && (
            <div className="space-y-1.5">
              <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Compass className="h-3.5 w-3.5 text-[var(--ai-accent)]" />
                <span>修改意图</span>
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
                <span>核心改动</span>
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
                                  title={`跳转到 Diff: ${fp}`}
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
