// SPDX-License-Identifier: GPL-3.0-or-later
export const SITE_SETTINGS_ID = "site-settings";
export const SITE_SETTINGS_HASH = `#${SITE_SETTINGS_ID}`;
export const SITE_SETTINGS_ROUTE = `/extension${SITE_SETTINGS_HASH}`;

export const EXTENSION_SITE_SWITCHES = [
  { name: "DLsite", description: "Add games from DLsite product pages." },
  { name: "VNDB", description: "Add visual novels from VNDB pages." },
  { name: "Ryuugames", description: "Add games from Ryuugames posts." },
  { name: "Steam", description: "Add games from Steam store pages." },
  { name: "LewdCorner", description: "Add games from LewdCorner threads." },
  { name: "LewdCorner downloads", description: "Use LewdCorner download links in wLib. Turn on LewdCorner first." },
  { name: "Buzzheavier downloads", description: "Download Buzzheavier mirrors in wLib." },
] as const;

/** An icon of extension/page-marks.js with its color from extension/content.css, on the same dark ground on every page. */
export interface ExtensionMark { mark: string; color: string; label: string }
export const EXTENSION_MARK_GROUND = "#1b2130";
export const EXTENSION_HIDDEN_GROUND = "#e5091a";

/** The icons on game links, by the switch of the extension settings that shows them. */
export const EXTENSION_ICON_GUIDE: readonly { setting: string; name: string; description: string; marks: readonly ExtensionMark[] }[] = [
  {
    setting: "iconWishlisted", name: "Wishlisted games", description: "The game is on your wishlist.",
    marks: [{ mark: "wishlisted", color: "#f9a8d4", label: "Wishlisted" }],
  },
  {
    setting: "iconStatus", name: "Games with a play status", description: "The game is in your library with this status.",
    marks: [
      { mark: "plan-to-play", color: "#93c5fd", label: "Plan to play" },
      { mark: "playing", color: "#86efac", label: "Playing" },
      { mark: "waiting", color: "#fbbf24", label: "Waiting for update" },
      { mark: "on-hold", color: "#fdba74", label: "On hold" },
      { mark: "completed", color: "#67e8f9", label: "Finished" },
      { mark: "archived", color: "#fda4af", label: "Archived" },
      { mark: "custom", color: "#d8b4fe", label: "Your own status" },
    ],
  },
  {
    setting: "iconLibrary", name: "Other library games", description: "The game is in your library, and you have not started it.",
    marks: [{ mark: "library", color: "#d8b4fe", label: "In your library" }],
  },
  {
    setting: "iconHidden", name: "Hidden games", description: "The game, its developer or one of its tags is on your Hidden list in Discover.",
    marks: [{ mark: "hidden", color: "#fff", label: "Hidden" }],
  },
];
