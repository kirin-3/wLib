// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * Browser mocks for game artwork (same payload shapes as
 * core/api_mixins/library.py get_game_screenshots and core/api_mixins/artwork.py).
 *
 * - `wlib-mock-store-gallery`: `{gameId: {steam|vndb|itch|dlsite: [{content}]}}`
 *   gives store galleries (sample images; content "all_ages", "mature" or
 *   "unclassified"). Without it, no game has a store gallery.
 * - `wlib-mock-gallery-choice`: `{gameId: {mode, sources}}`, the saved choices.
 * - `wlib-mock-cover-candidates`: `{gameId: [{site, external_id, role, content}]}`
 *   gives cover candidates; without it, the game's F95 cover is the only one.
 * The content switches come from the mock settings.
 */
import type {
  ArtworkContent,
  GameCoverCandidate,
  GameCoverCandidatesResponse,
  GameGalleryChoice,
  GameGalleryChoiceResponse,
  GameGallerySource,
  GameRecord,
  GameScreenshot,
  GameScreenshotsResponse,
  GallerySourceId,
} from "../api";
import { isFieldLocked } from "../../utils/metadataLocks.ts";
import { isRecord, readMockGames } from "./games";
import { readMockSettings } from "./settings";

const STORE_KEY = "wlib-mock-store-gallery";
const CHOICE_KEY = "wlib-mock-gallery-choice";
const COVERS_KEY = "wlib-mock-cover-candidates";

const NAMES: Record<GallerySourceId, string> = {
  f95: "F95Zone",
  lc: "LewdCorner",
  stored: "Saved screenshots",
  itch: "itch.io",
  steam: "Steam",
  dlsite: "DLsite",
  vndb: "VNDB",
};
const SOURCES: GallerySourceId[] = ["f95", "lc", "stored", "itch", "steam", "dlsite", "vndb"];
const STORES: GallerySourceId[] = ["itch", "steam", "dlsite", "vndb"];
const COLORS: Record<string, string> = { steam: "#1b2838", vndb: "#2a4b7c", itch: "#fa5c5c", dlsite: "#0b3d91" };
const ROLE_LABELS: Record<string, string> = {
  cover: "Cover",
  header: "Header",
  library_capsule: "Library capsule",
  library_hero: "Library hero",
};

interface UndoEntry {
  gameId: number;
  before: GameGalleryChoice | null;
  after: GameGalleryChoice | null;
}
const undo = new Map<string, UndoEntry>();

const readJson = (key: string): Record<string, unknown> => {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(key) || "{}");
    return isRecord(raw) && !Array.isArray(raw) ? raw : {};
  } catch {
    return {};
  }
};

const isSource = (value: unknown): value is GallerySourceId =>
  typeof value === "string" && (SOURCES as string[]).includes(value);

const isContent = (value: unknown): value is ArtworkContent =>
  value === "all_ages" || value === "mature" || value === "unclassified" || value === "";

/** A sample image: a colored SVG with the source and number in it. */
const sampleImage = (site: string, index: number, content: string): string => {
  const label = `${NAMES[site as GallerySourceId] ?? site} ${index + 1}${content && content !== "all_ages" ? ` (${content})` : ""}`;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360" fill="${COLORS[site] ?? "#444"}"/><text x="320" y="190" font-size="36" fill="#fff" text-anchor="middle" font-family="sans-serif">${label}</text></svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
};

function storeGallery(gameId: number): Partial<Record<GallerySourceId, { url: string; content: ArtworkContent }[]>> {
  const entry = readJson(STORE_KEY)[String(gameId)];
  if (!isRecord(entry)) return {};
  const result: Partial<Record<GallerySourceId, { url: string; content: ArtworkContent }[]>> = {};
  for (const site of STORES) {
    const items = entry[site];
    if (!Array.isArray(items)) continue;
    result[site] = items.map((item: unknown, index) => {
      const content = isRecord(item) && isContent(item.content) ? item.content : "unclassified";
      return { url: sampleImage(site, index, content), content };
    });
  }
  return result;
}

function readChoice(gameId: number): GameGalleryChoice | null {
  const raw = readJson(CHOICE_KEY)[String(gameId)];
  if (!isRecord(raw)) return null;
  const mode = raw.mode === "provider" || raw.mode === "combine" ? raw.mode : "auto";
  const sources = Array.isArray(raw.sources) ? raw.sources.filter(isSource) : [];
  return mode === "auto" ? { mode, sources: [] } : { mode, sources };
}

