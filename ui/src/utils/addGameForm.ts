// SPDX-License-Identifier: GPL-3.0-or-later
// Checks and error routing for the Add game dialog.
import { formatList, t } from "../i18n/index.ts";
import type { BookmarkCandidate, GameOwnership, GameRecord, PersonalBookmark, StoreLink } from "../services/api";
import { normalizeLcThreadUrl } from "./lewdcorner.ts";
import type { ControllerHint } from "./controllerActions.ts";

const F95_HOSTS = ["f95zone.to", "www.f95zone.to"];
const F95_THREAD_PATH = /^\/threads\/(?:.+\.)?([0-9]+)(?:\/.*)?$/i;

export const F95_URL_ERROR = t("add.form.enter_an_f95zone_thread_url");
export const LC_URL_ERROR = t("add.form.enter_a_lewdcorner_thread_url");
export const ADD_GAME_FAILED = t("add.form.could_not_add_the_game");
export const DUPLICATE_GAME = t("add.form.this_game_is_already");

/** Thread IDs already read, by text; emptied when it gets this large. */
const threadIds = new Map<string, string>();
const THREAD_IDS_MAX = 5000;

/**
 * The thread ID of an F95Zone thread URL, as the backend reads it
 * (`core/f95zone.py` `is_thread_url`); "" for any other text.
 */
export function f95ThreadId(value: unknown): string {
  if (typeof value !== "string") return "";
  const text = value.trim();
  if (!text) return "";
  // Lists ask for each game again and again, and parsing a URL is slow.
  let id = threadIds.get(text);
  if (id === undefined) {
    id = parseF95ThreadId(text);
    if (threadIds.size >= THREAD_IDS_MAX) threadIds.clear();
    threadIds.set(text, id);
  }
  return id;
}

function parseF95ThreadId(text: string): string {
  const input = /^(www\.)?f95zone\.to\//i.test(text) ? `https://${text}` : text;
  try {
    const url = new URL(input);
    if (!["https:", "http:"].includes(url.protocol) || !F95_HOSTS.includes(url.hostname)) return "";
    const id = F95_THREAD_PATH.exec(url.pathname.replace(/\/+/g, "/"))?.[1] ?? "";
    return id.replace(/^0+(?=[0-9])/, "");
  } catch {
    return "";
  }
}

/**
 * The F95 field's error, or "". An LC thread URL pasted here moves to the LC
 * field on change, so it is no error while the LC field is empty.
 */
export function f95UrlError(f95Url: string, lcUrl: string): string {
  const text = f95Url.trim();
  if (!text || f95ThreadId(text)) return "";
  if (normalizeLcThreadUrl(text) && !lcUrl.trim()) return "";
  return F95_URL_ERROR;
}

/**
 * A key for the values the user can enter. The dialog compares it with the
 * key from when it opened (or took an extension import) to find unsaved input.
 */
export function addGameDraftKey(
  draft: Readonly<Record<string, string | readonly StoreLink[] | readonly PersonalBookmark[]>>,
): string {
  return JSON.stringify(
    Object.keys(draft).sort().map((key) => {
      const value = draft[key];
      if (typeof value === "string") return [key, value.trim()];
      return [
        key,
        (value ?? []).map((item) =>
          "source" in item ? `${item.source}:${item.id}` : `${item.label.trim()}|${item.url.trim()}`,
        ),
      ];
    }),
  );
}

export type AddGameErrorField = "title" | "exe" | "ownership" | "f95" | "lc" | "site" | "bookmarks" | "collections" | "form";

/** A failed add, shown at the field it belongs to ("form": the dialog footer). */
export interface AddGameError {
  field: AddGameErrorField;
  message: string;
  /** The game that already has this thread or link, for "Open the game". */
  gameId?: number | undefined;
  /** That game has the same thread and the form has an executable: it can become a part of it. */
  partOf?: { gameId: number; title: string } | undefined;
  /** The field value that failed; the error hides when the user changes it. */
  value?: string | undefined;
  /** Unknown host candidate offered for explicit bookmark confirmation. */
  bookmarkCandidate?: BookmarkCandidate | undefined;
  /** The ticked collection that no longer exists. */
  collection?: string | undefined;
}

