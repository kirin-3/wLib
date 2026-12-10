// SPDX-License-Identifier: GPL-3.0-or-later
// EasyRPG Player choice per game and the Auto Detect reasons (core/easyrpg.py).

export type EasyRpgMode = "" | "on" | "off";

export const normalizeEasyrpgMode = (value: unknown): EasyRpgMode => {
  const text = typeof value === "string" ? value.trim().toLowerCase() : "";
  return text === "on" || text === "off" ? text : "";
};

/** Why Auto Detect keeps an RPG Maker 2000/2003 game on Wine, or "". */
export const easyrpgReasonText = (engine: string | undefined, reason: string | undefined): string => {
  if (engine !== "rm2k") return "";
  switch (reason) {
    case "easyrpg_missing": return "EasyRPG Player is not installed.";
    case "easyrpg_off": return "EasyRPG is off for this game.";
    case "dynrpg": return "this game uses DynRPG plugins, which EasyRPG does not run.";
    default: return "";
  }
};

/** True for an RPG Maker 2000/2003 target name (the mock's stand-in for the folder check). */
export const looksLikeRm2kTarget = (path: string): boolean => /(^|[\\/])rpg_rt\.exe$/i.test(path.trim());
