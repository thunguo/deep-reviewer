import type { FilePatchSection } from "@/components/DiffReviewPanel";
import type { I18nKey } from "@/lib/i18n/zh-CN";
import type {
  CISummary,
  ConflictItem,
  CopilotToolCallItem,
  PullRequestItem,
  ReviewFindingItem,
  ReviewRunDetail,
  TraceEventItem,
} from "@/lib/types";

export interface CopilotContextItem {
  kind: "finding" | "file" | "ci";
  id: string;
  label: string;
  severity?: string;
  filePath?: string;
  line?: number | null;
  auto?: boolean;
}

export interface CopilotAskPayload {
  question: string;
  contextFindingIds: string[];
  contextFiles: string[];
  contextCiChecks: string[];
  contextLabels: string[];
  allowSandbox?: boolean;
}

export interface CopilotStarter {
  id: string;
  label: string;
  prompt: string;
  contextFindingIds?: string[];
  contextFiles?: string[];
  contextCiChecks?: string[];
}

export interface CitedFileRef {
  filePath: string;
  baseName: string;
  line?: number;
  label: string;
}

export interface LocalCopilotTurn {
  id: string;
  question: string;
  contextLabels: string[];
  answerMarkdown?: string;
  model?: string;
  toolCalls?: CopilotToolCallItem[];
  sandboxUsed?: boolean;
  createdAt: string;
  pending?: boolean;
  streaming?: boolean;
}

export type TraceCategory = "tools" | "sandbox" | "subagents" | "other";

export const ALL_COPILOT_SSE_EVENTS = [
  "stage",
  "skill_loaded",
  "subagent_start",
  "tool_call",
  "tool_result",
  "agent_thinking",
  "terminal_output",
  "rubric_eval",
  "finding",
  "user_question",
  "agent_reply",
  "completed",
  "failed",
] as const;

export function mergeTraceEvents(
  existing: TraceEventItem[],
  incoming: TraceEventItem[]
): TraceEventItem[] {
  if (!incoming.length) return existing;
  if (!existing.length) return incoming;
  const byId = new Map<number, TraceEventItem>();
  const noIdKeySet = new Set<string>();
  const result: TraceEventItem[] = [];

  const add = (ev: TraceEventItem) => {
    if (typeof ev.id === "number") {
      if (!byId.has(ev.id)) {
        byId.set(ev.id, ev);
        result.push(ev);
      }
      return;
    }
    const sig = `${ev.event_type}|${ev.agent_name || ""}|${ev.title}|${ev.created_at || ""}`;
    if (!noIdKeySet.has(sig)) {
      noIdKeySet.add(sig);
      result.push(ev);
    }
  };

  for (const ev of incoming) add(ev);
  for (const ev of existing) add(ev);
  result.sort((a, b) => {
    if (typeof a.id === "number" && typeof b.id === "number") return a.id - b.id;
    return (a.created_at || "").localeCompare(b.created_at || "");
  });
  return result;
}

export function extractAnswerMarkdown(ev: TraceEventItem): string {
  const payload = ev.payload || {};
  if (typeof payload.answer_markdown === "string" && payload.answer_markdown.trim()) {
    return payload.answer_markdown;
  }
  if (typeof payload.answer === "string" && payload.answer.trim()) {
    return payload.answer;
  }
  if (typeof payload.question === "string" && payload.question.trim()) {
    return payload.question;
  }
  return ev.title || "";
}

export function extractContextLabels(ev: TraceEventItem): string[] {
  const raw = ev.payload?.context_labels;
  if (!Array.isArray(raw)) return [];
  return raw.filter((item): item is string => typeof item === "string" && item.trim().length > 0);
}

export function categorizeTraceEvent(ev: TraceEventItem): TraceCategory {
  const t = ev.event_type;
  if (t === "terminal_output") return "sandbox";
  if (t === "subagent_start" || t === "agent_thinking") return "subagents";
  if (t === "tool_call" || t === "tool_result" || t === "skill_loaded") {
    return "tools";
  }
  return "other";
}

export function formatShortClock(iso?: string): string {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return "";
  }
}

export function findingContextItem(
  finding: ReviewFindingItem,
  auto = false
): CopilotContextItem {
  const base = (finding.file_path || "").split("/").pop() || finding.rule_id;
  const loc = finding.line_start ? `${base}:L${finding.line_start}` : base;
  return {
    kind: "finding",
    id: finding.id,
    label: `${finding.severity} · ${loc}`,
    severity: finding.severity,
    filePath: finding.file_path || undefined,
    line: finding.line_start,
    auto,
  };
}

export function fileContextItem(
  filePath: string,
  auto = false
): CopilotContextItem {
  const base = filePath.split("/").pop() || filePath;
  return {
    kind: "file",
    id: filePath,
    label: base,
    filePath,
    auto,
  };
}

export function ciContextItem(checkName: string): CopilotContextItem {
  return {
    kind: "ci",
    id: checkName,
    label: `CI · ${checkName}`,
  };
}

/**
 * Scan assistant markdown for mentions of files modified in this PR
 * (matching either full paths or basenames with optional :L123 / :123 line suffix).
 */