export interface AddGameAttempt {
  title?: string | undefined;
  exe_path?: string | undefined;
  ownership?: string | undefined;
  f95_url?: string | undefined;
  lc_url?: string | undefined;
  links?: readonly (StoreLink | string)[] | undefined;
}

type LibraryGame = Pick<GameRecord, "id" | "f95_url" | "lc_url" | "links">;

/** The library game that already has the attempt's LC thread, F95 thread or store link. */
export function findExistingGame(
  games: readonly LibraryGame[],
  attempt: AddGameAttempt,
): { game: LibraryGame; field: "f95" | "lc" | "form" } | null {
  const lc = normalizeLcThreadUrl(attempt.lc_url);
  const lcGame = lc ? games.find((game) => normalizeLcThreadUrl(game.lc_url) === lc) : undefined;
  if (lcGame) return { game: lcGame, field: "lc" };
  const f95 = f95ThreadId(attempt.f95_url);
  const f95Game = f95 ? games.find((game) => f95ThreadId(game.f95_url) === f95) : undefined;
  if (f95Game) return { game: f95Game, field: "f95" };
  const links = (attempt.links ?? []).filter((link): link is StoreLink => typeof link === "object" && link !== null);
  const linkGame = links.length
    ? games.find((game) => (game.links ?? []).some((stored) =>
      links.some((link) => link.source === stored.source && link.id === stored.id)))
    : undefined;
  return linkGame ? { game: linkGame, field: "form" } : null;
}

/**
 * Whether a library game has one of these F95 or LC threads (`site:id`). Only then
 * can a file of the same thread be a part of it; a shared store page says less.
 */
export const hasThread = (game: Pick<GameRecord, "f95_url" | "lc_url"> | undefined, keys: readonly string[]): boolean => {
  const f95 = f95ThreadId(game?.f95_url);
  const lc = /\/threads\/(\d+)\//.exec(normalizeLcThreadUrl(game?.lc_url))?.[1];
  return (!!f95 && keys.includes(`f95:${f95}`)) || (!!lc && keys.includes(`lc:${lc}`));
};

/** Where and how to show a failed `add_game` result. */
export function addGameErrorFromResult(
  result: {
    error?: string | undefined;
    error_code?: string | undefined;
    existing_game_id?: number | undefined;
    existing_title?: string | undefined;
    same_thread?: boolean | undefined;
    bookmark_candidate?: BookmarkCandidate | undefined;
    collection?: string | undefined;
  },
  attempt: AddGameAttempt,
  games: readonly LibraryGame[],
): AddGameError {
  const code = result.error_code ?? "";
  if (code === "invalid_title") {
    return { field: "title", message: result.error || t("add.form.add_a_title"), value: (attempt.title ?? "").trim() };
  }
  if (code === "invalid_exe_path") {
    return { field: "exe", message: result.error || t("add.form.enter_a_valid_executable_path"), value: (attempt.exe_path ?? "").trim() };
  }
  if (code === "invalid_ownership") {
    return { field: "ownership", message: result.error || t("add.form.choose_an_ownership_value"), value: (attempt.ownership ?? "").trim() };
  }
  if (code === "unknown_site") {
    return {
      field: "site",
      message: result.error || t("add.form.wlib_does_not_know"),
      ...(result.bookmark_candidate ? { bookmarkCandidate: result.bookmark_candidate } : {}),
    };
  }
  if (code === "thread_conflict" || code === "invalid_site_url" || code === "malformed_known_site") {
    return { field: "site", message: result.error || t("add.form.could_not_add_this_site") };
  }
  if (code === "invalid_personal_bookmarks") {
    return { field: "bookmarks", message: result.error || t("add.form.check_your_personal_bookmarks") };
  }
  if (code === "unknown_collection" || code === "invalid_collections") {
    return {
      field: "collections",
      message: result.error || t("add.form.collection_no_longer_exists"),
      ...(result.collection ? { collection: result.collection } : {}),
    };
  }
  if (code === "invalid_f95_url") {
    return { field: "f95", message: F95_URL_ERROR, value: (attempt.f95_url ?? "").trim() };
  }
  if (code === "invalid_lc_url") {
    return { field: "lc", message: LC_URL_ERROR, value: (attempt.lc_url ?? "").trim() };
  }
  if (code === "duplicate_url") {
    const existing = findExistingGame(games, attempt);
    const hasTypedSitePages = (attempt.links ?? []).some((item) => typeof item === "string" && item.trim() !== "");
    const field = existing?.field ?? (hasTypedSitePages ? "site" : "form");
    const gameId = existing?.game.id ?? result.existing_game_id;
    const message = result.existing_title
      ? t("add.form.already_in_library_as", { title: result.existing_title })
      : DUPLICATE_GAME;
    return {
      field,
      message,
      gameId,
      ...(result.same_thread && typeof result.existing_game_id === "number" && attempt.exe_path?.trim()
        ? { partOf: { gameId: result.existing_game_id, title: result.existing_title || t("add.form.that_game") } }
        : {}),
      value: field === "f95" ? (attempt.f95_url ?? "").trim() : field === "lc" ? normalizeLcThreadUrl(attempt.lc_url) : undefined,
    };
  }
  return { field: "form", message: result.error ? t("add.form.not_added", { reason: result.error }) : ADD_GAME_FAILED };
}

