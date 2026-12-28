// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import { PROVIDER_ORDER, sourceInUse } from "./gameSources.ts";
import { normalizeLcThreadUrl } from "./lewdcorner.ts";
import type { GameRecord, StoreLink } from "../services/api";

const SOURCES = new Set(["dlsite", "steam", "itch", "fanza", "patreon", "subscribestar", "gumroad", "vndb", "ryuugames", "animesharing", "other"]);
export const storeLabel = (source: string): string => ({ dlsite: "DLsite", steam: "Steam", itch: "itch.io", fanza: "Fanza / DMM", patreon: "Patreon", subscribestar: "SubscribeStar", gumroad: "Gumroad", vndb: "VNDB", ryuugames: "Ryuugames", animesharing: "Anime-Sharing", other: t("game.store_links.website") }[source] || source);
export const queryText = (value: unknown): string => typeof value === "string" ? value : Array.isArray(value) && typeof value[0] === "string" ? value[0] : "";
export function readStoreLinks(value: unknown): StoreLink[] {
  if (typeof value === "string") {
    try { value = JSON.parse(value); } catch { return []; }
  }
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  return value.filter((link): link is StoreLink => {
    if (!link || !SOURCES.has(link.source) || typeof link.id !== "string" || !link.id || typeof link.url !== "string") return false;
    if (normalizeLcThreadUrl(link.url)) return false;
    try { if (!["http:", "https:"].includes(new URL(link.url).protocol)) return false; } catch { return false; }
    const key = `${link.source}:${link.id}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}
export function extensionGameId(value: unknown): number | undefined {
  const text = typeof value === "number" ? String(value) : queryText(value);
  return /^[1-9]\d*$/.test(text) && Number.isSafeInteger(Number(text)) ? Number(text) : undefined;
}
type PageGame = Pick<GameRecord, "f95_url" | "lc_url" | "lc_mode" | "links" | "primary_source">;

const PAGE_KINDS = ["f95", "lc", "dlsite", "vndb", "ryuugames"] as const;
type PageKind = (typeof PAGE_KINDS)[number] | "store";
const pageKind = (site: string): PageKind => PAGE_KINDS.find((kind) => kind === site) ?? "store";
/** "Open F95 thread" and "Copy F95 thread link", for a button or menu. */
export const openPageText = (page: Pick<GamePage, "site">): string => t(`common.game_page.open.${pageKind(page.site)}`);
export const copyPageLinkText = (page: Pick<GamePage, "site">): string => t(`common.game_page.copy_link.${pageKind(page.site)}`);

export interface GamePage {
  url: string;
  site: string;
  label: string;
}

export function gamePage(game: PageGame, preferredSite?: string): GamePage | undefined {
  const firstLink = game.links?.[0];
  const pageFor = (site: string): GamePage | undefined => {
    const url = site === "f95" ? game.f95_url
      : site === "lc" ? game.lc_url
      : game.links?.find(link => link.source === site)?.url;
    return url ? { url, site, label: t(`common.game_page.name.${pageKind(site)}`) } : undefined;
  };
  if (preferredSite) {
    const page = pageFor(preferredSite);
    if (page) return page;
  }
  const primary = game.primary_source;
  if (primary && sourceInUse(game, primary)) return pageFor(primary);
  const defaultSite = PROVIDER_ORDER.find(site => sourceInUse(game, site));
  if (defaultSite) return pageFor(defaultSite);
  if (firstLink) return pageFor(firstLink.source);
  return pageFor("lc");
}

export interface ExtensionGameDetail {
  url?: string;
  gameId?: number;
  title?: string;
  original_title?: string;
  version?: string;
  coverImage?: string;
  tags?: string[] | string;
  rating?: string | number;
  lc_url?: string;
  /** Catalog partner threads of the page: offered, never saved unasked. */
  lc_suggested?: string;
  f95_suggested?: string;
  thread_completed?: boolean;
  thread_onhold?: boolean;
  thread_abandoned?: boolean;
  // The catalog builder's read time of the states; none for an LC page read.
  thread_states_seen_at?: string | null;
  developer?: string;
  engine?: string;
  links?: StoreLink[];
  /** Catalog-only store links of the page's game: suggestions in the Add dialog. */
  suggested_links?: StoreLink[];
  // Image URLs read from an LC page (the first post's images after the cover).
  screenshots?: string[];
}
export function extensionAddQuery(data: ExtensionGameDetail): Record<string, string> {
  return { action: "import", f95url: data.url || "", title: data.title || "", version: data.version || "", coverImage: data.coverImage || "", tags: JSON.stringify(data.tags || []), rating: String(data.rating || ""), developer: data.developer || "", engine: data.engine || "", links: JSON.stringify(readStoreLinks(data.links)),
    ...(data.original_title ? { originalTitle: data.original_title } : {}),
    ...(data.lc_url ? { lcurl: data.lc_url } : {}),
    ...(data.lc_suggested ? { lcSuggested: data.lc_suggested } : {}),
    ...(data.f95_suggested ? { f95Suggested: data.f95_suggested } : {}),
    ...(data.suggested_links?.length ? { suggestedLinks: JSON.stringify(readStoreLinks(data.suggested_links)) } : {}),
    ...(typeof data.thread_completed === "boolean" ? { threadCompleted: String(data.thread_completed) } : {}),
    ...(typeof data.thread_onhold === "boolean" ? { threadOnhold: String(data.thread_onhold) } : {}),
    ...(typeof data.thread_abandoned === "boolean" ? { threadAbandoned: String(data.thread_abandoned) } : {}),
    ...(data.thread_states_seen_at ? { threadStatesSeenAt: data.thread_states_seen_at } : {}),
    ...(data.lc_url && Array.isArray(data.screenshots) && data.screenshots.length
      ? { screenshots: JSON.stringify(data.screenshots.filter((url): url is string => typeof url === "string")) }
      : {}),
  };
}

// The screenshot URLs an extension add put in the query (see extensionAddQuery).
export function readQueryScreenshots(value: unknown): string[] {
  try {
    const parsed = JSON.parse(queryText(value) || "[]") as unknown;
    return Array.isArray(parsed) ? parsed.filter((url): url is string => typeof url === "string" && url.startsWith("https://")) : [];
  } catch {
    return [];
  }
}
export function extensionOpenQuery(data: ExtensionGameDetail): Record<string, string> {
  return { action: "open", f95url: data.url || "", ...(extensionGameId(data.gameId) ? { gameId: String(data.gameId) } : {}) };
}

// Opens one of the user's games in the library. The id is the exact key, so
// games without an F95 thread (store-link-only) can still be opened; the URL is
// kept for older handlers that only understand thread identity.
export function libraryOpenQuery(
  game: Pick<GameRecord, "id" | "f95_url">,
): Record<string, string> {
  return extensionOpenQuery({ url: game.f95_url || "", gameId: game.id });
}
