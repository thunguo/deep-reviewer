"use client";

import React, { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, Copy } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

/**
 * Transitions.dev copy-to-clipboard blur-scale morph button.
 */
export function MorphCopyButton({
  text,
  label,
  copiedLabel,
  className,
  onCopied,
}: {
  text: string;
  label?: string;
  copiedLabel?: string;
  className?: string;
  onCopied?: () => void;
}) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const effectiveLabel = label ?? t("common.copy");
  const effectiveCopiedLabel = copiedLabel ?? t("common.copied");

  const handleCopy = () => {
    navigator.clipboard?.writeText(text);
    setCopied(true);
    onCopied?.();
    setTimeout(() => setCopied(false), 1700);
  };

  return (
    <button
      type="button"
      onClick={handleCopy}
      className={cn(
        "inline-flex h-6 items-center gap-1.5 rounded-md border border-border bg-secondary/70 px-2 text-[11px] font-medium text-muted-foreground transition-all duration-150 hover:border-[var(--border-strong)] hover:text-foreground active:scale-[0.97] cursor-pointer select-none",
        copied && "border-[var(--tone-emerald-border)] bg-[var(--tone-emerald-bg)] text-[var(--tone-emerald-fg)]",
        className
      )}
    >
      <span className="relative flex h-3.5 w-3.5 items-center justify-center">
        <Copy
          className={cn(
            "absolute h-3 w-3 transition-all duration-200",
            copied ? "scale-50 opacity-0 blur-[2px]" : "scale-100 opacity-100 blur-0"
          )}
        />
        <Check
          className={cn(
            "absolute h-3 w-3 transition-all duration-200",
            copied ? "scale-100 opacity-100 blur-0" : "scale-50 opacity-0 blur-[2px]"
          )}
        />
      </span>
      <span className="whitespace-nowrap">
        {copied ? effectiveCopiedLabel : effectiveLabel}
      </span>
    </button>
  );
}

/**
 * Renders single-line titles that contain backticked identifiers (`*serr.SeataError`)
 * as crisp tactile code pills instead of raw literal backticks.
 */
export function InlineCodeTitle({
  text,
  className,
}: {
  text: string;
  className?: string;
}) {
  const parts = text.split(/(`[^`]+`)/g);
  return (
    <span className={className}>
      {parts.map((part, idx) => {
        if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
          return (
            <code
              key={idx}
              className="mx-0.5 rounded-[5px] border border-border bg-secondary/90 px-1.5 py-0.5 font-mono-code text-[0.9em] font-medium text-foreground [overflow-wrap:anywhere]"
            >
              {part.slice(1, -1)}
            </code>
          );
        }
        return <React.Fragment key={idx}>{part}</React.Fragment>;
      })}
    </span>
  );
}

/**
 * Production GFM Markdown renderer for AI review summaries, findings, and conflict guides.
 */
export function RichMarkdown({
  content,
  className,
}: {
  content: string;
  className?: string;
}) {
  if (!content?.trim()) return null;

  return (
    <div className={cn("space-y-2.5 text-[13.5px] leading-relaxed text-muted-foreground", className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children }) => (
            <h3 className="mt-3 text-[15px] font-semibold tracking-[-0.015em] text-foreground first:mt-0">
              {children}
            </h3>
          ),
          h2: ({ children }) => (
            <h4 className="mt-3 text-[13.5px] font-semibold tracking-[-0.01em] text-foreground first:mt-0">
              {children}
            </h4>
          ),
          h3: ({ children }) => (
            <h5 className="mt-2.5 text-[13px] font-semibold text-foreground first:mt-0">
              {children}
            </h5>
          ),
          p: ({ children }) => <p className="leading-relaxed">{children}</p>,
          strong: ({ children }) => (
            <strong className="font-semibold text-foreground">{children}</strong>
          ),
          ul: ({ children }) => (
            <ul className="ml-4 list-disc space-y-1 marker:text-muted-foreground/70">
              {children}
            </ul>
          ),
          ol: ({ children }) => (
            <ol className="ml-4 list-decimal space-y-1 marker:text-muted-foreground/70">
              {children}
            </ol>
          ),
          li: ({ children }) => <li className="pl-0.5">{children}</li>,
          blockquote: ({ children }) => (
            <blockquote className="rounded-lg border border-border bg-secondary/40 px-3 py-2 text-xs text-foreground/90">
              {children}
            </blockquote>
          ),
          table: ({ children }) => (
            <div className="overflow-x-auto rounded-lg border border-border">
              <table className="w-full border-collapse text-left text-xs">{children}</table>
            </div>
          ),
          thead: ({ children }) => (
            <thead className="border-b border-border bg-secondary/60 text-[11px] font-medium text-muted-foreground">
              {children}
            </thead>
          ),
          th: ({ children }) => <th className="px-3 py-2">{children}</th>,
          td: ({ children }) => (
            <td className="border-t border-border px-3 py-2 text-foreground/90">{children}</td>
          ),
          code: ({ className: codeClass, children }) => {
            if (children == null) return null;
            const raw = String(children).replace(/\n$/, "");
            if (!raw.trim()) return null;
            const isBlock = Boolean(codeClass || raw.includes("\n"));
            if (!isBlock) {
              const cleaned = raw.replace(/^`+|`+$/g, "").trim() || raw;
              return (
                <code className="rounded-md border border-border bg-secondary/90 px-1.5 py-0.5 font-mono-code text-[12.5px] font-medium text-foreground [overflow-wrap:anywhere]">
                  {cleaned}
                </code>
              );
            }
            const lang = codeClass?.replace("language-", "") || "go";
            return (
              <div className="my-2.5 overflow-hidden rounded-lg border border-border bg-code-bg">
                <div className="flex items-center justify-between border-b border-border bg-rail/80 px-3 py-1.5">
                  <span className="font-mono-code text-xs text-muted-foreground">
                    {lang}
                  </span>
                  <MorphCopyButton text={raw} />
                </div>
                <pre className="overflow-x-auto p-3.5 font-mono-code text-[12.5px] leading-relaxed text-foreground">
                  <code>{raw}</code>
                </pre>
              </div>
            );
          },
          pre: ({ children }) => <>{children}</>,
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