const collectionKeys = (names: readonly string[]): string[] =>
  [...new Set(names.map((name) => name.trim().toLowerCase()).filter(Boolean))].sort();

/** The names of `ticked` that `list` still has, written and ordered as in `list`. */
export function keepKnownCollections(ticked: readonly string[], list: readonly string[]): string[] {
  const wanted = new Set(collectionKeys(ticked));
  return list.filter((name) => wanted.has(name.trim().toLowerCase()));
}

/**
 * The collections to send with a new game: undefined while the ticked names equal
 * the collection for new games ("" for none), so the backend applies it itself.
 */
export function chosenCollections(ticked: readonly string[], newGameCollection: string): string[] | undefined {
  const same = collectionKeys(ticked).join("\n") === collectionKeys([newGameCollection]).join("\n");
  return same ? undefined : [...ticked];
}

/** The draft key entry of the collections: "" while they equal the default. */
export function collectionsDraftValue(ticked: readonly string[], newGameCollection: string): string {
  const chosen = chosenCollections(ticked, newGameCollection);
  return chosen ? JSON.stringify(collectionKeys(chosen)) : "";
}

/** The state beside the closed "Collections" toggle. */
export function collectionsSummary(ticked: readonly string[]): string {
  return ticked.join(t("common.list_separator")) || t("add.form.no_collection");
}

/** Normalize a title for advisory same-name comparisons in the loaded library. */
export function normalizeTitleKey(title: string): string {
  return title.trim().replace(/\s+/g, " ").toLocaleLowerCase();
}

/** Games in the loaded library whose normalized title matches the draft title. */
export function findMatchingTitles<T extends Pick<GameRecord, "id" | "title">>(
  games: readonly T[],
  title: string,
): T[] {
  const key = normalizeTitleKey(title);
  if (!key) return [];
  return games.filter((game) => normalizeTitleKey(game.title || "") === key);
}

/** Plain summary of the ownership and installation state that Save will record. */
export function addGameOwnershipSummary(ownership: GameOwnership, exePath: string): string {
  const installed = !!exePath.trim();
  const name = ownership === "owned" ? t("common.ownership.owned")
    : ownership === "wishlist" ? t("common.ownership.wishlist")
      : t("add.form.unknown_ownership");
  return installed
    ? t("add.form.saves_installed", { ownership: name })
    : t("add.form.saves_not_installed", { ownership: name });
}