function writeChoice(gameId: number, choice: GameGalleryChoice | null): void {
  const all = readJson(CHOICE_KEY);
  if (choice === null) delete all[String(gameId)];
  else all[String(gameId)] = choice;
  localStorage.setItem(CHOICE_KEY, JSON.stringify(all));
}

const sameChoice = (a: GameGalleryChoice | null, b: GameGalleryChoice | null): boolean =>
  JSON.stringify(a) === JSON.stringify(b);

function contentShown(content: ArtworkContent): boolean {
  const settings = readMockSettings();
  if (content === "mature") return settings.artwork_show_mature !== false;
  if (content === "unclassified") return settings.artwork_show_unclassified !== false;
  return true;
}

/**
 * The mock gallery. `core` is the forum or saved list the old mock built
 * (already filtered by site settings); `personal` the user's links.
 */
export function mockGameGallery(
  game: GameRecord,
  personal: GameScreenshot[],
  core: GameScreenshot[],
  base: Omit<GameScreenshotsResponse, "screenshots" | "success">,
): GameScreenshotsResponse {
  const off = new Set(readMockSettings().effective_sources_off ?? []);
  const locked = isFieldLocked(game.metadata_locked, game.locked_fields, "screenshots");
  const coreSite: GallerySourceId = locked ? "stored" : game.f95_url ? "f95" : game.lc_url ? "lc" : "stored";
  const stores = storeGallery(game.id);
  const available: Partial<Record<GallerySourceId, GameScreenshot[]>> = {
    [coreSite]: core.map((item) => ({ ...item, source: coreSite, credits: [coreSite], content: "" as const, personal: false })),
  };
  for (const site of STORES) {
    if (off.has(site)) continue;
    const items = stores[site];
    if (items?.length) {
      available[site] = items.map((item) => ({
        thumb: item.url,
        full: item.url,
        source: site,
        credits: [site],
        content: item.content,
        personal: false,
      }));
    }
  }
  const choice = readChoice(game.id) ?? { mode: "auto" as const, sources: [] };
  let picked: GallerySourceId[];
  if (locked) picked = ["stored"];
  else if (choice.mode === "auto") {
    const first = SOURCES.find((site) => available[site]?.length);
    picked = first ? [first] : [];
  } else {
    picked = choice.sources.filter((site) => available[site]?.length);
    if (!picked.length) picked = (["f95", "lc", "stored"] as GallerySourceId[]).filter((site) => available[site]?.length).slice(0, 1);
  }
  const gallery = picked.flatMap((site) => available[site] ?? []);
  const seen = new Set(personal.map((item) => item.full));
  let hidden = 0;
  const shown: GameScreenshot[] = [];
  for (const item of gallery) {
    if (seen.has(item.full)) continue;
    seen.add(item.full);
    if (!contentShown(item.content ?? "")) {
      hidden += 1;
      continue;
    }
    shown.push(item);
  }
  const listed = SOURCES.filter(
    (site) =>
      site === "stored" ||
      (site === "f95" && !!game.f95_url) ||
      (site === "lc" && !!game.lc_url) ||
      !!stores[site]?.length,
  );
  const sources: GameGallerySource[] = listed.map((site) => ({
    id: site,
    display_name: NAMES[site],
    count: available[site]?.length ?? 0,
    shown: shown.some((item) => item.source === site),
    // Like the backend: the first images that this device may show; never LC.
    preview: site === "lc" || off.has(site)
      ? []
      : (available[site] ?? [])
          .filter((item) => contentShown(item.content ?? ""))
          .slice(0, 4)
          .map((item) => ({ thumb: item.thumb, full: item.full, content: item.content ?? "" })),
  }));
  return {
    ...base,
    success: true,
    screenshots: [...personal, ...shown],
    source: locked || picked[0] === "stored" || !picked.length ? "library" : "catalog",
    in_catalog: base.in_catalog || STORES.some((site) => !!available[site]?.length),
    locked,
    gallery_choice: choice,
    gallery_choice_default: choice.mode === "auto",
    gallery_sources: sources,
    hidden_count: hidden,
    restricted: hidden > 0 && shown.length === 0,
  };
}

type Gallery = (gameId: number) => GameScreenshotsResponse;

const CHOICE_ERRORS: Record<string, string> = {
  invalid_choice: "The gallery choice must be an object.",
  invalid_mode: "Choose automatic, one source or combined.",
  invalid_sources: "A source has no gallery.",
  duplicate_source: "Each source can be in the list only once.",
};

