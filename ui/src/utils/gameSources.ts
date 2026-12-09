// SPDX-License-Identifier: GPL-3.0-or-later
import type { GameRecord, GameSource, SourceProvider, StoreLink } from "../services/api";

export const PROVIDER_ORDER = ["f95", "lc", "dlsite", "vndb", "ryuugames"] as const;
export const PROVIDER_SITES = new Set<string>(PROVIDER_ORDER);

type OwnSources = Partial<Pick<GameRecord, "f95_url" | "lc_url" | "lc_mode" | "links" | "ignored_sources">>;

/** Provider ids the user turned off in Settings (`sources_off`). */
export type SitesOff = readonly string[];

// The backend's rule (`core/sources/identity.py` `source_in_use()`): no source
// of a site turned off in Settings; the F95 thread; the LC thread unless turned
// off for the game; the first link of another provider site unless its key is
// in the game's ignored sources.
export function sourceInUse(game: OwnSources, site: string, sitesOff: SitesOff = []): boolean {
  if (sitesOff.includes(site)) return false;
  if (site === "f95") return !!game.f95_url?.trim();
  if (site === "lc") return !!game.lc_url?.trim() && game.lc_mode !== "off";
  if (!PROVIDER_SITES.has(site)) return false;
  const link = game.links?.find((item) => item.source === site);
  if (!link) return false;
  return !(game.ignored_sources ?? []).includes(`${site}:${link.id}`);
}

// Ryuugames versions are read live (catalog on or off), only for a game
// without a thread in use. `catalogEnabled` stays for older callers.
function versionSourceSites(game: OwnSources, _catalogEnabled: boolean, sitesOff: SitesOff): string[] {
  const threads = ["f95", "lc"].filter(site => sourceInUse(game, site, sitesOff));
  if (threads.length) return threads;
  return sourceInUse(game, "ryuugames", sitesOff) ? ["ryuugames"] : [];
}

export function hasVersionSource(game: OwnSources, catalogEnabled: boolean, sitesOff: SitesOff = []): boolean {
  return versionSourceSites(game, catalogEnabled, sitesOff).length > 0;
}

export function updateCheckDescription(
  games: readonly OwnSources[], providers: readonly SourceProvider[], catalogEnabled: boolean,
  sitesOff: SitesOff = [],
): string {
  const inUse = new Set(games.flatMap(game => versionSourceSites(game, catalogEnabled, sitesOff)));
  const names = providers
    .filter(provider => provider.capabilities.includes("version") && inUse.has(provider.id))
    .map(provider => provider.display_name);
  return names.length
    ? `Check ${new Intl.ListFormat("en", { type: "conjunction" }).format(names)} for new game versions.`
    : "No update sources in your library.";
}

const SITE_LABELS: Record<string, string> = {
  f95: "F95Zone",
  lc: "LewdCorner",
  dlsite: "DLsite",
  vndb: "VNDB",
  ryuugames: "Ryuugames",
};

export const RESET_FIELD_LABELS: Record<string, string> = {
  title: "Title",
  developer: "Developer",
  cover_image_path: "Cover image",
  rating: "Rating",
  engine: "Engine",
  overview: "Overview",
  original_title: "Original title",
  language: "Language",
};

export interface SourceRowViewModel {
  site: string;
  displayName: string;
  externalId: string;
  url: string;
  origin: "own" | "group";
  primary: boolean;
  ignored: boolean;
  turnedOff: boolean;
  /** Turned off for every game in Settings, not for this game. */
  siteOff: boolean;
  rating: string;
  ratingCount: number | null;
  fromCatalog: boolean;
  canMakePrimary: boolean;
  canIgnore: boolean;
  canStopIgnoring: boolean;
  /** The game's own LC thread, DLsite, VNDB or Ryuugames link (not F95). */
  canTurnOff: boolean;
}

export const siteLabel = (site: string, fallback = ""): string => {
  const key = site.trim().toLowerCase();
  return SITE_LABELS[key] || fallback || site;
};

const RATING_SITE_NAMES: Record<string, string> = { f95: "F95", lc: "LC", ryuugames: "Ryuu" };

export const ratingSiteName = (site: string | undefined): string => (
  site && PROVIDER_SITES.has(site) ? RATING_SITE_NAMES[site] || siteLabel(site) : ""
);

