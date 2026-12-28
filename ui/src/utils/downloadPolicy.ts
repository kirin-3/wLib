// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * Download source preferences (configure-game-download-sources): the order
 * editor's helpers and the words of the Settings and Game details controls.
 * The app shows the backend's ranking (`core/download_ranking.py`); the browser
 * mocks have a copy of it in `services/mock/downloadRanking.ts`.
 */
import { t } from "../i18n/index.ts";
import type {
  DownloadPolicy,
  DownloadReviewCode,
  DownloadSite,
  DownloadSiteOption,
} from "../services/api";
import { compareVersions } from "./versionOrder.ts";

/** The build sites in switch order (`DOWNLOAD_SITES` in core/download_policy.py). */
export const DOWNLOAD_POLICY_SITES: readonly DownloadSite[] = ["f95", "lc", "dlsite", "ryuugames"];
export const DOWNLOAD_POLICY_SITE_NAMES: Record<DownloadSite, string> = {
  f95: "F95Zone",
  lc: "LewdCorner",
  dlsite: "DLsite",
  ryuugames: "Ryuugames",
};
const FORUMS: readonly string[] = ["f95", "lc"];

export const isSite = (value: unknown): value is DownloadSite =>
  typeof value === "string" && (DOWNLOAD_POLICY_SITES as readonly string[]).includes(value);

/** Known sites of a stored order, no repeats (unknown ids are dropped, as on the backend). */
export function normalizeOrder(value: unknown): DownloadSite[] {
  if (!Array.isArray(value)) return [];
  return [...new Set(value.filter(isSite))];
}

/** The order the editor shows: the stored sites first, then every other site in switch order. */
export const editableOrder = (order: readonly DownloadSite[] | undefined): DownloadSite[] => {
  const first = normalizeOrder(order ?? []);
  return [...first, ...DOWNLOAD_POLICY_SITES.filter(site => !first.includes(site))];
};

export const sameOrder = (a: readonly string[], b: readonly string[]): boolean =>
  a.length === b.length && a.every((site, index) => site === b[index]);

/** "Automatic …" or "LewdCorner, then F95Zone, …". */
export function orderSummary(order: readonly DownloadSite[] | undefined): string {
  const sites = normalizeOrder(order ?? []);
  if (!sites.length) return t("downloads.policy.automatic_order");
  return sites.map(site => DOWNLOAD_POLICY_SITE_NAMES[site]).reduce((before, next) => t("downloads.policy.then", { before, next }));
}

/** Game details: the order choice of a game's own policy. */
export type GameOrderChoice = "inherit" | "automatic" | "custom";
export const gameOrderChoice = (policy: DownloadPolicy | null | undefined): GameOrderChoice =>
  policy?.order === undefined ? "inherit" : policy.order.length ? "custom" : "automatic";

/** Game details: the purchase choice of a game's own policy. */
export type GamePurchaseChoice = "inherit" | "on" | "off";
export const gamePurchaseChoice = (policy: DownloadPolicy | null | undefined): GamePurchaseChoice =>
  policy?.prefer_purchases === undefined ? "inherit" : policy.prefer_purchases ? "on" : "off";

/** The words of the "Use the library setting" option, with what it is now. */
export function inheritOrderLabel(global: readonly DownloadSite[] | undefined): string {
  const sites = normalizeOrder(global ?? []);
  return sites.length
    ? t("downloads.policy.library_order", { sites: sites.map(site => DOWNLOAD_POLICY_SITE_NAMES[site]).join(t("common.list_separator")) })
    : t("downloads.policy.library_order_automatic");
}
export const inheritPurchaseLabel = (global: boolean | undefined): string =>
  global ? t("downloads.policy.library_setting_prefer") : t("downloads.policy.library_setting_not");

/** A short line for the Game details heading; "" when the game follows the library. */
export function gamePolicySummary(policy: DownloadPolicy | null | undefined): string {
  const parts: string[] = [];
  const order = gameOrderChoice(policy);
  if (order === "custom") parts.push(t("downloads.policy.order", { sites: orderSummary(policy?.order) }));
  if (order === "automatic") parts.push(t("downloads.policy.order_automatic"));
  const purchase = gamePurchaseChoice(policy);
  if (purchase === "on") parts.push(t("downloads.policy.prefer_purchases"));
  if (purchase === "off") parts.push(t("downloads.policy.purchases_not_preferred"));
  return parts.join(" · ");
}

// --- Whether a site has the tracked version (as in core/download_ranking.py) ---

export const actionable = (version: string): boolean =>
  !["", "unknown", "n/a", "na", "none", "null"].includes(version.trim().toLowerCase());

/** (older, review) of one offered site against the requested version. */
export function reviewOf(site: string, version: string, target: string, targetSite: string): { older: boolean; review: DownloadReviewCode } {
  if (!target) return { older: false, review: "" };
  if (site === "dlsite") return { older: false, review: "unknown_version" };
  if (!actionable(version)) {
    return { older: false, review: "unknown_version" };
  }
  if (site !== targetSite && (site === "ryuugames" || targetSite === "ryuugames")) return { older: false, review: "incomparable" };
  const order = compareVersions(version, target);
  if (order === 0) return { older: false, review: "" };
  if (order === null) return { older: false, review: "incomparable" };
  if (order < 0) return { older: FORUMS.includes(site), review: "older_version" };
  return { older: false, review: "different_version" };
}

// --- The picker ---------------------------------------------------------------

/** The site switch's chip for a site that needs review. */
export const REVIEW_CHIPS: Record<Exclude<DownloadReviewCode, "">, string> = {
  older_version: t("downloads.policy.older"),
  different_version: t("downloads.policy.other_version"),
  unknown_version: t("downloads.policy.check_version"),
  incomparable: t("downloads.policy.not_comparable"),
  edition_uncertain: t("downloads.policy.check_edition"),
};
export const reviewChip = (option: Pick<DownloadSiteOption, "review" | "older">): string =>
  option.review ? REVIEW_CHIPS[option.review] : option.older ? t("downloads.policy.older") : "";

/** The confirmation before a download from a site that needs review. */
export function reviewConfirmation(site: DownloadSite, message: string): { title: string; message: string; confirmLabel: string } {
  return {
    title: t("downloads.policy.review.title", { site: DOWNLOAD_POLICY_SITE_NAMES[site] }),
    message: `${message} ${t("downloads.policy.review.message")}`,
    confirmLabel: t("downloads.policy.review_confirmation.confirm_button"),
  };
}
