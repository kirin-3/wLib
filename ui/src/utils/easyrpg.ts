// SPDX-License-Identifier: GPL-3.0-or-later
// EasyRPG Player choice per game and the Auto detect reasons (core/easyrpg.py).
import { t } from "../i18n/index.ts";

export type EasyRpgMode = "" | "on" | "off";

export const normalizeEasyrpgMode = (value: unknown): EasyRpgMode => {
  const text = typeof value === "string" ? value.trim().toLowerCase() : "";
  return text === "on" || text === "off" ? text : "";
};

/** Why Auto detect keeps an RPG Maker 2000/2003 game on Wine, or "". */
export const easyrpgReasonText = (engine: string | undefined, reason: string | undefined): string => {
  if (engine !== "rm2k") return "";
  switch (reason) {
    case "easyrpg_missing": return t("game.easyrpg.easy_rpg_player");
    case "easyrpg_off": return t("game.easyrpg.easy_rpg_is_off");
    case "dynrpg": return t("game.easyrpg.this_game_uses_dyn_rpg");
    default: return "";
  }
};

/** True for an RPG Maker 2000/2003 target name (the mock's stand-in for the folder check). */
export const looksLikeRm2kTarget = (path: string): boolean => /(^|[\\/])rpg_rt\.exe$/i.test(path.trim());
