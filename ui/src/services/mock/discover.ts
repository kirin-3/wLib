// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mocks for the Discover page (get_discover_status,
// get_discover_filters, search_discover, get_discover_game,
// get_discover_screenshots, add_discover_game, discard_discover_game).
//
// The mock catalog is generated: 240 games over the five sites, so paging,
// filters and sorts can be tried. Set localStorage "wlib-mock-discover" to
// "building" to see the loading state, and "wlib-mock-discover-languages" to
// "none" for a catalog without languages. The Hidden list (discoverHidden.ts), the
// taste of "For you" (discoverTaste.ts) and the new games (discoverSeen.ts) have
// their own mocks.
import { isInstalled, isWishlisted } from "../../utils/ownership";
import type {
  AppliedGameMatch,
  DiscoverCard,
  DiscoverGameDetails,
  DiscoverQuery,
  DiscoverSite,
  DiscoverStatus,
  GameMatchCandidate,
  GameMatchConflict,
  GameMatchIdentity,
  GameMatchMode,
  GameMatchNameInput,
  GameMatchReason,
  GameMatchResult,
  GameRecord,
  SourceBenefit,
  MatchReviewApproveItem,
  MatchReviewFailure,
  MatchReviewRow,
  StoreLink,
} from "../api";
import { downloadSites } from "../../utils/lewdcorner.ts";
import { developerKey } from "../../utils/discoverView.ts";
import { migrationSkip, sourceInUse } from "../../utils/gameSources.ts";
import { readMockGames } from "./games.ts";
import { classifyMockManualLink } from "./siteLinks.ts";
import { readMockSettings } from "./settings.ts";
import { mockDlsiteAccount } from "./dlsiteAccount.ts";
import { MockDiscoverHidden } from "./discoverHidden.ts";
import { MockDiscoverTaste } from "./discoverTaste.ts";
import { mockAdded, mockAddedAt, respondMockSeen } from "./discoverSeen.ts";

const SITES: DiscoverSite[] = ["f95", "lc", "dlsite", "vndb", "ryuugames", "steam", "itch", "animesharing"];
const SITE_NAMES: Record<DiscoverSite, string> = {
  f95: "F95Zone", lc: "LewdCorner", dlsite: "DLsite", vndb: "VNDB", ryuugames: "Ryuugames",
  steam: "Steam", itch: "itch.io", animesharing: "Anime-Sharing",
};
const TAGS = [
  "big tits", "sandbox", "male protagonist", "romance", "fantasy", "corruption", "harem", "3dcg",
  "animated", "vaginal sex", "oral sex", "female protagonist", "monster girl", "milf", "voyeurism", "humor",
  "adventure", "drama", "slice of life", "school setting", "rpg", "turn based combat", "management", "dating sim",
  "sci-fi", "horror", "mystery", "netorare", "cheating", "teasing", "handjob", "groping",
  "superpowers", "magic", "graphic violence", "2dcg", "pixel art", "point & click", "visual novel", "multiple endings",
];
const ENGINES = ["Ren'Py", "Unity", "RPGM", "HTML", "Others"];
// A few common languages and many rare ones, like the real catalog.
const LANGUAGES = [
  "English", "Japanese", "Chinese", "Korean", "Spanish", "Russian", "German", "French", "Portuguese", "Italian", "Polish",
  "Turkish", "Czech", "Hungarian",
];
const STATUSES: DiscoverStatus[] = ["ongoing", "completed", "onhold", "abandoned"];
const WORDS = ["Echo", "Summer", "Night", "Academy", "Witch", "Island", "Lust", "Dream", "Shadow", "Garden", "Royal", "Star"];
const PAGE = 120;

interface MockEntry extends DiscoverCard {
  tags: string[];
  /** Empty: the language is unknown. */
  languages: string[];
}

const keyTag = (name: string): string => name.toLowerCase().replace(/[^a-z0-9]/g, "");

const buildCatalog = (): MockEntry[] => {
  const games: MockEntry[] = [];
  for (let i = 0; i < 240; i += 1) {
    const sites = SITES.filter((_site, index) => (i + index) % (index + 2) === 0);
    if (!sites.length) sites.push(SITES[i % SITES.length]!);
    const thread = sites.includes("f95") || sites.includes("lc");
    const f95 = sites.includes("f95");
    const title = `${WORDS[i % WORDS.length]} ${WORDS[(i * 7 + 3) % WORDS.length]} ${i + 1}`;
    // Every seventh F95 game has no review count yet, like most of the real catalog.
    const ratingCount = f95 && i % 7 !== 3 ? (i * 37) % 900 : 0;
    const rating = f95 ? 2.5 + ((i * 13) % 25) / 10 : null;
    games.push({
      key: `${sites[0]}:${1000 + i}`,
      title,
      developer: `Studio ${String.fromCharCode(65 + (i % 26))}`,
      version: thread ? `v0.${i % 9}.${i % 4}` : "",
      version_site: thread ? (f95 ? "f95" : "lc") : "",
      // LC-first games have no cover but have screenshots; VNDB-first games
      // that are on no thread site have neither.
      cover_url: sites[0] === "lc" || (sites[0] === "vndb" && !thread) ? "" : `https://picsum.photos/seed/wlib-discover-${i}/600/340`,
      sites,
      f95_id: f95 ? 100000 + i : null,
      lc_id: sites.includes("lc") ? 50000 + i : null,
      lc_tier: sites.includes("lc") ? (i % 5 === 0 ? "Premium" : "Free") : "",
      dlsite_id: sites.includes("dlsite") ? `RJ0${String(1200000 + i)}` : "",
      vndb_id: sites.includes("vndb") ? `v${7000 + i}` : "",
      ryuu_id: sites.includes("ryuugames") ? 300 + i : null,
      steam_id: sites.includes("steam") ? 2_000_000 + i : null,
      itch_id: sites.includes("itch") ? `studio-${i}/game-${i}` : "",
      animesharing_id: sites.includes("animesharing") ? 2_100_000 + i : null,
      status: thread ? STATUSES[i % STATUSES.length]! : "",
      engine: thread ? ENGINES[i % ENGINES.length]! : "",
      rating,
      rating_count: f95 ? ratingCount : null,
      wrating: rating !== null && ratingCount > 0 ? (ratingCount * rating + 25 * 3.2) / (ratingCount + 25) : null,
      score: rating !== null && ratingCount > 0 ? (ratingCount * rating + 25 * 3.2) / (ratingCount + 25) : rating,
      released_at: `20${String(10 + (i % 16)).padStart(2, "0")}-${String((i % 12) + 1).padStart(2, "0")}-15`,
      updated_ts: 1_790_000_000 - i * 86_400,
      added_at: mockAddedAt(i),
      library: null,
      tags: thread ? TAGS.filter((_tag, index) => (i + index) % (3 + (index % 7)) === 0) : [],
      // A game that is only on itch.io has no language, as in the real catalog.
      languages: i % 11 === 4 || sites.every((site) => site === "itch")
        ? []
        : LANGUAGES.filter((_name, index) => (index === 0 ? i % 2 === 0 : (i + index) % (index * 3 + 1) === 0)),
    });
  }
  return games;
};

const CATALOG = buildCatalog();
const mockLanguages = (entry: MockEntry): string[] =>
  localStorage.getItem("wlib-mock-discover-languages") === "none" ? [] : entry.languages;

interface MockMatchCatalogItem {
  key: string;
  title: string;
  version?: string;
  aliases?: string[];
  f95_id: number | null;
  lc_id: number | null;
  lc_tier?: string;
  dlsite_ids?: string[];
  steam_id?: number | null;
  developer?: string;
  engine?: string;
}

const MATCH_CATALOG: MockMatchCatalogItem[] = [
  {
    key: "g:celsector",
    title: "CelSector",
    version: "v0.9.1",
    f95_id: 184321,
    lc_id: 24510,
    steam_id: 2901100,
  },
  {
    key: "g:eternum",
    title: "Eternum",
    version: "v1.03",
    f95_id: 94189,
    lc_id: 12004,
  },
  {
    key: "g:summertime",
    title: "Summertime Saga",
    version: "v0.21.5",
    f95_id: 2777,
    lc_id: 1091,
  },
  {
    key: "g:beingadik",
    title: "Being a DIK",
    version: "Ep.3 v0.5",
    f95_id: 41008,
    lc_id: 4990,
    steam_id: 1126320,
  },
  {
    key: "g:quest1",
    title: "Quest of Shadows",
    version: "Ep.3 v0.5",
    f95_id: 210001,
    lc_id: null,
  },
  {
    key: "g:quest2",
    title: "Quest for Glory",
    version: "v1.03",
    f95_id: 210002,
    lc_id: 31002,
  },
  {
    key: "g:quest3",
    title: "Quest Chronicles",
    version: "v1.02 Final",
    f95_id: 210003,
    lc_id: null,
  },
  {
    key: "g:rj_demo",
    title: "RJ Demo Work",
    version: "v1.1",
    f95_id: 210099,
    lc_id: 31099,
    dlsite_ids: ["RJ01077714"],
  },
];