/** The field Save points to when it is blocked ("": nothing to fix there yet). */
export type AddGameBlockField = "title" | "f95" | "lc" | "";

export interface AddGameSaveBlock {
  /** Shown beside Save; "" while the add runs (the button says "Adding…"). */
  reason: string;
  field: AddGameBlockField;
}

export interface AddGameSaveState {
  title: string;
  f95Error: string;
  lcError: string;
  lookingUp: boolean;
  saving: boolean;
}

/**
 * Why Save cannot add the game yet, or null when it can. A nonblank title alone
 * suffices; optional fields block only when their input is invalid.
 */
export function addGameSaveBlock(state: AddGameSaveState): AddGameSaveBlock | null {
  if (state.saving) return { reason: "", field: "" };
  if (state.lookingUp) return { reason: t("add.form.waiting_for_the_thread_lookup"), field: "" };
  if (!state.title.trim()) return { reason: t("add.form.add_a_title"), field: "title" };
  if (state.f95Error) return { reason: t("add.form.fix_the_f95zone_thread_link"), field: "f95" };
  if (state.lcError) return { reason: t("add.form.fix_the_lewdcorner_thread_link"), field: "lc" };
  return null;
}

/**
 * The fields Save needs, as the labels show them ("Required") and the fields
 * announce them (aria-required). Only the title is required.
 */
export function addGameRequired(): { title: true; exe: false } {
  return { title: true, exe: false };
}

/** The controller hints bar while the Add game dialog has focus. Menu saves, as the Save button does. */
export const ADD_GAME_CONTROLLER_HINTS: ControllerHint[] = [
  { button: "A", label: t("frame.controller.select") },
  { button: "B", label: t("frame.controller.back") },
  { button: "Menu", label: t("common.button.save") }, // i18n-ignore: a button of the controller
];

/** A version for display: "1.07" -> "v1.07"; other text stays as it is. */
export function displayVersion(version: string): string {
  const text = version.trim();
  return /^[0-9]/.test(text) ? `v${text}` : text;
}

/** The result of the catalog lookup for a pasted thread link. */
export type AddGameLookup =
  | { state: "looking" }
  | {
    state: "found";
    /** The fields that the lookup filled, by their names in a sentence, in form order. */
    filled: readonly string[];
    /** Catalog facts with no field of their own. */
    engine: string;
    version: string;
  }
  | { state: "not-found"; source: "f95" | "lc"; filled: readonly string[] }
  | { state: "failed" };

/**
 * The status line under the thread links. `previewShown`: the game preview shows
 * the engine and version, so a found lookup does not repeat them.
 */
export function addGameLookupText(lookup: AddGameLookup | null, previewShown = false, siteFields: readonly string[] = []): string {
  const siteText = siteFields.length ? t("add.form.filled_from_catalog", { fields: formatList(siteFields) }) : "";
  if (!lookup) return siteText;
  if (siteText && lookup.state !== "found") return `${addGameLookupText(lookup, previewShown)} ${siteText}`;
  if (lookup.state === "looking") return t("add.form.looking_up_the_thread");
  if (lookup.state === "failed") return t("add.form.could_not_look_up");
  if (lookup.state === "not-found") {
    const next = lookup.source === "f95"
      ? t("add.form.not_in_catalog_f95")
      : t("add.form.not_in_catalog");
    return lookup.filled.length ? `${t("add.form.filled", { fields: formatList(lookup.filled) })} ${next}` : next;
  }
  const facts = previewShown
    ? []
    : [lookup.engine.trim(), lookup.version.trim() && t("add.form.latest_version", { version: displayVersion(lookup.version) })].filter(Boolean);
  const about = facts.join(t("common.list_separator"));
  const filled = formatList([...new Set([...lookup.filled, ...siteFields])]);
  if (filled) {
    return about ? t("add.form.filled_from_catalog_about", { fields: filled, about })
      : t("add.form.filled_from_catalog", { fields: filled });
  }
  return about ? t("add.form.found_in_catalog_about", { about })
    : t("add.form.found_in_catalog");
}

