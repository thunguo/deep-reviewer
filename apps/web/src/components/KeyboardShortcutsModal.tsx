"use client";

import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { Kbd } from "@astryxdesign/core/Kbd";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { useI18n } from "@/lib/i18n";

interface KeyboardShortcutsModalProps {
  open: boolean;
  onClose: () => void;
}

interface ShortcutGroup {
  title: string;
  items: { keys: string; label: string }[];
}

export function KeyboardShortcutsModal({
  open,
  onClose,
}: KeyboardShortcutsModalProps) {
  const { t } = useI18n();

  const groups: ShortcutGroup[] = [
    {
      title: t("v31.shortcuts.groupGlobal"),
      items: [
        { keys: "⌘K", label: t("studio.shortcutCmd") },
        { keys: "[", label: t("v31.shortcuts.toggleSidebar") },
        { keys: "t", label: t("studio.shortcutTrace") },
        { keys: "?", label: t("studio.shortcutHelp") },
        { keys: "Esc", label: t("studio.shortcutEsc") },
      ],
    },
    {
      title: t("v31.shortcuts.groupInbox"),
      items: [
        { keys: "j", label: t("studio.shortcutNext") },
        { keys: "k", label: t("studio.shortcutPrev") },
        { keys: "Enter", label: t("v31.shortcuts.openDeepReview") },
        { keys: "x", label: t("studio.shortcutSelect") },
      ],
    },
    {
      title: t("v31.shortcuts.groupStudio"),
      items: [
        { keys: "a", label: t("studio.shortcutAddress") },
        { keys: "c", label: t("studio.shortcutCopy") },
        { keys: "1 / 2", label: t("studio.shortcutTabs") },
      ],
    },
  ];

  return (
    <Dialog
      isOpen={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      width={500}
      padding={5}
    >
      <div className="space-y-4">
        <DialogHeader
          title={t("studio.shortcutsTitle")}
          onOpenChange={(next) => {
            if (!next) onClose();
          }}
        />

        <div className="space-y-4">
          {groups.map((group) => (
            <div key={group.title} className="space-y-1">
              <div className="px-1">
                <Text type="label" color="secondary">
                  {group.title}
                </Text>
              </div>
              <List density="compact" hasDividers edge="flush">
                {group.items.map((item) => (
                  <ListItem
                    key={`${group.title}-${item.keys}`}
                    label={item.label}
                    endContent={<Kbd keys={item.keys} />}
                  />
                ))}
              </List>
            </div>
          ))}
        </div>

        <div className="border-t border-border pt-3">
          <Text type="supporting" color="secondary">
            {t("studio.shortcutsHint")}
          </Text>
        </div>
      </div>
    </Dialog>
  );
}
