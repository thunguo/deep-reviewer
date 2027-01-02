export type UserRole = "admin" | "maintainer" | "contributor";

export interface DevAccountItem {
  github_login: string;
  name: string;
  role: UserRole;
  github_repo_permissions: Record<string, string>;
}

export interface SetupStatusData {
  deployment_mode: "solo" | "community";
  onboarding_completed: boolean;
  requires_setup_token: boolean;
  github_oauth_configured: boolean;
  enable_dev_auth: boolean;
  has_llm_key: boolean;
  has_repo: boolean;
  default_ui_language: "auto" | "zh-CN" | "en-US";
  version: string;
}

export interface HealthStatusData {
  status: "ok" | "degraded" | string;
  service: string;
  version?: string;
  db_ok: boolean;
  db_latency_ms?: number | null;
  db_error?: string | null;
  sandbox_driver: string;
  sandbox_network_mode?: string;
  packs_loaded: string[];
  langgraph_postgres: boolean;
  dbos_launched: boolean;
  zero_trust_no_merge: boolean;
  secrets_hardened?: boolean;
}

export interface LLMProviderPresetItem {
  id: string;
  name: string;
  description: string;
  protocol: "openai" | "anthropic" | "google_genai" | "multi";
  default_base_url: string;
  requires_api_key: boolean;
  supports_prompt_cache_key: boolean;
  supports_reasoning_effort: boolean;
  tiers: Record<"economy" | "balanced" | "deep", Record<string, string>>;
}

export interface BudgetSnapshotData {
  daily_spent_usd: number;
  monthly_spent_usd: number;
  daily_budget_usd?: number | null;
  monthly_budget_usd?: number | null;
  alert_ratio: number;
  daily_alert: boolean;
  monthly_alert: boolean;
  daily_exceeded: boolean;
  monthly_exceeded: boolean;
  alert_triggered: boolean;
  exceeded: boolean;
}

export interface AuthConfigData {
  github_oauth_enabled: boolean;
  gitlab_oauth_enabled?: boolean;
  gitlab_oauth_base_url?: string;
  oidc_enabled?: boolean;
  oidc_display_name?: string;
  enable_dev_auth: boolean;
  dev_accounts: DevAccountItem[];
}

export type FindingResolutionStatus =
  | "OPEN"
  | "ADDRESSED"
  | "WONT_FIX"
  | "FALSE_POSITIVE";

export type PullRequestStage =
  | "UNREVIEWED"
  | "REVIEWING"
  | "REVIEW_FAILED"
  | "AWAITING_RESOLUTION"
  | "READY_FOR_REREVIEW"
  | "READY_TO_MERGE"
  | "MERGED"
  | "CLOSED";

export interface UserProfile {
  id: string;
  github_id?: number;
  github_login: string;
  name?: string | null;
  email?: string | null;
  avatar_url?: string | null;
  role: UserRole;
  role_override?: UserRole | null;
  ui_language?: "auto" | "zh-CN" | "en-US";
  is_local_solo_owner?: boolean;
  github_connected?: boolean;
  github_scopes?: string;
  has_personal_pat?: boolean;
  personal_pat_scopes?: string;
  has_gitlab_pat?: boolean;
  gitlab_base_url?: string | null;
  gitlab_username?: string | null;
  rate_limit_remaining?: number;
  github_repo_permissions: Record<string, string>;
  can_manage_platform: boolean;
  can_review_all_prs: boolean;
  merge_permission: string;
}

export interface AdminUserItem {
  id: string;
  github_id: number;
  github_login: string;
  auth_provider?: "github" | "gitlab" | "oidc" | "solo" | string;
  name?: string | null;
  email?: string | null;
  avatar_url?: string | null;
  role: UserRole;
  role_override?: UserRole | null;
  github_connected: boolean;
  github_repo_permissions: Record<string, string>;
  github_permissions_synced_at?: string | null;
  created_at: string;
}

export interface RepositoryItem {
  id: string;
  owner: string;
  name: string;
  full_name: string;
  default_branch: string;
  pack_id: string;
  patrol_enabled: boolean;
  patrol_cron: string;
  auto_publish_reviews: boolean;
  is_community_shared?: boolean;
  forge_type?: string;
  forge_api_base_url?: string | null;
  review_language?: "auto" | "en" | "zh";
  sandbox_mode?: "auto" | "custom_image" | "readonly_no_sandbox";
  sandbox_network_mode?: "bridge" | "none";
  sandbox_image_override?: string | null;
  auto_review_enabled?: boolean;
  commit_status_mode?: "off" | "on_publish" | "on_review";
  webhook_enabled?: boolean;
  has_webhook_secret?: boolean;
  webhook_path?: string;
  contributor_daily_limit?: number | null;
  clone_url?: string | null;
  created_at: string;
}

