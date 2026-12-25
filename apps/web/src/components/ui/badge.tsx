import * as React from "react";
import { cn } from "@/lib/cn";
import type { SemanticTone } from "@/lib/format";

export function StatusDot({
  tone = "neutral",
  pulse = false,
  className,
}: {
  tone?: SemanticTone;
  pulse?: boolean;
  className?: string;
}) {
  const color =
    tone === "emerald"
      ? "bg-[var(--tone-emerald)]"
      : tone === "amber"
        ? "bg-[var(--tone-amber)]"
        : tone === "scarlet"
          ? "bg-[var(--tone-rose)]"
          : tone === "cobalt"
            ? "bg-[var(--tone-blue)]"
            : "bg-muted-foreground/60";

  return (
    <span className={cn("relative inline-flex h-1.5 w-1.5 shrink-0", className)}>
      {pulse && (
        <span
          className={cn(
            "absolute inline-flex h-full w-full animate-ping rounded-full opacity-60",
            color
          )}
        />
      )}
      <span className={cn("relative inline-flex h-1.5 w-1.5 rounded-full", color)} />
    </span>
  );
}

export function QuietBadge({
  tone = "neutral",
  dot = false,
  pulse = false,
  className,
  children,
}: {
  tone?: SemanticTone;
  dot?: boolean;
  pulse?: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  const toneClass =
    tone === "emerald"
      ? "border-[var(--tone-emerald-border)] bg-[var(--tone-emerald-bg)] text-[var(--tone-emerald-fg)]"
      : tone === "amber"
        ? "border-[var(--tone-amber-border)] bg-[var(--tone-amber-bg)] text-[var(--tone-amber-fg)]"
        : tone === "scarlet"
          ? "border-[var(--tone-rose-border)] bg-[var(--tone-rose-bg)] text-[var(--tone-rose-fg)]"
          : tone === "cobalt"
            ? "border-[var(--tone-blue-border)] bg-[var(--tone-blue-bg)] text-[var(--tone-blue-fg)]"
            : "border-border bg-secondary/80 text-muted-foreground";

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-md border px-2 py-0.5 text-xs font-medium leading-tight",
        toneClass,
        className
      )}
    >
      {dot && <StatusDot tone={tone} pulse={pulse} />}
      {children}
    </span>
  );
}