const squashName = (text: string): string =>
  text
    .normalize("NFKD")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "");

const extractVersion = (raw: string): string => {
  const m = /[-_ ]+v?(\d+(?:\.\d+)+)(?:[-_ ].*)?$/i.exec(raw.trim());
  return m?.[1] ?? "";
};

const cleanQueryName = (raw: string): { title: string; version: string } => {
  const version = extractVersion(raw);
  const stripped = raw
    .replace(/\[[^\]]*\]|\([^)]*\)|【[^】]*】/g, " ")
    .replace(/[-_ .]+(pc|win(dows)?(64|32)?|linux|mac|x64|x86)$/i, "")
    .replace(/[-_ ]+v?\d+(?:\.\d+)+.*$/i, "")
    .replace(/_/g, " ")
    .trim();
  return { title: stripped, version };
};

const diceScore = (a: string, b: string): number => {
  if (!a || !b) return 0;
  if (a === b) return 1;
  if (a.length < 2 || b.length < 2) return 0;
  const counts = new Map<string, number>();
  for (let i = 0; i < a.length - 1; i++) {
    const pair = a.slice(i, i + 2);
    counts.set(pair, (counts.get(pair) ?? 0) + 1);
  }
  let overlap = 0;
  for (let i = 0; i < b.length - 1; i++) {
    const pair = b.slice(i, i + 2);
    const n = counts.get(pair) ?? 0;
    if (n > 0) {
      overlap++;
      counts.set(pair, n - 1);
    }
  }
  const dice = (2 * overlap) / (a.length - 1 + b.length - 1);
  if (a.startsWith(b) || b.startsWith(a)) return Math.max(dice, 0.85);
  return dice;
};

const GENERIC_FOLDERS = new Set(["game", "bin", "x64", "x86", "windows", "linux", "www", "data"]);

const folderForExe = (exePath: string): string => {
  const parts = exePath.split(/[/\\]/).filter(Boolean);
  for (let i = parts.length - 2; i >= 0; i--) {
    const part = parts[i] ?? "";
    if (!GENERIC_FOLDERS.has(part.toLowerCase())) return part;
  }
  return "";
};

const findMockConflict = (
  f95Url: string,
  lcUrl: string,
  candidateLinks: StoreLink[],
  games: GameRecord[],
  excludeId?: number,
): GameMatchConflict | null => {
  const f95Id = threadId(f95Url, /f95zone\.to\/threads\/(?:[^/]*\.)?(\d+)/);
  const lcId = threadId(lcUrl, /lewdcorner\.com\/threads\/(?:[^/]*\.)?(\d+)/);
  for (const game of games) {
    if (excludeId !== undefined && game.id === excludeId) continue;
    if (f95Id && threadId(game.f95_url, /f95zone\.to\/threads\/(?:[^/]*\.)?(\d+)/) === f95Id) {
      return { id: game.id, title: game.title };
    }
    if (lcId && threadId(game.lc_url, /lewdcorner\.com\/threads\/(?:[^/]*\.)?(\d+)/) === lcId) {
      return { id: game.id, title: game.title };
    }
    for (const link of candidateLinks) {
      if ((game.links || []).some((existing) => existing.source === link.source && existing.id === link.id)) {
        return { id: game.id, title: game.title };
      }
    }
  }
  return null;
};

const buildMockCandidate = (
  item: MockMatchCatalogItem,
  score: number,
  games: GameRecord[],
  lcEnabled: boolean,
  excludeId?: number,
  supplied?: string,
): GameMatchCandidate | null => {
  const f95_url = item.f95_id !== null ? `https://f95zone.to/threads/${item.f95_id}/` : "";
  const lc_url = item.lc_id !== null && lcEnabled ? `https://lewdcorner.com/threads/${item.lc_id}/` : "";
  const itemLinks: StoreLink[] = [
    ...(item.dlsite_ids ?? []).map((id) => ({
      source: "dlsite" as const,
      id,
      url: `https://www.dlsite.com/maniax/work/=/product_id/${id}.html`,
    })),
    ...(item.steam_id != null
      ? [{ source: "steam" as const, id: String(item.steam_id), url: `https://store.steampowered.com/app/${item.steam_id}/` }]
      : []),
  ];
  if (!f95_url && !lc_url && !itemLinks.length) return null;
  const sites = [
    ...(f95_url ? ["f95"] : []),
    ...(lc_url ? ["lc"] : []),
    ...Array.from(new Set(itemLinks.map((l) => l.source))),
  ];
  const identities: GameMatchIdentity[] = [
    ...(f95_url ? [{ key: `f95:${item.f95_id}`, site: "f95", id: String(item.f95_id), url: f95_url }] : []),
    ...(lc_url ? [{ key: `lc:${item.lc_id}`, site: "lc", id: String(item.lc_id), url: lc_url }] : []),
    ...itemLinks.map((link) => ({ key: `${link.source}:${link.id}`, site: link.source, id: link.id, url: link.url })),
  ];
  const exceptOwn = identities.filter(
    (identity) => !ownSites.has(identity.site) || preferSites.has(identity.site),
  );
  const selected =
    exceptOwn.find((identity) => preferSites.has(identity.site))?.key ??
    exceptOwn.find((identity) => identity.key === supplied)?.key ??
    exceptOwn[0]?.key ??
    "";
  return {
    key: item.key,
    title: item.title,
    version: item.version ?? "",
    source_versions: Object.fromEntries(sites.filter(site => site === "f95" || site === "lc").map(site => [site, item.version ?? ""])),
    developer: item.developer ?? "",
    engine: item.engine ?? "",
    sites,
    score: Math.round(score * 10000) / 10000,
    f95_url,
    lc_url,
    links: itemLinks,
    identities,
    selected,
    evidence: supplied ? "id" : score >= 1 ? "name" : "similar_name",
    conflict: findMockConflict(f95_url, lc_url, itemLinks, games, excludeId),
  };
};

/** Every identity of a mock catalog group, as a rejection stores them. */
const mockGroupKeys = (item: MockMatchCatalogItem): string[] => [
  ...(item.f95_id !== null ? [`f95:${item.f95_id}`] : []),
  ...(item.lc_id !== null ? [`lc:${item.lc_id}`] : []),
  ...(item.dlsite_ids ?? []).map((id) => `dlsite:${id}`),
  ...(item.steam_id != null ? [`steam:${item.steam_id}`] : []),
];

const isReviewEligible = (game: GameRecord): boolean =>
  !(game.f95_url || "").trim() &&
  !(game.lc_url || "").trim() &&
  !(game.links ?? []).length &&
  !game.match_excluded;

const reviewRevision = (game: GameRecord): string =>
  JSON.stringify([
    game.title || "",
    game.exe_path || "",
    game.f95_url || "",
    game.lc_url || "",
    (game.links ?? []).map((link) => `${link.source}:${link.id}`).sort(),
    Boolean(game.match_excluded),
    [...(game.match_rejections ?? [])].map((key) => key.toLowerCase()).sort(),
  ]);

const needsLcPlus = { available: false, reason: "Needs LC Plus", download_code: "lc_plus" } as const;

// The backend's `_download_state()`: the identities whose providers offer a
// build, both forum threads or else the first other one. A DLsite work counts while the mock account is connected and has
// read purchases ("wlib-mock-dlsite", "wlib-mock-dlsite-purchases").
const mockDownloadState = (
  entry: { lc_tier?: string | null },
  identities: readonly { key: string; site: string }[],
  record?: GameRecord,
): DiscoverGameDetails["download"] => {
  const settings = readMockSettings();
  if (record) {
    const tier = record.lc_catalog_tier || entry.lc_tier || "";
    const [option] = downloadSites(record, { lc_plus: settings.lc_plus, sites_off: settings.effective_sources_off }, tier);
    if (option) return { available: true, reason: "", site: option.site };
    const needsPlus = sourceInUse(record, "lc", settings.effective_sources_off) && tier.toLowerCase() === "premium" && !settings.lc_plus;
    return needsPlus ? needsLcPlus : { available: false, reason: "" };
  }
  const account = mockDlsiteAccount();
  let needsPlus = false;
  const offered: { key: string; site: string }[] = [];
  for (const identity of identities) {
    if (settings.effective_sources_off.includes(identity.site)) continue;
    if (identity.site === "lc" && entry.lc_tier === "Premium" && !settings.lc_plus) {
      needsPlus = true;
      continue;
    }
    if (identity.site === "dlsite" && !(account.connected && account.purchases > 0)) continue;
    if (!["f95", "lc", "dlsite", "ryuugames"].includes(identity.site)) continue;
    offered.push(identity);
  }
  const threads = offered.filter((identity) => identity.site === "f95" || identity.site === "lc");
  const saved = threads.length ? threads : offered.slice(0, 1);
  const [first] = saved;
  if (!first) return needsPlus ? needsLcPlus : { available: false, reason: "" };
  return { available: true, reason: "", site: first.site, identities: saved.map((identity) => identity.key) };
};