export interface SkillPackItem {
  id: string;
  name: string;
  version: string;
  description: string;
  repo_patterns: string[];
  languages: string[];
  default_base_branch: string;
  sandbox_image: string;
  primary_toolchain: string;
  e2e_toolchain?: string | null;
  skills: { name: string; description: string; triggers: string[] }[];
  sidecar_profiles: string[];
  norm_rules_count: number;
  has_rubric: boolean;
}

export interface WorkspaceItem {
  id: string;
  repository_id: string;
  repository_full_name?: string;
  pr_number: number;
  base_branch: string;
  base_sha?: string | null;
  head_sha?: string | null;
  status: string;
  driver: string;
  has_conflict: boolean;
  conflict_files: string[];
  suspended_at?: string | null;
  expires_at?: string | null;
  remaining_ttl_seconds?: number | null;
  destroyed_at?: string | null;
  destroy_reason?: string | null;
  reactivation_count: number;
}

export interface ReviewFindingItem {
  id: string;
  rule_id: string;
  severity: "P0" | "P1" | "P2" | "INFO";
  category: string;
  title: string;
  body_markdown: string;
  file_path?: string | null;
  line_start?: number | null;
  line_end?: number | null;
  side: "RIGHT" | "LEFT";
  suggested_code?: string | null;
  suggestion_verified?: boolean;
  suggestion_verified_patch_id?: string | null;
  suggestion_verification_summary?: string | null;
  evidence?: string | null;
  source_agent: string;
  status: "PENDING" | "PUBLISHED" | "FALSE_POSITIVE" | "DISMISSED";
  resolution_status: FindingResolutionStatus;
  resolution_note?: string | null;
  resolved_by_login?: string | null;
  resolved_at?: string | null;
  published_by_login?: string | null;
  github_comment_id?: number | null;
  published_at?: string | null;
  has_existing_github_thread?: boolean;
}

export interface TraceEventItem {
  id?: number | null;
  review_run_id?: string;
  event_type: string;
  agent_name?: string;
  title: string;
  payload: Record<string, unknown>;
  created_at?: string;
}

export interface ConflictItem {
  id: string;
  review_run_id?: string | null;
  workspace_id?: string | null;
  repository_full_name?: string;
  pr_number?: number;
  base_branch?: string;
  base_sha?: string | null;
  head_sha?: string | null;
  conflicted_files: string[];
  git_apply_patch: string;
  resolution_guide_markdown: string;
  verification_status: string;
  verification_log: string;
  published_by_login?: string | null;
  published_comment_id?: number | null;
  published_at?: string | null;
  pushed_commit_sha?: string | null;
  pushed_by_login?: string | null;
  pushed_at?: string | null;
  created_at?: string | null;
}

export interface RubricEvaluationItem {
  iteration: number;
  result: string;
  explanation: string;
  criteria: { name: string; passed: boolean; gap?: string }[];
  unverified: boolean;
}

export interface CICheckItem {
  name: string;
  run_id?: number | null;
  status?: string;
  conclusion?: string;
  html_url?: string;
  title?: string;
  summary?: string;
  bucket?: "passed" | "failing" | "pending";
}

export interface CIAIDiagnosis {
  status: "RUNNING" | "COMPLETED" | "FAILED";
  head_sha?: string;
  failing_fingerprint?: string;
  markdown?: string;
  model?: string;
  updated_at?: string;
}

export interface CISummary {
  overall?: string;
  total?: number;
  passed_count?: number;
  pending_count?: number;
  failing_count?: number;
  action_required_count?: number;
  source?: string;
  passed?: string[];
  pending?: string[];
  failing?: {
    name: string;
    conclusion?: string;
    html_url?: string;
    title?: string;
    summary?: string;
  }[];
  checks?: CICheckItem[];
  ai_diagnosis?: CIAIDiagnosis | null;
}

export interface PRTimelineEvent {
  kind?: "commit" | "review" | "comment";
  type?: "commit" | "review" | "comment";
  id?: string;
  sha?: string;
  author: string;
  avatar_url?: string | null;
  state?: string;
  title?: string;
  body?: string;
  url?: string;
  created_at?: string;
}

