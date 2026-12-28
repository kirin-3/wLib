// SPDX-License-Identifier: GPL-3.0-or-later
import { formatDateTime, t } from "../i18n/index.ts";
import type { DownloadSite, DownloadSiteOption, GameRecord, LcPlusCheck, LcPlusTier } from "../services/api";

import { sourceInUse } from "./gameSources.ts";
import { reviewOf } from "./downloadPolicy.ts";

export type LewdCornerMode = "" | "on" | "off";

export function normalizeLcThreadUrl(value: unknown): string {
  if (typeof value !== "string" || !value.trim()) return "";
  const text = value.trim();
  const input = /^(www\.)?lewdcorner\.com\//i.test(text) ? `https://${text}` : text;
  try {
    const url = new URL(input);
    if (
      !/^https?:\/\//i.test(input) || !["https:", "http:"].includes(url.protocol)
      || !["lewdcorner.com", "www.lewdcorner.com"].includes(url.hostname)
      || url.username || url.password || url.port
    ) return "";
    const id = /^\/threads\/(?:[^/]+\.)?([0-9]+)(?:\/.*)?$/i.exec(url.pathname)?.[1]?.replace(/^0+/, "");
    return id ? `https://lewdcorner.com/threads/${id}/` : "";
  } catch {
    return "";
  }
}

/** Show the LC field for an existing thread or when thread discovery is enabled. */
export function showLcFields(
  game: Partial<Pick<GameRecord, "lc_url" | "lc_mode" | "f95_url">>,
  enabled: boolean,
): boolean {
  return enabled || !!game.lc_url;
}

type UpdateThread = Pick<GameRecord, "f95_url" | "lc_url" | "lc_mode">;

export function latestSiteLabel(
  game: UpdateThread & Pick<GameRecord, "latest_site">,
): string {
  if (game.latest_site === "ryuugames") return t("frame.on_site", { site: "Ryuugames" });
  if (!sourceInUse(game, "f95") || !sourceInUse(game, "lc")) return "";
  if (game.latest_site === "lc") return t("frame.on_site", { site: "LewdCorner" });
  if (game.latest_site === "f95") return t("frame.on_site", { site: "F95Zone" });
  return "";
}


type DownloadThread = UpdateThread & Pick<
  GameRecord,
  "latest_site" | "latest_version" | "f95_latest_version" | "lc_latest_version" | "lc_catalog_tier" | "links" | "ignored_sources" | "dlsite_owned"
>;

/**
 * The build picker's sites for a game, in provider order, as the backend's
 * `download_sites()`: the F95 thread and the LC thread in use, a DLsite work
 * the stored account bought, and an own Ryuugames link in use. Sites turned
 * off in Settings (`sites_off`) are left out. Only a forum version that
 * compares lower than the tracked version is "older"; DLsite has no version
 * and Ryuugames its own numbering.
 */
export function downloadSites(
  game: DownloadThread,
  settings: { lc_plus?: boolean; sites_off?: readonly string[] },
  catalogTier = game.lc_catalog_tier,
): DownloadSiteOption[] {
  const off = settings.sites_off ?? [];
  const sites: DownloadSite[] = [];
  if (sourceInUse(game, "f95", off)) sites.push("f95");
  if (sourceInUse(game, "lc", off) && (settings.lc_plus || catalogTier?.toLowerCase() !== "premium")) {
    sites.push("lc");
  }
  if (game.dlsite_owned && !off.includes("dlsite")) sites.push("dlsite");
  if (sourceInUse(game, "ryuugames", off)) sites.push("ryuugames");
  const latest = game.latest_site || "";
  return sites.map(site => {
    const version = site === "f95" ? game.f95_latest_version || ""
      : site === "lc" ? game.lc_latest_version || ""
      : site === "ryuugames" && latest === "ryuugames" ? game.latest_version || ""
      : "";
    // Older only by evidence: a forum version lower than the tracked one.
    const versions: Record<string, string> = { f95: game.f95_latest_version || "", lc: game.lc_latest_version || "" };
    const target = (game.latest_version || "").trim() || versions[latest === "both" ? "f95" : latest] || "";
    const { older } = reviewOf(site, version, target, latest);
    return { site, version, older };
  });
}

/** The site the picker opens on, as the backend's `default_download_site()`. */
export function defaultDownloadSite(
  game: Pick<GameRecord, "latest_site"> & Partial<Pick<GameRecord, "primary_source">>,
  sites: DownloadSiteOption[],
): DownloadSite | "" {
  const offered = sites.map(option => option.site);
  const latest = game.latest_site || "";
  if ((offered as string[]).includes(latest)) return latest as DownloadSite;
  if ((latest === "" || latest === "both") && offered.includes("f95")) return "f95";
  const primary = (game.primary_source || "").trim().toLowerCase();
  if ((offered as string[]).includes(primary)) return primary as DownloadSite;
  return offered[0] || "";
}

/** "Detected: Plus / Standard / Not detected yet" for the LC Plus setting in Auto, with the time of the check when it is known. */
export function lcPlusDetectedText(tier: LcPlusTier, checkedAt = ""): string {
  const detected = tier === "plus" ? t("frame.lewdcorner.detected_plus") : tier === "standard" ? t("frame.lewdcorner.detected_standard") : t("frame.lewdcorner.not_detected_yet");
  const checked = lcPlusCheckedAt(checkedAt);
  return checked ? t("frame.lewdcorner.checked_at", { detected, when: checked }) : detected;
}

/** Why "Check again" is disabled, or "" when it can run. */
export function lcPlusCheckReason(check: LcPlusCheck, lcEnabled: boolean): string {
  if (!lcEnabled) return t("frame.lewdcorner.turn_on_find_lewd_corner");
  if (check === "no_catalog") return t("frame.lewdcorner.the_game_catalog_must");
  if (check === "no_extension") return t("frame.lewdcorner.open_a_browser");
  return "";
}

/** When the tier was last checked, in the user's locale; "" when never. */
export function lcPlusCheckedAt(value: string): string {
  const time = value ? Date.parse(value) : NaN;
  return Number.isNaN(time) ? "" : formatDateTime(new Date(time), { dateStyle: "medium", timeStyle: "short" });
}
