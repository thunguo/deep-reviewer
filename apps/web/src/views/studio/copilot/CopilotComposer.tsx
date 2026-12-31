"use client";

import { useState } from "react";
import {
  AlertOctagon,
  FileCode2,
  FlaskConical,
  Paperclip,
  RefreshCw,
  ShieldAlert,
  Slash,
  Sparkles,
  TestTube2,
  Wrench,
} from "lucide-react";
import { Button } from "@astryxdesign/core/Button";
import { ChatComposer, ChatComposerDrawer } from "@astryxdesign/core/Chat";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { Popover } from "@astryxdesign/core/Popover";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import type { FilePatchSection } from "@/components/DiffReviewPanel";
import { useI18n } from "@/lib/i18n";
import type { CISummary, ReviewFindingItem } from "@/lib/types";
import {
  ciContextItem,
  fileContextItem,
  findingContextItem,
  type CopilotContextItem,
} from "@/views/studio/copilot/copilotUtils";

interface CopilotComposerProps {
  draft: string;
  onChangeDraft: (val: string) => void;
  isBusy: boolean;
  contextItems: CopilotContextItem[];
  findings: ReviewFindingItem[];
  sections: FilePatchSection[];
  ciSummary?: CISummary | null;
  canReReview: boolean;
  sandboxEnabled: boolean;
  sandboxCapable: boolean;
  onToggleSandbox: () => void;
  onToggleContextItem: (item: CopilotContextItem) => void;
  onRemoveContextItem: (item: CopilotContextItem) => void;
  onSubmit: (value: string) => void;
  onTriggerSlashCommand: (
    command: "explain" | "patch" | "tests" | "ci" | "verify" | "re-review"
  ) => void;
}

