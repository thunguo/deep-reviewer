"use client";

import { useEffect, useLayoutEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  GitPullRequest,
  Globe,
  Moon,
  RefreshCw,
  Search,
  Settings,
  ShieldCheck,
  Sun,
  Users,
} from "lucide-react";
import { toast } from "sonner";
import type { FindingResolutionStatus, UserRole } from "@/lib/types";
import { api, getStoredToken, setStoredToken } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { getRoleMeta, getVerdictMeta } from "@/lib/format";
import { AdminUsersView } from "@/components/AdminUsersView";
import { MatrixLoader } from "@/components/beautifului/primitives";
import {
  AppSidebar,
  isViewAllowedForRole,
  type WorkspaceViewId,
} from "@/components/AppShell";
import { CommandPalette } from "@/components/CommandPalette";
import type { CIDiagnosisResult } from "@/components/ConflictsStudio";
import { GitHubPATDialog } from "@/components/GitHubPATDialog";
import { LoginScreen } from "@/components/LoginScreen";
import { OnboardingWizard } from "@/components/OnboardingWizard";
import { PatrolDashboard } from "@/components/PatrolDashboard";
import { PullRequestDirectory } from "@/components/PullRequestDirectory";
import { ReviewStudio } from "@/components/ReviewStudio";
import { SettingsConsole } from "@/components/SettingsConsole";
import { Button } from "@/components/ui/button";

const THEME_STORAGE_KEY = "deepreviewer_theme";

function getInitialDarkTheme() {
  if (typeof window === "undefined") return true;
  try {
    return window.localStorage.getItem(THEME_STORAGE_KEY) !== "light";
  } catch {
    return true;
  }
}

