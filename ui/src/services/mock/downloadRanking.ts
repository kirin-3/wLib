// SPDX-License-Identifier: GPL-3.0-or-later
// A copy of the backend's download ranking (`core/download_ranking.py`) with the same texts.
import { t } from "../../i18n/index.ts";
import type { DownloadPolicy, DownloadRanking, DownloadReviewCode, DownloadSite, DownloadSiteOption } from "../api";
import { DOWNLOAD_POLICY_SITE_NAMES, actionable, isSite, normalizeOrder, reviewOf } from "../../utils/downloadPolicy.ts";

/** Why a site that the game could use is not offered. */
export type WhyNot = "off" | "no_thread" | "lc_plus" | "no_link" | "purchase_expired" | "purchase_signed_out" | "purchase_missing";

const nameOf = (site: string): string => DOWNLOAD_POLICY_SITE_NAMES[site as DownloadSite] ?? site;

export function reviewMessage(code: DownloadReviewCode, site: string, version: string, target: string): string {
  const name = nameOf(site);
  switch (code) {
    case "older_version": return t("downloads.ranking.older", { name, version, target });
    case "different_version": return t("downloads.ranking.different", { name, version, target });
    case "unknown_version": return site === "dlsite"
      ? t("downloads.ranking.purchase_no_version", { target })
      : t("downloads.ranking.no_version", { name, target });
    case "incomparable": return t("downloads.ranking.incomparable", { name, version, target });
    case "edition_uncertain": return t("downloads.ranking.related_purchase");
    default: return "";
  }
}

function firstButReview(code: DownloadReviewCode, site: string, version: string, target: string): string {
  const name = nameOf(site);
  switch (code) {
    case "older_version": return t("downloads.ranking.first_but_older", { name, version, target });
    case "different_version": return t("downloads.ranking.first_but_different", { name, version, target });
    case "unknown_version": return site === "dlsite"
      ? t("downloads.ranking.first_but_purchase_no_version", { name, target })
      : t("downloads.ranking.first_but_no_version", { name, target });
    case "incomparable": return t("downloads.ranking.first_but_incomparable", { name, version, target });
    case "edition_uncertain": return t("downloads.ranking.first_but_related_purchase", { name });
    default: return "";
  }
}

function firstButMissing(reason: WhyNot, site: string): string {
  const name = nameOf(site);
  switch (reason) {
    case "off": return t("downloads.ranking.first_but_off", { name });
    case "no_thread": return t("downloads.ranking.first_but_no_thread", { name });
    case "lc_plus": return t("downloads.ranking.first_but_lc_plus", { name });
    case "no_link": return t("downloads.ranking.first_but_no_link", { name });
    case "purchase_expired": return t("downloads.ranking.first_but_purchase_expired", { name });
    case "purchase_signed_out": return t("downloads.ranking.first_but_purchase_signed_out", { name });
    case "purchase_missing": return t("downloads.ranking.first_but_purchase_missing", { name });
  }
}

function trackedButMissing(reason: WhyNot, site: string): string {
  const name = nameOf(site);
  switch (reason) {
    case "off": return t("downloads.ranking.tracked_but_off", { name });
    case "no_thread": return t("downloads.ranking.tracked_but_no_thread", { name });
    case "lc_plus": return t("downloads.ranking.tracked_but_lc_plus", { name });
    case "no_link": return t("downloads.ranking.tracked_but_no_link", { name });
    case "purchase_expired": return t("downloads.ranking.tracked_but_purchase_expired", { name });
    case "purchase_signed_out": return t("downloads.ranking.tracked_but_purchase_signed_out", { name });
    case "purchase_missing": return t("downloads.ranking.tracked_but_purchase_missing", { name });
  }
}

function noPurchase(reason: WhyNot): string {
  switch (reason) {
    case "off": return t("downloads.ranking.purchase_off");
    case "purchase_expired": return t("downloads.ranking.purchase_expired");
    case "purchase_signed_out": return t("downloads.ranking.purchase_signed_out");
    default: return t("downloads.ranking.purchase_missing");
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
  extra: { purchase?: "" | "exact" | "related"; unavailable?: Partial<Record<DownloadSite, WhyNot>> } = {},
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
    if (promoted && recommended === "dlsite") { reasonCode = "purchase"; reason = t("downloads.ranking.purchase_first"); }
    else if (ordered.includes(recommended)) {
      reasonCode = policy.order_from === "game" ? "game_order" : "global_order";
      reason = policy.order_from === "game"
        ? t("downloads.ranking.first_in_game_order", { name }) : t("downloads.ranking.first_in_order", { name });
    } else if (!target) { reasonCode = "automatic"; reason = t("downloads.ranking.opens_first", { name }); }
    else if (!bySite.get(recommended)?.review) { reasonCode = "tracked"; reason = t("downloads.ranking.has_tracked", { name, target }); }
    else {
      reasonCode = "automatic";
      reason = order.length > 1 ? t("downloads.ranking.no_match", { name }) : t("downloads.ranking.only_site", { name });
    }
  }
  const notes: string[] = [];
  if (policy.prefer_purchases && recommended !== "dlsite") {
    if (dlsite?.review) notes.push(t("downloads.ranking.purchase_not_chosen", { reason: dlsite.review_message }));
    else if (!dlsite && whyNot.dlsite) notes.push(noPurchase(whyNot.dlsite));
  }
  const first = policy.order[0];
  if (first && first !== recommended && !(first === "dlsite" && notes.length)) {
    const item = bySite.get(first);
    const missing = whyNot[first];
    if (item?.review) notes.push(firstButReview(item.review, first, item.version, target));
    else if (!item && missing) notes.push(firstButMissing(missing, first));
  }
  const trackedMissing = isSite(targetSite) ? whyNot[targetSite] : undefined;
  if (!policy.order.length && target && isSite(targetSite) && targetSite !== recommended && !bySite.has(targetSite) && trackedMissing) {
    notes.push(trackedButMissing(trackedMissing, targetSite));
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
