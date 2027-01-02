"use client";

import { useCallback, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BarChart3,
  FolderGit2,
  Globe,
  Inbox,
  Moon,
  RefreshCw,
  Search,
  Settings,
  Sun,
} from "lucide-react";
import { Button } from "@astryxdesign/core/Button";
import type { FindingResolutionStatus, UserRole } from "@/lib/types";
import { api, getStoredToken, setStoredToken } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useNotify } from "@/lib/notify";
import { useThemeMode } from "@/lib/theme-mode";
import { getRoleMeta, getVerdictMeta } from "@/lib/format";
import {
  buildAppUrl,
  parseAppLocation,
  type InboxQueueId,
  type RepoWorkspaceTabId,
  type SettingsSectionId,
  type StudioLensId,
  type StudioTabId,
  type WorkspaceViewId,
} from "@/lib/routes";
import { ReviewOSShell, isViewAllowedForRole } from "@/shell/ReviewOSShell";
import { CommandPalette } from "@/shell/CommandPalette";
import { DecisionInboxView } from "@/views/inbox/DecisionInboxView";
import { ZenReviewStudio } from "@/views/studio/ZenReviewStudio";
import type { CopilotAskPayload } from "@/views/studio/copilot/copilotUtils";
import { RepositoriesDirectoryView } from "@/views/repositories/RepositoriesDirectoryView";
import { RepositoryWorkspaceView } from "@/views/repositories/RepositoryWorkspaceView";
import { InstanceSettingsView } from "@/views/settings/InstanceSettingsView";
import { AnalyticsDashboard } from "@/components/AnalyticsDashboard";
import type { CIDiagnosisResult } from "@/components/ConflictsStudio";
import { GitHubPATDialog } from "@/components/GitHubPATDialog";
import { KeyboardShortcutsModal } from "@/components/KeyboardShortcutsModal";
import { LoginScreen } from "@/components/LoginScreen";
import { OnboardingWizard } from "@/components/OnboardingWizard";