export function WorkbenchApp() {
  const qc = useQueryClient();
  const { locale, setLocale, toggleLocale, t } = useI18n();
  const [darkTheme, setDarkTheme] = useState(getInitialDarkTheme);
  const [token, setToken] = useState<string | null>(null);
  const [authHydrated, setAuthHydrated] = useState(false);

  const [activeView, setActiveView] = useState<WorkspaceViewId>("prs");
  const [selectedRepoId, setSelectedRepoId] = useState<string | null>(null);
  const [selectedPrId, setSelectedPrId] = useState<string | null>(null);
  const [selectedRunHistoryId, setSelectedRunHistoryId] = useState<string | null>(null);
  const [selectedFindingIds, setSelectedFindingIds] = useState<string[]>([]);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [ciDiagnosisByPr, setCiDiagnosisByPr] = useState<
    Record<string, CIDiagnosisResult>
  >({});

  // Clean spacious defaults: right AI drawer closed until toggled
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [traceDrawerOpen, setTraceDrawerOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);
  const [patDialogOpen, setPatDialogOpen] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const urlToken = params.get("token");
    if (urlToken) {
      setStoredToken(urlToken);
      setToken(urlToken);
      window.history.replaceState({}, "", "/");
    } else {
      setToken(getStoredToken());
    }
    setAuthHydrated(true);
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const onUnauthorized = () => {
      setStoredToken(null);
      setToken(null);
    };
    window.addEventListener("deepreviewer:unauthorized", onUnauthorized);
    return () => window.removeEventListener("deepreviewer:unauthorized", onUnauthorized);
  }, []);

  function toggleTheme() {
    const nextDarkTheme = !darkTheme;
    setDarkTheme(nextDarkTheme);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, nextDarkTheme ? "dark" : "light");
    } catch {
      // Keep the in-memory preference when browser storage is unavailable.
    }
  }

  useLayoutEffect(() => {
    document.documentElement.classList.toggle("light-theme", !darkTheme);
  }, [darkTheme]);

  // Global keyboard shortcuts: Cmd/Ctrl+K, T (AI drawer), [ (sidebar)
  useEffect(() => {
    if (!token) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandOpen((o) => !o);
        return;
      }
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "t") {
        setTraceDrawerOpen((v) => !v);
      } else if (e.key === "[") {
        setSidebarCollapsed((v) => !v);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [token]);

  const authConfigQuery = useQuery({
    queryKey: ["auth-config"],
    queryFn: () => api.getAuthConfig(),
  });

  const setupStatusQuery = useQuery({
    queryKey: ["setup-status"],
    queryFn: () => api.getSetupStatus(),
  });

  const meQuery = useQuery({
    queryKey: ["me", token],
    queryFn: () => api.getMe(),
    enabled: Boolean(token),
  });

  const user = meQuery.data;
  const isAuthed = Boolean(token && meQuery.isSuccess && user);
  const userRole: UserRole = user?.role || "contributor";
  const isAdmin = isAuthed && userRole === "admin";
  const isMaintainerOrAdmin =
    isAuthed && (userRole === "admin" || userRole === "maintainer");

  useEffect(() => {
    if (user && !isViewAllowedForRole(activeView, user.role)) {
      setActiveView("prs");
    }
    if (user?.ui_language === "zh-CN" || user?.ui_language === "en-US") {
      setLocale(user.ui_language);
    }
  }, [user, activeView, setLocale]);

  const reposQuery = useQuery({
    queryKey: ["repos", token],
    queryFn: () => api.listRepos(),
    enabled: isAuthed,
  });

  const prsQuery = useQuery({
    queryKey: ["prs", selectedRepoId, token],
    queryFn: () => api.listPullRequests(selectedRepoId || undefined),
    enabled: isAuthed,
  });

  const conflictsQuery = useQuery({
    queryKey: ["conflicts", token],
    queryFn: () => api.listConflicts(),
    enabled: isAuthed,
  });

  const workspacesQuery = useQuery({
    queryKey: ["workspaces", token, userRole],
    queryFn: () => api.listWorkspaces(),
    enabled: isMaintainerOrAdmin,
  });

  const patrolQuery = useQuery({
    queryKey: ["patrol", token, userRole],
    queryFn: () => api.listPatrolReports(),
    enabled: isMaintainerOrAdmin,
  });

  const packsQuery = useQuery({
    queryKey: ["packs", token, userRole],
    queryFn: () => api.getPacks(),
    enabled: isAdmin,
  });

  const settingsQuery = useQuery({
    queryKey: ["settings", token, userRole],
    queryFn: () => api.getSettings(),
    enabled: isAdmin,
  });

  const adminUsersQuery = useQuery({
    queryKey: ["admin-users", token, userRole],
    queryFn: () => api.listAdminUsers(),
    enabled: isAdmin,
  });

  const prs = prsQuery.data?.prs || [];
  const repositories = reposQuery.data?.repositories || [];
  const activeRepository =
    repositories.find((r) => r.id === selectedRepoId) || repositories[0] || null;
  const validSelectedPr = prs.find((p) => p.id === selectedPrId);
  const activePrId = validSelectedPr?.id || prs[0]?.id || null;

  const prDetailQuery = useQuery({
    queryKey: ["pr-detail", activePrId, selectedRunHistoryId, token],
    queryFn: () => api.getPullRequest(activePrId!, selectedRunHistoryId),
    enabled: Boolean(isAuthed && activePrId),
    refetchInterval: (q) => {
      const st = q.state.data?.active_review?.status;
      const diagSt = q.state.data?.pr?.ci_summary?.ai_diagnosis?.status;
      const digestSt = q.state.data?.pr?.pr_digest?.status;
      return st === "QUEUED" ||
        st === "RUNNING" ||
        diagSt === "RUNNING" ||
        digestSt === "RUNNING"
        ? 3000
        : false;
    },
  });

  const activePr = prDetailQuery.data?.pr || prs.find((p) => p.id === activePrId) || null;
  const activeReview = prDetailQuery.data?.active_review || null;

  useEffect(() => {
    if (activeReview?.findings) {
      setSelectedFindingIds(
        activeReview.findings
          .filter((f) => f.status === "PENDING" && f.resolution_status !== "FALSE_POSITIVE")
          .map((f) => f.id)
      );
    } else {
      setSelectedFindingIds([]);
    }
  }, [activeReview?.id, activeReview?.findings]);

  const handlePersonaLogin = async (login: string, name: string) => {
    setBusyAction("login");
    try {
      const res = await api.devLogin(login, name);
      qc.clear();
      setStoredToken(res.access_token);
      setToken(res.access_token);
      setSelectedPrId(null);
      setSelectedRunHistoryId(null);
      setActiveView("prs");
      toast.success(`已登录 @${res.user.github_login}（${getRoleMeta(res.user.role).label}）`);
    } catch (e) {
      toast.error(`登录失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleSoloLogin = async (password: string) => {
    setBusyAction("login");
    try {
      const res = await api.soloLogin(password);
      qc.clear();
      setStoredToken(res.access_token);
      setToken(res.access_token);
      setSelectedPrId(null);
      setSelectedRunHistoryId(null);
      setActiveView("prs");
      toast.success(`已登录 @${res.github_login}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleOnboardingComplete = (accessToken: string) => {
    qc.clear();
    setStoredToken(accessToken);
    setToken(accessToken);
    setSelectedPrId(null);
    setSelectedRunHistoryId(null);
    setActiveView("prs");
    toast.success("DeepReviewer 实例初始化完成");
  };

  const handleSyncPullRequests = async () => {
    setBusyAction("sync-prs");
    try {
      const res = await api.syncPullRequests(selectedRepoId || undefined);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail"] });
      toast.success(
        res.synced_count > 0
          ? `已同步 ${res.synced_count} 个 Pull Request`
          : "PR 列表已是最新状态"
      );
    } catch (e) {
      toast.error(`同步失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleTriggerAutoReviewScan = async () => {
    setBusyAction("auto-review-scan");
    try {
      const res = await api.triggerAutoReviewScan(selectedRepoId || undefined, 2);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success(res.message);
    } catch (e) {
      toast.error(`启动自动预审失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleRegenerateDigest = async () => {
    if (!activePr) return;
    setBusyAction(`digest-pr-${activePr.id}`);
    try {
      await api.regeneratePRDigest(activePr.id);
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success("已更新 AI 变更导读");
    } catch (e) {
      toast.error(`刷新导读失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleRefreshSinglePr = async () => {
    if (!activePr) return;
    setBusyAction(`refresh-pr-${activePr.id}`);
    try {
      await api.refreshPullRequest(activePr.id);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      toast.success(`已从 GitHub 同步 PR #${activePr.pr_number} 最新状态`);
    } catch (e) {
      toast.error(`刷新失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleStartOrReReviewPr = async (targetPrId: string) => {
    setBusyAction(`review-pr-${targetPrId}`);
    try {
      const res = await api.reviewPullRequest(targetPrId, true);
      setSelectedPrId(targetPrId);
      setSelectedRunHistoryId(null);
      setActiveView("studio");
      setTraceDrawerOpen(true);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail", targetPrId] });
      await qc.invalidateQueries({ queryKey: ["workspaces"] });
      await qc.invalidateQueries({ queryKey: ["conflicts"] });
      const st = res.active_review?.status;
      if (st === "QUEUED" || st === "RUNNING") {
        toast.success(`已启动 PR #${res.pr.pr_number} 深度审查`, {
          description: "可在右侧实时查看 DeepAgents 推理进度，完成后页面将自动刷新",
        });
      } else {
        const vm = getVerdictMeta(res.active_review?.merge_verdict);
        toast.success(`PR #${res.pr.pr_number} 审查完成 · ${vm.label}`);
      }
    } catch (e) {
      toast.error(`无法执行审查: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleAskQuestion = async (question: string) => {
    if (!activePr) return;
    setBusyAction(`ask-pr-${activePr.id}`);
    try {
      await api.askPullRequestQuestion(
        activePr.id,
        question,
        activeReview?.id || null
      );
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
    } catch (e) {
      toast.error(`追问失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleDiagnoseCI = async (checkName: string, detailText?: string) => {
    if (!activePr) return;
    setBusyAction(`ci-diag-${activePr.id}`);
    try {
      const prompt = `请针对本 PR 的 CI 失败项「${checkName}」分析失败根因，并结合本次 PR 的代码变更和当前仓库规范给出具体的代码或配置修复建议。${
        detailText ? `\n\n失败详情：\n${detailText}` : ""
      }`;
      const res = await api.askPullRequestQuestion(
        activePr.id,
        prompt,
        activeReview?.id || null
      );
      setCiDiagnosisByPr((prev) => ({
        ...prev,
        [activePr.id]: {
          checkName,
          markdown: res.answer_markdown,
          model: res.model,
        },
      }));
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
    } catch (e) {
      toast.error(`CI AI 诊断失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleReDiagnoseCI = async () => {
    if (!activePr) return;
    setBusyAction(`ci-diag-${activePr.id}`);
    try {
      const res = await api.diagnosePullRequestCI(activePr.id);
      if (res.ai_diagnosis?.markdown) {
        setCiDiagnosisByPr((prev) => {
          const next = { ...prev };
          delete next[activePr.id];
          return next;
        });
      }
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      toast.success("已更新 AI CI 失败诊断");
    } catch (e) {
      toast.error(`更新 CI 诊断失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleBindPAT = async (rawToken: string) => {
    setBusyAction("bind-pat");
    try {
      const res = await api.bindPersonalPAT(rawToken);
      await qc.invalidateQueries({ queryKey: ["me"] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail"] });
      toast.success(`已为 @${res.pat_login} 加密绑定本人 Classic PAT`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeletePAT = async () => {
    setBusyAction("bind-pat");
    try {
      await api.deletePersonalPAT();
      await qc.invalidateQueries({ queryKey: ["me"] });
      toast.success("已解除绑定个人 Classic PAT");
    } catch (e) {
      toast.error(`解绑失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleApproveCI = async () => {
    if (!activePr) return;
    setBusyAction(`ci-approve-${activePr.id}`);
    try {
      const res = await api.approvePullRequestCI(activePr.id);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      toast.success(
        `已以 @${res.acted_as_github_login} 身份批准并启动 ${res.approved_count} 个 GitHub Actions 工作流`
      );
    } catch (e) {
      const msg = (e as Error).message;
      toast.error(`审批工作流失败: ${msg}`);
      if (msg.includes("Classic PAT") || msg.includes("OAuth App")) {
        setPatDialogOpen(true);
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleResolveFinding = async (
    findingId: string,
    status: FindingResolutionStatus,
    note = ""
  ) => {
    if (!activePr) return;
    try {
      const res = await api.resolveFinding(activePr.id, findingId, status, note);
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      if (res.memory_updated) {
        toast.success("已标记误报并写入仓库记忆库");
      }
    } catch (e) {
      toast.error(`操作失败: ${(e as Error).message}`);
    }
  };

  const handleApprovePullRequest = async (body = "") => {
    if (!activePr) return;
    setBusyAction(`approve-pr-${activePr.id}`);
    try {
      const res = await api.approvePullRequest(activePr.id, body);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      toast.success(
        `已以 @${res.approved_by_login} 身份批准 PR #${activePr.pr_number}（计入合入门槛）`
      );
    } catch (e) {
      const msg = (e as Error).message;
      toast.error(`Approve 失败: ${msg}`);
      if (msg.includes("Classic PAT") || msg.includes("OAuth App")) {
        setPatDialogOpen(true);
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleMergePullRequest = async (method: "squash" | "merge" | "rebase") => {
    if (!activePr) return;
    setBusyAction(`merge-pr-${activePr.id}`);
    try {
      const res = await api.mergePullRequest(activePr.id, method);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["workspaces"] });
      toast.success(`已以 @${res.merged_by_login} 身份合并 PR #${activePr.pr_number}`);
    } catch (e) {
      const msg = (e as Error).message;
      toast.error(`合并失败: ${msg}`);
      if (msg.includes("Classic PAT") || msg.includes("OAuth App")) {
        setPatDialogOpen(true);
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handlePublishSelected = async (event: "COMMENT" | "REQUEST_CHANGES") => {
    if (!activeReview || !activePr) return;
    setBusyAction("publish");
    try {
      const res = await api.publishReview(activeReview.id, selectedFindingIds, event);
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success(
        `已以 @${res.acted_as_github_login} 身份发布 Review（含 ${res.published_count} 条意见）`
      );
    } catch (e) {
      const msg = (e as Error).message;
      if (msg.includes("已由 @") || msg.includes("请勿重复提交")) {
        toast.info(msg);
        await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
        await qc.invalidateQueries({ queryKey: ["prs"] });
      } else {
        toast.error(`发布失败: ${msg}`);
        if (msg.includes("Classic PAT") || msg.includes("OAuth App")) {
          setPatDialogOpen(true);
        }
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleWorkspaceAction = async (wsId: string, action: "suspend" | "destroy") => {
    setBusyAction(`ws-${action}`);
    try {
      if (action === "suspend") {
        await api.suspendWorkspace(wsId);
        toast.success("工作区已挂起");
      } else {
        await api.destroyWorkspace(wsId);
        toast.success("工作区已销毁");
      }
      await qc.invalidateQueries({ queryKey: ["workspaces"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail"] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
    } catch (e) {
      toast.error(`操作失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handlePublishConflict = async (conflictId: string) => {
    setBusyAction(`conflict-${conflictId}`);
    try {
      const res = await api.publishConflict(conflictId, false);
      await qc.invalidateQueries({ queryKey: ["conflicts"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail"] });
      toast.success(
        `已以 @${res.acted_as_github_login || user?.github_login} 身份发布冲突补丁`
      );
    } catch (e) {
      const msg = (e as Error).message;
      if (msg.includes("已由 @") || msg.includes("请勿重复提交")) {
        toast.info(msg);
        await qc.invalidateQueries({ queryKey: ["conflicts"] });
        await qc.invalidateQueries({ queryKey: ["pr-detail"] });
      } else {
        toast.error(`发布失败: ${msg}`);
        if (msg.includes("Classic PAT") || msg.includes("OAuth App")) {
          setPatDialogOpen(true);
        }
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleGenerateConflictDraft = async () => {
    if (!activePr) return;
    setBusyAction(`resolve-conflict-${activePr.id}`);
    try {
      const res = await api.generateConflictDraft(activePr.id);
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["conflicts"] });
      if (res.no_conflict) {
        toast.success("最新主干与该 PR 已无合并冲突");
      } else {
        toast.success("已生成冲突消解草案，请审阅 Diff 后决定是否推送或发布");
      }
    } catch (e) {
      toast.error(`生成冲突草案失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handlePushConflictDraft = async (conflictId: string) => {
    if (!activePr) return;
    setBusyAction(`push-conflict-${conflictId}`);
    try {
      const res = await api.pushConflictDraftToBranch(activePr.id, conflictId);
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["conflicts"] });
      toast.success(
        `已以 @${res.acted_as_github_login} 身份推送消解提交 (${res.pushed_commit_sha.slice(0, 7)}) 至 ${res.target_branch}`
      );
    } catch (e) {
      const msg = (e as Error).message;
      if (msg.includes("已由 @") || msg.includes("请勿重复提交")) {
        toast.info(msg);
        await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
        await qc.invalidateQueries({ queryKey: ["prs"] });
        await qc.invalidateQueries({ queryKey: ["conflicts"] });
      } else {
        toast.error(`推送失败: ${msg}`);
        if (msg.includes("Classic PAT") || msg.includes("OAuth App")) {
          setPatDialogOpen(true);
        }
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleDiscardConflictDraft = async (conflictId: string) => {
    if (!activePr) return;
    try {
      await api.discardConflictDraft(activePr.id, conflictId);
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["conflicts"] });
      toast.success("已放弃冲突消解草案");
    } catch (e) {
      toast.error(`操作失败: ${(e as Error).message}`);
    }
  };

  const handleRunPatrol = async (repoId: string) => {
    setBusyAction(`patrol-${repoId}`);
    try {
      await api.runPatrolNow(repoId);
      await qc.invalidateQueries({ queryKey: ["patrol"] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success("巡检完成");
    } catch (e) {
      toast.error(`巡检失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleUpdateUserRole = async (
    targetUserId: string,
    role: UserRole,
    ghPerms?: Record<string, string>
  ) => {
    setBusyAction(`role-${targetUserId}`);
    try {
      const res = await api.updateUserRole(targetUserId, role, ghPerms);
      await qc.invalidateQueries({ queryKey: ["admin-users"] });
      await qc.invalidateQueries({ queryKey: ["auth-config"] });
      await qc.invalidateQueries({ queryKey: ["me"] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail"] });
      toast.success(`已更新 @${res.user.github_login} 为 ${getRoleMeta(res.user.role).label}`);
    } catch (e) {
      toast.error(`更新失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleSyncUserPermissions = async (targetUserId: string) => {
    setBusyAction(`role-${targetUserId}`);
    try {
      const res = await api.syncUserPermissions(targetUserId);
      await qc.invalidateQueries({ queryKey: ["admin-users"] });
      await qc.invalidateQueries({ queryKey: ["me"] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success(`已同步 @${res.user.github_login} 仓库权限`);
    } catch (e) {
      toast.error(`同步权限失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleAddRepo = async (
    fullName: string,
    options?: {
      cloneUrl?: string;
      forgeApiBaseUrl?: string;
      reviewLanguage?: "auto" | "en" | "zh";
      sandboxMode?: "auto" | "custom_image" | "readonly_no_sandbox";
    }
  ) => {
    setBusyAction("add-repo");
    try {
      const res = await api.createRepo({
        full_name: fullName,
        clone_url: options?.cloneUrl,
        forge_api_base_url: options?.forgeApiBaseUrl,
        review_language: options?.reviewLanguage,
        sandbox_mode: options?.sandboxMode,
      });
      await qc.invalidateQueries({ queryKey: ["repos"] });
      toast.success(`已添加仓库 ${res.repository.full_name}`);
    } catch (e) {
      toast.error(`添加失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleUpdateRepo = async (
    repoId: string,
    payload: Record<string, unknown>
  ) => {
    setBusyAction(`update-repo-${repoId}`);
    try {
      const res = await api.updateRepo(repoId, payload);
      await qc.invalidateQueries({ queryKey: ["repos"] });
      toast.success(`已更新仓库 ${res.repository.full_name} 配置`);
    } catch (e) {
      toast.error(`更新失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeleteRepo = async (repoId: string) => {
    try {
      await api.deleteRepo(repoId);
      if (selectedRepoId === repoId) setSelectedRepoId(null);
      await qc.invalidateQueries({ queryKey: ["repos"] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success("已移除仓库");
    } catch (e) {
      toast.error(`移除失败: ${(e as Error).message}`);
    }
  };

  const handleSaveSettings = async (payload: Record<string, unknown>) => {
    setBusyAction("save-settings");
    try {
      await api.updateSettings(payload);
      await qc.invalidateQueries({ queryKey: ["settings"] });
      toast.success("设置已保存");
    } catch (e) {
      toast.error(`保存失败: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  if (!authHydrated || (token && meQuery.isLoading)) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-shell text-foreground">
        <MatrixLoader label="正在加载..." />
      </div>
    );
  }

  if (!token || !user) {
    const setupStatus = setupStatusQuery.data;
    if (
      setupStatus &&
      !setupStatus.onboarding_completed &&
      setupStatus.deployment_mode === "solo" &&
      !authConfigQuery.data?.enable_dev_auth
    ) {
      return (
        <OnboardingWizard
          darkTheme={darkTheme}
          onToggleTheme={toggleTheme}
          onCompleted={handleOnboardingComplete}
        />
      );
    }

    return (
      <LoginScreen
        darkTheme={darkTheme}
        authConfig={authConfigQuery.data}
        setupStatus={setupStatus}
        onToggleTheme={toggleTheme}
        onPersonaLogin={handlePersonaLogin}
        onSoloLogin={handleSoloLogin}
        isBusy={busyAction === "login"}
      />
    );
  }

  const conflicts = conflictsQuery.data?.conflicts || [];
  const workspaces = workspacesQuery.data?.workspaces || [];
  const patrolReports = patrolQuery.data?.reports || [];
  const adminUsers = adminUsersQuery.data?.users || [];
  const devAccounts = authConfigQuery.data?.enable_dev_auth
    ? authConfigQuery.data.dev_accounts
    : [];

  const mobileNavItems = (
    [
      {
        id: "prs" as WorkspaceViewId,
        label: userRole === "contributor" ? "我的 PR" : "Pull Requests",
        icon: GitPullRequest,
      },
      { id: "patrol" as WorkspaceViewId, label: "巡检", icon: ShieldCheck },
      { id: "users" as WorkspaceViewId, label: "成员", icon: Users },
      { id: "settings" as WorkspaceViewId, label: "设置", icon: Settings },
    ] as const
  ).filter((it) => isViewAllowedForRole(it.id, userRole));

  return (
    <div className="flex min-h-screen flex-col bg-shell text-foreground lg:h-screen lg:flex-row lg:overflow-hidden">
      {/* Desktop Left Sidebar */}
      <AppSidebar
        activeView={activeView}
        onSelectView={setActiveView}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        prs={prs}
        activePrId={activePrId}
        onSelectPr={(id) => {
          setSelectedPrId(id);
          setSelectedRunHistoryId(null);
        }}
        activeRepository={activeRepository}
        devAccounts={devAccounts}
        user={user}
        darkTheme={darkTheme}
        onToggleTheme={toggleTheme}
        onOpenCommandPalette={() => setCommandOpen(true)}
        onOpenPatDialog={() => setPatDialogOpen(true)}
        onSwitchPersona={handlePersonaLogin}
        onSignOut={() => {
          setStoredToken(null);
          setToken(null);
          qc.clear();
        }}
      />

      {/* Mobile Compact Header (< lg) */}
      <header className="flex items-center justify-between gap-2 border-b border-border bg-background px-4 py-3 lg:hidden">
        <span className="text-sm font-semibold">DeepReviewer</span>

        <div className="flex items-center gap-1.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={toggleLocale}
            className="gap-1 font-mono-code text-xs"
            aria-label={t("common.language")}
          >
            <Globe className="h-3.5 w-3.5" />
            <span>{locale === "zh-CN" ? "EN" : "中"}</span>
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={() => setCommandOpen(true)}
            aria-label={t("common.search")}
          >
            <Search className="h-4 w-4" />
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={toggleTheme}
            aria-label="切换主题"
          >
            {darkTheme ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="xs"
            disabled={busyAction === "sync-prs"}
            onClick={handleSyncPullRequests}
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${busyAction === "sync-prs" ? "animate-spin" : ""}`}
            />
            <span>同步</span>
          </Button>
        </div>
      </header>

      {/* Mobile Nav (< lg) */}
      <nav className="flex items-center gap-1 overflow-x-auto border-b border-border bg-rail px-3 py-1.5 text-[13px] lg:hidden">
        {mobileNavItems.map((it) => {
          const Icon = it.icon;
          const active =
            activeView === it.id || (it.id === "prs" && activeView === "studio");
          return (
            <button
              key={it.id}
              type="button"
              onClick={() => setActiveView(it.id)}
              className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium ${
                active ? "bg-card text-foreground shadow-xs" : "text-muted-foreground"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              <span>{it.label}</span>
            </button>
          );
        })}
      </nav>

      {/* Main Inset Workspace Canvas */}
      <main className="flex min-h-0 min-w-0 flex-1 flex-col bg-background lg:m-2 lg:ml-0 lg:overflow-hidden lg:rounded-xl lg:border lg:border-border">
        {activeView === "prs" && (
          <div className="flex-1 overflow-y-auto">
            <PullRequestDirectory
              prs={prs}
              repositories={repositories}
              selectedRepoId={selectedRepoId}
              onSelectRepoId={setSelectedRepoId}
              user={user}
              isSyncing={busyAction === "sync-prs"}
              isScanningAutoReview={busyAction === "auto-review-scan"}
              busyPrId={
                busyAction?.startsWith("review-pr-")
                  ? busyAction.replace("review-pr-", "")
                  : null
              }
              onSyncPullRequests={handleSyncPullRequests}
              onTriggerAutoReviewScan={handleTriggerAutoReviewScan}
              onOpenPullRequest={(prId) => {
                setSelectedPrId(prId);
                setSelectedRunHistoryId(null);
                setActiveView("studio");
              }}
              onQuickStartReview={(prId) => handleStartOrReReviewPr(prId)}
            />
          </div>
        )}

        {activeView === "studio" && (
          <div className="flex min-h-0 flex-1 flex-col lg:overflow-hidden">
            {activePr ? (
              <ReviewStudio
                pr={activePr}
                detail={activeReview}
                user={user}
                conflicts={conflicts}
                selectedFindingIds={selectedFindingIds}
                busyAction={busyAction}
                darkTheme={darkTheme}
                traceDrawerOpen={traceDrawerOpen}
                ciDiagnosis={ciDiagnosisByPr[activePr.id] || null}
                isDiagnosingCI={busyAction === `ci-diag-${activePr.id}`}
                isApprovingCI={busyAction === `ci-approve-${activePr.id}`}
                onBackToDirectory={() => setActiveView("prs")}
                onToggleTraceDrawer={() => setTraceDrawerOpen((v) => !v)}
                onSetTraceDrawerOpen={setTraceDrawerOpen}
                onSelectRunHistory={(runId) => setSelectedRunHistoryId(runId)}
                onRefreshFromGitHub={handleRefreshSinglePr}
                onStartOrReReview={() => handleStartOrReReviewPr(activePr.id)}
                onAskQuestion={handleAskQuestion}
                onApproveCI={handleApproveCI}
                onOpenPatDialog={() => setPatDialogOpen(true)}
                onReDiagnoseCI={handleReDiagnoseCI}
                onDiagnoseCI={handleDiagnoseCI}
                onRegenerateDigest={handleRegenerateDigest}
                onGenerateConflictDraft={handleGenerateConflictDraft}
                onPushConflictDraft={handlePushConflictDraft}
                onDiscardConflictDraft={handleDiscardConflictDraft}
                onApprovePullRequest={handleApprovePullRequest}
                onMergePullRequest={handleMergePullRequest}
                onResolveFinding={handleResolveFinding}
                onToggleSelectFinding={(id) =>
                  setSelectedFindingIds((prev) =>
                    prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
                  )
                }
                onSelectFindingBatch={(ids) => setSelectedFindingIds(ids)}
                onPublishSelected={handlePublishSelected}
                onWorkspaceAction={handleWorkspaceAction}
                onPublishConflict={handlePublishConflict}
                onNotify={(msg) => toast.info(msg)}
              />
            ) : (
              <div className="flex flex-1 flex-col items-center justify-center gap-3 p-10 text-center">
                <p className="text-sm font-medium text-foreground">未选择 Pull Request</p>
                <Button type="button" size="sm" onClick={() => setActiveView("prs")}>
                  返回 PR 列表
                </Button>
              </div>
            )}
          </div>
        )}

        {activeView === "patrol" && isMaintainerOrAdmin && (
          <div className="flex-1 overflow-y-auto">
            <PatrolDashboard
              reports={patrolReports}
              repositories={repositories}
              busyAction={busyAction}
              onRunPatrol={handleRunPatrol}
              onOpenPrByNumber={(prNum) => {
                const match = prs.find((p) => p.pr_number === prNum);
                if (match) {
                  setSelectedPrId(match.id);
                  setSelectedRunHistoryId(null);
                  setActiveView("studio");
                } else {
                  setActiveView("prs");
                }
              }}
            />
          </div>
        )}

        {activeView === "users" && isAdmin && (
          <div className="flex-1 overflow-y-auto">
            <AdminUsersView
              users={adminUsers}
              repositories={repositories}
              currentUser={user}
              enableDevAuth={Boolean(authConfigQuery.data?.enable_dev_auth)}
              busyUserId={
                busyAction?.startsWith("role-")
                  ? busyAction.replace("role-", "")
                  : null
              }
              onUpdateRole={handleUpdateUserRole}
              onSyncPermissions={handleSyncUserPermissions}
            />
          </div>
        )}

        {activeView === "settings" && isAdmin && (
          <div className="flex-1 overflow-y-auto">
            <SettingsConsole
              repositories={repositories}
              packs={packsQuery.data?.packs || []}
              workspaces={workspaces}
              settings={settingsQuery.data}
              busyAction={busyAction}
              onAddRepo={handleAddRepo}
              onUpdateRepo={handleUpdateRepo}
              onDeleteRepo={handleDeleteRepo}
              onSaveSettings={handleSaveSettings}
              onDestroyWorkspace={(wsId) => handleWorkspaceAction(wsId, "destroy")}
              onReapExpiredWorkspaces={async () => {
                const res = await api.reapExpiredWorkspaces();
                await qc.invalidateQueries({ queryKey: ["workspaces"] });
                toast.success(`已清理 ${res.count} 个过期沙箱`);
              }}
            />
          </div>
        )}
      </main>

      <GitHubPATDialog
        open={patDialogOpen}
        onClose={() => setPatDialogOpen(false)}
        user={user}
        isBusy={busyAction === "bind-pat"}
        onBindPAT={handleBindPAT}
        onDeletePAT={handleDeletePAT}
      />

      {/* Command Palette (Cmd/Ctrl + K) */}
      <CommandPalette
        open={commandOpen}
        onOpenChange={setCommandOpen}
        prs={prs}
        userRole={userRole}
        darkTheme={darkTheme}
        onSelectPr={(id) => {
          setSelectedPrId(id);
          setSelectedRunHistoryId(null);
        }}
        onSwitchView={setActiveView}
        onSyncPrs={handleSyncPullRequests}
        onReReview={
          activePr && activePr.can_re_review
            ? () => handleStartOrReReviewPr(activePr.id)
            : undefined
        }
        onToggleTrace={() => setTraceDrawerOpen((v) => !v)}
        onToggleTheme={toggleTheme}
      />
    </div>
  );
}
