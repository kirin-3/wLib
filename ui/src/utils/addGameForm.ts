// SPDX-License-Identifier: GPL-3.0-or-later
// Checks and error routing for the Add game dialog.
import type { BookmarkCandidate, GameOwnership, GameRecord, PersonalBookmark, StoreLink } from "../services/api";
import { normalizeLcThreadUrl } from "./lewdcorner.ts";
import type { ControllerHint } from "./controllerActions.ts";

const F95_HOSTS = ["f95zone.to", "www.f95zone.to"];
const F95_THREAD_PATH = /^\/threads\/(?:.+\.)?([0-9]+)(?:\/.*)?$/i;

export const F95_URL_ERROR = "Enter an F95Zone thread URL: https://f95zone.to/threads/…";
export const LC_URL_ERROR = "Enter a LewdCorner thread URL.";
export const ADD_GAME_FAILED = "Could not add the game. Try again.";
export const DUPLICATE_GAME = "This game is already in your library.";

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
    return { field: "title", message: result.error || "Add a title.", value: (attempt.title ?? "").trim() };
  }
  if (code === "invalid_exe_path") {
    return { field: "exe", message: result.error || "Enter a valid executable path.", value: (attempt.exe_path ?? "").trim() };
  }
  if (code === "invalid_ownership") {
    return { field: "ownership", message: result.error || "Choose an ownership value.", value: (attempt.ownership ?? "").trim() };
  }
  if (code === "unknown_site") {
    return {
      field: "site",
      message: result.error || "wLib does not know this site. Save it as a personal bookmark instead.",
      ...(result.bookmark_candidate ? { bookmarkCandidate: result.bookmark_candidate } : {}),
    };
  }
  if (code === "thread_conflict" || code === "invalid_site_url" || code === "malformed_known_site") {
    return { field: "site", message: result.error || "Could not add this site page." };
  }
  if (code === "invalid_personal_bookmarks") {
    return { field: "bookmarks", message: result.error || "Check your personal bookmarks." };
  }
  if (code === "unknown_collection" || code === "invalid_collections") {
    return {
      field: "collections",
      message: result.error || "A collection no longer exists.",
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
      ? `Already in your library as “${result.existing_title}”.`
      : DUPLICATE_GAME;
    return {
      field,
      message,
      gameId,
      ...(result.same_thread && typeof result.existing_game_id === "number" && attempt.exe_path?.trim()
        ? { partOf: { gameId: result.existing_game_id, title: result.existing_title || "that game" } }
        : {}),
      value: field === "f95" ? (attempt.f95_url ?? "").trim() : field === "lc" ? normalizeLcThreadUrl(attempt.lc_url) : undefined,
    };
  }
  return { field: "form", message: result.error ? `Could not add the game: ${result.error}` : ADD_GAME_FAILED };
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
  return ticked.join(", ") || "None";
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
  const ownershipText = ownership === "owned"
    ? "Owned"
    : ownership === "wishlist"
      ? "Wishlist"
      : "Unknown ownership";
  return installed
    ? `Saves as ${ownershipText} and installed (offers Play).`
    : `Saves as ${ownershipText} and not installed (offers Set up).`;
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
  if (state.lookingUp) return { reason: "Waiting for the thread lookup…", field: "" };
  if (!state.title.trim()) return { reason: "Add a title.", field: "title" };
  if (state.f95Error) return { reason: "Fix the F95Zone thread link.", field: "f95" };
  if (state.lcError) return { reason: "Fix the LewdCorner thread link.", field: "lc" };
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
  { button: "A", label: "Select" },
  { button: "B", label: "Back" },
  { button: "Menu", label: "Save" },
];

