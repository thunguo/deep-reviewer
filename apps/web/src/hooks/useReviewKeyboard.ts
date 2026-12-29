"use client";

import { useEffect } from "react";

interface UseReviewKeyboardOptions {
  enabled: boolean;
  findingIds: string[];
  focusedFindingId: string | null;
  onFocusFinding: (id: string | null) => void;
  onToggleSelectFocused: (id: string) => void;
  onToggleAddressFocused: (id: string) => void;
  onSwitchTabIndex: (index: 1 | 2 | 3 | 4) => void;
  onCopyLink: () => void;
  onToggleShortcutsModal: () => void;
  onEscape: () => void;
}

function isEditableElement(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  const tag = el.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (el.isContentEditable) return true;
  return Boolean(el.closest?.('[contenteditable="true"], [role="textbox"]'));
}

export function useReviewKeyboard({
  enabled,
  findingIds,
  focusedFindingId,
  onFocusFinding,
  onToggleSelectFocused,
  onToggleAddressFocused,
  onSwitchTabIndex,
  onCopyLink,
  onToggleShortcutsModal,
  onEscape,
}: UseReviewKeyboardOptions) {
  useEffect(() => {
    if (!enabled) return;

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (isEditableElement(e.target)) return;

      if (e.key === "Escape") {
        onEscape();
        return;
      }

      if (e.key === "?") {
        e.preventDefault();
        onToggleShortcutsModal();
        return;
      }

      if (e.key === "1" || e.key === "2" || e.key === "3" || e.key === "4") {
        e.preventDefault();
        onSwitchTabIndex(Number(e.key) as 1 | 2 | 3 | 4);
        return;
      }

      if (e.key === "c") {
        e.preventDefault();
        onCopyLink();
        return;
      }

      if (e.key === "j" || e.key === "k") {
        if (findingIds.length === 0) return;
        e.preventDefault();
        const curIdx = focusedFindingId
          ? findingIds.indexOf(focusedFindingId)
          : -1;
        let nextIdx: number;
        if (e.key === "j") {
          nextIdx = curIdx < 0 ? 0 : Math.min(findingIds.length - 1, curIdx + 1);
        } else {
          nextIdx = curIdx <= 0 ? 0 : curIdx - 1;
        }
        const nextId = findingIds[nextIdx];
        onFocusFinding(nextId);
        const node = document.querySelector<HTMLElement>(
          `[data-finding-id="${CSS.escape(nextId)}"]`
        );
        node?.scrollIntoView({ behavior: "smooth", block: "center" });
        return;
      }

      if (e.key === "x" && focusedFindingId) {
        e.preventDefault();
        onToggleSelectFocused(focusedFindingId);
        return;
      }

      if (e.key === "a" && focusedFindingId) {
        e.preventDefault();
        onToggleAddressFocused(focusedFindingId);
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [
    enabled,
    findingIds,
    focusedFindingId,
    onFocusFinding,
    onToggleSelectFocused,
    onToggleAddressFocused,
    onSwitchTabIndex,
    onCopyLink,
    onToggleShortcutsModal,
    onEscape,
  ]);
}
