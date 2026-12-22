// SPDX-License-Identifier: GPL-3.0-or-later
import type {
  GameMatchCandidate,
  GameRecord,
  GameSource,
  SourceBenefit,
  SourceProvider,
  SourceRole,
  SourceSummaryFallback,
  SourceSummaryProvider,
  StoreLink,
} from "../services/api";
import { isFieldLocked } from "./metadataLocks.ts";
import { normalizeLcThreadUrl } from "./lewdcorner.ts";
import { isInstalled } from "./ownership.ts";
import { compareVersions } from "./versionOrder.ts";
import { f95ThreadId } from "./addGameForm.ts";
import { observationLabels, observationSource } from "./listingObservations.ts";

export const PROVIDER_ORDER = ["f95", "lc", "dlsite", "vndb", "ryuugames", "steam", "itch", "animesharing"] as const;
export const PROVIDER_SITES = new Set<string>(PROVIDER_ORDER);

type OwnSources = Partial<Pick<GameRecord, "f95_url" | "lc_url" | "lc_mode" | "links" | "ignored_sources">>;

/** Provider ids the user turned off in Settings (`sources_off`). */
export type SitesOff = readonly string[];

// The backend's rule (`core/sources/identity.py` `source_in_use()`): no source
// of a site turned off in Settings; the LC thread unless turned off for the
// game; the F95 thread unless its key is in the game's ignored sources; and
// another provider site while one of its links is not ignored (a game may hold
// several listings of a site; the first one not ignored, or the one the user
// chose, is its default).
export function sourceInUse(game: OwnSources, site: string, sitesOff: SitesOff = []): boolean {
  if (sitesOff.includes(site)) return false;
  if (site === "f95") {
    const id = f95ThreadId(game.f95_url);
    return !!id && !(game.ignored_sources ?? []).includes(`f95:${id}`);
  }
  if (site === "lc") return !!game.lc_url?.trim() && game.lc_mode !== "off";
  if (!PROVIDER_SITES.has(site)) return false;
  const ignored = game.ignored_sources ?? [];
  return (game.links ?? []).some((item) => item.source === site && !ignored.includes(`${site}:${item.id}`));
}

// The backend's rule (`core/sources/identity.py` `has_check_source()`): a
// thread in use; else, for a game that uses no thread, a Ryuugames link (its
// version is read live, catalog on or off) or a VNDB link (values and status
// are read live).
function versionSourceSites(game: OwnSources, sitesOff: SitesOff): string[] {
  const threads = ["f95", "lc"].filter(site => sourceInUse(game, site, sitesOff));
  if (threads.length) return threads;
  return sourceInUse(game, "ryuugames", sitesOff) ? ["ryuugames"] : [];
}

export function hasCheckSource(game: OwnSources, sitesOff: SitesOff = []): boolean {
  return versionSourceSites(game, sitesOff).length > 0 || sourceInUse(game, "vndb", sitesOff);
}

export function updateCheckDescription(
  games: readonly OwnSources[], providers: readonly SourceProvider[], catalogEnabled: boolean,
  sitesOff: SitesOff = [],
): string {
  const inUse = new Set(games.flatMap(game => versionSourceSites(game, sitesOff)));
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
  steam: "Steam",
  itch: "itch.io",
  animesharing: "Anime-Sharing",
};

export const RESET_FIELD_LABELS: Record<string, string> = {
  title: "Title",
  developer: "Developer",
  cover_image_path: "Cover image",
  rating: "Rating",
  engine: "Engine",
  overview: "Description",
  original_title: "Original title",
  language: "Languages",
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
  /** VNDB's development status ("Completed", "Cancelled", "In development"), or "". */
  statusLabel: string;
  fromCatalog: boolean;
  canMakePrimary: boolean;
  canIgnore: boolean;
  canStopIgnoring: boolean;
  /** The game's own link of any site but F95. */
  canTurnOff: boolean;
  /** A catalog partner the user can save to the game. */
  canAttach: boolean;
  /** Short labels of the listing's community evidence (catalog only). */
  observations: string[];
  /** Where and when that evidence was read, for a tooltip; "" when unknown. */
  observedFrom: string;
}

const DEV_STATUS_LABELS: Record<string, string> = {
  completed: "Completed",
  abandoned: "Cancelled",
  ongoing: "In development",
};

