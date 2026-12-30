"use client";

import { BookOpen, GitPullRequest, Plus } from "lucide-react";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import type { RepositoryItem } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { RepoProfileEditor } from "@/components/RepoProfileEditor";

interface RulesWorkspaceProps {
  repositories: RepositoryItem[];
  selectedRepoId: string | null;
  onSelectRepoId: (repoId: string) => void;
  onOpenPrs: () => void;
  onOpenAddRepo: () => void;
}

export function RulesWorkspace({
  repositories,
  selectedRepoId,
  onSelectRepoId,
  onOpenPrs,
  onOpenAddRepo,
}: RulesWorkspaceProps) {
  const { t } = useI18n();
  const activeRepo =
    repositories.find((r) => r.id === selectedRepoId) || repositories[0] || null;

  return (
    <div className="mx-auto flex w-full max-w-[1160px] flex-col gap-6 px-6 py-7 lg:px-8">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="space-y-1">
          <Heading level={2} weight="semibold">
            {t("rules.title")}
          </Heading>
          <Text type="supporting" color="secondary" size="sm" display="block">
            {t("rules.subtitle")}
          </Text>
        </div>

        {repositories.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <div className="w-64">
              <Selector
                label={t("rules.selectRepo")}
                isLabelHidden
                size="sm"
                value={activeRepo?.id || ""}
                onChange={(val) => {
                  if (val) onSelectRepoId(val);
                }}
                options={repositories.map((repo) => ({
                  value: repo.id,
                  label: repo.full_name,
                }))}
              />
            </div>
            <Button
              size="sm"
              variant="secondary"
              label={t("rules.openPrs")}
              icon={<GitPullRequest className="h-3.5 w-3.5" />}
              onClick={onOpenPrs}
            />
          </div>
        )}
      </div>

      {/* Content or Guided Empty State */}
      {!activeRepo ? (
        <div className="rounded-xl bg-card py-12 ring-1 ring-border/60">
          <EmptyState
            title={t("rules.emptyTitle")}
            description={t("rules.emptyDesc")}
            icon={<BookOpen className="h-6 w-6" />}
            actions={
              <Button
                size="sm"
                variant="primary"
                label={t("rules.emptyCta")}
                icon={<Plus className="h-3.5 w-3.5" />}
                onClick={onOpenAddRepo}
              />
            }
          />
        </div>
      ) : (
        <RepoProfileEditor
          key={activeRepo.id}
          repoId={activeRepo.id}
          repoFullName={activeRepo.full_name}
          embedded
        />
      )}
    </div>
  );
}
