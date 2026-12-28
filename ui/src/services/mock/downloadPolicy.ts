// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * Browser mocks for download source preferences (same payload shapes as the
 * bridge, configure-game-download-sources). The global policy is kept in
 * `wlib-mock-download-policy`; a game's own policy in its `download_policy`.
 *
 * Mock cases for the picker:
 * - "wlib-mock-dlsite" (see dlsiteAccount.ts) and a game with `dlsite_owned`
 *   offer DLsite. Signing out ("") or "expired" after the picker opened
 *   makes the DLsite download refuse with the sign-in message (lost access).
 * - "wlib-mock-dlsite-purchase" = "related": the purchase is a related
 *   listing (another edition or language), so it needs review.
 */
import type {
  DownloadPolicy,
  DownloadPolicyResponse,
  DownloadPolicySite,
  DownloadSite,
  DownloadSiteOption,
  GameDownloadPolicyChangeResponse,
  GameDownloadPolicyResponse,
  GameRecord,
} from "../api";
import {
  DOWNLOAD_POLICY_SITES,
  DOWNLOAD_POLICY_SITE_NAMES,
  normalizeOrder,
} from "../../utils/downloadPolicy.ts";
import { effectivePolicy, rankDownloadSites } from "./downloadRanking.ts";
import { sourceInUse } from "../../utils/gameSources.ts";
import { isRecord, readMockGames } from "./games";
import { readMockSettings } from "./settings";
import { mockDlsiteAccount } from "./dlsiteAccount";

const POLICY_KEY = "wlib-mock-download-policy";
const PURCHASE_KEY = "wlib-mock-dlsite-purchase";
const SITE_ERROR = { success: false, error: "A chosen site does not offer downloads.", error_code: "unknown_site" } as const;
const INVALID = { success: false, error: "The download choice is not valid.", error_code: "invalid_policy" } as const;

const storage = (key: string): string => {
  try {
    return localStorage.getItem(key) || "";
  } catch {
    return "";
  }
};

const normalize = (value: unknown): DownloadPolicy => {
  if (!isRecord(value)) return {};
  const policy: DownloadPolicy = {};
  if (Array.isArray(value.order)) policy.order = normalizeOrder(value.order);
  if (typeof value.prefer_purchases === "boolean") policy.prefer_purchases = value.prefer_purchases;
  return policy;
};

export const readMockDownloadPolicy = (): DownloadPolicy => {
  try {
    return normalize(JSON.parse(storage(POLICY_KEY) || "{}"));
  } catch {
    return {};
  }
};

const writeGlobal = (policy: DownloadPolicy): void => {
  const stored: DownloadPolicy = {};
  if (policy.order?.length) stored.order = policy.order;
  if (policy.prefer_purchases) stored.prefer_purchases = true;
  try {
    localStorage.setItem(POLICY_KEY, JSON.stringify(stored));
  } catch {
    // Ignore storage errors in restricted previews.
  }
};

const writeMockGames = (games: GameRecord[]): void => {
  try {
    localStorage.setItem("wlib-mock-games", JSON.stringify(games));
  } catch {
    // Ignore storage errors in restricted previews.
  }
};

const full = (policy: DownloadPolicy): Required<DownloadPolicy> => ({
  order: policy.order ?? [],
  prefer_purchases: !!policy.prefer_purchases,
});

const sites = (): DownloadPolicySite[] => {
  const off = readMockSettings().effective_sources_off;
  return DOWNLOAD_POLICY_SITES.map((site) => ({ site, display_name: DOWNLOAD_POLICY_SITE_NAMES[site], enabled: !off.includes(site) }));
};

/** The checks of `validate_download_policy()`; a key that is left out stays unset. */
const validate = (value: unknown): DownloadPolicy | typeof SITE_ERROR | typeof INVALID => {
  if (!isRecord(value) || Object.keys(value).some((key) => key !== "order" && key !== "prefer_purchases")) return INVALID;
  const policy: DownloadPolicy = {};
  if ("order" in value) {
    if (!Array.isArray(value.order)) return INVALID;
    const order: DownloadSite[] = [];
    for (const site of value.order) {
      if (typeof site !== "string" || !(DOWNLOAD_POLICY_SITES as readonly string[]).includes(site) || order.includes(site as DownloadSite)) return SITE_ERROR;
      order.push(site as DownloadSite);
    }
    policy.order = order;
  }
  if ("prefer_purchases" in value) {
    if (typeof value.prefer_purchases !== "boolean") return INVALID;
    policy.prefer_purchases = value.prefer_purchases;
  }
  return policy;
};