// The backend's rule (`core/sources/issues.py` `addition_benefits()`), kept
// simple: what each identity on an empty site would add to the game.
const annotateMockAdditions = (
  game: GameRecord,
  held: ReadonlySet<string>,
  row: GameMatchResult,
): boolean => {
  const hasThread = held.has("f95") || held.has("lc");
  let any = false;
  for (const candidate of row.candidates) {
    const benefits: Record<string, SourceBenefit[]> = {};
    for (const identity of candidate.identities ?? []) {
      if (held.has(identity.site)) continue;
      const found: SourceBenefit[] = [];
      if ((identity.site === "f95" || identity.site === "lc") && !hasThread) {
        found.push("version", "status", "build");
      } else if (identity.site === "ryuugames" && !hasThread) {
        found.push("version", "build");
      } else if (identity.site === "vndb" && !held.has("vndb")) {
        found.push("status");
      }
      if (!held.size && !game.cover_image_path) found.push("artwork");
      if (found.length) benefits[identity.key] = found;
    }
    candidate.benefits = benefits;
    candidate.useful = !candidate.conflict && Object.keys(benefits).length > 0;
    if (row.match?.key === candidate.key) row.match = candidate;
    // A candidate another game owns still goes to review, so the conflict shows.
    any ||= Object.keys(benefits).length > 0;
  }
  return any;
};


// The sites of the game being matched, and a site a Replace row replaces;
// set around one `match_library_games` row.
let ownSites = new Set<string>();
let preferSites = new Set<string>();

const allMockMatchItems = (): MockMatchCatalogItem[] => {
  let extra: MockMatchCatalogItem[] = [];
  try {
    const raw = localStorage.getItem("wlib-mock-migrate-catalog");
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      if (Array.isArray(parsed)) extra = parsed as MockMatchCatalogItem[];
    }
  } catch {
    extra = [];
  }
  const off = readMockSettings().effective_sources_off;
  const items: MockMatchCatalogItem[] = [
    ...extra,
    ...MATCH_CATALOG,
    // Every enabled catalog group takes part, store-only works included.
    ...CATALOG.map((e) => ({
      key: e.key,
      title: e.title,
      version: e.version,
      f95_id: e.f95_id,
      lc_id: e.lc_id,
      lc_tier: e.lc_tier,
      dlsite_ids: e.dlsite_id ? [e.dlsite_id] : [],
      steam_id: e.steam_id,
      developer: e.developer,
      engine: e.engine,
    })),
  ];
  if (!off.length) return items;
  return items.map(item => ({
    ...item,
    f95_id: off.includes("f95") ? null : item.f95_id,
    lc_id: off.includes("lc") ? null : item.lc_id,
    steam_id: off.includes("steam") ? null : item.steam_id ?? null,
    dlsite_ids: off.includes("dlsite") ? [] : item.dlsite_ids ?? [],
  })).filter(item => item.f95_id !== null || item.lc_id !== null || item.steam_id !== null || item.dlsite_ids.length);
};

export function validateMockAddMatch(proposal: unknown, games: GameRecord[]) {
  const settings = readMockSettings();
  const data = proposal as Partial<{ key: string; selected: unknown[] }> | null;
  const item = allMockMatchItems().find(entry => entry.key === data?.key);
  const candidate = item && buildMockCandidate(item, 1, games, settings.lc_enabled);
  if (!settings.catalog_enabled || !candidate || !Array.isArray(data?.selected) ||
      !data.selected.length || !data.selected.every(key => candidate.identities?.some(
        identity => identity.key === key && !settings.effective_sources_off.includes(identity.site),
      ))) {
    return {success: false, error_code: "stale_match", error: "This catalog match changed. Remove the suggested links or match again."};
  }
  if (candidate.conflict) {
    return {success: false, error_code: "conflict", error: `Already in your library as ${candidate.conflict.title}`, conflict: candidate.conflict};
  }
  return null;
}

const mockMatchOne = (
  name: string,
  folder: string,
  path: string,
  games: GameRecord[],
  lcEnabled: boolean,
  excludeId?: number,
): GameMatchResult => {
  const fromFolder = folder ? cleanQueryName(folder) : { title: "", version: "" };
  const fromName = name ? cleanQueryName(name) : { title: "", version: "" };
  const version = fromFolder.version || fromName.version;
  const items = allMockMatchItems();

  const combined = `${name} ${folder} ${path}`;
  const rjMatch = /(?<![A-Za-z0-9])((?:RJ|RE|VJ|BJ)\d{6}(?:\d{2})?)(?!\d)/i.exec(combined);
  if (rjMatch) {
    const code = rjMatch[1]!.toUpperCase();
    const hits = items
      .filter((item) => (item.dlsite_ids ?? []).includes(code))
      .map((item) => buildMockCandidate(item, 1, games, lcEnabled, excludeId, `dlsite:${code}`))
      .filter((c): c is GameMatchCandidate => c !== null);
    if (hits.length === 1) {
      return { status: "sure", version, match: hits[0]!, candidates: hits, conflict: hits[0]!.conflict };
    }
    if (hits.length > 1) {
      return { status: "unsure", version, match: null, candidates: hits.slice(0, 3), conflict: null, reasons: ["several_ids"] };
    }
  }

  const queries = [fromName.title, fromFolder.title].filter(Boolean);
  let fallback: GameMatchResult = { status: "none", version, match: null, candidates: [], conflict: null };
  for (const rawQuery of queries) {
    const sq = squashName(rawQuery);
    if (!sq) continue;
    const exact = items.filter(
      (item) => squashName(item.title) === sq || (item.aliases ?? []).some((a) => squashName(a) === sq),
    );
    if (exact.length) {
      const built = exact
        .map((item) => buildMockCandidate(item, 1, games, lcEnabled, excludeId))
        .filter((c): c is GameMatchCandidate => c !== null);
      if (built.length === 1 && sq.length >= 4) {
        return { status: "sure", version, match: built[0]!, candidates: built, conflict: built[0]!.conflict };
      }
      if (built.length) {
        const reasons: GameMatchReason[] = sq.length < 4 ? ["short_name"] : ["tie"];
        if (built.length > 3) reasons.push("more_candidates");
        fallback = { status: "unsure", version, match: null, candidates: built.slice(0, 3), conflict: null, reasons };
        continue;
      }
    }
    const scored = items
      .map((item) => ({ item, score: diceScore(sq, squashName(item.title)) }))
      .filter((entry) => entry.score >= 0.55)
      .sort((a, b) => b.score - a.score || a.item.title.localeCompare(b.item.title));
    const built = scored
      .slice(0, 3)
      .map((entry) => buildMockCandidate(entry.item, entry.score, games, lcEnabled, excludeId))
      .filter((c): c is GameMatchCandidate => c !== null);
    if (!built.length) continue;
    const best = built[0]!;
    const second = built[1];
    if (sq.length >= 4 && best.score >= 0.92 - 1e-9 && (!second || best.score - second.score >= 0.1 - 1e-9)) {
      return { status: "sure", version, match: best, candidates: built, conflict: best.conflict };
    }
    if (!fallback.candidates.length) {
      const reason: GameMatchReason =
        sq.length < 4 ? "short_name" : best.score < 0.92 ? "low_score" : second && second.score === best.score ? "tie" : "close_score";
      fallback = { status: "unsure", version, match: null, candidates: built, conflict: null, reasons: [reason] };
    }
  }
  return fallback;
};