export function CopilotComposer({
  draft,
  onChangeDraft,
  isBusy,
  contextItems,
  findings,
  sections,
  ciSummary,
  canReReview,
  sandboxEnabled,
  sandboxCapable,
  onToggleSandbox,
  onToggleContextItem,
  onRemoveContextItem,
  onSubmit,
  onTriggerSlashCommand,
}: CopilotComposerProps) {
  const { t } = useI18n();
  const [attachOpen, setAttachOpen] = useState(false);
  const [slashOpen, setSlashOpen] = useState(false);

  const openFindings = findings.filter(
    (f) => !f.resolution_status || f.resolution_status === "OPEN"
  );
  const failingChecks = ciSummary?.failing || [];
  const hasAttachable =
    openFindings.length > 0 || sections.length > 0 || failingChecks.length > 0;

  const isAttached = (kind: CopilotContextItem["kind"], id: string) =>
    contextItems.some((c) => c.kind === kind && c.id === id);

  const slashCommands = [
    {
      id: "explain" as const,
      cmd: "/explain",
      desc: t("v32.copilot.slashExplainDesc"),
      icon: Sparkles,
      disabled: false,
    },
    {
      id: "patch" as const,
      cmd: "/patch",
      desc: t("v32.copilot.slashPatchDesc"),
      icon: Wrench,
      disabled: false,
    },
    {
      id: "tests" as const,
      cmd: "/tests",
      desc: t("v32.copilot.slashTestsDesc"),
      icon: TestTube2,
      disabled: false,
    },
    {
      id: "ci" as const,
      cmd: "/ci",
      desc: t("v32.copilot.slashCiDesc"),
      icon: AlertOctagon,
      disabled: false,
    },
    {
      id: "verify" as const,
      cmd: "/verify",
      desc: t("v4.copilot.slashVerifyDesc"),
      icon: FlaskConical,
      disabled: !sandboxCapable,
    },
    {
      id: "re-review" as const,
      cmd: "/re-review",
      desc: t("v32.copilot.slashReReviewDesc"),
      icon: RefreshCw,
      disabled: !canReReview,
    },
  ];

  const tokenColor = (
    item: CopilotContextItem
  ): "red" | "orange" | "default" => {
    if (item.kind === "ci") return "red";
    if (item.kind === "finding") {
      return item.severity === "P0" ? "red" : "orange";
    }
    return "default";
  };

  const tokenIcon = (item: CopilotContextItem) => {
    if (item.kind === "ci") return <AlertOctagon className="h-3 w-3" />;
    if (item.kind === "finding") return <ShieldAlert className="h-3 w-3" />;
    return <FileCode2 className="h-3 w-3" />;
  };

  return (
    <div className="shrink-0 border-t border-border bg-background p-3">
      <ChatComposer
        density="compact"
        value={draft}
        onChange={(val) => {
          onChangeDraft(val);
          if (val === "/") {
            setSlashOpen(true);
          }
        }}
        isDisabled={isBusy}
        placeholder={
          contextItems.length > 0
            ? t("v32.copilot.placeholderWithCtx")
            : t("v32.copilot.placeholderDefault")
        }
        onSubmit={(val) => {
          const trimmed = val.trim();
          if (!trimmed) return;
          setSlashOpen(false);
          if (trimmed.toLowerCase() === "/re-review") {
            onChangeDraft("");
            onTriggerSlashCommand("re-review");
            return;
          }
          onSubmit(trimmed);
        }}
        drawer={
          contextItems.length > 0 ? (
            <ChatComposerDrawer
              count={contextItems.length}
              label={t("v32.copilot.contextCount", {
                count: contextItems.length,
              })}
            >
              <div className="flex flex-wrap items-center gap-1.5">
                {contextItems.map((item) => (
                  <Token
                    key={`${item.kind}:${item.id}`}
                    size="sm"
                    color={tokenColor(item)}
                    icon={tokenIcon(item)}
                    label={item.label}
                    onRemove={() => onRemoveContextItem(item)}
                  />
                ))}
              </div>
            </ChatComposerDrawer>
          ) : undefined
        }
        footerActions={
          <div className="flex items-center gap-1">
            <Popover
              label={t("v32.copilot.attachTitle")}
              isOpen={attachOpen}
              onOpenChange={setAttachOpen}
              placement="above"
              alignment="start"
              width={320}
              padding={3}
              content={
                <div className="max-h-72 space-y-3 overflow-y-auto text-xs">
                  <Text type="label" weight="semibold" display="block">
                    {t("v32.copilot.attachTitle")}
                  </Text>

                  {!hasAttachable ? (
                    <Text type="supporting" color="secondary" size="xsm">
                      {t("v32.copilot.attachEmpty")}
                    </Text>
                  ) : (
                    <>
                      {openFindings.length > 0 && (
                        <div className="space-y-1.5">
                          <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                            {t("v32.copilot.attachFindings")}
                          </div>
                          {openFindings.slice(0, 6).map((f) => {
                            const item = findingContextItem(f, false);
                            return (
                              <CheckboxInput
                                key={f.id}
                                size="sm"
                                label={`${f.severity} · ${f.title}`}
                                value={isAttached("finding", f.id)}
                                onChange={() => onToggleContextItem(item)}
                              />
                            );
                          })}
                        </div>
                      )}

                      {sections.length > 0 && (
                        <div className="space-y-1.5">
                          <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                            {t("v32.copilot.attachFiles")}
                          </div>
                          {sections.slice(0, 8).map((sec) => {
                            const item = fileContextItem(sec.filePath, false);
                            return (
                              <CheckboxInput
                                key={sec.filePath}
                                size="sm"
                                label={sec.filePath}
                                value={isAttached("file", sec.filePath)}
                                onChange={() => onToggleContextItem(item)}
                              />
                            );
                          })}
                        </div>
                      )}

                      {failingChecks.length > 0 && (
                        <div className="space-y-1.5">
                          <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                            {t("v32.copilot.attachCi")}
                          </div>
                          {failingChecks.slice(0, 5).map((fc) => {
                            const item = ciContextItem(fc.name);
                            return (
                              <CheckboxInput
                                key={fc.name}
                                size="sm"
                                label={fc.name}
                                value={isAttached("ci", fc.name)}
                                onChange={() => onToggleContextItem(item)}
                              />
                            );
                          })}
                        </div>
                      )}
                    </>
                  )}
                </div>
              }
            >
              <Button
                size="sm"
                variant="ghost"
                label={t("v32.copilot.attachBtn")}
                icon={<Paperclip className="h-3.5 w-3.5" />}
              />
            </Popover>

            <Popover
              label={t("v32.copilot.slashTitle")}
              isOpen={slashOpen}
              onOpenChange={setSlashOpen}
              placement="above"
              alignment="start"
              width={308}
              padding={2}
              content={
                <div className="space-y-1">
                  <div className="px-2 py-1 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                    {t("v32.copilot.slashTitle")}
                  </div>
                  {slashCommands.map((item) => {
                    const Icon = item.icon;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        disabled={item.disabled || isBusy}
                        onClick={() => {
                          setSlashOpen(false);
                          onChangeDraft("");
                          onTriggerSlashCommand(item.id);
                        }}
                        className="flex w-full cursor-pointer items-start gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-accent disabled:cursor-not-allowed disabled:opacity-45"
                      >
                        <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--ai-accent)]" />
                        <div className="min-w-0 flex-1">
                          <div className="font-mono-code text-xs font-semibold text-foreground">
                            {item.cmd}
                          </div>
                          <div className="text-[11px] leading-snug text-muted-foreground">
                            {item.desc}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              }
            >
              <Button
                size="sm"
                variant="ghost"
                label={t("v32.copilot.slashBtn")}
                icon={<Slash className="h-3.5 w-3.5" />}
              />
            </Popover>

            {sandboxCapable && (
              <Button
                size="sm"
                variant={sandboxEnabled ? "secondary" : "ghost"}
                label={
                  sandboxEnabled
                    ? t("v4.copilot.sandboxOn")
                    : t("v4.copilot.sandboxOff")
                }
                tooltip={t("v4.copilot.sandboxTooltip")}
                icon={
                  <FlaskConical
                    className={`h-3.5 w-3.5 ${
                      sandboxEnabled ? "text-[var(--ai-accent)]" : ""
                    }`}
                  />
                }
                onClick={onToggleSandbox}
              />
            )}
          </div>
        }
      />
    </div>
  );
}
