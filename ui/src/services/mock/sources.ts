// SPDX-License-Identifier: GPL-3.0-or-later
import type {
  ApiBasicResponse,
  GameRecord,
  GameSource,
  FieldExplanation,
  GameFieldExplanationsResponse,
  GameSourcesResponse,
  SourceActionResponse,
  StoreLink,
} from "../api";
import { readMockGames } from "./games";
import { readMockSettings } from "./settings";
import { sourceInUse } from "../../utils/gameSources.ts";
import { coerceMetadataLocked, isFieldLocked, isLockableField } from "../../utils/metadataLocks.ts";

const PROVIDER_ORDER = ["f95", "lc", "dlsite", "vndb", "ryuugames", "steam", "itch", "animesharing"] as const;
const DISPLAY_NAMES: Record<string, string> = {
  f95: "F95Zone",
  lc: "LewdCorner",
  dlsite: "DLsite",
  vndb: "VNDB",
  ryuugames: "Ryuugames",
  steam: "Steam",
  itch: "itch.io",
  animesharing: "Anime-Sharing",
};
const STEAM_RATING = { rating: "4.8/5 (23,975 reviews)", rating_count: 23975 };
const DLSITE_RATING = { rating: "4.5/5 (120 reviews)", rating_count: 120 };
const VNDB_RATING = { rating: "3.9/5 (340 reviews)", rating_count: 340 };

const RESOLVED_FIELDS = [
  "title",
  "developer",
  "cover_image_path",
  "rating",
  "engine",
  "overview",
  "original_title",
  "language",
] as const;

const writeMockGames = (games: GameRecord[]): void => {
  try {
    localStorage.setItem("wlib-mock-games", JSON.stringify(games));
  } catch {
    // Ignore storage errors in restricted previews.
  }
};

const extractThreadId = (url: string | undefined): string => {
  if (!url) return "";
  const match = url.match(/threads\/(?:[^/]*\.)?(\d+)/i);
  return match?.[1] ?? "";
};

interface MockSourceEntry {
  site: string;
  external_id: string;
  url: string;
  origin: "own" | "group";
  values: Partial<Record<(typeof RESOLVED_FIELDS)[number], string>> & {
    rating_count?: number | null;
  };
}

const baseTitleByGame = new Map<number, string>();
const baseDeveloperByGame = new Map<number, string>();

const stableBaseTitle = (game: GameRecord): string => {
  const existing = baseTitleByGame.get(game.id);
  if (existing) return existing;
  const clean = game.title.replace(/\s*\((?:DLsite|VNDB) Edition\)$/, "").trim() || game.title;
  baseTitleByGame.set(game.id, clean);
  return clean;
};

const stableBaseDeveloper = (game: GameRecord): string => {
  const existing = baseDeveloperByGame.get(game.id);
  if (existing) return existing;
  const clean = (game.developer || "F95 Studio").replace(/\s*\((?:DLsite|VNDB)\)$/, "").trim();
  baseDeveloperByGame.set(game.id, clean);
  return clean;
};

