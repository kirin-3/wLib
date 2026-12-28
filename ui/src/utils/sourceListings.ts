// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import type { SourceListing, SourceListingProvider, SourceListingRelation } from "../services/api";
import { observationLabels, observationPreview, observationSource } from "./listingObservations.ts";

/** Forum threads change only through Migrate; the other sites can be chosen. */
const FORUM_SITES = new Set(["f95", "lc"]);

export const RELATION_LABELS: Record<SourceListingRelation, string> = {
  own: t("game.listings.your_link"),
  partner: t("game.listings.catalog_match"),
  alternative: t("game.listings.same_work"),
  canonical: t("game.listings.same_work"),
  ambiguous: t("game.listings.several_works"),
};

export interface ListingRowView {
  key: string;
  site: string;
  externalId: string;
  url: string;
  /** "Same work · English" and similar. */
  label: string;
  own: boolean;
  ignored: boolean;
  isDefault: boolean;
  isChosen: boolean;
  /** Make it the provider's listing. */
  canUse: boolean;
  /** "Turn off" (own) or "Ignore" (catalog). */
  canIgnore: boolean;
  /** "Turn on" (own) or "Stop ignoring" (catalog). */
  canRestore: boolean;
  /** A forum thread that only Migrate can make the game's thread. */
  canReplace: boolean;
  replaceKey: string;
  /** Short labels of the listing's community evidence, to compare listings. */
  observations: string[];
  observedFrom: string;
  /** A qualified list preview image, or "". */
  previewUrl: string;
}

export interface ListingGroupView {
  site: string;
  displayName: string;
  /** Go back to the automatic listing. */
  canReset: boolean;
  /** Shown when the chosen listing is not available now. */
  note: string;
  rows: ListingRowView[];
}

const rowLabel = (listing: SourceListing): string =>
  [RELATION_LABELS[listing.relation] ?? listing.relation, listing.language].filter(Boolean).join(" · ");

const rowView = (listing: SourceListing): ListingRowView => {
  const forum = FORUM_SITES.has(listing.site);
  const ownForum = listing.own && forum;
  return {
    key: listing.key,
    site: listing.site,
    externalId: listing.external_id,
    url: listing.url,
    label: rowLabel(listing),
    own: listing.own,
    ignored: listing.ignored,
    isDefault: listing.default,
    isChosen: listing.chosen,
    canUse: listing.selectable && !listing.default,
    // The game's own threads are turned off in the Sources list above.
    canIgnore: !ownForum && !listing.ignored,
    canRestore: !ownForum && listing.ignored,
    canReplace: forum && !listing.own && !listing.ignored && listing.relation !== "ambiguous" && Boolean(listing.replace_key),
    replaceKey: listing.replace_key,
    observations: listing.ignored ? [] : observationLabels(listing.observations),
    observedFrom: listing.ignored ? "" : observationSource(listing.observations),
    previewUrl: listing.ignored ? "" : observationPreview(listing.observations),
  };
};

/**
 * Include saved choices and any listing missing from the main source rows,
 * even a lone alternative or a choice whose whole provider disappeared.
 */
export function buildListingGroups(providers: readonly SourceListingProvider[] | undefined): ListingGroupView[] {
  return (providers ?? [])
    .filter(({ listings, chosen_id }) => Boolean(chosen_id) || listings.length > 1 ||
      listings.some(row => !row.default && !row.own && row.relation !== "partner"))
    .map((provider) => ({
      site: provider.site,
      displayName: provider.display_name,
      canReset: Boolean(provider.chosen_id),
      note: provider.dormant
        ? provider.listings.some(row => row.default)
          ? t("game.listings.chosen_gone_default", { site: provider.display_name, id: provider.chosen_id })
          : t("game.listings.chosen_gone", { site: provider.display_name, id: provider.chosen_id })
        : "",
      rows: provider.listings.map(rowView),
    }));
}

/** How many listings the game does not use now (the disclosure count). */
export function otherListingCount(groups: readonly ListingGroupView[]): number {
  return groups.reduce((count, group) => count + group.rows.filter((row) => !row.isDefault).length, 0);
}

/** The Undo toast text after a listing choice. */
export function listingChoiceMessage(displayName: string, externalId: string): string {
  return externalId
    ? t("game.listings.now_uses_listing", { display_name: displayName, external_id: externalId })
    : t("game.listings.uses_the_automatic_listing_again", { display_name: displayName });
}