export interface PRReviewThreadComment {
  author: string;
  avatar_url?: string | null;
  body: string;
  url?: string;
  created_at?: string;
}

export interface PRReviewThread {
  id?: string;
  path: string;
  line?: number | null;
  is_resolved: boolean;
  is_outdated?: boolean;
  comments: PRReviewThreadComment[];
}

export interface PRSemanticChangeItem {
  area: string;
  summary: string;
  files: string[];
}

export interface PRSemanticDigest {
  status?: "RUNNING" | "COMPLETED" | "FAILED";
  head_sha?: string;
  scope_tag?:
    | "bugfix"
    | "feature"
    | "refactor"
    | "perf"
    | "benchmark"
    | "test"
    | "docs"
    | "ci"
    | "chore"
    | string;
  intent?: string;
  changes?: PRSemanticChangeItem[];
  impact_note?: string;
  model?: string;
  updated_at?: string;
}

export interface PRTimelineData {
  events?: PRTimelineEvent[];
  review_threads?: PRReviewThread[];
  counts?: {
    commits?: number;
    reviews?: number;
    comments?: number;
    threads?: number;
    unresolved_threads?: number;
  };
}

export interface TokenUsageBucket {
  calls: number;
  input_tokens: number;
  cached_input_tokens: number;
  uncached_input_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
  total_tokens: number;
  cache_hit_rate?: number;
  estimated_cost_usd: number;
  estimated_cost_cny?: number;
}

export interface TokenUsageSummary {
  total_calls?: number;
  input_tokens?: number;
  cached_input_tokens?: number;
  uncached_input_tokens?: number;
  output_tokens?: number;
  reasoning_tokens?: number;
  total_tokens?: number;
  cache_hit_rate?: number;
  estimated_cost_usd?: number;
  estimated_cost_cny?: number;
  cost_multiplier?: number;
  usd_to_cny?: number;
  by_model?: Record<string, TokenUsageBucket>;
  by_agent?: Record<string, TokenUsageBucket>;
}

export interface ReviewRunSummary {
  id: string;
  repository_id: string;
  repository_full_name: string;
  pack_id: string;
  workspace_id?: string | null;
  workspace?: WorkspaceItem | null;
  triggered_by_login?: string | null;
  pr_number: number;
  pr_title: string;
  pr_author: string;
  pr_url: string;
  base_branch: string;
  base_sha?: string | null;
  head_sha?: string | null;
  trigger_source: string;
  status: string;
  merge_verdict: string;
  sandbox_mode_used?: string | null;
  review_language_used?: string | null;
  repo_review_language?: string | null;
  estimated_cost_usd?: number | null;
  scorecard: Record<string, number>;
  token_usage?: TokenUsageSummary;
  ci_summary: CISummary;
  published_review_id?: number | null;
  published_by_login?: string | null;
  published_at?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  created_at: string;
}

export type PriorVerificationStatus =
  | "VERIFIED_FIXED"
  | "PARTIALLY_ADDRESSED"
  | "STILL_OPEN"
  | "OUTDATED_REMOVED";

export interface PriorFindingVerificationItem {
  prior_finding_id: string;
  prior_run_id: string;
  rule_id: string;
  severity: string;
  title: string;
  file_path?: string | null;
  line_start?: number | null;
  status: PriorVerificationStatus;
  confidence: number;
  evidence_summary: string;
  current_file_path?: string | null;
  current_line_start?: number | null;
  matched_thread_id?: string | null;
  matched_thread_resolved?: boolean;
  prior_resolution_status?: string;
  verification_method?: string;
}

export interface CopilotToolCallItem {
  call_id: string;
  tool: string;
  summary: string;
  status: "running" | "ok" | "error" | "blocked" | string;
  duration_ms?: number;
  output_preview?: string;
}

export interface CopilotMessageItem {
  id: string;
  repository_id?: string;
  pr_number?: number;
  review_run_id?: string | null;
  role: "user" | "assistant";
  author_login: string;
  content_markdown: string;
  model_used?: string | null;
  response_language?: string;
  context_labels?: string[];
  tool_calls?: CopilotToolCallItem[];
  sandbox_used?: boolean;
  created_at?: string;
}