/** The label of a status source's last status (VNDB); "" when never read. */
export const devStatusLabel = (status: string | undefined): string => DEV_STATUS_LABELS[status ?? ""] ?? "";

export const siteLabel = (site: string, fallback = ""): string => {
  const key = site.trim().toLowerCase();
  return SITE_LABELS[key] || fallback || site;
};

const RATING_SITE_NAMES: Record<string, string> = { f95: "F95", lc: "LC", ryuugames: "Ryuu" };

export const ratingSiteName = (site: string | undefined): string => (
  site && PROVIDER_SITES.has(site) ? RATING_SITE_NAMES[site] || siteLabel(site) : ""
);

// The source whose rating the game shows: the primary source's rating, else
// the first source in the default order that has one (the resolver's rule).
const ratedSource = (sources: GameSource[]): GameSource | undefined => {
  const rated = sources.filter((source) => !source.ignored && !source.turned_off && source.rating.trim());
  return (
    rated.find((source) => source.primary) ??
    [...rated].sort((left, right) => siteOrder(left.site) - siteOrder(right.site))[0]
  );
};

const sourceRatingLabel = (site: string, displayName = ""): string => {
  const key = site.trim().toLowerCase();
  return `${RATING_SITE_NAMES[key] || siteLabel(key, displayName)} rating`;
};

// The label of the rating that the game shows. "" when no loaded source has a rating.
export const ratingSourceLabel = (sources: GameSource[]): string => {
  const chosen = ratedSource(sources);
  return chosen ? sourceRatingLabel(chosen.site, chosen.display_name) : "";
};

export interface ShownRating {
  /** "F95 rating", "DLsite rating", or "Rating" when the site is not known. */
  label: string;
  /** The score without the review count, for example "4.6/5"; "" when there is none. */
  value: string;
  /** The full rating text, for the weighted score. */
  rating: string;
  ratingCount: number | null;
  /** `site:externalId` of the source row that gives the rating; "" when it comes from the game record. */
  sourceKey: string;
}

/** "4.6/5 (312 reviews)" -> "4.6/5". The count shows in its own line. */
export const ratingScore = (rating: string): string => rating.replace(/\s*\([^)]*\)\s*$/, "").trim();

/**
 * The one rating Game Detail shows for the game. It comes from the same
 * source rows as the Sources list (primary first), so the two never disagree.
 * Before the sources load, or when no source has a rating, the game record's
 * rating is used.
 */
