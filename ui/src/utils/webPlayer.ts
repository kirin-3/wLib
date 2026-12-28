// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import { normalizeLaunchMode } from "./launchMode.ts";

export type HtmlPlayerChoice = "" | "builtin" | "browser";
export type WebPlayer = "builtin" | "browser" | null;

export const HTML_PLAYER_OPTIONS = [
  { value: "", label: t("game.web_player.use_settings_default") },
  { value: "builtin", label: t("game.web_player.built_in_player") },
  { value: "browser", label: t("game.web_player.system_browser") },
] as const;

export const normalizeHtmlPlayer = (value: unknown): HtmlPlayerChoice =>
  value === "builtin" || value === "browser" ? value : "";

export const isHtmlTarget = (target: string): boolean => /\.html?$/i.test((target || "").trim());
const isFlashTarget = (target: string): boolean => /\.swf$/i.test((target || "").trim());

// Mirrors core/web_launch.py: which player a launch target opens in, or null
// when the launch is not a web launch (other files, Wine/Proton, Custom command).
export const resolveWebPlayer = (
  target: string,
  launchMode: unknown,
  htmlPlayer: unknown,
  builtinSetting: boolean | undefined,
  platform: string,
): WebPlayer => {
  const html = isHtmlTarget(target);
  if (!html && !isFlashTarget(target)) return null;
  const mode = normalizeLaunchMode(launchMode);
  if (platform !== "windows" && mode !== "auto" && mode !== "native") return null;
  if (!html) return "builtin";
  return normalizeHtmlPlayer(htmlPlayer) || (builtinSetting === false ? "browser" : "builtin");
};

export const HTML_PLAYER_FIRST_USE_NOTICE = "html_player_first_use";

// Launch results carry either a message or a notice code.
export const launchNoticeMessage = (notice: string): string =>
  notice === HTML_PLAYER_FIRST_USE_NOTICE
    ? t("game.web_player.this_game_now_opens")
    : notice;