const buildMockEntries = (game: GameRecord): MockSourceEntry[] => {
  const entries: MockSourceEntry[] = [];
  const seenSites = new Set<string>();
  const baseTitle = stableBaseTitle(game);
  const baseDev = stableBaseDeveloper(game);

  const f95Id = extractThreadId(game.f95_url);
  if (f95Id) {
    seenSites.add("f95");
    entries.push({
      site: "f95",
      external_id: f95Id,
      url: game.f95_url || `https://f95zone.to/threads/${f95Id}/`,
      origin: "own",
      values: {
        title: baseTitle,
        developer: baseDev,
        cover_image_path: game.cover_image_path || "",
        rating: game.rating || "4.6/5 (312 reviews)",
        rating_count: game.rating_count ?? 312,
        engine: game.engine || "Ren'Py",
        overview: game.overview || "",
        language: game.language || "English",
      },
    });
  }

  const lcId = extractThreadId(game.lc_url);
  if (lcId) {
    seenSites.add("lc");
    entries.push({
      site: "lc",
      external_id: lcId,
      url: game.lc_url || `https://lewdcorner.com/threads/${lcId}/`,
      origin: "own",
      values: {
        title: baseTitle,
        developer: baseDev,
        rating: "4.4/5",
        rating_count: null,
      },
    });
  }

  for (const link of game.links || []) {
    if (!(link.source in DISPLAY_NAMES) || seenSites.has(link.source)) continue;
    seenSites.add(link.source);
    entries.push({
      site: link.source,
      external_id: link.id,
      url: link.url,
      origin: "own",
      values: {
        title: link.source === "dlsite" ? `${baseTitle} (DLsite Edition)` : baseTitle,
        developer:
          link.source === "dlsite"
            ? `${baseDev} (DLsite)`
            : `${DISPLAY_NAMES[link.source]} Circle`,
        ...(link.source === "dlsite" ? { original_title: "原題サンプル", ...DLSITE_RATING } : {}),
        ...(link.source === "vndb" ? VNDB_RATING : {}),
        ...(link.source === "steam" ? STEAM_RATING : {}),
      },
    });
  }

  // Provide a realistic catalog-group match in preview for F95 games.
  if (f95Id && !seenSites.has("dlsite")) {
    const rjId = `RJ01${f95Id.padStart(6, "0").slice(-6)}`;
    entries.push({
      site: "dlsite",
      external_id: rjId,
      url: `https://www.dlsite.com/maniax/work/=/product_id/${rjId}.html`,
      origin: "group",
      values: {
        title: `${baseTitle} (DLsite Edition)`,
        developer: `${baseDev} (DLsite)`,
        original_title: "オリジナルタイトル",
        language: "Japanese, English",
        ...DLSITE_RATING,
      },
    });
  } else if (f95Id && !seenSites.has("vndb")) {
    const vnId = `v${f95Id.slice(-5) || "42001"}`;
    entries.push({
      site: "vndb",
      external_id: vnId,
      url: `https://vndb.org/${vnId}`,
      origin: "group",
      values: {
        title: `${baseTitle} (VNDB Edition)`,
        developer: `${baseDev} (VNDB)`,
        original_title: "オリジナルタイトル",
        ...VNDB_RATING,
      },
    });
  }

  entries.sort(
    (a, b) =>
      PROVIDER_ORDER.indexOf(a.site as (typeof PROVIDER_ORDER)[number]) -
      PROVIDER_ORDER.indexOf(b.site as (typeof PROVIDER_ORDER)[number]),
  );
  return entries;
};

const chooseValues = (
  entries: MockSourceEntry[],
  primarySite: string,
): Record<string, string> => {
  const firstEntry = entries[0];
  if (!firstEntry) return {};
  const activePrimary = entries.some((e) => e.site === primarySite)
    ? primarySite
    : firstEntry.site;
  const prioritized = [
    ...entries.filter((e) => e.site === activePrimary),
    ...entries.filter((e) => e.site !== activePrimary),
  ];
  const chosen: Record<string, string> = {};
  for (const field of RESOLVED_FIELDS) {
    for (const entry of prioritized) {
      const value = entry.values[field]?.trim();
      if (value) {
        chosen[field] = value;
        break;
      }
    }
  }
  return chosen;
};

const snapshotPrevious = (game: GameRecord): Record<string, unknown> => {
  const prev: Record<string, unknown> = {
    thread_details_baseline: null,
    primary_source: game.primary_source || "",
    ignored_sources: Array.isArray(game.ignored_sources)
      ? [...game.ignored_sources]
      : [],
  };
  for (const field of RESOLVED_FIELDS) {
    prev[field] = (game as unknown as Record<string, unknown>)[field] ?? "";
  }
  return prev;
};

