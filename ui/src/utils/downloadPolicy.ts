// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * Download source preferences (configure-game-download-sources): the order
 * editor's helpers, the words of the Settings and Game details controls, and
 * the browser mocks' copy of the backend ranking (`core/download_ranking.py`).
 * The app itself always shows the backend's ranking; the mocks use this copy.
 */
import type {
  DownloadPolicy,
  DownloadRanking,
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

const isSite = (value: unknown): value is DownloadSite =>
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

/** The order with `site` moved one step (`delta` -1 up, 1 down); unchanged at an end. */
export function moveSite(order: readonly DownloadSite[], site: DownloadSite, delta: -1 | 1): DownloadSite[] {
  const next = [...order];
  const index = next.indexOf(site);
  const target = index + delta;
  if (index < 0 || target < 0 || target >= next.length) return next;
  [next[index], next[target]] = [next[target] as DownloadSite, site];
  return next;
}

export const sameOrder = (a: readonly string[], b: readonly string[]): boolean =>
  a.length === b.length && a.every((site, index) => site === b[index]);

/** "Automatic …" or "LewdCorner, then F95Zone, …". */
export function orderSummary(order: readonly DownloadSite[] | undefined): string {
  const sites = normalizeOrder(order ?? []);
  if (!sites.length) return "Automatic: the site with the tracked version comes first";
  return sites.map(site => DOWNLOAD_POLICY_SITE_NAMES[site]).join(", then ");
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
    ? `Use the library order (${sites.map(site => DOWNLOAD_POLICY_SITE_NAMES[site]).join(", ")})`
    : "Use the library order (automatic)";
}
export const inheritPurchaseLabel = (global: boolean | undefined): string =>
  `Use the library setting (${global ? "prefer purchases" : "do not prefer"})`;

/** A short line for the Game details heading; "" when the game follows the library. */
export function gamePolicySummary(policy: DownloadPolicy | null | undefined): string {
  const parts: string[] = [];
  const order = gameOrderChoice(policy);
  if (order === "custom") parts.push(`Order: ${orderSummary(policy?.order)}`);
  if (order === "automatic") parts.push("Order: automatic");
  const purchase = gamePurchaseChoice(policy);
  if (purchase === "on") parts.push("Prefer purchases");
  if (purchase === "off") parts.push("Purchases not preferred");
  return parts.join(" · ");
}

// --- The ranking (a copy of core/download_ranking.py, for the browser mocks) -

const actionable = (version: string): boolean =>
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

export function reviewMessage(code: DownloadReviewCode, site: string, version: string, target: string): string {
  const name = DOWNLOAD_POLICY_SITE_NAMES[site as DownloadSite] ?? site;
  switch (code) {
    case "older_version": return `${name} has ${version}, older than the tracked version ${target}.`;
    case "different_version": return `${name} has ${version}, not the tracked version ${target}.`;
    case "unknown_version": return site === "dlsite"
      ? `Your DLsite purchase gives no version, so it may not be the tracked version ${target}.`
      : `${name} gives no version, so it may not be the tracked version ${target}.`;
    case "incomparable": return `${name} has ${version}, which wLib cannot compare with the tracked version ${target}.`;
    case "edition_uncertain": return "This DLsite purchase is a related listing, not this game's own DLsite link. It can be another edition or language.";
    default: return "";
  }
}

export interface EffectivePolicy {
  order: DownloadSite[];
  order_from: "game" | "global" | "default";
  prefer_purchases: boolean;
  purchases_from: "game" | "global" | "default";
}

/** The game's own keys over the global ones over automatic. */
export function effectivePolicy(game: DownloadPolicy | null | undefined, global: DownloadPolicy | null | undefined): EffectivePolicy {
  const own = game ?? {};
  const shared = global ?? {};
  const globalOrder = normalizeOrder(shared.order);
  const [order, orderFrom]: [DownloadSite[], EffectivePolicy["order_from"]] = own.order !== undefined
    ? [normalizeOrder(own.order), "game"]
    : globalOrder.length ? [globalOrder, "global"] : [[], "default"];
  const [prefer, preferFrom]: [boolean, EffectivePolicy["purchases_from"]] = own.prefer_purchases !== undefined
    ? [own.prefer_purchases, "game"]
    : shared.prefer_purchases ? [true, "global"] : [false, "default"];
  return { order, order_from: orderFrom, prefer_purchases: prefer, purchases_from: preferFrom };
}

export interface RankInput {
  latest_site?: string | null | undefined;
  latest_version?: string | null | undefined;
  primary_source?: string | null | undefined;
}

/** Ranks the offered sites as `rank_download_sites()` does. */
export function rankDownloadSites(
  game: RankInput,
  options: readonly DownloadSiteOption[],
  policy: EffectivePolicy,
  extra: { purchase?: "" | "exact" | "related"; unavailable?: Partial<Record<DownloadSite, string>> } = {},
): { sites: DownloadSiteOption[]; ranking: DownloadRanking } {
  const purchase = extra.purchase ?? "";
  const whyNot = extra.unavailable ?? {};
  const targetSite = game.latest_site || "";
  const versions = new Map(options.map(option => [option.site as string, option.version]));
  let target = (game.latest_version || "").trim() || (versions.get(targetSite === "both" ? "f95" : targetSite) ?? "").trim();
  if (!actionable(target)) target = "";
  const sites = options.map(option => {
    const found = reviewOf(option.site, option.version, target, targetSite);
    const review: DownloadReviewCode = option.site === "dlsite" && purchase === "related" ? "edition_uncertain" : found.review;
    return {
      site: option.site,
      version: option.version,
      older: found.older,
      review,
      review_message: reviewMessage(review, option.site, option.version, target),
      purchase: option.site === "dlsite" ? purchase : "",
    } satisfies DownloadSiteOption;
  });
  const bySite = new Map(sites.map(item => [item.site, item]));
  const offered = sites.map(item => item.site);
  const latest = targetSite;
  const primary = (game.primary_source || "").trim().toLowerCase();
  const automatic: DownloadSite | undefined = (offered as string[]).includes(latest) ? latest as DownloadSite
    : (latest === "" || latest === "both") && offered.includes("f95") ? "f95"
      : (offered as string[]).includes(primary) ? primary as DownloadSite : offered[0];
  const automaticOrder = automatic ? [automatic, ...offered.filter(site => site !== automatic)] : [];
  const ordered = policy.order.filter(site => bySite.has(site));
  let order = [...ordered, ...automaticOrder.filter(site => !ordered.includes(site))];
  const dlsite = bySite.get("dlsite");
  const promoted = policy.prefer_purchases && !!dlsite && dlsite.purchase === "exact" && !dlsite.review;
  if (promoted) order = ["dlsite", ...order.filter(site => site !== "dlsite")];
  order = [...order.filter(site => !bySite.get(site)?.review), ...order.filter(site => bySite.get(site)?.review)];
  const recommended = order[0] ?? null;
  let reasonCode: DownloadRanking["reason_code"] = "";
  let reason = "";
  if (recommended) {
    const name = DOWNLOAD_POLICY_SITE_NAMES[recommended];
    if (promoted && recommended === "dlsite") { reasonCode = "purchase"; reason = "Your verified DLsite purchase comes first."; }
    else if (ordered.includes(recommended)) {
      reasonCode = policy.order_from === "game" ? "game_order" : "global_order";
      reason = `${name} is the first available site in your download order${policy.order_from === "game" ? " for this game" : ""}.`;
    } else if (!target) { reasonCode = "automatic"; reason = `${name} opens first by default.`; }
    else if (!bySite.get(recommended)?.review) { reasonCode = "tracked"; reason = `${name} has the tracked version ${target}.`; }
    else {
      reasonCode = "automatic";
      reason = order.length > 1 ? `No site has a verified match; ${name} opens first.` : `${name} is the only site with downloads for this game.`;
    }
  }
  const notes: string[] = [];
  if (policy.prefer_purchases && recommended !== "dlsite") {
    if (dlsite?.review) notes.push(`Your DLsite purchase is not chosen: ${dlsite.review_message}`);
    else if (!dlsite && whyNot.dlsite) notes.push(`No verified DLsite purchase can be used: ${whyNot.dlsite}.`);
  }
  const first = policy.order[0];
  if (first && first !== recommended && !(first === "dlsite" && notes.length)) {
    const name = DOWNLOAD_POLICY_SITE_NAMES[first];
    const item = bySite.get(first);
    const message = item?.review_message ?? "";
    if (item && message) notes.push(`${name} is first in your download order, but ${/^(Your|This) /.test(message) ? message[0]!.toLowerCase() + message.slice(1) : message}`);
    else if (!item && whyNot[first]) notes.push(`${name} is first in your download order, but ${whyNot[first]}.`);
  }
  if (!policy.order.length && target && isSite(targetSite) && targetSite !== recommended && !bySite.has(targetSite) && whyNot[targetSite]) {
    notes.push(`${DOWNLOAD_POLICY_SITE_NAMES[targetSite]} has the tracked version, but ${whyNot[targetSite]}.`);
  }
  return {
    sites,
    ranking: {
      recommended,
      reason_code: reasonCode,
      reason,
      fallback: notes.join(" "),
      target_version: target,
      target_site: targetSite,
      order: [...policy.order],
      order_from: policy.order_from,
      prefer_purchases: policy.prefer_purchases,
      purchases_from: policy.purchases_from,
    },
  };
}

// --- The picker ---------------------------------------------------------------

/** The site switch's chip for a site that needs review. */
export const REVIEW_CHIPS: Record<Exclude<DownloadReviewCode, "">, string> = {
  older_version: "Older",
  different_version: "Other version",
  unknown_version: "Check version",
  incomparable: "Not comparable",
  edition_uncertain: "Check edition",
};
export const reviewChip = (option: Pick<DownloadSiteOption, "review" | "older">): string =>
  option.review ? REVIEW_CHIPS[option.review] : option.older ? "Older" : "";

/** The confirmation before a download from a site that needs review. */
export function reviewConfirmation(site: DownloadSite, message: string): { title: string; message: string; confirmLabel: string } {
  return {
    title: `Download from ${DOWNLOAD_POLICY_SITE_NAMES[site]}?`,
    message: `${message} wLib does not swap it for the tracked version by itself.`,
    confirmLabel: "Download this build",
  };
}