// The label of the rating that the game shows: the primary source's rating,
// else the first source in the default order that has one (the resolver's
// rule). "" when no loaded source has a rating.
export const ratingSourceLabel = (sources: GameSource[]): string => {
  const rated = sources.filter((source) => !source.ignored && !source.turned_off && source.rating.trim());
  const chosen =
    rated.find((source) => source.primary) ??
    [...rated].sort((left, right) => siteOrder(left.site) - siteOrder(right.site))[0];
  if (!chosen) return "";
  const key = chosen.site.trim().toLowerCase();
  return `${RATING_SITE_NAMES[key] || siteLabel(key, chosen.display_name)} rating`;
};

export const siteOrder = (site: string): number => {
  const index = PROVIDER_ORDER.indexOf(
    site.trim().toLowerCase() as (typeof PROVIDER_ORDER)[number],
  );
  return index === -1 ? PROVIDER_ORDER.length : index;
};

const compareSources = (left: GameSource, right: GameSource): number => {
  const orderDiff = siteOrder(left.site) - siteOrder(right.site);
  if (orderDiff !== 0) return orderDiff;
  return left.external_id.localeCompare(right.external_id);
};

export const buildSourceRows = (sources: GameSource[]): SourceRowViewModel[] => {
  const active = sources.filter((item) => !item.ignored).sort(compareSources);
  const canSwitchPrimary = active.filter(item => !item.turned_off).length > 1;
  return active.map((item) => ({
    site: item.site,
    displayName: siteLabel(item.site, item.display_name),
    externalId: item.external_id,
    url: item.url,
    origin: item.origin,
    primary: item.primary,
    ignored: false,
    turnedOff: !!item.turned_off,
    siteOff: !!item.site_off,
    rating: item.rating || "",
    ratingCount: item.rating_count ?? null,
    fromCatalog: item.origin === "group",
    canMakePrimary: !item.primary && !item.turned_off && canSwitchPrimary,
    canIgnore: item.origin === "group" && !item.site_off,
    canStopIgnoring: false,
    canTurnOff: item.origin === "own" && item.site !== "f95" && !item.site_off,
  }));
};

export const buildIgnoredSourceRows = (ignored: GameSource[]): SourceRowViewModel[] => {
  return ignored
    .filter((item) => item.ignored || item.origin === "group")
    .slice()
    .sort(compareSources)
    .map((item) => ({
      site: item.site,
      displayName: siteLabel(item.site, item.display_name),
      externalId: item.external_id,
      url: item.url,
      origin: "group",
      primary: false,
      ignored: true,
      turnedOff: false,
      siteOff: false,
      rating: "",
      ratingCount: null,
      fromCatalog: true,
      canMakePrimary: false,
      canIgnore: false,
      canStopIgnoring: true,
      canTurnOff: false,
    }));
};

export const otherStoreLinks = (
  links: StoreLink[] | undefined,
  activeSources: GameSource[],
  ignoredSources: GameSource[] = [],
): StoreLink[] => {
  if (!links?.length) return [];
  const sourceKeys = new Set<string>();
  for (const source of [...activeSources, ...ignoredSources]) {
    sourceKeys.add(`${source.site}:${source.external_id}`);
  }
  return links.filter(
    (link) =>
      !PROVIDER_SITES.has(link.source) &&
      !sourceKeys.has(`${link.source}:${link.id}`),
  );
};

export const hasSourcesSection = (
  activeRows: SourceRowViewModel[],
  ignoredRows: SourceRowViewModel[],
  otherLinks: StoreLink[],
): boolean => activeRows.length > 0 || ignoredRows.length > 0 || otherLinks.length > 0;

/** The Undo toast text after a Turn off, Turn on, Ignore or Restore. */
export const sourceChoiceMessage = (source: SourceRowViewModel, ignored: boolean): string => {
  if (source.origin === "own") {
    const what = source.site === "lc" ? "LewdCorner" : `${source.displayName} link`;
    return `${what} turned ${ignored ? "off" : "on"} for this game.`;
  }
  return ignored
    ? `Ignored ${source.displayName} from catalog.`
    : `Restored ${source.displayName} from catalog.`;
};

export const resetFieldLabel = (field: string): string =>
  RESET_FIELD_LABELS[field] || field;

export const formatSourcePreview = (value: string, maxLength = 120): string => {
  const collapsed = value.replace(/\s+/g, " ").trim();
  if (collapsed.length <= maxLength) return collapsed;
  return `${collapsed.slice(0, maxLength - 1).trimEnd()}…`;
};

export const resetTooltip = (field: string, sourceValue: string): string => {
  const label = resetFieldLabel(field);
  const preview = formatSourcePreview(sourceValue);
  return preview
    ? `Reset ${label.toLowerCase()} to source value: ${preview}`
    : `Reset ${label.toLowerCase()} to source value`;
};
