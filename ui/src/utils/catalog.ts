// SPDX-License-Identifier: GPL-3.0-or-later
import { formatDateTime, formatNumber, t, tCount } from "../i18n/index.ts";
import type { CatalogStatusResponse } from "../services/api";
import { formatSize } from "./torrentDownloads.ts";

export const CATALOG_SOURCE_LABELS: Record<string, string> = {
  f95: "F95Zone",
  lc: "LewdCorner",
  dlsite: "DLsite",
  ryuugames: "Ryuugames",
  vndb: "VNDB",
  steam: "Steam",
  itch: "itch.io",
  animesharing: "Anime-Sharing",
};

const SOURCE_ORDER = Object.keys(CATALOG_SOURCE_LABELS);

export const formatCatalogTime = (value: string | null | undefined): string => {
  if (!value) return t("settings.catalog.never");
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : formatDateTime(date);
};

export interface CatalogSourceLine {
  key: string;
  label: string;
  count: string;
  updated: string;
}

export const catalogSourceLines = (status: CatalogStatusResponse | null): CatalogSourceLine[] => {
  const sources = status?.sources ?? {};
  return Object.keys(sources)
    .sort((a, b) => {
      const order = (key: string) => (SOURCE_ORDER.includes(key) ? SOURCE_ORDER.indexOf(key) : SOURCE_ORDER.length);
      return order(a) - order(b) || a.localeCompare(b);
    })
    .map((key) => ({
      key,
      label: CATALOG_SOURCE_LABELS[key] ?? key,
      count: typeof sources[key]?.count === "number" ? formatNumber(sources[key].count) : "—",
      updated: formatCatalogTime(sources[key]?.updated_at),
    }));
};

export const catalogSummary = (status: CatalogStatusResponse | null): string => {
  if (!status) return t("settings.catalog.loading_catalog_status");
  if (status.success === false) return status.error || t("settings.catalog.could_not_read_the_catalog");
  if (!status.enabled) return t("settings.catalog.turned_off_wlib_does");
  if (status.checking && !status.installed) return t("settings.catalog.downloading_the_catalog");
  if (!status.installed) return t("settings.catalog.not_downloaded_yet");
  return t("settings.catalog.built", { catalog_time: formatCatalogTime(status.built_at) });
};

/** One line on optional catalog data (device-local, off by default). */
export const catalogOptionalSummary = (status: CatalogStatusResponse | null): string => {
  if (!status || status.success === false) return "";
  if (!status.enabled) return t("settings.catalog.turn_on_the_game_catalog");
  const optional = status.optional;
  if (!optional?.enabled) return t("settings.catalog.off_wlib_downloads_no_optional");
  const gallery = optional.packages.gallery;
  const releases = optional.packages.releases;
  const parts: string[] = [];
  if (gallery?.active) {
    const listings = tCount("settings.catalog.listings", gallery.rows);
    parts.push(t("settings.catalog.image_links", { listings }));
  }
  if (releases?.active) {
    const works = tCount("settings.catalog.visual_novels", releases.rows);
    parts.push(t("settings.catalog.vndb_releases", { works }));
  }
  if (parts.length) {
    const size = (gallery?.active ? gallery.size : 0) + (releases?.active ? releases.size : 0);
    return t("settings.catalog.optional_data", { data: parts.join("; "), size: formatSize(size) });
  }
  if (gallery || releases) return t("settings.catalog.waiting_for_data_that_matches");
  if (status.checking) return t("settings.catalog.downloading_optional_data");
  return t("settings.catalog.not_downloaded_yet");
};

/** Bytes the optional packages use on disk. */
export const catalogOptionalBytes = (status: CatalogStatusResponse | null): number =>
  Object.values(status?.optional?.packages ?? {}).reduce((sum, item) => sum + Math.max(0, item.size), 0);
