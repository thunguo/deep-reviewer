import type {
  AdminUserItem,
  AnalyticsSummaryData,
  AuditLogItem,
  AuthConfigData,
  ConflictItem,
  FindingResolutionStatus,
  HealthStatusData,
  LLMProviderPresetItem,
  NotificationChannelItem,
  NotificationDeliveryItem,
  PatrolReportItem,
  PersonalApiTokenItem,
  PullRequestDetailResponse,
  PullRequestItem,
  RepoSkillEntry,
  RepoSkillProfileData,
  RepositoryItem,
  ReviewFindingItem,
  ReviewRunDetail,
  ReviewRunSummary,
  SetupStatusData,
  SkillPackItem,
  TenantSettingsData,
  UserProfile,
  UserRole,
  WorkspaceItem,
} from "./types";

// Empty string uses same-origin `/api/*` proxied at runtime to `API_INTERNAL_URL`,
// allowing a single pre-built GHCR web image to run on any hostname or domain without rebuild.
export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") || "";

const TOKEN_STORAGE_KEY = "deepreviewer_jwt";

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string | null): void {
  if (typeof window === "undefined") return;
  if (token) {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const uiLang =
    typeof window !== "undefined"
      ? window.localStorage.getItem("deepreviewer_lang") || "zh-CN"
      : "zh-CN";
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-UI-Language": uiLang,
    ...(init.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
    credentials: "include",
    cache: "no-store",
  });
  if (!res.ok) {
    if (res.status === 401 && typeof window !== "undefined") {
      setStoredToken(null);
      window.dispatchEvent(new Event("deepreviewer:unauthorized"));
    }
    let detail = "";
    try {
      const parsed = (await res.json()) as { detail?: string };
      detail = parsed.detail || "";
    } catch {
      detail = await res.text();
    }
    throw new Error(detail || `API ${res.status}`);
  }
  return (await res.json()) as T;
}

