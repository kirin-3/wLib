// SPDX-License-Identifier: GPL-3.0-or-later
// Which actions the Discover game preview offers, and when a game that
// Discover added only for a download is removed again.
import { formatFixed, formatNumber, t, tCountPlain } from "../i18n/index.ts";
import type { DiscoverGameDetails, GameRecord } from "../services/api";
import { hasAvailableUpdate, updatesMuted, isInstalled } from "./libraryGames.ts";
import { compareVersions, normalizeVersion, sameVersion } from "./versionOrder.ts";

/** The words for a game's library state on Discover cards and previews. */
export const DISCOVER_LIBRARY_LABELS: Record<string, string> = {
  installed: t("discover.library.in_library"),
  in_library: t("discover.library.in_library"),
  wishlisted: t("discover.library.wishlisted"),
};

/** python-text: the backend's reason for a disabled Download, in plain words. */
const DOWNLOAD_REASONS: Record<string, string> = {
  "Needs LC Plus": // i18n-ignore: the reason of core/api_mixins/discover.py
    t("discover.download.needs_lc_plus"),
};

/** The library row fields that say which version is installed and which is newer. */
export type DiscoverLibraryRecord = Pick<GameRecord, "exe_path" | "version" | "latest_version" | "skipped_version" | "play_status" | "update_checks_off">;

/**
 * An installed game's version state in Discover.
 * - `update`: a newer version is known (the Library's update check, or a newer
 *   catalog version). `installed` and `latest` are the two ends of "1.0 → 2.0".
 * - `current`: the installed version is the newest one known.
 * - `unknown`: wLib cannot tell (no installed version, versions it cannot order,
 *   or a newer version the user skipped or the game is archived).
 */
export interface DiscoverUpdate {
  state: "update" | "current" | "unknown";
  /** The installed version; "" when the library row has none. */
  installed: string;
  /** The newer version; "" unless `state` is `update`. */
  latest: string;
}

/**
 * Compare an installed game with the newest version known. The Library's own
 * update state wins (same rule as the Library: skipped versions and archived
 * games show no update). The catalog version counts only when it is clearly
 * newer, so a different spelling of the same version is not an update.
 */
export const discoverUpdate = (record: DiscoverLibraryRecord | undefined, catalogVersion: string): DiscoverUpdate => {
  if (!record || !isInstalled(record)) return { state: "unknown", installed: "", latest: "" };
  const installed = (record.version ?? "").trim();
  const libraryLatest = (record.latest_version ?? "").trim();
  const catalog = catalogVersion.trim();
  if (hasAvailableUpdate(record) && libraryLatest) return { state: "update", installed, latest: libraryLatest };
  if (!installed) return { state: "unknown", installed, latest: "" };
  const skipped = normalizeVersion(record.skipped_version);
  if (catalog && !updatesMuted(record) && normalizeVersion(catalog) !== skipped && compareVersions(catalog, installed) === 1)
    return { state: "update", installed, latest: catalog };
  // Up to date only when every known newest version is the installed one or older.
  const known = [libraryLatest, catalog].filter(Boolean);
  const notNewer = (version: string) => sameVersion(version, installed) || compareVersions(version, installed) === -1;
  if (known.length && known.every(notNewer)) return { state: "current", installed, latest: "" };
  return { state: "unknown", installed, latest: "" };
};

/**
 * The library row the build picker opens with. When Discover found a newer
 * catalog version, it becomes the picker's target, so the picker says
 * "Download update" too and looks for that version.
 */
export const pickerRecord = <T extends Pick<GameRecord, "latest_version">>(record: T, update: DiscoverUpdate | null | undefined): T =>
  update?.state === "update" && update.latest && update.latest !== (record.latest_version ?? "").trim()
    ? { ...record, latest_version: update.latest }
    : record;

export interface DiscoverActions {
  /** "Add to wishlist": the game is not in the library yet. */
  wishlist: boolean;
  /**
   * Shown for a game with an F95 thread or an allowed LC thread. `label` uses
   * the download window's own title; `note` tells what Download also does;
   * `reason` says why it is disabled. `kind` sets the button style: `first`
   * (a game to get) and `update` (a newer version, the fixed update green) are
   * filled; `again` (an installed game with no known update) is secondary.
   */
  download: { shown: boolean; enabled: boolean; kind: "first" | "update" | "again"; label: string; note: string; reason: string };
  /** An installed game's version state; null for a game that is not installed. */
  update: DiscoverUpdate | null;
  /** "Open in library": the game is in the library (installed or wishlist). */
  openInLibrary: boolean;
  /** "Installed", "Wishlist" or "". */
  libraryLabel: string;
}

