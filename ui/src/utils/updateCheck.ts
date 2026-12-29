// SPDX-License-Identifier: GPL-3.0-or-later

import { endSentence, formatList, pageLanguage, t, tCountPlain, type TextName } from "../i18n/index.ts";
import type {
  GameTracking,
  RefreshInfoPrevious,
  TrackingRole,
  TrackingRolePolicy,
  TrackingRoleResult,
} from "../services/api";
import { formatRelativeAge } from "./storage.ts";
import { dayTimeText } from "./dateText.ts";
import { siteLabel } from "./gameSources.ts";

// Shared rules for reading the bulk update-check status in the Updates view and
// the global poll in App.vue. The backend reports `outcome` as a free string;
// only these values are meaningful to the UI.
export type UpdateCheckOutcome = "idle" | "running" | "completed" | "cancelled" | "failed";

export interface UpdateCheckStatusLike {
  running: boolean;
  checked: number;
  outcome?: string | null;
}

// A check can be started by an automatic check or an external import while the
// Updates view is already open. Its local poll only starts when the view sees a
// running status on mount, so adopt one found by a later refresh.
export const shouldAdoptBackgroundCheck = (
  currentRunning: boolean,
  fetched: UpdateCheckStatusLike,
): boolean =>
  !currentRunning &&
  (fetched.running ||
    (fetched.checked > 0 && !!fetched.outcome && fetched.outcome !== "idle"));

// App.vue polls every five seconds. A short check can start and finish between
// two polls, so waiting to observe `running` before scanning the Downloads
// folder skipped the post-check offer. A finished status with results is enough;
// scanDownloadOffers() still enforces the once-per-minute limit.
export const shouldScanDownloadsAfterCheck = (
  status: UpdateCheckStatusLike,
  wasRunning: boolean,
  progressChanged: boolean,
): boolean =>
  !status.running &&
  status.checked > 0 &&
  !!status.outcome &&
  status.outcome !== "idle" &&
  (wasRunning || progressChanged);

export interface UpdateProgressStatusLike {
  running: boolean;
  checked: number;
  total: number;
  results: readonly unknown[];
}

export interface LibraryPollProgress {
  signature: string;
  changed: boolean;
  refresh: boolean;
}

// On the first poll after start, record the progress signature and refresh the
// Library only if an update check is running or already has results (it could
// have started or finished after the initial game list read). Later polls
// refresh whenever the signature changes.
export const libraryRefreshAfterPoll = (
  previous: string,
  status: UpdateProgressStatusLike,
  firstPoll: boolean,
): LibraryPollProgress => {
  const signature = JSON.stringify([status.running, status.checked, status.total, status.results]);
  const changed = signature !== previous;
  const refresh = firstPoll ? Boolean(status.running || status.results.length > 0) : changed;
  return { signature, changed, refresh };
};

export interface InfoRefreshStatusLike extends UpdateCheckStatusLike {
  refresh_info?: boolean | undefined;
  results: { id: number; info_changed?: boolean | undefined; previous?: RefreshInfoPrevious | undefined }[];
}

// Games whose F95 info (cover, rating or tags) a finished "Refresh F95 info"
// run changed, with the old values of the changed fields. Cancelled runs count
// too: the changes already made stay, so the user can still undo them.
export const changedInfoOfFinishedRefresh = (
  status: InfoRefreshStatusLike,
): { id: number; previous: RefreshInfoPrevious }[] =>
  status.refresh_info && !status.running && status.outcome && status.outcome !== "idle"
    ? status.results
        .filter((result) => result.info_changed)
        .map((result) => ({ id: result.id, previous: result.previous ?? {} }))
    : [];

// What the Updates page shows when it has no update rows. "not-checked" is the
// first-run state (no check ever finished, none running, no results): it
// explains what a check does instead of claiming there are no updates. The
// green "up-to-date" mark needs a real check: a recorded full pass or a check
// that completed in this session, with no failed games in the current results.
export type UpdatesEmptyState = "not-checked" | "checking" | "up-to-date" | "none-found";

export interface UpdatesEmptyStateInput {
  running: boolean;
  outcome?: string | null | undefined;
  lastCheck?: string | null | undefined;
  resultCount: number;
  errorCount: number;
}

export const updatesEmptyState = ({
  running,
  outcome,
  lastCheck,
  resultCount,
  errorCount,
}: UpdatesEmptyStateInput): UpdatesEmptyState => {
  if (running) return "checking";
  const recorded = !!lastCheck?.trim();
  const finishedHere = !!outcome && outcome !== "idle" && outcome !== "running";
  if (!recorded && !finishedHere && resultCount === 0) return "not-checked";
  if ((recorded || outcome === "completed") && errorCount === 0) return "up-to-date";
  return "none-found";
};