export interface VerifiedFixPatchItem {
  id: string;
  repository_id: string;
  review_run_id: string;
  pr_number: number;
  head_sha: string;
  finding_ids: string[];
  target_files: string[];
  git_apply_patch: string;
  per_finding_suggestions: Record<
    string,
    {
      file_path?: string | null;
      line_start?: number | null;
      line_end?: number | null;
      suggested_code: string;
    }
  >;
  explanation_markdown: string;
  verification_status:
    | "VERIFIED_PASSED"
    | "VERIFICATION_FAILED"
    | "UNVERIFIED_NO_SANDBOX";
  verification_commands: string[];
  verification_log: string;
  repair_attempts: number;
  applied_to_findings_at?: string | null;
  pushed_commit_sha?: string | null;
  pushed_by_login?: string | null;
  pushed_at?: string | null;
  created_by_login: string;
  created_at: string;
}

export interface LinkedIssueItem {
  number: number;
  repo_full_name?: string;
  title: string;
  body?: string;
  state?: string;
  html_url?: string;
  labels?: string[];
}

export interface IssueComplianceItem {
  issue_number: number;
  issue_title?: string;
  issue_url?: string;
  criterion: string;
  status: "MET" | "PARTIAL" | "MISSING";
  evidence?: string;
  related_files?: string[];
}

export interface CodeownerMatchItem {
  owner: string;
  matched_files: string[];
  matched_count: number;
  patterns?: string[];
}

export interface GitHotspotItem {
  file_path: string;
  commits_90d: number;
  fix_commits_90d?: number;
  revert_commits_90d: number;
  fix_ratio?: number;
  risk_score?: number;
  level: "high" | "medium" | string;
}

export interface ExternalAlertItem {
  tool: string;
  source_agent: string;
  rule_id: string;
  severity: string;
  category?: string;
  title: string;
  body_markdown?: string;
  file_path?: string | null;
  line_start?: number | null;
  line_end?: number | null;
}

