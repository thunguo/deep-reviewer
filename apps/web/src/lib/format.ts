import type {
  FindingResolutionStatus,
  PullRequestStage,
  UserRole,
} from "./types";
import { translate, type Locale } from "./i18n";

export type SemanticTone = "emerald" | "cobalt" | "amber" | "scarlet" | "neutral";

export interface VerdictMeta {
  code: string;
  label: string;
  shortLabel: string;
  desc: string;
  tone: SemanticTone;
}

export function isGitLabPr(pr?: {
  forge_type?: string | null;
  html_url?: string | null;
} | null): boolean {
  if (!pr) return false;
  if ((pr.forge_type || "").toLowerCase() === "gitlab") return true;
  return (pr.html_url || "").includes("/-/merge_requests/");
}

export function formatPrNumber(pr: {
  pr_number: number;
  forge_type?: string | null;
  html_url?: string | null;
}): string {
  return `${isGitLabPr(pr) ? "!" : "#"}${pr.pr_number}`;
}

export function getForgeDisplayName(pr?: {
  forge_type?: string | null;
  html_url?: string | null;
} | null): "GitLab" | "GitHub" {
  return isGitLabPr(pr) ? "GitLab" : "GitHub";
}

export function getVerdictMeta(
  verdict?: string | null,
  locale: Locale = "zh-CN"
): VerdictMeta {
  const code = verdict || "NEEDS_AUTHOR_CHANGES";
  switch (code) {
    case "READY_TO_MERGE":
      return {
        code,
        label: translate(locale, "format.verdict.readyToMerge"),
        shortLabel: translate(locale, "format.verdict.readyToMergeShort"),
        desc: translate(locale, "format.verdict.readyToMergeDesc"),
        tone: "emerald",
      };
    case "READY_WITH_MINOR_NITS":
      return {
        code,
        label: translate(locale, "format.verdict.readyWithMinorNits"),
        shortLabel: translate(locale, "format.verdict.readyWithMinorNitsShort"),
        desc: translate(locale, "format.verdict.readyWithMinorNitsDesc"),
        tone: "cobalt",
      };
    case "CONFLICT_OR_CI_BLOCKED":
      return {
        code,
        label: translate(locale, "format.verdict.conflictOrCiBlocked"),
        shortLabel: translate(locale, "format.verdict.conflictOrCiBlockedShort"),
        desc: translate(locale, "format.verdict.conflictOrCiBlockedDesc"),
        tone: "scarlet",
      };
    case "ARCHITECTURE_HIGH_RISK":
      return {
        code,
        label: translate(locale, "format.verdict.architectureHighRisk"),
        shortLabel: translate(locale, "format.verdict.architectureHighRiskShort"),
        desc: translate(locale, "format.verdict.architectureHighRiskDesc"),
        tone: "scarlet",
      };
    default:
      return {
        code: "NEEDS_AUTHOR_CHANGES",
        label: translate(locale, "format.verdict.needsAuthorChanges"),
        shortLabel: translate(locale, "format.verdict.needsAuthorChangesShort"),
        desc: translate(locale, "format.verdict.needsAuthorChangesDesc"),
        tone: "amber",
      };
  }
}

export function getStageMeta(
  stage: PullRequestStage,
  locale: Locale = "zh-CN"
): {
  label: string;
  shortLabel: string;
  tone: SemanticTone;
} {
  switch (stage) {
    case "UNREVIEWED":
      return {
        label: translate(locale, "format.stage.unreviewed"),
        shortLabel: translate(locale, "format.stage.unreviewedShort"),
        tone: "neutral",
      };
    case "REVIEWING":
      return {
        label: translate(locale, "format.stage.reviewing"),
        shortLabel: translate(locale, "format.stage.reviewingShort"),
        tone: "cobalt",
      };
    case "REVIEW_FAILED":
      return {
        label: translate(locale, "format.stage.reviewFailed"),
        shortLabel: translate(locale, "format.stage.reviewFailedShort"),
        tone: "scarlet",
      };
    case "AWAITING_RESOLUTION":
      return {
        label: translate(locale, "format.stage.awaitingResolution"),
        shortLabel: translate(locale, "format.stage.awaitingResolutionShort"),
        tone: "scarlet",
      };
    case "READY_FOR_REREVIEW":
      return {
        label: translate(locale, "format.stage.readyForRereview"),
        shortLabel: translate(locale, "format.stage.readyForRereviewShort"),
        tone: "cobalt",
      };
    case "READY_TO_MERGE":
      return {
        label: translate(locale, "format.stage.readyToMerge"),
        shortLabel: translate(locale, "format.stage.readyToMergeShort"),
        tone: "emerald",
      };
    case "MERGED":
      return {
        label: translate(locale, "format.stage.merged"),
        shortLabel: translate(locale, "format.stage.mergedShort"),
        tone: "emerald",
      };
    case "CLOSED":
      return {
        label: translate(locale, "format.stage.closed"),
        shortLabel: translate(locale, "format.stage.closedShort"),
        tone: "neutral",
      };
    default:
      return {
        label: translate(locale, "format.stage.unreviewed"),
        shortLabel: translate(locale, "format.stage.unreviewedShort"),
        tone: "neutral",
      };
  }
}

