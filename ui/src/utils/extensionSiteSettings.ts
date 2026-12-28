// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";

export const SITE_SETTINGS_ID = "site-settings";
export const SITE_SETTINGS_HASH = `#${SITE_SETTINGS_ID}`;
export const SITE_SETTINGS_ROUTE = `/extension${SITE_SETTINGS_HASH}`;

export const EXTENSION_SITE_SWITCHES = [
  { name: "DLsite", description: t("extension.add_games_from_dlsite_product") },
  { name: "VNDB", description: t("extension.add_visual_novels_from_vndb") },
  { name: "Ryuugames", description: t("extension.add_games_from_ryuugames_posts") },
  { name: "Steam", description: t("extension.add_games_from_steam_store") },
  { name: "LewdCorner", description: t("extension.add_games_from_lewdcorner_threads") },
  { name: t("extension.lewdcorner_downloads"), description: t("extension.use_lewdcorner_download_links") },
  { name: t("extension.buzzheavier_downloads"), description: t("extension.download_buzzheavier_mirrors_in_wlib") },
] as const;

/** An icon of extension/page-marks.js with its color from extension/content.css, on the same dark ground on every page. */
export interface ExtensionMark { mark: string; color: string; label: string }
export const EXTENSION_MARK_GROUND = "#17101c";
export const EXTENSION_HIDDEN_GROUND = "#e5091a";

/** The icons on game links, by the switch of the extension settings that shows them. */
export const EXTENSION_ICON_GUIDE: readonly { setting: string; name: string; description: string; marks: readonly ExtensionMark[] }[] = [
  {
    setting: "iconWishlisted", name: t("extension.wishlisted_games"), description: t("extension.game_is_on_your_wishlist"),
    marks: [{ mark: "wishlisted", color: "#f9a8d4", label: t("extension.wishlisted") }],
  },
  {
    setting: "iconStatus", name: t("extension.games_with_a_play_status"), description: t("extension.game_is_in_your_library"),
    marks: [
      { mark: "plan-to-play", color: "#93c5fd", label: t("extension.plan_to_play") },
      { mark: "playing", color: "#86efac", label: t("extension.playing") },
      { mark: "waiting", color: "#fbbf24", label: t("extension.waiting_for_update") },
      { mark: "on-hold", color: "#fdba74", label: t("extension.on_hold") },
      { mark: "completed", color: "#67e8f9", label: t("extension.finished") },
      { mark: "archived", color: "#fda4af", label: t("extension.archived") },
      { mark: "custom", color: "#d8b4fe", label: t("extension.your_own_status") },
    ],
  },
  {
    setting: "iconLibrary", name: t("extension.other_library_games"), description: t("extension.game_is_in_your_library_and_you_have_not"),
    marks: [{ mark: "library", color: "#ff4f93", label: t("extension.in_your_library") }],
  },
  {
    setting: "iconHidden", name: t("extension.hidden_games"), description: t("extension.game_its_developer"),
    marks: [{ mark: "hidden", color: "#fff", label: t("extension.hidden") }],
  },
];
