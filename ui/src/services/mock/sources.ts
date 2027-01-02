// SPDX-License-Identifier: GPL-3.0-or-later
import type {
  ListingObservations,
  ApiBasicResponse,
  GameRecord,
  GameSource,
  FieldExplanation,
  GameFieldExplanationsResponse,
  GameSourcesResponse,
  GameSourceListingsResponse,
  GameSourceSummaryResponse,
  ReviewedSourceSuggestion,
  SourceRole,
  SourceSummaryFallback,
  SourceSummaryProvider,
  SourceActionResponse,
  SourceListing,
  SourceListingProvider,
  SourceListingRelation,
  StoreLink,
} from "../api";
import { readMockGames } from "./games";
import { readMockSettings } from "./settings";
import { sourceInUse } from "../../utils/gameSources.ts";
import { coerceMetadataLocked, isFieldLocked, isLockableField } from "../../utils/metadataLocks.ts";
import { choiceFor, choiceMatches, effectiveOrder, type OrderField } from "../../utils/fieldOrder.ts";
import { readMockFieldOrders, rememberMockFields } from "./fieldPreferences";
import { mockGetGameTracking } from "./tracking";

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

  const ignored = new Set(game.ignored_sources ?? []);
  const links = game.links ?? [];
  const enabledSites = new Set(links.filter(link => !ignored.has(`${link.source}:${link.id}`)).map(link => link.source));
  for (const link of links) {
    if (!(link.source in DISPLAY_NAMES) || seenSites.has(link.source)) continue;
    if (enabledSites.has(link.source) && ignored.has(`${link.source}:${link.id}`)) continue;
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

type MockReason = FieldExplanation["reason"];

/** The winning entry of one field: the game's choice, its explicit primary, the field order, then built-in. */
const mockWinner = (
  game: GameRecord,
  active: MockSourceEntry[],
  field: string,
  storedPrimary: string,
): [MockSourceEntry | undefined, MockReason] => {
  const choice = game.metadata_field_choices?.[field] ?? "";
  const userOrder = readMockFieldOrders()[field as OrderField] ?? [];
  const has = (entry: MockSourceEntry) => !!(entry.values[field as (typeof RESOLVED_FIELDS)[number]] ?? "").trim();
  const slots: [MockSourceEntry | undefined, MockReason][] = [
    [active.find((entry) => has(entry) && choiceMatches(choice, entry.site, entry.external_id)), "selected"],
    [active.find((entry) => has(entry) && !!storedPrimary && entry.site === storedPrimary), "inherited"],
    ...userOrder.map((site): [MockSourceEntry | undefined, MockReason] => [
      active.find((entry) => has(entry) && entry.site === site),
      "ordered",
    ]),
    [active.find(has), "automatic"],
  ];
  const found = slots.find(([entry]) => entry !== undefined);
  return found ?? [undefined, "automatic"];
};

const snapshotPrevious = (game: GameRecord): Record<string, unknown> => {
  const prev: Record<string, unknown> = {
    thread_details_baseline: null,
    primary_source: game.primary_source || "",
    ignored_sources: Array.isArray(game.ignored_sources)
      ? [...game.ignored_sources]
      : [],
    source_listings: game.source_listings ? { ...game.source_listings } : (game.source_listings ?? null),
  };
  for (const field of RESOLVED_FIELDS) {
    prev[field] = (game as unknown as Record<string, unknown>)[field] ?? "";
  }
  return prev;
};

const FORUM_SITES = new Set(["f95", "lc"]);

const MOCK_OBSERVED_AT = "2026-12-02T00:00:00Z";

/**
 * Community evidence of a mock listing, shaped like `catalog_listing_observations`.
 * Sites without evidence give {} (unknown, never "no").
 */
export const mockListingObservations = (site: string, externalId: string): ListingObservations => {
  if (site === "f95") {
    return {
      platforms: ["windows", "linux", "mac"],
      platform_text: "Windows, Linux, Mac",
      release_date: "2025-08-07",
      thread_updated: "2026-11-17",
      censored: "no",
      observed_at: MOCK_OBSERVED_AT,
    };
  }
  if (site === "lc") {
    return {
      platforms: ["windows"],
      platform_text: "Windows",
      release_date: "2025-05-25",
      version_date: "2026-10-13",
      translation: "fan",
      observed_at: MOCK_OBSERVED_AT,
    };
  }
  if (site === "ryuugames") {
    return { original_language: "Japanese", release_date: "2023-07-16", observed_at: MOCK_OBSERVED_AT };
  }
  // Store facts (enrich-store-provider-metadata). A listing an older catalog
  // describes gives {} like before: the store facts are optional.
  if (site === "steam") {
    if (externalId.startsWith("9")) return {};
    return {
      language_support: [
        { language: "English", interface: true, audio: true, subtitles: true },
        { language: "Japanese", interface: false, audio: false, subtitles: true },
      ],
      platforms: ["windows", "linux"],
      publishers: ["Mock Publisher"],
      series: ["Mock Franchise"],
      review_label: "Very Positive",
      review_score: 8,
      review_percent: 91,
      review_count: 1520,
      release_date: "2024-03-01",
      release_precision: "day",
      artwork: {
        header: "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/1/header.jpg",
      },
      observed_at: MOCK_OBSERVED_AT,
    };
  }
  if (site === "dlsite") {
    if (!externalId.toUpperCase().startsWith("RJ01")) return {};
    return {
      languages: ["Japanese", "English"],
      platforms: ["windows"],
      series: ["Mock series"],
      creators: { scenario: ["Writer A"], voice: ["Voice B", "Voice C"] },
      editions: [
        { product_id: externalId, label: "PC edition", languages: ["Japanese", "English"] },
        { product_id: "RJ01999999", label: "Android edition", languages: ["Japanese"] },
      ],
      translation_role: "original",
      translations: ["RJ01888888"],
      release_date: "2026-11-24",
      listing_updated: "2026-11-28",
      file_date: "2026-11-24",
      file_type: "EXE",
      file_size: 297419373,
      observed_at: MOCK_OBSERVED_AT,
    };
  }
  // VNDB work and release evidence (enrich-vndb-metadata). "v9…" is a VN an
  // older catalog describes; an ID ending in 7 has a linked DLsite release.
  if (site === "vndb") {
    if (externalId.startsWith("v9")) return {};
    // "…8": a cover nobody rated, and no optional data (no releases or screenshots).
    if (externalId.endsWith("8")) {
      return {
        aliases: ["Unrated Mock VN"],
        cover: { content: "unclassified" },
        length: { category: 2 },
        attribution: "VNDB (vndb.org), Open Database License",
        observed_at: MOCK_OBSERVED_AT,
      };
    }
    const linked = externalId.endsWith("7");
    return {
      aliases: ["Mock VN"],
      titles: [
        { lang: "ja", title: "モックVN", latin: "Mokku VN", official: true, main: true },
        { lang: "en", title: "Mock VN", official: true, main: false },
        { lang: "zh-Hans", title: "模拟", official: false, main: false },
      ],
      platforms: ["windows"],
      platform_codes: ["win", "psp"],
      length: { category: 4, minutes: 1860, votes: 214 },
      relations: [{ vn_id: "v18", relation: "seq", official: true }],
      cover: { content: "safe", width: 256, height: 360 },
      screenshot_content: { safe: 6, explicit: 2, unclassified: 1 },
      releases: [
        {
          release_id: "r201",
          title: "Mock VN Trial",
          released: "2019-03-01",
          rtype: "trial",
          minage: 0,
          official: true,
          engine: "Unity",
          languages: [{ lang: "ja", main: true, mtl: false }],
          compatible: false,
        },
        {
          release_id: "r200",
          title: "Mock VN",
          released: "2019-06-01",
          rtype: "complete",
          minage: 18,
          official: true,
          engine: "KiriKiri",
          publishers: ["Mock Publisher"],
          languages: [{ lang: "ja", main: true, mtl: false }],
          image_types: ["pkgfront"],
          compatible: linked,
        },
        {
          release_id: "r202",
          title: "Mock VN English patch",
          released: "2021-01-01",
          rtype: "partial",
          minage: 18,
          patch: true,
          official: false,
          languages: [{ lang: "en", main: true, mtl: true }],
          compatible: false,
        },
      ],
      ...(linked ? { edition: { release_ids: ["r200"], engine: "KiriKiri" } } : {}),
      release_conflicts: {
        engine: [
          { value: "KiriKiri", release_ids: ["r200"] },
          { value: "Unity", release_ids: ["r201"] },
        ],
      },
      releases_observed_at: MOCK_OBSERVED_AT,
      attribution: "VNDB (vndb.org), Open Database License",
      observed_at: MOCK_OBSERVED_AT,
    };
  }
  if (site === "animesharing") {
    const english = externalId.startsWith("20");
    if (externalId.startsWith("19")) return {};
    return {
      upload_language: english ? "English" : "Japanese",
      ...(english ? { title_languages: ["English"] } : {}),
      version: "1.4",
      observed_at: MOCK_OBSERVED_AT,
    };
  }
  return {};
};

interface MockListing {
  site: string;
  external_id: string;
  url: string;
  relation: SourceListingRelation;
  evidence: string;
  language: string;
}

/**
 * Every listing a mock game can show: its own threads and links (several per
 * provider allowed), its catalog partner and, for F95 games, related catalog
 * listings: two Anime-Sharing threads of the partner's work (one English),
 * a bundle thread (ambiguous) and a second F95 thread (compare or Migrate).
 */
const mockListings = (game: GameRecord): MockListing[] => {
  const listings: MockListing[] = [];
  const seen = new Set<string>();
  const add = (listing: MockListing) => {
    const key = `${listing.site}:${listing.external_id}`;
    if (seen.has(key)) return;
    seen.add(key);
    listings.push(listing);
  };
  const f95Id = extractThreadId(game.f95_url);
  const lcId = extractThreadId(game.lc_url);
  if (f95Id) {
    add({ site: "f95", external_id: f95Id, url: game.f95_url || "", relation: "own", evidence: "", language: "" });
  }
  if (lcId) {
    add({ site: "lc", external_id: lcId, url: game.lc_url || "", relation: "own", evidence: "", language: "" });
  }
  for (const link of game.links || []) {
    if (!(link.source in DISPLAY_NAMES) || FORUM_SITES.has(link.source)) continue;
    add({ site: link.source, external_id: link.id, url: link.url, relation: "own", evidence: "", language: "" });
  }
  const hasAnchor = sourceInUse(game, "f95", readMockSettings().effective_sources_off);
  for (const entry of buildMockEntries(game)) {
    if (!hasAnchor || entry.origin !== "group") continue;
    add({ site: entry.site, external_id: entry.external_id, url: entry.url, relation: "partner", evidence: "", language: "" });
  }
  if (f95Id && hasAnchor) {
    const thread = (prefix: string) => `${prefix}${f95Id.slice(-5).padStart(5, "0")}`;
    const asUrl = (id: string) => `https://www.anime-sharing.com/threads/${id}/`;
    add({ site: "animesharing", external_id: thread("21"), url: asUrl(thread("21")), relation: "alternative", evidence: "work_code", language: "Japanese" });
    add({ site: "animesharing", external_id: thread("20"), url: asUrl(thread("20")), relation: "alternative", evidence: "work_code", language: "English" });
    add({ site: "animesharing", external_id: thread("19"), url: asUrl(thread("19")), relation: "ambiguous", evidence: "work_code", language: "" });
    const other = `${f95Id}9`;
    add({ site: "f95", external_id: other, url: `https://f95zone.to/threads/${other}/`, relation: "alternative", evidence: "stated_link", language: "English" });
  }
  listings.sort(
    (a, b) =>
      PROVIDER_ORDER.indexOf(a.site as (typeof PROVIDER_ORDER)[number]) -
        PROVIDER_ORDER.indexOf(b.site as (typeof PROVIDER_ORDER)[number]) ||
      Number(a.relation !== "own") - Number(b.relation !== "own") ||
      a.external_id.localeCompare(b.external_id),
  );
  return listings;
};

const mockListingSelectable = (game: GameRecord, listing: MockListing, off: readonly string[]): boolean => {
  const key = `${listing.site}:${listing.external_id}`;
  return (
    !FORUM_SITES.has(listing.site) &&
    listing.relation !== "ambiguous" &&
    !off.includes(listing.site) &&
    !(game.ignored_sources || []).includes(key)
  );
};

/** The chosen listing of each site that the game can use now. */
const mockEffectiveChoices = (game: GameRecord, off: readonly string[]): Map<string, MockListing> => {
  const effective = new Map<string, MockListing>();
  const choices = game.source_listings ?? {};
  const listings = mockListings(game);
  for (const [site, id] of Object.entries(choices)) {
    const listing = listings.find((item) => item.site === site && item.external_id === id);
    if (listing && mockListingSelectable(game, listing, off)) effective.set(site, listing);
  }
  return effective;
};

export const mockGetGameSourceListings = (gameId: number): GameSourceListingsResponse => {
  const game = readMockGames().find((item) => item.id === gameId);
  if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
  const off = readMockSettings().effective_sources_off;
  const choices = game.source_listings ?? {};
  const effective = mockEffectiveChoices(game, off);
  const shown = new Set(
    (mockGetGameSources(gameId).sources ?? [])
      .filter((source) => !source.turned_off)
      .map((source) => `${source.site}:${source.external_id}`),
  );
  const bySite = new Map<string, SourceListing[]>();
  for (const listing of mockListings(game)) {
    if (off.includes(listing.site)) continue;
    const key = `${listing.site}:${listing.external_id}`;
    const own = listing.relation === "own";
    const ignored = (game.ignored_sources ?? []).includes(key) || (own && listing.site === "lc" && game.lc_mode === "off");
    const rows = bySite.get(listing.site) ?? [];
    rows.push({
      ...listing,
      key,
      own,
      ignored,
      selectable: mockListingSelectable(game, listing, off),
      default: shown.has(key),
      chosen: choices[listing.site] === listing.external_id,
      replace_key: FORUM_SITES.has(listing.site) && !own && !ignored && listing.relation !== "ambiguous" ? key : "",
      observations: ignored ? {} : mockListingObservations(listing.site, listing.external_id),
    });
    bySite.set(listing.site, rows);
  }
  const providers: SourceListingProvider[] = PROVIDER_ORDER.filter(site => bySite.has(site) || choices[site]).map(site => ({
    site,
    display_name: DISPLAY_NAMES[site] || site,
    chosen_id: choices[site] ?? "",
    dormant: Boolean(choices[site]) && !effective.has(site),
    listings: bySite.get(site) ?? [],
  }));
  return { success: true, game_id: gameId, providers };
};

export const mockSetGameSourceListing = (
  gameId: number,
  site: string,
  externalId: string,
): SourceActionResponse => {
  const games = readMockGames();
  const index = games.findIndex((item) => item.id === gameId);
  const game = games[index];
  if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
  const normalized = site.trim().toLowerCase();
  if (FORUM_SITES.has(normalized)) {
    return { success: false, error: "Use \"Replace thread…\" to change this game's thread", error_code: "needs_replacement" };
  }
  const id = externalId.trim();
  const off = readMockSettings().effective_sources_off;
  if (id) {
    const listing = mockListings(game).find((item) => item.site === normalized && item.external_id === id);
    if (!listing || !mockListingSelectable(game, listing, off)) {
      return { success: false, error: "This listing cannot be used for this game now", error_code: "not_eligible" };
    }
  }
  const previous = snapshotPrevious(game);
  const choices = { ...(game.source_listings ?? {}) };
  if (id) choices[normalized] = id;
  else delete choices[normalized];
  const changed = JSON.stringify(choices) !== JSON.stringify(game.source_listings ?? {});
  if (changed) games[index] = { ...game, source_listings: choices };
  writeMockGames(games);
  return { success: true, changed, previous };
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
  // A chosen listing is the site's source; it only supplies values.
  for (const [site, listing] of mockEffectiveChoices(game, off)) {
    const chosenEntry: MockSourceEntry = {
      site,
      external_id: listing.external_id,
      url: listing.url,
      origin: listing.relation === "own" ? "own" : "group",
      values: { title: `${stableBaseTitle(game)}${listing.language ? ` (${listing.language})` : ""}` },
    };
    const at = visibleEntries.findIndex((entry) => entry.site === site);
    if (at >= 0) visibleEntries.splice(at, 1, chosenEntry);
    else visibleEntries.push(chosenEntry);
  }
  visibleEntries.sort(
    (a, b) =>
      PROVIDER_ORDER.indexOf(a.site as (typeof PROVIDER_ORDER)[number]) -
      PROVIDER_ORDER.indexOf(b.site as (typeof PROVIDER_ORDER)[number]),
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

  const userSet: Record<string, string> = {};
  const gameMap = game as unknown as Record<string, unknown>;
  const copied = new Set(game.metadata_personal_fields ?? []);
  for (const field of RESOLVED_FIELDS) {
    const [winner] = mockWinner(game, activeEntries, field, storedPrimary);
    const sourceVal = (winner?.values[field] ?? "").trim();
    const storedVal = String(gameMap[field] ?? "").trim();
    if (sourceVal && (storedVal !== sourceVal || copied.has(field))) {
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
    observations: ignored || turnedOff(entry) ? {} : mockListingObservations(entry.site, entry.external_id),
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
  const orders = readMockFieldOrders();
  const off = readMockSettings().effective_sources_off;
  const choices = game.metadata_field_choices ?? {};
  const copied = new Set(game.metadata_personal_fields ?? []);
  const fields: FieldExplanation[] = RESOLVED_FIELDS.map((field) => {
    const current = String(gameMap[field] ?? "").trim();
    const choice = choices[field] ?? "";
    const order = effectiveOrder(field as OrderField, orders[field as OrderField] ?? []);
    const has = (entry: MockSourceEntry) => !!(entry.values[field] ?? "").trim();
    const [winner, winnerReason] = mockWinner(game, active, field, storedPrimary);
    const candidates = active
      .filter(has)
      .map((entry) => ({
        site: entry.site,
        external_id: entry.external_id,
        display_name: DISPLAY_NAMES[entry.site] || entry.site,
        value: (entry.values[field] ?? "").trim(),
        rating_count: field === "rating" ? entry.values.rating_count ?? null : null,
        path: "catalog" as const,
        observed_at: MOCK_OBSERVED_AT,
        choice: choiceFor(entry.site, entry.external_id),
      }));
    const locked = isLockableField(field) && isFieldLocked(game.metadata_locked, game.locked_fields, field);
    // A choice of a site off on this device is kept but never named.
    const hidden = !!choice && off.includes(choice.split(":")[0] ?? "");
    const extra = {
      choice: hidden ? "" : choice,
      dormant: hidden ? "" : choice && winnerReason !== "selected" ? choice : "",
      dormant_policy: hidden,
      personal: copied.has(field),
      user_set: field in userSet,
      locked,
      order,
      candidates,
    };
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
        ...extra,
      };
    }
    const candidate = (winner.values[field] ?? "").trim();
    const protectedField = locked || field in userSet;
    return {
      field,
      reason: protectedField ? "protected" : winnerReason,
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
      ...extra,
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

/** Same payload shape as `get_game_source_summary`; reads mock data only. */
export const mockGetGameSourceSummary = (gameId: number): GameSourceSummaryResponse => {
  const sources = mockGetGameSources(gameId);
  if (!sources.success) return sources;
  const explained = mockGetGameFieldExplanations(gameId);
  const listings = mockGetGameSourceListings(gameId);
  const tracking = mockGetGameTracking(gameId);
  const off = readMockSettings().effective_sources_off;
  const fields = explained.fields ?? [];
  const fieldsBySite = new Map<string, string[]>();
  for (const item of fields) {
    if (!item.site || item.reason === "protected") continue;
    fieldsBySite.set(item.site, [...(fieldsBySite.get(item.site) ?? []), item.field]);
  }
  const versionSite = tracking.roles?.version.site ?? "";
  const statusSite = tracking.roles?.status.site ?? "";
  const providers: SourceSummaryProvider[] = (sources.sources ?? []).map((row) => {
    const own = row.turned_off ? [] : fieldsBySite.get(row.site) ?? [];
    const roles: SourceRole[] = [];
    if (!row.turned_off) {
      if (row.primary) roles.push("primary");
      if (own.some((field) => field !== "cover_image_path" && field !== "rating")) roles.push("details");
      if (own.includes("cover_image_path")) roles.push("cover");
      if (own.includes("rating")) roles.push("rating");
      if (versionSite === row.site) roles.push("version");
      if (statusSite === row.site) roles.push("status");
    }
    const usable = (listings.providers ?? [])
      .find((provider) => provider.site === row.site)
      ?.listings.filter((listing) => !listing.ignored).length ?? 0;
    return {
      site: row.site,
      display_name: row.display_name,
      external_id: row.external_id,
      url: row.url,
      origin: row.origin === "group" ? "group" : "own",
      primary: row.primary,
      turned_off: !!row.turned_off,
      site_off: !!row.site_off,
      rating: row.rating,
      roles,
      fields: own,
      alternates: Math.max(0, usable - 1),
      attachable: !!row.attachable,
    };
  });
  const fallbacks: SourceSummaryFallback[] = fields
    .filter((item) => !!item.dormant || !!item.dormant_policy)
    .map((item) => {
      const chosen = (item.dormant ?? "").split(":")[0] ?? "";
      const hidden = !!item.dormant_policy || off.includes(chosen) || !DISPLAY_NAMES[chosen];
      return {
        field: item.field,
        reason: hidden ? "policy" : "no_value",
        choice_name: hidden ? "" : DISPLAY_NAMES[chosen] ?? chosen,
        site: item.site,
        display_name: item.display_name,
      };
    });
  return {
    success: true,
    game_id: gameId,
    catalog: readMockSettings().catalog_enabled ? "ready" : "missing",
    effective_primary: sources.effective_primary ?? "",
    primary_explicit: sources.primary_explicit ?? false,
    providers,
    ignored_count: (sources.ignored_sources ?? []).length,
    fallbacks,
    suggestions: mockReviewedSuggestions(gameId),
  };
};

/** The mock review token: it changes when the game's own sources change. */
const mockSuggestionRevision = (game: GameRecord, site: string, externalId: string): string =>
  `mock:${site}:${externalId}:${game.f95_url ?? ""}:${game.lc_url ?? ""}:${(game.links ?? []).map((link) => `${link.source}:${link.id}`).join(",")}`;

const mockReviewedSuggestions = (gameId: number): ReviewedSourceSuggestion[] => {
  const game = readMockGames().find((item) => item.id === gameId);
  if (!game) return [];
  if (game.match_excluded) return [];
  const off = readMockSettings().effective_sources_off;
  const held = new Set(buildMockEntries(game).filter(entry => entry.origin === "own").map(entry => entry.site));
  return (game.source_suggestions ?? []).filter(item =>
    !off.includes(item.site) && !held.has(item.site) &&
    !game.ignored_sources?.includes(`${item.site}:${item.external_id}`),
  ).map((item) => ({
    ...item,
    revision: mockSuggestionRevision(game, item.site, item.external_id),
  }));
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
  revision = "",
): ApiBasicResponse => {
  const games = readMockGames();
  const index = games.findIndex((item) => item.id === gameId);
  const game = games[index];
  if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
  if (revision && !mockReviewedSuggestions(gameId).some(item =>
    item.site === site && item.external_id === externalId && item.revision === revision,
  )) {
    return { success: false, error: "This suggestion is no longer current", error_code: "stale" };
  }
  const entry = buildMockEntries(game).find(
    (item) => item.origin === "group" && item.site === site && item.external_id === externalId,
  );
  const url = entry?.url ?? (revision && site === "f95" ? `https://f95zone.to/threads/${externalId}/` : "");
  if (!url) {
    return { success: false, error: "This source is not a catalog partner of the game", error_code: "not_eligible" };
  }
  const updated: GameRecord =
    site === "f95"
      ? { ...game, f95_url: url }
      : site === "lc"
        ? { ...game, lc_url: url }
        : { ...game, links: [...(game.links ?? []), { source: site as StoreLink["source"], id: externalId, url }] };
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
  const info = mockGetGameSources(gameId);
  const userSet = info.user_set || {};
  const copied = game.metadata_personal_fields ?? [];
  const updated: GameRecord = {
    ...game,
    metadata_personal_fields: copied.filter((field) => !fields.includes(field)),
  };
  const updatedMap = updated as unknown as Record<string, unknown>;
  let changed = copied.some((field) => fields.includes(field));
  for (const field of fields) {
    if (userSet[field]) {
      updatedMap[field] = userSet[field];
      changed = true;
    }
  }
  games[index] = updated;
  writeMockGames(games);
  return { success: true, changed, previous: rememberMockFields(game, updated, fields) };
};