export function getRoleMeta(
  role?: UserRole | string,
  locale: Locale = "zh-CN"
): {
  label: string;
  shortLabel: string;
  tone: SemanticTone;
  desc: string;
} {
  switch (role) {
    case "admin":
      return {
        label: translate(locale, "format.role.admin"),
        shortLabel: "Admin",
        tone: "cobalt",
        desc: translate(locale, "format.role.adminDesc"),
      };
    case "maintainer":
      return {
        label: translate(locale, "format.role.maintainer"),
        shortLabel: "Maintainer",
        tone: "emerald",
        desc: translate(locale, "format.role.maintainerDesc"),
      };
    default:
      return {
        label: translate(locale, "format.role.contributor"),
        shortLabel: "Contributor",
        tone: "amber",
        desc: translate(locale, "format.role.contributorDesc"),
      };
  }
}

export function getResolutionMeta(
  status?: FindingResolutionStatus | string,
  locale: Locale = "zh-CN"
): {
  label: string;
  tone: SemanticTone;
} {
  switch (status) {
    case "ADDRESSED":
      return {
        label: translate(locale, "format.resolution.addressed"),
        tone: "emerald",
      };
    case "WONT_FIX":
      return {
        label: translate(locale, "format.resolution.wontFix"),
        tone: "cobalt",
      };
    case "FALSE_POSITIVE":
      return {
        label: translate(locale, "format.resolution.falsePositive"),
        tone: "neutral",
      };
    default:
      return {
        label: translate(locale, "format.resolution.open"),
        tone: "scarlet",
      };
  }
}

export function getScoreDimensions(
  locale: Locale = "zh-CN"
): { key: string; label: string; short: string }[] {
  return [
    {
      key: "distributed_tx_safety",
      label: translate(locale, "format.score.correctness"),
      short: translate(locale, "format.score.correctnessShort"),
    },
    {
      key: "concurrency_and_lang_compat",
      label: translate(locale, "format.score.concurrency"),
      short: translate(locale, "format.score.concurrencyShort"),
    },
    {
      key: "norms_and_compliance",
      label: translate(locale, "format.score.norms"),
      short: translate(locale, "format.score.normsShort"),
    },
    {
      key: "test_and_e2e_coverage",
      label: translate(locale, "format.score.tests"),
      short: translate(locale, "format.score.testsShort"),
    },
    {
      key: "ci_health",
      label: translate(locale, "format.score.ci"),
      short: translate(locale, "format.score.ciShort"),
    },
    {
      key: "merge_conflict_readiness",
      label: translate(locale, "format.score.conflict"),
      short: translate(locale, "format.score.conflictShort"),
    },
  ];
}

export function formatCountdown(
  seconds?: number | null,
  locale: Locale = "zh-CN"
): string {
  if (seconds == null) return "—";
  if (seconds <= 0) return translate(locale, "format.countdown.expiring");
  const hrs = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  return `${hrs}h ${String(mins).padStart(2, "0")}m`;
}

export function severityTone(severity: string): SemanticTone {
  if (severity === "P0") return "scarlet";
  if (severity === "P1") return "amber";
  if (severity === "P2") return "cobalt";
  return "neutral";
}

export function workspaceTone(status?: string | null): SemanticTone {
  switch (status) {
    case "ACTIVE":
      return "emerald";
    case "PROVISIONING":
    case "REACTIVATING":
      return "cobalt";
    case "SUSPENDED":
      return "amber";
    default:
      return "neutral";
  }
}

export function scoreTone(score: number): SemanticTone {
  if (score >= 85) return "emerald";
  if (score >= 60) return "amber";
  return "scarlet";
}

export function ciTone(status?: string | null): SemanticTone {
  const s = (status || "").toLowerCase();
  if (["success", "passing", "passed"].includes(s)) return "emerald";
  if (["failure", "failing", "failed", "error"].includes(s)) return "scarlet";
  return "amber";
}

export function rubricPassed(result?: string | null): boolean {
  const s = (result || "").toLowerCase();
  return s === "pass" || s === "satisfied";
}