export const shownRating = (
  sources: GameSource[],
  game: Partial<Pick<GameRecord, "rating" | "rating_count" | "rating_site" | "metadata_locked" | "locked_fields">> | null | undefined,
): ShownRating => {
  const locked = isFieldLocked(game?.metadata_locked, game?.locked_fields, "rating");
  const chosen = locked ? undefined : ratedSource(sources);
  if (chosen) {
    return {
      label: sourceRatingLabel(chosen.site, chosen.display_name),
      value: ratingScore(chosen.rating),
      rating: chosen.rating,
      ratingCount: chosen.rating_count ?? null,
      sourceKey: `${chosen.site}:${chosen.external_id}`,
    };
  }
  const rating = String(game?.rating || "").trim();
  const site = ratingSiteName(game?.rating_site);
  return {
    label: rating && site ? `${site} rating` : "Rating",
    value: ratingScore(rating),
    rating,
    ratingCount: typeof game?.rating_count === "number" ? game.rating_count : null,
    sourceKey: "",
  };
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
    statusLabel: devStatusLabel(item.dev_status),
    fromCatalog: item.origin === "group",
    canMakePrimary: !item.primary && !item.turned_off && canSwitchPrimary,
    canIgnore: item.origin === "group" && !item.site_off,
    canStopIgnoring: false,
    canTurnOff: item.origin === "own" && !item.site_off,
    canAttach: item.origin === "group" && !!item.attachable && !item.site_off,
    observations: item.turned_off ? [] : observationLabels(item.observations),
    observedFrom: item.turned_off ? "" : observationSource(item.observations),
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
      statusLabel: "",
      fromCatalog: true,
      canMakePrimary: false,
      canIgnore: false,
      canStopIgnoring: true,
      canTurnOff: false,
      canAttach: false,
      observations: [],
      observedFrom: "",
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

/** The closed Sources line: the main source in use and how many others, "F95Zone + 2 more". */
export const sourcesLineText = (
  rows: readonly Pick<SourceRowViewModel, "displayName" | "primary" | "turnedOff" | "siteOff">[],
): string => {
  const used = rows.filter((row) => !row.turnedOff && !row.siteOff);
  const first = used.find((row) => row.primary) ?? used[0];
  if (!first) return rows.length ? "No source in use" : "None";
  return used.length > 1 ? `${first.displayName} + ${used.length - 1} more` : first.displayName;
};

/** The Undo toast text after a Turn off, Turn on, Ignore or Restore. */
export const sourceChoiceMessage = (source: SourceRowViewModel, ignored: boolean): string => {
  if (source.origin === "own") {
    const what = source.site === "lc" || source.site === "f95"
      ? source.displayName
      : `${source.displayName} link`;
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

// What saving a partner adds (`core/sources/issues.py` `BENEFIT_ORDER`).
const BENEFIT_ORDER: readonly SourceBenefit[] = ["version", "status", "build", "artwork", "gallery", "metadata"];
const BENEFIT_TEXT: Record<SourceBenefit, string> = {
  version: "version checks",
  status: "development status",
  build: "downloads",
  artwork: "artwork",
  gallery: "screenshots",
  metadata: "game details",
};

/** The benefits of one or more identities, once each, in backend order. */
export const mergeBenefits = (lists: readonly (readonly SourceBenefit[])[]): SourceBenefit[] => {
  const found = new Set(lists.flat());
  return BENEFIT_ORDER.filter((item) => found.has(item));
};

/** "Adds version checks, development status, and downloads", or "". */
export const describeBenefits = (benefits: readonly SourceBenefit[]): string => {
  const names = mergeBenefits([benefits]).map((item) => BENEFIT_TEXT[item]);
  if (!names.length) return "";
  return `Adds ${new Intl.ListFormat("en", { type: "conjunction" }).format(names)}`;
};

const listText = (items: readonly SourceBenefit[]): string =>
  new Intl.ListFormat("en", { type: "conjunction" }).format(items.map((item) => BENEFIT_TEXT[item]));

/**
 * The benefit line of a suggested partner. Benefits that local values back
 * ("observed") are "Adds …"; the provider's other capabilities are only
 * "Can add …", so a possible gain never reads as one that is there now.
 * Without `observed` (an older answer) every benefit reads as "Adds".
 */
export const describeSuggestion = (
  benefits: readonly SourceBenefit[],
  observed?: readonly SourceBenefit[] | undefined,
): string => {
  if (!observed) return describeBenefits(benefits);
  const all = mergeBenefits([benefits]);
  const seen = all.filter((item) => observed.includes(item));
  const potential = all.filter((item) => !observed.includes(item));
  const parts: string[] = [];
  if (seen.length) parts.push(`Adds ${listText(seen)}`);
  if (potential.length) parts.push(`${seen.length ? "can" : "Can"} add ${listText(potential)}`);
  return parts.join("; ");
};

/**
 * The benefit line of a migrate candidate: what its identities on empty
 * sites add, "Adds nothing new" for a library row without one, "" when the
 * backend did not judge it (Discover and import previews).
 */
export const candidateBenefitText = (candidate: {
  benefits?: Record<string, SourceBenefit[]> | undefined;
  useful?: boolean | undefined;
}): string => {
  if (!candidate.benefits) return "";
  const text = describeBenefits(mergeBenefits(Object.values(candidate.benefits)));
  return text || (candidate.useful === false ? "Adds nothing new" : "");
};

/** Only a newly attached, active checker can cause a migration skip. */
export function migrationSkip(
  game: OwnSources & Pick<GameRecord, "exe_path" | "version">,
  candidate: Pick<GameMatchCandidate, "source_versions" | "identities">,
  selected: readonly string[],
  sitesOff: SitesOff = [],
): string {
  const installed = game.version?.trim();
  if (!isInstalled(game) || !installed) return "";
  const added = new Set<string>();
  for (const item of candidate.identities ?? []) {
    if (!selected.includes(item.key) || sitesOff.includes(item.site) || game.ignored_sources?.includes(item.key)) continue;
    if (item.site === "f95" && f95ThreadId(game.f95_url) === item.id) continue;
    if (item.site === "lc" && (game.lc_mode === "off" || normalizeLcThreadUrl(game.lc_url) === item.url)) continue;
    if (game.links?.some(link => link.source === item.site)) continue;
    added.add(item.site);
  }
  if (["f95", "lc"].some(site => added.has(site) || sourceInUse(game, site, sitesOff))) added.delete("ryuugames");
  const catalog = Object.entries(candidate.source_versions ?? {}).find(([site, value]) => added.has(site) && value.trim())?.[1].trim();
  if (!catalog || /^(unknown|n\/a|na|none|null)$/i.test(catalog)) return "";
  return compareVersions(installed, catalog) === null ? catalog : "";
}

// ---------------------------------------------------------------------------
// Compact Sources summary (redesign-game-source-management)
// ---------------------------------------------------------------------------

// "primary" shows as the row's Primary badge, not in the role words.
const ROLE_ORDER: readonly Exclude<SourceRole, "primary">[] = ["details", "cover", "rating", "version", "status"];
const ROLE_LABELS: Record<Exclude<SourceRole, "primary">, string> = {
  details: "Details",
  cover: "Cover",
  rating: "Rating",
  version: "Version checks",
  status: "Development status",
};

export interface SourceSummaryRow {
  key: string;
  site: string;
  displayName: string;
  externalId: string;
  url: string;
  primary: boolean;
  fromCatalog: boolean;
  /** Turned off for this game or in Settings: it has no role now. */
  inactive: boolean;
  inactiveLabel: string;
  rating: string;
  /** "Details · Cover · Version checks"; "Not used now" when turned off. */
  roleText: string;
  /** "1 more on F95Zone", "3 more on DLsite" or "". */
  alternatesText: string;
  /** A catalog partner the user can save to the game. */
  canAttach: boolean;
}

/** The roles of one provider in a fixed order, as words. A source in use
 * without a role fills fields only when the others have no value. */
export const sourceRoleText = (roles: readonly SourceRole[]): string => {
  const known = ROLE_ORDER.filter((role) => roles.includes(role));
  return known.length ? known.map((role) => ROLE_LABELS[role]).join(" · ") : "Used only when others have no value";
};

/**
 * One row per provider for the compact summary. Store links that are not
 * sources and personal bookmarks are never rows: they stay links.
 */
export const buildSourceSummaryRows = (providers: readonly SourceSummaryProvider[]): SourceSummaryRow[] =>
  providers
    .filter((item) => PROVIDER_SITES.has(item.site))
    .slice()
    .sort((left, right) => siteOrder(left.site) - siteOrder(right.site))
    .map((item) => {
      const inactive = item.turned_off || item.site_off;
      return {
        key: `${item.site}:${item.external_id}`,
        site: item.site,
        displayName: siteLabel(item.site, item.display_name),
        externalId: item.external_id,
        url: item.url,
        primary: item.primary && !inactive,
        fromCatalog: item.origin === "group",
        inactive,
        inactiveLabel: item.site_off ? "Turned off in Settings" : item.turned_off ? "Turned off" : "",
        rating: inactive ? "" : item.rating,
        roleText: inactive ? "Not used now" : sourceRoleText(item.roles),
        alternatesText: item.alternates > 0
          ? `${item.alternates} more on ${siteLabel(item.site, item.display_name)}`
          : "",
        canAttach: item.origin === "group" && item.attachable && !inactive,
      };
    });

/**
 * Why a field shows another source than the game's saved choice. A choice
 * of a site that is off on this device is never named ("policy").
 */
export const sourceFallbackText = (fallback: SourceSummaryFallback): string => {
  const label = resetFieldLabel(fallback.field);
  const shown = fallback.display_name || siteLabel(fallback.site);
  const instead = shown ? ` ${shown} is used for now.` : " The saved value stays.";
  if (fallback.reason === "policy") {
    return `${label}: your chosen source is not available on this device.${instead} You can change this in Settings.`;
  }
  const chosen = fallback.choice_name || "your chosen source";
  return `${label}: ${chosen} has no value now.${instead}`;
};
