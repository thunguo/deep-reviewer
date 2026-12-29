"use client";

import { BookOpen, FolderGit2, GitPullRequest, Plus } from "lucide-react";
import type { RepositoryItem } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { RepoProfileEditor } from "@/components/RepoProfileEditor";
import { Button } from "@/components/ui/button";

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
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-foreground">
            {t("rules.title")}
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {t("rules.subtitle")}
          </p>
        </div>

        {repositories.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <label className="sr-only" htmlFor="rules-repo-select">
              {t("rules.selectRepo")}
            </label>
            <div className="inline-flex items-center gap-2 rounded-lg border border-border bg-card px-2.5 py-1.5">
              <FolderGit2 className="h-3.5 w-3.5 text-muted-foreground" />
              <select
                id="rules-repo-select"
                value={activeRepo?.id || ""}
                onChange={(e) => onSelectRepoId(e.target.value)}
                className="bg-transparent font-mono-code text-xs text-foreground outline-none cursor-pointer"
              >
                {repositories.map((repo) => (
                  <option key={repo.id} value={repo.id} className="bg-background text-foreground">
                    {repo.full_name}
                  </option>
                ))}
              </select>
            </div>
            <Button type="button" variant="secondary" size="sm" onClick={onOpenPrs}>
              <GitPullRequest className="h-3.5 w-3.5" />
              <span>{t("rules.openPrs")}</span>
            </Button>
          </div>
        )}
      </div>

      {/* Content or Guided Empty State */}
      {!activeRepo ? (
        <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border bg-card/25 px-6 py-16 text-center">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-border bg-card text-muted-foreground">
            <BookOpen className="h-5 w-5" />
          </div>
          <h2 className="mt-4 text-base font-semibold text-foreground">
            {t("rules.emptyTitle")}
          </h2>
          <p className="mt-1.5 max-w-md text-sm text-muted-foreground">
            {t("rules.emptyDesc")}
          </p>
          <Button
            type="button"
            variant="default"
            size="sm"
            className="mt-5"
            onClick={onOpenAddRepo}
          >
            <Plus className="h-3.5 w-3.5" />
            <span>{t("rules.emptyCta")}</span>
          </Button>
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