// Failed checks carry the backend's message, which is in the language in use, and
// mostly a code. core/check_errors.py reads the English message and adds what this
// page needs. Show plain words that say what to do. `detail` keeps technical text (an
// HTTP status, a network error, an exception) visible for bug reports; the view also
// puts the raw text in a title.
export interface UpdateCheckErrorInput {
  error?: string | null | undefined;
  error_code?: string | null | undefined;
  http_status?: number | null | undefined;
  retry_after?: number | null | undefined;
  error_reason?: string | null | undefined;
  browser_fallback?: string | null | undefined;
  site?: string | null | undefined;
  source_state?: string | null | undefined;
}

export interface UpdateCheckErrorText {
  message: string;
  detail: string;
}

/** The backend's reason as a sentence. A translated one is one already. */
const sentence = (text: string): string => {
  const trimmed = text.trim();
  if (!trimmed || pageLanguage() !== "en") return trimmed;
  return endSentence(trimmed[0]!.toUpperCase() + trimmed.slice(1));
};

const NO_ANSWER_CODES = [
  "ryuugames_unreachable", "vndb_unreachable", "vndb_error", "steam_error", "scraper_error", "unreachable", "network_error",
];

export const updateCheckErrorText = ({
  error,
  error_code,
  http_status,
  retry_after,
  error_reason,
  browser_fallback,
  site,
}: UpdateCheckErrorInput): UpdateCheckErrorText => {
  const raw = (error ?? "").trim();
  const code = (error_code ?? "").trim();
  const siteKey = (site ?? "").trim().toLowerCase();
  const status = http_status ?? 0;
  const plain = (message: string): UpdateCheckErrorText => ({ message, detail: "" });
  const technical = (message: string): UpdateCheckErrorText => ({ message, detail: raw });

  if (!raw && !code) return plain(t("updates.check.check_failed_wlib_got_no"));
  // LewdCorner messages are already plain and say what to do.
  if (siteKey === "lc" || code.startsWith("lc_")) {
    return plain(sentence(raw) || t("updates.check.lewdcorner_check_failed_try_again"));
  }

  // Non-F95, non-LC providers (Ryuugames, VNDB, Steam, etc.) use provider-neutral
  // wording that names the provider and never mentions F95Zone.
  if (siteKey && siteKey !== "f95") {
    const name = siteLabel(siteKey);
    const kept = (message: string): string =>
      siteKey === "vndb" || siteKey === "steam" ? `${message} ${t("updates.check.kept_details")}` : message;
    if (code === "rate_limited" || status === 429) {
      const message = kept(t("updates.check.site_limited", { site: name }));
      return status ? technical(message) : plain(message);
    }
    if (code === "blocked" || status === 403) {
      const message = kept(t("updates.check.site_refused", { site: name }));
      return status ? technical(message) : plain(message);
    }
    if (code === "server_error" || status >= 500) {
      const message = kept(t("updates.check.site_server_problem", { site: name }));
      return status ? technical(message) : plain(message);
    }
    if (code === "navigation_timeout" || code === "timeout") {
      return plain(kept(t("updates.check.site_too_slow", { site: name })));
    }
    if (NO_ANSWER_CODES.includes(code)) {
      const message = kept(t("updates.check.site_no_answer", { site: name }));
      return code === "network_error" ? technical(message) : plain(message);
    }
    return plain(sentence(raw) || kept(t("updates.check.site_failed", { site: name })));
  }

  if (code === "rate_limited" || status === 429) {
    const message = retry_after
      ? tCountPlain("updates.check.f95_limited_wait", retry_after)
      : t("updates.check.f95_limited");
    return status ? technical(message) : plain(message);
  }
  if (code === "blocked") {
    const intro = t("updates.check.browser_check");
    if (browser_fallback === "unavailable") return plain(`${intro} ${t("updates.check.open_a_browser")}`);
    if (browser_fallback === "failed") return plain(`${intro} ${t("updates.check.complete_the_check")}`);
    return plain(`${intro} ${t("updates.check.try_again_later")}`);
  }
  if (code === "login_required") {
    const intro = t("updates.check.needs_login");
    if (browser_fallback === "unavailable") return plain(`${intro} ${t("updates.check.open_the_browser")}`);
    if (browser_fallback === "failed") return plain(`${intro} ${t("updates.check.extension_could_not_open")}`);
    return plain(`${intro} ${t("updates.check.extension_login")}`);
  }
  if (code === "not_found" || status === 404) return plain(t("updates.check.f95zone_thread_not_found"));
  if (status === 403) return technical(t("updates.check.f95_refused"));
  if (code === "navigation_timeout") return plain(t("updates.check.f95zone_did_not_answer"));
  if (code === "server_error" || status >= 500) return technical(t("updates.check.f95zone_has_a_server_problem"));
  switch (code) {
    case "extract_failed": return plain(t("updates.check.wlib_could_not_find"));
    case "db_write_failed": return technical(t("updates.check.wlib_could_not_save"));
    case "unexpected_reply": return plain(t("updates.check.f95zone_sent_an_answer"));
    case "network_error": return technical(t("updates.check.wlib_could_not_connect"));
    case "check_interrupted": return plain(t("updates.check.update_check_stopped_before"));
    case "run_failed": return { message: t("updates.check.update_check_error_text.message"), detail: error_reason ?? "" };
    case "some_failed": return plain(t("updates.check.some_games_could"));
    case "batch_no_answer": return plain(t("updates.check.f95zone_did_not_answer_the_check"));
  }
  if (status) return technical(t("updates.check.f95_error"));
  return plain(sentence(raw));
};