export const mockGetGameSources = (gameId: number): GameSourcesResponse => {
  const game = readMockGames().find((item) => item.id === gameId);
  if (!game) {
    return { success: false, error: "Game not found", error_code: "game_not_found" };
  }
  const ignoredSet = new Set(game.ignored_sources || []);
  const allEntries = buildMockEntries(game);
  const off = readMockSettings().effective_sources_off;
  const siteOff = (entry: MockSourceEntry) => off.includes(entry.site);
  const turnedOff = (entry: MockSourceEntry) =>
    siteOff(entry) || (entry.origin === "own" && !sourceInUse(game, entry.site));
  const visibleEntries = allEntries.filter(
    (entry) => !(entry.origin === "group" && (ignoredSet.has(`${entry.site}:${entry.external_id}`) || off.includes(entry.site))),
  );
  const activeEntries = visibleEntries.filter(entry => !turnedOff(entry));
  const ignoredEntries = allEntries.filter(
    (entry) => entry.origin === "group" && ignoredSet.has(`${entry.site}:${entry.external_id}`),
  );

  const storedPrimary = (game.primary_source || "").trim().toLowerCase();
  const effectivePrimary =
    activeEntries.find((entry) => entry.site === storedPrimary)?.site ??
    activeEntries[0]?.site ??
    "";

  const chosen = chooseValues(activeEntries, effectivePrimary);
  const userSet: Record<string, string> = {};
  const gameMap = game as unknown as Record<string, unknown>;
  for (const field of RESOLVED_FIELDS) {
    const sourceVal = (chosen[field] || "").trim();
    const storedVal = String(gameMap[field] ?? "").trim();
    if (sourceVal && storedVal !== sourceVal) {
      userSet[field] = sourceVal;
    }
  }

  const toRow = (entry: MockSourceEntry, ignored: boolean): GameSource => ({
    site: entry.site,
    display_name: DISPLAY_NAMES[entry.site] || entry.site,
    external_id: entry.external_id,
    url: entry.url,
    origin: entry.origin,
    primary: !ignored && !turnedOff(entry) && entry.site === effectivePrimary,
    turned_off: turnedOff(entry),
    site_off: siteOff(entry),
    ignored,
    rating: ignored || turnedOff(entry) ? "" : entry.values.rating || "",
    rating_count: ignored || turnedOff(entry) ? null : entry.values.rating_count ?? null,
    // VNDB is the status source; the mock VN is finished.
    dev_status: !ignored && entry.site === "vndb" ? "completed" : "",
    attachable: !ignored && entry.origin === "group" && !siteOff(entry),
  });

  return {
    success: true,
    game_id: gameId,
    primary_source: storedPrimary,
    effective_primary: effectivePrimary,
    primary_explicit: !!storedPrimary && storedPrimary === effectivePrimary,
    sources: visibleEntries.map((entry) => toRow(entry, false)),
    ignored_sources: ignoredEntries.map((entry) => toRow(entry, true)),
    user_set: userSet,
  };
};

/** Same payload shape as `get_game_field_explanations`; reads mock data only. */
export const mockGetGameFieldExplanations = (gameId: number): GameFieldExplanationsResponse => {
  const sources = mockGetGameSources(gameId);
  if (!sources.success) return sources;
  const game = readMockGames().find((item) => item.id === gameId);
  if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
  const active = buildMockEntries(game).filter((entry) =>
    (sources.sources ?? []).some(
      (row) => row.site === entry.site && row.external_id === entry.external_id && !row.turned_off,
    ),
  );
  const storedPrimary = sources.primary_source ?? "";
  const effectivePrimary = sources.effective_primary ?? "";
  const userSet = sources.user_set ?? {};
  const gameMap = game as unknown as Record<string, unknown>;
  const prioritized = [
    ...active.filter((entry) => entry.site === effectivePrimary),
    ...active.filter((entry) => entry.site !== effectivePrimary),
  ];
  const fields: FieldExplanation[] = RESOLVED_FIELDS.map((field) => {
    const current = String(gameMap[field] ?? "").trim();
    const winner = prioritized.find((entry) => (entry.values[field] ?? "").trim());
    if (!winner) {
      return {
        field,
        reason: "retained",
        value: current,
        rating_count: field === "rating" ? game.rating_count ?? null : null,
        candidate: "",
        site: "",
        display_name: "",
        external_id: "",
        path: "",
        observed_at: "",
        origin: null,
      };
    }
    const candidate = (winner.values[field] ?? "").trim();
    const protectedField =
      (isLockableField(field) && isFieldLocked(game.metadata_locked, game.locked_fields, field)) ||
      field in userSet;
    const reason = protectedField
      ? "protected"
      : storedPrimary && winner.site === storedPrimary
        ? "inherited"
        : "automatic";
    return {
      field,
      reason,
      value: protectedField ? current : candidate,
      rating_count: field === "rating"
        ? (protectedField ? game.rating_count : winner.values.rating_count) ?? null
        : null,
      candidate,
      site: winner.site,
      display_name: DISPLAY_NAMES[winner.site] || winner.site,
      external_id: winner.external_id,
      path: "catalog",
      observed_at: "",
      origin: null,
    };
  });
  return {
    success: true,
    game_id: gameId,
    primary_source: storedPrimary,
    effective_primary: effectivePrimary,
    primary_explicit: sources.primary_explicit ?? false,
    fields,
  };
};