const DLSITE_TITLE = "プレビューのゲーム";
// Every third thread game has an overview long enough to fold (Show more).
const LONG_OVERVIEW = [
  "You move to a quiet coastal town for the summer, to look after your aunt's old guesthouse while she is away.",
  "The guesthouse is falling apart, the money is running out, and the guests who still come each have their own reasons to stay. Fix the rooms, plan the meals and keep the books, or the bank takes the house at the end of the season.",
  "Each guest has a story of their own: the painter who never finishes a canvas, the student hiding from her family, the retired captain who knows more about the town than he says. Spend time with them and their stories change what happens in the town.",
  "This version adds the second month of the season, two new guests, a reworked calendar and many fixes. Saves from older versions are not compatible.",
].join("\n\n");

const normalize = (text: string): string =>
  text.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();

const threadId = (url: unknown, host: RegExp): string => {
  const match = String(url || "").match(host);
  return match ? match[1]! : "";
};

const libraryMark = (entry: DiscoverCard, games: GameRecord[]): DiscoverCard["library"] => {
  const match = games.find((game) =>
    (entry.f95_id !== null && threadId(game.f95_url, /f95zone\.to\/threads\/(?:[^/]*\.)?(\d+)/) === String(entry.f95_id)) ||
    (entry.lc_id !== null && threadId(game.lc_url, /lewdcorner\.com\/threads\/(?:[^/]*\.)?(\d+)/) === String(entry.lc_id)) ||
    (game.links || []).some((link) =>
      (link.source === "dlsite" && link.id === entry.dlsite_id) || (link.source === "vndb" && link.id === entry.vndb_id)));
  if (!match) return null;
  const state = isWishlisted(match) ? "wishlisted" : isInstalled(match) ? "installed" : "in_library";
  return { game_id: match.id, state };
};

// While the mock library is empty, two cards in the first row show the
// "Installed" and "Wishlist" markers. Their game ids are not in the mock
// library, so "Open in library" finds no game there.
const DEMO_MARKS: Record<string, DiscoverCard["library"]> = {
  "f95:1002": { game_id: -1, state: "installed" },
  "f95:1004": { game_id: -2, state: "wishlisted" },
};

const shownMark = (entry: DiscoverCard, games: GameRecord[]): DiscoverCard["library"] =>
  libraryMark(entry, games) ?? (games.length ? null : DEMO_MARKS[entry.key] ?? null);

const card = (entry: MockEntry, games: GameRecord[]): DiscoverCard => {
  const { tags: _tags, languages: _languages, ...rest } = entry;
  return { ...rest, library: shownMark(entry, games) };
};

const SORTS: Record<string, (a: DiscoverCard, b: DiscoverCard) => number> = {
  updated: (a, b) => b.updated_ts - a.updated_ts,
  rating: (a, b) => (b.score ?? -1) - (a.score ?? -1),
  released: (a, b) => b.released_at.localeCompare(a.released_at),
  added: (a, b) => b.added_at.localeCompare(a.added_at),
  title: () => 0,
};

/** The identities a mock Discover game can save, in site order, and its default. */
const discoverIdentities = (entry: MockEntry): GameMatchIdentity[] => {
  const lcEnabled = readMockSettings().lc_enabled;
  return [
    ...(entry.f95_id !== null
      ? [{ key: `f95:${entry.f95_id}`, site: "f95", id: String(entry.f95_id), url: `https://f95zone.to/threads/${entry.f95_id}/` }]
      : []),
    ...(entry.lc_id !== null && (lcEnabled || entry.f95_id === null)
      ? [{ key: `lc:${entry.lc_id}`, site: "lc", id: String(entry.lc_id), url: `https://lewdcorner.com/threads/${entry.lc_id}/` }]
      : []),
    ...links(entry).map((link) => ({ key: `${link.source}:${link.id}`, site: link.source, id: link.id, url: link.url })),
  ];
};

const links = (entry: MockEntry): StoreLink[] => [
  ...(entry.dlsite_id ? [{ source: "dlsite", id: entry.dlsite_id, url: `https://www.dlsite.com/maniax/work/=/product_id/${entry.dlsite_id}.html` }] : []),
  ...(entry.vndb_id ? [{ source: "vndb", id: entry.vndb_id, url: `https://vndb.org/${entry.vndb_id}` }] : []),
  ...(entry.steam_id !== null ? [{ source: "steam", id: String(entry.steam_id), url: `https://store.steampowered.com/app/${entry.steam_id}/` }] : []),
  ...(entry.animesharing_id !== null ? [{ source: "animesharing", id: String(entry.animesharing_id), url: `https://www.anime-sharing.com/threads/${entry.animesharing_id}/` }] : []),
] as StoreLink[];


const LOOKUP_LABELS: Record<string, string> = {
  f95: "F95Zone", lc: "LewdCorner", dlsite: "DLsite", steam: "Steam", itch: "itch.io",
  fanza: "FANZA / DMM", vndb: "VNDB", ryuugames: "Ryuugames", animesharing: "Anime-Sharing",
};
const LOOKUP_CODE = /^(?:(?:RJ|VJ|BJ)\d{6}(?:\d{2})?|v[1-9]\d{0,6})$/i;
const LOOKUP_URL = /^(?:[a-z][a-z0-9+.-]*:\/\/|www\.|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+\/)/i;

const lookupLines = (text: string): string[] => {
  const lines = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  if (lines.length === 1) {
    const tokens = lines[0]!.split(/\s+/);
    if (tokens.length > 1 && tokens.every((token) => LOOKUP_URL.test(token))) return tokens;
  }
  return lines;
};

/** The mock of `lookup_add_game_input` (core/add_game_lookup.py). */
const mockLookupAddGameInput = (raw: unknown, games: GameRecord[], catalogEnabled: boolean, building: boolean) => {
  if (typeof raw !== "string") {
    return { success: false, error: "Enter a title, game address or game code.", error_code: "invalid_query" };
  }
  const settings = readMockSettings();
  const off = settings.effective_sources_off;
  const catalog = !catalogEnabled ? "off" : building ? "not_ready" : "ready";
  const items = catalog === "ready" ? allMockMatchItems().map((item) => ({
    ...item,
    f95_id: off.includes("f95") ? null : item.f95_id,
    lc_id: off.includes("lc") ? null : item.lc_id,
    ...(off.includes("steam") && { steam_id: null }),
    ...(off.includes("dlsite") && { dlsite_ids: [] }),
  })) : [];
  const groupOf = (site: string, id: string) => items.find((item) =>
    (site === "f95" && String(item.f95_id) === id) ||
    (site === "lc" && String(item.lc_id) === id) ||
    (site === "dlsite" && (item.dlsite_ids ?? []).includes(id.toUpperCase())) ||
    (site === "steam" && String(item.steam_id ?? "") === id));
  const identityReply = (site: string, id: string, url: string) => {
    const identity = { key: `${site}:${id}`, site, id, url, label: LOOKUP_LABELS[site] ?? site, enabled: !off.includes(site) };
    const existing = findMockConflict(
      site === "f95" ? url : "", site === "lc" ? url : "",
      site === "f95" || site === "lc" ? [] : [{ source: site, id, url }], games,
    );
    if (!identity.enabled) {
      return { kind: "identity", identity, existing, candidate: null, error: `${identity.label} is turned off in Settings.`, error_code: "site_off" };
    }
    const group = groupOf(site, id);
    const candidate = group ? buildMockCandidate(group, 1, games, settings.lc_enabled, undefined, identity.key) : null;
    return { kind: "identity", identity, existing, candidate: candidate?.selected === identity.key ? candidate : null };
  };
  const line = (text: string, allowText: boolean): Record<string, unknown> => {
    if (LOOKUP_URL.test(text)) {
      const url = /^[a-z][a-z0-9+.-]*:\/\//i.test(text) ? text : `https://${text}`;
      const result = classifyMockManualLink(url);
      if (result.kind === "thread" || result.kind === "store_link") {
        return identityReply(result.site || "", result.id || "", result.url || "");
      }
      if (result.kind === "unknown_host") return { kind: "bookmark", bookmark: { url: result.url || "", host: result.host || "" } };
      return {
        kind: result.kind === "malformed_known_site" ? "unsupported" : "invalid",
        error: result.error || "Enter a valid web address.",
        error_code: result.error_code || "invalid_site_url",
      };
    }
    if (LOOKUP_CODE.test(text)) {
      if (/^v\d/i.test(text)) return identityReply("vndb", text.toLowerCase(), `https://vndb.org/${text.toLowerCase()}`);
      const code = text.toUpperCase();
      return identityReply("dlsite", code, `https://www.dlsite.com/maniax/work/=/product_id/${code}.html`);
    }
    if (!allowText) {
      return { kind: "invalid", error: "Each line must be a game page address or game code.", error_code: "not_a_link" };
    }
    if (catalog !== "ready" || text.length < 2) return { kind: "text", results: [] };
    const wanted = squashName(text);
    const found = items
      .filter((item) => squashName(item.title).includes(wanted))
      .sort((a, b) => {
        const rank = (title: string) => squashName(title) === wanted ? 0 : squashName(title).startsWith(wanted) ? 1 : 2;
        return rank(a.title) - rank(b.title);
      });
    const results = found.slice(0, 8).flatMap((item) => {
      const candidate = buildMockCandidate(item, 1, games, settings.lc_enabled);
      if (!candidate) return [];
      return [{ ...candidate, library: candidate.conflict ? { game_id: candidate.conflict.id, state: "in_library" as const } : null }];
    });
    return { kind: "text", results, total: found.length };
  };
  const lines = lookupLines(raw.slice(0, 4000));
  if (!lines.length) return { success: true, mock: true, catalog, kind: "empty" };
  if (lines.length === 1) return { success: true, mock: true, catalog, ...line(lines[0]!, true) };
  const seen = new Map<string, number>();
  const rows = lines.slice(0, 50).map((text, index) => {
    const reply = line(text, false);
    const identity = reply.identity as { key: string } | undefined;
    const bookmark = reply.bookmark as { url: string } | undefined;
    const key = identity?.key ?? bookmark?.url ?? "";
    if (key && seen.has(key)) {
      return { index, text, kind: "repeat", repeat_of: seen.get(key), error: "This link is already in the list.", error_code: "repeated_link" };
    }
    if (key) seen.set(key, index);
    return { index, text, ...reply };
  });
  return { success: true, mock: true, catalog, kind: "multi", rows, truncated: lines.length > 50 };
};