// The one statement the status card shows after a check, and the start of
// what the announcer says, so both agree. The backend reports "failed" also
// when every game was read but some checks failed; that is a finished check
// with failed checks, not a failed check.
export type UpdateCheckTone = "success" | "warning" | "danger" | "neutral";

export interface UpdateCheckSummaryInput extends UpdateCheckErrorInput {
  outcome?: string | null | undefined;
  total: number;
  checked: number;
  errors: number;
}

export interface UpdateCheckSummary {
  tone: UpdateCheckTone;
  text: string;
  // Plain reason of a failed check, with the raw backend text for a title.
  reason: UpdateCheckErrorText | null;
  rawError: string;
}

export const updateCheckSummary = ({
  outcome,
  total,
  checked,
  errors,
  ...failure
}: UpdateCheckSummaryInput): UpdateCheckSummary | null => {
  if (!outcome || outcome === "idle" || outcome === "running") return null;
  const none = { reason: null, rawError: "" };
  if (outcome === "cancelled") return { tone: "neutral", text: tCountPlain("updates.summary.stopped", total, { checked }), ...none };
  const ranThrough = total > 0 && checked >= total;
  const finished = tCountPlain("updates.summary.finished", total, { checked });
  if (outcome === "completed" && !errors) return { tone: "success", text: finished, ...none };
  if (ranThrough && errors > 0) return { tone: "warning", text: `${finished} ${tCountPlain("updates.summary.checks_failed", errors)}`, ...none };
  const rawError = (failure.error ?? "").trim();
  return {
    tone: "danger",
    text: tCountPlain("updates.summary.failed", total, { checked }),
    reason: rawError ? updateCheckErrorText(failure) : null,
    rawError,
  };
};

// What the Updates page's screen reader announcer says when a check starts or
// ends. The per-game "Checking: X" line changes every few seconds and is not
// announced; only these transitions are. Empty when nothing changed. The end
// message is the status card's statement plus the number of updates found.
export interface UpdateCheckAnnouncementInput {
  running: boolean;
  total: number;
  checked: number;
  outcome?: string | null | undefined;
  error?: string | null | undefined;
  updates: number;
  errors: number;
}

export const updateCheckAnnouncement = (
  wasRunning: boolean,
  next: UpdateCheckAnnouncementInput,
): string => {
  if (!wasRunning && next.running) {
    if (next.checked > 0) return tCountPlain("updates.summary.running", next.total, { checked: next.checked });
    return tCountPlain("updates.summary.started", next.total);
  }
  if (!wasRunning || next.running) return "";
  const summary = updateCheckSummary({ ...next, outcome: next.outcome || "completed" });
  if (!summary) return "";
  if (summary.tone === "danger") return summary.reason ? `${summary.text} ${summary.reason.message}` : summary.text;
  if (summary.tone === "neutral") return summary.text;
  return `${summary.text} ${tCountPlain("updates.summary.updates_found", next.updates)}`;
};

// The header's "Last check" value: a relative time ("3 days ago") with the
// full local date and time for a title. Unreadable values show as they are.
export interface LastCheckText {
  text: string;
  full: string;
}

export const lastCheckText = (value: string | null | undefined, nowMs = Date.now()): LastCheckText => {
  const raw = (value ?? "").trim();
  if (!raw) return { text: t("updates.last_check_never"), full: "" };
  const date = new Date(raw);
  const time = date.getTime();
  if (!Number.isFinite(time)) return { text: raw, full: "" };
  return { text: formatRelativeAge(time / 1000, nowMs), full: dayTimeText(raw) };
};