export const mockSetGamePrimarySource = (
  gameId: number,
  site: string,
): SourceActionResponse => {
  const games = readMockGames();
  const index = games.findIndex((item) => item.id === gameId);
  if (index < 0) {
    return { success: false, error: "Game not found", error_code: "game_not_found" };
  }
  const game = games[index];
  if (!game) {
    return { success: false, error: "Game not found", error_code: "game_not_found" };
  }
  const previous = snapshotPrevious(game);
  // Like the real resolver, fields the user set keep their value.
  const userSet = mockGetGameSources(gameId).user_set || {};
  const normalized = site.trim().toLowerCase();
  const updated: GameRecord = { ...game, primary_source: normalized };
  const ignoredSet = new Set(updated.ignored_sources || []);
  const activeEntries = buildMockEntries(updated).filter(
    (entry) => !(entry.origin === "group" && ignoredSet.has(`${entry.site}:${entry.external_id}`)),
  );
  const chosen = chooseValues(activeEntries, normalized);
  const updatedMap = updated as unknown as Record<string, unknown>;
  for (const field of RESOLVED_FIELDS) {
    if (isLockableField(field) && isFieldLocked(updated.metadata_locked, updated.locked_fields, field)) {
      continue;
    }
    if (chosen[field] && !(field in userSet)) {
      updatedMap[field] = chosen[field];
    }
  }
  games[index] = updated;
  writeMockGames(games);
  return { success: true, changed: true, previous };
};

/** Save a catalog partner to the mock game: a thread column or a store link. */
export const mockAttachGameSource = (
  gameId: number,
  site: string,
  externalId: string,
): ApiBasicResponse => {
  const games = readMockGames();
  const index = games.findIndex((item) => item.id === gameId);
  const game = games[index];
  if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
  const entry = buildMockEntries(game).find(
    (item) => item.origin === "group" && item.site === site && item.external_id === externalId,
  );
  if (!entry) {
    return { success: false, error: "This source is not a catalog partner of the game", error_code: "not_eligible" };
  }
  const updated: GameRecord =
    site === "f95"
      ? { ...game, f95_url: entry.url }
      : site === "lc"
        ? { ...game, lc_url: entry.url }
        : { ...game, links: [...(game.links ?? []), { source: site as StoreLink["source"], id: externalId, url: entry.url }] };
  games[index] = updated;
  writeMockGames(games);
  return { success: true };
};

export const mockSetGameSourceIgnored = (
  gameId: number,
  site: string,
  externalId: string,
  ignored: boolean,
): SourceActionResponse => {
  const games = readMockGames();
  const index = games.findIndex((item) => item.id === gameId);
  if (index < 0) {
    return { success: false, error: "Game not found", error_code: "game_not_found" };
  }
  const game = games[index];
  if (!game) {
    return { success: false, error: "Game not found", error_code: "game_not_found" };
  }
  const previous = snapshotPrevious(game);
  const key = `${site.trim().toLowerCase()}:${externalId.trim()}`;
  const own = buildMockEntries(game).find(entry => entry.origin === "own" && `${entry.site}:${entry.external_id}` === key);
  if (own?.site === "lc") {
    previous.lc_mode = sourceInUse(game, "lc") ? "on" : "off";
    games[index] = { ...game, lc_mode: ignored ? "off" : "on" };
    writeMockGames(games);
    return { success: true, changed: true, previous };
  }
  const current = new Set(game.ignored_sources || []);
  if (ignored) current.add(key);
  else current.delete(key);
  const updated: GameRecord = { ...game, ignored_sources: Array.from(current) };
  games[index] = updated;
  writeMockGames(games);
  return { success: true, changed: true, previous };
};

export const mockResetGameFields = (
  gameId: number,
  fields: string[],
): SourceActionResponse => {
  const games = readMockGames();
  const index = games.findIndex((item) => item.id === gameId);
  if (index < 0) {
    return { success: false, error: "Game not found", error_code: "game_not_found" };
  }
  const game = games[index];
  if (!game) {
    return { success: false, error: "Game not found", error_code: "game_not_found" };
  }
  const blocked = fields.filter(
    (field) => isLockableField(field) && isFieldLocked(game.metadata_locked, game.locked_fields, field),
  );
  if (blocked.length > 0) {
    return {
      success: false,
      error: coerceMetadataLocked(game.metadata_locked)
        ? "Turn off Lock all metadata before resetting protected fields."
        : "Unlock protected fields before resetting to source values.",
      error_code: "field_locked",
    };
  }
  const previous = snapshotPrevious(game);
  const info = mockGetGameSources(gameId);
  const userSet = info.user_set || {};
  const updated: GameRecord = { ...game };
  const updatedMap = updated as unknown as Record<string, unknown>;
  let changed = false;
  for (const field of fields) {
    if (userSet[field]) {
      updatedMap[field] = userSet[field];
      changed = true;
    }
  }
  games[index] = updated;
  writeMockGames(games);
  return { success: true, changed, previous };
};
