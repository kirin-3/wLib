// SPDX-License-Identifier: GPL-3.0-or-later
// The gallery choice of one game (customize-game-artwork-and-tags): follow
// the automatic order, show one source, or combine sources in an order.
// Pure helpers for GameGallerySources.vue; the backend checks every choice.
import { t } from "../i18n/index.ts";

export const GALLERY_MODES = ["auto", "provider", "combine"] as const;
export type GalleryMode = (typeof GALLERY_MODES)[number];

/** Forum threads, the saved list, then the store galleries (backend order). */
export const GALLERY_SOURCE_IDS = ["f95", "lc", "stored", "itch", "steam", "dlsite", "vndb"] as const;
export type GallerySourceId = (typeof GALLERY_SOURCE_IDS)[number];

export function isGallerySource(value: unknown): value is GallerySourceId {
  return typeof value === "string" && (GALLERY_SOURCE_IDS as readonly string[]).includes(value);
}

export interface GalleryChoice {
  mode: GalleryMode;
  sources: GallerySourceId[];
}

export const GALLERY_MODE_LABELS: Record<GalleryMode, string> = {
  auto: t("game.gallery.automatic"),
  provider: t("game.gallery.one_source"),
  combine: t("game.gallery.combine_sources"),
};

export const GALLERY_MODE_HINTS: Record<GalleryMode, string> = {
  auto: t("game.gallery.f95zone_then_lewdcorner_then_saved"),
  provider: t("game.gallery.only_the_source_you_pick"),
  combine: t("game.gallery.checked_sources_in_this_order"),
};

/** Labels for store artwork classes; core and personal images have none. */
export const CONTENT_LABELS: Record<string, string> = {
  mature: t("game.gallery.mature"),
  unclassified: t("game.gallery.unclassified"),
};

export function contentLabel(content: string | undefined): string {
  return CONTENT_LABELS[content ?? ""] ?? "";
}

export function normalizeChoice(value: { mode?: string; sources?: readonly string[] } | null | undefined): GalleryChoice {
  const mode = (GALLERY_MODES as readonly string[]).includes(value?.mode ?? "") ? (value?.mode as GalleryMode) : "auto";
  if (mode === "auto") return { mode, sources: [] };
  return { mode, sources: [...new Set(value?.sources ?? [])].filter(isGallerySource) };
}

/** The choice after the user picks a mode; `available` is the listed order. */
export function withMode(choice: GalleryChoice, mode: GalleryMode, available: readonly GallerySourceId[]): GalleryChoice | null {
  if (mode === "auto") return { mode, sources: [] };
  if (mode === "provider") {
    const first = choice.sources[0] ?? available[0];
    return first ? { mode, sources: [first] } : null;
  }
  const sources = choice.sources.length ? [...choice.sources] : [...available];
  return sources.length ? { mode, sources } : null;
}

/** One source for "One source". */
export function withSource(_choice: GalleryChoice, site: GallerySourceId): GalleryChoice {
  return { mode: "provider", sources: [site] };
}

/** Check or uncheck a source of a combined gallery; null when it would be empty. */
export function toggleCombined(choice: GalleryChoice, site: GallerySourceId, on: boolean): GalleryChoice | null {
  const sources = choice.sources.filter((item) => item !== site);
  if (on) sources.push(site);
  return sources.length ? { mode: "combine", sources } : null;
}

/** Move a checked source up (-1) or down (1) in a combined gallery. */
export function moveCombined(choice: GalleryChoice, site: GallerySourceId, delta: -1 | 1): GalleryChoice {
  const sources = [...choice.sources];
  const from = sources.indexOf(site);
  const to = from + delta;
  if (from < 0 || to < 0 || to >= sources.length) return choice;
  [sources[from], sources[to]] = [sources[to] as GallerySourceId, sources[from] as GallerySourceId];
  return { mode: "combine", sources };
}

/** Rows in display order: a combined gallery lists its checked sources first. */
export function orderedRows<T extends { id: GallerySourceId }>(rows: readonly T[], choice: GalleryChoice): T[] {
  if (choice.mode !== "combine") return [...rows];
  const rank = (row: T) => {
    const index = choice.sources.indexOf(row.id);
    return index < 0 ? choice.sources.length : index;
  };
  return [...rows].sort((a, b) => rank(a) - rank(b));
}

export function sameChoice(a: GalleryChoice, b: GalleryChoice): boolean {
  return a.mode === b.mode && a.sources.length === b.sources.length && a.sources.every((site, i) => b.sources[i] === site);
}
