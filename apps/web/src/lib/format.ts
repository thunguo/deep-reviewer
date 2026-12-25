import type {
  FindingResolutionStatus,
  PullRequestStage,
  UserRole,
} from "./types";

export type SemanticTone = "emerald" | "cobalt" | "amber" | "scarlet" | "neutral";

export interface VerdictMeta {
  code: string;
  label: string;
  shortLabel: string;
  desc: string;
  tone: SemanticTone;
}

export const VERDICT_MAP: Record<string, VerdictMeta> = {
  READY_TO_MERGE: {
    code: "READY_TO_MERGE",
    label: "建议合入",
    shortLabel: "建议合入",
    desc: "核心事务逻辑、Go 1.20 兼容、ASF 合规、单测与 CI 均通过，可由具备 GitHub 仓库写权限的维护者以本人账号执行合并。",
    tone: "emerald",
  },
  READY_WITH_MINOR_NITS: {
    code: "READY_WITH_MINOR_NITS",
    label: "小改可合",
    shortLabel: "小改可合",
    desc: "无阻断性事务或构建缺陷，仅附带少量非阻断改进建议或已确认豁免。",
    tone: "cobalt",
  },
  NEEDS_AUTHOR_CHANGES: {
    code: "NEEDS_AUTHOR_CHANGES",
    label: "需作者修改",
    shortLabel: "需修改",
    desc: "检出明确的分布式事务不变量缺陷、Go 1.20 不兼容或 ASF 规范阻断项。",
    tone: "amber",
  },
  CONFLICT_OR_CI_BLOCKED: {
    code: "CONFLICT_OR_CI_BLOCKED",
    label: "冲突 / CI 阻断",
    shortLabel: "冲突阻断",
    desc: "分支与最新主分支存在合并冲突或 CI 红灯，请先处理冲突补丁并修复阻断项后再执行重新审查。",
    tone: "scarlet",
  },
  ARCHITECTURE_HIGH_RISK: {
    code: "ARCHITECTURE_HIGH_RISK",
    label: "架构高风险",
    shortLabel: "高风险",
    desc: "涉及多项分布式事务二阶段协议或状态机 P0 风险，建议社区 Committer 深度评审。",
    tone: "scarlet",
  },
};

export function getVerdictMeta(verdict?: string | null): VerdictMeta {
  if (!verdict) return VERDICT_MAP.NEEDS_AUTHOR_CHANGES;
  return VERDICT_MAP[verdict] || VERDICT_MAP.NEEDS_AUTHOR_CHANGES;
}

export function getStageMeta(stage: PullRequestStage): {
  label: string;
  shortLabel: string;
  tone: SemanticTone;
} {
  switch (stage) {
    case "UNREVIEWED":
      return { label: "待首次审查", shortLabel: "待审查", tone: "neutral" };
    case "REVIEWING":
      return { label: "AI 审查中", shortLabel: "审查中", tone: "cobalt" };
    case "REVIEW_FAILED":
      return { label: "审查失败", shortLabel: "审查失败", tone: "scarlet" };
    case "AWAITING_RESOLUTION":
      return { label: "待处理审查项", shortLabel: "待处理", tone: "scarlet" };
    case "READY_FOR_REREVIEW":
      return { label: "可重新审查", shortLabel: "可复审", tone: "cobalt" };
    case "READY_TO_MERGE":
      return { label: "审查通过 · 可合入", shortLabel: "可合入", tone: "emerald" };
    case "MERGED":
      return { label: "已合并", shortLabel: "已合并", tone: "emerald" };
    case "CLOSED":
      return { label: "已关闭", shortLabel: "已关闭", tone: "neutral" };
    default:
      return { label: "待首次审查", shortLabel: "待审查", tone: "neutral" };
  }
}

export function getRoleMeta(role?: UserRole | string): {
  label: string;
  shortLabel: string;
  tone: SemanticTone;
  desc: string;
} {
  switch (role) {
    case "admin":
      return {
        label: "管理员",
        shortLabel: "Admin",
        tone: "cobalt",
        desc: "可审查全仓 PR，管理成员角色与系统网关配置",
      };
    case "maintainer":
      return {
        label: "维护者",
        shortLabel: "Maintainer",
        tone: "emerald",
        desc: "可查看并审查全仓所有 PR，以本人 GitHub 账号操作",
      };
    default:
      return {
        label: "贡献者",
        shortLabel: "Contributor",
        tone: "amber",
        desc: "仅可见并自检本人提交的 PR",
      };
  }
}

export function getResolutionMeta(status?: FindingResolutionStatus | string): {
  label: string;
  tone: SemanticTone;
} {
  switch (status) {
    case "ADDRESSED":
      return { label: "已修复 · 待复审", tone: "emerald" };
    case "WONT_FIX":
      return { label: "无需处理 · 已说明", tone: "cobalt" };
    case "FALSE_POSITIVE":
      return { label: "误报 · 已入记忆库", tone: "neutral" };
    default:
      return { label: "待处理", tone: "scarlet" };
  }
}

export const SCORE_DIMENSIONS: { key: string; label: string; short: string }[] = [
  { key: "distributed_tx_safety", label: "事务不变量", short: "事务" },
  { key: "concurrency_and_lang_compat", label: "语言与并发", short: "并发" },
  { key: "norms_and_compliance", label: "ASF 与合规", short: "合规" },
  { key: "test_and_e2e_coverage", label: "单测与 E2E", short: "测试" },
  { key: "ci_health", label: "CI 健康度", short: "CI" },
  { key: "merge_conflict_readiness", label: "合入就绪度", short: "冲突" },
];

export function formatCountdown(seconds?: number | null): string {
  if (seconds == null) return "—";
  if (seconds <= 0) return "即将清理";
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
