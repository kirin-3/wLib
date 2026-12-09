// SPDX-License-Identifier: GPL-3.0-or-later
import type { GameRecord, GameSource, SourceProvider, StoreLink } from "../services/api";

export const PROVIDER_ORDER = ["f95", "lc", "dlsite", "vndb", "ryuugames"] as const;
export const PROVIDER_SITES = new Set<string>(PROVIDER_ORDER);

type OwnSources = Partial<Pick<GameRecord, "f95_url" | "lc_url" | "lc_mode" | "links">>;

export function sourceInUse(game: OwnSources, site: string): boolean {
  if (site === "f95") return !!game.f95_url?.trim();
  if (site === "lc") return !!game.lc_url?.trim() && game.lc_mode !== "off";
  return PROVIDER_SITES.has(site) && !!game.links?.some((link) => link.source === site);
}

function versionSourceSites(game: OwnSources, catalogEnabled: boolean): string[] {
  const threads = ["f95", "lc"].filter(site => sourceInUse(game, site));
  if (threads.length) return threads;
  return catalogEnabled && sourceInUse(game, "ryuugames") ? ["ryuugames"] : [];
}

export function hasVersionSource(game: OwnSources, catalogEnabled: boolean): boolean {
  return versionSourceSites(game, catalogEnabled).length > 0;
}

export function updateCheckDescription(
  games: readonly OwnSources[], providers: readonly SourceProvider[], catalogEnabled: boolean,
): string {
  const inUse = new Set(games.flatMap(game => versionSourceSites(game, catalogEnabled)));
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
  rating: string;
  ratingCount: number | null;
  fromCatalog: boolean;
  canMakePrimary: boolean;
  canIgnore: boolean;
  canStopIgnoring: boolean;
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
    rating: item.rating || "",
    ratingCount: item.rating_count ?? null,
    fromCatalog: item.origin === "group",
    canMakePrimary: !item.primary && !item.turned_off && canSwitchPrimary,
    canIgnore: item.origin === "group",
    canStopIgnoring: false,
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
      rating: "",
      ratingCount: null,
      fromCatalog: true,
      canMakePrimary: false,
      canIgnore: false,
      canStopIgnoring: true,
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
