// SPDX-License-Identifier: GPL-3.0-or-later
// The one-line state that a closed Settings group shows. `attention` marks
// something that the user must do or finish, so a closed group never hides it.
import type { CatalogStatusResponse, DownloadAccounts, TorrentSeedMode } from "../services/api";
import { siteLabel } from "./gameSources.ts";
import { SEED_MODE_OPTIONS } from "./torrentSettings.ts";

export interface GroupSummary {
  text: string;
  attention: boolean;
}
const plain = (text: string): GroupSummary => ({ text, attention: false });
const warn = (text: string): GroupSummary => ({ text, attention: true });
const CHECKING = plain("Checking…");
const NOT_LOADED = warn("Could not load");

/** The state of a group that has no values yet, or null when it loaded. */
export const loadingSummary = (loaded: boolean, failed: boolean): GroupSummary | null =>
  loaded ? null : failed ? NOT_LOADED : CHECKING;

export type AccountHost = "pixeldrain" | "mega" | "rpdl" | "dlsite";
export const ACCOUNT_NAMES: Record<AccountHost, string> = { pixeldrain: "Pixeldrain", mega: "MEGA", rpdl: "RPDL", dlsite: "DLsite" };

export interface AccountsState {
  accounts: DownloadAccounts | null;
  failedToLoad: boolean;
  /** Hosts with something typed in the sign-in form that did not go through yet. */
  unfinished: readonly AccountHost[];
  /** Hosts whose last sign-in failed. */
  failed: readonly AccountHost[];
  megaNeedsCode: boolean;
  /** DLsite is turned off in Sources, so its row does not show. */
  dlsiteOff: boolean;
}

export function accountsSummary(state: AccountsState): GroupSummary {
  const { accounts } = state;
  if (!accounts) return state.failedToLoad ? NOT_LOADED : CHECKING;
  const hosts = (Object.keys(ACCOUNT_NAMES) as AccountHost[]).filter((host) => host !== "dlsite" || !state.dlsiteOff);
  const connected = hosts.filter((host) => accounts[host]?.connected).length;
  const count = connected ? `${connected} ${connected === 1 ? "account" : "accounts"} connected` : "No accounts connected";
  const failed = state.unfinished.find((host) => state.failed.includes(host));
  const open = state.unfinished[0];
  const problem = state.megaNeedsCode ? "MEGA needs your code"
    : failed ? `${ACCOUNT_NAMES[failed]} did not connect`
      : open ? `${ACCOUNT_NAMES[open]} is not connected yet`
        : !state.dlsiteOff && accounts.dlsite?.expired ? "DLsite sign-in expired" : "";
  if (!problem) return plain(count);
  return warn(connected ? `${problem} · ${count}` : problem);
}

/** With a watch folder, torrents go to another client, and the seeding choice does nothing. */
export function torrentsSummary(loaded: boolean, failed: boolean, mode: TorrentSeedMode, watchFolder: string): GroupSummary {
  const loading = loadingSummary(loaded, failed);
  if (loading) return loading;
  if (watchFolder.trim()) return plain("Sent to your torrent client");
  return plain(SEED_MODE_OPTIONS.find((option) => option.value === mode)?.label ?? "Ask each time");
}

export interface SitesState {
  loaded: boolean;
  failed: boolean;
  /** Every site with a switch. */
  sites: readonly string[];
  off: readonly string[];
  /** Sites whose last check failed in a way that the user can fix. */
  problems: readonly string[];
  /** This device uses its own site list, so this one applies only to the other devices. */
  overridden: boolean;
}

export function sitesSummary(state: SitesState): GroupSummary {
  if (!state.loaded || !state.sites.length) return state.failed ? NOT_LOADED : CHECKING;
  const on = state.sites.filter((site) => !state.off.includes(site)).length;
  const count = `${on} of ${state.sites.length} on`;
  const [first] = state.problems;
  if (!first) return plain(state.overridden ? `${count} · not used on this device` : count);
  return warn(`${state.problems.length === 1 ? `${siteLabel(first)} needs` : `${state.problems.length} sites need`} attention · ${count}`);
}

export function catalogGroupSummary(status: CatalogStatusResponse | null): GroupSummary {
  if (!status) return CHECKING;
  if (status.success === false) return NOT_LOADED;
  if (!status.enabled) return plain("Off");
  if (status.last_error) return warn("Last check failed");
  if (status.optional?.enabled && status.optional.last_error) return warn("Optional data download failed");
  if (!status.installed) return plain(status.checking ? "Downloading…" : "Not downloaded yet");
  return plain(status.optional?.enabled ? "On, with optional data" : "On");
}
