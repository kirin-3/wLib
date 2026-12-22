// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * Field source orders and per-game field choices (mirrors
 * core/metadata_preferences.py). Pure: no api, no Vue.
 */

export const ORDERABLE_FIELDS = [
  "title",
  "developer",
  "cover_image_path",
  "rating",
  "engine",
  "overview",
  "original_title",
  "language",
] as const;

export type OrderField = (typeof ORDERABLE_FIELDS)[number];

/** Fields Copy can make personal: site ratings stay read-only. */
export const COPYABLE_FIELDS: readonly OrderField[] = ORDERABLE_FIELDS.filter((field) => field !== "rating");

export const BUILTIN_PROVIDER_ORDER = [
  "f95",
  "lc",
  "dlsite",
  "vndb",
  "ryuugames",
  "steam",
  "itch",
  "animesharing",
] as const;

export const FORUM_PROVIDERS: ReadonlySet<string> = new Set(["f95", "lc"]);

export const PROVIDER_NAMES: Record<string, string> = {
  f95: "F95Zone",
  lc: "LewdCorner",
  dlsite: "DLsite",
  vndb: "VNDB",
  ryuugames: "Ryuugames",
  steam: "Steam",
  itch: "itch.io",
  animesharing: "Anime-Sharing",
};

export const FIELD_ORDER_LABELS: Record<OrderField, string> = {
  title: "Title",
  developer: "Developer",
  cover_image_path: "Cover image",
  rating: "Site rating",
  engine: "Engine",
  overview: "Description",
  original_title: "Original title",
  language: "Languages",
};

/** Settings groups: what the field describes. */
export const FIELD_ORDER_GROUPS: readonly { label: string; fields: readonly OrderField[] }[] = [
  { label: "Names", fields: ["title", "original_title", "developer"] },
  { label: "About the game", fields: ["overview", "language", "engine"] },
  { label: "Cover and rating", fields: ["cover_image_path", "rating"] },
];

// The providers that can give each field (core/sources/fields.py).
const CAPABLE: Record<OrderField, readonly string[]> = {
  title: ["f95", "lc", "dlsite", "vndb", "ryuugames", "steam", "itch", "animesharing"],
  developer: ["f95", "lc", "dlsite", "vndb", "ryuugames", "steam", "itch", "animesharing"],
  cover_image_path: ["f95", "lc", "dlsite", "vndb", "ryuugames", "steam", "itch"],
  rating: ["f95", "lc", "dlsite", "vndb", "steam"],
  engine: ["f95", "lc"],
  overview: ["f95", "lc", "dlsite", "vndb", "ryuugames", "steam", "itch"],
  original_title: ["f95", "lc", "dlsite", "vndb", "ryuugames"],
  language: ["f95", "lc", "ryuugames", "steam"],
};

export const isOrderField = (value: string): value is OrderField =>
  (ORDERABLE_FIELDS as readonly string[]).includes(value);

/** Providers that can give `field`, in built-in order. */
export const eligibleProviders = (field: OrderField): readonly string[] => CAPABLE[field];

/** The full order: the user's list, then the other capable providers built-in. */
export const effectiveOrder = (field: OrderField, order: readonly string[]): string[] => {
  const allowed = eligibleProviders(field);
  const chosen = order.filter((site, index) => allowed.includes(site) && order.indexOf(site) === index);
  return [...chosen, ...allowed.filter((site) => !chosen.includes(site))];
};

/** Why an order cannot be saved, or "" when it can (same checks as the bridge). */
export const orderError = (field: OrderField, order: readonly string[]): string => {
  const allowed = eligibleProviders(field);
  const seen = new Set<string>();
  for (const site of order) {
    if (seen.has(site)) return "Each source can be in the order only once.";
    seen.add(site);
    if (!(BUILTIN_PROVIDER_ORDER as readonly string[]).includes(site)) return "The order has an unknown source.";
    if (!allowed.includes(site)) return "A source in the order cannot give this field.";
  }
  return "";
};

/**
 * One field's order used for every field: what to store per field. A field takes
 * only the sites that can give it. Its other sites follow, in the order they have now.
 */
export const orderForAllFields = (
  order: readonly string[],
  current: (field: OrderField) => readonly string[],
): Record<OrderField, string[]> => Object.fromEntries(ORDERABLE_FIELDS.map((field) => {
  const own = effectiveOrder(field, current(field));
  return [field, storedOrder(field, effectiveOrder(field, [...order, ...own]))];
})) as Record<OrderField, string[]>;

/**
 * The order to store for a full order: [] when it equals the automatic
 * order (the field goes back to automatic), else the full order.
 */
export const storedOrder = (field: OrderField, full: readonly string[]): string[] => {
  const automatic = effectiveOrder(field, []);
  return full.length === automatic.length && full.every((site, index) => automatic[index] === site)
    ? []
    : [...full];
};

/** "Automatic" or the first providers of an order, for a collapsed row. */
export const orderSummary = (field: OrderField, order: readonly string[], shown = 3): string => {
  if (!order.length) return "Automatic";
  const names = effectiveOrder(field, order).map((site) => PROVIDER_NAMES[site] ?? site);
  const head = names.slice(0, shown).join(", ");
  return names.length > shown ? `${head}, …` : head;
};

/** The choice that follows a listing: forum threads follow their slot. */
export const choiceFor = (site: string, externalId: string): string =>
  FORUM_PROVIDERS.has(site) || !externalId ? site : `${site}:${externalId}`;

/** Whether a stored choice (`site` or `site:id`) names this listing. */
export const choiceMatches = (choice: string, site: string, externalId: string): boolean => {
  if (!choice) return false;
  const at = choice.indexOf(":");
  const choiceSite = at < 0 ? choice : choice.slice(0, at);
  if (choiceSite !== site) return false;
  if (at < 0) return true;
  return choice.slice(at + 1).toLowerCase() === externalId.toLowerCase();
};

/** A short label for a stored choice: "DLsite RJ01" or "F95Zone". */
export const choiceLabel = (choice: string): string => {
  const at = choice.indexOf(":");
  const site = at < 0 ? choice : choice.slice(0, at);
  const name = PROVIDER_NAMES[site] ?? site;
  return at < 0 ? name : `${name} ${choice.slice(at + 1)}`;
};

/** A plain sentence that says where a field's value comes from. */
export const reasonText = (
  reason: string,
  siteName: string,
  field: OrderField,
  dormant = "",
  policy = false,
): string => {
  const label = FIELD_ORDER_LABELS[field].toLowerCase();
  const fallback = policy
    ? "Your chosen source is not available on this device. You can change this in Settings. "
    : dormant
      ? `Your choice ${choiceLabel(dormant)} has no value for ${label} now. It comes back when it has one. `
      : "";
  switch (reason) {
    case "protected":
      return "Your value. Sources do not change it.";
    case "selected":
      return `Follows ${siteName} for this game.`;
    case "inherited":
      return `${fallback}From ${siteName}, the primary source of this game.`;
    case "ordered":
      return `${fallback}From ${siteName}, first in your order for ${label}.`;
    case "automatic":
      return `${fallback}From ${siteName}, in the automatic order.`;
    default:
      return `${fallback}No source has a value for ${label}. The current value stays.`;
  }
};
