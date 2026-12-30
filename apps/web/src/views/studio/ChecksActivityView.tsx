"use client";

import { useState } from "react";
import { GitMerge, MessageSquare } from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { ConflictsStudio, type CIDiagnosisResult } from "@/components/ConflictsStudio";
import { PRTimelinePanel } from "@/components/PRTimelinePanel";
import { useI18n } from "@/lib/i18n";
import type {
  CISummary,
  ConflictItem,
  PullRequestItem,
  ReviewRunDetail,
  UserProfile,
} from "@/lib/types";

interface ChecksActivityViewProps {
  pr: PullRequestItem;
  detail: ReviewRunDetail | null;
  conflicts: ConflictItem[];
  ciSummary?: CISummary | null;
  initialSubTab?: "ci-conflicts" | "timeline";
  user?: UserProfile;
  busyAction: string | null;
  ciDiagnosis?: CIDiagnosisResult | null;
  isDiagnosingCI?: boolean;
  isApprovingCI?: boolean;
  isResolvingConflict?: boolean;
  onApproveCI: () => void;
  onOpenPatDialog: () => void;
  onReDiagnoseCI: () => void;
  onDiagnoseCI: (checkName: string, detailText?: string) => void;
  onGenerateConflictDraft: () => void;
  onPushConflictDraft: (conflictId: string) => void;
  onDiscardConflictDraft: (conflictId: string) => void;
  onPublishConflict: (conflictId: string) => void;
  onJumpToFile: (filePath: string) => void;
  onReplyThread?: (threadId: string, body: string) => Promise<void>;
  onResolveThread?: (threadId: string, resolved: boolean) => Promise<void>;
  onDraftThreadReply?: (threadId: string) => Promise<string | null>;
  onNotify: (msg: string) => void;
}

export function ChecksActivityView({
  pr,
  detail,
  conflicts,
  ciSummary,
  initialSubTab = "ci-conflicts",
  user,
  busyAction,
  ciDiagnosis,
  isDiagnosingCI = false,
  isApprovingCI = false,
  isResolvingConflict = false,
  onApproveCI,
  onOpenPatDialog,
  onReDiagnoseCI,
  onDiagnoseCI,
  onGenerateConflictDraft,
  onPushConflictDraft,
  onDiscardConflictDraft,
  onPublishConflict,
  onJumpToFile,
  onReplyThread,
  onResolveThread,
  onDraftThreadReply,
  onNotify,
}: ChecksActivityViewProps) {
  const { t } = useI18n();
  const [subTab, setSubTab] = useState<"ci-conflicts" | "timeline">(initialSubTab);

  const failingCi = ciSummary?.failing_count || 0;
  const issueBadge = failingCi + (pr.has_conflict ? Math.max(1, conflicts.length) : conflicts.length);
  const timelineCount =
    (pr.timeline?.events?.length || 0) + (pr.timeline?.review_threads?.length || 0);

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col bg-background">
      <div className="shrink-0 border-b border-border/70 px-6">
        <TabList
          value={subTab}
          onChange={(v) => setSubTab(v as "ci-conflicts" | "timeline")}
          size="sm"
          edge="outsetStart"
        >
          <Tab
            value="ci-conflicts"
            label={t("studio.tabPatchCi")}
            icon={<GitMerge className="h-3.5 w-3.5" />}
            endContent={
              issueBadge > 0 ? (
                <Badge variant="error" label={String(issueBadge)} />
              ) : undefined
            }
          />
          <Tab
            value="timeline"
            label={t("studio.tabTimeline")}
            icon={<MessageSquare className="h-3.5 w-3.5" />}
            endContent={
              timelineCount > 0 ? (
                <span className="font-mono-code text-[11px] tabular-nums text-muted-foreground">
                  {timelineCount}
                </span>
              ) : undefined
            }
          />
        </TabList>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {subTab === "ci-conflicts" ? (
          <ConflictsStudio
            pr={pr}
            conflicts={conflicts}
            activeReview={detail}
            ciSummary={ciSummary}
            busyAction={busyAction}
            viewerLogin={user?.github_login}
            hasPersonalPat={Boolean(user?.has_personal_pat)}
            canApproveCI={pr.user_has_github_merge_permission}
            isApprovingCI={isApprovingCI}
            isDiagnosingCI={isDiagnosingCI}
            isResolvingConflict={isResolvingConflict}
            ciDiagnosis={ciDiagnosis}
            onApproveCI={onApproveCI}
            onOpenPatDialog={onOpenPatDialog}
            onReDiagnoseCI={onReDiagnoseCI}
            onDiagnoseCI={onDiagnoseCI}
            onGenerateConflictDraft={onGenerateConflictDraft}
            onPushConflictDraft={onPushConflictDraft}
            onDiscardConflictDraft={onDiscardConflictDraft}
            onPublishConflict={onPublishConflict}
            onCopy={onNotify}
            embedded
          />
        ) : (
          <PRTimelinePanel
            timeline={pr.timeline}
            prNumber={pr.pr_number}
            viewerLogin={user?.github_login}
            busyAction={busyAction}
            onJumpToFile={onJumpToFile}
            onReplyThread={onReplyThread}
            onResolveThread={onResolveThread}
            onDraftThreadReply={onDraftThreadReply}
          />
        )}
      </div>
    </div>
  );
}