// The header's automatic check setting, in words.
export const autoCheckText = (frequency: string | null | undefined): string => {
  if (frequency === "off") return t("updates.check.automatic_check_off");
  if (frequency === "monthly") return t("updates.check.automatic_check_every_month");
  if (frequency === "daily") return t("updates.check.automatic_check_every_day");
  if (frequency === "start") return t("updates.check.automatic_check_every_start");
  if (frequency === "catalog") return t("updates.check.automatic_check_catalog_only");
  return t("updates.check.automatic_check_every_week");
};

/** What the automatic check does while wLib stays open, for the Update settings dialog. */
export const autoCheckHint = (frequency: string | null | undefined): string => {
  if (frequency === "off") return t("updates.check.wlib_checks_only");
  if (frequency === "start") return t("updates.check.wlib_that_stays_open_checks");
  if (frequency === "catalog") {
    return t("updates.check.wlib_finds_updates");
  }
  return t("updates.check.wlib_also_checks_while");
};

/**
 * "Catalog only" can be chosen while the game catalog is on. A choice that came
 * from another computer stays, so it is no dead end for the keyboard.
 */
export const catalogOnlyDisabled = (frequency: string, catalogEnabled: boolean): boolean =>
  !catalogEnabled && frequency !== "catalog";

/** Why "Catalog only" is not available or finds nothing here; "" while the catalog is on. */
export const catalogOnlyNote = (frequency: string, catalogEnabled: boolean): string => {
  if (catalogEnabled) return "";
  return frequency === "catalog"
    ? t("updates.check.game_catalog_is_off")
    : t("updates.check.catalog_only_needs_the_game");
};

// ---------------------------------------------------------------------------
// Version and status tracking (configure-independent-game-tracking)
// ---------------------------------------------------------------------------

export const TRACKING_ROLES: readonly TrackingRole[] = ["version", "status"];

export const TRACKING_ROLE_NAMES = { version: "common.version.name", status: "updates.tracking.development_status" } satisfies Record<TrackingRole, TextName>;
export const TRACKING_ROLE_LABELS: Record<TrackingRole, string> = {
  version: t(TRACKING_ROLE_NAMES.version),
  status: t("updates.tracking.development_status"),
};

/** The providers of each role, in built-in order (`core/tracking_policy.py`). */
export const TRACKING_PROVIDERS: Record<TrackingRole, readonly string[]> = {
  version: ["f95", "lc", "ryuugames"],
  status: ["f95", "lc", "vndb"],
};

const TRACKING_SOURCE_NAMES: Record<string, string> = {
  f95: "F95Zone",
  lc: "LewdCorner",
  ryuugames: "Ryuugames",
  vndb: "VNDB",
  both: formatList(["F95Zone", "LewdCorner"]),
};

export const trackingSourceName = (site: string): string => TRACKING_SOURCE_NAMES[site] ?? site;

const STATUS_VALUE_LABELS: Record<string, string> = {
  "": t("updates.check.in_development"),
  completed: t("updates.check.completed"),
  onhold: t("updates.check.on_hold"),
  abandoned: t("updates.check.abandoned"),
};

export const trackingStatusLabel = (value: string): string => STATUS_VALUE_LABELS[value] ?? value;

const sameSources = (a: readonly string[], b: readonly string[]): boolean =>
  a.length === b.length && a.every((site, index) => site === b[index]);

/** One line for a policy: "Automatic", "Prefer LewdCorner, then F95Zone", "Only VNDB", … */
export const trackingPolicySummary = (policy: TrackingRolePolicy | null | undefined, role: TrackingRole = "version"): string => {
  if (!policy || policy.mode === "automatic" || !policy.sources.length) return t("updates.check.automatic");
  const names = policy.sources.map(trackingSourceName);
  if (policy.mode === "multiple") return role === "status"
    ? t("updates.tracking.compare_statuses", { sites: names.join(t("common.list_separator")) })
    : t("updates.tracking.highest_version", { sites: names.join(t("common.list_separator")) });
  if (names.length === 1) return t("updates.tracking.only", { site: names[0] });
  return t("updates.tracking.prefer", { site: names[0], others: names.slice(1).join(t("common.list_separator")) });
};

export interface TrackingOption {
  value: string;
  label: string;
  /** null inherits the library setting (game details only). */
  policy: TrackingRolePolicy | null;
}

/**
 * The choices of one role's select. Each provider can be preferred (the
 * others follow as fallbacks, in built-in order) or used alone; the version
 * can also follow the highest version of every source. A stored policy that
 * matches no preset (a custom order from sync) is offered as itself.
 */
