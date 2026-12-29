"use client";

import { Keyboard, X } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import { Button } from "@/components/ui/button";

interface KeyboardShortcutsModalProps {
  open: boolean;
  onClose: () => void;
}

export function KeyboardShortcutsModal({
  open,
  onClose,
}: KeyboardShortcutsModalProps) {
  const { t } = useI18n();
  if (!open) return null;

  const rows: { keys: string[]; label: string }[] = [
    { keys: ["j"], label: t("studio.shortcutNext") },
    { keys: ["k"], label: t("studio.shortcutPrev") },
    { keys: ["x"], label: t("studio.shortcutSelect") },
    { keys: ["a"], label: t("studio.shortcutAddress") },
    { keys: ["1", "2", "3", "4"], label: t("studio.shortcutTabs") },
    { keys: ["c"], label: t("studio.shortcutCopy") },
    { keys: ["t"], label: t("studio.shortcutTrace") },
    { keys: ["⌘", "K"], label: t("studio.shortcutCmd") },
    { keys: ["?"], label: t("studio.shortcutHelp") },
    { keys: ["Esc"], label: t("studio.shortcutEsc") },
  ];

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={t("studio.shortcutsTitle")}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 px-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="surface-floating w-full max-w-md overflow-hidden rounded-xl border border-border bg-background text-foreground shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-border px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Keyboard className="h-4 w-4 text-[var(--ai-accent)]" />
            <h2 className="text-sm font-semibold">{t("studio.shortcutsTitle")}</h2>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={onClose}
            aria-label={t("common.close")}
          >
            <X className="h-4 w-4" />
          </Button>
        </div>

        <div className="divide-y divide-border/60 px-5 py-2">
          {rows.map((row) => (
            <div
              key={row.label}
              className="flex items-center justify-between gap-4 py-2.5 text-[13px]"
            >
              <span className="text-muted-foreground">{row.label}</span>
              <span className="flex shrink-0 items-center gap-1">
                {row.keys.map((k) => (
                  <kbd
                    key={k}
                    className="inline-flex min-w-[24px] items-center justify-center rounded border border-border bg-secondary px-1.5 py-0.5 font-mono-code text-[11px] font-medium text-foreground"
                  >
                    {k}
                  </kbd>
                ))}
              </span>
            </div>
          ))}
        </div>

        <div className="border-t border-border bg-card/40 px-5 py-2.5 text-xs text-muted-foreground">
          {t("studio.shortcutsHint")}
        </div>
      </div>
    </div>
  );
}