export interface CatalogFillable {
  title: string;
  developer: string;
  tags: string;
  coverImage: string;
  links: readonly StoreLink[];
}

/** The names of the fields a catalog entry filled, comparing the form before and after. */
export function catalogFilledNames(before: CatalogFillable, after: CatalogFillable): string[] {
  const names: string[] = [];
  if (after.title !== before.title) names.push(t("add.form.filled_field.title"));
  if (after.developer !== before.developer) names.push(t("add.form.filled_field.developer"));
  if (after.tags !== before.tags) names.push(t("add.form.filled_field.tags"));
  if (after.coverImage !== before.coverImage) names.push(t("add.form.filled_field.cover"));
  if (!before.links.length && after.links.length) names.push(t("add.form.filled_field.store_links"));
  return names;
}

/**
 * The version field's hint. `wishlist`: Save adds the game without an
 * executable, so an empty field saves the catalog version (`versionToSave`).
 */
export function addGameVersionHint(version: string, catalogVersion: string, wishlist: boolean): string {
  const latest = catalogVersion.trim() ? displayVersion(catalogVersion) : "";
  if (wishlist && latest && !version.trim()) return t("add.form.leave_empty_to_save", { version: latest });
  return latest
    ? t("add.form.leave_empty_latest", { version: latest })
    : t("add.form.leave_empty");
}

/** What keeps a new game off the Library grid ("": it shows). */
export type AddedGameHiddenBy = "" | "collection" | "search" | "filters";

/** The toast after a successful add. */
export function addedGameMessage(
  title: string,
  options: { wishlisted: boolean; attached: boolean; hiddenBy: AddedGameHiddenBy; collection?: string | undefined },
): string {
  const name = title.trim() || t("add.form.the_game");
  const added = options.attached
    ? t("add.form.added_thread", { title: name })
    : options.wishlisted ? t("add.form.added_to_wishlist", { title: name })
      : t("add.form.added", { title: name });
  const hidden = {
    "": "",
    collection: options.collection ? t("add.form.hidden_by_tab", { collection: options.collection }) : t("add.form.hidden_by_open_tab"),
    search: t("add.form.hidden_by_search"),
    filters: t("add.form.hidden_by_filters"),
  }[options.hiddenBy];
  return hidden ? `${added} ${hidden}` : added;
}

/** A thread state for the game preview, with the Library card's words and colors. */
export interface ThreadStateFact {
  label: string;
  tone: "finished" | "onhold" | "abandoned";
}

/** The thread's states (from the catalog or the extension), in Library card order. */
export function threadStateFacts(states: {
  completed?: boolean | undefined;
  onhold?: boolean | undefined;
  abandoned?: boolean | undefined;
}): ThreadStateFact[] {
  const facts: ThreadStateFact[] = [];
  if (states.completed) facts.push({ label: t("common.thread_state.completed"), tone: "finished" });
  if (states.onhold) facts.push({ label: t("common.thread_state.on_hold"), tone: "onhold" });
  if (states.abandoned) facts.push({ label: t("common.thread_state.abandoned"), tone: "abandoned" });
  return facts;
}

/** Launch options open by themselves only when they hold a change from the default. */
export function launchOptionsChanged(launchMode: string, commandLineArgs: string): boolean {
  return launchMode !== "auto" || !!commandLineArgs.trim();
}

/** The short state beside the closed "Launch options" toggle. */
export function launchOptionsSummary(
  launchMode: string,
  modeLabel: string,
  commandLineArgs: string,
): string {
  const parts: string[] = [];
  if (launchMode !== "auto" && modeLabel) parts.push(modeLabel);
  if (commandLineArgs.trim()) {
    if (launchMode === "custom") parts.push(parts.length ? t("add.form.command_set") : t("add.form.command_set_alone"));
    else parts.push(parts.length ? t("add.form.arguments_set") : t("add.form.arguments_set_alone"));
  }
  return parts.join(t("common.list_separator")) || t("add.form.all_at_default");
}
