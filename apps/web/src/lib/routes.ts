export type WorkspaceViewId =
  | "prs"
  | "studio"
  | "patrol"
  | "analytics"
  | "rules"
  | "users"
  | "settings";

export type StudioTabId = "overview" | "diff" | "timeline" | "conflicts";

export type SettingsSectionId =
  | "ai"
  | "repos"
  | "notifications"
  | "sandboxes"
  | "packs";

export interface ParsedAppRoute {
  view: WorkspaceViewId;
  prId: string | null;
  studioTab: StudioTabId;
  settingsSection: SettingsSectionId;
  repoId: string | null;
}

const VALID_STUDIO_TABS = new Set<StudioTabId>([
  "overview",
  "diff",
  "timeline",
  "conflicts",
]);

const VALID_SETTINGS_SECTIONS = new Set<SettingsSectionId>([
  "ai",
  "repos",
  "notifications",
  "sandboxes",
  "packs",
]);

export function parseAppLocation(
  pathname: string,
  search: string = ""
): ParsedAppRoute {
  const cleanPath = (pathname || "/").replace(/\/+$/, "") || "/";
  const segments = cleanPath.split("/").filter(Boolean);
  const params = new URLSearchParams(search);

  const rawTab = params.get("tab") as StudioTabId | null;
  const studioTab: StudioTabId =
    rawTab && VALID_STUDIO_TABS.has(rawTab) ? rawTab : "overview";
  const repoParam = params.get("repo") || null;

  // Backwards compatibility for legacy `/?pr=<id>` notification links
  const legacyPr = params.get("pr");
  if ((cleanPath === "/" || cleanPath === "/prs") && legacyPr) {
    return {
      view: "studio",
      prId: legacyPr,
      studioTab,
      settingsSection: "ai",
      repoId: repoParam,
    };
  }

  if (segments[0] === "prs" && segments[1]) {
    return {
      view: "studio",
      prId: decodeURIComponent(segments[1]),
      studioTab,
      settingsSection: "ai",
      repoId: repoParam,
    };
  }

  if (segments[0] === "patrol") {
    return {
      view: "patrol",
      prId: null,
      studioTab: "overview",
      settingsSection: "ai",
      repoId: repoParam,
    };
  }

  if (segments[0] === "analytics") {
    return {
      view: "analytics",
      prId: null,
      studioTab: "overview",
      settingsSection: "ai",
      repoId: repoParam,
    };
  }

  if (segments[0] === "rules") {
    return {
      view: "rules",
      prId: null,
      studioTab: "overview",
      settingsSection: "ai",
      repoId: repoParam,
    };
  }

  if (segments[0] === "members" || segments[0] === "users") {
    return {
      view: "users",
      prId: null,
      studioTab: "overview",
      settingsSection: "ai",
      repoId: repoParam,
    };
  }

  if (segments[0] === "settings") {
    const rawSec = segments[1] as SettingsSectionId | undefined;
    const settingsSection: SettingsSectionId =
      rawSec && VALID_SETTINGS_SECTIONS.has(rawSec) ? rawSec : "ai";
    return {
      view: "settings",
      prId: null,
      studioTab: "overview",
      settingsSection,
      repoId: repoParam,
    };
  }

  return {
    view: "prs",
    prId: null,
    studioTab: "overview",
    settingsSection: "ai",
    repoId: repoParam,
  };
}

export function buildAppUrl(route: {
  view: WorkspaceViewId;
  prId?: string | null;
  studioTab?: StudioTabId;
  settingsSection?: SettingsSectionId;
  repoId?: string | null;
}): string {
  switch (route.view) {
    case "studio": {
      if (!route.prId) return "/prs";
      const base = `/prs/${encodeURIComponent(route.prId)}`;
      const tab = route.studioTab && route.studioTab !== "overview" ? route.studioTab : null;
      return tab ? `${base}?tab=${encodeURIComponent(tab)}` : base;
    }
    case "patrol":
      return "/patrol";
    case "analytics":
      return "/analytics";
    case "rules":
      return route.repoId
        ? `/rules?repo=${encodeURIComponent(route.repoId)}`
        : "/rules";
    case "users":
      return "/members";
    case "settings":
      return `/settings/${route.settingsSection || "ai"}`;
    case "prs":
    default:
      return "/prs";
  }
}
