// SPDX-License-Identifier: GPL-3.0-or-later
// The one-line state that a closed Settings group shows. `attention` marks
// something that the user must do or finish, so a closed group never hides it.
import { formatFixed, t, tCountPlain } from "../i18n/index.ts";
import type { CatalogStatusResponse, DownloadAccounts, TorrentSeedMode } from "../services/api";
import { siteLabel } from "./gameSources.ts";
import { SEED_MODE_OPTIONS } from "./torrentSettings.ts";

export interface GroupSummary {
  text: string;
  attention: boolean;
}
const plain = (text: string): GroupSummary => ({ text, attention: false });
const warn = (text: string): GroupSummary => ({ text, attention: true });
const CHECKING = plain(t("settings.summary.checking"));
const NOT_LOADED = warn(t("settings.summary.could_not_load"));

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
  const count = connected ? tCountPlain("settings.summary.accounts_connected", connected) : t("settings.summary.no_accounts_connected");
  const failed = state.unfinished.find((host) => state.failed.includes(host));
  const open = state.unfinished[0];
  const problem = state.megaNeedsCode ? t("settings.summary.mega_needs_your_code")
    : failed ? t("settings.summary.did_not_connect", { failed: ACCOUNT_NAMES[failed] })
      : open ? t("settings.summary.is_not_connected_yet", { open: ACCOUNT_NAMES[open] })
        : !state.dlsiteOff && accounts.dlsite?.expired ? t("settings.summary.dlsite_sign_in_expired") : "";
  if (!problem) return plain(count);
  return warn(connected ? `${problem} · ${count}` : problem);
}

/** With a watch folder, torrents go to another client, and the seeding choice does nothing. */
export function torrentsSummary(loaded: boolean, failed: boolean, mode: TorrentSeedMode, watchFolder: string): GroupSummary {
  const loading = loadingSummary(loaded, failed);
  if (loading) return loading;
  if (watchFolder.trim()) return plain(t("settings.summary.sent_to_your_torrent_client"));
  return plain(SEED_MODE_OPTIONS.find((option) => option.value === mode)?.label ?? t("settings.summary.ask_each_time"));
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
  const count = t("settings.summary.of", { on, number: formatFixed(state.sites.length) });
  const [first] = state.problems;
  if (!first) return plain(state.overridden ? t("settings.summary.not_used_here", { sites: count }) : count);
  return warn(tCountPlain("settings.summary.sites_need_attention", state.problems.length, { site: siteLabel(first), sites: count }));
}

export function catalogGroupSummary(status: CatalogStatusResponse | null): GroupSummary {
  if (!status) return CHECKING;
  if (status.success === false) return NOT_LOADED;
  if (!status.enabled) return plain(t("settings.summary.off"));
  if (status.last_error) return warn(t("settings.summary.last_check_failed"));
  if (status.optional?.enabled && status.optional.last_error) return warn(t("settings.summary.optional_data_download_failed"));
  if (!status.installed) return plain(status.checking ? t("settings.summary.downloading") : t("settings.summary.not_downloaded_yet"));
  return plain(status.optional?.enabled ? t("settings.summary.on_with_optional_data") : t("settings.summary.on"));
}