/**
 * `record` is the game's row in the library list (by `library.game_id`); it
 * gives the installed version and the Library's update state.
 */
export const discoverActions = (
  game: Pick<DiscoverGameDetails, "library" | "download"> & { version?: string },
  record?: DiscoverLibraryRecord,
): DiscoverActions => {
  const state = game.library?.state;
  const { available } = game.download;
  const shown = available || !!game.download.reason;
  const gameInstalled = record ? isInstalled(record) : state === "installed";
  const update = gameInstalled ? discoverUpdate(record, game.version ?? "") : null;
  // An installed game gets "Download update" only when a newer version is
  // known; else "Download again" (another build, or a fresh copy). Any other
  // game gets its first build.
  const kind = !update ? "first" : update.state === "update" ? "update" : "again";
  return {
    wishlist: !game.library,
    update,
    download: {
      shown,
      enabled: available,
      kind,
      label: kind === "first" ? t("discover.download.game") : kind === "update" ? t("discover.download.update") : t("discover.download.again"),
      // A new game is added on Download and removed again when no download starts.
      note: available && !game.library ? t("discover.download.adds_the_game") : "",
      reason: available ? "" : (DOWNLOAD_REASONS[game.download.reason] ?? game.download.reason),
    },
    openInLibrary: !!game.library,
    libraryLabel: (state && DISCOVER_LIBRARY_LABELS[state]) ?? "",
  };
};

/**
 * Where focus goes once Add to wishlist succeeds and its button goes away:
 * the next action in the header (Download, else Open in library), else the
 * dialog itself.
 */
export const discoverFocusAfterWishlist = (
  actions: Pick<DiscoverActions, "download" | "openInLibrary"> | null,
): "download" | "openInLibrary" | "dialog" =>
  actions?.download.shown ? "download" : actions?.openInLibrary ? "openInLibrary" : "dialog";

/** The message for a game the preview could not load: what failed, and why when known. */
export const discoverLoadError = (result: { error?: string; error_code?: string }): { title: string; detail: string } => {
  const error = (result.error ?? "").trim().replace(/\.$/, "");
  switch (result.error_code) {
    case "unknown_game":
      return { title: t("discover.load_error.unknown_game.title"), detail: t("discover.load_error.unknown_game.detail") };
    case "not_ready":
      return { title: t("discover.load_error.not_ready.title"), detail: t("discover.load_error.not_ready.detail") };
    case "catalog_off":
      return { title: t("discover.load_error.catalog_off.title"), detail: t("discover.load_error.catalog_off.detail") };
  }
  const title = t("discover.load_error.other.title");
  // python-text: core/api_mixins/discover.py says no more than "Could not read the catalog".
  if (!error || error === "Could not read the catalog") // i18n-ignore: the text of the backend
    return { title, detail: t("discover.load_error.other.detail") };
  return { title, detail: t("discover.load_error.other.reason", { error }) };
};

/**
 * The game to discard when the build picker closes: the game this Download
 * action added (`pending`), once the picker that was open for it is closed.
 * The backend still refuses a game with a queued download.
 */
export const discardAfterPickerClose = (
  pending: number | null,
  previous: { id: number } | null,
  next: { id: number } | null,
): number | null => (pending !== null && previous?.id === pending && next?.id !== pending ? pending : null);

/**
 * The words beside the F95 rating: where it is from and what changed it,
 * short enough for one line in a 390px window.
 */
export const discoverRatingNote = (game: Pick<DiscoverGameDetails, "wrating" | "rating" | "rating_count">): string => {
  if (game.wrating !== null && game.rating !== null && game.rating_count !== null) {
    const count = game.rating_count;
    return tCountPlain("discover.rating.note", count, { number: formatNumber(count, undefined, "en-US"), rating: formatFixed(game.rating, 1) });
  }
  return t("discover.rating.note_no_count");
};

/**
 * The title a Found on row shows: the site's own title only when it is not
 * the dialog's title (a Japanese DLsite title, for example); else "".
 */
export const discoverEntryTitle = (entryTitle: string, gameTitle: string): string => {
  const simple = (text: string) => text.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
  return entryTitle.trim() && simple(entryTitle) !== simple(gameTitle) ? entryTitle.trim() : "";
};

/** "2024-03-09" from Unix seconds; "" when unknown. */
export const discoverDate = (seconds: number): string =>
  seconds > 0 ? new Date(seconds * 1000).toISOString().slice(0, 10) : "";

export const DISCOVER_STATUS_LABELS: Record<string, string> = {
  ongoing: t("common.thread_state.ongoing"),
  completed: t("common.thread_state.completed"),
  onhold: t("common.thread_state.on_hold"),
  abandoned: t("common.thread_state.abandoned"),
};
