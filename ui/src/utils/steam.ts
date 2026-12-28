// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";

/** "Name (123456)": two accounts can have the same name. Only the number when Steam has no name for it. */
export const steamAccountLabel = (account: string, names: Record<string, string> | undefined): string =>
  names?.[account] ? `${names[account]} (${account})` : account;

export const steamStateLabel = (state?: string): string => ({
  linked: t("settings.steam.in_steam"),
  pending_add: t("settings.steam.waiting_to_close"),
  pending_update: t("settings.steam.waiting_to_close"),
  pending_removal: t("settings.steam.waiting_to_be_removed"),
  user_removed: t("settings.steam.removed_in_steam"),
  not_in_steam: t("settings.steam.not_in_steam"),
}[state || "not_in_steam"] || t("settings.steam.not_in_steam"));

export const showSteamGameControl = (platform: string, state: { success?: boolean; reason?: string }): boolean =>
  platform === "linux" && state.success === true && state.reason !== "wishlisted";

export const steamIneligibleNote = (reason?: string): string => ({
  missing_file: t("settings.steam.game_file_was_not_found"),
  browser_game: t("settings.steam.browser_games_open"),
}[reason || ""] || "");