export function extractFileCitations(
  markdown: string,
  sections: FilePatchSection[]
): CitedFileRef[] {
  if (!markdown || sections.length === 0) return [];
  const found: CitedFileRef[] = [];
  const seen = new Set<string>();

  for (const sec of sections) {
    const escapedFull = sec.filePath.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const escapedBase = sec.baseName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const re = new RegExp(
      `(?:${escapedFull}|\\b${escapedBase})(?::L?(\\d+))?`,
      "g"
    );
    const fileMatches: CitedFileRef[] = [];
    let hasLineSpecific = false;
    let m: RegExpExecArray | null;
    while ((m = re.exec(markdown)) !== null) {
      const line = m[1] ? Number(m[1]) : undefined;
      if (line) hasLineSpecific = true;
      const key = `${sec.filePath}:${line ?? 0}`;
      if (!seen.has(key)) {
        seen.add(key);
        fileMatches.push({
          filePath: sec.filePath,
          baseName: sec.baseName,
          line,
          label: line ? `${sec.baseName}:L${line}` : sec.baseName,
        });
      }
    }
    for (const ref of fileMatches) {
      if (hasLineSpecific && !ref.line) continue;
      found.push(ref);
      if (found.length >= 6) return found;
    }
  }
  return found;
}

export function buildCopilotStarters(params: {
  pr: PullRequestItem;
  detail: ReviewRunDetail | null;
  ciSummary?: CISummary | null;
  conflicts: ConflictItem[];
  t: (key: I18nKey, vars?: Record<string, string | number>) => string;
}): CopilotStarter[] {
  const { pr, detail, ciSummary, conflicts, t } = params;
  const starters: CopilotStarter[] = [];

  if (!detail) {
    starters.push(
      {
        id: "unrev-summary",
        label: t("v32.copilot.starterUnreviewedSummary"),
        prompt: t("v32.copilot.starterUnreviewedSummary"),
      },
      {
        id: "unrev-risks",
        label: t("v32.copilot.starterUnreviewedRisks"),
        prompt: t("v32.copilot.starterUnreviewedRisks"),
      },
      {
        id: "unrev-tests",
        label: t("v32.copilot.starterUnreviewedTests"),
        prompt: t("v32.copilot.starterUnreviewedTests"),
      }
    );
    return starters;
  }

  const openFindings = (detail.findings || []).filter(
    (f) => !f.resolution_status || f.resolution_status === "OPEN"
  );
  const topFinding =
    openFindings.find((f) => f.severity === "P0") ||
    openFindings.find((f) => f.severity === "P1") ||
    openFindings[0] ||
    null;

  if (topFinding) {
    const shortTitle =
      topFinding.title.length > 52
        ? `${topFinding.title.slice(0, 50)}…`
        : topFinding.title;
    const label = t("v32.copilot.starterExplainFinding", {
      sev: topFinding.severity,
      title: shortTitle,
    });
    starters.push({
      id: `explain-${topFinding.id}`,
      label,
      prompt: label,
      contextFindingIds: [topFinding.id],
      contextFiles: topFinding.file_path ? [topFinding.file_path] : undefined,
    });
  }

  if (openFindings.length > 0) {
    const patchLabel = t("v32.copilot.starterPatchOpen", {
      count: openFindings.length,
    });
    starters.push({
      id: "patch-open",
      label: patchLabel,
      prompt: patchLabel,
      contextFindingIds: openFindings.slice(0, 3).map((f) => f.id),
    });
  }

  const failingCi = ciSummary?.failing?.[0];
  if (failingCi && starters.length < 3) {
    const ciLabel = t("v32.copilot.starterDiagnoseCi", {
      name: failingCi.name,
    });
    starters.push({
      id: `ci-${failingCi.name}`,
      label: ciLabel,
      prompt: ciLabel,
      contextCiChecks: [failingCi.name],
    });
  }

  const conflictFile = conflicts[0]?.conflicted_files?.[0];
  if ((pr.has_conflict || conflictFile) && starters.length < 3) {
    const fileLabel = conflictFile
      ? conflictFile.split("/").pop() || conflictFile
      : pr.base_branch;
    const cLabel = t("v32.copilot.starterConflict", { file: fileLabel });
    starters.push({
      id: "conflict-guide",
      label: cLabel,
      prompt: cLabel,
      contextFiles: conflictFile ? [conflictFile] : undefined,
    });
  }

  // Fill remaining slots with clean pre-merge starters
  const fallbacks: CopilotStarter[] = [
    {
      id: "clean-blast",
      label: t("v32.copilot.starterCleanBlast"),
      prompt: t("v32.copilot.starterCleanBlast"),
    },
    {
      id: "clean-compat",
      label: t("v32.copilot.starterCleanCompat"),
      prompt: t("v32.copilot.starterCleanCompat"),
    },
    {
      id: "clean-summary",
      label: t("v32.copilot.starterCleanSummary"),
      prompt: t("v32.copilot.starterCleanSummary"),
    },
  ];

  for (const fb of fallbacks) {
    if (starters.length >= 3) break;
    starters.push(fb);
  }
  return starters.slice(0, 3);
}