export const api = {
  getSetupStatus: () => apiFetch<SetupStatusData>("/api/setup/status"),
  getHealth: () => apiFetch<HealthStatusData>("/api/health"),

  initSoloInstance: (payload: {
    setup_token: string;
    admin_password: string;
    forge_type?: "github" | "gitlab";
    github_pat: string;
    forge_api_base_url?: string;
    llm_provider_preset: string;
    llm_base_url?: string;
    llm_api_key: string;
    llm_tier: "economy" | "balanced" | "deep";
    first_repo_full_name?: string;
    default_ui_language?: "auto" | "zh-CN" | "en-US";
  }) =>
    apiFetch<{
      ok: boolean;
      access_token: string;
      deployment_mode: string;
      github_login: string;
      first_repo?: { id: string; full_name: string; pack_id: string } | null;
    }>("/api/setup/solo/init", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  soloLogin: (password: string) =>
    apiFetch<{
      ok: boolean;
      access_token: string;
      github_login: string;
      deployment_mode: string;
    }>("/api/auth/solo/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    }),
  logout: () =>
    apiFetch<{ ok: boolean }>("/api/auth/logout", {
      method: "POST",
    }),
  getSession: () =>
    apiFetch<{ authenticated: boolean; user: UserProfile | null }>("/api/auth/session"),

  listLLMPresets: () =>
    apiFetch<{ presets: LLMProviderPresetItem[] }>("/api/llm/presets"),

  testLLMConnectivity: (payload: {
    provider_preset: string;
    base_url?: string;
    api_key: string;
  }) =>
    apiFetch<{
      ok: boolean;
      status_code?: number;
      latency_ms: number;
      provider?: string;
      detail: string;
    }>("/api/llm/test", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateMyPreferences: (ui_language: "auto" | "zh-CN" | "en-US") =>
    apiFetch<UserProfile>("/api/auth/me/preferences", {
      method: "PATCH",
      body: JSON.stringify({ ui_language }),
    }),

  getAuthConfig: () => apiFetch<AuthConfigData>("/api/auth/config"),

  devLogin: (github_login = "admin", name = "Platform Owner") =>
    apiFetch<{ access_token: string; user: UserProfile }>("/api/auth/dev-login", {
      method: "POST",
      body: JSON.stringify({ github_login, name, seed_demo_data: true }),
    }),

  getMe: () => apiFetch<UserProfile>("/api/auth/me"),
  bindPersonalPAT: (token: string) =>
    apiFetch<{
      ok: boolean;
      pat_login: string;
      pat_scopes: string;
      user: UserProfile;
    }>("/api/auth/pat", {
      method: "POST",
      body: JSON.stringify({ token }),
    }),
  deletePersonalPAT: () =>
    apiFetch<{ ok: boolean; user: UserProfile }>("/api/auth/pat", {
      method: "DELETE",
    }),

  // Admin-only routes
  getPacks: () => apiFetch<{ packs: SkillPackItem[] }>("/api/packs"),
  getSettings: () => apiFetch<TenantSettingsData>("/api/settings"),
  updateSettings: (payload: Record<string, unknown>) =>
    apiFetch<TenantSettingsData>("/api/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  listAdminUsers: () => apiFetch<{ users: AdminUserItem[] }>("/api/admin/users"),
  updateUserRole: (
    userId: string,
    role: UserRole,
    github_repo_permissions?: Record<string, string>
  ) =>
    apiFetch<{ ok: boolean; updated_by: string; user: AdminUserItem }>(
      `/api/admin/users/${userId}/role`,
      {
        method: "PATCH",
        body: JSON.stringify({ role, github_repo_permissions }),
      }
    ),

  syncUserPermissions: (userId: string) =>
    apiFetch<{ ok: boolean; source: string; user: AdminUserItem }>(
      `/api/admin/users/${userId}/sync-permissions`,
      { method: "POST" }
    ),

  listRepos: () => apiFetch<{ repositories: RepositoryItem[] }>("/api/repos"),
  createRepo: (payload: {
    full_name: string;
    default_branch?: string;
    pack_id?: string;
    clone_url?: string;
    forge_type?: "github" | "gitlab";
    forge_api_base_url?: string;
    review_language?: "auto" | "en" | "zh";
    sandbox_mode?: "auto" | "custom_image" | "readonly_no_sandbox";
    sandbox_image_override?: string;
    auto_review_enabled?: boolean;
    commit_status_mode?: "off" | "on_publish" | "on_review";
    webhook_enabled?: boolean;
    webhook_secret?: string;
    is_community_shared?: boolean;
  }) =>
    apiFetch<{ repository: RepositoryItem }>("/api/repos", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateRepo: (repoId: string, payload: Record<string, unknown>) =>
    apiFetch<{ repository: RepositoryItem }>(`/api/repos/${repoId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  rotateRepoWebhookSecret: (repoId: string, enableWebhook = true) =>
    apiFetch<{
      ok: boolean;
      webhook_secret: string;
      webhook_path: string;
      repository: RepositoryItem;
    }>(`/api/repos/${encodeURIComponent(repoId)}/webhook-secret/rotate`, {
      method: "POST",
      body: JSON.stringify({ enable_webhook: enableWebhook }),
    }),
  getRepoProfile: (repoId: string) =>
    apiFetch<{ profile: RepoSkillProfileData }>(`/api/repos/${repoId}/profile`),
  bootstrapRepoProfile: (
    repoId: string,
    payload: { use_live_llm?: boolean; local_repo_path?: string } = {}
  ) =>
    apiFetch<{
      ok: boolean;
      summary: string;
      used_llm: boolean;
      estimated_cost_usd: number;
      recommended_sandbox_image: string;
      detected_manifests: string[];
      detected_ci_files: string[];
      detected_linters: string[];
      profile: RepoSkillProfileData;
    }>(`/api/repos/${repoId}/bootstrap`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateRepoProfile: (
    repoId: string,
    payload: {
      pack_yaml: string;
      rubric_md: string;
      checks_yaml?: string;
      skills_json: RepoSkillEntry[];
    }
  ) =>
    apiFetch<{ ok: boolean; profile: RepoSkillProfileData }>(
      `/api/repos/${repoId}/profile`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      }
    ),
  downloadRepoProfileZip: async (repoId: string, filename: string) => {
    const token = getStoredToken();
    const res = await fetch(`${API_BASE}/api/repos/${repoId}/profile/export`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      credentials: "include",
    });
    if (!res.ok) {
      throw new Error(`Export failed (HTTP ${res.status})`);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },
  getRepoMemory: (repoId: string) =>
    apiFetch<{ ok: boolean; repo_full_name: string; content: string }>(
      `/api/repos/${repoId}/memory`
    ),
  updateRepoMemory: (repoId: string, content: string) =>
    apiFetch<{ ok: boolean; repo_full_name: string; content: string }>(
      `/api/repos/${repoId}/memory`,
      {
        method: "PUT",
        body: JSON.stringify({ content }),
      }
    ),
  dryRunRepoChecks: (
    repoId: string,
    payload: { checks_yaml: string; pr_id?: string | null; diff_text?: string | null }
  ) =>
    apiFetch<{
      ok: boolean;
      valid_yaml: boolean;
      validation_error: string | null;
      rules_count: number;
      files_scanned: number;
      source_label: string;
      findings: {
        rule_id: string;
        severity: string;
        category: string;
        title: string;
        message: string;
        file_path: string;
        line: number;
        suggestion?: string | null;
      }[];
      suppressed_count: number;
      suppressed_findings: {
        rule_id: string;
        file_path: string;
        line_start: number;
        title: string;
        suppression_line: number;
        reason: string;
      }[];
    }>(`/api/repos/${repoId}/checks/dry-run`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteRepo: (repoId: string) =>
    apiFetch<{ ok: boolean }>(`/api/repos/${repoId}`, { method: "DELETE" }),

  // Repository Pull Request Directory & Stateful Review Lifecycle
  listPullRequests: (repositoryId?: string) =>
    apiFetch<{ prs: PullRequestItem[]; viewer_role: UserRole; viewer_login: string }>(
      `/api/prs${repositoryId ? `?repository_id=${encodeURIComponent(repositoryId)}` : ""}`
    ),
  syncPullRequests: (repositoryId?: string) =>
    apiFetch<{ ok: boolean; source: string; synced_count: number }>("/api/prs/sync", {
      method: "POST",
      body: JSON.stringify({ repository_id: repositoryId || null }),
    }),
  triggerAutoReviewScan: (repositoryId?: string, maxPrs = 2) => {
    const qs = new URLSearchParams();
    if (repositoryId) qs.set("repository_id", repositoryId);
    qs.set("max_prs", String(maxPrs));
    return apiFetch<{ ok: boolean; queued: boolean; message: string }>(
      `/api/prs/auto-review-scan?${qs.toString()}`,
      { method: "POST" }
    );
  },
  batchReviewPullRequests: (prIds: string[]) =>
    apiFetch<{
      ok: boolean;
      queued_count: number;
      skipped_count: number;
      results: {
        pr_id: string;
        pr_number?: number | null;
        status: "queued" | "skipped";
        review_run_id?: string | null;
        reason?: string;
      }[];
    }>("/api/prs/batch-review", {
      method: "POST",
      body: JSON.stringify({ pr_ids: prIds }),
    }),
  regeneratePRDigest: (prId: string) =>
    apiFetch<{ ok: boolean; pr_digest: import("./types").PRSemanticDigest | null }>(
      `/api/prs/${prId}/digest`,
      { method: "POST" }
    ),
  getPullRequest: (prId: string, runId?: string | null) =>
    apiFetch<PullRequestDetailResponse>(
      `/api/prs/${prId}${runId ? `?run_id=${encodeURIComponent(runId)}` : ""}`
    ),
  reviewPullRequest: (prId: string, runAsync = true) =>
    apiFetch<PullRequestDetailResponse>(
      `/api/prs/${prId}/review${runAsync ? "?run_async=true" : ""}`,
      {
        method: "POST",
      }
    ),
  cancelReviewRun: (runId: string) =>
    apiFetch<{
      ok: boolean;
      run_id: string;
      status: string;
      already_cancelled: boolean;
      task_cancelled: boolean;
    }>(`/api/reviews/${runId}/cancel`, {
      method: "POST",
    }),
  resolveFinding: (
    prId: string,
    findingId: string,
    resolution_status: FindingResolutionStatus,
    note = ""
  ) =>
    apiFetch<{ ok: boolean; memory_updated: boolean; finding: ReviewFindingItem }>(
      `/api/prs/${prId}/findings/${findingId}/resolve`,
      {
        method: "POST",
        body: JSON.stringify({ resolution_status, note }),
      }
    ),
  updateFinding: (
    prId: string,
    findingId: string,
    payload: {
      title?: string;
      body_markdown?: string;
      suggested_code?: string;
      severity?: "P0" | "P1" | "P2";
    }
  ) =>
    apiFetch<{ ok: boolean; finding: ReviewFindingItem }>(
      `/api/prs/${prId}/findings/${findingId}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),
  createManualFinding: (
    prId: string,
    payload: {
      run_id?: string | null;
      file_path: string;
      line_start: number;
      line_end?: number | null;
      side?: "LEFT" | "RIGHT";
      severity?: "P0" | "P1" | "P2";
      title: string;
      body_markdown: string;
      suggested_code?: string | null;
    }
  ) =>
    apiFetch<{ ok: boolean; run_id: string; finding: ReviewFindingItem }>(
      `/api/prs/${prId}/findings`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),
  replyReviewThread: (prId: string, threadId: string, body: string) =>
    apiFetch<{
      ok: boolean;
      mode: string;
      acted_as_github_login: string;
      comment: {
        id: string;
        author: string;
        body: string;
        created_at: string;
        url: string;
      };
    }>(`/api/prs/${prId}/threads/${encodeURIComponent(threadId)}/reply`, {
      method: "POST",
      body: JSON.stringify({ body }),
    }),
  resolveReviewThread: (prId: string, threadId: string, resolved: boolean) =>
    apiFetch<{
      ok: boolean;
      mode: string;
      acted_as_github_login: string;
      thread_id: string;
      is_resolved: boolean;
      unresolved_threads_count: number;
    }>(`/api/prs/${prId}/threads/${encodeURIComponent(threadId)}/resolve`, {
      method: "POST",
      body: JSON.stringify({ resolved }),
    }),
  draftReviewThreadReply: (prId: string, threadId: string, instruction = "") =>
    apiFetch<{
      ok: boolean;
      model: string;
      language: string;
      draft_markdown: string;
    }>(`/api/prs/${prId}/threads/${encodeURIComponent(threadId)}/draft-reply`, {
      method: "POST",
      body: JSON.stringify({ instruction }),
    }),
  refreshPullRequest: (prId: string) =>
    apiFetch<PullRequestDetailResponse>(`/api/prs/${prId}/refresh`, {
      method: "POST",
    }),
  approvePullRequestCI: (prId: string) =>
    apiFetch<
      PullRequestDetailResponse & {
        ok: boolean;
        acted_as_github_login: string;
        approved_count: number;
      }
    >(`/api/prs/${prId}/ci/approve`, {
      method: "POST",
    }),
  diagnosePullRequestCI: (prId: string) =>
    apiFetch<{
      ok: boolean;
      ai_diagnosis: import("./types").CIAIDiagnosis | null;
    }>(`/api/prs/${prId}/ci/diagnose`, {
      method: "POST",
    }),
  generateConflictDraft: (prId: string) =>
    apiFetch<{
      ok: boolean;
      no_conflict: boolean;
      message?: string;
      conflict: ConflictItem | null;
    }>(`/api/prs/${prId}/conflicts/resolve`, {
      method: "POST",
    }),
  pushConflictDraftToBranch: (prId: string, conflictId: string) =>
    apiFetch<{
      ok: boolean;
      acted_as_github_login: string;
      pushed_commit_sha: string;
      target_branch: string;
      conflict: ConflictItem;
    }>(`/api/prs/${prId}/conflicts/${conflictId}/push-branch`, {
      method: "POST",
    }),
  discardConflictDraft: (prId: string, conflictId: string) =>
    apiFetch<{ ok: boolean }>(`/api/prs/${prId}/conflicts/${conflictId}`, {
      method: "DELETE",
    }),
  askPullRequestQuestion: (
    prId: string,
    question: string,
    runId?: string | null,
    options?: {
      responseLanguage?: "zh" | "en";
      contextFindingIds?: string[];
      contextFiles?: string[];
      contextCiChecks?: string[];
      allowSandbox?: boolean;
    }
  ) =>
    apiFetch<{
      ok: boolean;
      model: string;
      answer_markdown: string;
      tool_calls?: import("./types").CopilotToolCallItem[];
      sandbox_used?: boolean;
      user_message?: import("./types").CopilotMessageItem;
      assistant_message?: import("./types").CopilotMessageItem;
      question_event: import("./types").TraceEventItem | null;
      reply_event: import("./types").TraceEventItem | null;
    }>(`/api/prs/${prId}/ask`, {
      method: "POST",
      body: JSON.stringify({
        question,
        run_id: runId || null,
        response_language: options?.responseLanguage ?? null,
        context_finding_ids: options?.contextFindingIds ?? [],
        context_files: options?.contextFiles ?? [],
        context_ci_checks: options?.contextCiChecks ?? [],
        allow_sandbox: Boolean(options?.allowSandbox),
      }),
    }),
  listCopilotMessages: (prId: string) =>
    apiFetch<{
      messages: import("./types").CopilotMessageItem[];
      worktree_available: boolean;
      sandbox_capable: boolean;
    }>(`/api/prs/${prId}/copilot/messages`),
  clearCopilotMessages: (prId: string) =>
    apiFetch<{ ok: boolean; archived_count: number }>(
      `/api/prs/${prId}/copilot/messages`,
      { method: "DELETE" }
    ),
  streamCopilotAsk: async (
    prId: string,
    payload: {
      question: string;
      run_id?: string | null;
      response_language?: "zh" | "en" | null;
      context_finding_ids?: string[];
      context_files?: string[];
      context_ci_checks?: string[];
      allow_sandbox?: boolean;
    },
    handlers: {
      onMeta?: (data: {
        model?: string;
        sandbox_enabled?: boolean;
        worktree_available?: boolean;
      }) => void;
      onToolStart?: (tool: import("./types").CopilotToolCallItem) => void;
      onToolEnd?: (tool: import("./types").CopilotToolCallItem) => void;
      onToken?: (delta: string) => void;
      onDone?: (data: {
        answer_markdown: string;
        model?: string;
        tool_calls?: import("./types").CopilotToolCallItem[];
        sandbox_used?: boolean;
        user_message?: import("./types").CopilotMessageItem;
        assistant_message?: import("./types").CopilotMessageItem;
      }) => void;
      onError?: (detail: string) => void;
    }
  ) => {
    const token = getStoredToken();
    const res = await fetch(`${API_BASE}/api/prs/${prId}/ask/stream`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      credentials: "include",
      body: JSON.stringify(payload),
    });
    if (!res.ok || !res.body) {
      let detail = `HTTP ${res.status}`;
      try {
        const j = (await res.json()) as { detail?: string };
        if (j.detail) detail = j.detail;
      } catch {
        // ignore
      }
      throw new Error(detail);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let currentEvent = "message";

    const flushFrame = (frame: string) => {
      const lines = frame.split(/\r?\n/);
      let evName = currentEvent;
      const dataLines: string[] = [];
      for (const ln of lines) {
        if (ln.startsWith("event:")) {
          evName = ln.slice(6).trim();
        } else if (ln.startsWith("data:")) {
          dataLines.push(ln.slice(5).trimStart());
        }
      }
      if (!dataLines.length) return;
      const rawData = dataLines.join("\n");
      let parsed: Record<string, unknown>;
      try {
        parsed = JSON.parse(rawData) as Record<string, unknown>;
      } catch {
        return;
      }
      if (evName === "copilot_meta") {
        handlers.onMeta?.(parsed as { model?: string; sandbox_enabled?: boolean; worktree_available?: boolean });
      } else if (evName === "tool_start") {
        handlers.onToolStart?.({
          call_id: String(parsed.call_id || ""),
          tool: String(parsed.tool || ""),
          summary: String(parsed.summary || ""),
          status: "running",
        });
      } else if (evName === "tool_end") {
        handlers.onToolEnd?.(parsed as unknown as import("./types").CopilotToolCallItem);
      } else if (evName === "token") {
        handlers.onToken?.(String(parsed.delta || ""));
      } else if (evName === "done") {
        handlers.onDone?.(
          parsed as unknown as {
            answer_markdown: string;
            model?: string;
            tool_calls?: import("./types").CopilotToolCallItem[];
            sandbox_used?: boolean;
            user_message?: import("./types").CopilotMessageItem;
            assistant_message?: import("./types").CopilotMessageItem;
          }
        );
      } else if (evName === "error") {
        handlers.onError?.(String(parsed.detail || "Copilot stream error"));
      }
      currentEvent = "message";
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sepIdx = buffer.indexOf("\n\n");
      while (sepIdx !== -1) {
        const frame = buffer.slice(0, sepIdx).trim();
        buffer = buffer.slice(sepIdx + 2);
        if (frame) flushFrame(frame);
        sepIdx = buffer.indexOf("\n\n");
      }
    }
    if (buffer.trim()) {
      flushFrame(buffer.trim());
    }
  },
  acceptPriorVerifications: (
    prId: string,
    findingIds: string[],
    runId?: string | null,
    note = ""
  ) =>
    apiFetch<{
      ok: boolean;
      accepted_count: number;
      accepted_finding_ids: string[];
      prior_verifications: import("./types").PriorFindingVerificationItem[];
    }>(`/api/prs/${prId}/verifications/accept`, {
      method: "POST",
      body: JSON.stringify({
        finding_ids: findingIds,
        run_id: runId || null,
        note,
      }),
    }),
  listAutofixPatches: (prId: string) =>
    apiFetch<{ patches: import("./types").VerifiedFixPatchItem[] }>(
      `/api/prs/${prId}/autofix`
    ),
  verifyAutofix: (
    prId: string,
    findingIds: string[],
    runId?: string | null,
    allowSandbox = true
  ) =>
    apiFetch<{ ok: boolean; patch: import("./types").VerifiedFixPatchItem }>(
      `/api/prs/${prId}/autofix/verify`,
      {
        method: "POST",
        body: JSON.stringify({
          finding_ids: findingIds,
          run_id: runId || null,
          allow_sandbox: allowSandbox,
        }),
      }
    ),
  applyAutofixSuggestions: (prId: string, patchId: string) =>
    apiFetch<{
      ok: boolean;
      updated_finding_ids: string[];
      suggestion_verified: boolean;
      patch: import("./types").VerifiedFixPatchItem;
    }>(`/api/prs/${prId}/autofix/${patchId}/apply-suggestions`, {
      method: "POST",
    }),
  pushAutofixBranch: (
    prId: string,
    patchId: string,
    confirmPush: boolean,
    commitMessage?: string
  ) =>
    apiFetch<{
      ok: boolean;
      commit_sha: string;
      patch: import("./types").VerifiedFixPatchItem;
    }>(`/api/prs/${prId}/autofix/${patchId}/push-branch`, {
      method: "POST",
      body: JSON.stringify({
        confirm_push: confirmPush,
        commit_message: commitMessage || null,
      }),
    }),

  // v5.0 Engineering Context Intelligence
  getPrContextSignals: (prId: string) =>
    apiFetch<{
      ok: boolean;
      linked_issues: import("./types").LinkedIssueItem[];
      issue_compliance: import("./types").IssueComplianceItem[];
      codeowners: import("./types").CodeownerMatchItem[];
      owned_by_viewer: boolean;
      git_hotspots: import("./types").GitHotspotItem[];
      external_alerts: import("./types").ExternalAlertItem[];
    }>(`/api/prs/${prId}/context`),
  refreshPrContextSignals: (prId: string) =>
    apiFetch<{
      ok: boolean;
      linked_issues: import("./types").LinkedIssueItem[];
      issue_compliance: import("./types").IssueComplianceItem[];
      codeowners: import("./types").CodeownerMatchItem[];
      owned_by_viewer: boolean;
      git_hotspots: import("./types").GitHotspotItem[];
      external_alerts: import("./types").ExternalAlertItem[];
    }>(`/api/prs/${prId}/context/refresh`, { method: "POST" }),

  // v5.0 Team Self-Evolution Memory & $0 checks.yaml Promotion
  listTeamMemoryEntries: (repoId: string) =>
    apiFetch<{
      entries: import("./types").TeamMemoryEntryItem[];
      counts: { proposed: number; active: number; promoted: number; archived: number };
    }>(`/api/repos/${repoId}/memory/entries`),
  reviewTeamMemoryEntry: (
    repoId: string,
    entryId: string,
    payload: {
      action: "approve" | "archive" | "reopen";
      title?: string;
      rule_summary?: string;
      path_glob?: string;
      candidate_check_yaml?: string;
    }
  ) =>
    apiFetch<{
      ok: boolean;
      entry: import("./types").TeamMemoryEntryItem;
      rendered_agents_md_chars: number;
    }>(`/api/repos/${repoId}/memory/entries/${entryId}/review`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  previewMemoryPromotion: (
    repoId: string,
    entryId: string,
    candidateCheckYaml?: string
  ) =>
    apiFetch<{
      ok: boolean;
      valid_yaml: boolean;
      validation_error: string | null;
      parsed_rule_id: string | null;
      normalized_rule_yaml: string;
      prs_scanned: number;
      matched_prs_count: number;
      total_matches: number;
      sample_matches: {
        pr_number: number;
        pr_title: string;
        rule_id: string;
        severity: string;
        file_path: string;
        line: number;
        title: string;
      }[];
    }>(`/api/repos/${repoId}/memory/entries/${entryId}/preview-promotion`, {
      method: "POST",
      body: JSON.stringify({
        candidate_check_yaml: candidateCheckYaml || null,
        max_prs: 25,
      }),
    }),
  promoteMemoryToCheck: (
    repoId: string,
    entryId: string,
    candidateCheckYaml?: string
  ) =>
    apiFetch<{
      ok: boolean;
      promoted_check_id: string;
      checks_yaml: string;
      entry: import("./types").TeamMemoryEntryItem;
    }>(`/api/repos/${repoId}/memory/entries/${entryId}/promote-check`, {
      method: "POST",
      body: JSON.stringify({
        candidate_check_yaml: candidateCheckYaml || null,
      }),
    }),
  mineMergedPrsForMemory: (repoId: string) =>
    apiFetch<{
      ok: boolean;
      mined_count: number;
      entries: import("./types").TeamMemoryEntryItem[];
    }>(`/api/repos/${repoId}/memory/mine-prs`, { method: "POST" }),

  // v5.0 Dual-Mode Golden Eval Harness
  listGoldenEvalCases: (repoId: string) =>
    apiFetch<{ cases: import("./types").GoldenEvalCaseItem[] }>(
      `/api/repos/${repoId}/eval/cases`
    ),
  curateGoldenEvalCases: (repoId: string) =>
    apiFetch<{
      ok: boolean;
      curated_count: number;
      cases: import("./types").GoldenEvalCaseItem[];
    }>(`/api/repos/${repoId}/eval/curate`, { method: "POST" }),
  updateGoldenEvalCase: (repoId: string, caseId: string, isPinned: boolean) =>
    apiFetch<{ ok: boolean; case: import("./types").GoldenEvalCaseItem }>(
      `/api/repos/${repoId}/eval/cases/${caseId}`,
      { method: "PATCH", body: JSON.stringify({ is_pinned: isPinned }) }
    ),
  listGoldenEvalRuns: (repoId: string) =>
    apiFetch<{ runs: import("./types").GoldenEvalRunItem[] }>(
      `/api/repos/${repoId}/eval/runs`
    ),
  runGoldenEval: (
    repoId: string,
    payload: {
      mode: "policy_zero_cost" | "llm_replay";
      candidate_label?: string;
      checks_yaml?: string | null;
      llm_tier?: "economy" | "balanced" | "deep";
      max_budget_usd?: number;
      max_cases?: number;
    }
  ) =>
    apiFetch<{ ok: boolean; run: import("./types").GoldenEvalRunItem }>(
      `/api/repos/${repoId}/eval/run`,
      { method: "POST", body: JSON.stringify(payload) }
    ),
  simulatePush: (prId: string) =>
    apiFetch<PullRequestDetailResponse>(`/api/prs/${prId}/simulate-push`, {
      method: "POST",
    }),
  approvePullRequest: (prId: string, body = "") =>
    apiFetch<
      PullRequestDetailResponse & {
        ok: boolean;
        mode: string;
        approved_by_login: string;
        github_review_id?: number | null;
        github_review_url?: string | null;
      }
    >(`/api/prs/${prId}/approve`, {
      method: "POST",
      body: JSON.stringify({ body }),
    }),
  mergePullRequest: (
    prId: string,
    merge_method: "squash" | "merge" | "rebase" = "squash",
    commit_title = ""
  ) =>
    apiFetch<{
      ok: boolean;
      mode: string;
      merged_by_login: string;
      merge_method: string;
      merge_sha?: string | null;
      destroyed_workspace_ids: string[];
    }>(`/api/prs/${prId}/merge`, {
      method: "POST",
      body: JSON.stringify({ merge_method, commit_title }),
    }),

  listReviews: () => apiFetch<{ reviews: ReviewRunSummary[] }>("/api/reviews"),
  getReview: (id: string) => apiFetch<{ review: ReviewRunDetail }>(`/api/reviews/${id}`),
  publishReview: (runId: string, findingIds: string[], event: "COMMENT" | "REQUEST_CHANGES") =>
    apiFetch<{
      ok: boolean;
      mode: string;
      acted_as_github_login: string;
      published_count: number;
      merge_blocked: boolean;
    }>(`/api/reviews/${runId}/publish`, {
      method: "POST",
      body: JSON.stringify({ finding_ids: findingIds, event, include_summary: true }),
    }),
  submitFindingFeedback: (runId: string, findingId: string, status: string, note: string) =>
    apiFetch<{ ok: boolean; memory_updated: boolean }>(
      `/api/reviews/${runId}/findings/${findingId}/feedback`,
      {
        method: "POST",
        body: JSON.stringify({ status, note }),
      }
    ),

  listWorkspaces: () => apiFetch<{ workspaces: WorkspaceItem[] }>("/api/workspaces"),
  suspendWorkspace: (wsId: string) =>
    apiFetch<{ workspace: WorkspaceItem }>(`/api/workspaces/${wsId}/suspend`, { method: "POST" }),
  destroyWorkspace: (wsId: string) =>
    apiFetch<{ workspace: WorkspaceItem }>(`/api/workspaces/${wsId}/destroy`, { method: "POST" }),
  reapExpiredWorkspaces: () =>
    apiFetch<{ ok: boolean; count: number; destroyed_workspace_ids: string[] }>(
      "/api/workspaces/reap-expired",
      { method: "POST" }
    ),

  listConflicts: () => apiFetch<{ conflicts: ConflictItem[] }>("/api/conflicts"),
  publishConflict: (conflictId: string, dryRun = false) =>
    apiFetch<{
      ok: boolean;
      mode: string;
      acted_as_github_login?: string;
      comment_markdown: string;
    }>(`/api/conflicts/${conflictId}/publish`, {
      method: "POST",
      body: JSON.stringify({ dry_run: dryRun }),
    }),

  listPatrolReports: () => apiFetch<{ reports: PatrolReportItem[] }>("/api/patrol/reports"),
  runPatrolNow: (repoId: string) =>
    apiFetch<{ report: PatrolReportItem }>(`/api/patrol/run/${repoId}`, { method: "POST" }),

  listNotificationChannels: () =>
    apiFetch<{ channels: NotificationChannelItem[] }>("/api/notifications/channels"),
  listNotificationDeliveries: () =>
    apiFetch<{ deliveries: NotificationDeliveryItem[] }>("/api/notifications/deliveries"),
  createNotificationChannel: (payload: {
    name: string;
    channel_type: "slack" | "discord" | "feishu" | "telegram" | "webhook";
    target_url: string;
    signing_secret?: string;
    repository_id?: string | null;
    events?: string[];
    enabled?: boolean;
  }) =>
    apiFetch<{ ok: boolean; channel: NotificationChannelItem }>("/api/notifications/channels", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateNotificationChannel: (
    channelId: string,
    payload: { name?: string; enabled?: boolean; events?: string[] }
  ) =>
    apiFetch<{ ok: boolean; channel: NotificationChannelItem }>(
      `/api/notifications/channels/${channelId}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),
  deleteNotificationChannel: (channelId: string) =>
    apiFetch<{ ok: boolean }>(`/api/notifications/channels/${channelId}`, {
      method: "DELETE",
    }),
  testNotificationChannel: (channelId: string) =>
    apiFetch<{
      ok: boolean;
      delivery: { status: string; http_status?: number | null; error_message?: string | null };
    }>(`/api/notifications/channels/${channelId}/test`, { method: "POST" }),

  getAnalyticsSummary: (repositoryId?: string | null, days = 30) => {
    const qs = new URLSearchParams();
    if (repositoryId) qs.set("repository_id", repositoryId);
    qs.set("days", String(days));
    return apiFetch<AnalyticsSummaryData>(`/api/analytics/summary?${qs.toString()}`);
  },

  bindGitLabPAT: (token: string, base_url?: string) =>
    apiFetch<{
      ok: boolean;
      gitlab_username: string;
      gitlab_base_url: string;
      user: UserProfile;
    }>("/api/auth/gitlab-pat", {
      method: "POST",
      body: JSON.stringify({ token, base_url }),
    }),

  deleteGitLabPAT: () =>
    apiFetch<{ ok: boolean; user: UserProfile }>("/api/auth/gitlab-pat", {
      method: "DELETE",
    }),

  pruneRetentionData: () =>
    apiFetch<{
      ok: boolean;
      result: {
        retention_days: number;
        trace_events_deleted: number;
        notification_deliveries_deleted: number;
        patrol_reports_deleted: number;
        review_diffs_cleared: number;
      };
    }>("/api/settings/retention/prune", { method: "POST" }),

  listAuditLogs: (action?: string | null, limit = 80) => {
    const qs = new URLSearchParams({ limit: String(limit) });
    if (action) qs.set("action", action);
    return apiFetch<{ logs: AuditLogItem[] }>(`/api/admin/audit-logs?${qs.toString()}`);
  },
  downloadAuditLogsExport: async (
    format: "csv" | "jsonl",
    action?: string | null
  ) => {
    const qs = new URLSearchParams({ format });
    if (action) qs.set("action", action);
    const token = getStoredToken();
    const res = await fetch(`${API_BASE}/api/admin/audit-logs/export?${qs.toString()}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      credentials: "include",
    });
    if (!res.ok) {
      throw new Error(`Export failed (HTTP ${res.status})`);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `deepreviewer-audit-logs.${format}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  downloadReviewExport: async (
    runId: string,
    format: "markdown" | "sarif" | "json",
    includeDismissed = false
  ) => {
    const qs = new URLSearchParams({ format });
    if (includeDismissed) qs.set("include_dismissed", "true");
    const token = getStoredToken();
    const res = await fetch(
      `${API_BASE}/api/reviews/${encodeURIComponent(runId)}/export?${qs.toString()}`,
      {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        credentials: "include",
      }
    );
    if (!res.ok) {
      throw new Error(`Export failed (HTTP ${res.status})`);
    }
    const disposition = res.headers.get("content-disposition") || "";
    const match = disposition.match(/filename="([^"]+)"/i);
    const ext = format === "markdown" ? "md" : format === "sarif" ? "sarif.json" : "json";
    const filename = match?.[1] || `deepreviewer-review-${runId.slice(0, 8)}.${ext}`;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    return filename;
  },

  listApiTokens: () =>
    apiFetch<{ tokens: PersonalApiTokenItem[] }>("/api/auth/api-tokens"),

  createApiToken: (payload: {
    name: string;
    scopes?: string[];
    expires_in_days?: number | null;
  }) =>
    apiFetch<{ ok: boolean; token: string; api_token: PersonalApiTokenItem }>(
      "/api/auth/api-tokens",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  revokeApiToken: (tokenId: string) =>
    apiFetch<{ ok: boolean; api_token: PersonalApiTokenItem }>(
      `/api/auth/api-tokens/${encodeURIComponent(tokenId)}`,
      {
        method: "DELETE",
      }
    ),
};
