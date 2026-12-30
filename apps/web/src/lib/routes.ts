export type WorkspaceViewId =
  | "inbox"
  | "studio"
  | "repositories"
  | "insights"
  | "settings";

export type InboxQueueId =
  | "needs_action"
  | "draft_ready"
  | "unreviewed"
  | "open_issues"
  | "mergeable"
  | "patrol"
  | "all"
  | "merged";

export type StudioLensId = "code" | "checks";

/** Kept as compatibility alias for legacy tab query parameters (`?tab=diff|conflicts|timeline`) */
export type StudioTabId = "overview" | "diff" | "timeline" | "conflicts";

export type RepoWorkspaceTabId = "prs" | "rules" | "automation" | "health";

export type SettingsSectionId =
  | "ai"
  | "notifications"
  | "developer"
  | "members"
  | "ops";

export interface ParsedAppRoute {
  view: WorkspaceViewId;
  inboxQueue: InboxQueueId;
  prId: string | null;
  studioLens: StudioLensId;
  studioTab: StudioTabId;
  repoId: string | null;
  repoTab: RepoWorkspaceTabId;
  settingsSection: SettingsSectionId;
}

const VALID_INBOX_QUEUES = new Set<InboxQueueId>([
  "needs_action",
  "draft_ready",
  "unreviewed",
  "open_issues",
  "mergeable",
  "patrol",
  "all",
  "merged",
]);

const VALID_STUDIO_TABS = new Set<StudioTabId>([
  "overview",
  "diff",
  "timeline",
  "conflicts",
]);

const VALID_REPO_TABS = new Set<RepoWorkspaceTabId>([
  "prs",
  "rules",
  "automation",
  "health",
]);

const VALID_SETTINGS_SECTIONS = new Set<SettingsSectionId>([
  "ai",
  "notifications",
  "developer",
  "members",
  "ops",
]);

function mapLegacySettingsSection(raw?: string | null): SettingsSectionId {
  if (!raw) return "ai";
  if (raw === "security" || raw === "mcp" || raw === "tokens" || raw === "developer") {
    return "developer";
  }
  if (raw === "members" || raw === "users") return "members";
  if (raw === "sandboxes" || raw === "packs" || raw === "ops" || raw === "audit") {
    return "ops";
  }
  if (raw === "notifications") return "notifications";
  if (VALID_SETTINGS_SECTIONS.has(raw as SettingsSectionId)) {
    return raw as SettingsSectionId;
  }
  return "ai";
}

export function parseAppLocation(
  pathname: string,
  search: string = ""
): ParsedAppRoute {
  const cleanPath = (pathname || "/").replace(/\/+$/, "") || "/";
  const segments = cleanPath.split("/").filter(Boolean);
  const params = new URLSearchParams(search);

  const rawTab = params.get("tab") as StudioTabId | null;
  const studioTab: StudioTabId =
    rawTab && VALID_STUDIO_TABS.has(rawTab) ? rawTab : "diff";
  const rawLens = params.get("lens") as StudioLensId | null;
  const studioLens: StudioLensId =
    rawLens === "checks" || rawTab === "conflicts" || rawTab === "timeline"
      ? "checks"
      : "code";

  const rawQueue = params.get("queue") as InboxQueueId | null;
  const inboxQueue: InboxQueueId =
    rawQueue && VALID_INBOX_QUEUES.has(rawQueue) ? rawQueue : "all";
  const repoParam = params.get("repo") || null;

  const base: ParsedAppRoute = {
    view: "inbox",
    inboxQueue,
    prId: null,
    studioLens,
    studioTab,
    repoId: repoParam,
    repoTab: "prs",
    settingsSection: "ai",
  };

  // Backwards compatibility for legacy `/?pr=<id>` notification links
  const legacyPr = params.get("pr");
  if ((cleanPath === "/" || cleanPath === "/prs" || cleanPath === "/inbox") && legacyPr) {
    return {
      ...base,
      view: "studio",
      prId: legacyPr,
    };
  }

  if (segments[0] === "prs" && segments[1]) {
    return {
      ...base,
      view: "studio",
      prId: decodeURIComponent(segments[1]),
    };
  }

  if (segments[0] === "patrol") {
    return {
      ...base,
      view: "inbox",
      inboxQueue: "patrol",
    };
  }

  if (segments[0] === "analytics" || segments[0] === "insights") {
    return {
      ...base,
      view: "insights",
    };
  }

  if (segments[0] === "repos" || segments[0] === "repositories") {
    const rid = segments[1] ? decodeURIComponent(segments[1]) : repoParam;
    const rawRepoTab = (segments[2] || params.get("rtab")) as RepoWorkspaceTabId | null;
    const repoTab: RepoWorkspaceTabId =
      rawRepoTab && VALID_REPO_TABS.has(rawRepoTab) ? rawRepoTab : "prs";
    return {
      ...base,
      view: "repositories",
      repoId: rid,
      repoTab,
    };
  }

  if (segments[0] === "rules") {
    return {
      ...base,
      view: "repositories",
      repoId: repoParam,
      repoTab: "rules",
    };
  }

  if (segments[0] === "members" || segments[0] === "users") {
    return {
      ...base,
      view: "settings",
      settingsSection: "members",
    };
  }

  if (segments[0] === "settings") {
    if (segments[1] === "repos") {
      return {
        ...base,
        view: "repositories",
        repoId: null,
        repoTab: "prs",
      };
    }
    return {
      ...base,
      view: "settings",
      settingsSection: mapLegacySettingsSection(segments[1]),
    };
  }

  return base;
}

export function buildAppUrl(route: {
  view: WorkspaceViewId;
  inboxQueue?: InboxQueueId;
  prId?: string | null;
  studioLens?: StudioLensId;
  studioTab?: StudioTabId;
  repoId?: string | null;
  repoTab?: RepoWorkspaceTabId;
  settingsSection?: SettingsSectionId;
}): string {
  switch (route.view) {
    case "studio": {
      if (!route.prId) return "/inbox";
      const base = `/prs/${encodeURIComponent(route.prId)}`;
      if (route.studioLens === "checks") {
        const sub = route.studioTab === "timeline" ? "timeline" : "conflicts";
        return `${base}?lens=checks&tab=${sub}`;
      }
      return base;
    }
    case "repositories": {
      if (route.repoId) {
        const base = `/repos/${encodeURIComponent(route.repoId)}`;
        return route.repoTab && route.repoTab !== "prs"
          ? `${base}/${route.repoTab}`
          : base;
      }
      return "/repos";
    }
    case "insights":
      return "/insights";
    case "settings":
      return route.settingsSection && route.settingsSection !== "ai"
        ? `/settings/${route.settingsSection}`
        : "/settings/ai";
    case "inbox":
    default:
      return route.inboxQueue && route.inboxQueue !== "all"
        ? `/inbox?queue=${encodeURIComponent(route.inboxQueue)}`
        : "/inbox";
  }
}
