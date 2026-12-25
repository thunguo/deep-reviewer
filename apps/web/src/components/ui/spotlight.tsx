"use client";

import * as React from "react";
import { motion } from "motion/react";
import { cn } from "@/lib/cn";

/**
 * Subtle Aceternity / ReactBits monochrome radial spotlight wash for hero surfaces.
 */
export function AmbientSpotlight({ className }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        "pointer-events-none absolute inset-x-0 top-0 h-[420px] overflow-hidden",
        className
      )}
    >
      <div
        className="mx-auto h-[380px] w-[760px] -translate-y-1/2 rounded-full opacity-[0.11] blur-3xl dark:opacity-[0.09]"
        style={{
          background:
            "radial-gradient(closest-side, var(--foreground) 0%, transparent 72%)",
        }}
      />
    </div>
  );
}

/**
 * Interactive pointer-tracking subtle spotlight card (inspired by 21st.dev & ReactBits).
 */
export function SpotlightCard({
  className,
  children,
}: {
  className?: string;
  children: React.ReactNode;
}) {
  const [pos, setPos] = React.useState<{ x: number; y: number; visible: boolean }>({
    x: 0,
    y: 0,
    visible: false,
  });

  return (
    <div
      onMouseMove={(e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        setPos({ x: e.clientX - rect.left, y: e.clientY - rect.top, visible: true });
      }}
      onMouseLeave={() => setPos((p) => ({ ...p, visible: false }))}
      className={cn(
        "relative overflow-hidden rounded-xl border border-border bg-card transition-colors duration-200 hover:border-[var(--border-strong)]",
        className
      )}
    >
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 transition-opacity duration-300"
        style={{
          opacity: pos.visible ? 1 : 0,
          background: `radial-gradient(280px circle at ${pos.x}px ${pos.y}px, rgba(160, 160, 175, 0.08), transparent 65%)`,
        }}
      />
      <div className="relative">{children}</div>
    </div>
  );
}

/**
 * transitions.dev / 21st.dev spring-gliding segmented pill tabs using Framer Motion layoutId.
 */
export interface SpringTabOption<T extends string> {
  id: T;
  label: string;
  count?: number;
  icon?: React.ReactNode;
}

export function SpringTabs<T extends string>({
  layoutId,
  value,
  onChange,
  options,
  variant = "pill",
  className,
}: {
  layoutId: string;
  value: T;
  onChange: (next: T) => void;
  options: SpringTabOption<T>[];
  variant?: "pill" | "underline";
  className?: string;
}) {
  return (
    <div
      className={cn(
        variant === "pill"
          ? "inline-flex items-center gap-0.5 rounded-lg border border-border bg-muted/70 p-0.5"
          : "inline-flex items-center gap-1",
        className
      )}
      role="tablist"
    >
      {options.map((opt) => {
        const active = opt.id === value;
        return (
          <button
            key={opt.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(opt.id)}
            className={cn(
              "relative inline-flex items-center gap-1.5 whitespace-nowrap font-medium transition-colors cursor-pointer select-none",
              variant === "pill"
                ? "h-7 rounded-md px-3 text-[13px]"
                : "h-11 px-3 text-[13.5px]",
              active ? "text-foreground" : "text-muted-foreground hover:text-foreground"
            )}
          >
            {active && variant === "pill" && (
              <motion.span
                layoutId={layoutId}
                transition={{ type: "spring", stiffness: 520, damping: 38 }}
                className="absolute inset-0 rounded-md bg-background shadow-xs"
              />
            )}
            {active && variant === "underline" && (
              <motion.span
                layoutId={layoutId}
                transition={{ type: "spring", stiffness: 520, damping: 38 }}
                className="absolute inset-x-2 bottom-0 h-[1.5px] rounded-full bg-foreground"
              />
            )}
            <span className="relative z-10 inline-flex items-center gap-1.5">
              {opt.icon}
              <span>{opt.label}</span>
              {typeof opt.count === "number" && (
                <span className="font-mono-code tabular-nums text-xs text-muted-foreground">
                  {opt.count}
                </span>
              )}
            </span>
          </button>
        );
      })}
    </div>
  );
}
