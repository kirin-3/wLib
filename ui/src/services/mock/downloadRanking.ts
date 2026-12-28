// SPDX-License-Identifier: GPL-3.0-or-later
// A copy of the backend's download ranking (`core/download_ranking.py`) with its English text.
import type { DownloadPolicy, DownloadRanking, DownloadReviewCode, DownloadSite, DownloadSiteOption } from "../api";
import { DOWNLOAD_POLICY_SITE_NAMES, actionable, isSite, normalizeOrder, reviewOf } from "../../utils/downloadPolicy.ts";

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
    // python-text: a message that starts with "Your" or "This" goes on in lower case, as in core/download_ranking.py.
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