export class MockDiscover {
  private readonly created = new Set<number>();
  private readonly hiddenList = new MockDiscoverHidden(CATALOG);
  private readonly taste = new MockDiscoverTaste(CATALOG);
  private undoSeq = 1;
  private readonly reviewUndo = new Map<string, { gameId: number; token: string }[]>();
  private readonly undoSnapshots = new Map<
    string,
    { gameId: number; before: GameRecord; afterF95: string; afterLc: string }
  >();

  respond(
    method: string,
    args: unknown[],
    library: {
      addGame: (title: string, f95Url: string, lcUrl: string, version: string, links: StoreLink[]) => { success?: boolean; id?: number; attached?: boolean; error?: string };
      deleteGame: (id: number) => void;
      catalogEnabled: boolean;
    },
  ): unknown {
    const building = (() => {
      try {
        return localStorage.getItem("wlib-mock-discover") === "building";
      } catch {
        return false;
      }
    })();
    if (method === "undo_game_match") {
      const gameId = Number(args[0]);
      const rawAdded = args[1];
      const rawToken = typeof args[2] === "string" && args[2].trim()
        ? args[2].trim()
        : typeof rawAdded === "string" && rawAdded.trim()
          ? rawAdded.trim()
          : "";
      const games = readMockGames();
      const index = games.findIndex((item) => item.id === gameId);
      if (index === -1) return { success: false, error: "Game not found", error_code: "not_found" };
      if (rawToken) {
        const snap = this.undoSnapshots.get(rawToken);
        if (!snap || snap.gameId !== gameId) {
          return { success: false, error: "Undo information is no longer available", error_code: "undo_expired" };
        }
        const current = games[index]!;
        if ((current.f95_url || "").trim() !== snap.afterF95 || (current.lc_url || "").trim() !== snap.afterLc) {
          return { success: false, error: "The game's threads changed again after the replacement", error_code: "thread_changed" };
        }
        games[index] = structuredClone(snap.before);
        this.undoSnapshots.delete(rawToken);
        localStorage.setItem("wlib-mock-games", JSON.stringify(games));
        return {
          success: true,
          mock: true,
          changed_game_ids: [gameId],
          restored: true,
          removed: {
            f95_url: Boolean(snap.afterF95 && !snap.before.f95_url),
            lc_url: Boolean(snap.afterLc && !snap.before.lc_url),
            links: 0,
          },
        };
      }
      const added = (rawAdded ?? {}) as Partial<AppliedGameMatch>;
      const game = { ...games[index]! };
      let removedF95 = false;
      let removedLc = false;
      if (added.f95_url && game.f95_url === added.f95_url) {
        game.f95_url = "";
        removedF95 = true;
      }
      if (added.lc_url && game.lc_url === added.lc_url) {
        game.lc_url = "";
        removedLc = true;
      }
      const removeKeys = new Set((added.links ?? []).map((link) => `${link.source}:${link.id}`));
      const beforeLinks = game.links ?? [];
      const afterLinks = beforeLinks.filter((link) => !removeKeys.has(`${link.source}:${link.id}`));
      game.links = afterLinks;
      games[index] = game;
      localStorage.setItem("wlib-mock-games", JSON.stringify(games));
      return {
        success: true,
        mock: true,
        removed: { f95_url: removedF95, lc_url: removedLc, links: beforeLinks.length - afterLinks.length },
      };
    }
    if (method === "unlink_game_thread") {
      const gid = Number(args[0]);
      const site = String(args[1] || "").trim().toLowerCase();
      const allowLive = args[2] === true;
      if (site !== "f95" && site !== "lc") return { success: false, error: "Invalid thread site" };
      const games = readMockGames();
      const index = games.findIndex((item) => item.id === gid);
      if (index === -1) return { success: false, error: "Game not found", error_code: "not_found" };
      const before = structuredClone(games[index]!);
      const existingUrl = (site === "f95" ? before.f95_url : before.lc_url) || "";
      if (!existingUrl.trim()) {
        return { success: true, mock: true, changed_game_ids: [], undo_token: "", site };
      }
      const isGone = (before.source_issues ?? []).includes("source_gone");
      if (!allowLive && !isGone) {
        return {
          success: false,
          mock: true,
          error: `Cannot unlink a current ${site === "f95" ? "F95Zone" : "LewdCorner"} thread`,
          error_code: "live_thread",
        };
      }
      const next = structuredClone(before);
      if (site === "f95") {
        next.f95_url = "";
        next.latest_version = "";
        next.skipped_version = "";
      } else {
        next.lc_url = "";
      }
      if (next.source_issues) {
        next.source_issues = next.source_issues.filter((i) => i !== "source_gone");
        if (!next.source_issues.length) delete next.source_issues;
      }
      const token = `mock-undo-${this.undoSeq++}`;
      this.undoSnapshots.set(token, {
        gameId: gid,
        before,
        afterF95: (next.f95_url || "").trim(),
        afterLc: (next.lc_url || "").trim(),
      });
      games[index] = next;
      localStorage.setItem("wlib-mock-games", JSON.stringify(games));
      return { success: true, mock: true, changed_game_ids: [gid], undo_token: token, site };
    }
    const reviewResponse = this.respondMatchReview(method, args, library, building);
    if (reviewResponse !== undefined) return reviewResponse;
    // The Add game lookup answers with the catalog off or loading too.
    if (method === "get_add_game_values") {
      const settings = readMockSettings();
      const keys = new Set(Array.isArray(args[0]) ? args[0] : []);
      const item = library.catalogEnabled && !building && allMockMatchItems().find((entry) =>
        (!settings.effective_sources_off.includes("dlsite") && entry.dlsite_ids?.some((id) => keys.has(`dlsite:${id}`))) ||
        (!settings.effective_sources_off.includes("steam") && entry.steam_id && keys.has(`steam:${entry.steam_id}`)));
      return { success: true, values: item ? {
        title: item.title, developer: item.developer || "Demo Studio", engine: item.engine || "RPGM",
        tags: settings.source_tags_enabled ? "adventure, fantasy" : "", rating: "4.2",
        coverImage: "https://picsum.photos/seed/wlib-store/600/340",
      } : {} };
    }
    if (method === "lookup_add_game_input") {
      return mockLookupAddGameInput(args[0], readMockGames(), library.catalogEnabled, building);
    }
    const hiddenResponse = this.hiddenList.respond(method, args, library.catalogEnabled && !building);
    if (hiddenResponse !== undefined) return hiddenResponse;
    const tasteResponse = this.taste.respond(method, args, library.catalogEnabled && !building, this.hiddenList.hiddenTags());
    if (tasteResponse !== undefined) return tasteResponse;
    const seenResponse = respondMockSeen(
      method, args, () => CATALOG.filter((entry) => !this.hiddenList.matcher()(entry).length), library.catalogEnabled && !building,
    );
    if (seenResponse !== undefined) return seenResponse;
    if (!library.catalogEnabled) {
      if (method === "get_discover_status") return { success: true, mock: true, enabled: false, installed: false, ready: false, building: false, error: "", dates: false, built_at: null };
      return { success: false, error: "The game catalog is turned off", error_code: "catalog_off" };
    }
    if (method === "get_discover_status") {
      return { success: true, mock: true, enabled: true, installed: true, ready: !building, building, error: "", dates: !building && !!mockAdded().until, built_at: "2026-10-27T05:58:40Z" };
    }
    if (building) return { success: false, error: "The game catalog is still loading", error_code: "not_ready" };
    const games = readMockGames();
    const find = (key: unknown): MockEntry | undefined => CATALOG.find((entry) => entry.key === key);
    switch (method) {
      case "get_discover_filters": {
        const count = (test: (entry: MockEntry) => boolean): number => CATALOG.filter(test).length;
        return {
          success: true,
          tags: TAGS.map((name) => ({ key: keyTag(name), name, count: count((entry) => entry.tags.includes(name)) }))
            .sort((a, b) => a.name.localeCompare(b.name)),
          engines: ENGINES.map((name) => ({ name, count: count((entry) => entry.engine === name) })),
          statuses: STATUSES.map((key) => ({ key, count: count((entry) => entry.status === key) })),
          languages: LANGUAGES.map((name) => ({ name, count: count((entry) => mockLanguages(entry).includes(name)) }))
            .filter((language) => language.count > 0)
            .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name)),
          unknown_language_count: count((entry) => !mockLanguages(entry).length),
        };
      }
      case "search_discover": {
        const query = (args[0] ?? {}) as DiscoverQuery;
        const added = mockAdded();
        // A newer catalog can come while the page is open.
        CATALOG.forEach((entry, index) => { entry.added_at = mockAddedAt(index); });
        const words = normalize(query.search || "").split(" ").filter(Boolean);
        const include = new Set(query.include_tags?.map(keyTag));
        const exclude = new Set(query.exclude_tags?.map(keyTag));
        const developers = new Set(query.developers?.map(developerKey));
        const found = CATALOG.filter((entry) => {
          const text = normalize(`${entry.title} ${entry.developer}`);
          const tags = new Set(entry.tags.map(keyTag));
          return words.every((word) => text.includes(word))
            && (!query.include_sites?.length || entry.sites.some((site) => query.include_sites!.includes(site)))
            && (!query.exclude_sites?.length || entry.sites.some((site) => !query.exclude_sites!.includes(site)))
            && (include.size === 0 || (query.tag_match === "any" ? [...include].some((tag) => tags.has(tag)) : [...include].every((tag) => tags.has(tag))))
            && ![...exclude].some((tag) => tags.has(tag))
            && (!query.statuses?.length || query.statuses.includes(entry.status as DiscoverStatus))
            && (!query.engines?.length || query.engines.includes(entry.engine))
            && (!query.languages?.length || query.languages.some((name) => mockLanguages(entry).includes(name))
              || (query.unknown_language === true && !mockLanguages(entry).length))
            && (!developers.size || developers.has(developerKey(entry.developer)))
            && (!query.min_rating || (entry.score ?? 0) >= query.min_rating)
            && (!query.new_only || !added.until || entry.added_at > added.since)
            && (!(query.hide_library || query.sort === "for_you") || !shownMark(entry, games));
        });
        const reasonsOf = this.hiddenList.matcher();
        const all = found.map((entry) => ({ ...card(entry, games), hidden: reasonsOf(entry) }));
        const hiddenTotal = all.filter((entry) => entry.hidden.length).length;
        const matches: DiscoverCard[] = (query.show_hidden ? all : all.filter((entry) => !entry.hidden.length))
          .map(({ hidden, ...rest }) => (hidden.length ? { ...rest, hidden } : rest));
        const forYou = query.sort === "for_you" ? this.taste.ranking(query.ranking) : null;
        const sort = forYou?.compare ?? SORTS[query.sort === "added" && !added.until ? "updated" : query.sort || "updated"] ?? SORTS.updated!;
        matches.sort((a, b) => sort(a, b) || a.title.localeCompare(b.title) || a.key.localeCompare(b.key));
        const offset = Math.max(0, query.offset || 0);
        const page = matches.slice(offset, offset + Math.min(query.limit || PAGE, PAGE)).map((entry) => forYou?.explain(entry) ?? entry);
        const end = offset + page.length;
        return {
          success: true, mock: true, games: page, total: matches.length, hidden_total: hiddenTotal, next_offset: end < matches.length ? end : null, added,
          ...(forYou ? { ranking: forYou.token, enough: forYou.enough } : {}),
        };
      }
      case "get_discover_game": {
        const entry = find(args[0]);
        if (!entry) return { success: false, error: "This game is no longer in the catalog", error_code: "unknown_game" };
        const thread = entry.f95_id !== null || entry.lc_id !== null;
        const identities = discoverIdentities(entry);
        const summary = card(entry, games);
        const hidden = this.hiddenList.matcher()(entry);
        const game: DiscoverGameDetails = {
          ...summary,
          ...(hidden.length ? { hidden } : {}),
          identities,
          selected: identities[0]?.key ?? "",
          tags: entry.tags,
          entry_ids: [],
          entries: entry.sites.map((site) => ({
            site,
            name: SITE_NAMES[site],
            id: entry.key.split(":")[1]!,
            // DLsite lists a game under its Japanese title.
            title: site === "dlsite" ? DLSITE_TITLE : entry.title,
            url: site === "f95" ? `https://f95zone.to/threads/${entry.f95_id}/`
              : site === "lc" ? `https://lewdcorner.com/threads/${entry.lc_id}/`
                : site === "dlsite" ? `https://www.dlsite.com/maniax/work/=/product_id/${entry.dlsite_id}.html`
                  : site === "vndb" ? `https://vndb.org/${entry.vndb_id}`
                    : site === "steam" ? `https://store.steampowered.com/app/${entry.steam_id}/`
                      : site === "itch" ? `https://${entry.itch_id.split("/")[0]}.itch.io/${entry.itch_id.split("/")[1]}`
                        : site === "animesharing" ? `https://www.anime-sharing.com/threads/${entry.animesharing_id}/`
                          : `https://www.ryuugames.com/?p=${entry.ryuu_id}`,
            ...(site === "lc" ? { tier: entry.lc_tier } : {}),
          })),
          ...(thread ? { overview: CATALOG.indexOf(entry) % 3 === 2 ? LONG_OVERVIEW : "A preview overview from the thread's first post.\nIt can span lines.", languages: ["English"] } : {}),
          ...(entry.dlsite_id ? { dlsite_genres: ["Big Breasts", "Fantasy"], original_title: DLSITE_TITLE } : {}),
          download: mockDownloadState(entry, identities, games.find(row => row.id === summary.library?.game_id)),
        };
        return { success: true, mock: true, game };
      }
      case "get_discover_screenshots": {
        const entry = find(args[0]);
        if (!entry) return { success: false, error: "This game is no longer in the catalog", error_code: "unknown_game" };
        const index = CATALOG.indexOf(entry);
        const screenshots = entry.f95_id === null && entry.lc_id === null ? [] : [0, 1, 2, 3].map((shot) => {
          const url = `https://picsum.photos/seed/wlib-discover-${index}-${shot}`;
          return { thumb: `${url}/320/180`, full: `${url}/1280/720` };
        });
        return { success: true, mock: true, screenshots };
      }
      case "add_discover_game": {
        const entry = find(args[0]);
        if (!entry) return { success: false, error: "This game is no longer in the catalog", error_code: "unknown_game" };
        const identities = discoverIdentities(entry);
        const rawSelected = args[1];
        let chosen: Set<string>;
        if (rawSelected === null || rawSelected === undefined) {
          chosen = new Set(identities[0] ? [identities[0].key] : []);
        } else if (Array.isArray(rawSelected) && rawSelected.every((item) => typeof item === "string")) {
          chosen = new Set(rawSelected as string[]);
          if ([...chosen].some((key) => !identities.some((item) => item.key === key))) {
            return { success: false, error: "A selected link does not belong to this game", error_code: "not_eligible" };
          }
        } else {
          return { success: false, error: "Invalid selected links" };
        }
        const mark = libraryMark(entry, games);
        if (mark) return { success: true, mock: true, game_id: mark.game_id, created: false };
        const result = library.addGame(
          entry.title,
          chosen.has(`f95:${entry.f95_id}`) ? `https://f95zone.to/threads/${entry.f95_id}/` : "",
          chosen.has(`lc:${entry.lc_id}`) ? `https://lewdcorner.com/threads/${entry.lc_id}/` : "",
          entry.version,
          links(entry).filter((link) => chosen.has(`${link.source}:${link.id}`)),
        );
        if (!result.success || typeof result.id !== "number") return result;
        const created = !result.attached;
        if (created) this.created.add(result.id);
        return { success: true, mock: true, game_id: result.id, created };
      }
      case "discard_discover_game": {
        const id = Number(args[0]);
        if (!Number.isInteger(id) || id < 0) return { success: false, error: "Invalid game ID" };
        const game = games.find((item) => item.id === id);
        if (!this.created.has(id) || !game || game.exe_path.trim()) {
          this.created.delete(id);
          return { success: true, removed: false };
        }
        this.created.delete(id);
        library.deleteGame(id);
        return { success: true, removed: true };
      }
      case "match_game_names": {
        const rawItems = args[0];
        if (!Array.isArray(rawItems)) return { success: false, error: "Invalid items list" };
        if (rawItems.length > 500) return { success: false, error: "Too many items (maximum 500)" };
        const lcEnabled = readMockSettings().lc_enabled;
        const results = rawItems.map((entry) => {
          const item = (entry ?? {}) as GameMatchNameInput;
          return mockMatchOne(String(item.name || ""), String(item.folder || ""), "", games, lcEnabled);
        });
        return { success: true, mock: true, results };
      }
      case "match_library_games": {
        const rawIds = args[0];
        const includeLive = args[1] === true;
        if (!Array.isArray(rawIds)) return { success: false, error: "Invalid game_ids list" };
        if (rawIds.length > 500) return { success: false, error: "Too many games (maximum 500)" };
        const lcEnabled = readMockSettings().lc_enabled;
        let mockCase = "";
        try {
          mockCase = localStorage.getItem("wlib-mock-migrate") || "";
        } catch {
          mockCase = "";
        }
        const results: Record<string, GameMatchResult> = {};
        const skipped: number[] = [];
        const noAdditions: number[] = [];
        for (const rawId of rawIds) {
          const gid = Number(rawId);
          const game = games.find((item) => item.id === gid);
          if (!game) continue;
          const hasF95 = Boolean((game.f95_url || "").trim());
          const hasLc = Boolean((game.lc_url || "").trim());
          const issues = game.source_issues ?? [];
          const isGone = issues.includes("source_gone");
          const isOff = issues.includes("source_off");
          const removedSites = isGone ? [...(hasF95 ? ["f95"] : []), ...(hasLc ? ["lc"] : [])] : [];
          let mode: GameMatchMode;
          if (!hasF95 && !hasLc) {
            mode = "add";
          } else if (removedSites.length > 0) {
            mode = "replace";
          } else if (isOff) {
            mode = "add";
          } else if (includeLive) {
            mode = "replace";
          } else {
            // A working thread stays; the game can still gain sources.
            mode = "add";
          }
          const folder = folderForExe(game.exe_path || "");
          ownSites = new Set([
            ...(hasF95 ? ["f95"] : []),
            ...(hasLc ? ["lc"] : []),
            ...(game.links ?? []).map((link) => link.source),
          ]);
          preferSites = new Set(mode === "replace" ? (removedSites.length ? removedSites : [...ownSites].filter((site) => site === "f95" || site === "lc")) : []);
          const res = mockMatchOne(game.title || "", folder, game.exe_path || "", games, lcEnabled, gid);
          if (mockCase === "mixed" && mode === "replace" && res.candidates.length === 0) {
            const fallbackItem = allMockMatchItems().find((item) => item.key === "g:beingadik");
            const cand = fallbackItem ? buildMockCandidate(fallbackItem, 1, games, lcEnabled, gid) : null;
            if (cand) {
              results[String(gid)] = {
                status: "sure",
                version: res.version,
                match: cand,
                candidates: [cand],
                conflict: cand.conflict,
                folder,
                mode,
                removed_sites: removedSites,
              };
              ownSites = new Set();
              preferSites = new Set();
              continue;
            }
          }
          const held = new Set(ownSites);
          ownSites = new Set();
          preferSites = new Set();
          const row: GameMatchResult = { ...res, folder, mode, removed_sites: removedSites };
          if (mode === "add") {
            const adds = annotateMockAdditions(game, held, row);
            if (held.size) {
              if (!adds) {
                noAdditions.push(gid);
                continue;
              }
              row.review_required = true;
            }
          }
          results[String(gid)] = row;
        }
        return { success: true, mock: true, results, skipped, no_additions: noAdditions };
      }
      case "apply_game_match": {
        const gid = Number(args[0]);
        const key = String(args[1] || "");
        const mode: GameMatchMode = args[2] === "replace" ? "replace" : "add";
        const allowLive = args[3] === true;
        const index = games.findIndex((item) => item.id === gid);
        if (index === -1) return { success: false, error: "Game not found", error_code: "not_found" };
        const catalogItem = allMockMatchItems().find((item) => item.key === key);
        if (!catalogItem) return { success: false, error: "This game is no longer in the catalog", error_code: "unknown_game" };
        const lcEnabled = readMockSettings().lc_enabled;
        const full = buildMockCandidate(catalogItem, 1, games, lcEnabled, gid);
        const rawSelected = args[4];
        let candidate = full;
        if (full) {
          const eligible = new Set((full.identities ?? []).map((identity) => identity.key));
          let chosen: Set<string>;
          if (rawSelected === null || rawSelected === undefined) {
            chosen = new Set(full.identities?.[0] ? [full.identities[0].key] : []);
          } else if (Array.isArray(rawSelected) && rawSelected.every((item) => typeof item === "string")) {
            chosen = new Set(rawSelected as string[]);
            if ([...chosen].some((key) => !eligible.has(key))) {
              return { success: false, mock: true, error: "A selected link does not belong to this game", error_code: "not_eligible" };
            }
          } else {
            return { success: false, mock: true, error: "Invalid selected links" };
          }
          candidate = {
            ...full,
            f95_url: chosen.has(`f95:${catalogItem.f95_id}`) ? full.f95_url : "",
            lc_url: chosen.has(`lc:${catalogItem.lc_id}`) ? full.lc_url : "",
            links: full.links.filter((link) => chosen.has(`${link.source}:${link.id}`)),
          };
        }
        if (!candidate) {
          return {
            success: true,
            mock: true,
            changed_game_ids: [],
            undo_token: "",
            version_skipped: "",
            added: { f95_url: "", lc_url: "", links: [] },
          };
        }
        if (candidate.conflict) {
          return {
            success: false,
            mock: true,
            error: `Already in your library as ${candidate.conflict.title}`,
            error_code: "conflict",
            conflict: candidate.conflict,
          };
        }
        const before = structuredClone(games[index]!);
        const game = structuredClone(before);
        const existingF95 = (game.f95_url || "").trim();
        const existingLc = (game.lc_url || "").trim();
        const isGone = (game.source_issues ?? []).includes("source_gone");

        let addF95 = "";
        let addLc = "";
        if (mode === "add") {
          addF95 = candidate.f95_url && !existingF95 ? candidate.f95_url : "";
          addLc = candidate.lc_url && !existingLc ? candidate.lc_url : "";
        } else {
          if (candidate.f95_url) {
            if (!existingF95) addF95 = candidate.f95_url;
            else if (existingF95 !== candidate.f95_url) {
              if (!allowLive && !isGone) {
                return { success: false, mock: true, error: "Cannot replace a current F95Zone thread", error_code: "live_thread" };
              }
              addF95 = candidate.f95_url;
            }
          }
          if (candidate.lc_url) {
            if (!existingLc) addLc = candidate.lc_url;
            else if (existingLc !== candidate.lc_url) {
              if (!allowLive && !isGone) {
                return { success: false, mock: true, error: "Cannot replace a current LewdCorner thread", error_code: "live_thread" };
              }
              addLc = candidate.lc_url;
            }
          }
        }
        const existingLinks = [...(game.links ?? [])];
        const existingSources = new Set(existingLinks.map((link) => link.source));
        const addLinks = candidate.links.filter((link) => !existingSources.has(link.source));
        if (addF95) {
          game.f95_url = addF95;
          if (existingF95 && existingF95 !== addF95) {
            game.latest_version = "";
            game.skipped_version = "";
          }
        }
        if (addLc) game.lc_url = addLc;
        if (addLinks.length) game.links = [...existingLinks, ...addLinks];
        const changed = Boolean(addF95 || addLc || addLinks.length);
        const addedKeys = (candidate.identities ?? []).filter(item =>
          item.site === "f95" ? !!addF95 : item.site === "lc" ? !!addLc : addLinks.some(link => link.source === item.site),
        ).map(item => item.key);
        const versionSkipped = migrationSkip(before, candidate, addedKeys, readMockSettings().effective_sources_off);
        if (versionSkipped) game.skipped_version = versionSkipped;
        if (changed && game.source_issues) {
          game.source_issues = game.source_issues.filter((i) => i !== "better_source" && i !== "source_gone");
          if (!game.source_issues.length) delete game.source_issues;
        }
        let undoToken = "";
        if (changed) {
          undoToken = `mock-undo-${this.undoSeq++}`;
          this.undoSnapshots.set(undoToken, {
            gameId: gid,
            before,
            afterF95: (game.f95_url || "").trim(),
            afterLc: (game.lc_url || "").trim(),
          });
        }
        games[index] = game;
        localStorage.setItem("wlib-mock-games", JSON.stringify(games));
        return {
          success: true,
          mock: true,
          changed_game_ids: changed ? [gid] : [],
          undo_token: undoToken,
          version_skipped: versionSkipped,
          added: { f95_url: addF95, lc_url: addLc, links: addLinks },
        };
      }
      default:
        return undefined;
    }
  }

  /** The match review mocks (get_match_review, approve/reject/undo, exclusion). */
  private respondMatchReview(
    method: string,
    args: unknown[],
    library: Parameters<MockDiscover["respond"]>[2],
    building: boolean,
  ): unknown {
    const save = (games: GameRecord[]) => localStorage.setItem("wlib-mock-games", JSON.stringify(games));
    const updateGame = (gameId: number, patch: Partial<GameRecord>): boolean => {
      const games = readMockGames();
      const index = games.findIndex((item) => item.id === gameId);
      if (index === -1) return false;
      games[index] = { ...games[index]!, ...patch };
      save(games);
      return true;
    };
    const rowFor = (game: GameRecord, games: GameRecord[]): MatchReviewRow | null => {
      if (!isReviewEligible(game)) return null;
      const folder = folderForExe(game.exe_path || "");
      const result = mockMatchOne(game.title || "", folder, game.exe_path || "", games, readMockSettings().lc_enabled, game.id);
      const rejected = new Set((game.match_rejections ?? []).map((key) => key.toLowerCase()));
      const candidates = result.candidates.filter((cand) => {
        const item = allMockMatchItems().find((entry) => entry.key === cand.key);
        return !item || !mockGroupKeys(item).some((key) => rejected.has(key.toLowerCase()));
      });
      if (!candidates.some((cand) => !cand.conflict)) return null;
      const match = result.match && candidates.some((c) => c.key === result.match?.key) ? result.match : null;
      return {
        game_id: game.id,
        revision: reviewRevision(game),
        title: game.title || "",
        folder,
        result: {
          ...result,
          status: match ? result.status : "unsure",
          match,
          candidates,
          folder,
          mode: "add",
        },
      };
    };
    switch (method) {
      case "get_match_review": {
        let mockCase = "";
        try {
          mockCase = localStorage.getItem("wlib-mock-match-review") || "";
        } catch {
          mockCase = "";
        }
        if (!library.catalogEnabled || building || mockCase === "unavailable") {
          return { success: true, mock: true, state: "unavailable", count: 0, rows: [] };
        }
        const games = readMockGames();
        const rows = mockCase === "empty" ? [] : games.flatMap((game) => rowFor(game, games) ?? []);
        return {
          success: true,
          mock: true,
          state: mockCase === "running" ? "running" : "ready",
          count: rows.length,
          rows: args[0] === false ? [] : rows,
        };
      }
      case "set_game_match_excluded": {
        const gameId = Number(args[0]);
        if (typeof args[1] !== "boolean") return { success: false, error: "Invalid value" };
        if (!updateGame(gameId, { match_excluded: args[1] })) {
          return { success: false, error: "Game not found", error_code: "not_found" };
        }
        return { success: true, mock: true, changed_game_ids: [gameId], excluded: args[1] };
      }
      case "clear_game_match_rejections": {
        const gameId = Number(args[0]);
        const game = readMockGames().find((item) => item.id === gameId);
        if (!game) return { success: false, error: "Game not found", error_code: "not_found" };
        const cleared = (game.match_rejections ?? []).length;
        if (cleared) updateGame(gameId, { match_rejections: [] });
        return { success: true, mock: true, changed_game_ids: cleared ? [gameId] : [], cleared };
      }
      case "reject_match_suggestion": {
        if (!library.catalogEnabled) return { success: false, error: "The game catalog is turned off", error_code: "catalog_off" };
        const gameId = Number(args[0]);
        const item = allMockMatchItems().find((entry) => entry.key === args[1]);
        if (!item) return { success: false, error: "This game is no longer in the catalog", error_code: "unknown_game" };
        const game = readMockGames().find((entry) => entry.id === gameId);
        if (!game) return { success: false, error: "Game not found", error_code: "not_found" };
        if (args[2] !== reviewRevision(game)) return { success: false, error: "This suggestion is no longer current", error_code: "stale" };
        const current = game.match_rejections ?? [];
        const known = new Set(current.map((key) => key.toLowerCase()));
        const added = mockGroupKeys(item).filter((key) => !known.has(key.toLowerCase()));
        const patch = { match_rejections: [...current, ...added].slice(-200) };
        if (added.length) updateGame(gameId, patch);
        return { success: true, mock: true, changed_game_ids: added.length ? [gameId] : [], rejected: added, revision: reviewRevision({ ...game, ...patch }) };
      }
      case "approve_match_review": {
        if (!library.catalogEnabled) return { success: false, error: "The game catalog is turned off", error_code: "catalog_off" };
        if (!Array.isArray(args[0])) return { success: false, error: "Invalid review items" };
        const applied: number[] = [];
        const failed: MatchReviewFailure[] = [];
        const tokens: { gameId: number; token: string }[] = [];
        for (const raw of args[0] as MatchReviewApproveItem[]) {
          const games = readMockGames();
          const game = games.find((entry) => entry.id === Number(raw.game_id));
          if (!game) {
            failed.push({ game_id: Number(raw.game_id) || null, error: "Game not found", error_code: "not_found" });
            continue;
          }
          if (game.match_excluded) {
            failed.push({ game_id: game.id, error: "The game is marked local only", error_code: "excluded" });
            continue;
          }
          if (raw.revision !== reviewRevision(game)) {
            failed.push({ game_id: game.id, error: "The game changed after the review", error_code: "changed" });
            continue;
          }
          const row = rowFor(game, games);
          const cand = row?.result.candidates.find((entry) => entry.key === raw.key);
          if (!row || !cand) {
            failed.push({ game_id: game.id, error: "This suggestion is no longer current", error_code: "stale" });
            continue;
          }
          if (cand.conflict) {
            failed.push({ game_id: game.id, error: `Already in your library as ${cand.conflict.title}`, error_code: "conflict", conflict: cand.conflict });
            continue;
          }
          if (!raw.selected.length) {
            failed.push({ game_id: game.id, error: "No link was selected", error_code: "nothing_selected" });
            continue;
          }
          const response = this.respond("apply_game_match", [game.id, raw.key, "add", false, raw.selected], library) as {
            success?: boolean;
            error?: string;
            error_code?: string;
            undo_token?: string;
            changed_game_ids?: number[];
          };
          if (!response?.success || !response.changed_game_ids?.length) {
            failed.push({ game_id: game.id, error: response?.error || "Nothing was saved", error_code: response?.error_code || "unchanged" });
            continue;
          }
          applied.push(game.id);
          tokens.push({ gameId: game.id, token: response.undo_token || "" });
        }
        let undoToken = "";
        if (tokens.length) {
          undoToken = `mock-review-${this.undoSeq++}`;
          this.reviewUndo.set(undoToken, tokens);
        }
        return { success: true, mock: true, applied, failed, changed_game_ids: applied, undo_token: undoToken };
      }
      case "undo_match_review": {
        const entries = this.reviewUndo.get(String(args[0] || ""));
        if (!entries) return { success: false, error: "Undo information is no longer available", error_code: "undo_expired" };
        this.reviewUndo.delete(String(args[0]));
        const restored: number[] = [];
        const kept: MatchReviewFailure[] = [];
        for (const entry of entries) {
          const response = this.respond("undo_game_match", [entry.gameId, null, entry.token], library) as {
            success?: boolean;
            error?: string;
            error_code?: string;
          };
          if (response?.success) restored.push(entry.gameId);
          else kept.push({ game_id: entry.gameId, error: response?.error || "Could not undo", error_code: response?.error_code || "failed" });
        }
        return { success: true, mock: true, restored, kept, changed_game_ids: restored };
      }
      default:
        return undefined;
    }
  }
}