/** "a", "a and b", "a, b and c". */
export function joinNames(names: readonly string[]): string {
  if (names.length <= 1) return names[0] ?? "";
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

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
    /** The names of the fields the lookup filled, in form order. */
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
  const siteText = siteFields.length ? `Filled ${joinNames(siteFields)} from the catalog.` : "";
  if (!lookup) return siteText;
  if (siteText && lookup.state !== "found") return `${addGameLookupText(lookup, previewShown)} ${siteText}`;
  if (lookup.state === "looking") return "Looking up the thread…";
  if (lookup.state === "failed") return "Could not look up this thread in the catalog. You can still save the game.";
  if (lookup.state === "not-found") {
    const filled = lookup.filled.length ? `Filled ${joinNames(lookup.filled)}. ` : "";
    const next = lookup.source === "f95"
      ? "wLib reads the thread after you save."
      : "Fill in the details you want.";
    return `${filled}Not in the catalog. ${next}`;
  }
  const facts = previewShown
    ? []
    : [lookup.engine.trim(), lookup.version.trim() && `latest ${displayVersion(lookup.version)}`].filter(Boolean);
  const detail = facts.length ? ` (${facts.join(", ")})` : "";
  const filled = [...new Set([...lookup.filled, ...siteFields])];
  return filled.length
    ? `Filled ${joinNames(filled)} from the catalog${detail}.`
    : `Found in the catalog${detail}. Kept what you entered.`;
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
  if (after.title !== before.title) names.push("title");
  if (after.developer !== before.developer) names.push("developer");
  if (after.tags !== before.tags) names.push("tags");
  if (after.coverImage !== before.coverImage) names.push("cover");
  if (!before.links.length && after.links.length) names.push("store links");
  return names;
}

/**
 * The version field's hint. `wishlist`: Save adds the game without an
 * executable, so an empty field saves the catalog version (`versionToSave`).
 */
export function addGameVersionHint(version: string, catalogVersion: string, wishlist: boolean): string {
  const latest = catalogVersion.trim() ? displayVersion(catalogVersion) : "";
  if (wishlist && latest && !version.trim()) return `Leave empty to save ${latest}, the latest on the thread.`;
  return latest
    ? `Leave empty if you don't know. Latest on the thread: ${latest}.`
    : "Leave empty if you don't know.";
}

/** What keeps a new game off the Library grid ("": it shows). */
export type AddedGameHiddenBy = "" | "collection" | "search" | "filters";

/** The toast after a successful add. */
export function addedGameMessage(
  title: string,
  options: { wishlisted: boolean; attached: boolean; hiddenBy: AddedGameHiddenBy; collection?: string | undefined },
): string {
  const name = `“${title.trim() || "the game"}”`;
  const added = options.attached
    ? `Added the thread to ${name}, which was already in your library.`
    : options.wishlisted ? `Added ${name} to your wishlist.` : `Added ${name}.`;
  const hidden = {
    "": "",
    collection: options.collection ? ` The “${options.collection}” tab hides it.` : " The open collection tab hides it.",
    search: " Your search hides it.",
    filters: " Your filters hide it.",
  }[options.hiddenBy];
  return added + hidden;
}

/** A thread state for the game preview, with the Library card's words and colors. */
export interface ThreadStateFact {
  label: "Completed" | "On hold" | "Abandoned";
  tone: "finished" | "onhold" | "abandoned";
}

/** The thread's states (from the catalog or the extension), in Library card order. */
export function threadStateFacts(states: {
  completed?: boolean | undefined;
  onhold?: boolean | undefined;
  abandoned?: boolean | undefined;
}): ThreadStateFact[] {
  const facts: ThreadStateFact[] = [];
  if (states.completed) facts.push({ label: "Completed", tone: "finished" });
  if (states.onhold) facts.push({ label: "On hold", tone: "onhold" });
  if (states.abandoned) facts.push({ label: "Abandoned", tone: "abandoned" });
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
  if (commandLineArgs.trim()) parts.push(launchMode === "custom" ? "command set" : "arguments set");
  if (!parts.length) return "All at default";
  const text = parts.join(", ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