export function WorkbenchApp() {
  const qc = useQueryClient();
  const { locale, setLocale, toggleLocale, t } = useI18n();
  const toast = useNotify();
  const { darkTheme, toggleTheme } = useThemeMode();
  const [token, setToken] = useState<string | null>(null);
  const [authHydrated, setAuthHydrated] = useState(false);

  const [activeView, setActiveView] = useState<WorkspaceViewId>("inbox");
  const [inboxQueue, setInboxQueue] = useState<InboxQueueId>("all");
  const [studioLens, setStudioLens] = useState<StudioLensId>("code");
  const [studioTab, setStudioTab] = useState<StudioTabId>("diff");
  const [repoTab, setRepoTab] = useState<RepoWorkspaceTabId>("prs");
  const [settingsSection, setSettingsSection] = useState<SettingsSectionId>("ai");
  const [selectedRepoId, setSelectedRepoId] = useState<string | null>(null);
  const [analyticsDays, setAnalyticsDays] = useState<number>(30);
  const [selectedPrId, setSelectedPrId] = useState<string | null>(null);
  const [selectedRunHistoryId, setSelectedRunHistoryId] = useState<string | null>(null);
  const [selectedFindingIds, setSelectedFindingIds] = useState<string[]>([]);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [ciDiagnosisByPr, setCiDiagnosisByPr] = useState<
    Record<string, CIDiagnosisResult>
  >({});

  // Auto-zen collapse: sidebar collapses smoothly when entering Zen Review Studio
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [preZenSidebarCollapsed, setPreZenSidebarCollapsed] = useState(false);
  const [traceDrawerOpen, setTraceDrawerOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [patDialogOpen, setPatDialogOpen] = useState(false);

  const navigateTo = useCallback(
    (
      next: {
        view: WorkspaceViewId;
        inboxQueue?: InboxQueueId;
        prId?: string | null;
        studioLens?: StudioLensId;
        studioTab?: StudioTabId;
        repoId?: string | null;
        repoTab?: RepoWorkspaceTabId;
        settingsSection?: SettingsSectionId;
      },
      options?: { replace?: boolean }
    ) => {
      // Auto-collapse sidebar on entering Zen Studio, restore on exit
      if (next.view === "studio" && activeView !== "studio") {
        setPreZenSidebarCollapsed(sidebarCollapsed);
        setSidebarCollapsed(true);
      } else if (next.view !== "studio" && activeView === "studio") {
        setSidebarCollapsed(preZenSidebarCollapsed);
      }

      setActiveView(next.view);
      if (next.inboxQueue !== undefined) {
        setInboxQueue(next.inboxQueue);
      }
      if (next.view === "studio" && next.prId !== undefined) {
        setSelectedPrId(next.prId);
      }
      if (next.studioLens !== undefined) {
        setStudioLens(next.studioLens);
      }
      if (next.studioTab !== undefined) {
        setStudioTab(next.studioTab);
      } else if (next.view !== "studio") {
        setStudioTab("diff");
      }
      if (next.repoTab !== undefined) {
        setRepoTab(next.repoTab);
      }
      if (next.settingsSection !== undefined) {
        setSettingsSection(next.settingsSection);
      }
      if (next.repoId !== undefined) {
        setSelectedRepoId(next.repoId);
      }
      if (typeof window !== "undefined") {
        const targetUrl = buildAppUrl({
          view: next.view,
          inboxQueue: next.inboxQueue ?? inboxQueue,
          prId: next.prId !== undefined ? next.prId : selectedPrId,
          studioLens: next.studioLens ?? (next.view === "studio" ? studioLens : "code"),
          studioTab: next.studioTab ?? (next.view === "studio" ? studioTab : "diff"),
          repoId: next.repoId !== undefined ? next.repoId : selectedRepoId,
          repoTab: next.repoTab ?? repoTab,
          settingsSection: next.settingsSection ?? settingsSection,
        });
        const currentUrl = `${window.location.pathname}${window.location.search}`;
        if (currentUrl !== targetUrl) {
          if (options?.replace) {
            window.history.replaceState({}, "", targetUrl);
          } else {
            window.history.pushState({}, "", targetUrl);
          }
        }
      }
    },
    [
      activeView,
      sidebarCollapsed,
      preZenSidebarCollapsed,
      inboxQueue,
      selectedPrId,
      studioLens,
      studioTab,
      selectedRepoId,
      repoTab,
      settingsSection,
    ]
  );

  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    setToken(getStoredToken());
    const parsed = parseAppLocation(window.location.pathname, window.location.search);
    setActiveView(parsed.view);
    setInboxQueue(parsed.inboxQueue);
    if (parsed.prId) setSelectedPrId(parsed.prId);
    setStudioLens(parsed.studioLens);
    setStudioTab(parsed.studioTab);
    setRepoTab(parsed.repoTab);
    setSettingsSection(parsed.settingsSection);
    if (parsed.repoId) setSelectedRepoId(parsed.repoId);
    if (parsed.view === "studio") setSidebarCollapsed(true);
    const canonical = buildAppUrl(parsed);
    const current = `${window.location.pathname}${window.location.search}`;
    if (params.get("pr") || current === "/" || current === "/prs") {
      window.history.replaceState({}, "", canonical);
    }
    setAuthHydrated(true);
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const onPopState = () => {
      const parsed = parseAppLocation(window.location.pathname, window.location.search);
      setActiveView(parsed.view);
      setInboxQueue(parsed.inboxQueue);
      if (parsed.prId) setSelectedPrId(parsed.prId);
      setStudioLens(parsed.studioLens);
      setStudioTab(parsed.studioTab);
      setRepoTab(parsed.repoTab);
      setSettingsSection(parsed.settingsSection);
      if (parsed.repoId !== null) setSelectedRepoId(parsed.repoId);
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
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

  // Global keyboard shortcuts: Cmd/Ctrl+K, T (AI drawer), [ (sidebar)
  useEffect(() => {
    if (!authHydrated) return;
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
      } else if (e.key === "?") {
        setShortcutsOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [authHydrated]);

  const authConfigQuery = useQuery({
    queryKey: ["auth-config"],
    queryFn: () => api.getAuthConfig(),
  });

  const setupStatusQuery = useQuery({
    queryKey: ["setup-status"],
    queryFn: () => api.getSetupStatus(),
  });

  const meQuery = useQuery({
    queryKey: ["me", token ?? "cookie"],
    queryFn: async () => {
      const sess = await api.getSession();
      return sess.authenticated ? sess.user : null;
    },
    enabled: authHydrated,
    retry: false,
  });

  const user = meQuery.data || undefined;
  const isAuthed = Boolean(meQuery.isSuccess && user);

  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: () => api.getHealth(),
    refetchInterval: 30_000,
    enabled: isAuthed,
  });
  const userRole: UserRole = user?.role || "contributor";
  const isAdmin = isAuthed && userRole === "admin";
  const isMaintainerOrAdmin =
    isAuthed && (userRole === "admin" || userRole === "maintainer");

  useEffect(() => {
    if (user && !isViewAllowedForRole(activeView, user.role)) {
      navigateTo({ view: "inbox" }, { replace: true });
    }
    if (user?.ui_language === "zh-CN" || user?.ui_language === "en-US") {
      setLocale(user.ui_language);
    }
  }, [user, activeView, setLocale, navigateTo]);

  const reposQuery = useQuery({
    queryKey: ["repos", token],
    queryFn: () => api.listRepos(),
    enabled: isAuthed,
  });

  const prsQuery = useQuery({
    queryKey: ["prs", selectedRepoId, token, locale],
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

  const analyticsQuery = useQuery({
    queryKey: ["analytics", selectedRepoId, analyticsDays, token, userRole],
    queryFn: () => api.getAnalyticsSummary(selectedRepoId, analyticsDays),
    enabled:
      isMaintainerOrAdmin &&
      (activeView === "insights" ||
        (activeView === "repositories" && repoTab === "health")),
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
  const validSelectedPr = prs.find((p) => p.id === selectedPrId);
  // Allow direct deep-link `/prs/<id>` to fetch detail even if PR list is still loading or filtered
  const activePrId =
    activeView === "studio" && selectedPrId
      ? selectedPrId
      : validSelectedPr?.id || prs[0]?.id || null;

  const prDetailQuery = useQuery({
    queryKey: ["pr-detail", activePrId, selectedRunHistoryId, token, locale],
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
          .filter(
            (f) =>
              f.status === "PENDING" &&
              f.resolution_status !== "FALSE_POSITIVE" &&
              !f.has_existing_github_thread &&
              !(f.source_agent || "").startsWith("external:")
          )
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
      setActiveView("inbox");
      toast.success(
        t("toast.loggedIn", {
          login: res.user.github_login,
          role: getRoleMeta(res.user.role, locale).label,
        })
      );
    } catch (e) {
      toast.error(t("toast.loginFail", { err: (e as Error).message }));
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
      setActiveView("inbox");
      toast.success(t("toast.loggedInSimple", { login: res.github_login }));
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
    setActiveView("inbox");
    toast.success(t("toast.initDone"));
  };

  const handleSyncPullRequests = async () => {
    setBusyAction("sync-prs");
    try {
      const res = await api.syncPullRequests(selectedRepoId || undefined);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail"] });
      toast.success(
        res.synced_count > 0
          ? t("toast.syncedPrs", { count: res.synced_count })
          : t("toast.prsUpToDate")
      );
    } catch (e) {
      toast.error(t("toast.syncFail", { err: (e as Error).message }));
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
      toast.error(t("toast.autoReviewFail", { err: (e as Error).message }));
    } finally {
      setBusyAction(null);
    }
  };

  const handleBatchReviewPullRequests = async (prIds: string[]) => {
    if (prIds.length === 0) return;
    setBusyAction("batch-review");
    try {
      const res = await api.batchReviewPullRequests(prIds);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail"] });
      toast.success(
        t("toast.batchReviewDone", {
          queued: res.queued_count,
          skipped: res.skipped_count,
        })
      );
    } catch (e) {
      toast.error(t("toast.batchReviewFail", { err: (e as Error).message }));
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
      toast.success(t("toast.digestUpdated"));
    } catch (e) {
      toast.error(t("toast.digestFail", { err: (e as Error).message }));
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
      toast.success(t("toast.refreshedPr", { number: activePr.pr_number }));
    } catch (e) {
      toast.error(t("toast.refreshFail", { err: (e as Error).message }));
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
      navigateTo({ view: "studio", prId: targetPrId, studioTab: "overview" });
      setTraceDrawerOpen(true);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail", targetPrId] });
      await qc.invalidateQueries({ queryKey: ["workspaces"] });
      await qc.invalidateQueries({ queryKey: ["conflicts"] });
      const st = res.active_review?.status;
      if (st === "QUEUED" || st === "RUNNING") {
        toast.success(t("toast.startedReview", { number: res.pr.pr_number }), {
          description: t("toast.startedReviewDesc"),
        });
      } else {
        const vm = getVerdictMeta(res.active_review?.merge_verdict, locale);
        toast.success(
          t("toast.reviewCompleted", {
            number: res.pr.pr_number,
            verdict: vm.label,
          })
        );
      }
    } catch (e) {
      toast.error(t("toast.reviewFail", { err: (e as Error).message }));
    } finally {
      setBusyAction(null);
    }
  };

  const handleCancelReview = async (runId: string) => {
    if (!activePr) return;
    setBusyAction(`cancel-review-${runId}`);
    try {
      await api.cancelReviewRun(runId);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["workspaces"] });
      toast.success(t("studio.cancelSuccess"));
    } catch (e) {
      toast.error(t("studio.cancelFail", { err: (e as Error).message }));
    } finally {
      setBusyAction(null);
    }
  };

  const handleAskQuestion = async (
    payload: CopilotAskPayload
  ): Promise<{ answer_markdown: string; model?: string } | null> => {
    if (!activePr) return null;
    setBusyAction(`ask-pr-${activePr.id}`);
    try {
      const res = await api.askPullRequestQuestion(
        activePr.id,
        payload.question,
        activeReview?.id || null,
        {
          responseLanguage: locale === "zh-CN" ? "zh" : "en",
          contextFindingIds: payload.contextFindingIds,
          contextFiles: payload.contextFiles,
          contextCiChecks: payload.contextCiChecks,
        }
      );
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      return { answer_markdown: res.answer_markdown, model: res.model };
    } catch (e) {
      toast.error(t("toast.askFail", { err: (e as Error).message }));
      return null;
    } finally {
      setBusyAction(null);
    }
  };

  const handleDiagnoseCI = async (checkName: string, detailText?: string) => {
    if (!activePr) return;
    setBusyAction(`ci-diag-${activePr.id}`);
    try {
      const prompt = t("toast.ciDiagPrompt", {
        checkName,
        detail: detailText ? `\n\nDetails:\n${detailText}` : "",
      });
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
      toast.error(t("toast.ciDiagFail", { err: (e as Error).message }));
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
      toast.success(t("toast.ciDiagUpdated"));
    } catch (e) {
      toast.error(t("toast.ciDiagUpdateFail", { err: (e as Error).message }));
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
      toast.success(t("toast.patBound", { login: res.pat_login }));
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeletePAT = async () => {
    setBusyAction("bind-pat");
    try {
      await api.deletePersonalPAT();
      await qc.invalidateQueries({ queryKey: ["me"] });
      toast.success(t("toast.patDeleted"));
    } catch (e) {
      toast.error(t("toast.patDeleteFail", { err: (e as Error).message }));
    } finally {
      setBusyAction(null);
    }
  };

  const handleBindGitLabPAT = async (rawToken: string, baseUrl?: string) => {
    setBusyAction("bind-pat");
    try {
      const res = await api.bindGitLabPAT(rawToken, baseUrl);
      await qc.invalidateQueries({ queryKey: ["me"] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success(
        t("toast.gitlabPatBound", { user: res.gitlab_username || "gitlab" })
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeleteGitLabPAT = async () => {
    setBusyAction("bind-pat");
    try {
      await api.deleteGitLabPAT();
      await qc.invalidateQueries({ queryKey: ["me"] });
      toast.success(t("toast.gitlabPatDeleted"));
    } catch (e) {
      toast.error(t("toast.opFail", { err: (e as Error).message }));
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
        t("toast.ciApproved", {
          login: res.acted_as_github_login,
          count: res.approved_count,
        })
      );
    } catch (e) {
      const msg = (e as Error).message;
      toast.error(t("toast.ciApproveFail", { err: msg }));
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
        toast.success(t("toast.fpMemoryUpdated"));
      }
    } catch (e) {
      toast.error(t("toast.opFail", { err: (e as Error).message }));
    }
  };

  const handleEditFinding = async (
    findingId: string,
    payload: {
      title: string;
      body_markdown: string;
      suggested_code: string;
      severity: "P0" | "P1" | "P2";
    }
  ) => {
    if (!activePr) return;
    try {
      await api.updateFinding(activePr.id, findingId, payload);
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success(t("toast.findingUpdated"));
    } catch (e) {
      toast.error(t("toast.opFail", { err: (e as Error).message }));
      throw e;
    }
  };

  const handleCreateManualFinding = async (payload: {
    file_path: string;
    line_start: number;
    line_end?: number;
    severity: "P0" | "P1" | "P2";
    title: string;
    body_markdown: string;
    suggested_code?: string;
  }) => {
    if (!activePr) return;
    try {
      const res = await api.createManualFinding(activePr.id, {
        ...payload,
        run_id: activeReview?.id || null,
      });
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      if (res.finding?.id) {
        setSelectedFindingIds((prev) =>
          prev.includes(res.finding.id) ? prev : [...prev, res.finding.id]
        );
      }
      toast.success(t("toast.manualFindingAdded"));
    } catch (e) {
      toast.error(t("toast.opFail", { err: (e as Error).message }));
      throw e;
    }
  };

  const handleReplyThread = async (threadId: string, body: string) => {
    if (!activePr) return;
    setBusyAction(`thread-reply-${threadId}`);
    try {
      const res = await api.replyReviewThread(activePr.id, threadId, body);
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success(
        t("toast.threadReplied", {
          login: res.acted_as_github_login || user?.github_login || "self",
        })
      );
    } catch (e) {
      const msg = (e as Error).message;
      toast.error(t("toast.opFail", { err: msg }));
      if (msg.includes("Classic PAT") || msg.includes("OAuth App")) {
        setPatDialogOpen(true);
      }
      throw e;
    } finally {
      setBusyAction(null);
    }
  };

  const handleResolveThread = async (threadId: string, resolved: boolean) => {
    if (!activePr) return;
    setBusyAction(`thread-resolve-${threadId}`);
    try {
      const res = await api.resolveReviewThread(activePr.id, threadId, resolved);
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success(
        t(resolved ? "toast.threadResolved" : "toast.threadUnresolved", {
          login: res.acted_as_github_login || user?.github_login || "self",
        })
      );
    } catch (e) {
      const msg = (e as Error).message;
      toast.error(t("toast.opFail", { err: msg }));
      if (msg.includes("Classic PAT") || msg.includes("OAuth App")) {
        setPatDialogOpen(true);
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleDraftThreadReply = async (threadId: string): Promise<string | null> => {
    if (!activePr) return null;
    setBusyAction(`thread-draft-${threadId}`);
    try {
      const res = await api.draftReviewThreadReply(activePr.id, threadId);
      toast.success(t("toast.threadDraftReady"));
      return res.draft_markdown || "";
    } catch (e) {
      toast.error(t("toast.opFail", { err: (e as Error).message }));
      return null;
    } finally {
      setBusyAction(null);
    }
  };

  const handleApprovePullRequestById = async (targetPrId: string, body = "") => {
    const targetPr = prs.find((p) => p.id === targetPrId) || activePr;
    setBusyAction(`approve-pr-${targetPrId}`);
    try {
      const res = await api.approvePullRequest(targetPrId, body);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail", targetPrId] });
      await qc.invalidateQueries({ queryKey: ["inbox-preview", targetPrId] });
      toast.success(
        t("toast.prApproved", {
          login: res.approved_by_login,
          number: targetPr?.pr_number || 0,
        })
      );
    } catch (e) {
      const msg = (e as Error).message;
      toast.error(t("toast.prApproveFail", { err: msg }));
      if (msg.includes("Classic PAT") || msg.includes("OAuth App")) {
        setPatDialogOpen(true);
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleApprovePullRequest = async (body = "") => {
    if (!activePr) return;
    await handleApprovePullRequestById(activePr.id, body);
  };

  const handleMergePullRequestById = async (
    targetPrId: string,
    method: "squash" | "merge" | "rebase"
  ) => {
    const targetPr = prs.find((p) => p.id === targetPrId) || activePr;
    setBusyAction(`merge-pr-${targetPrId}`);
    try {
      const res = await api.mergePullRequest(targetPrId, method);
      await qc.invalidateQueries({ queryKey: ["prs"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail", targetPrId] });
      await qc.invalidateQueries({ queryKey: ["inbox-preview", targetPrId] });
      await qc.invalidateQueries({ queryKey: ["workspaces"] });
      toast.success(
        t("toast.prMerged", {
          login: res.merged_by_login,
          number: targetPr?.pr_number || 0,
        })
      );
    } catch (e) {
      const msg = (e as Error).message;
      toast.error(t("toast.prMergeFail", { err: msg }));
      if (msg.includes("Classic PAT") || msg.includes("OAuth App")) {
        setPatDialogOpen(true);
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleMergePullRequest = async (method: "squash" | "merge" | "rebase") => {
    if (!activePr) return;
    await handleMergePullRequestById(activePr.id, method);
  };

  const handlePublishSelected = async (event: "COMMENT" | "REQUEST_CHANGES") => {
    if (!activeReview || !activePr) return;
    setBusyAction("publish");
    try {
      const res = await api.publishReview(activeReview.id, selectedFindingIds, event);
      await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success(
        t("toast.reviewPublished", {
          login: res.acted_as_github_login,
          count: res.published_count,
        })
      );
    } catch (e) {
      const msg = (e as Error).message;
      if (msg.includes("409") || msg.toLowerCase().includes("already")) {
        toast.info(msg);
        await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
        await qc.invalidateQueries({ queryKey: ["prs"] });
      } else {
        toast.error(t("toast.publishFail", { err: msg }));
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
        toast.success(t("toast.wsSuspended"));
      } else {
        await api.destroyWorkspace(wsId);
        toast.success(t("toast.wsDestroyed"));
      }
      await qc.invalidateQueries({ queryKey: ["workspaces"] });
      await qc.invalidateQueries({ queryKey: ["pr-detail"] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
    } catch (e) {
      toast.error(t("toast.opFail", { err: (e as Error).message }));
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
        t("toast.conflictPublished", {
          login: res.acted_as_github_login || user?.github_login || "self",
        })
      );
    } catch (e) {
      const msg = (e as Error).message;
      if (msg.includes("409") || msg.toLowerCase().includes("already")) {
        toast.info(msg);
        await qc.invalidateQueries({ queryKey: ["conflicts"] });
        await qc.invalidateQueries({ queryKey: ["pr-detail"] });
      } else {
        toast.error(t("toast.publishFail", { err: msg }));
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
        toast.success(t("toast.noConflict"));
      } else {
        toast.success(t("toast.conflictDraftReady"));
      }
    } catch (e) {
      toast.error(t("toast.conflictDraftFail", { err: (e as Error).message }));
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
        t("toast.conflictPushed", {
          login: res.acted_as_github_login,
          sha: res.pushed_commit_sha.slice(0, 7),
          branch: res.target_branch,
        })
      );
    } catch (e) {
      const msg = (e as Error).message;
      if (msg.includes("409") || msg.toLowerCase().includes("already")) {
        toast.info(msg);
        await qc.invalidateQueries({ queryKey: ["pr-detail", activePr.id] });
        await qc.invalidateQueries({ queryKey: ["prs"] });
        await qc.invalidateQueries({ queryKey: ["conflicts"] });
      } else {
        toast.error(t("toast.pushFail", { err: msg }));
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
      toast.success(t("toast.conflictDiscarded"));
    } catch (e) {
      toast.error(t("toast.opFail", { err: (e as Error).message }));
    }
  };

  const handleRunPatrol = async (repoId: string) => {
    setBusyAction(`patrol-${repoId}`);
    try {
      await api.runPatrolNow(repoId);
      await qc.invalidateQueries({ queryKey: ["patrol"] });
      await qc.invalidateQueries({ queryKey: ["prs"] });
      toast.success(t("toast.patrolDone"));
    } catch (e) {
      toast.error(t("toast.patrolFail", { err: (e as Error).message }));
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
      toast.success(
        t("toast.roleUpdated", {
          login: res.user.github_login,
          role: getRoleMeta(res.user.role, locale).label,
        })
      );
    } catch (e) {
      toast.error(t("toast.updateFail", { err: (e as Error).message }));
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
      toast.success(t("toast.permsSynced", { login: res.user.github_login }));
    } catch (e) {
      toast.error(t("toast.permsSyncFail", { err: (e as Error).message }));
    } finally {
      setBusyAction(null);
    }
  };

  const handleAddRepo = async (
    fullName: string,
    options?: {
      cloneUrl?: string;
      forgeType?: "github" | "gitlab";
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
        forge_type: options?.forgeType,
        forge_api_base_url: options?.forgeApiBaseUrl,
        review_language: options?.reviewLanguage,
        sandbox_mode: options?.sandboxMode,
      });
      await qc.invalidateQueries({ queryKey: ["repos"] });
      toast.success(t("toast.repoAdded", { repo: res.repository.full_name }));
    } catch (e) {
      toast.error(t("toast.addFail", { err: (e as Error).message }));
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
      toast.success(t("toast.repoUpdated", { repo: res.repository.full_name }));
    } catch (e) {
      toast.error(t("toast.updateFail", { err: (e as Error).message }));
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
      toast.success(t("toast.repoDeleted"));
    } catch (e) {
      toast.error(t("toast.deleteFail", { err: (e as Error).message }));
    }
  };

  const handleSaveSettings = async (payload: Record<string, unknown>) => {
    setBusyAction("save-settings");
    try {
      await api.updateSettings(payload);
      await qc.invalidateQueries({ queryKey: ["settings"] });
      toast.success(t("toast.settingsSaved"));
    } catch (e) {
      toast.error(t("toast.saveFail", { err: (e as Error).message }));
    } finally {
      setBusyAction(null);
    }
  };

  if (!authHydrated || meQuery.isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-shell text-sm text-muted-foreground">
        {t("brand.loading")}
      </div>
    );
  }

  if (!isAuthed || !user) {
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
          setupStatus={setupStatus}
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
        id: "inbox" as WorkspaceViewId,
        label: userRole === "contributor" ? t("nav.myPrs") : t("v3.nav.inbox"),
        icon: Inbox,
      },
      { id: "repositories" as WorkspaceViewId, label: t("v3.nav.repositories"), icon: FolderGit2 },
      { id: "insights" as WorkspaceViewId, label: t("v3.nav.insights"), icon: BarChart3 },
      { id: "settings" as WorkspaceViewId, label: t("v3.nav.settings"), icon: Settings },
    ] as const
  ).filter((it) => isViewAllowedForRole(it.id, userRole));

  const activeRepository =
    repositories.find((r) => r.id === selectedRepoId) || null;

  return (
    <ReviewOSShell
      activeView={activeView}
      onSelectView={(view, sec) =>
        navigateTo({ view, settingsSection: sec ?? settingsSection })
      }
      collapsed={sidebarCollapsed}
      onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
      repositories={repositories}
      prs={prs}
      activePrId={activePrId}
      onSelectPr={(id) => {
        setSelectedRunHistoryId(null);
        navigateTo({ view: "studio", prId: id, studioLens: "code", studioTab: "diff" });
      }}
      health={healthQuery.data}
      budget={settingsQuery.data?.budget_snapshot}
      devAccounts={devAccounts}
      user={user}
      darkTheme={darkTheme}
      onToggleTheme={toggleTheme}
      onOpenCommandPalette={() => setCommandOpen(true)}
      onOpenShortcuts={() => setShortcutsOpen(true)}
      onOpenPatDialog={() => setPatDialogOpen(true)}
      onSwitchPersona={handlePersonaLogin}
      onSignOut={async () => {
        try {
          await api.logout();
        } catch {
          // Best-effort cookie clear; continue clearing client state.
        }
        setStoredToken(null);
        setToken(null);
        qc.clear();
        qc.setQueryData(["me", "cookie"], undefined);
      }}
    >
      {/* Mobile Compact Header (< lg) */}
      <header className="flex items-center justify-between gap-2 border-b border-border bg-background px-4 py-2.5 lg:hidden">
        <span className="text-sm font-semibold">DeepReviewer</span>

        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            label={locale === "zh-CN" ? "EN" : "中文"}
            icon={<Globe className="h-3.5 w-3.5" />}
            onClick={toggleLocale}
          />
          <Button
            variant="ghost"
            size="sm"
            isIconOnly
            label={t("common.search")}
            icon={<Search className="h-4 w-4" />}
            onClick={() => setCommandOpen(true)}
          />
          <Button
            variant="ghost"
            size="sm"
            isIconOnly
            label={t("common.toggleTheme")}
            icon={darkTheme ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            onClick={toggleTheme}
          />
          <Button
            variant="secondary"
            size="sm"
            label={t("common.sync")}
            isLoading={busyAction === "sync-prs"}
            icon={<RefreshCw className="h-3.5 w-3.5" />}
            onClick={handleSyncPullRequests}
          />
        </div>
      </header>

      {/* Mobile Nav (< lg) */}
      <nav className="flex items-center gap-1 overflow-x-auto border-b border-border bg-rail px-3 py-1.5 text-[13px] lg:hidden">
        {mobileNavItems.map((it) => {
          const Icon = it.icon;
          const active =
            activeView === it.id || (it.id === "inbox" && activeView === "studio");
          return (
            <button
              key={it.id}
              type="button"
              onClick={() => navigateTo({ view: it.id })}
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

      {/* Main Full-Bleed Workspace Surface */}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-background">
        {activeView === "inbox" && (
          <DecisionInboxView
            prs={prs}
            repositories={repositories}
            patrolReports={patrolReports}
            selectedRepoId={selectedRepoId}
            onSelectRepoId={setSelectedRepoId}
            activeQueue={inboxQueue}
            onChangeQueue={(q) => navigateTo({ view: "inbox", inboxQueue: q })}
            user={user}
            busyAction={busyAction}
            onSyncPullRequests={handleSyncPullRequests}
            onTriggerAutoReviewScan={handleTriggerAutoReviewScan}
            onRunPatrol={handleRunPatrol}
            onBatchReview={handleBatchReviewPullRequests}
            onOpenDeepReview={(prId) => {
              setSelectedRunHistoryId(null);
              navigateTo({ view: "studio", prId, studioLens: "code", studioTab: "diff" });
            }}
            onQuickStartReview={(prId) => handleStartOrReReviewPr(prId)}
            onApprovePr={(prId) => void handleApprovePullRequestById(prId)}
            onMergePr={(prId, method) => void handleMergePullRequestById(prId, method)}
            onConnectRepository={
              isAdmin
                ? () => navigateTo({ view: "repositories", repoId: null })
                : undefined
            }
          />
        )}

        {activeView === "studio" && (
          <div className="flex min-h-0 flex-1 flex-col lg:overflow-hidden">
            {activePr ? (
              <ZenReviewStudio
                pr={activePr}
                queuePrs={prs}
                detail={activeReview}
                user={user}
                conflicts={conflicts}
                selectedFindingIds={selectedFindingIds}
                busyAction={busyAction}
                traceDrawerOpen={traceDrawerOpen}
                activeLens={studioLens}
                activeTab={studioTab}
                onChangeLens={(nextLens, nextSubTab) =>
                  navigateTo({
                    view: "studio",
                    prId: activePr.id,
                    studioLens: nextLens,
                    studioTab: nextSubTab ?? (nextLens === "checks" ? "conflicts" : "diff"),
                  })
                }
                onSwitchPr={(nextPrId) => {
                  setSelectedRunHistoryId(null);
                  navigateTo({
                    view: "studio",
                    prId: nextPrId,
                    studioLens: "code",
                    studioTab: "diff",
                  });
                }}
                ciDiagnosis={ciDiagnosisByPr[activePr.id] || null}
                isDiagnosingCI={busyAction === `ci-diag-${activePr.id}`}
                isApprovingCI={busyAction === `ci-approve-${activePr.id}`}
                onBackToInbox={() => navigateTo({ view: "inbox" })}
                onToggleTraceDrawer={() => setTraceDrawerOpen((v) => !v)}
                onSetTraceDrawerOpen={setTraceDrawerOpen}
                onSelectRunHistory={(runId) => setSelectedRunHistoryId(runId)}
                onRefreshFromGitHub={handleRefreshSinglePr}
                onStartOrReReview={() => handleStartOrReReviewPr(activePr.id)}
                onCancelReview={handleCancelReview}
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
                onEditFinding={handleEditFinding}
                onCreateManualFinding={handleCreateManualFinding}
                onToggleSelectFinding={(id) =>
                  setSelectedFindingIds((prev) =>
                    prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
                  )
                }
                onSelectFindingBatch={(ids) => setSelectedFindingIds(ids)}
                onPublishSelected={handlePublishSelected}
                onWorkspaceAction={handleWorkspaceAction}
                onPublishConflict={handlePublishConflict}
                onReplyThread={handleReplyThread}
                onResolveThread={handleResolveThread}
                onDraftThreadReply={handleDraftThreadReply}
                onNotify={(msg) => toast.info(msg)}
              />
            ) : (
              <div className="flex flex-1 flex-col items-center justify-center gap-3 p-10 text-center">
                <p className="text-sm font-medium text-foreground">
                  {t("toast.noPrSelected")}
                </p>
                <Button
                  size="sm"
                  variant="primary"
                  label={t("toast.backToPrList")}
                  onClick={() => navigateTo({ view: "inbox" })}
                />
              </div>
            )}
          </div>
        )}

        {activeView === "insights" && isMaintainerOrAdmin && (
          <div className="flex-1 overflow-y-auto">
            <AnalyticsDashboard
              data={analyticsQuery.data}
              isLoading={analyticsQuery.isLoading}
              isFetching={analyticsQuery.isFetching}
              repositories={repositories}
              selectedRepoId={selectedRepoId}
              windowDays={analyticsDays}
              onSelectRepoId={setSelectedRepoId}
              onSelectWindowDays={setAnalyticsDays}
              onRefresh={() => {
                void qc.invalidateQueries({ queryKey: ["analytics"] });
              }}
              onOpenPrs={() => navigateTo({ view: "inbox" })}
            />
          </div>
        )}

        {activeView === "repositories" && isMaintainerOrAdmin && (
          activeRepository ? (
            <RepositoryWorkspaceView
              key={activeRepository.id}
              repo={activeRepository}
              repositories={repositories}
              prs={prs}
              activeTab={repoTab}
              onChangeTab={(nextTab) =>
                navigateTo({
                  view: "repositories",
                  repoId: activeRepository.id,
                  repoTab: nextTab,
                })
              }
              onBackToDirectory={() =>
                navigateTo({ view: "repositories", repoId: null, repoTab: "prs" })
              }
              onSwitchRepo={(rid) =>
                navigateTo({ view: "repositories", repoId: rid, repoTab })
              }
              onOpenPr={(prId) => {
                setSelectedRunHistoryId(null);
                navigateTo({ view: "studio", prId, studioLens: "code", studioTab: "diff" });
              }}
              onSyncPrs={handleSyncPullRequests}
              onUpdateRepo={isAdmin ? handleUpdateRepo : undefined}
              onDeleteRepo={isAdmin ? handleDeleteRepo : undefined}
              analyticsData={analyticsQuery.data}
              analyticsLoading={analyticsQuery.isLoading}
              analyticsFetching={analyticsQuery.isFetching}
              analyticsDays={analyticsDays}
              onChangeAnalyticsDays={setAnalyticsDays}
              onRefreshAnalytics={() => {
                void qc.invalidateQueries({ queryKey: ["analytics"] });
              }}
              isAdmin={isAdmin}
              busyAction={busyAction}
            />
          ) : (
            <RepositoriesDirectoryView
              repositories={repositories}
              prs={prs}
              canAddRepo={isAdmin}
              busyAction={busyAction}
              onSelectRepo={(rid) =>
                navigateTo({ view: "repositories", repoId: rid, repoTab: "prs" })
              }
              onAddRepo={handleAddRepo}
            />
          )
        )}

        {activeView === "settings" && isAdmin && (
          <InstanceSettingsView
            settings={settingsQuery.data}
            packs={packsQuery.data?.packs || []}
            workspaces={workspaces}
            repositories={repositories}
            adminUsers={adminUsers}
            currentUser={user}
            enableDevAuth={Boolean(authConfigQuery.data?.enable_dev_auth)}
            activeSection={settingsSection}
            onSelectSection={(sec) =>
              navigateTo({ view: "settings", settingsSection: sec })
            }
            busyAction={busyAction}
            onSaveSettings={handleSaveSettings}
            onUpdateUserRole={handleUpdateUserRole}
            onSyncUserPermissions={handleSyncUserPermissions}
            onDestroyWorkspace={(wsId) => handleWorkspaceAction(wsId, "destroy")}
            onReapExpiredWorkspaces={async () => {
              const res = await api.reapExpiredWorkspaces();
              await qc.invalidateQueries({ queryKey: ["workspaces"] });
              toast.success(t("toast.reapedWorkspaces", { count: res.count }));
            }}
          />
        )}
      </div>

      <GitHubPATDialog
        open={patDialogOpen}
        onClose={() => setPatDialogOpen(false)}
        user={user}
        isBusy={busyAction === "bind-pat"}
        onBindPAT={handleBindPAT}
        onDeletePAT={handleDeletePAT}
        onBindGitLabPAT={handleBindGitLabPAT}
        onDeleteGitLabPAT={handleDeleteGitLabPAT}
      />

      {/* Command Palette (Cmd/Ctrl + K) */}
      <CommandPalette
        open={commandOpen}
        onOpenChange={setCommandOpen}
        prs={prs}
        repositories={repositories}
        userRole={userRole}
        darkTheme={darkTheme}
        onSelectPr={(id) => {
          setSelectedRunHistoryId(null);
          navigateTo({ view: "studio", prId: id, studioLens: "code", studioTab: "diff" });
        }}
        onSelectRepo={(rid) => {
          setSelectedRepoId(rid);
          navigateTo({ view: "repositories", repoId: rid, repoTab: "prs" });
        }}
        onSwitchView={(view, q) => navigateTo({ view, inboxQueue: q })}
        onSyncPrs={handleSyncPullRequests}
        onReReview={
          activePr && activePr.can_re_review
            ? () => handleStartOrReReviewPr(activePr.id)
            : undefined
        }
        onToggleTrace={() => setTraceDrawerOpen((v) => !v)}
        onToggleTheme={toggleTheme}
        onToggleLocale={toggleLocale}
        onOpenShortcuts={() => setShortcutsOpen(true)}
      />

      <KeyboardShortcutsModal
        open={shortcutsOpen}
        onClose={() => setShortcutsOpen(false)}
      />
    </ReviewOSShell>
  );
}
