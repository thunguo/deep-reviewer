"use client";

import { CheckCircle2, XCircle } from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Section } from "@astryxdesign/core/Section";
import { Text } from "@astryxdesign/core/Text";
import { rubricPassed } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import type { RubricEvaluationItem } from "@/lib/types";

interface CopilotRubricViewProps {
  scorecard?: Record<string, number>;
  rubricEvaluations: RubricEvaluationItem[];
}

export function CopilotRubricView({
  scorecard,
  rubricEvaluations,
}: CopilotRubricViewProps) {
  const { t } = useI18n();
  const scoreEntries = Object.entries(scorecard || {}).filter(
    ([, v]) => typeof v === "number" && Number.isFinite(v)
  );

  if (scoreEntries.length === 0 && rubricEvaluations.length === 0) {
    return (
      <div className="flex flex-1 items-center justify-center p-8">
        <EmptyState title={t("v32.copilot.rubricEmpty")} isCompact />
      </div>
    );
  }

  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      {/* Dimension Scorecard */}
      {scoreEntries.length > 0 && (
        <Section variant="transparent" dividers={["bottom"]} padding={4}>
          <div className="space-y-2.5">
            <Text type="label" color="secondary" display="block">
              {t("v32.copilot.rubricScorecard")}
            </Text>
            <div className="grid grid-cols-2 gap-2.5">
              {scoreEntries.map(([dim, rawScore]) => {
                const maxVal = rawScore > 10 ? 100 : 10;
                const pct = Math.max(
                  0,
                  Math.min(100, Math.round((rawScore / maxVal) * 100))
                );
                return (
                  <div
                    key={dim}
                    className="space-y-1.5 rounded-lg border border-border/70 bg-rail/30 px-3 py-2"
                  >
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="truncate capitalize text-muted-foreground">
                        {dim.replace(/_/g, " ")}
                      </span>
                      <span className="font-mono-code font-semibold tabular-nums text-foreground">
                        {rawScore}
                      </span>
                    </div>
                    <div className="h-1 w-full overflow-hidden rounded-full bg-secondary">
                      <div
                        className="h-full rounded-full bg-foreground/75"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </Section>
      )}

      {/* Rubric Evaluation Iterations */}
      <div className="divide-y divide-border/70 px-4 py-1">
        {rubricEvaluations.map((ev, idx) => {
          const ok = rubricPassed(ev.result);
          return (
            <div key={`${ev.iteration}-${idx}`} className="space-y-2 py-3.5">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs font-semibold text-foreground">
                  {ok ? (
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--tone-emerald-fg)]" />
                  ) : (
                    <XCircle className="h-4 w-4 shrink-0 text-[var(--tone-rose-fg)]" />
                  )}
                  <span className="tabular-nums">
                    {`${t("trace.rubricHeading")} #${ev.iteration}`}
                  </span>
                </div>
                <Badge
                  variant={ok ? "success" : "error"}
                  label={ev.result}
                />
              </div>

              {ev.explanation && (
                <p className="text-xs leading-relaxed text-muted-foreground">
                  {ev.explanation}
                </p>
              )}

              {ev.criteria && ev.criteria.length > 0 && (
                <div className="space-y-1.5 border-t border-border/60 pt-2">
                  {ev.criteria.map((c, cIdx) => (
                    <div
                      key={`${c.name}-${cIdx}`}
                      className="flex items-start gap-2 text-[11.5px] leading-relaxed text-muted-foreground"
                    >
                      {c.passed ? (
                        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--tone-emerald-fg)]" />
                      ) : (
                        <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--tone-rose-fg)]" />
                      )}
                      <div>
                        <span className="font-medium text-foreground">
                          {c.name}
                        </span>
                        {c.gap ? ` — ${c.gap}` : ""}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