export const mockGetDownloadPolicy = (): DownloadPolicyResponse => ({
  success: true,
  policy: full(readMockDownloadPolicy()),
  sites: sites(),
});

export const mockSetDownloadPolicy = (value: unknown): DownloadPolicyResponse => {
  const wanted = validate(value);
  if ("success" in wanted) return wanted;
  const current = readMockDownloadPolicy();
  writeGlobal({ ...current, ...wanted });
  return { success: true, policy: full(readMockDownloadPolicy()), previous: full(current) };
};

export const mockResetDownloadPolicy = (): DownloadPolicyResponse => {
  const previous = full(readMockDownloadPolicy());
  writeGlobal({});
  return { success: true, policy: full({}), previous };
};

export const mockGetGameDownloadPolicy = (gameId: number): GameDownloadPolicyResponse => {
  const game = readMockGames().find((item) => item.id === gameId);
  if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
  const own = normalize(game.download_policy);
  const global = readMockDownloadPolicy();
  return {
    success: true,
    game_id: gameId,
    game_policy: own,
    global_policy: full(global),
    effective: effectivePolicy(own, global),
    sites: sites(),
  };
};

export const mockSetGameDownloadPolicy = (gameId: number, value: unknown, replace: unknown): GameDownloadPolicyChangeResponse => {
  const games = readMockGames();
  const game = games.find((item) => item.id === gameId);
  if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
  const before = game.download_policy ?? null;
  let next: DownloadPolicy | null;
  if (value === null || value === "inherit") {
    next = replace === true ? null : before ? {} : null;
  } else {
    if (!isRecord(value)) return INVALID;
    const cleared = Object.keys(value).filter((key) => value[key] === null);
    const kept = Object.fromEntries(Object.entries(value).filter(([, item]) => item !== null));
    const wanted = validate(kept);
    if ("success" in wanted) return wanted;
    if (replace === true) next = wanted;
    else {
      next = { ...normalize(before), ...wanted };
      if (cleared.includes("order")) delete next.order;
      if (cleared.includes("prefer_purchases")) delete next.prefer_purchases;
    }
  }
  const changed = JSON.stringify(next) !== JSON.stringify(before);
  if (changed) {
    if (next === null) delete game.download_policy;
    else game.download_policy = next;
    writeMockGames(games);
  }
  return {
    success: true,
    changed,
    previous: before ? normalize(before) : null,
    game_policy: normalize(next),
    changed_game_ids: [gameId],
  };
};

/** The picker's ranking for a mock game: the same rules as `rank_sites()`. */
export function mockRankSites(game: GameRecord, offered: DownloadSiteOption[]) {
  const settings = readMockSettings();
  const off = settings.effective_sources_off;
  const account = mockDlsiteAccount();
  if (account.expired) offered = offered.filter((item) => item.site !== "dlsite");
  const offeredSites = offered.map((option) => option.site);
  const unavailable: Partial<Record<DownloadSite, string>> = {};
  for (const site of DOWNLOAD_POLICY_SITES) {
    if (offeredSites.includes(site)) continue;
    if (off.includes(site)) unavailable[site] = "it is turned off in Settings";
    else if (site === "f95" || site === "lc") {
      if (!sourceInUse(game, site, off)) unavailable[site] = `this game has no ${DOWNLOAD_POLICY_SITE_NAMES[site]} thread`;
      else if (site === "lc") unavailable[site] = "this is an LC Plus thread";
    } else if (site === "dlsite") {
      unavailable[site] = account.expired ? "your DLsite sign-in expired" : account.connected ? "this DLsite account has no purchase of this game" : "you are not signed in to DLsite";
    } else unavailable[site] = "this game has no Ryuugames link";
  }
  const purchase = offeredSites.includes("dlsite") ? (storage(PURCHASE_KEY) === "related" ? "related" : "exact") : "";
  return rankDownloadSites(game, offered, effectivePolicy(game.download_policy, readMockDownloadPolicy()), { purchase, unavailable });
}

/** The DLsite start check of `check_dlsite_access()`: the sign-in can be lost after the picker opened. */
export function mockDlsiteAccessError(): string {
  const account = mockDlsiteAccount();
  if (account.expired) return "Your DLsite sign-in expired. Sign in again in Settings → Downloads.";
  if (!account.connected) return "Sign in to DLsite in Settings → Downloads first.";
  return "";
}