export const trackingOptions = (
  role: TrackingRole,
  current: TrackingRolePolicy | null | undefined,
  inherited?: TrackingRolePolicy | null | undefined,
): TrackingOption[] => {
  const providers = TRACKING_PROVIDERS[role];
  const options: TrackingOption[] = [];
  if (inherited !== undefined) {
    options.push({ value: "inherit", label: t("updates.tracking.library_setting", { choice: trackingPolicySummary(inherited, role) }), policy: null });
  }
  options.push({ value: "automatic", label: t("updates.check.automatic"), policy: { mode: "automatic", sources: [] } });
  for (const site of providers) {
    const others = providers.filter((other) => other !== site);
    options.push({
      value: `prefer:${site}`,
      label: t("updates.tracking.prefer_then_others", { site: trackingSourceName(site) }),
      policy: { mode: "preferred", sources: [site, ...others] },
    });
  }
  for (const site of providers) {
    options.push({
      value: `only:${site}`,
      label: t("updates.tracking.only", { site: trackingSourceName(site) }),
      policy: { mode: "preferred", sources: [site] },
    });
  }
  options.push({
    value: "multiple",
    label: role === "version" ? t("updates.check.highest_version_of_all_sources") : t("updates.check.compare_all_statuses_in_source"),
    policy: { mode: "multiple", sources: [...providers] },
  });
  if (current && !options.some((option) => option.value === trackingOptionValue(role, current, inherited))) {
    options.push({ value: "custom", label: t("updates.tracking.custom", { choice: trackingPolicySummary(current, role) }), policy: current });
  }
  return options;
};

/** The select value of a stored policy (`inherit` when the game has none). */
export const trackingOptionValue = (
  role: TrackingRole,
  policy: TrackingRolePolicy | null | undefined,
  inherited?: TrackingRolePolicy | null | undefined,
): string => {
  if (!policy) return inherited !== undefined ? "inherit" : "automatic";
  if (policy.mode === "automatic" || !policy.sources.length) return "automatic";
  const providers = TRACKING_PROVIDERS[role];
  const [first] = policy.sources;
  if (policy.mode === "multiple") return sameSources(policy.sources, providers) ? "multiple" : "custom";
  if (first !== undefined && policy.sources.length === 1) return `only:${first}`;
  if (first !== undefined && sameSources(policy.sources, [first, ...providers.filter((site) => site !== first)])) {
    return `prefer:${first}`;
  }
  return "custom";
};

/** Where a game's choice comes from: "This game: …" or "Library setting: …". */
export const trackingChoiceText = (
  gamePolicy: TrackingRolePolicy | null | undefined,
  globalPolicy: TrackingRolePolicy | null | undefined,
  role: TrackingRole = "version",
): string =>
  gamePolicy
    ? t("updates.tracking.from_this_game", { choice: trackingPolicySummary(gamePolicy, role) })
    : t("updates.tracking.from_library", { choice: trackingPolicySummary(globalPolicy, role) });

/** Which source supplied an explicit result, with fallback and stale marks; "" when automatic. */
export const trackingAttribution = (result: TrackingRoleResult | undefined): string => {
  if (!result || result.mode === "automatic") return "";
  if (!result.site) return t("updates.check.no_chosen_source_has_reported");
  const name = trackingSourceName(result.site);
  if (result.stale) return t("updates.tracking.stale", { site: name });
  if (result.fallback) return t("updates.tracking.fallback", { site: name });
  return t("updates.tracking.from", { site: name });
};

/** The other sources that disagree with the result (no order between them); "" when none. */
export const trackingConflictText = (role: TrackingRole, result: TrackingRoleResult | undefined): string => {
  if (!result || result.mode === "automatic" || !result.conflicts.length) return "";
  const parts = result.conflicts.map((item) =>
    `${trackingSourceName(item.site)} ${role === "status" ? trackingStatusLabel(item.value) : item.value}`,
  );
  return t("updates.tracking.also_reported", { others: parts.join(t("common.list_separator")) });
};

/**
 * The note under an Updates row, only when it adds to the row's site label: a
 * fallback or stale source, or other editions; "" otherwise and for automatic games.
 */
export const updateTrackingNote = (game: { tracking?: GameTracking | undefined }): string => {
  const version = game.tracking?.version;
  const conflicts = trackingConflictText("version", version);
  if (!version || (!version.fallback && !version.stale && !conflicts)) return "";
  const from = trackingAttribution(version);
  return from && conflicts ? t("updates.tracking.note", { source: from, others: conflicts }) : from || conflicts;
};