export interface TeamMemoryEntryItem {
  id: string;
  repository_id: string;
  kind: "suppress_fp" | "team_convention" | "security_invariant" | string;
  title: string;
  rule_summary: string;
  path_glob: string;
  source_kind: string;
  evidence_count: number;
  evidence: Record<string, unknown>[];
  candidate_check_yaml: string;
  promoted_check_id?: string | null;
  status: "PROPOSED" | "ACTIVE" | "PROMOTED_TO_CHECK" | "ARCHIVED" | string;
  reviewed_by_login?: string | null;
  reviewed_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface GoldenEvalCaseItem {
  id: string;
  repository_id: string;
  pr_number: number;
  pr_title: string;
  source_run_id?: string | null;
  expected_tp_count: number;
  expected_fp_count: number;
  is_pinned: boolean;
  created_by_login: string;
  created_at: string;
}

export interface GoldenEvalRunItem {
  id: string;
  repository_id: string;
  mode: "policy_zero_cost" | "llm_replay" | string;
  candidate_label: string;
  config_snapshot: Record<string, unknown>;
  case_count: number;
  tp_hits: number;
  fp_hits: number;
  fn_misses: number;
  precision: number;
  recall: number;
  f1_score: number;
  baseline_precision?: number | null;
  baseline_recall?: number | null;
  baseline_f1?: number | null;
  delta_precision?: number | null;
  delta_recall?: number | null;
  delta_f1?: number | null;
  estimated_cost_usd: number;
  case_results: {
    case_id?: string;
    pr_number: number;
    pr_title: string;
    is_pinned?: boolean;
    tp_hits: number;
    fp_hits: number;
    fn_misses: number;
    predicted_count: number;
    expected_tp_count: number;
  }[];
  created_by_login: string;
  created_at: string;
}

export interface ReviewRunDetail extends ReviewRunSummary {
  pr_body: string;
  pr_digest?: PRSemanticDigest | null;
  summary_markdown: string;
  raw_diff: string;
  previous_run_id?: string | null;
  previous_head_sha?: string | null;
  incremental_diff?: string;
  prior_verifications?: PriorFindingVerificationItem[];
  issue_compliance?: IssueComplianceItem[];
  context_signals?: Record<string, unknown>;
  e2e_summary: Record<string, unknown>;
  rubric_evaluations: RubricEvaluationItem[];
  trace_url?: string | null;
  error_message?: string | null;
  findings: ReviewFindingItem[];
  conflicts: ConflictItem[];
  traces: TraceEventItem[];
}

export interface PullRequestRunHistoryItem {
  id: string;
  head_sha?: string | null;
  merge_verdict: string;
  status: string;
  trigger_source: string;
  triggered_by_login?: string | null;
  token_usage?: TokenUsageSummary;
  created_at: string;
}

export interface PullRequestItem {
  id: string;
  repository_id: string;
  repository_full_name: string;
  forge_type?: "github" | "gitlab" | string;
  pack_id: string;
  pr_number: number;
  title: string;
  body: string;
  author_login: string;
  author_avatar_url?: string | null;
  state: "open" | "closed" | "merged";
  draft: boolean;
  html_url: string;
  base_branch: string;
  base_sha: string;
  head_branch: string;
  head_sha: string;
  head_repo_full_name?: string;
  maintainer_can_modify?: boolean;
  additions: number;
  deletions: number;
  changed_files: number;
  has_conflict: boolean;
  ci_status: string;
  ci_summary?: CISummary;
  timeline?: PRTimelineData;
  pr_digest?: PRSemanticDigest | null;
  labels: string[];
  linked_issues?: LinkedIssueItem[];
  codeowners?: CodeownerMatchItem[];
  owned_by_viewer?: boolean;
  git_hotspots?: GitHotspotItem[];
  external_alerts?: ExternalAlertItem[];
  merged_by_login?: string | null;
  merged_at?: string | null;
  updated_at: string;
  runs_count: number;
  latest_run_id?: string | null;
  latest_verdict?: string | null;
  latest_scorecard: Record<string, number>;
  latest_token_usage?: TokenUsageSummary;
  latest_reviewed_at?: string | null;
  latest_triggered_by?: string | null;
  latest_trigger_source?: string | null;
  latest_published_by_login?: string | null;
  has_unpublished_review_draft?: boolean;
  workspace?: WorkspaceItem | null;
  review_stage: PullRequestStage;
  total_findings_count: number;
  open_findings_count: number;
  open_blocking_count: number;
  addressed_findings_count: number;
  wont_fix_findings_count: number;
  false_positive_findings_count: number;
  has_new_commits_since_review: boolean;
  can_start_review: boolean;
  can_re_review: boolean;
  re_review_gate_reason: string;
  user_github_repo_permission: string;
  user_has_github_merge_permission: boolean;
  can_push_conflict_resolution?: boolean;
  can_merge: boolean;
  merge_gate_reason: string;
  approval_summary?: ApprovalSummary;
  merge_gate_checks?: MergeGateCheck[];
  conflicts?: ConflictItem[];
  raw_diff_preview?: string;
  run_history?: PullRequestRunHistoryItem[];
}

export interface ApprovalReviewer {
  login: string;
  avatar_url?: string;
  state: "APPROVED" | "CHANGES_REQUESTED" | "DISMISSED" | string;
  author_association: string;
  author_can_push: boolean;
  counts_toward_merge: boolean;
  is_stale: boolean;
  ineligible_reason?: string;
  commit_oid?: string;
  submitted_at?: string;
}

export interface ApprovalSummary {
  review_decision: "APPROVED" | "REVIEW_REQUIRED" | "CHANGES_REQUESTED" | "NONE" | string;
  merge_state_status: string;
  required_approving_review_count: number;
  valid_approvals_count: number;
  ineligible_approvals_count: number;
  changes_requested_count: number;
  approvals_satisfied: boolean;
  approvers: ApprovalReviewer[];
  dismiss_stale_reviews: boolean;
  strict_status_checks: boolean;
  required_status_checks: string[];
  missing_required_checks: string[];
  requires_conversation_resolution: boolean;
  unresolved_threads_count: number;
  allowed_merge_methods: ("squash" | "merge" | "rebase")[];
  rule_source: string;
  viewer_has_approved: boolean;
  viewer_can_approve: boolean;
  viewer_approve_reason: string;
}

export interface MergeGateCheck {
  key: string;
  label: string;
  passed: boolean;
  blocking: boolean;
  detail: string;
}

export interface PullRequestDetailResponse {
  pr: PullRequestItem;
  active_review: ReviewRunDetail | null;
}

export interface PatrolReportItem {
  id: string;
  repository_id: string;
  repository_full_name: string;
  patrol_date: string;
  total_open_prs: number;
  conflicted_prs_count: number;
  ci_failing_prs_count: number;
  missing_release_note_count: number;
  summary_markdown: string;
  items: {
    pr_number: number;
    title: string;
    author: string;
    has_conflict: boolean;
    ci_status: string;
    failing_checks: string[];
    missing_release_note: boolean;
    wip_blocked: boolean;
    risk_flags: string[];
  }[];
}

export interface TenantSettingsData {
  deployment_mode?: "solo" | "community";
  onboarding_completed?: boolean;
  llm_provider_preset?: string;
  llm_tier?: "economy" | "balanced" | "deep";
  llm_base_url?: string;
  sub2api_base_url: string;
  has_custom_llm_key?: boolean;
  has_custom_sub2api_key: boolean;
  has_platform_sub2api_key: boolean;
  model_overrides: Record<string, string>;
  fallback_llm_provider_preset?: string;
  fallback_llm_base_url?: string;
  has_fallback_llm_key?: boolean;
  fallback_llm_tier?: "economy" | "balanced" | "deep";
  retention_days?: number;
  daily_budget_usd?: number | null;
  monthly_budget_usd?: number | null;
  budget_alert_ratio?: number;
  budget_snapshot?: BudgetSnapshotData;
  contributor_daily_review_limit?: number;
  default_ui_language?: "auto" | "zh-CN" | "en-US";
  default_patrol_cron: string;
  auto_publish_patrol_comments: boolean;
  langfuse_enabled: boolean;
  langsmith_enabled: boolean;
  sandbox_driver: string;
  workspace_suspend_ttl_hours: number;
  zero_trust_no_merge: boolean;
}

export interface RepoSkillEntry {
  name: string;
  description: string;
  path_triggers: string[];
  content: string;
}

export interface RepoSkillProfileData {
  repository_id: string;
  full_name: string;
  has_custom_profile: boolean;
  source: string;
  effective_pack_source: string;
  effective_pack_id: string;
  effective_pack_name: string;
  pack_yaml: string;
  rubric_md: string;
  checks_yaml?: string;
  default_checks_yaml_template?: string;
  skills_json: RepoSkillEntry[];
  detected_languages: string[];
  detected_toolchain: string;
  sandbox_mode: string;
  default_sandbox_image?: string | null;
  bootstrapped_at?: string | null;
  updated_at?: string | null;
  max_bootstrap_budget_usd: number;
}

export interface NotificationChannelItem {
  id: string;
  repository_id?: string | null;
  name: string;
  channel_type: "slack" | "discord" | "feishu" | "telegram" | "webhook";
  has_target_url: boolean;
  has_signing_secret: boolean;
  events: string[];
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface NotificationDeliveryItem {
  id: string;
  channel_id: string;
  channel_name: string;
  channel_type: string;
  event_type: string;
  idempotency_key: string;
  status: "SENT" | "FAILED" | string;
  http_status?: number | null;
  error_message?: string | null;
  created_at: string;
}

export interface AnalyticsDailyPoint {
  date: string;
  reviews: number;
  cost_usd: number;
  findings: number;
}

export interface AnalyticsRuleRow {
  rule_id: string;
  category: string;
  total: number;
  published: number;
  addressed: number;
  false_positive: number;
  fp_rate: number;
}

export interface AnalyticsRepoRow {
  repository_id: string;
  full_name: string;
  reviews: number;
  cost_usd: number;
  findings: number;
  false_positive_rate: number;
}

export interface AnalyticsSummaryData {
  window_days: number;
  repository_id?: string | null;
  total_reviews: number;
  completed_reviews: number;
  failed_reviews: number;
  cancelled_reviews?: number;
  avg_duration_seconds: number;
  total_cost_usd: number;
  avg_cost_per_review_usd: number;
  total_tokens: number;
  avg_cache_hit_rate: number;
  findings_summary: {
    total: number;
    published: number;
    addressed: number;
    wont_fix: number;
    false_positive: number;
    open: number;
    human_manual: number;
    ai_generated: number;
    adoption_rate: number;
    false_positive_rate: number;
  };
  severity_counts: Record<string, number>;
  verdict_counts: Record<string, number>;
  daily_series: AnalyticsDailyPoint[];
  rule_leaderboard: AnalyticsRuleRow[];
  by_repository: AnalyticsRepoRow[];
}

export interface AuditLogItem {
  id: string;
  actor_user_id?: string | null;
  actor_login: string;
  action: string;
  resource_type: string;
  resource_id: string;
  summary: string;
  metadata?: Record<string, unknown>;
  ip_address?: string | null;
  created_at: string;
}

export interface PersonalApiTokenItem {
  id: string;
  name: string;
  token_prefix: string;
  scopes: string[];
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  created_at: string | null;
  active: boolean;
}