function parseChoice(value: unknown): GameGalleryChoice | string {
  if (!isRecord(value)) return "invalid_choice";
  const mode = value.mode ?? "auto";
  if (mode !== "auto" && mode !== "provider" && mode !== "combine") return "invalid_mode";
  const items = value.sources ?? [];
  if (!Array.isArray(items) || !items.every(isSource)) return "invalid_sources";
  if (new Set(items).size !== items.length) return "duplicate_source";
  if (mode === "auto") return { mode, sources: [] };
  if (!items.length || (mode === "provider" && items.length !== 1)) return "invalid_sources";
  return { mode, sources: items };
}

export function mockSetGameGalleryChoice(gameId: number, value: unknown, gallery: Gallery): GameGalleryChoiceResponse {
  if (!readMockGames().some((game) => game.id === gameId)) {
    return { success: false, error: "Game was not found", error_code: "game_not_found", screenshots: [], source: "library", in_catalog: false };
  }
  const parsed = parseChoice(value);
  if (typeof parsed === "string") {
    return { success: false, error: CHOICE_ERRORS[parsed] ?? "Invalid choice", error_code: parsed, screenshots: [], source: "library", in_catalog: false };
  }
  const before = readChoice(gameId);
  const after = parsed.mode === "auto" && before === null ? null : parsed;
  const changed = !sameChoice(before, after);
  let token = "";
  if (changed) {
    writeChoice(gameId, after);
    token = `gallery-${gameId}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    undo.set(token, { gameId, before, after });
  }
  return { ...gallery(gameId), changed, undo_token: token, changed_game_ids: changed ? [gameId] : [] };
}

export function mockUndoGameGalleryChoice(token: unknown, gallery: Gallery): GameGalleryChoiceResponse {
  const empty = { screenshots: [], source: "library" as const, in_catalog: false };
  const entry = typeof token === "string" ? undo.get(token) : undefined;
  if (!entry) return { ...empty, success: false, error: "This change can no longer be undone.", error_code: "undo_expired" };
  undo.delete(token as string);
  if (!sameChoice(readChoice(entry.gameId), entry.after)) {
    return { ...empty, success: false, error: "The gallery choice changed again since; it was kept.", error_code: "changed_since" };
  }
  writeChoice(entry.gameId, entry.before);
  return { ...gallery(entry.gameId), changed: true, changed_game_ids: [entry.gameId] };
}

export function mockGetGameCoverCandidates(gameId: number): GameCoverCandidatesResponse {
  const game = readMockGames().find((item) => item.id === gameId);
  if (!game) return { success: false, error: "Game was not found", error_code: "game_not_found" };
  const off = new Set(readMockSettings().effective_sources_off ?? []);
  const raw = readJson(COVERS_KEY)[String(gameId)];
  const current = String(game.cover_image_path || "");
  const choice = game.metadata_field_choices?.cover_image_path ?? "";
  const rows: { site: string; external_id: string; role: string; content: ArtworkContent; width?: number; height?: number }[] =
    Array.isArray(raw)
      ? raw.filter(isRecord).map((item) => ({
          site: String(item.site ?? ""),
          external_id: String(item.external_id ?? ""),
          role: String(item.role ?? "cover"),
          content: isContent(item.content) ? item.content : "",
          ...(typeof item.width === "number" && typeof item.height === "number" ? { width: item.width, height: item.height } : {}),
        }))
      : game.f95_url && current
        ? [{ site: "f95", external_id: "", role: "cover", content: "" as const }]
        : [];
  let hidden = 0;
  const candidates: GameCoverCandidate[] = [];
  rows.forEach((row, index) => {
    if (off.has(row.site)) return;
    if (!contentShown(row.content)) {
      hidden += 1;
      return;
    }
    const value =
      row.site === "f95" || row.site === "lc"
        ? row.site
        : row.role === "cover"
          ? `${row.site}:${row.external_id}`
          : `${row.site}:${row.external_id}@${row.role}`;
    const url = row.site === "f95" && current && !Array.isArray(raw) ? current : sampleImage(row.site, index, row.content);
    candidates.push({
      choice: value,
      site: row.site,
      external_id: row.external_id,
      display_name: NAMES[row.site as GallerySourceId] ?? row.site,
      role: row.role,
      role_label: ROLE_LABELS[row.role] ?? row.role,
      content: row.content,
      url,
      current: url === current,
      chosen: value === choice,
      ...(row.width && row.height ? { width: row.width, height: row.height } : {}),
    });
  });
  const localUrl = String(game.cover_local_url || "");
  return {
    success: true,
    candidates,
    hidden_count: hidden,
    choice,
    current,
    locked: isFieldLocked(game.metadata_locked, game.locked_fields, "cover_image_path"),
    local_cover: !!localUrl,
    local_cover_url: localUrl,
    local_cover_missing: false,
  };
}
